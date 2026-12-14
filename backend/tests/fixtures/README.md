# Test media

Nothing here is committed except the scripts. `generated/` and `downloaded/` are gitignored.

## Synthetic clips — `make_clips.py`

`uv run python tests/fixtures/make_clips.py` (the `clips` pytest fixture calls it on its own).
Everything is made with ffmpeg from SMPTE bars or testsrc2 plus a sine tone with 1 kHz beeps (no TTS, no
third-party media). It takes about 1 s, and it rebuilds only when the recipe hash changes.

| File | Video | Audio | Extras | Used for |
|---|---|---|---|---|
| `bars.mkv` | H.264 320×240 25 fps, 6 s | AAC stereo | English SRT subtitle, 2 chapters | subtitles/chapters kept |
| `bars.avi` | MPEG-4 Part 2 | MP3 | — | legacy container |
| `bars.mov` | MJPEG (full-range yuvj) 29.97 fps | PCM | — | range conversion, NTSC rate, deep profile |
| `bars.webm` | VP9 | Opus | — | web container |
| `silent.mp4` | H.264 | none | — | `has_audio = false` path |
| `tone.wav`, `still.png`, `garbage.mp4` | — | — | — | must be rejected as "not a video" |

## Real clip — `scripts/fetch_test_media.sh`

`scripts/fetch_test_media.sh` downloads into `downloaded/` and verifies checksums. You can also run
`make fixtures`.

| File | Size | Checksum | Default |
|---|---|---|---|
| `sintel_trailer-480p.mp4` | about 4.4 MB, 52 s, 854×480 | sha256 `b670602f…c51254` | yes (used by `test_ingest.py`; skipped when absent) |
| `Sintel.2010.1080p.mkv` | 1.18 GB, 14:48, 1920×818, 10 subtitle tracks, 8 chapters | md5 `89b52d27a509629dbbdf22bb69a8250f` | `--full` only (the P03 acceptance run) |

**License:** *Sintel* © copyright Blender Foundation | durian.blender.org, released under
**Creative Commons Attribution 3.0** (https://creativecommons.org/licenses/by/3.0/). The files are
used unmodified as test input. Derived artifacts (proxies, thumbnails) stay in the local data dir
and are never redistributed. Screenshots in `docs/screenshots/p03/` that show frames carry this
attribution.
