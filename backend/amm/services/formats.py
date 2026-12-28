"""Odd source formats → what the proxy and audio stages must do about them.

Pure functions over ffprobe streams (plus one short `idet` probe), so the rules are unit tested:

* **HDR** (PQ / HLG): tone-mapped to BT.709 with swscale's perceptual intent. Without it, HDR looks
  grey and flat, which every colour, brightness and face measurement would inherit.
* **Variable frame rate** (phones, screen recordings, soft telecine): a constant rate, the nearest
  standard one, so that frame `k` really is at `k / fps`.
* **Interlaced**: deinterlaced; a file that is not marked so is measured
  over a few seconds, because the mark is often wrong.
* **Late video**: the first frame is held from 0 s, so picture and sound share one clock.
"""

from __future__ import annotations

import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

from amm.services.media import MediaError, parse_rate, probe_duration, tool

HDR_TRANSFERS = {"smpte2084": "HDR10 (PQ)", "arib-std-b67": "HLG"}
INTERLACED = {"tt", "bb", "tb", "bt"}
STANDARD_RATES = (24000 / 1001, 24.0, 25.0, 30000 / 1001, 30.0, 48.0, 50.0, 60000 / 1001, 60.0)
TONE_MAP = "out_transfer=bt709:out_primaries=bt709:out_color_matrix=bt709:intent=perceptual"


def hdr_kind(video: dict[str, Any]) -> str | None:
    return HDR_TRANSFERS.get(str(video.get("color_transfer") or ""))


def is_vfr(video: dict[str, Any], tolerance: float = 0.005) -> bool:
    """The stream's base rate and its average rate disagree."""
    base, avg = parse_rate(video.get("r_frame_rate")), parse_rate(video.get("avg_frame_rate"))
    return bool(base and avg and abs(base - avg) / avg > tolerance)


def snap_rate(fps: float, tolerance: float = 0.02) -> float:
    """The standard rate within 2 % of `fps`, else `fps`."""
    best = min(STANDARD_RATES, key=lambda r: abs(r - fps))
    return best if abs(best - fps) / fps <= tolerance else round(fps, 3)


def start_offset(probe: dict[str, Any], stream: dict[str, Any]) -> float:
    """How long after the file's start this stream begins."""

    def num(v: Any) -> float:
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0

    return max(0.0, num(stream.get("start_time")) - num(probe.get("format", {}).get("start_time")))


def flagged_interlaced(video: dict[str, Any]) -> bool:
    return str(video.get("field_order")) in INTERLACED


def measure_interlaced(path: Path, stream_index: int, duration_s: float | None) -> bool:
    """`idet` over three 4 s stretches of the film: True when most decided frames are interlaced.
    Files made from TV or DVD masters often say "progressive" and are not, so this is asked of
    every file that is not marked interlaced (about a second for a 1080p film)."""
    total = duration_s or 0.0
    tff = bff = prog = 0
    for frac in (0.2, 0.5, 0.8):
        cmd = [
            tool("ffmpeg"), "-hide_banner", "-nostdin", "-ss", f"{total * frac:.2f}", "-t", "4",
            "-i", str(path), "-map", f"0:{stream_index}", "-vf", "idet", "-f", "null", "-",
        ]  # fmt: skip
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        except (OSError, subprocess.SubprocessError):
            continue
        m = re.findall(r"Multi frame detection: TFF:\s*(\d+) BFF:\s*(\d+) Progressive:\s*(\d+)",
                       res.stderr)  # fmt: skip
        if m:
            t, b, p = (int(x) for x in m[-1])
            tff, bff, prog = tff + t, bff + b, prog + p
    return tff + bff > 2 * prog and tff + bff >= 24


@lru_cache
def can_tone_map() -> bool:
    """swscale's perceptual intent (ffmpeg 7.1 and later)."""
    try:
        res = subprocess.run(
            [tool("ffmpeg"), "-hide_banner", "-h", "filter=scale"],
            capture_output=True, text=True, timeout=10, check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError, MediaError):
        return False
    return "out_transfer" in res.stdout and "intent" in res.stdout


def video_filters(
    *,
    out_h: int,
    fps_out: float | None,
    deinterlace: str | None,
    tone_map: bool,
    hold_first_frame: bool,
) -> str:
    """The proxy's filter chain. `fps_out` None keeps the source's own timing. `deinterlace`:
    'flagged' (frames marked interlaced) or 'all' (the file does not mark them)."""
    out = []
    if deinterlace:
        out.append(f"yadif=deint={'interlaced' if deinterlace == 'flagged' else 'all'}")
    scale = f"scale=trunc({out_h}*dar/2)*2:{out_h}:flags=bicubic:out_range=tv"
    out.append(f"{scale}:{TONE_MAP}" if tone_map else scale)
    out.append("setsar=1")
    if fps_out:
        out.append(f"fps={fps_out:g}" if fps_out in (24.0, 25.0, 30.0, 48.0, 50.0, 60.0)
                   else f"fps={_ratio(fps_out)}")  # fmt: skip
        if hold_first_frame:
            out[-1] += ":start_time=0"
    out.append("format=yuv420p")
    return ",".join(out)


def _ratio(fps: float) -> str:
    n = round(fps * 1001 / 1000)
    return f"{n * 1000}/1001" if abs(n * 1000 / 1001 - fps) < 1e-3 else f"{fps:g}"


def audio_label(s: dict[str, Any]) -> str:
    tags = s.get("tags", {})
    ch = s.get("channels")
    layout = s.get("channel_layout") or (f"{ch} channels" if ch else None)
    return " · ".join(str(x) for x in (tags.get("language"), tags.get("title"), layout) if x)


def notes(probe: dict[str, Any], video: dict[str, Any]) -> list[str]:
    """What is unusual about this file, in plain words (Analyze dialog, stage log)."""
    out = []
    if kind := hdr_kind(video):
        out.append(f"{kind} picture: converted to standard colours for the analysis")
    if is_vfr(video):
        avg = parse_rate(video.get("avg_frame_rate")) or 25.0
        out.append(f"Variable frame rate: made constant at {snap_rate(avg):.3g} fps")
    if str(video.get("field_order")) in INTERLACED:
        out.append("Interlaced picture: deinterlaced")
    d = probe_duration(probe)
    if d and d > 4 * 3600:
        out.append(f"Very long film ({d / 3600:.1f} h): expect a long analysis")
    return out
