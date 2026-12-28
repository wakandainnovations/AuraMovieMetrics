"""proxy: a browser-safe H.264/AAC MP4 for the Screening Room.

720p (1080p on the deep profile), never upscaled, square pixels, yuv420p, a keyframe every
second (precise seeking, and cheap thumbnail extraction), +faststart. VideoToolbox hardware encoding
when it works on this machine, libx264 CRF otherwise (and as the fallback if VT fails mid-run).
"""

from __future__ import annotations

from typing import Any, Literal

from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services.media import MediaError, ffprobe, has_encoder, probe_duration
from amm.stages._common import run_ffmpeg

INTERLACED = {"tt", "bb", "tb", "bt"}


class ProxyConfig(StageConfig):
    height: int
    max_fps: float
    keyframe_interval_s: float
    encoder: Literal["auto", "videotoolbox", "libx264"]
    x264_crf: int
    x264_preset: str
    videotoolbox_quality: int
    audio_bitrate: str
    audio_channels: int


@register
class ProxyStage(Stage):
    name = "proxy"
    version = "1"
    depends_on = ("ingest",)
    resource = "cpu"
    overlap = True
    config_model = ProxyConfig
    label = "Proxy"
    description = "Browser-safe H.264/AAC MP4 with a keyframe every second"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: ProxyConfig = ctx.config
        ing = ctx.upstream["ingest"]
        duration = ing.get("duration_s") or ctx.movie.duration_s
        src_h = int(ing.get("height") or cfg.height)
        out_h = min(cfg.height, src_h) // 2 * 2
        fps_in = float(ing.get("fps") or 25.0)
        fps_out = min(fps_in, cfg.max_fps)
        gop = max(1, round(fps_out * cfg.keyframe_interval_s))

        filters = []
        if ing.get("field_order") in INTERLACED:
            filters.append("yadif=deint=interlaced")
        # Display-aspect-correct, square pixels, even dimensions, never upscale.
        filters.append(f"scale=trunc({out_h}*dar/2)*2:{out_h}:flags=bicubic:out_range=tv,setsar=1")
        if fps_in > cfg.max_fps + 0.01:
            filters.append(f"fps={cfg.max_fps:g}")
        filters.append("format=yuv420p")

        encoders = self._encoders(cfg)
        last_error: MediaError | None = None
        for i, encoder in enumerate(encoders):
            args = ["-i", str(ctx.movie.source_path), "-map", f"0:{ing['video_stream_index']}"]
            if ing.get("has_audio"):
                args += ["-map", f"0:{ing['audio_stream_index']}"]
            args += ["-vf", ",".join(filters), *self._video_args(cfg, encoder, gop)]
            args += ["-force_key_frames", f"expr:gte(t,n_forced*{cfg.keyframe_interval_s:g})"]
            if ing.get("has_audio"):
                args += ["-c:a", "aac", "-b:a", cfg.audio_bitrate, "-ac", str(cfg.audio_channels)]
            args += ["-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1"]
            args += ["-movflags", "+faststart", "-f", "mp4"]
            try:
                with ctx.atomic("proxy.mp4") as tmp:
                    run_ffmpeg(
                        ctx,
                        [*args, str(tmp)],
                        duration_s=duration,
                        span=(0.0, 0.97),
                        message=f"encoding {out_h}p ({encoder})",
                    )
                break
            except MediaError as exc:
                last_error = exc
                if i + 1 < len(encoders):
                    ctx.log(
                        f"{encoder} failed ({exc}); falling back to {encoders[i + 1]}", "warning"
                    )
        else:
            assert last_error is not None
            raise last_error

        ctx.progress(0.98, "verifying")
        probe = ffprobe(ctx.path("proxy.mp4"))
        vstreams = [s for s in probe.get("streams", []) if s.get("codec_type") == "video"]
        if not vstreams:
            raise NonRetryableError("proxy has no video stream")
        v = vstreams[0]
        got = probe_duration(probe) or 0.0
        if duration and abs(got - duration) > max(2.0, 0.01 * duration):
            ctx.log(f"proxy duration {got:.2f}s differs from source {duration:.2f}s", "warning")
        size = ctx.path("proxy.mp4").stat().st_size
        ctx.log(f"proxy {v.get('width')}x{v.get('height')} {encoder}, {size / 1024**2:.1f} MB")
        return {
            "files": ["proxy.mp4"],
            "proxy": "proxy.mp4",
            "width": v.get("width"),
            "height": v.get("height"),
            "fps": fps_out,
            "duration_s": got,
            "encoder": encoder,
            "bytes": size,
            "has_audio": bool(ing.get("has_audio")),
            "keyframe_interval_s": cfg.keyframe_interval_s,
            "metrics": {"encoder": encoder, "proxy_mb": round(size / 1024**2, 1)},
        }

    @staticmethod
    def _encoders(cfg: ProxyConfig) -> list[str]:
        if cfg.encoder == "libx264":
            return ["libx264"]
        if cfg.encoder == "videotoolbox":
            return ["h264_videotoolbox", "libx264"]
        return ["h264_videotoolbox", "libx264"] if has_encoder("h264_videotoolbox") else ["libx264"]

    @staticmethod
    def _video_args(cfg: ProxyConfig, encoder: str, gop: int) -> list[str]:
        if encoder == "h264_videotoolbox":
            return [
                "-c:v", "h264_videotoolbox", "-q:v", str(cfg.videotoolbox_quality),
                "-profile:v", "high", "-g", str(gop), "-allow_sw", "1",
            ]  # fmt: skip
        return [
            "-c:v", "libx264", "-crf", str(cfg.x264_crf), "-preset", cfg.x264_preset,
            "-profile:v", "high", "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
        ]  # fmt: skip
