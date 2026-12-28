"""ffmpeg / ffprobe helpers: probing, fast content hash, and a cancellable ffmpeg runner.

Source files are only ever opened read-only (`open(..., "rb")`, or as ffmpeg `-i` inputs).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

TEXT_SUBTITLE_CODECS = frozenset({"subrip", "ass", "ssa", "mov_text", "webvtt", "text", "srt"})
BITMAP_SUBTITLE_CODECS = frozenset(
    {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub", "dvb_teletext"}
)
# ISO 639-1 (our language hints) → ISO 639-2 tags as found in containers.
ISO639_2 = {
    "en": {"eng"},
    "hi": {"hin"},
    "te": {"tel"},
    "ta": {"tam"},
    "ml": {"mal"},
    "kn": {"kan"},
    "bn": {"ben"},
    "mr": {"mar"},
    "gu": {"guj"},
    "pa": {"pan"},
    "ur": {"urd"},
    "or": {"ori"},
    "as": {"asm"},
    "fr": {"fre", "fra"},
    "de": {"ger", "deu"},
    "es": {"spa"},
    "it": {"ita"},
    "ja": {"jpn"},
    "ko": {"kor"},
    "zh": {"chi", "zho"},
    "ru": {"rus"},
    "pt": {"por"},
    "nl": {"dut", "nld"},
}


class MediaError(RuntimeError):
    """ffmpeg/ffprobe failed."""


class NotAVideoError(MediaError):
    """The file is not a playable video (no real video stream)."""


class MediaCancelled(MediaError):
    """The run was cancelled while ffmpeg was working."""


def tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise MediaError(f"{name} not found on PATH (brew install ffmpeg)")
    return path


# --------------------------------------------------------------------------------------------
# Probe
# --------------------------------------------------------------------------------------------


def ffprobe(path: Path, timeout: float = 120.0) -> dict[str, Any]:
    """All streams, format and chapters as ffprobe JSON."""
    cmd = [
        tool("ffprobe"),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        str(path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"ffprobe timed out after {timeout:.0f}s") from exc
    if res.returncode != 0:
        msg = (res.stderr.strip().splitlines() or ["unknown error"])[-1]
        raise NotAVideoError(f"ffprobe could not read the file: {msg}")
    data: dict[str, Any] = json.loads(res.stdout or "{}")
    return data


def parse_rate(rate: str | None) -> float | None:
    if not rate or rate in ("0/0", "0"):
        return None
    try:
        value = float(Fraction(rate))
    except (ValueError, ZeroDivisionError):
        return None
    return value if value > 0 else None


def video_streams(probe: dict[str, Any]) -> list[dict[str, Any]]:
    """Real video streams (cover art / attached pictures excluded)."""
    return [
        s
        for s in probe.get("streams", [])
        if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
    ]


def audio_streams(probe: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in probe.get("streams", []) if s.get("codec_type") == "audio"]


def subtitle_streams(probe: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in probe.get("streams", []) if s.get("codec_type") == "subtitle"]


def probe_duration(probe: dict[str, Any]) -> float | None:
    candidates = [probe.get("format", {}).get("duration")]
    candidates += [s.get("duration") for s in video_streams(probe)]
    for c in candidates:
        try:
            d = float(c) if c is not None else None
        except (TypeError, ValueError):
            d = None
        if d and d > 0:
            return d
    return None


def assert_video(probe: dict[str, Any]) -> dict[str, Any]:
    """Return the primary video stream or raise NotAVideoError."""
    vids = video_streams(probe)
    if not vids:
        raise NotAVideoError("no video stream found")
    fmt = str(probe.get("format", {}).get("format_name", ""))
    duration = probe_duration(probe)
    if "image2" in fmt or fmt.endswith("_pipe") or duration is None or duration < 0.5:
        raise NotAVideoError("a still image, not a video")
    return vids[0]


_SIDE_TRACK = re.compile(r"commentar|descri(ption|ptive)|visually impaired", re.IGNORECASE)


def is_side_track(s: dict[str, Any]) -> bool:
    """A commentary or audio-description track, not the film's own sound."""
    d = s.get("disposition", {})
    return bool(
        d.get("comment")
        or d.get("visual_impaired")
        or _SIDE_TRACK.search(str(s.get("tags", {}).get("title") or ""))
    )


def pick_audio_stream(
    probe: dict[str, Any], language_hint: str | None, chosen: int | None = None
) -> dict[str, Any] | None:
    """The user's choice (a stream index), then a language-hint match, then the default-flagged
    track, then the first one. Commentary tracks only when there is nothing else."""
    auds = audio_streams(probe)
    if not auds:
        return None
    for s in auds:
        if chosen is not None and s.get("index") == chosen:
            return s
    auds = [s for s in auds if not is_side_track(s)] or auds
    if language_hint:
        wanted = ISO639_2.get(language_hint, set()) | {language_hint}
        for s in auds:
            if s.get("tags", {}).get("language", "").lower() in wanted:
                return s
    for s in auds:
        if s.get("disposition", {}).get("default"):
            return s
    return auds[0]


def summarize_probe(probe: dict[str, Any]) -> dict[str, Any]:
    """Compact codec summary for `movies.codec_info` (the full probe is kept as probe.json)."""
    fmt = probe.get("format", {})
    v = video_streams(probe)
    video = None
    if v:
        s = v[0]
        video = {
            "index": s.get("index"),
            "codec": s.get("codec_name"),
            "profile": s.get("profile"),
            "pix_fmt": s.get("pix_fmt"),
            "width": s.get("width"),
            "height": s.get("height"),
            "fps": parse_rate(s.get("avg_frame_rate")) or parse_rate(s.get("r_frame_rate")),
            "bit_rate": _int(s.get("bit_rate")),
            "color_transfer": s.get("color_transfer"),
            "field_order": s.get("field_order"),
        }
    return {
        "container": fmt.get("format_name"),
        "format_long_name": fmt.get("format_long_name"),
        "bit_rate": _int(fmt.get("bit_rate")),
        "video": video,
        "audio": [
            {
                "index": s.get("index"),
                "codec": s.get("codec_name"),
                "channels": s.get("channels"),
                "channel_layout": s.get("channel_layout"),
                "sample_rate": _int(s.get("sample_rate")),
                "language": s.get("tags", {}).get("language"),
                "title": s.get("tags", {}).get("title"),
                "default": bool(s.get("disposition", {}).get("default")),
            }
            for s in audio_streams(probe)
        ],
        "subtitles": [
            {
                "index": s.get("index"),
                "codec": s.get("codec_name"),
                "language": s.get("tags", {}).get("language"),
                "title": s.get("tags", {}).get("title"),
                "default": bool(s.get("disposition", {}).get("default")),
                "forced": bool(s.get("disposition", {}).get("forced")),
            }
            for s in subtitle_streams(probe)
        ],
        "chapters": len(probe.get("chapters", [])),
    }


def _int(v: Any) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------------------------
# Fast content hash (dedup)
# --------------------------------------------------------------------------------------------


def fast_hash(path: Path, chunk_bytes: int = 1 << 20, chunks: int = 16) -> str:
    """size + SHA-256 of evenly spaced chunks (first and last included). Reads a few MB, read-only.

    Small files are hashed whole. Format: `fh1:<size>:<sha256 hex>`.
    """
    size = path.stat().st_size
    h = hashlib.sha256(f"fh1:{size}:{chunk_bytes}:{chunks}".encode())
    with open(path, "rb") as f:
        if size <= chunk_bytes * (chunks + 2):
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        else:
            span = size - chunk_bytes
            offsets = [round(i * span / (chunks + 1)) for i in range(chunks + 2)]
            for off in offsets:
                f.seek(off)
                h.update(f.read(chunk_bytes))
    return f"fh1:{size}:{h.hexdigest()}"


# --------------------------------------------------------------------------------------------
# Encoders
# --------------------------------------------------------------------------------------------


@lru_cache
def has_encoder(name: str) -> bool:
    """True if ffmpeg can actually encode with `name` (a tiny test encode, cached)."""
    try:
        res = subprocess.run(
            [
                tool("ffmpeg"),
                "-hide_banner",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=128x72:d=0.2:r=10",
                "-c:v",
                name,
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, MediaError):
        return False
    return res.returncode == 0


# --------------------------------------------------------------------------------------------
# Cancellable ffmpeg runner
# --------------------------------------------------------------------------------------------

_TIME_KEYS = ("out_time_us", "out_time_ms")  # both are microseconds in ffmpeg's -progress output


@dataclass
class FfmpegRun:
    """One ffmpeg invocation with -progress parsing.

    `on_progress(fraction)` gets 0..1 based on `duration_s`. `should_stop()` is polled; when
    it returns true ffmpeg is terminated and MediaCancelled raised. `on_pid` lets the caller record
    the child pid (so a restarted worker can kill an orphaned encode).
    """

    args: Sequence[str]
    duration_s: float | None = None
    on_progress: Callable[[float], None] | None = None
    should_stop: Callable[[], bool] | None = None
    on_pid: Callable[[int | None], None] | None = None
    stderr_tail: deque[str] = field(default_factory=lambda: deque(maxlen=40))
    error_lines: int = 0  # what ffmpeg complained about (damaged packets…) while carrying on

    def run(self) -> None:
        cmd = [
            tool("ffmpeg"),
            "-hide_banner",
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-progress",
            "pipe:1",
            "-nostats",
            *self.args,
        ]
        log.debug("ffmpeg %s", " ".join(cmd[1:]))
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            start_new_session=True,  # its own group: Ctrl-C on the worker doesn't half-kill it
        )
        if self.on_pid:
            self.on_pid(proc.pid)
        lines: queue.Queue[str | None] = queue.Queue()

        def pump_stdout() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                lines.put(line)
            lines.put(None)

        def pump_stderr() -> None:
            assert proc.stderr is not None
            for line in proc.stderr:
                if line.strip():
                    self.error_lines += 1
                    self.stderr_tail.append(line.rstrip())

        threads = [
            threading.Thread(target=pump_stdout, daemon=True),
            threading.Thread(target=pump_stderr, daemon=True),
        ]
        for t in threads:
            t.start()
        try:
            eof = False
            while not eof:
                if self.should_stop and self.should_stop():
                    _terminate(proc)
                    raise MediaCancelled("cancelled")
                try:
                    line = lines.get(timeout=0.25)
                except queue.Empty:
                    continue
                if line is None:
                    eof = True
                    continue
                self._handle_progress_line(line)
            rc = proc.wait()
            for t in threads:
                t.join(timeout=2)
            if rc != 0:
                tail = " | ".join(list(self.stderr_tail)[-6:]) or f"exit code {rc}"
                raise MediaError(f"ffmpeg failed: {tail}")
            if self.on_progress:
                self.on_progress(1.0)
        finally:
            if proc.poll() is None:
                _terminate(proc)
            if self.on_pid:
                self.on_pid(None)

    def _handle_progress_line(self, line: str) -> None:
        key, _, value = line.strip().partition("=")
        if key in _TIME_KEYS and self.on_progress and self.duration_s:
            try:
                t = int(value) / 1_000_000
            except ValueError:
                return
            self.on_progress(max(0.0, min(0.999, t / self.duration_s)))


class RawFrames:
    """Decode video to raw RGB frames through a pipe: `for batch in RawFrames(...)` yields uint8
    arrays shaped [n, height, width, 3] (n ≤ `batch`).

    `vf` must end at the output size (e.g. `fps=24,scale=48:27`). With an `fps=` filter, frame
    `k` is at `k / fps` seconds. `should_stop()` is polled between batches and terminates ffmpeg
    (then MediaCancelled). Leaving the loop early also terminates it. `on_pid` records the child
    for orphan cleanup."""

    def __init__(
        self,
        src: Path,
        vf: str,
        width: int,
        height: int,
        *,
        batch: int = 256,
        input_args: Sequence[str] = (),
        should_stop: Callable[[], bool] | None = None,
        on_pid: Callable[[int | None], None] | None = None,
        gray: bool = False,
    ) -> None:
        self.src, self.vf, self.width, self.height = src, vf, width, height
        self.gray = gray  # yield [n, height, width] luma instead of RGB
        self.batch, self.input_args = batch, list(input_args)
        self.should_stop, self.on_pid = should_stop, on_pid
        self.frames_read = 0
        self.stderr_tail: deque[str] = deque(maxlen=20)

    def __iter__(self) -> Any:
        import numpy as np

        cmd = [
            tool("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-threads", "0",
            *self.input_args, "-i", str(self.src), "-an", "-sn", "-dn",
            "-vf", self.vf, "-pix_fmt", "gray" if self.gray else "rgb24", "-f", "rawvideo",
            "pipe:1",
        ]  # fmt: skip
        ch = 1 if self.gray else 3
        frame_bytes = self.width * self.height * ch
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            bufsize=frame_bytes * 8,
            start_new_session=True,
        )
        if self.on_pid:
            self.on_pid(proc.pid)

        def pump_stderr() -> None:
            assert proc.stderr is not None
            for line in proc.stderr:
                text = line.decode(errors="replace").strip()
                if text:
                    self.stderr_tail.append(text)

        err = threading.Thread(target=pump_stderr, daemon=True)
        err.start()
        finished = False
        try:
            assert proc.stdout is not None
            want = frame_bytes * self.batch
            while True:
                if self.should_stop and self.should_stop():
                    raise MediaCancelled("cancelled")
                buf = proc.stdout.read(want)
                if not buf:
                    break
                n = len(buf) // frame_bytes
                if n:
                    self.frames_read += n
                    arr = np.frombuffer(buf[: n * frame_bytes], np.uint8)
                    yield (arr.reshape(n, self.height, self.width) if self.gray
                           else arr.reshape(n, self.height, self.width, 3))  # fmt: skip
                if len(buf) < want:
                    break
            rc = proc.wait()
            err.join(timeout=2)
            finished = True
            if rc != 0:
                tail = " | ".join(list(self.stderr_tail)[-4:]) or f"exit code {rc}"
                raise MediaError(f"ffmpeg decode failed: {tail}")
        finally:
            if not finished and proc.poll() is None:
                _terminate(proc)  # type: ignore[arg-type]
            if self.on_pid:
                self.on_pid(None)


def _terminate(proc: subprocess.Popen[str]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)


def kill_orphans(pids: Sequence[int], must_reference: Path) -> list[int]:
    """Kill leftover ffmpeg processes from a dead worker. Only processes whose command line names
    an ffmpeg binary *and* references `must_reference` (the movie's data dir) are touched."""
    import psutil

    killed: list[int] = []
    needle = str(must_reference)
    for pid in pids:
        try:
            p = psutil.Process(pid)
            cmd = p.cmdline()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
        if cmd and Path(cmd[0]).name.startswith("ffmpeg") and any(needle in a for a in cmd):
            try:
                p.terminate()
                p.wait(timeout=5)
            except psutil.TimeoutExpired:
                p.kill()
            except psutil.NoSuchProcess:
                pass
            killed.append(pid)
    return killed


# --------------------------------------------------------------------------------------------
# Titles from file names
# --------------------------------------------------------------------------------------------

_JUNK = re.compile(
    r"\b(2160p|1080p|720p|480p|4k|uhd|hdr|x264|x265|h\.?264|h\.?265|hevc|bluray|blu-ray|brrip|"
    r"bdrip|web-?dl|webrip|hdrip|dvdrip|aac|ac3|dts|ddp?5\.1|10bit|proper|remux|extended)\b.*$",
    re.IGNORECASE,
)


def title_from_path(path: Path) -> tuple[str, int | None]:
    """'Sintel.2010.1080p.mkv' → ('Sintel', 2010). Best effort; TMDB resolution comes later."""
    stem = path.stem
    # the last year-like token that isn't the very start ("2001.A.Space.Odyssey.1968")
    years = [m for m in re.finditer(r"(?<!\d)((?:19|20)\d{2})(?!\d)", stem) if m.start() > 0]
    year_m = years[-1] if years else None
    year = int(year_m.group(1)) if year_m else None
    name = stem[: year_m.start()] if year_m and year_m.start() > 0 else stem
    name = _JUNK.sub("", re.sub(r"[._]+", " ", name))
    name = re.sub(r"[\s\-\[\(]+$", "", re.sub(r"\s+", " ", name)).strip()
    if name and name == name.lower():
        name = name.title()
    return (name or path.stem), year


def wait_for(predicate: Callable[[], bool], timeout: float, interval: float = 0.05) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


# --------------------------------------------------------------------------------------------
# Source validation (API + ingest)
# --------------------------------------------------------------------------------------------


class SourcePathError(ValueError):
    """The submitted source path is unusable; the message is safe to show to the user."""


def validate_source_path(raw: str, data_dir: Path | None = None) -> Path:
    """Absolute, existing, a regular readable file, and not inside our own data dir."""
    if not raw or not raw.strip():
        raise SourcePathError("Enter the full path to the movie file")
    p = Path(raw.strip()).expanduser()
    if not p.is_absolute():
        raise SourcePathError("Must be an absolute path")
    if not p.exists():
        raise SourcePathError("File not found")
    if p.is_dir():
        raise SourcePathError("That is a folder; choose the movie file inside it")
    if not p.is_file():
        raise SourcePathError("Not a regular file")
    if not os.access(p, os.R_OK):
        raise SourcePathError("File is not readable (check permissions)")
    if p.stat().st_size == 0:
        raise SourcePathError("File is empty")
    if data_dir is not None and p.resolve().is_relative_to(data_dir.resolve()):
        raise SourcePathError("That file is one of our generated artifacts, not a source movie")
    return p
