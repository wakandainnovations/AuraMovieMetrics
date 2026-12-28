"""Odd source files, generated on demand: HDR, variable frame rate, interlaced, several audio
tracks, 5.1, a late audio track, a damaged stretch, a cut-off file. Each is a few seconds."""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path

NITS = (0, 5, 50, 100, 203, 1000)


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", *args], check=True)


def _lavfi(src: str) -> list[str]:
    return ["-f", "lavfi", "-i", src]


X264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
AAC = ["-c:a", "aac", "-b:a", "96k"]


def pq(nits: float) -> float:
    m1, m2, c1, c2, c3 = 0.1593017578125, 78.84375, 0.8359375, 18.8515625, 18.6875
    y = (nits / 10000) ** m1
    return float(((c1 + c2 * y) / (1 + c3 * y)) ** m2)


def hdr10(out: Path) -> Path:
    """Grey patches of known brightness (NITS, left to right), 10-bit PQ / BT.2020."""
    w, h = 384, 216
    row = [round(64 + 876 * pq(NITS[x * len(NITS) // w])) for x in range(w)]
    raw = out.with_suffix(".yuv")
    frame = struct.pack(f"<{w}H", *row) * h + struct.pack("<H", 512) * (w * h // 2)
    raw.write_bytes(frame * 50)
    tags = "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:range=limited"
    _ff("-f", "rawvideo", "-pix_fmt", "yuv420p10le", "-s", f"{w}x{h}", "-r", "25",
        "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
        "-color_range", "tv", "-i", str(raw), "-c:v", "libx265", "-pix_fmt", "yuv420p10le",
        "-x265-params", f"log-level=error:{tags}", str(out))  # fmt: skip
    raw.unlink()
    return out


def vfr(out: Path) -> Path:
    """2 s at 30 fps then 4 s at 10 fps, timestamps kept."""
    _ff(*_lavfi("testsrc2=s=320x180:r=30:d=6"), "-vf", "select='lt(t,2)+not(mod(n,3))'",
        "-fps_mode", "vfr", *X264, str(out))  # fmt: skip
    return out


def interlaced(out: Path, *, flagged: bool) -> Path:
    """Moving picture, 50 fields/s → 25 interlaced frames. `flagged=False`: not marked as such."""
    vf = "tinterlace=interleave_top" + ("" if flagged else ",setfield=prog")
    enc = ["-flags", "+ildct+ilme", "-x264opts", "tff=1"] if flagged else []
    _ff(*_lavfi("testsrc2=s=320x240:r=50:d=6"), "-vf", vf, *X264, *enc, str(out))
    return out


def two_languages(out: Path) -> Path:
    """Track 1: commentary (default flag). 2: Tamil, 440 Hz. 3: English, 880 Hz."""
    _ff(*_lavfi("testsrc2=s=320x180:r=25:d=4"), *_lavfi("sine=f=220:d=4"),
        *_lavfi("sine=f=440:d=4"), *_lavfi("sine=f=880:d=4"),
        "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:a", *X264, *AAC,
        "-metadata:s:a:0", "title=Director's commentary", "-metadata:s:a:0", "language=eng",
        "-metadata:s:a:1", "language=tam", "-metadata:s:a:2", "language=eng",
        "-disposition:a:0", "default", "-disposition:a:1", "0", str(out))  # fmt: skip
    return out


def surround(out: Path) -> Path:
    """5.1 with dialogue (1 kHz) only in the centre channel."""
    _ff(*_lavfi("testsrc2=s=320x180:r=25:d=4"),
        *_lavfi("aevalsrc=0|0|0.3*sin(2*PI*1000*t)|0|0|0:c=5.1:s=48000:d=4"),
        *X264, "-c:a", "ac3", "-b:a", "448k", str(out))  # fmt: skip
    return out


def late_audio(out: Path, delay: float = 1.5) -> Path:
    """The sound track's timestamps start `delay` seconds after the picture."""
    _ff(*_lavfi("testsrc2=s=320x180:r=25:d=6"), "-itsoffset", str(delay),
        *_lavfi("sine=f=440:d=4"), "-map", "0:v", "-map", "1:a", *X264, *AAC, str(out))  # fmt: skip
    return out


def damaged(out: Path) -> Path:
    """A transport stream with 12 % of its middle overwritten."""
    _ff(*_lavfi("testsrc2=s=640x360:r=25:d=10"), *_lavfi("sine=f=440:d=10"),
        *X264, "-g", "25", *AAC, "-f", "mpegts", str(out))  # fmt: skip
    data = bytearray(out.read_bytes())
    a = int(len(data) * 0.40)
    b = int(len(data) * 0.52)
    data[a:b] = bytes((i * 73 + 41) % 256 for i in range(b - a))
    out.write_bytes(data)
    return out


def cut_off(out: Path) -> Path:
    """An MKV whose last 45 % is missing (an interrupted copy); the header says 10 s."""
    _ff(*_lavfi("testsrc2=s=640x360:r=25:d=10"), *_lavfi("sine=f=440:d=10"),
        *X264, "-g", "25", *AAC, str(out))  # fmt: skip
    data = out.read_bytes()
    out.write_bytes(data[: int(len(data) * 0.55)])
    return out
