"""audio_events: curated movie events (explosion, gunshot, crowd, whistle, applause, laughter…) at
`hz` (1 Hz by default) from PANNs AudioSet tags.

Two sources: the mix (reusing `audio_segmentation`'s tags) and the `music` stem, i.e. everything
Demucs did not call voice. Effects live there with far less speech masking; Demucs has no separate
effects stem, so this is the "effects stem" for tagging. The category map, thresholds and icons
are in `taxonomy/audio.yaml`.

Writes `audio_events` rows (label = category id, evidence in `data`), `audio/tags/music.npz`,
`audio/events.json`, and the `audio.events` series (one column per category, 1 Hz).
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any, Literal

import numpy as np
from sqlalchemy import delete

from amm.db.models import AudioEvent
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import audio_events as svc
from amm.services.series import write_series
from amm.stages.audio_segmentation import load_tagger_for, load_tags, run_tagger, save_tags
from amm.taxonomy.loader import load_audio

TAGS_MUSIC = "audio/tags/music.npz"
EVENTS_JSON = "audio/events.json"


class AudioEventsConfig(StageConfig):
    tagger: Literal["panns", "heuristic"]
    device: Literal["auto", "mps", "cpu"]
    tag_hz: float
    chunk_s: float
    context_s: float
    hz: float  # event resolution
    merge_gap_s: float
    tag_music_stem: bool


@register
class AudioEventsStage(Stage):
    name = "audio_events"
    version = "1"
    depends_on = ("audio_separation", "audio_segmentation")
    resource = "gpu-heavy"
    config_model = AudioEventsConfig

    label = "Audio events"
    description = "AudioSet tagging at 1 Hz on the mix + music stem → curated movie events"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.loader import audio_taxonomy_hash

        return {"audio_taxonomy": audio_taxonomy_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: AudioEventsConfig = ctx.config
        seg, sep = ctx.upstream["audio_segmentation"], ctx.upstream["audio_separation"]
        tax = load_audio()
        if not seg.get("has_audio"):
            with ctx.db() as s:
                s.execute(delete(AudioEvent).where(AudioEvent.movie_id == ctx.movie.id))
            return {"files": [], "has_audio": False, "count": 0}

        mix, mix_hz, mix_model = load_tags(ctx.path(seg["tags_mix"]))
        sources = {"mix": svc.pool_max(mix.astype(np.float32), mix_hz, cfg.hz)}
        files = [EVENTS_JSON, "series/audio.events.parquet"]
        if cfg.tag_music_stem and sep.get("stems", {}).get("music"):
            tagger = load_tagger_for(ctx, cfg.tagger, cfg.device)
            try:
                music = run_tagger(
                    ctx,
                    tagger,
                    ctx.path(sep["stems"]["music"]),
                    cfg,
                    (0.02, 0.85),
                    "the music stem",
                )
                model = tagger.name
            finally:
                tagger.close()
            save_tags(ctx, TAGS_MUSIC, music, cfg.tag_hz, model)
            sources["music"] = svc.pool_max(music.astype(np.float32), cfg.tag_hz, cfg.hz)
            files.append(TAGS_MUSIC)

        ctx.progress(0.9, "detecting events")
        n = min(len(v) for v in sources.values())
        sources = {k: v[:n] for k, v in sources.items()}
        events, series = svc.detect(tax, sources, cfg.hz, cfg.merge_gap_s)
        rows = []
        for e in events:
            cat = tax.event(e.category)
            rows.append((e, cat, svc.event_data(e, cat)))
        with ctx.db() as s:
            s.execute(delete(AudioEvent).where(AudioEvent.movie_id == ctx.movie.id))
            s.add_all(
                AudioEvent(
                    movie_id=ctx.movie.id,
                    start_s=e.start_s,
                    end_s=e.end_s,
                    label=e.category,
                    confidence=round(e.peak, 4),
                    source=d["source"],
                    data=d,
                )
                for e, _cat, d in rows
            )
            t = (np.arange(n) + 0.5) / cfg.hz
            write_series(
                s,
                ctx.movie_dir,
                ctx.movie.id,
                "audio.events",
                t,
                series,
                cfg.hz,
                self.version,
                {"label": "Audio event scores", "unit": "p", "taxonomy": tax.version},
            )
        with ctx.atomic(EVENTS_JSON) as tmp:
            tmp.write_text(
                json.dumps(
                    {
                        "hz": cfg.hz,
                        "taxonomy": tax.version,
                        "sources": sorted(sources),
                        "tagger": mix_model,
                        "events": [
                            {"start_s": round(e.start_s, 2), "end_s": round(e.end_s, 2), **d}
                            for e, _c, d in rows
                        ],
                    },
                    separators=(",", ":"),
                )
            )
        counts = Counter(e.category for e in events)
        ctx.log(
            f"{len(events)} events from {', '.join(sorted(sources))}: "
            + ", ".join(f"{k} {v}" for k, v in counts.most_common())
        )
        return {
            "files": files,
            "has_audio": True,
            "count": len(events),
            "events_json": EVENTS_JSON,
            "tags_music": TAGS_MUSIC if "music" in sources else None,
            "counts": dict(counts),
            "sources": sorted(sources),
            "metrics": {"events": len(events), "sources": "+".join(sorted(sources))},
        }
