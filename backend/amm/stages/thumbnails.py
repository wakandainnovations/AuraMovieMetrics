"""thumbnails: sprite sheets (one thumbnail every 2 s) + a WebVTT index for timeline hover previews.

Decodes only the proxy's keyframes (`-skip_frame nokey`): the proxy has one every second, so this is
fast and each thumbnail is an exact frame at an even second.
"""

from __future__ import annotations

import math
import shutil
from typing import Any

from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services.media import ffprobe
from amm.stages._common import run_ffmpeg

SPRITES = "sprites"
VTT = "sprites/thumbs.vtt"


class ThumbnailsConfig(StageConfig):
    interval_s: float
    width: int
    columns: int
    rows: int
    jpeg_qscale: int


@register
class ThumbnailsStage(Stage):
    name = "thumbnails"
    version = "1"
    depends_on = ("proxy",)
    resource = "cpu"
    overlap = True
    config_model = ThumbnailsConfig
    label = "Thumbnails"
    description = "Sprite sheets (1 thumb / 2 s) + WebVTT index"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: ThumbnailsConfig = ctx.config
        proxy = ctx.upstream["proxy"]
        duration = float(proxy.get("duration_s") or ctx.movie.duration_s or 0)
        partial = ctx.path(".sprites.partial")
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True)
        vf = f"fps=1/{cfg.interval_s:g},scale={cfg.width}:-2,tile={cfg.columns}x{cfg.rows}"
        args = [
            "-skip_frame", "nokey", "-i", str(ctx.path(proxy["proxy"])), "-an", "-sn",
            "-vf", vf, "-q:v", str(cfg.jpeg_qscale), "-start_number", "1",
            str(partial / "sprite_%03d.jpg"),
        ]  # fmt: skip
        run_ffmpeg(
            ctx,
            args,
            duration_s=duration,
            span=(0.0, 0.95),
            message="rendering sprite sheets",
        )
        sheets = sorted(p.name for p in partial.glob("sprite_*.jpg"))
        if not sheets:
            raise RuntimeError("ffmpeg produced no sprite sheets")
        sheet = ffprobe(partial / sheets[0])["streams"][0]
        tile_w = int(sheet["width"]) // cfg.columns
        tile_h = int(sheet["height"]) // cfg.rows
        per_sheet = cfg.columns * cfg.rows
        # a trailing sliver (< 10% of an interval, e.g. container padding) gets no thumbnail
        count = min(len(sheets) * per_sheet, max(1, math.ceil(duration / cfg.interval_s - 0.1)))

        lines = ["WEBVTT", ""]
        for i in range(count):
            start = i * cfg.interval_s
            end = min((i + 1) * cfg.interval_s, duration) if duration else start + cfg.interval_s
            pos = i % per_sheet
            x, y = (pos % cfg.columns) * tile_w, (pos // cfg.columns) * tile_h
            lines += [
                f"{_ts(start)} --> {_ts(max(end, start + 0.001))}",
                f"{sheets[i // per_sheet]}#xywh={x},{y},{tile_w},{tile_h}",
                "",
            ]
        (partial / "thumbs.vtt").write_text("\n".join(lines))

        final = ctx.path(SPRITES)
        shutil.rmtree(final, ignore_errors=True)
        partial.rename(final)
        ctx.log(f"{count} thumbnails on {len(sheets)} sheet(s), {tile_w}x{tile_h} each")
        return {
            "files": [VTT, *(f"{SPRITES}/{s}" for s in sheets)],
            "vtt": VTT,
            "sheets": [f"{SPRITES}/{s}" for s in sheets],
            "count": count,
            "interval_s": cfg.interval_s,
            "tile_width": tile_w,
            "tile_height": tile_h,
            "columns": cfg.columns,
            "rows": cfg.rows,
        }


def _ts(t: float) -> str:
    ms = round(t * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"
