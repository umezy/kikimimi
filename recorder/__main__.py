"""kikimimi の速記係。

  python -m recorder serve                  速記係を動かす（127.0.0.1:8765）
  python -m recorder serve --test-audio D   試し: 会議が始まったら D/mic.wav と D/others.wav を実時間で流す
  python -m recorder watch [--every 30]     連絡係（会議用のセッションが Monitor で動かす）
  python -m recorder find <言葉> [<言葉>…]   過去の会議の要点・議事録・記録から、言葉を探す
  python -m recorder cleanup                期限を過ぎた音声ファイルを消す
  python -m recorder setup                  モデルを %USERPROFILE%\\.kikimimi\\models に取ってくる（初めの 1 回）
  python -m recorder setup --recheck        会議のあとの聞き直しに使うモデルを取ってくる（約 4.4 GB。使う人だけ）
  python -m recorder recheck <フォルダ名>    終わった会議の音を聞き直し、会議中の記録と並べる（recorder/recheck.py）
  python -m recorder recheck <フォルダ名> --apply   Claude が書いた fix.txt のとおりに、直した記録を作る
  python -m recorder audio-check            Mac だけ: 録音の許可の画面を出し、マイクと Mac の音が取れるかを確かめる
  python -m recorder discord-login          Discord の許可を取り直す（PC 版に許可の画面が出る）
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import config


def main(argv=None) -> int:
    if sys.stdout is None:  # pythonw で動かしたとき（出力先が無い）は、記録のファイルに書く
        config.HOME.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(config.HOME / "recorder.log", "a", encoding="utf-8", buffering=1)
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="python -m recorder")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--test-audio", type=Path)
    s.add_argument("--port", type=int)
    s.add_argument("--meetings-dir", type=Path, help="会議のフォルダの置き場（試しのとき）")
    s.add_argument("--no-discord", action="store_true", help="Discord のアドオンを動かさない（Meet の試しのとき）")
    w = sub.add_parser("watch")
    w.add_argument("--every", type=float, default=90.0, help="知らせる間隔の秒数（スキルは 30 で回す。要点のページのボタンで選ばれた会議では、そちらを使う）")
    w.add_argument("--folder", default="", help="続きから届ける会議のフォルダ名")
    w.add_argument("--done", type=int, default=0, help="もう読んだ行数")
    w.add_argument("--minutes", type=float, default=28.0, help="この分数で止まる（Monitor の期限より短く）")
    w.add_argument("--chat-every", type=float, default=120.0, help="会議のチャットの欄を読む回の間隔の秒数（0 なら毎回）")
    w.add_argument("--meetings-dir", type=Path, help="会議のフォルダの置き場（試しのとき）")
    w.add_argument("--port", type=int, help="速記係のポート（試しのとき）")
    f = sub.add_parser("find")
    f.add_argument("words", nargs="+", help="探す言葉（いくつか書くと、全部が入っている行）")
    f.add_argument("--limit", type=int, default=30)
    f.add_argument("--meetings-dir", type=Path, help="会議のフォルダの置き場（試しのとき）")
    sub.add_parser("cleanup")
    u = sub.add_parser("setup")
    u.add_argument("--recheck", action="store_true", help="会議のあとの聞き直しに使うモデル（約 4.4 GB）を取ってくる")
    r = sub.add_parser("recheck")
    r.add_argument("folder", help="会議のフォルダの名前（例: 2026-12-18_1400_meet）")
    r.add_argument("--apply", action="store_true", help="fix.txt のとおりに、直した記録を作る")
    r.add_argument("--meetings-dir", type=Path, help="会議のフォルダの置き場（試しのとき）")
    if sys.platform == "darwin":
        sub.add_parser("audio-check")
    sub.add_parser("discord-login")
    a = ap.parse_args(argv)
    cfg = config.load()
    if getattr(a, "meetings_dir", None):
        cfg.meetings_dir = a.meetings_dir
    if a.cmd == "serve":
        from .server import serve

        if a.port:
            cfg.port = a.port
        if a.no_discord:
            cfg.discord_client_id = ""
        serve(cfg, a.test_audio)
    elif a.cmd == "watch":
        from .watch import watch

        watch(cfg.meetings_dir, a.every, a.folder, a.done, a.minutes, a.port or (0 if a.meetings_dir else cfg.port), max(0.0, a.chat_every))
    elif a.cmd == "find":
        from .history import find

        hits = find(cfg.meetings_dir, " ".join(a.words), a.limit)
        last = ""
        for h in hits:
            if h["folder"] != last:
                last = h["folder"]
                print(f"## {h['date']} {h['title']}（{h['folder']}）")
            print(f"  {h['file']}:{h['line']}: {h['text']}")
        print(f"{len(hits)} 行見つかった" + ("（上限まで。言葉を足して絞る）" if len(hits) >= a.limit else "") if hits else "見つからなかった")
    elif a.cmd == "setup":
        from .models import setup, setup_recheck

        (setup_recheck if a.recheck else setup)(cfg)
        if sys.platform == "darwin" and not a.recheck:  # 聞き直しのモデルを足すだけのときに、アプリを作り直して録音の許可を取り直しにしない
            from .mac_app import build

            build()
    elif a.cmd == "audio-check":
        from .mac_app import check

        return 0 if check() else 1
    elif a.cmd == "recheck":
        from . import recheck

        try:
            print(recheck.apply(cfg, a.folder) if a.apply else f"できた: {recheck.recheck(cfg, a.folder)}")
        except recheck.Stop as e:
            print(e)
            return 1
    elif a.cmd == "discord-login":
        import asyncio

        from .discord_rpc import login

        return asyncio.run(login(cfg))
    elif a.cmd == "cleanup":
        from .meeting import cleanup_old_audio

        for f in cleanup_old_audio(cfg):
            print(f"消した: {f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
