#!/usr/bin/env bash
# Download real, openly licensed test media into backend/tests/fixtures/downloaded/ (gitignored).
#
#   scripts/fetch_test_media.sh          # the tiny clip used by the test suite (~4 MB)
#   scripts/fetch_test_media.sh --full   # also the full short film for end-to-end runs (~1.1 GB)
#   scripts/fetch_test_media.sh --audio  # P06 audio checks: Tears of Steel (372 MB), a public-domain
#                                        # aria, and the "songmix" composite (needs --full too)
#
# Licenses: Sintel and Tears of Steel, © copyright Blender Foundation | durian.blender.org /
# mango.blender.org, Creative Commons Attribution 3.0 (CC BY 3.0,
# https://creativecommons.org/licenses/by/3.0/). "Votre Toast" (Bizet, Carmen) by the Singing
# Sergeants, US Air Force Band: a US Government work, public domain (Wikimedia Commons).
# See backend/tests/fixtures/README.md.
set -euo pipefail

DEST="$(cd "$(dirname "$0")/.." && pwd)/backend/tests/fixtures/downloaded"
mkdir -p "$DEST"

fetch() { # url file expected_hash algo
  local url=$1 file=$2 want=$3 algo=$4 got
  if [[ -f "$DEST/$file" ]]; then
    echo "✓ $file already present"
  else
    echo "↓ $file"
    curl -fL --retry 3 --progress-bar -o "$DEST/$file.part" "$url"
    mv "$DEST/$file.part" "$DEST/$file"
  fi
  if [[ $algo == sha256 ]]; then got=$(shasum -a 256 "$DEST/$file" | cut -d' ' -f1)
  elif [[ $algo == sha1 ]]; then got=$(shasum -a 1 "$DEST/$file" | cut -d' ' -f1)
  else got=$(md5 -q "$DEST/$file" 2>/dev/null || md5sum "$DEST/$file" | cut -d' ' -f1); fi
  if [[ "$got" != "$want" ]]; then
    echo "✗ $file: $algo mismatch (got $got, want $want); deleting" >&2
    rm -f "$DEST/$file"
    exit 1
  fi
  echo "✓ $file verified ($algo)"
}

# Sintel trailer, 480p H.264/AAC, 52 s.
fetch https://download.blender.org/durian/trailer/sintel_trailer-480p.mp4 \
  sintel_trailer-480p.mp4 b670602fa00934ca27c4351bb0efe7ea7a07fae57284e44226025eeed7c51254 sha256

if [[ " $* " == *" --full "* ]]; then
  # Sintel (2010), 1080p MKV, 14:48, with embedded subtitle tracks. md5 from download.blender.org.
  fetch https://download.blender.org/durian/movies/Sintel.2010.1080p.mkv \
    Sintel.2010.1080p.mkv 89b52d27a509629dbbdf22bb69a8250f md5
fi

if [[ " $* " == *" --audio "* ]]; then
  # Tears of Steel (2012), 720p MOV, 12:14: dialogue, gunfire, explosions, score.
  fetch https://download.blender.org/demo/movies/ToS/tears_of_steel_720p.mov \
    tears_of_steel_720p.mov efa9062d9cdb7a338e40ad530dfdf234806743f29ae6a1a136b97ece4e588e8f sha256
  # "Votre Toast" (the Toreador Song), sung with orchestra: public domain (USAF Band).
  fetch "https://upload.wikimedia.org/wikipedia/commons/4/4b/%22Votre_Toast%22_from_Carmen_-_Singing_Sergeants_-_United_States_Air_Force_Band.mp3" \
    votre_toast_usaf.mp3 3ac9ee5a001331effbcdc4101bd53b7bd1ad26ef sha1
  "$(dirname "$0")/make_songmix.sh" "$DEST"
fi
