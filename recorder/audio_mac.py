"""Mac で音を取る部分。audio.py の LiveSource・default_output_id と同じ約束で動く（呼ぶ側は、OS の違いを知らなくてよい）。

音は、このリポジトリの mac/ から組み立てる小さなアプリ「ききみみ」（~/.kikimimi/KikimimiAudio.app）が取る。
録音の許可を、速記係を起動した Claude のアプリやターミナルにではなく、このアプリだけに付けるため（理由は mac/kikimimi_audio.m の頭）。
速記係とアプリは、この Mac の中だけのつなぎ口（Unix ソケット。自分のユーザーしか入れないフォルダに置く）でつなぐ。
アプリの組み立てと確かめは mac_app.py。このファイルは audio.py の終わりからだけ読み込む（先に読むと、読み込みが輪になる）。
"""
from __future__ import annotations

import ctypes
import json
import socket
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from .audio import Chunk, Resampler
from .mac_app import APP

OPEN_WAIT_SEC = 10.0  # アプリを起動してから、つながって最初の返事が来るまで
RETRY_SEC = 2.0  # 途中で切れたとき（装置が抜かれた・アプリが落ちた）に、開き直すまで
RETRY_MAX_SEC = 30.0
STALL_SEC = 10.0  # 音は、静かな間も 0.1 秒おきに届く。これだけ何も届かなければ、止まったとみなして開き直す（スリープのあとなど）


# --- いまの出力装置 ---
def default_output_id() -> str:
    """いまの Mac の既定の出力装置の ID（UID）。出力装置が 1 つも無ければ空。"""
    ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFRelease.argtypes = [ctypes.c_void_p]

    def address(selector: bytes):
        return (ctypes.c_uint32 * 3)(int.from_bytes(selector, "big"), int.from_bytes(b"glob", "big"), 0)

    def get(obj: int, selector: bytes, out) -> int:
        size = ctypes.c_uint32(ctypes.sizeof(out))
        return ca.AudioObjectGetPropertyData(ctypes.c_uint32(obj), address(selector), 0, None, ctypes.byref(size), ctypes.byref(out))

    system = 1  # kAudioObjectSystemObject
    # 装置の変化を、このプログラムの RunLoop（回していない）ではなく、Core Audio 自身のスレッドで受け取らせる。これが無いと古い値が返り続ける
    ca.AudioObjectSetPropertyData(ctypes.c_uint32(system), address(b"rnlp"), 0, None, ctypes.c_uint32(ctypes.sizeof(ctypes.c_void_p)), ctypes.byref(ctypes.c_void_p()))
    dev = ctypes.c_uint32()
    if get(system, b"dOut", dev) != 0 or not dev.value:
        return ""
    uid = ctypes.c_void_p()
    if get(dev.value, b"uid ", uid) != 0 or not uid.value:
        return ""
    try:
        buf = ctypes.create_string_buffer(1024)
        return buf.value.decode("utf-8") if cf.CFStringGetCString(uid, buf, len(buf), 0x08000100) else ""  # UTF-8
    finally:
        cf.CFRelease(uid)


# --- 音を取る ---
class _Link:
    """アプリ 1 つとのつながり。アプリを起動し、つながってくるのを待って、届いた物を 1 件ずつ読む。"""

    def __init__(self, kind: str, device: str):
        if not APP.exists():
            raise RuntimeError("音を取るアプリがまだ無い。python -m recorder setup を動かす")
        with tempfile.TemporaryDirectory(prefix="kikimimi-") as td:  # 自分のユーザーしか入れない（0700）
            path = str(Path(td) / "a")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
                srv.bind(path)
                srv.listen(1)
                srv.settimeout(OPEN_WAIT_SEC)
                args = ["--kind", kind, "--socket", path] + (["--device", device] if device else [])
                r = subprocess.run(["open", "-n", "-g", str(APP), "--args", *args], capture_output=True, text=True)
                if r.returncode != 0:
                    raise RuntimeError(f"音を取るアプリを起動できなかった: {r.stderr.strip()}")
                try:
                    self.sock, _ = srv.accept()
                except TimeoutError:
                    raise RuntimeError("音を取るアプリを起動したが、つながってこない") from None
        try:
            self.sock.settimeout(OPEN_WAIT_SEC)
            _, body = self.read()
            self.head = json.loads(body)
            if "error" in self.head:
                raise RuntimeError(self.head["error"])
            self.sock.settimeout(None)
            self.flowing = False  # 音が届き始めたか
        except BaseException:
            self.close()
            raise

    def _exactly(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            b = self.sock.recv(n - len(buf))
            if not b:
                raise ConnectionError("音を取るアプリが終わった")
            buf += b
        return bytes(buf)

    def read(self) -> tuple[bytes, bytes]:
        kind, n = struct.unpack("<cI", self._exactly(5))
        return kind, self._exactly(n)

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # 別のスレッドで読んでいる所も起こす
        except OSError:
            pass
        self.sock.close()


class LiveSource:
    def __init__(self, kind: str, on_chunk: Chunk, device: str = ""):
        assert kind in ("mic", "loopback")
        self.kind = kind
        self.want = device
        self.on_chunk = on_chunk
        self.device_name = ""
        self.waiting = False  # 録音の許可の画面を出して、答えを待っている
        self.error = ""  # 途中で切れた理由（開き直せたら空に戻る）
        self._link: _Link | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def _open(self) -> _Link:
        link = _Link(self.kind, self.want)
        with self._lock:
            if self._stop.is_set():
                link.close()
                raise RuntimeError("もう止めた")
            self._link = link
        self.device_name = link.head["device"]
        self.waiting = link.head.get("state") == "waiting"
        return link

    def start(self) -> None:
        link = self._open()
        threading.Thread(target=self._run, args=(link,), daemon=True, name=f"kikimimi-{self.kind}-source").start()

    def _run(self, link: _Link) -> None:
        wait = RETRY_SEC
        while True:
            try:
                rs = Resampler(int(link.head["rate"]))
                while True:
                    kind, body = link.read()
                    if kind == b"J":
                        msg = json.loads(body)
                        if "error" in msg:
                            raise ConnectionError(msg["error"])
                        self.waiting = msg.get("state") == "waiting"
                        continue
                    if not link.flowing:  # 許可の画面を待っている間は、いつまでも待つ。届き始めてからだけ見張る
                        link.flowing = True
                        link.sock.settimeout(STALL_SEC)
                    self.waiting, self.error, wait = False, "", RETRY_SEC
                    y = rs(np.frombuffer(body, dtype="<f4"))
                    if y.size and not self._stop.is_set():
                        self.on_chunk(y, time.time())
            except OSError as e:
                link.close()
                link = None
                self._note("音が届かなくなった" if isinstance(e, TimeoutError) else str(e))
            while link is None:  # 会議の途中で装置が抜かれたときなど。開き直せるまで続ける
                if self._stop.wait(wait):
                    return
                wait = min(wait * 2, RETRY_MAX_SEC)
                try:
                    link = self._open()
                except (OSError, RuntimeError) as e:
                    self._note(str(e))

    def _note(self, why: str) -> None:
        if self._stop.is_set() or self.error == why:  # 同じ理由は 1 回だけ書く
            return
        self.error = why
        print(f"{'マイク' if self.kind == 'mic' else '相手の音'}が切れた: {why}。開き直す", flush=True)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            link, self._link = self._link, None
        if link:
            link.close()
