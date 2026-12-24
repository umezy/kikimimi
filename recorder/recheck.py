"""聞き直し係。終わった会議の音を、会議中より大きいモデル（Qwen3-ASR 1.7B）でもう 1 度文字にする。

  python -m recorder setup --recheck          モデルを取ってくる（初めの 1 回。約 4.4 GB）
  python -m recorder recheck <フォルダ名>      聞き直して、会議中の記録と並べた recheck.txt を作る
  python -m recorder recheck <フォルダ名> --apply  Claude が書いた fix.txt のとおりに、直した記録を作る

頼まれた会議だけ、会議が終わってから動かす。会議中の要点・記録（record.txt）・要点の部品には触らない。

会議のフォルダに置く物:
  recheck.jsonl     聞き直した文字（1 発言 1 行。途中で止めても、次はここから続ける）
  recheck.txt       会議中の記録と聞き直しを、行ごとに並べた物。Claude が読む
  fix.txt           どの行をどう直すか。Claude が書く（書き方は parse_fix）
  record_fixed.txt  直した記録。形も行の数も record.txt と同じ
  fixes.md          直した所の一覧（前 → 後）
  minutes_before_recheck.md  直す前の議事録の写し

発言の区切りと名前は、会議中の記録の物をそのまま使う。区切りをそろえると、行ごとに見比べるだけで済む。
モデルは約 4.5 GB のメモリを使うので、同時に 2 つは動かさない。別の会議の記録が始まったら手放し、終わるまで待つ。
"""
from __future__ import annotations

import gc
import json
import os
import re
import shutil
import socket
import sys
import time
import unicodedata
import urllib.request
from pathlib import Path

from .audio import SR
from .config import Config

PAD_SEC = 0.4  # 発言の前後に足す音。言葉の頭と終わりが欠けないように
LOCK_PORT = 8764  # 聞き直しを同時に 1 つだけにするための目印（この PC の中だけ。何も受け付けない）
CHECK_SEC = 5.0  # 別の会議の記録が始まっていないかを見る間隔
WAIT_SEC = 30.0  # 記録が終わるのを待つ間の、見る間隔
NO_TEXT = "（聞き直しでは文字にならなかった）"
# 書き出しの癖で文字に残る印（language Japanese<asr_text> など）
_TOKENS = re.compile(r"(?:language\s*[A-Za-z]*\s*)?<\s*/?\s*asr_text\s*>|<\|[^|<>]*\|>")
_FILLER = re.compile(r"えー+っ?と|えっと|えーっ?|あのー+|うーん|んー+|まあ")
# 相づちだけの発言。会議中と聞き直しで違っても（「うん」と「ふん」など）、見比べる意味が無い
_NOD = re.compile(r"(?:はい|はあ|へえ|ほう|[あうえおんふはっッーフハ])+")
_HEAD = re.compile(r"^(\[\d{1,3}:\d\d\]) ([^:]*): (.*)$")


class Stop(Exception):
    """続けられない理由。文をそのまま伝える。"""


# --- 記録を読む ---
def meeting_dir(cfg: Config, folder: str) -> Path:
    d = cfg.meetings_dir / folder
    if Path(folder).name != folder or not (d / "record.jsonl").exists():
        raise Stop(f"会議のフォルダが無いか、記録が無い: {folder}")
    if not (d / "ended").exists():
        raise Stop("この会議はまだ終わっていない。終わってから聞き直す")
    return d


def read_lines(d: Path) -> list[dict]:
    """記録の行。n は record.txt の行番号（1 から）。印とメモの行（stream が mark）も数に入れる。"""
    rows = [json.loads(x) for x in (d / "record.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    texts = (d / "record.txt").read_text(encoding="utf-8").splitlines()
    if len(rows) != len(texts):
        raise Stop(f"record.txt（{len(texts)} 行）と record.jsonl（{len(rows)} 行）の行の数が合わない")
    out = []
    for n, (r, line) in enumerate(zip(rows, texts), 1):
        m = _HEAD.match(line)
        out.append({**r, "n": n, "at": m.group(1) if m else "", "line": line})
    return out


def start_of(d: Path, rows: list[dict]) -> int:
    """音のファイルの先頭の時刻（ミリ秒）。書いていない古い会議では、記録の行の [分:秒] から逆算する。"""
    info = json.loads((d / "meeting.json").read_text(encoding="utf-8"))
    if isinstance(info.get("t0_ms"), int):
        return info["t0_ms"]
    # [分:秒] は秒より下を切り捨てた物なので、引いた差がいちばん小さい行が、先頭の時刻にいちばん近い
    return min(r["start_ms"] - _sec(r["at"]) * 1000 for r in rows if r["at"])


def _sec(at: str) -> int:
    m, s = at.strip("[]").split(":")
    return int(m) * 60 + int(s)


def spans(rows: list[dict], t0: int) -> list[dict]:
    """文字にし直す発言と、音のファイルの中の位置（秒）。前後に音を足すが、同じ音の隣の発言には掛からないようにする。"""
    out = []
    for kind in ("mic", "others"):
        seg = [(r, (r["start_ms"] - t0) / 1000, (r["end_ms"] - t0) / 1000) for r in rows if r["stream"] == kind]
        seg.sort(key=lambda x: x[1])
        for i, (r, s, e) in enumerate(seg):
            before = s - seg[i - 1][2] if i else s
            after = seg[i + 1][1] - e if i + 1 < len(seg) else PAD_SEC * 2
            out.append({"n": r["n"], "stream": kind, "start": max(0.0, s - _pad(before)), "end": e + _pad(after)})
    return sorted(out, key=lambda x: x["n"])


def _pad(gap: float) -> float:
    return min(PAD_SEC, max(0.0, gap) / 2)


# --- 文字にする ---
def _recording(port: int) -> bool:
    """いま速記係が会議を記録しているか。速記係が動いていなければ、記録していない。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2) as r:
            return bool(json.load(r).get("recording"))
    except (OSError, ValueError):
        return False


def _load(cfg: Config):
    import sherpa_onnx

    d = cfg.recheck_dir
    return sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
        conv_frontend=str(d / "conv_frontend.onnx"),
        encoder=str(d / "encoder.int8.onnx"),
        decoder=str(d / "decoder.int8.onnx"),
        tokenizer=str(d / "tokenizer"),
        num_threads=cfg.recheck_threads or max(1, min(4, (os.cpu_count() or 2) // 2)),
        sample_rate=SR,
        max_new_tokens=512,  # 既定の 128 では、早口の 20 秒の発言の終わりが切れることがある
    )


def _transcribe(rec, samples) -> str:
    s = rec.create_stream()
    s.set_option("language", "Japanese")  # 決めておかないと、短い相づちが中国語などになる
    s.accept_waveform(SR, samples)
    rec.decode_stream(s)
    return " ".join(_TOKENS.sub("", s.result.text).split())


def _low_priority() -> None:
    """ほかのアプリの邪魔をしないよう、このプログラムの優先度を下げる。"""
    if sys.platform != "win32":
        os.nice(10)
        return
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL


def _only_one() -> socket.socket:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        s.close()
        raise Stop("ほかの会議の聞き直しが動いている。終わってからもう 1 度動かす") from None
    return s


def read_done(d: Path) -> dict[int, str]:
    f = d / "recheck.jsonl"
    done: dict[int, str] = {}
    for x in f.read_text(encoding="utf-8").splitlines() if f.exists() else []:
        try:
            r = json.loads(x)
            done[int(r["n"])] = str(r["text"])
        except (ValueError, KeyError, TypeError):
            continue  # 書いている途中で止まった行。もう 1 度文字にする
    return done


def recheck(cfg: Config, folder: str, load=_load, recording=_recording) -> Path:
    """聞き直して recheck.txt を作る。途中で止まっていたら、続きから。"""
    import soundfile as sf

    from .models import recheck_missing

    d = meeting_dir(cfg, folder)
    rows = read_lines(d)
    todo = spans(rows, start_of(d, rows)) if any(r["stream"] != "mark" for r in rows) else []
    if not todo:
        raise Stop("発言が 1 つも無い会議なので、聞き直す物が無い")
    done = read_done(d)
    left = [x for x in todo if x["n"] not in done]
    if left:
        gone = [k for k in sorted({x["stream"] for x in left}) if not (d / f"{k}.flac").exists()]
        if gone:
            raise Stop(f"音声ファイルが無い（会議から {cfg.keep_audio_days} 日で消える）: {'・'.join(gone)}.flac")
        if load is _load and recheck_missing(cfg):
            raise Stop("聞き直し用のモデルが無い。`python -m recorder setup --recheck` で取ってくる（約 4.4 GB）")
        lock = _only_one()
        _low_priority()
        audio = {k: sf.SoundFile(str(d / f"{k}.flac")) for k in {x["stream"] for x in left}}
        rec, checked, t0, shown = None, 0.0, time.time(), 0
        print(f"聞き直す: {len(left)} 発言（{sum(x['end'] - x['start'] for x in left) / 60:.0f} 分ぶんの声）", flush=True)
        try:
            with (d / "recheck.jsonl").open("a", encoding="utf-8") as out:
                out.write("\n" if done else "")  # 前の回が行の途中で止まっていても、混ざらないように
                for i, x in enumerate(left, 1):
                    if time.time() - checked > CHECK_SEC:
                        if recording(cfg.port):
                            rec = None  # 会議中はメモリを使わない
                            gc.collect()
                            print("別の会議を記録しているので、終わるまで待つ", flush=True)
                            while recording(cfg.port):
                                time.sleep(WAIT_SEC)
                            print("続きから聞き直す", flush=True)
                        checked = time.time()
                    if rec is None:
                        rec = load(cfg)
                    f = audio[x["stream"]]
                    f.seek(min(round(x["start"] * SR), f.frames))
                    samples = f.read(max(0, round((x["end"] - x["start"]) * SR)), dtype="float32")
                    text = _transcribe(rec, samples) if len(samples) else ""
                    out.write(json.dumps({"n": x["n"], "text": text}, ensure_ascii=False) + "\n")
                    out.flush()
                    done[x["n"]] = text
                    if i * 10 // len(left) > shown:
                        shown = i * 10 // len(left)
                        print(f"{i} / {len(left)} 発言（{(time.time() - t0) / 60:.1f} 分たった）", flush=True)
        finally:
            for f in audio.values():
                f.close()
            lock.close()
    path = d / "recheck.txt"
    path.write_text(compare(rows, done), encoding="utf-8")
    return path


# --- 見比べ ---
def _plain(s: str) -> str:
    """違いを見るための形。句読点・空白・言いよどみ・全角と半角の違いは、違いに数えない。"""
    s = _FILLER.sub("", unicodedata.normalize("NFKC", s).casefold())
    return "".join(c for c in s if unicodedata.category(c)[0] not in "PZS")


def _same(a: str, b: str) -> bool:
    a, b = _plain(a), _plain(b)
    return a == b or bool(_NOD.fullmatch(a) and _NOD.fullmatch(b))


def compare(rows: list[dict], again: dict[int, str]) -> str:
    out, diff = [], 0
    for r in rows:
        new = again.get(r["n"])
        head = r["line"][: len(r["line"]) - len(r["text"])].rstrip()
        if new is None or _same(new, r["text"]):
            out.append(f"{r['n']} {r['line']}")
        elif not new:
            out.append(f"{r['n']} {r['line']}{NO_TEXT}")
        else:
            diff += 1
            out += [f"{r['n']} {head}", f"    会議中: {r['text']}", f"    聞き直し: {new}"]
    return f"# 違う行は {diff} / {len(rows)}。1 行だけの所は、どちらも同じだった。\n" + "\n".join(out) + "\n"


# --- 直す ---
def parse_fix(text: str, rows: list[dict], again: dict[int, str]) -> dict[int, tuple[str, str]]:
    """fix.txt を読む。1 行に 1 発言で、書かなかった行は会議中のまま残る。

      12 =                          聞き直しの文字にする
      15 来週の定例は、水曜に        この文にする
      18 資料は Figma に # チャットの表記   「 # 」のあとは根拠（一覧に載る）
    """
    by_n = {r["n"]: r for r in rows}
    fix: dict[int, tuple[str, str]] = {}
    bad = []
    for i, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.startswith("#"):
            continue
        m = re.match(r"^\s*(\d+)\s+(.+)$", raw)
        n = int(m.group(1)) if m else 0
        body, _, why = (m.group(2) if m else "").partition(" # ")
        body = body.strip()
        if not m or not body:
            bad.append(f"{i} 行目: 「<行番号> =」か「<行番号> <直した文>」の形でない: {raw[:40]}")
        elif n not in by_n or by_n[n]["stream"] == "mark":
            bad.append(f"{i} 行目: {n} は発言の行でない")
        elif n in fix:
            bad.append(f"{i} 行目: {n} が 2 回ある")
        elif body == "=" and not again.get(n):
            bad.append(f"{i} 行目: {n} には聞き直しの文字が無い")
        else:
            fix[n] = (again[n], why.strip() or "聞き直し") if body == "=" else (body, why.strip() or "見比べ")
    if bad:
        raise Stop("fix.txt を直してからもう 1 度動かす（まだ何も書いていない）\n" + "\n".join(bad))
    return fix


def apply(cfg: Config, folder: str) -> str:
    d = meeting_dir(cfg, folder)
    if not (d / "fix.txt").exists():
        raise Stop("fix.txt が無い。recheck.txt を読んで、直す行を fix.txt に書いてから動かす")
    rows = read_lines(d)
    fix = parse_fix((d / "fix.txt").read_text(encoding="utf-8-sig"), rows, read_done(d))
    lines, changed = [], []
    for r in rows:
        new, why = fix.get(r["n"], (r["text"], ""))
        if new == r["text"]:
            lines.append(r["line"])
            continue
        head = r["line"][: len(r["line"]) - len(r["text"])]
        lines.append(head + new)
        changed.append(f"- {r['n']} {head.rstrip()} {r['text']}\n  → {new}（{why}）")
    (d / "record_fixed.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (d / "fixes.md").write_text(f"# 聞き直して直した所（{len(changed)} / {len(rows)} 行）\n\n" + "\n".join(changed or ["なし"]) + "\n", encoding="utf-8")
    before = d / "minutes_before_recheck.md"
    if (d / "minutes.md").exists() and not before.exists():
        shutil.copy2(d / "minutes.md", before)
    return f"直した行: {len(changed)} / {len(rows)}。record_fixed.txt と fixes.md を書いた"
