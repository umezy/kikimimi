"""1 つの会議の記録。2 本の音を、発言ごとに区切り、Parakeet で文字にし、名前を付けて 1 行ずつ書く。

会議のフォルダに置く物:
  meeting.json      会議名・参加者・始まりと終わりの時刻・書き方（mode: meeting 会議 / chat 雑談）・
                    連絡係の間隔（every: 15 / 30 / 60 秒。要点のページで選ばれたときだけ）・
                    予定表で招かれていた人（invited。会議用のセッションが、手で始めるときに予定表から取れたときだけ）
  record.txt        1 発言 1 行（[分:秒] 名前: 文）。会議用のセッションが読む
  record.jsonl      同じ発言を、時刻（ミリ秒。written_ms は書いた時刻）と音の種類つきで
  speakers.jsonl    拡張が読んだ「話している人」
  skipped.jsonl     記録に書かなかった音（Discord の効果音らしい短い音）
  participants.jsonl / health.jsonl
  mic.flac / others.flac   自分の音・相手の音（会議が終わってから 30 日で消す）
  ended             「終わった」合図（速記係が置く）
  now.md / todo.md / past.md   会議中の要点の部品（会議用のセッションが書く。recorder/notes.py）
  notes.md          会議中の要点（速記係が部品から組み立てる）
  minutes.md        議事録（会議用のセッションが書く）
  recheck.txt・record_fixed.txt・fixes.md ほか   頼まれて聞き直したときだけできる（recorder/recheck.py）
"""
from __future__ import annotations

import gc
import json
import queue
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

from .audio import SR, FileSource, LiveSource, default_output_id
from .config import Config

GAP_FILL_SEC = 0.3  # 時計よりこれ以上遅れたら、無音を詰める
SPEAKER_HOLD_MS = 3000  # 「話している人」の知らせが途切れても、この間は続いているとみなす
NAME_SLACK_MS = 400  # 名前の表示と音のずれを見込む幅
# 印が発言の長さのこの割合より短くしか重ならなければ、その人の名前を付けずに「相手」にする。
# 印の読めない人が話している間に、ほかの人の相づちの印だけが届くと、相づちの人の名前が付くため。
# 2 つの値は、別の文字起こしと照らして選んだ（正しい名前 60 → 58 行、間違った名前 50 → 10 行）
NAME_MIN_SHARE = 0.7
OUTPUT_CHECK_SEC = 2.0  # 既定の出力装置が変わっていないかを見る間隔
OUTPUT_RETRY_SEC = 10.0  # 新しい装置を開けなかったときに、次に試すまで
# Discord の会議で、誰も「話し始めた」になっていない時間の、これより短い相手の音は書かない
# （通話に入った・人が出入りしたときの効果音が「うん」などと文字になるため）
DISCORD_STRAY_SOUND_SEC = 1.0
# 自分の発言は続いているのに、相手の音がこの秒数まったく届かなければ、注意を残す（音の出力先が違うと、
# 相手の行だけが増えない。「話している人」が届かない会議では、ほかに気づく手がかりが無い）
OTHERS_SILENT_SEC = 120
OTHERS_SILENT_MIC_LINES = 3  # その間に、自分の発言がこれだけあったら
OTHERS_SILENT_AGAIN_SEC = 600  # 同じ注意を次に出すまで
MARK_NAME = "★メモ"  # ユーザーが要点のページで付けた印とメモの行の名前（発言ではない）
# 「話している人」と、会議の終わりを知らせてくる物（アドオン）。ほかの platform は、会議用のセッションが手で始めた会議
NAMED_PLATFORMS = ("meet", "discord")
INVITED_MAX = 20  # 予定表で招かれていた人として残す人数


def invited_names(v) -> list[str]:
    """予定表で招かれていた人の名前。メールアドレス・空・長すぎる物・同じ名前は外し、INVITED_MAX 人まで。"""
    out: list[str] = []
    for x in v if isinstance(v, list) else []:
        s = x.strip() if isinstance(x, str) else ""
        if s and "@" not in s and len(s) <= 40 and s not in out:
            out.append(s)
    return out[:INVITED_MAX]


def now_ms() -> int:
    return int(time.time() * 1000)


class Engine:
    """Silero VAD の設定と、Parakeet の認識器。

    認識器は会議の間だけ持つ。持っている間は約 0.7 GB、
    手放すと速記係全体で約 60 MB に戻る。読み込みは約 2 秒で、裏で読むので会議の始まりの返事は待たせない。
    読み込みが終わるまでの発言は、終わってから文字にする（音は先に取り始めているので落ちない）。
    """

    LOAD_WAIT_SEC = 120

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.lock = threading.Lock()  # 認識器を使う・持つ・手放すときの排他
        self.users = 0  # いま認識器を要る会議の数（会議を切り替えるときに一瞬 2 になる）
        self.recognizer = None
        self.loader: threading.Thread | None = None
        self.ready = threading.Event()
        self.load_error = ""

    def check_files(self) -> list[str]:
        """速記係の起動のときに、モデルのファイルが揃っているかだけを見る（読み込みは会議が始まってから）。"""
        d = self.cfg.parakeet_dir
        return [str(p) for p in (d / "model.int8.onnx", d / "tokens.txt", self.cfg.vad_model) if not p.exists()]

    def acquire(self) -> None:
        """会議が始まるときに呼ぶ。まだ持っていなければ、裏で読み込み始めてすぐ戻る。"""
        with self.lock:
            self.users += 1
            if self.recognizer is not None or (self.loader and self.loader.is_alive()):
                return
            self.ready.clear()
            self.load_error = ""
            self.loader = threading.Thread(target=self._load, daemon=True, name="kikimimi-load")
            self.loader.start()

    def _load(self) -> None:
        import sherpa_onnx

        t0 = time.time()
        r, err = None, ""
        try:
            d = self.cfg.parakeet_dir
            r = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
                model=str(d / "model.int8.onnx"),
                tokens=str(d / "tokens.txt"),
                num_threads=self.cfg.asr_threads,
                sample_rate=SR,
            )
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        with self.lock:
            self.load_error = err
            # 読み込んでいる間に会議が終わっていたら、持たずに捨てる
            self.recognizer = r if self.users > 0 else None
            self.ready.set()
        print(f"文字起こしのモデル: {'読み込んだ' if r is not None and not err else '読み込めなかった ' + err}（{time.time() - t0:.1f} 秒）", flush=True)

    def release(self) -> None:
        """会議が終わり、その会議の音を全部文字にしたあとで呼ぶ。要る会議が無くなったら手放す。"""
        with self.lock:
            self.users = max(0, self.users - 1)
            if self.users or self.recognizer is None:
                return
            self.recognizer = None
            self.ready.clear()
        gc.collect()
        print("文字起こしのモデル: 手放した", flush=True)

    def state(self) -> str:
        """/api/status 用: loaded（持っている）・loading（読み込み中）・off（手放している）・error（読み込めなかった）。"""
        with self.lock:
            if self.recognizer is not None:
                return "loaded"
            if self.loader and self.loader.is_alive():
                return "loading"
            return "error" if self.load_error else "off"

    def new_vad(self):
        import sherpa_onnx

        c = sherpa_onnx.VadModelConfig()
        c.silero_vad.model = str(self.cfg.vad_model)
        c.silero_vad.min_silence_duration = self.cfg.min_silence_sec
        c.silero_vad.min_speech_duration = 0.25
        c.silero_vad.max_speech_duration = self.cfg.max_speech_sec
        c.sample_rate = SR
        return sherpa_onnx.VoiceActivityDetector(c, buffer_size_in_seconds=self.cfg.max_speech_sec * 3)

    def transcribe(self, samples: np.ndarray) -> str:
        if not self.ready.wait(self.LOAD_WAIT_SEC):
            raise RuntimeError("文字起こしのモデルの読み込みが終わらない")
        with self.lock:
            r = self.recognizer
            if r is None:
                raise RuntimeError(f"文字起こしのモデルを読み込めなかった（{self.load_error}）" if self.load_error else "文字起こしのモデルを手放したあとに音が届いた")
            s = r.create_stream()
            s.accept_waveform(SR, samples)
            r.decode_stream(s)
            return s.result.text.strip()


class StreamWorker(threading.Thread):
    """1 本の音（mic か others）を受け、区切って文字にする。"""

    def __init__(self, meeting: "Meeting", kind: str):
        super().__init__(daemon=True, name=f"kikimimi-{kind}")
        self.m = meeting
        self.kind = kind
        self.q: queue.Queue = queue.Queue()
        self.vad = meeting.engine.new_vad()
        self.window = 512
        self.fed = 0  # VAD に渡した音の数（= 会議の始まりからの位置）
        self.pending = np.zeros(0, dtype=np.float32)
        self.flac = None
        self.stopped = threading.Event()
        self.last_audio_t = 0.0  # 声らしい大きさの音が最後に届いた時刻

    def push(self, chunk: np.ndarray, t: float) -> None:
        self.q.put((chunk, t))

    def run(self) -> None:
        import soundfile as sf

        self.flac = sf.SoundFile(str(self.m.dir / f"{self.kind}.flac"), "w", SR, 1, format="FLAC")
        try:
            while True:
                item = self.q.get()
                if item is None:
                    # 会議の終わりまで無音を詰め、2 本の音の長さをそろえる（ループバックは無音の間は何も来ない）
                    rest = int((time.time() - self.m.t0) * SR) - (self.fed + len(self.pending))
                    self._silence(rest)
                    break
                chunk, t = item
                if chunk.size and float(np.sqrt(np.mean(chunk * chunk))) > 0.003:
                    self.last_audio_t = t
                expected = int((t - self.m.t0) * SR) - len(chunk)
                gap = expected - (self.fed + len(self.pending))
                if gap > GAP_FILL_SEC * SR:
                    self._silence(gap)
                self._feed(chunk)
            self.vad.flush()
            self._drain()
        finally:
            self.flac.close()
            self.stopped.set()

    def _silence(self, n: int) -> None:
        """無音を n 個詰める。長い無音を一度に作らないよう 10 秒ずつ。"""
        step = SR * 10
        while n > 0:
            k = min(n, step)
            self._feed(np.zeros(k, dtype=np.float32))
            n -= k

    def _feed(self, x: np.ndarray) -> None:
        self.flac.write(x)
        buf = np.concatenate([self.pending, x])
        n = len(buf) // self.window * self.window
        for i in range(0, n, self.window):
            self.vad.accept_waveform(buf[i : i + self.window])
        self.fed += n
        self.pending = buf[n:]
        self._drain()

    def _drain(self) -> None:
        while not self.vad.empty():
            seg = self.vad.front
            start = seg.start / SR
            samples = np.array(seg.samples, dtype=np.float32)
            self.vad.pop()
            try:
                text = self.m.engine.transcribe(samples)
            except Exception as e:  # 1 発言の失敗で止めない
                self.m.log_health("asr_error", str(e))
                continue
            if text:
                self.m.add_utterance(self.kind, start, start + len(samples) / SR, text)

    def finish(self) -> None:
        self.q.put(None)


class Meeting:
    def __init__(self, cfg: Config, engine: Engine, info: dict, test_audio: Path | None = None):
        self.cfg = cfg
        self.engine = engine
        self.code = info.get("code", "")
        self.info = dict(info)
        self.t0 = time.time()
        self.dir = self._make_dir(info.get("platform", "meet"))
        self.lock = threading.Lock()
        self.speakers: list[tuple[int, list[str]]] = []
        self.participants: list[str] = list(info.get("participants") or [])
        # 予定表で招かれていた人は、会議に入っていると分かった人（participants）と分けて持つ。
        # participants に 1 人だけ入れると、相手の行がぜんぶその人の名前になるため
        if "invited" in info:
            self.info["invited"] = invited_names(info["invited"])
        self.self_display = (info.get("self") or "").strip()
        self.lines = 0
        self.others_segments_without_names = 0
        self.name_warning = False
        self.audio_warning = False
        self.last_speaker_t = 0
        # 手で始めた会議か（名前の手がかりも、終わりの知らせも来ない）
        self.manual = info.get("platform", "meet") not in NAMED_PLATFORMS
        self.last_voice_t = self.t0  # 最後に発言を書いた時刻（手で始めた会議の終え忘れを見つけるため）
        self.mic_line_times: list[float] = []  # 自分の発言を書いた時刻（相手の音が届かないのを見つけるため）
        self.silent_warned_t = 0.0
        self.ended = False
        self.devices = {}
        self.info.update(started_at=datetime.fromtimestamp(self.t0).isoformat(timespec="seconds"), folder=self.dir.name)
        self.info["t0_ms"] = int(self.t0 * 1000)  # 音のファイルの先頭の時刻。聞き直しで、発言の位置を出すのに使う
        self._write_info()
        (self.dir / "record.txt").touch()
        self.workers = {k: StreamWorker(self, k) for k in ("mic", "others")}
        for w in self.workers.values():
            w.start()
        self.test_audio = test_audio
        self.sources = []
        self.src_lock = threading.Lock()  # 音の装置を開く・閉じるときの排他
        self.device_errors: dict[str, str] = {}
        self.others_opened_t = self.t0  # 相手の音の装置を開いた時刻
        self.closing = threading.Event()
        # 設定で出力装置を決めているときと、試しの音を流すときは、既定の装置を追わない
        follow = test_audio is None and not cfg.loopback_device
        output_id = self._output_id() if follow else ""
        self._open_sources(cfg.mic_device)
        if follow:
            threading.Thread(target=self._follow_output, args=(output_id,), daemon=True, name="kikimimi-output").start()

    # --- 音の装置 ---
    def _open_sources(self, mic_device: str) -> bool:
        """マイクと、相手の音の装置を開く。相手の音の装置を開けたら True。"""
        for kind, w in self.workers.items():
            if self.test_audio is not None:
                src = FileSource(self.test_audio / f"{kind}.wav", w.push)
            else:
                src = LiveSource("mic" if kind == "mic" else "loopback", w.push, self.cfg.loopback_device if kind == "others" else mic_device)
            try:
                src.start()
                self.devices[kind] = src.device_name
                self.sources.append(src)
                self.device_errors.pop(kind, None)
            except Exception as e:
                self._stop_source(src)
                if self.device_errors.get(kind) != str(e):  # 開き直しを繰り返す間、同じ失敗は 1 回だけ書く
                    self.device_errors[kind] = str(e)
                    self.log_health(f"{kind}_device_error", str(e))
        self.update_info(devices=self.devices)
        return "others" not in self.device_errors

    def _stop_source(self, src) -> None:
        try:
            src.stop()
        except Exception as e:
            self.log_health("device_stop_error", str(e))

    def _output_id(self) -> str:
        try:
            return default_output_id()
        except Exception as e:
            if self.device_errors.get("output_id") != str(e):
                self.device_errors["output_id"] = str(e)
                self.log_health("output_id_error", str(e))
            return ""

    def _follow_output(self, current: str) -> None:
        """会議の途中で Windows の既定の出力装置が変わったら、相手の音を取る装置も替える。"""
        wait = OUTPUT_CHECK_SEC
        while not self.closing.wait(wait):
            wait = OUTPUT_CHECK_SEC
            new = self._output_id()
            if new == current:
                continue
            if not new:  # 出力装置が無くなった。同じ装置が戻ってきたときも開き直す
                current = ""
                continue
            with self.src_lock:
                if self.ended:
                    return
                before = self.devices.get("others", "")
                # PortAudio は、全部閉じてから開き直さないと装置の一覧を読み直さない。マイクも一度閉じるので、
                # 自分の声が一瞬（1 秒ほど）切れる。マイクは、閉じる前と同じ装置を開く
                sources, self.sources = self.sources, []
                for s in sources:
                    self._stop_source(s)
                ok = self._open_sources(self.cfg.mic_device or self.devices.get("mic", ""))
                if ok:
                    current = new
                    self.others_opened_t = time.time()
                    self.audio_warning = False
                    self.log_health("others_device_changed", f"既定の出力装置が変わったので、相手の音を取る装置を替えた: {before} → {self.devices['others']}")
                else:
                    wait = OUTPUT_RETRY_SEC

    # --- フォルダと書き出し ---
    def _make_dir(self, platform: str) -> Path:
        base = datetime.fromtimestamp(self.t0).strftime("%Y-%m-%d_%H%M") + f"_{platform}"
        d = self.cfg.meetings_dir / base
        i = 2
        while d.exists():
            d = self.cfg.meetings_dir / f"{base}_{i}"
            i += 1
        d.mkdir(parents=True)
        return d

    def _write_info(self) -> None:
        (self.dir / "meeting.json").write_text(json.dumps(self.info, ensure_ascii=False, indent=2), encoding="utf-8")

    def _append(self, name: str, obj) -> None:
        with (self.dir / name).open("a", encoding="utf-8") as f:
            f.write((obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)) + "\n")

    def update_info(self, **kw) -> None:
        """会議名など、始まったときには分からなかった物をあとから書く（Discord の DM の相手の名前など）。"""
        with self.lock:
            self.info.update(kw)
            self._write_info()

    def log_health(self, problem: str, detail: str = "") -> None:
        self._append("health.jsonl", {"t": now_ms(), "problem": problem, "detail": detail})

    # --- 拡張から届く物 ---
    def on_speakers(self, t: int, speaking: list[str]) -> None:
        names = [n for n in speaking if n and not self._is_self(n)]
        with self.lock:
            self.speakers.append((t, names))
            if names:
                self.last_speaker_t = t
        # 相手が話しているのに、相手の音が 30 秒以上届かない → 出力装置が違う
        w = self.workers.get("others")
        if names and w and not self.audio_warning and time.time() - max(w.last_audio_t, self.others_opened_t) > 30:
            self.audio_warning = True
            self.log_health("no_others_audio", f"相手が話しているのに音が届かない。音を取っている装置: {self.devices.get('others', '')}")
        self._append("speakers.jsonl", {"t": t, "speaking": speaking})

    def on_participants(self, t: int, participants: list[str], self_name: str = "") -> None:
        with self.lock:
            self.participants = list(participants)
            if self_name and not self.self_display:
                # 自分の名前は会議の途中で読めることがある。分かったら、それ以後の行と「自分かどうか」の判定に使う
                self.self_display = self_name.strip()
                self.info["self"] = self.self_display
                self._write_info()
        self._append("participants.jsonl", {"t": t, "participants": participants, "self": self_name})

    # --- 名前 ---
    def _is_self(self, name: str) -> bool:
        n = name.strip()
        return bool(n) and (n == self.self_display or n == self.cfg.self_name or n in ("あなた", "You", "自分"))

    def self_name(self) -> str:
        return self.cfg.self_name or self.self_display or "自分"

    def speaker_scores(self, start_ms: int, end_ms: int) -> Counter:
        """その時間に「話している人」に出ていた人ごとの、重なったミリ秒。"""
        lo, hi = start_ms - NAME_SLACK_MS, end_ms + NAME_SLACK_MS
        score: Counter = Counter()
        with self.lock:
            ev = list(self.speakers)
        for i, (t, names) in enumerate(ev):
            t_end = min(ev[i + 1][0] if i + 1 < len(ev) else t + SPEAKER_HOLD_MS, t + SPEAKER_HOLD_MS)
            ov = min(t_end, hi) - max(t, lo)
            if ov > 0:
                for n in names:
                    # 自分の枠が光っていても、相手の音の行には付けない（自分の声は、マイクの行になる）
                    if not self._is_self(n):
                        score[n] += ov
        return score

    def name_for_others(self, start_ms: int, end_ms: int) -> str:
        score = self.speaker_scores(start_ms, end_ms).most_common(1)
        with self.lock:
            parts = [p for p in self.participants if not self._is_self(p)]
        if score and score[0][1] >= (end_ms - start_ms) * NAME_MIN_SHARE:
            return score[0][0]
        if len(parts) == 1:
            return parts[0]
        return "相手"

    # --- 発言 ---
    def add_utterance(self, kind: str, start: float, end: float, text: str) -> None:
        s_ms = int((self.t0 + start) * 1000)
        e_ms = int((self.t0 + end) * 1000)
        self.last_voice_t = time.time()
        if kind == "mic":
            name = self.self_name()
            self._check_others_silent()
        else:
            if self.info.get("platform") == "discord" and end - start < DISCORD_STRAY_SOUND_SEC and not self.speaker_scores(s_ms, e_ms):
                # 人の声ではなく、通話の効果音らしい。記録には書かず、何を外したかだけ残す
                self._append("skipped.jsonl", {"start_ms": s_ms, "end_ms": e_ms, "stream": kind, "text": text, "why": "discord_stray_sound"})
                return
            name = self.name_for_others(s_ms, e_ms)
            if name == "相手":
                self.others_segments_without_names += 1
                # 手で始めた会議は名前が来ないのがふつうなので、注意にしない
                if self.others_segments_without_names >= 3 and not self.name_warning and not self.manual:
                    self.name_warning = True
                    self.log_health("no_names", "相手の発言が 3 つ続けて、名前の手がかり無しで届いた")
            else:
                self.others_segments_without_names = 0
        sec = int(start)
        line = f"[{sec // 60:02d}:{sec % 60:02d}] {name}: {text}"
        with self.lock:
            self._append("record.txt", line)
            self._append("record.jsonl", {"start_ms": s_ms, "end_ms": e_ms, "written_ms": now_ms(), "stream": kind, "name": name, "text": text})
            self.lines += 1

    def _check_others_silent(self) -> None:
        now = time.time()
        self.mic_line_times = [t for t in self.mic_line_times if now - t < OTHERS_SILENT_SEC] + [now]
        w = self.workers.get("others")
        heard = max(w.last_audio_t if w else 0.0, self.others_opened_t)
        if now - heard < OTHERS_SILENT_SEC or len(self.mic_line_times) < OTHERS_SILENT_MIC_LINES:
            return
        if now - self.silent_warned_t < OTHERS_SILENT_AGAIN_SEC:
            return
        self.silent_warned_t = now
        self.log_health("others_silent", f"自分の発言は続いているのに、相手の音が {int(now - heard)} 秒届いていない。音を取っている装置: {self.devices.get('others', '')}")

    def add_mark(self, text: str = "") -> str:
        """ユーザーが要点のページで付けた印とメモを、記録に 1 行で書く。発言ではないので、終え忘れの確認には数えない。"""
        t = time.time()
        sec = int(t - self.t0)
        text = " ".join(str(text).split())[:300] or "（印だけ）"
        line = f"[{sec // 60:02d}:{sec % 60:02d}] {MARK_NAME}: {text}"
        with self.lock:
            self._append("record.txt", line)
            self._append("record.jsonl", {"start_ms": int(t * 1000), "end_ms": int(t * 1000), "written_ms": now_ms(), "stream": "mark", "name": MARK_NAME, "text": text})
            self.lines += 1
        return line

    def audio_ages(self) -> dict:
        """自分・相手の音が、最後に届いてから何秒たったか（1 度も届いていなければ None）。要点のページの印に使う。"""
        now = time.time()
        return {k: (round(now - w.last_audio_t, 1) if w.last_audio_t else None) for k, w in self.workers.items()}

    # --- 終わり ---
    def end(self) -> None:
        with self.src_lock:
            if self.ended:
                return
            self.ended = True
            self.closing.set()
            for s in self.sources:
                self._stop_source(s)
        for w in self.workers.values():
            w.finish()
        for w in self.workers.values():
            w.stopped.wait(timeout=60)
        self.info["ended_at"] = datetime.now().isoformat(timespec="seconds")
        self.info["lines"] = self.lines
        self._write_info()
        (self.dir / "ended").write_text("ended\n", encoding="utf-8")

    def status(self) -> dict:
        return {
            "recording": not self.ended,
            "folder": self.dir.name,
            "code": self.code,
            "title": self.info.get("title", ""),
            "mode": self.info.get("mode", "meeting"),
            "manual": self.manual,
            "lines": self.lines,
            "last_speaker_t": self.last_speaker_t,
            "name_warning": self.name_warning,
            "audio_warning": self.audio_warning,
            "devices": self.devices,
            "participants": len(self.participants),
            "audio": self.audio_ages(),
        }


def cleanup_old_audio(cfg: Config) -> list[Path]:
    """会議が終わってから keep_audio_days を過ぎた音声ファイルを消す。"""
    removed = []
    limit = time.time() - cfg.keep_audio_days * 86400
    if not cfg.meetings_dir.exists():
        return removed
    for f in cfg.meetings_dir.glob("*/*.flac"):
        if (f.parent / "ended").exists() and f.stat().st_mtime < limit:
            f.unlink()
            removed.append(f)
    return removed
