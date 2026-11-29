#!/usr/bin/env bash
# Turn a narration script (.txt) into a normalised mp3 with piper.
#
#   scripts/audio-summary.sh summaries/2026-11-26-ui-loop.txt
#   PLAY=0 scripts/audio-summary.sh x.txt      # generate only, do not open a player
#   VOICE=~/.local/share/piper-voices/de_DE-thorsten-medium.onnx scripts/audio-summary.sh x.txt
#
# Voice engines, best first:
#   1. **Kokoro** (82M, Apache-2.0) — natural prosody, offline, needs a 340 MB
#      one-time download (scripts/kokoro-tts.py). This is the default; the voice
#      is picked with KOKORO_VOICE (af_heart, am_michael, bm_george, bf_emma…).
#   2. **piper** — much smaller, still far better than espeak, kept as fallback so
#      the script works on a machine without the Kokoro models.
# Why loudnorm: a summary is usually played from a phone while walking, where
# quiet passages vanish.
set -euo pipefail

SCRIPT="${1:?usage: audio-summary.sh <narration.txt> [out.mp3]}"
OUT="${2:-${SCRIPT%.txt}.mp3}"
VOICE="${VOICE:-$HOME/.local/share/piper-voices/en_US-lessac-medium.onnx}"
PIPER="${PIPER:-$HOME/.local/share/piper-venv/bin/piper}"
KOKORO_PY="${KOKORO_PY:-$HOME/.local/share/kokoro-venv/bin/python}"
KOKORO_MODELS="${KOKORO_MODELS:-$HOME/.local/share/kokoro-models}"
KOKORO_VOICE="${KOKORO_VOICE:-af_heart}"
KOKORO_SPEED="${KOKORO_SPEED:-1.0}"
ENGINE="${ENGINE:-auto}"

[ -f "$SCRIPT" ] || { echo "no such script: $SCRIPT" >&2; exit 1; }
command -v ffmpeg >/dev/null || { echo "ffmpeg missing" >&2; exit 1; }

use_kokoro=0
if [ "$ENGINE" = "kokoro" ] || { [ "$ENGINE" = "auto" ] \
        && [ -x "$KOKORO_PY" ] && [ -s "$KOKORO_MODELS/kokoro-v1.0.onnx" ]; }; then
    use_kokoro=1
fi
if [ "$use_kokoro" = "0" ]; then
    [ -x "$PIPER" ] || { echo "no TTS engine: install kokoro (scripts/kokoro-tts.py) or piper" >&2; exit 1; }
    [ -f "$VOICE" ] || { echo "voice missing at $VOICE" >&2; exit 1; }
fi

tmp="$(mktemp --suffix=.wav)"
trap 'rm -f "$tmp"' EXIT

if [ "$use_kokoro" = "1" ]; then
    KOKORO_VOICE="$KOKORO_VOICE" KOKORO_SPEED="$KOKORO_SPEED" \
        "$KOKORO_PY" "$(dirname "$0")/kokoro-tts.py" "$SCRIPT" "$tmp" \
        "$KOKORO_VOICE" "$KOKORO_SPEED" >/dev/null
else
    # 1.05 length scale: piper's default is a touch quick for technical content.
    "$PIPER" -m "$VOICE" -f "$tmp" --length-scale 1.05 --sentence-silence 0.35 <"$SCRIPT"
fi

ffmpeg -y -loglevel error -i "$tmp" \
       -af "loudnorm=I=-16:TP=-1.5:LRA=11" \
       -codec:a libmp3lame -b:a 96k "$OUT"

dur="$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$OUT")"
printf '%s  (%s s, %s)\n' "$OUT" "${dur%%.*}" "$(du -h "$OUT" | cut -f1)"

# Open it in the desktop player so only "play" is left to press. Skipped when
# there is no graphical session (an overnight loop, ssh, cron) or PLAY=0.
if [ "${PLAY:-1}" != "0" ] && [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ] \
        && command -v xdg-open >/dev/null 2>&1; then
    (xdg-open "$OUT" >/dev/null 2>&1 &) || true
    printf 'opened in %s\n' "$(xdg-mime query default audio/mpeg 2>/dev/null || echo 'the default player')"
fi
