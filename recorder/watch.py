"""会議用のセッションが Monitor で動かす連絡係。1 行の知らせ = Claude Code への 1 回の知らせ。

  会議が始まった <folder>（<会議名>）                        同じ名前の前回の会議の議事録に ToDo・保留があれば、すぐ下に続く。
                                                            要点のページのボタンで始まった会議には「 ボタンで始めた」が付く（会議名は仮）
  記録 +N 行（a〜b 行目） <folder>                          すぐ下に、増えた行そのものが続く。チャットを読む回は、行の最後に「 チャットも読む」が付く
  注意: <何が起きたか> <folder>                             音が取れていない・速記係が止まった、など（WARN の物だけ）
  雑談モードになった <folder> / 会議モードに戻った <folder>   要点のページのボタンで替えたとき
  会議が終わった <folder>
  連絡係を止めた（--minutes を過ぎた） <folder> 済み=<行数>

知らせる間隔は --every。要点のページのボタンで選ばれたら（meeting.json の every）、そちらを使う。毎回読むので、
会議の途中で替えても、次の「記録 +N 行」から変わる。替えたことは知らせない（1 回知らせるたびに、使用量がかかるため）。

雑談モードの間は、「始まった」「記録」「終わった」の行に「 雑談モード」が付く（「 チャットも読む」が付く回は、その前）。
会議の終わりは「ended」の合図で知る。会議の最中に速記係が落ちたら、合図は置かれない。速記係に 1 度でも繋がったあと、
続けて 2 回繋がらなければ「注意: 速記係が止まっている」と 1 回だけ知らせる（速記係なしの試しでは、何も言わない）。
会議を待つ間も同じ間隔で見に行く。要点のページは、それで Claude が待っているかを見分ける。
Monitor の期限で止まったら、--folder と --done を付けて続きから見直す。

「記録 +N 行」の知らせには、増えた行を載せる。セッションが起きるたびに record.txt を読みに行く 1 回が
要らなくなり、同じ会議の記録を流し直すテストで、文脈の読み直しがほぼ半分になった。Monitor は 200ms の
うちに出た行を 1 つの知らせにまとめるので、見出しの行と増えた行を 1 回の print で出す。増えた行が
MAX_TEXT 字より長いときは載せず、代わりに LONG の 1 行を付ける（セッションが record.txt から読む）。

セッションが書く要点の部品（now.md・todo.md・past.md）が変わったら、notes.md を組み立て直す（recorder/notes.py）。

会議のチャットの欄は、セッションがブラウザで読みに行く（1 回読むたびに、呼び出しが 1 回増える）。
増やしすぎないように、読む回を連絡係が決める。「 チャットも読む」を付けるのは、会議の初め・前に付けてから
chat_every 秒たったあと・会議の最後の「記録 +N 行」だけ（スキルは、この印が付いた回だけ読む。
間隔の既定は 2 分）。chat_every が 0 なら毎回付け、None なら付けない。
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

from . import history, notes

MAX_TEXT = 2000  # 知らせに載せる字数の上限。30 秒ぶんの話はふつう 200〜400 字で、越えるのは溜まった行を一度に知らせるとき
LONG = "（長いので、行は載せていない）"
CHAT = " チャットも読む"  # 「記録 +N 行」の行の最後に付ける印（この回は、会議のチャットの欄も読む）
# health.jsonl に残った物のうち、会議用のセッションに知らせる物（ユーザーが何かしないと直らない物だけ）
WARN = {
    "no_others_audio": "相手が話しているのに、相手の音が届いていない",
    "others_silent": "自分の発言は続いているのに、相手の音が届いていない",
    "others_device_error": "相手の音を取る装置を開けなかった",
    "mic_device_error": "マイクを開けなかった",
    "asr_error": "文字にできなかった発言がある",
}
WARN_AGAIN_SEC = 300  # 同じ注意を次に知らせるまで
HEALTH_EVERY_SEC = 15  # 速記係が動いているかを見る間隔


def _latest(meetings: Path) -> dict:
    try:
        return json.loads((meetings / "latest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _info(d: Path) -> dict:
    try:
        return json.loads((d / "meeting.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):  # 書いている途中に当たることもある
        return {}


def _every(info: dict, now: float, default: float) -> float:
    """いまの間隔。ボタンで選ばれていなければ default（--every）。meeting.json を読めなかった回は、前のまま（now）。"""
    v = info.get("every", default) if info else now
    return float(v) if isinstance(v, (int, float)) and v > 0 else default


def _started(d: Path) -> str:
    info = _info(d)
    line = f"会議が始まった {d.name}（{info.get('title', '')}）{' ボタンで始めた' if info.get('by') == 'button' else ''}{_tag(info.get('mode', ''))}"
    prev = history.previous(d.parent, d.name, info.get("title", ""))
    if prev:
        line += f"\n前回（{prev['date']}・{prev['folder']}）の議事録から:\n{prev['text']}"
    return line


def _health(d: Path) -> list[dict]:
    try:
        rows = (d / "health.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for r in rows:
        try:
            out.append(json.loads(r))
        except json.JSONDecodeError:  # 書いている途中の行
            break
    return out


def _alive(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health?by=watch", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def _tag(mode: str) -> str:
    return " 雑談モード" if mode == "chat" else ""


def _chat_mark(chat_every: float | None, due: float, now: float, ended: bool) -> tuple[str, float]:
    """この「記録 +N 行」に付ける印と、次に付けてよい時刻。会議の最後の知らせには、間隔の途中でも付ける。"""
    if chat_every is not None and (ended or now >= due):
        return CHAT, now + chat_every
    return "", due


def _lines(rec: Path) -> list[str]:
    try:
        text = rec.read_text(encoding="utf-8")
    except OSError:
        return []
    lines = text.splitlines()
    return lines if text.endswith("\n") else lines[:-1]  # 書いている途中の行は、次に回す


def watch(meetings: Path, every: float, folder: str = "", done: int = 0, minutes: float = 28, port: int = 0,
          chat_every: float | None = None) -> None:
    deadline = time.time() + minutes * 60
    chat_due = 0.0  # これを過ぎた「記録 +N 行」に、チャットも読む印を付ける（初めの 1 回には付く）
    next_alive = 0.0
    fresh = False  # 会議の始まりから見ているか（始まる前の注意は、始まりから見ているときだけ知らせる）
    if not folder:
        lt = _latest(meetings)
        if lt.get("recording") and lt.get("folder"):
            folder = lt["folder"]
            print(_started(meetings / folder), flush=True)
        else:
            fresh = True
            seen = lt.get("folder", "")
            while True:
                if time.time() > deadline:
                    print("連絡係を止めた（会議が始まらないまま期限） 済み=0", flush=True)
                    return
                if port and time.time() >= next_alive:
                    next_alive = time.time() + HEALTH_EVERY_SEC
                    _alive(port)
                lt = _latest(meetings)
                if lt.get("recording") and lt.get("folder") and lt["folder"] != seen:
                    folder = lt["folder"]
                    print(_started(meetings / folder), flush=True)
                    break
                time.sleep(1)
    d = meetings / folder
    rec = d / "record.txt"
    last = time.time()
    mode, interval = _info(d).get("mode", "meeting"), every
    seen = 0 if fresh else len(_health(d))
    warned: dict[str, float] = {}
    alive_once, misses, next_alive = False, 0, 0.0  # 会議が始まったら、すぐ見に行く
    while True:
        ended = (d / "ended").exists()  # 終わりの合図を先に見る（合図のあとに行は増えないので、最後の行を落とさない）
        notes.sync(d)
        rows = _health(d)
        for r in rows[seen:]:
            p = r.get("problem", "")
            if p in WARN and time.time() - warned.get(p, 0) > WARN_AGAIN_SEC:
                warned[p] = time.time()
                print(f"注意: {WARN[p]} {folder}（{str(r.get('detail', ''))[:120]}）", flush=True)
        seen = len(rows)
        if port and not ended and time.time() >= next_alive:
            next_alive = time.time() + HEALTH_EVERY_SEC
            if _alive(port):
                alive_once, misses = True, 0
            else:
                misses += 1
                if alive_once and misses == 2:
                    print(f"注意: 速記係が止まっている {folder}（この会議の記録は、ここで止まっている）", flush=True)
                elif not alive_once and misses >= 3:
                    port = 0  # 初めから速記係がいない（速記係なしの試し）。もう見ない
        lines = _lines(rec)
        n = len(lines)
        info = _info(d)
        interval = _every(info, interval, every)
        new = info.get("mode") or mode  # 読めなかったときは、前のまま
        if new != mode:
            mode = new
            print(f"{'雑談モードになった' if mode == 'chat' else '会議モードに戻った'} {folder}", flush=True)
        if n > done and (ended or time.time() - last >= interval):
            body = "\n".join(lines[done:n])
            chat, chat_due = _chat_mark(chat_every, chat_due, time.time(), ended)
            print(f"記録 +{n - done} 行（{done + 1}〜{n} 行目） {folder}{_tag(mode)}{chat}\n{body if len(body) <= MAX_TEXT else LONG}", flush=True)
            done, last = n, time.time()
        if ended:
            print(f"会議が終わった {folder}{_tag(mode)}", flush=True)
            return
        if time.time() > deadline:
            print(f"連絡係を止めた（期限） {folder} 済み={done}", flush=True)
            return
        time.sleep(1)
