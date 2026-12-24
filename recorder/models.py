"""速記係が使うモデルを %USERPROFILE%\\.kikimimi\\models に取ってくる（sherpa-onnx の配布物）。

  python -m recorder setup             会議中の文字起こしに使う物（約 650 MB）
  python -m recorder setup --recheck   会議のあとの聞き直しに使う物（約 4.4 GB。使う人だけ）

もう有る物は取らない。ほかの道具のモデルの置き場とは共有しない。
"""
from __future__ import annotations

import hashlib
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from .config import Config

_SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models"
PARAKEET = f"{_SHERPA}/sherpa-onnx-nemo-parakeet-tdt_ctc-0.6b-ja-35000-int8.tar.bz2"
VAD = f"{_SHERPA}/silero_vad.onnx"
# この置き場のファイルは、同じ名前のまま中身を差し替えられる。試した物と同じかを SHA-256 で確かめる（2026-12-24 の値）
PARAKEET_SHA = "4b0a800ef29f4f4c8667339bf6f60d5bfdc2852ddc9dc5741aea65b6f8d1306b"
VAD_SHA = "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"

# Qwen3-ASR 1.7B を sherpa-onnx 用に書き出した物（Apache-2.0。Qwen と k2-fsa の公式ではない）。
# 中身が変わらないように版を決め、ファイルごとに SHA-256 で確かめる（この版の manifest.json の値）
RECHECK = "https://huggingface.co/solavr/sherpa-onnx-qwen3-asr-1.7B-int8/resolve/455608654fe097e55cc9ecac65fd83e53d2347c1"
RECHECK_FILES = {
    "conv_frontend.onnx": "04e7cf82516a445c3dfb7d9662ca3231afb8220c14116c7cec83aedb0f3a8fd7",
    "encoder.int8.onnx": "d4a47f8aef45649486db25a12880e50a4844fe107f4f59adfee79170875c0b7f",
    "decoder.int8.onnx": "5873c56e5431830065bbc7814fe64e65608cb83c60cd346b0649524d0731db37",
    "decoder.int8.onnx.data": "92bdbc584e1bc4657cdb4de4cad10f336082a754a0e9ce52acab2f9050a88b20",
    "tokenizer/vocab.json": "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
    "tokenizer/merges.txt": "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
    "tokenizer/tokenizer_config.json": "4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c",
}


def _download(url: str, dst: Path, sha256: str) -> None:
    """取ったファイルの中身を確かめてから置く（途中で切れた物や、差し替わった物を、有る物と取り違えないように）。"""
    print(f"取っています: {url}", flush=True)
    part = dst.with_name(dst.name + ".part")
    with urllib.request.urlopen(url, timeout=60) as r, part.open("wb") as f:
        shutil.copyfileobj(r, f, length=1 << 20)
    with part.open("rb") as f:
        got = hashlib.file_digest(f, "sha256").hexdigest()
    if got != sha256:
        part.unlink()
        raise SystemExit(f"取ったファイルの中身が、確かめた物と違う: {dst.name}。もう 1 度動かすと取り直す。何度も同じなら、配布元で中身が替わっている")
    part.replace(dst)


def setup(cfg: Config) -> None:
    cfg.models_dir.mkdir(parents=True, exist_ok=True)
    if cfg.vad_model.exists():
        print(f"有る: {cfg.vad_model}")
    else:
        _download(VAD, cfg.vad_model, VAD_SHA)
    want = [cfg.parakeet_dir / "model.int8.onnx", cfg.parakeet_dir / "tokens.txt"]
    if all(p.exists() for p in want):
        print(f"有る: {cfg.parakeet_dir}")
        return
    with tempfile.TemporaryDirectory() as td:
        arc = Path(td) / "parakeet.tar.bz2"
        _download(PARAKEET, arc, PARAKEET_SHA)
        with tarfile.open(arc) as tf:
            tf.extractall(td, filter="data")
        src = next(Path(td).glob("sherpa-onnx-nemo-parakeet-*"))
        cfg.parakeet_dir.mkdir(parents=True, exist_ok=True)
        for p in want:
            shutil.copy2(src / p.name, p)
    print(f"置いた: {cfg.parakeet_dir}")


def recheck_missing(cfg: Config) -> list[str]:
    """聞き直し用のモデルのうち、まだ無いファイル。取っている途中の物（.part）は、無い物に数える。"""
    return [n for n in RECHECK_FILES if not (cfg.recheck_dir / n).exists()]


def setup_recheck(cfg: Config) -> None:
    """無いファイルだけを取る。"""
    for name in recheck_missing(cfg):
        dst = cfg.recheck_dir / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        _download(f"{RECHECK}/{name}", dst, RECHECK_FILES[name])
    print(f"有る: {cfg.recheck_dir}")
