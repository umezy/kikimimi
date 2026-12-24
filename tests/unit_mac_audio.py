"""Mac で音を取る部分（recorder/audio_mac.py）の試し。本物のアプリの代わりに偽のアプリをつなぐ（音の装置も許可も使わない。数秒で終わる）。

  python tests/unit_mac_audio.py
"""
from __future__ import annotations

import json
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ok = bad = 0


def expect(cond, what: str) -> None:
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print(("OK  " if cond else "NG  ") + what, flush=True)


def until(cond, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while not cond() and time.time() < end:
        time.sleep(0.01)
    return bool(cond())


class FakeApp:
    """偽のアプリ。起動されるたびに plays の先頭の台本で動く。"""

    def __init__(self, *plays):
        self.plays = list(plays)
        self.args: list[list[str]] = []
        self.closed = threading.Event()  # 速記係の側から閉じられた

    def open(self, cmd, **_kw):
        args = cmd[cmd.index("--args") + 1 :]
        self.args.append(args)
        if self.plays:
            threading.Thread(target=self._play, args=(self.plays.pop(0), args[args.index("--socket") + 1]), daemon=True).start()
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def _play(self, script, path):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(path)
        for step in script:
            if isinstance(step, dict):
                self._send(s, b"J", json.dumps(step).encode())
            elif isinstance(step, np.ndarray):
                self._send(s, b"A", step.astype("<f4").tobytes())
            elif step == "wait":
                s.recv(1)
                self.closed.set()
            else:
                time.sleep(step)
        s.close()

    @staticmethod
    def _send(s, kind, body):
        s.sendall(struct.pack("<cI", kind, len(body)) + body)


def main() -> int:
    from recorder import audio
    from recorder import audio_mac as A

    A.APP = Path(__file__)  # 有ることだけを見ている
    A.OPEN_WAIT_SEC, A.RETRY_SEC, A.STALL_SEC = 0.5, 0.1, 0.5
    head = {"device": "偽のマイク", "rate": 48000, "state": "ok"}
    tone = np.sin(np.arange(4800) * 2 * np.pi * 440 / 48000)

    def source(app, kind="mic", device=""):
        A.subprocess = type("P", (), {"run": staticmethod(app.open)})
        got: list[np.ndarray] = []
        return audio.LiveSource(kind, lambda x, t: got.append(x), device), got

    expect(audio.LiveSource is A.LiveSource and audio.default_output_id is A.default_output_id, "Mac では、audio.py の口が Mac 用の物になる")
    expect(isinstance(audio.default_output_id(), str), "いまの出力装置の ID が読める")

    app = FakeApp([head, *[tone] * 10, "wait"])
    src, got = source(app, "loopback", "USB")
    src.start()
    until(lambda: sum(x.size for x in got) >= 15990)
    n = sum(x.size for x in got)
    expect(src.device_name == "偽のマイク" and abs(n - 16000) <= 2, f"48kHz の 1 秒が、16kHz の 1 秒になって届く（{n} 個）")
    expect(all(x.dtype == np.float32 and x.ndim == 1 for x in got), "塊は float32・モノラル")
    expect(app.args[0][:2] == ["--kind", "loopback"] and app.args[0][-2:] == ["--device", "USB"], "音の種類と、設定の装置の名前をアプリに渡す")
    src.stop()
    expect(app.closed.wait(2), "止めると、つなぎ口が閉じる（アプリが自分で終われる）")
    time.sleep(0.3)
    expect(len(app.args) == 1, "止めたあとは、開き直さない")

    app = FakeApp([{**head, "state": "waiting"}, 0.8, tone, "wait"])
    src, got = source(app)
    src.start()
    expect(src.waiting and not got, "許可を待っている間も、始めるのは止まらない")
    expect(until(lambda: got) and not src.waiting and len(app.args) == 1, "許可が出たら、開き直さずに届き始める")
    src.stop()

    app = FakeApp([head, {"state": "waiting"}, 0.8, {"state": "ok"}, tone, "wait"])
    src, got = source(app, "loopback")
    src.start()
    expect(until(lambda: src.waiting) and until(lambda: got) and not src.waiting and len(app.args) == 1, "始めたあとに許可の窓が出たとき（相手の音）も、答えを待てる")
    src.stop()

    app = FakeApp([{"error": "マイクの許可が無い"}])
    src, _ = source(app)
    try:
        src.start()
        why = ""
    except RuntimeError as e:
        why = str(e)
    expect(why == "マイクの許可が無い", "始められない理由は、そのまま例外になる（health.jsonl に残り、連絡係が知らせる）")

    src, _ = source(FakeApp())
    try:
        src.start()
        why = ""
    except RuntimeError as e:
        why = str(e)
    expect("つながってこない" in why, "アプリがつながってこなければ、待ち続けずに例外になる")

    app = FakeApp([head, tone, {"error": "音の装置が外れた"}], [{"error": "マイクが見つからない"}], [{**head, "device": "別のマイク"}, tone, "wait"])
    src, got = source(app)
    src.start()
    expect(until(lambda: len(got) >= 2) and src.device_name == "別のマイク" and not src.error, "途中で装置が外れたら、開けるまで開き直して続ける")
    src.stop()

    app = FakeApp([head, tone, "wait"], [head, tone, "wait"])
    src, got = source(app)
    src.start()
    expect(until(lambda: len(got) >= 2), "音が届かなくなったら（スリープのあとなど）、開き直す")
    src.stop()

    print(f"{ok} / {ok + bad} 通った")
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.platform != "darwin":
        print("Mac だけの試し")
        raise SystemExit(0)
    raise SystemExit(main())
