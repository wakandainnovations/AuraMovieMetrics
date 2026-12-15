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
    cuts.mp4    28 s edit with known shot boundaries (cuts, a dissolve, a fade through black), a
                title card and scrolling end credits; ground truth in CUTS_TRUTH and
                tests/fixtures/labels/cuts.boundaries.yaml (P05)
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
from typing import Any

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


# --- cuts.mp4: a tiny "film" for shot/scene/credits tests -----------------------------------
# Each segment is (source, seconds). Joins: "cut" (concat) or an xfade of 1 s centred on the
# boundary. Text cards are rendered with Pillow (this ffmpeg build has no drawtext).
CUTS_FPS = 25
CUTS_SEGMENTS: list[tuple[str, float]] = [
    ("title", 3.0),  # 0-3   title card: big white text on black
    ("testsrc2", 4.0),  # 3-7
    ("mandelbrot", 5.0),  # 7-12  (dissolves into the next from 11 to 12)
    ("smptehdbars", 4.0),  # 11-15 (fades through black into the next from 14 to 15)
    ("cellauto", 4.0),  # 14-18
    ("rgbtestsrc", 3.0),  # 18-21
    ("credits", 7.0),  # 21-28 scrolling end credits
]
CUTS_JOINS = ["cut", "cut", "dissolve", "fadeblack", "cut", "cut"]
CUTS_TRUTH = {
    "duration_s": 28.0,
    "shots": [3.0, 7.0, 11.5, 14.5, 18.0, 21.0],  # boundary = centre of a gradual transition
    "transitions": {11.5: "dissolve", 14.5: "fade"},
    "scenes": [3.0, 14.5, 21.0],
    "regions": [
        {"kind": "title_card", "start_s": 0.0, "end_s": 3.0},
        {"kind": "end_credits", "start_s": 21.0, "end_s": 28.0},
    ],
}
CREDIT_LINES = [
    "", "", "", "Directed by", "A. N. Example", "", "Written by", "B. Placeholder",
    "", "Music by", "C. Synthesizer", "", "Cinematography", "D. Lens", "", "Edited by",
    "E. Splice", "", "Produced by", "F. Budget", "G. Schedule", "", "Cast", "H. Hero",
    "I. Villain", "J. Sidekick", "", "Thanks for watching",
]  # fmt: skip


def _text_card(path: Path, lines: list[str], size: tuple[int, int], font_px: int) -> None:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", size, (0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=font_px)
    step = int(font_px * 1.5)
    y = max(0, (size[1] - step * len(lines)) // 2)  # centred when it fits, else from the top
    for line in lines:
        w = draw.textlength(line, font=font)
        draw.text(((size[0] - w) / 2, y), line, fill=(235, 235, 235), font=font)
        y += step
    img.save(path)


def make_cuts_clip(out: Path) -> None:
    w, h = (int(x) for x in SIZE.split("x"))
    title, credits = OUT / "_title.png", OUT / "_credits.png"
    _text_card(title, ["THE TEST REEL"], (w, h), 30)
    _text_card(credits, CREDIT_LINES, (w, 22 * len(CREDIT_LINES) + h), 15)
    cred_h = 22 * len(CREDIT_LINES) + h
    args: list[str] = []
    for src, dur in CUTS_SEGMENTS:
        if src in ("title", "credits"):
            args += ["-loop", "1", "-framerate", str(CUTS_FPS), "-t", str(dur),
                     "-i", str(title if src == "title" else credits)]  # fmt: skip
        else:
            args += ["-f", "lavfi", "-t", str(dur), "-i", f"{src}=size={SIZE}:rate={CUTS_FPS}"]
    norm = f"fps={CUTS_FPS},format=yuv420p,setsar=1,settb=AVTB"
    graph: list[str] = []
    for i, (src, _dur) in enumerate(CUTS_SEGMENTS):
        if src == "credits":
            speed = (cred_h - h) / CUTS_SEGMENTS[i][1]
            graph.append(f"[{i}:v]crop={w}:{h}:0:'min({cred_h - h},t*{speed:.3f})',{norm}[s{i}]")
        else:
            graph.append(f"[{i}:v]scale={w}:{h},{norm}[s{i}]")
    cur, t = "s0", CUTS_SEGMENTS[0][1]
    for i, join in enumerate(CUTS_JOINS, start=1):
        nxt, out_label = f"s{i}", f"j{i}"
        if join == "cut":
            graph.append(f"[{cur}][{nxt}]concat=n=2:v=1:a=0[{out_label}]")
            t += CUTS_SEGMENTS[i][1]
        else:
            kind = "fade" if join == "dissolve" else "fadeblack"
            graph.append(
                f"[{cur}][{nxt}]xfade=transition={kind}:duration=1:offset={t - 1:g}[{out_label}]"
            )
            t += CUTS_SEGMENTS[i][1] - 1
        cur = out_label
    total = t
    audio = AUDIO.replace(f"d={DURATION}", f"d={total:g}")
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", *args,
        "-f", "lavfi", "-i", audio,
        "-filter_complex", ";".join(graph),
        "-map", f"[{cur}]", "-map", f"{len(CUTS_SEGMENTS)}:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-g", "50",
        "-c:a", "aac", "-b:a", "64k", "-t", f"{total:g}", str(out),
    ]  # fmt: skip
    subprocess.run(cmd, check=True)


# --------------------------------------------------------------------------------------------
# soundtrack.mp4 (P06): 30 s with known audio sections, 44.1 kHz stereo
# --------------------------------------------------------------------------------------------
SOUNDTRACK_SR = 44100
SOUNDTRACK_TRUTH: dict[str, Any] = {
    "music": [(0.0, 6.0), (18.0, 24.0)],  # the same chord loop + 120 BPM kick (a recurring theme)
    "explosion": (6.0, 7.0),  # broadband burst, exponential decay
    "silence": (7.0, 10.0),
    "speech": (10.0, 18.0),  # harmonic voice, 4 Hz syllables, centred
    "speech_over_music": (24.0, 30.0),
    "tempo_bpm": 120.0,
}


def soundtrack_audio(sr: int = SOUNDTRACK_SR) -> object:
    """[n, 2] float32 (deterministic)."""
    import numpy as np

    rng = np.random.default_rng(6)
    n = 30 * sr
    t = np.arange(n) / sr
    out = np.zeros((n, 2), np.float32)

    def place(a: float, b: float, sig: object) -> None:
        i0, i1 = int(a * sr), int(b * sr)
        x = np.asarray(sig)[: i1 - i0]
        out[i0:i1] += x if x.ndim == 2 else x[:, None]  # mono = centred

    def music(a: float, b: float, gain: float) -> object:
        """Chord loop, wide stereo (each side detuned), plus a centred 120 BPM kick."""
        tt = t[int(a * sr) : int(b * sr)] - a
        chords = [(220.0, 261.63, 329.63), (174.61, 220.0, 261.63), (196.0, 246.94, 293.66)]
        sides = np.zeros((len(tt), 2))
        for k, ch in enumerate(chords * 4):
            sel = (tt >= k * 2.0) & (tt < (k + 1) * 2.0)
            for f in ch:
                for c, (det, ph) in enumerate(((-0.6, 0.0), (0.6, 1.3))):
                    sides[sel, c] += sum(
                        np.sin(2 * np.pi * (f + det) * h * tt[sel] + ph * h) / h**1.5
                        for h in (1, 2, 3)
                    )
        kick_t = np.mod(tt, 0.5)
        kick = np.sin(2 * np.pi * (60 + 90 * np.exp(-kick_t * 30)) * kick_t) * np.exp(-kick_t * 18)
        return gain * (0.06 * sides + 0.35 * kick[:, None])

    def voice(a: float, b: float, gain: float, seed: int) -> object:
        """Speech-like: 4 syllables/s, each its own vowel (two formants) and pitch step, falling
        phrase intonation, short pauses between phrases. Centred."""
        vr = np.random.default_rng(seed)
        tt = t[int(a * sr) : int(b * sr)] - a
        syl = (tt * 4).astype(int)
        n_syl = int(syl.max()) + 1
        f1, f2 = vr.uniform(300, 800, n_syl)[syl], vr.uniform(900, 2300, n_syl)[syl]
        step = vr.uniform(-20, 20, n_syl)[syl]
        f0 = 165 - 30 * ((tt % 2.5) / 2.5) + step + 4 * np.sin(2 * np.pi * 5.0 * tt)
        f0 = np.convolve(f0, np.ones(441) / 441, mode="same")
        phase = 2 * np.pi * np.cumsum(f0) / sr
        sig = np.zeros_like(tt)
        for h in range(1, 30):
            fh = h * f0
            amp = (np.exp(-(((fh - f1) / 120) ** 2)) + 0.6 * np.exp(-(((fh - f2) / 180) ** 2))
                   + 0.05 / h)  # fmt: skip
            sig += amp * np.sin(h * phase)
        on = ((tt * 4) % 1 < 0.75).astype(float) * ((tt % 2.5) < 2.1)
        on = np.convolve(on, np.ones(441) / 441, mode="same")  # 10 ms edges
        return gain * 0.12 * sig * on

    place(0, 6, music(0, 6, 1.0))
    burst_t = t[:sr]
    place(6, 7, 0.9 * rng.standard_normal(sr) * np.exp(-burst_t * 4))
    place(10, 18, voice(10, 18, 1.0, 1))
    place(18, 24, music(18, 24, 1.0))
    place(24, 30, music(24, 30, 0.45))
    place(24, 30, voice(24, 30, 1.0, 2))
    out += 1e-5 * rng.standard_normal(out.shape).astype(np.float32)  # never digital silence
    return np.clip(out, -1, 1).astype(np.float32)


def make_soundtrack_clip(out: Path) -> None:
    import soundfile as sf

    wav = out.with_suffix(".wav")
    sf.write(str(wav), soundtrack_audio(), SOUNDTRACK_SR, subtype="PCM_16")
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y",
        "-f", "lavfi", "-i", f"testsrc2=size={SIZE}:rate=25:duration=30", "-i", str(wav),
        "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-shortest", str(out),
    ]  # fmt: skip
    subprocess.run(cmd, check=True)
    wav.unlink()


def spec_hash() -> str:
    blob = json.dumps(
        {
            "specs": SPECS, "audio": AUDIO, "srt": SRT, "ch": CHAPTERS, "v": 3,
            "cuts": [CUTS_SEGMENTS, CUTS_JOINS, CREDIT_LINES, CUTS_FPS],
            "soundtrack": [str(SOUNDTRACK_TRUTH), SOUNDTRACK_SR, 2],
        }
    )  # fmt: skip
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def generate(force: bool = False) -> Path:
    """Create every clip (idempotent). Returns the output directory."""
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = OUT / ".stamp"
    names = [*SPECS, "garbage.mp4", "cuts.mp4", "soundtrack.mp4"]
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
    make_cuts_clip(OUT / "cuts.mp4")
    make_soundtrack_clip(OUT / "soundtrack.mp4")
    stamp.write_text(spec_hash())
    return OUT


if __name__ == "__main__":
    out = generate(force="--force" in sys.argv)
    for p in sorted(out.iterdir()):
        if not p.name.startswith((".", "_")):
            print(f"{p.stat().st_size:>9,}  {p.relative_to(out.parent.parent.parent)}")
