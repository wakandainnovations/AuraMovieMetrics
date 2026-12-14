"""Generate synthetic test clips with ffmpeg (no external downloads, no TTS).

    uv run python tests/fixtures/make_clips.py [--force]

Writes into tests/fixtures/generated/ (gitignored). Each clip is SMPTE colour bars or a test
pattern with a steady 440 Hz tone plus a 1 kHz beep for the first 100 ms of every second (handy
for checking audio/video sync and waveform peaks later). Formats and codecs vary on purpose:

    bars.mkv    H.264 + AAC, an English SRT subtitle track and two chapters
    bars.avi    MPEG-4 Part 2 + MP3
    bars.mov    Motion JPEG + PCM, 29.97 fps
    bars.webm   VP9 + Opus
    silent.mp4  H.264, no audio
    tone.wav    audio only (must be rejected as "not a video")
    still.png   a single image (must be rejected)
    garbage.mp4 random bytes with a video extension (must be rejected)

Regenerated only when the spec below changes (a stamp file holds its hash).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "generated"
DURATION = 6
SIZE = "320x240"

# 440 Hz bed + 1 kHz beep (100 ms each second); stereo with a slightly louder left channel.
AUDIO = (
    "aevalsrc="
    "'0.15*sin(2*PI*440*t)+0.5*sin(2*PI*1000*t)*lt(mod(t\\,1)\\,0.1)'"
    "|'0.10*sin(2*PI*440*t)+0.4*sin(2*PI*1000*t)*lt(mod(t\\,1)\\,0.1)'"
    f":s=48000:d={DURATION}"
)
SRT = """1
00:00:00,500 --> 00:00:02,000
Colour bars, take one.

2
00:00:02,500 --> 00:00:04,500
Beep every second.
"""
CHAPTERS = f""";FFMETADATA1
title=AMM synthetic bars

[CHAPTER]
TIMEBASE=1/1000
START=0
END=3000
title=Opening

[CHAPTER]
TIMEBASE=1/1000
START=3000
END={DURATION * 1000}
title=Ending
"""


def video(src: str = "smptebars", rate: str = "25") -> list[str]:
    return ["-f", "lavfi", "-i", f"{src}=size={SIZE}:rate={rate}:duration={DURATION}"]


SPECS: dict[str, list[str]] = {
    "bars.mkv": [
        *video(),
        "-f", "lavfi", "-i", AUDIO,
        "-i", "{srt}",
        "-i", "{chapters}",
        "-map", "0:v", "-map", "1:a", "-map", "2:s", "-map_metadata", "3", "-map_chapters", "3",
        "-c:v", "libx264", "-preset", "ultrafast", "-g", "50", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k", "-c:s", "srt",
        "-metadata:s:s:0", "language=eng", "-metadata:s:a:0", "language=eng",
    ],
    "bars.avi": [
        *video("testsrc2"),
        "-f", "lavfi", "-i", AUDIO,
        "-c:v", "mpeg4", "-q:v", "5", "-c:a", "libmp3lame", "-b:a", "96k",
    ],
    "bars.mov": [
        *video("smptehdbars", "30000/1001"),
        "-f", "lavfi", "-i", AUDIO,
        "-c:v", "mjpeg", "-q:v", "5", "-pix_fmt", "yuvj420p", "-c:a", "pcm_s16le",
    ],
    "bars.webm": [
        *video("testsrc2"),
        "-f", "lavfi", "-i", AUDIO,
        "-c:v", "libvpx-vp9", "-b:v", "300k", "-deadline", "realtime", "-cpu-used", "8",
        "-c:a", "libopus", "-b:a", "64k",
    ],
    "silent.mp4": [
        *video("testsrc2"),
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
    ],
    "tone.wav": ["-f", "lavfi", "-i", AUDIO, "-c:a", "pcm_s16le"],
    "still.png": [*video(), "-frames:v", "1"],
}  # fmt: skip


def spec_hash() -> str:
    blob = json.dumps({"specs": SPECS, "audio": AUDIO, "srt": SRT, "ch": CHAPTERS, "v": 1})
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def generate(force: bool = False) -> Path:
    """Create every clip (idempotent). Returns the output directory."""
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = OUT / ".stamp"
    names = [*SPECS, "garbage.mp4"]
    fresh = stamp.is_file() and stamp.read_text() == spec_hash()
    if not force and fresh and all((OUT / n).is_file() for n in names):
        return OUT
    srt, chapters = OUT / "_subs.srt", OUT / "_chapters.txt"
    srt.write_text(SRT)
    chapters.write_text(CHAPTERS)
    for name, args in SPECS.items():
        filled = [a.replace("{srt}", str(srt)).replace("{chapters}", str(chapters)) for a in args]
        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", *filled, str(OUT / name)]
        subprocess.run(cmd, check=True)
    (OUT / "garbage.mp4").write_bytes(os.urandom(64 * 1024))
    stamp.write_text(spec_hash())
    return OUT


if __name__ == "__main__":
    out = generate(force="--force" in sys.argv)
    for p in sorted(out.iterdir()):
        if not p.name.startswith((".", "_")):
            print(f"{p.stat().st_size:>9,}  {p.relative_to(out.parent.parent.parent)}")
