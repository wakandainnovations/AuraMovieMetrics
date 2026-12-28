"""audio: the selected audio track as 16 kHz mono WAV (speech models) and 44.1 kHz stereo WAV
(music / separation models). One decode pass, two outputs."""

from __future__ import annotations

from contextlib import ExitStack
from typing import Any

from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.stages._common import run_ffmpeg

MONO = "audio/mix_16k.wav"
STEREO = "audio/mix_44k_stereo.wav"


class AudioConfig(StageConfig):
    mono_sample_rate: int
    stereo_sample_rate: int


@register
class AudioStage(Stage):
    name = "audio"
    version = "1"
    depends_on = ("ingest",)
    resource = "io"
    config_model = AudioConfig
    label = "Audio"
    description = "16 kHz mono + 44.1 kHz stereo WAV of the main audio track"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: AudioConfig = ctx.config
        ing = ctx.upstream["ingest"]
        if not ing.get("has_audio"):
            ctx.log("no audio stream; nothing to extract", "warning")
            return {"files": [], "has_audio": False}
        a = f"0:{ing['audio_stream_index']}"
        # Fill gaps (damaged packets, a track that starts late) with silence, so the sound keeps
        # the picture's clock. Bit-identical on an undamaged track.
        clock = ["-af", "aresample=async=1:first_pts=0"]
        with ExitStack() as stack:
            mono = stack.enter_context(ctx.atomic(MONO))
            stereo = stack.enter_context(ctx.atomic(STEREO))
            args = [
                "-i", str(ctx.movie.source_path),
                "-map", a, "-vn", *clock, "-ac", "1", "-ar", str(cfg.mono_sample_rate),
                "-c:a", "pcm_s16le", "-rf64", "auto", "-f", "wav", str(mono),
                "-map", a, "-vn", *clock, "-ac", "2", "-ar", str(cfg.stereo_sample_rate),
                "-c:a", "pcm_s16le", "-rf64", "auto", "-f", "wav", str(stereo),
            ]  # fmt: skip
            errors = run_ffmpeg(
                ctx, args, duration_s=ing.get("duration_s"), message="decoding audio"
            )
        if errors:
            ctx.log(f"{errors} decode error(s): damaged parts of the sound are silent", "warning")
        return {
            "files": [MONO, STEREO],
            "has_audio": True,
            "mono_16k": MONO,
            "stereo_44k": STEREO,
            "mono_sample_rate": cfg.mono_sample_rate,
            "stereo_sample_rate": cfg.stereo_sample_rate,
            "decode_errors": errors,
        }
