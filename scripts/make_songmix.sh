#!/usr/bin/env bash
# Build "songmix.mp4" (3:00) for the P06 songs-vs-dialogue check, from openly licensed media in
# DEST (see fetch_test_media.sh for licences):
#   0:00-1:00  Sintel 1:40-2:40   dialogue with the shaman, ambience
#   1:00-2:00  Sintel 3:10-4:10 picture + "Votre Toast" 0:20-1:20 (a sung aria with orchestra)
#   2:00-3:00  Tears of Steel 7:40-8:40   gunfire, explosions, shouting
set -euo pipefail
DEST=${1:?usage: make_songmix.sh DEST_DIR}
OUT="$DEST/songmix.mp4"
[[ -f "$OUT" ]] && { echo "✓ songmix.mp4 already present"; exit 0; }
for f in Sintel.2010.1080p.mkv tears_of_steel_720p.mov votre_toast_usaf.mp3; do
  [[ -f "$DEST/$f" ]] || { echo "✗ $f missing (run fetch_test_media.sh --full --audio)" >&2; exit 1; }
done
V='scale=1280:544:force_original_aspect_ratio=decrease,pad=1280:544:(ow-iw)/2:(oh-ih)/2,fps=24,format=yuv420p,setsar=1'
A='aresample=48000,aformat=channel_layouts=stereo'
ffmpeg -v error -y \
  -ss 100 -t 60 -i "$DEST/Sintel.2010.1080p.mkv" \
  -ss 190 -t 60 -i "$DEST/Sintel.2010.1080p.mkv" \
  -ss 20 -t 60 -i "$DEST/votre_toast_usaf.mp3" \
  -ss 460 -t 60 -i "$DEST/tears_of_steel_720p.mov" \
  -filter_complex "[0:v]$V[v0];[1:v]$V[v1];[3:v]$V[v3];[0:a]$A[a0];[2:a]$A,volume=0.9[a2];[3:a]$A[a3];[v0][a0][v1][a2][v3][a3]concat=n=3:v=1:a=1[v][a]" \
  -map "[v]" -map "[a]" -c:v libx264 -preset veryfast -crf 23 -c:a aac -b:a 160k \
  -movflags +faststart "$OUT.part.mp4"
mv "$OUT.part.mp4" "$OUT"
echo "✓ songmix.mp4 built"
