#!/usr/bin/env bash
# Convert recorded prompts (mp3, m4a, wav, ogg... from a phone or studio) into
# the 48 kHz mono 16-bit WAV that LiveKit plays without resampling.
#
#   scripts/convert-prompts.sh <input folder> [output folder]
#
# The input folder mirrors the prompt paths in build/PROMPTS.md, e.g.
#   recordings/custom/sector14/hi/welcome.m4a  ->  prompts/custom/sector14/hi/welcome.wav
# Output defaults to prompts/ in this repo; the agent mounts it read-only.
# Leading/trailing silence is trimmed and loudness normalised.
set -euo pipefail

IN="${1:?usage: convert-prompts.sh <input folder> [output folder]}"
IN="${IN%/}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${2:-$REPO/prompts}"
command -v ffmpeg >/dev/null || { echo "needs ffmpeg" >&2; exit 1; }

n=0
while IFS= read -r -d '' src; do
  rel="${src#"$IN"/}"
  dst="$OUT/${rel%.*}.wav"
  mkdir -p "$(dirname "$dst")"
  ffmpeg -nostdin -loglevel error -y -i "$src" \
    -af "silenceremove=start_periods=1:start_threshold=-50dB,areverse,silenceremove=start_periods=1:start_threshold=-50dB,areverse,loudnorm=I=-18:TP=-2" \
    -ar 48000 -ac 1 -sample_fmt s16 "$dst"
  n=$((n + 1))
  echo "  $rel -> ${dst#"$OUT"/}"
done < <(find "$IN" -type f \( -iname '*.wav' -o -iname '*.mp3' -o -iname '*.m4a' -o -iname '*.ogg' -o -iname '*.opus' -o -iname '*.aac' \) -print0)

chmod -R a+rX "$OUT" 2>/dev/null || true
echo "$n prompt(s) converted into $OUT"
