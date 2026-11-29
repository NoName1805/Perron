#!/usr/bin/env python3
"""Kokoro TTS — the voice behind the audio summaries.

    kokoro-tts.py <text-file> <out.wav> [voice] [speed]

Kokoro (82M params, Apache-2.0) sounds markedly more natural than piper's medium
voices at the same "runs offline on a CPU" constraint, which is why it replaced
piper as the default in scripts/audio-summary.sh. Needs:
  ~/.local/share/kokoro-venv        (pip install kokoro-onnx soundfile)
  ~/.local/share/kokoro-models/     kokoro-v1.0.onnx + voices-v1.0.bin
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import soundfile as sf
from kokoro_onnx import Kokoro

MODELS = Path(os.environ.get("KOKORO_MODELS", Path.home() / ".local/share/kokoro-models"))
# af_heart is Kokoro's flagship female voice; am_michael / bm_george are the male
# ones that read technical text well. All are English.
VOICES = ("af_heart", "af_bella", "am_michael", "am_fenrir", "bm_george", "bf_emma")


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    text = Path(sys.argv[1]).read_text(encoding="utf-8").strip()
    out = sys.argv[2]
    voice = sys.argv[3] if len(sys.argv) > 3 else os.environ.get("KOKORO_VOICE", "af_heart")
    speed = float(
        sys.argv[4] if len(sys.argv) > 4 else os.environ.get("KOKORO_SPEED", "1.0")
    )
    if voice not in VOICES:
        print(f"unknown voice {voice!r}; know {VOICES}", file=sys.stderr)
        return 2

    kokoro = Kokoro(str(MODELS / "kokoro-v1.0.onnx"), str(MODELS / "voices-v1.0.bin"))
    samples, sample_rate = kokoro.create(text, voice=voice, speed=speed, lang="en-us")
    sf.write(out, samples, sample_rate)
    print(f"{out}  ({len(samples) / sample_rate:.0f}s, {voice})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
