"""過去の会議を、会議のフォルダの文字のファイルだけから読む。

  list_meetings   会議の一覧（新しい順）。要点のページの「過去の会議」に出す
  no_minutes      終わったのに議事録がまだ無い会議（会議用のセッションを開いていなかった会議）
  previous        同じ名前の前回の会議と、その議事録の「ToDo」「保留事項」（次の会議の頭に持ち越す）
  find            要点・議事録・記録から、言葉を探す
  around          記録の、ある時刻の前後の行（議事録の根拠を確かめる）
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path

CARRY_HEADS = ("ToDo", "やること", "保留")  # 議事録のうち、次の会議へ持ち越す節の見出しに入る言葉
CARRY_MAX = 800  # 持ち越しを知らせに載せる字数の上限
EMPTY = ("", "なし", "なし。", "無し", "特になし", "-", "—", "…")
FIND_FILES = ("minutes.md", "notes.md", "record.txt")
FIXED = "record_fixed.txt"  # 聞き直して直した記録（recorder/recheck.py）。形は record.txt と同じ
TIME = re.compile(r"\[(\d{1,3}):(\d\d)\]")  # 記録の行の頭の [分:秒]


def _info(d: Path) -> dict:
    try:
        return json.loads((d / "meeting.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").casefold().strip()


def _folders(root: Path) -> list[Path]:
    """会議のフォルダを新しい順に（名前が日付と時刻で始まるので、名前の順でよい）。"""
    if not root.is_dir():
        return []
    return sorted((p for p in root.iterdir() if p.is_dir() and (p / "meeting.json").exists()), key=lambda p: p.name, reverse=True)


def _lines(d: Path, info: dict) -> int:
    if isinstance(info.get("lines"), int):
        return info["lines"]
    try:
        return len((d / "record.txt").read_text(encoding="utf-8").splitlines())
    except OSError:
        return 0


def list_meetings(root: Path, limit: int = 200) -> list[dict]:
    rows = []
    for d in _folders(root)[:limit]:
        info = _info(d)
        rows.append({
            "folder": d.name,
            "title": info.get("title", ""),
            "started_at": info.get("started_at", ""),
            "ended_at": info.get("ended_at", ""),
            "mode": info.get("mode", "meeting"),
            "lines": _lines(d, info),
            "ended": (d / "ended").exists(),
            "notes": (d / "notes.md").exists(),
            "minutes": (d / "minutes.md").exists(),
        })
    return rows


def no_minutes(root: Path, days: float = 14, min_lines: int = 5) -> list[dict]:
    """終わってから days 日のうちの会議で、発言が min_lines 行以上あるのに、議事録が無い物（新しい順）。"""
    limit = time.time() - days * 86400
    out = []
    for r in list_meetings(root):
        if not r["ended"] or r["minutes"] or r["lines"] < min_lines:
            continue
        try:
            if datetime.fromisoformat(r["started_at"]).timestamp() < limit:
                continue
        except ValueError:
            continue
        out.append({k: r[k] for k in ("folder", "title", "started_at", "lines")})
    return out


def carry_over(minutes: str, limit: int = CARRY_MAX) -> str:
    """議事録から、次の会議へ持ち越す節（ToDo・保留事項）を抜き出す。中身が無い節は外す。"""
    sections: list[tuple[str, list[str]]] = []
    keep = False
    for line in minutes.splitlines():
        if line.startswith("## "):
            keep = any(h in line for h in CARRY_HEADS)
            if keep:
                sections.append((line[3:].strip(), []))
        elif line.startswith("# "):
            keep = False
        elif keep and line.strip():
            sections[-1][1].append(line.rstrip())
    parts = []
    for head, body in sections:
        # 表の見出しと区切りの行だけ・「なし」だけの節は、持ち越す物が無い
        rows = [b for b in body if not set(b.replace(" ", "")) <= set("|-:")]
        real = [b for b in rows if b.strip().lstrip("-・ ").strip() not in EMPTY]
        table = [b for b in real if b.lstrip().startswith("|")]
        if not real or (table and len(table) == len(real) == 1):  # 表の見出しの 1 行しか無い
            continue
        parts.append(f"【{head}】\n" + "\n".join(rows))
    text = "\n".join(parts)
    if len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0] + "\n（長いので、ここまで。続きは前回の minutes.md）"
    return text


def previous(root: Path, folder: str, title: str) -> dict | None:
    """同じ名前の、議事録がある前回の会議。持ち越す物が無ければ None。"""
    want = _norm(title)
    if not want:
        return None
    for d in _folders(root):
        if d.name >= folder:
            continue
        info = _info(d)
        if _norm(info.get("title", "")) != want or not (d / "minutes.md").exists():
            continue
        try:
            text = carry_over((d / "minutes.md").read_text(encoding="utf-8"))
        except OSError:
            return None
        if not text:
            return None  # いちばん近い前回に持ち越しが無ければ、それより前へは遡らない
        return {"folder": d.name, "date": (info.get("started_at") or d.name)[:10], "text": text}
    return None


def _record(d: Path) -> str:
    """読む記録のファイル名。聞き直して直した物があれば、そちら。"""
    return FIXED if (d / FIXED).exists() else "record.txt"


def around(d: Path, at_sec: int, span: int = 40) -> list[str]:
    """記録のうち、at_sec（会議の始まりからの秒）の前後 span 秒の行。議事録の [分:秒] を押したときに出す。"""
    out = []
    try:
        lines = (d / _record(d)).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        m = TIME.match(line)
        if m and abs(int(m.group(1)) * 60 + int(m.group(2)) - at_sec) <= span:
            out.append(line)
    return out


def find(root: Path, query: str, limit: int = 30, per_meeting: int = 6) -> list[dict]:
    """言葉（空白で区切ると、全部が入っている行）を、新しい会議から順に探す。全角・半角と大文字・小文字は区別しない。"""
    terms = [_norm(t) for t in query.split() if t.strip()]
    hits: list[dict] = []
    if not terms:
        return hits
    for d in _folders(root):
        info, n = _info(d), 0
        for name in FIND_FILES[:-1] + (_record(d),):
            try:
                lines = (d / name).read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for i, line in enumerate(lines, 1):
                low = _norm(line)
                if all(t in low for t in terms):
                    hits.append({"folder": d.name, "title": info.get("title", ""), "date": (info.get("started_at") or d.name)[:10], "file": name, "line": i, "text": line.strip()[:300]})
                    n += 1
                    if len(hits) >= limit:
                        return hits
                    if n >= per_meeting:
                        break
            if n >= per_meeting:
                break
    return hits
