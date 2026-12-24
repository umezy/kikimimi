"""Mac で音を取る小さなアプリ「ききみみ」（ソースは mac/）を組み立てる・取れるかを確かめる。使う側は audio_mac.py。

  python -m recorder setup         アプリを組み立てる（ソースが変わっていなければ何もしない）
  python -m recorder audio-check   許可の画面を出し、マイクと Mac の音が取れるかを確かめる
"""
from __future__ import annotations

import hashlib
import plistlib
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

from .config import HOME, REPO

APP = HOME / "KikimimiAudio.app"
SRC = REPO / "mac"


# --- アプリを組み立てる ---
def _source_hash() -> str:
    h = hashlib.sha256()
    for name in ("Info.plist", "kikimimi_audio.m"):
        h.update((SRC / name).read_bytes())
    return h.hexdigest()


def _built_hash() -> str:
    try:
        return (APP / "Contents" / "Resources" / "source.sha256").read_text(encoding="ascii").strip()
    except OSError:
        return ""


def build() -> bool:
    """アプリを組み立てる。もう同じソースから出来ていれば何もしない（作り直すと、録音の許可も取り直しになるため）。作ったら True。"""
    want = _source_hash()
    if _built_hash() == want:
        print(f"有る: {APP}")
        return False
    if subprocess.run(["xcode-select", "-p"], capture_output=True).returncode != 0:
        raise SystemExit("Apple の開発の道具（Command Line Tools）が無い。ターミナルで xcode-select --install を動かし、入れ終わってからもう一度")
    exe = plistlib.loads((SRC / "Info.plist").read_bytes())["CFBundleExecutable"]
    HOME.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HOME) as td:
        app = Path(td) / APP.name
        for d in ("MacOS", "Resources"):
            (app / "Contents" / d).mkdir(parents=True)
        shutil.copy2(SRC / "Info.plist", app / "Contents" / "Info.plist")
        (app / "Contents" / "Resources" / "source.sha256").write_text(want + "\n", encoding="ascii")
        subprocess.run(
            ["xcrun", "clang", "-O2", "-fobjc-arc", "-mmacosx-version-min=13.0", "-framework", "AppKit", "-framework", "AVFoundation",
             "-framework", "CoreAudio", str(SRC / "kikimimi_audio.m"), "-o", str(app / "Contents" / "MacOS" / exe)],
            check=True,
        )
        subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True, capture_output=True)
        if APP.exists():
            shutil.rmtree(APP)
        app.rename(APP)
    print(f"作った: {APP}（録音の許可は、作り直すたびに取り直しになる）")
    return True


# --- 確かめる ---
def check(seconds: float = 6.0, wait_permission: float = 120.0) -> bool:
    """マイクと Mac の音を同時に取り、短い音を鳴らして、両方に届くかを見る。初めての 1 回は、ここで録音の許可の画面が 2 つ出る。"""
    from .audio import SR, LiveSource

    peak = {"mic": 0.0, "loopback": 0.0}
    count = {"mic": 0, "loopback": 0}

    def take(kind: str):
        def on_chunk(x: np.ndarray, _t: float) -> None:
            count[kind] += x.size
            peak[kind] = max(peak[kind], float(np.abs(x).max()))

        return on_chunk

    sources: dict[str, LiveSource] = {}
    good = True
    try:
        for kind, label in (("mic", "マイク"), ("loopback", "Mac から出る音")):
            src = LiveSource(kind, take(kind))
            try:
                src.start()
            except (OSError, RuntimeError) as e:
                print(f"NG  {label}: {e}", flush=True)
                good = False
                continue
            sources[kind] = src
            print(f"{label}: {src.device_name}", flush=True)
            end = time.time() + wait_permission
            asked = False
            while not count[kind] and time.time() < end:  # 許可の窓は 1 つずつ出す
                if src.waiting and not asked:
                    asked = True
                    print("  画面に出ている許可の窓で「許可」を押してください", flush=True)
                time.sleep(0.2)
        begin = time.time()
        for _ in range(3 if count["loopback"] else 0):
            subprocess.run(["afplay", "-v", "0.3", "/System/Library/Sounds/Glass.aiff"], check=False)
            if peak["loopback"] > 0.001:
                break
        time.sleep(max(0.0, seconds - (time.time() - begin)))
    finally:
        for s in sources.values():
            s.stop()
    for kind, label, hint in (
        ("mic", "マイク", "システム設定の「プライバシーとセキュリティ」→「マイク」で「ききみみ」がオンか"),
        ("loopback", "Mac から出る音", "システム設定の「プライバシーとセキュリティ」→「画面収録とシステムオーディオ録音」で「ききみみ」がオンか"),
    ):
        if kind not in sources:
            continue
        ok = peak[kind] > 0.001
        good &= ok
        print(f"{'OK ' if ok else 'NG '} {label}: {count[kind] / SR:.1f} 秒ぶん届いた・いちばん大きい音 {peak[kind]:.4f}" + ("" if ok else f"。{hint}を見る"), flush=True)
    return good
