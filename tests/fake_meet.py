"""通しの試し: 作り話の会議を、Windows か Mac の合成音声で音にし、拡張の代わりに速記係へ知らせを送る。

  python tests/fake_meet.py make  <出力フォルダ>   台本から mic.wav・others.wav・timeline.json を作る（音は鳴らさない）
  python tests/fake_meet.py drive <出力フォルダ>   速記係（serve --test-audio <出力フォルダ>）へ、始まり・話している人・終わりを実時間で送る
  python tests/fake_meet.py check <会議のフォルダ>  record.txt の名前が台本どおりかを数える

音は速記係が --test-audio で流すので、スピーカーからは何も鳴らない。声は全員同じ（Windows は Haruka、Mac は Kyoko）なので、名前は拡張の知らせだけで決まる。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from recorder.config import load as load_config  # noqa: E402

SR = 16000
SELF = "鈴木"
CODE = "tst-abcd-efg"
TALK = [
    ("鈴木", "じゃあ始めます。今日は来月の勉強会の会場と、発表の時間の 2 つです。"),
    ("Aさん", "会場は、駅前の会議室と、いつものカフェの 2 か所が空いていました。"),
    ("鈴木", "どちらも 20 人は入れますか。"),
    ("Aさん", "会議室は 30 人まで入れます。カフェは 15 人までです。"),
    ("Bさん", "去年は 18 人来たので、会議室のほうが安心だと思います。"),
    ("鈴木", "じゃあ会場は駅前の会議室にしましょう。予約は来週の月曜までにお願いします。"),
    ("Aさん", "了解です。今週中に予約しておきます。"),
    ("Bさん", "発表は、いまのところ 3 人が手を挙げています。"),
    ("Aさん", "1 人 20 分なら、休憩を入れても 2 時間に収まると思います。"),
    ("鈴木", "じゃあ 3 人で 2 時間、で決めましょう。お知らせは自分がメールで出します。"),
    ("Bさん", "発表の順番も、お知らせに書くといいと思います。"),
    ("鈴木", "順番はまだ決めていないので、次の打ち合わせで決めましょう。今日はここまでです。"),
]
GAP = 0.9

PS = r"""
param([string]$jsonPath, [string]$outDir)
Add-Type -AssemblyName System.Speech
$items = Get-Content -Raw -Encoding UTF8 $jsonPath | ConvertFrom-Json
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SelectVoice('Microsoft Haruka Desktop')
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$i = 0
foreach ($t in $items) { $s.SetOutputToWaveFile((Join-Path $outDir ("u{0:d2}.wav" -f $i)), $fmt); $s.Speak($t); $i++ }
$s.SetOutputToNull()
"""


def tts_windows(td: Path) -> None:
    (td / "talk.json").write_text(json.dumps([t for _, t in TALK], ensure_ascii=False), encoding="utf-8")
    (td / "tts.ps1").write_text(PS, encoding="utf-8-sig")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(td / "tts.ps1"), str(td / "talk.json"), str(td)], check=True)


def make(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        if sys.platform == "darwin":
            for i, (_, text) in enumerate(TALK):
                subprocess.run(["say", "-v", "Kyoko", "-o", str(td / f"u{i:02d}.wav"), "--data-format=LEI16@16000", text], check=True)
        else:
            tts_windows(td)
        clips = [sf.read(str(td / f"u{i:02d}.wav"), dtype="float32")[0] for i in range(len(TALK))]
    t = 2.0  # 会議に入ってから最初の発言まで
    timeline = []
    for (name, text), c in zip(TALK, clips):
        timeline.append({"name": name, "text": text, "start": round(t, 2), "end": round(t + len(c) / SR, 2)})
        t += len(c) / SR + GAP
    total = int((t + 2.0) * SR)
    mic = np.zeros(total, dtype=np.float32)
    others = np.zeros(total, dtype=np.float32)
    for item, c in zip(timeline, clips):
        dst = mic if item["name"] == SELF else others
        s = int(item["start"] * SR)
        dst[s : s + len(c)] += c * 0.8
    sf.write(str(out / "mic.wav"), mic, SR)
    sf.write(str(out / "others.wav"), others, SR)
    (out / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"作った: {len(timeline)} 発言・{total / SR:.0f} 秒 → {out}")


def post(path: str, body: dict) -> dict:
    req = urllib.request.Request(
        os.environ.get("KIKIMIMI_BASE", "http://127.0.0.1:8765") + path, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def drive(out: Path) -> None:
    tl = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
    now = lambda: int(time.time() * 1000)  # noqa: E731
    r = post("/api/meeting/start", {"platform": "meet", "code": CODE, "title": "テストの定例", "url": "https://meet.google.com/" + CODE, "self": SELF, "participants": [SELF, "Aさん", "Bさん"], "t": now()})
    print("start:", r, flush=True)
    t0 = time.time()
    events = []
    for it in tl:
        events.append((it["start"], "speak", it))
        events.append((it["end"], "stop", it))
    events.sort(key=lambda e: e[0])
    speaking: list[str] = []
    next_beat = 0.0
    i = 0
    end_at = tl[-1]["end"] + 3.0
    while time.time() - t0 < end_at:
        el = time.time() - t0
        while i < len(events) and events[i][0] <= el:
            _, kind, it = events[i]
            if kind == "speak":
                speaking = [it["name"]]
            else:
                speaking = []
            post("/api/speakers", {"code": CODE, "t": now(), "speaking": ["あなた" if n == SELF else n for n in speaking]})
            next_beat = el + 2.0
            i += 1
        if speaking and el >= next_beat:
            post("/api/speakers", {"code": CODE, "t": now(), "speaking": ["あなた" if n == SELF else n for n in speaking]})
            next_beat = el + 2.0
        time.sleep(0.05)
    print("end:", post("/api/meeting/end", {"code": CODE, "t": now()}), flush=True)


def check(meeting_dir: Path, timeline_dir: Path) -> None:
    tl = json.loads((timeline_dir / "timeline.json").read_text(encoding="utf-8"))
    rows = [json.loads(x) for x in (meeting_dir / "record.jsonl").read_text(encoding="utf-8").splitlines()]
    rows = [r for r in rows if r.get("stream") != "mark"]  # ページのメモ欄から入れた行は、発言ではないので数えない
    info = json.loads((meeting_dir / "meeting.json").read_text(encoding="utf-8"))
    from datetime import datetime

    t0 = datetime.fromisoformat(info["started_at"]).timestamp()
    # 自分の行には、速記係が設定の self_name を付ける（無ければ拡張が送った名前 = 台本の名前）
    self_name = load_config().self_name or SELF
    ok = 0
    for r in rows:
        mid = (r["start_ms"] + r["end_ms"]) / 2000 - t0
        exp = min(tl, key=lambda it: 0 if it["start"] - 1 <= mid <= it["end"] + 1 else abs(mid - (it["start"] + it["end"]) / 2))
        want = self_name if exp["name"] == SELF else exp["name"]
        good = want == r["name"]
        ok += good
        print(("OK " if good else "NG ") + f"{r['name']:<5} 期待={want:<5} {r['text']}")
    print(f"名前が合った行: {ok}/{len(rows)}（台本は {len(tl)} 発言）")
    lag = sorted((r["written_ms"] - r["end_ms"]) / 1000 for r in rows if "written_ms" in r)
    if lag:
        print(f"発言の終わりから 1 行になるまで: 中央値 {lag[len(lag) // 2]:.1f} 秒・最大 {lag[-1]:.1f} 秒")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    cmd, arg = sys.argv[1], Path(sys.argv[2])
    if cmd == "make":
        make(arg)
    elif cmd == "drive":
        drive(arg)
    elif cmd == "check":
        check(arg, Path(sys.argv[3]))
