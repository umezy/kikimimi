"""要点（notes.md）を、会議用のセッションが書く 3 つの部品から組み立てる。

  now.md    いま話していること（起きるたびに書き直す。短い）
  todo.md   やること・決まったこと（中身が変わった回だけ書き直す）
  past.md   ここまでの話（話が移るたびに、末尾へ 1 つ足す。1 つの話題は「### 見出し」で始める）

セッションが notes.md をまるごと書き直すと、会議が長くなるほど 1 回に書く量が増える（1 時間の会議で、
要点を 100 回以上書く）。部品に分けると、1 回に書くのは変わった所だけになる。notes.md は、ここで
組み立てて書く（要点のページと、あとで読む人のため）。ページでは、ここまでの話を新しい順に並べる。

部品が 1 つも無い会議のフォルダ（notes.md を直に書いた、前の作りの会議）には触らない。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

PARTS = ("now.md", "todo.md", "past.md")
TODO_HEAD = {"meeting": "やること・決まったこと", "chat": "作ってみたいと出た物"}


def _read(p: Path) -> str | None:
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def topics(text: str) -> list[str]:
    """past.md を、「### 」で始まる話題ごとに分ける（書いた順）。コードの囲みの中の ### は見出しにしない。"""
    blocks: list[list[str]] = []
    fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        if (line.startswith("### ") and not fence) or not blocks:
            blocks.append([])
        blocks[-1].append(line)
    return [t for t in ("\n".join(b).strip() for b in blocks) if t]


def compose(d: Path) -> str | None:
    """部品から notes.md の中身を作る。部品が 1 つも無ければ None。"""
    now, todo, past = (_read(d / name) for name in PARTS)
    if now is None and todo is None and past is None:
        return None
    try:
        info = json.loads((d / "meeting.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        info = {}
    date = (info.get("started_at") or d.name)[:10]
    out = [f"# {info.get('title') or '会議'} の要点 - {date}"]
    if now:
        out += ["## いま話していること", now]
    if todo:
        out += [f"## {TODO_HEAD.get(info.get('mode', ''), TODO_HEAD['meeting'])}", todo]
    if past:
        out += ["## ここまでの話（新しい順）", *reversed(topics(past))]
    return "\n\n".join(out) + "\n"


def sync(d: Path) -> bool:
    """部品が変わっていたら notes.md を書き直す。書き直したら True。"""
    text = compose(d)
    if text is None:
        return False
    p = d / "notes.md"
    try:
        if p.exists() and p.read_text(encoding="utf-8") == text:
            return False
        tmp = d / "notes.md.tmp"
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, p)
    except OSError:  # ページが読んでいる最中など。次の回でやり直す
        return False
    return True
