"""速記係の設定。%USERPROFILE%\\.kikimimi\\config.toml があれば読み、無い項目は既定値にする。"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

HOME = Path.home() / ".kikimimi"
REPO = Path(__file__).resolve().parents[1]


@dataclass
class Config:
    port: int = 8765
    meetings_dir: Path = REPO / "meetings"
    models_dir: Path = HOME / "models"
    # マイクの行に付ける名前。空なら、拡張が読んだ自分の表示名、それも無ければ「自分」
    self_name: str = ""
    asr_threads: int = 2
    # 会議のあとの聞き直し（recheck）に使うスレッドの数。0 なら 4（CPU が少ない PC では、その半分）
    recheck_threads: int = 0
    # 音を取る装置の名前（一部でよい）。空なら Windows の既定の装置。
    # Meet の設定で、スピーカーを Windows の既定と違う物にしているときは loopback_device にその名前を書く
    loopback_device: str = ""
    mic_device: str = ""
    # 音声ファイルを消すまでの日数（会議が終わってから）
    keep_audio_days: int = 30
    # Discord の開発者アプリ（docs/discord.md の「最初の 1 回の準備」）。空なら Discord は見張らない
    discord_client_id: str = ""
    discord_client_secret: str = ""
    # 手で始めた会議（Meet 用の拡張も Discord のアドオンも通らない会話）を、この分数だれも話さなければ終える。
    # 終わりを伝え忘れても、マイクを取り続けないようにするため。0 なら終えない
    manual_idle_end_min: int = 30
    # 1 発言の区切り
    min_silence_sec: float = 0.5
    max_speech_sec: float = 20.0

    @property
    def parakeet_dir(self) -> Path:
        return self.models_dir / "parakeet-ja"

    @property
    def recheck_dir(self) -> Path:
        return self.models_dir / "qwen3-asr-1.7b"

    @property
    def vad_model(self) -> Path:
        return self.models_dir / "silero_vad.onnx"


def load() -> Config:
    cfg = Config()
    path = HOME / "config.toml"
    if path.exists():
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        for k, v in data.items():
            if hasattr(cfg, k):
                cur = getattr(cfg, k)
                setattr(cfg, k, Path(v).expanduser() if isinstance(cur, Path) else type(cur)(v))
    return cfg
