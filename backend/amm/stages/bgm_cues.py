"""bgm_cues: background-score cues, recurring themes (theme_ids) and BGM drops
(see `amm.services.bgm` for the method).

Reads the audio classes (`audio/segments.json`), the music stem and the `audio.music_energy`
series. Writes `bgm_cues` rows (theme id, energy, mood, drops and a rationale in `data`),
`embeddings/bgm.npz` (cue embeddings, for P11/P13 to link themes to characters) and
`audio/bgm.json`.
"""

from __future__ import annotations

import json
from typing import Any, Literal

import numpy as np
from sqlalchemy import delete

from amm.db.models import BgmCue
from amm.ml import audio_io
from amm.ml.clap import MusicEmbedder, load_music_embedder
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import bgm as svc
from amm.services.series import read_series
from amm.taxonomy.loader import load_audio

NPZ = "embeddings/bgm.npz"
BGM_JSON = "audio/bgm.json"


class BgmCuesConfig(StageConfig):
    embedder: Literal["clap", "chroma"]
    model: str
    device: Literal["auto", "mps", "cpu"]
    batch: int
    cues: svc.CueConfig
    themes: svc.ThemeConfig
    drops: svc.DropConfig


@register
class BgmCuesStage(Stage):
    name = "bgm_cues"
    version = "1"
    depends_on = ("audio_separation", "audio_segmentation", "audio_features")
    resource = "gpu-heavy"
    config_model = BgmCuesConfig

    label = "BGM cues"
    description = "Score cues → CLAP embeddings → recurring themes; BGM drops"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.loader import audio_taxonomy_hash

        return {"audio_taxonomy": audio_taxonomy_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: BgmCuesConfig = ctx.config
        sep, seg = ctx.upstream["audio_separation"], ctx.upstream["audio_segmentation"]
        if not seg.get("has_audio"):
            with ctx.db() as s:
                s.execute(delete(BgmCue).where(BgmCue.movie_id == ctx.movie.id))
            return {"files": [], "has_audio": False, "count": 0}
        segments = json.loads(ctx.path(seg["segments_json"]).read_text())["segments"]
        spans = svc.music_spans(segments, cfg.cues)
        music = ctx.path(sep["stems"]["music"])
        energy = read_series(ctx.path("series/audio.music_energy.parquet"))
        et, ev = energy.t, energy.columns["value"]

        cues = [svc.Cue(a, b, svc.windows_for(a, b, cfg.cues)) for a, b in spans]
        emb_model, moods = "none", load_audio().bgm_moods
        if cues:
            embedder = self._load(ctx, cfg)
            emb_model = embedder.name
            try:
                cues = self._embed_and_split(ctx, embedder, music, cues, cfg)
                if embedder.has_text:
                    text = embedder.embed_text([m.prompt for m in moods])
                    for c in cues:
                        if c.emb is not None:
                            c.mood = svc.mood(
                                c.emb, text, [m.id for m in moods], cfg.themes.mood_temperature
                            )
            finally:
                embedder.close()
        svc.assign_themes(cues, cfg.themes)

        drops = svc.find_drops(et, ev, cfg.drops)
        for c in cues:
            sel = (et >= c.start_s) & (et < c.end_s)
            c.energy = round(float(ev[sel].mean()), 3) if sel.any() else None
        unplaced = 0
        for d in drops:
            host = next((c for c in cues if c.start_s - 1.0 <= d["t"] < c.end_s), None)
            if host is None:
                unplaced += 1
                continue
            host.drops.append(d)

        rows = [self._row(ctx.movie.id, c) for c in cues]
        with ctx.db() as s:
            s.execute(delete(BgmCue).where(BgmCue.movie_id == ctx.movie.id))
            s.add_all(rows)
        ctx.path("embeddings").mkdir(parents=True, exist_ok=True)
        dim = next((len(c.emb) for c in cues if c.emb is not None), 0)
        with ctx.atomic(NPZ) as tmp, open(tmp, "wb") as fh:
            np.savez_compressed(
                fh,
                emb=np.stack(
                    [c.emb if c.emb is not None else np.zeros(dim, np.float32) for c in cues]
                )
                if cues
                else np.zeros((0, 0), np.float32),
                start_s=np.asarray([c.start_s for c in cues]),
                end_s=np.asarray([c.end_s for c in cues]),
                theme_id=np.asarray([c.theme_id or 0 for c in cues], np.int32),
                model=np.asarray(emb_model),
            )
        themes = sorted({c.theme_id for c in cues if c.theme_id})
        recurring = sorted({c.theme_id for c in cues if c.theme_id and c.theme_size > 1})
        with ctx.atomic(BGM_JSON) as tmp:
            tmp.write_text(
                json.dumps(
                    {
                        "model": emb_model,
                        "themes": len(themes),
                        "recurring": recurring,
                        "cues": [
                            {
                                "start_s": round(c.start_s, 2),
                                "end_s": round(c.end_s, 2),
                                **r.data,
                                "theme_id": c.theme_id,
                            }
                            for c, r in zip(cues, rows, strict=True)
                        ],
                        "drops": drops,
                    },
                    separators=(",", ":"),
                )
            )
        n_drops = sum(len(c.drops) for c in cues)
        ctx.log(
            f"{len(cues)} BGM cues ({sum(c.duration for c in cues) / 60:.1f} min) → "
            f"{len(themes)} themes, {len(recurring)} recurring; {n_drops} drops "
            f"({unplaced} energy rises outside music cues ignored: the music stem also carries "
            f"effects); embedder {emb_model}"
        )
        return {
            "files": [NPZ, BGM_JSON],
            "has_audio": True,
            "count": len(cues),
            "themes": len(themes),
            "recurring_themes": recurring,
            "drops": n_drops,
            "embedder": emb_model,
            "bgm_json": BGM_JSON,
            "metrics": {
                "cues": len(cues),
                "themes": len(themes),
                "drops": n_drops,
                "embedder": emb_model,
            },
        }

    @staticmethod
    def _row(movie_id: int, c: svc.Cue) -> BgmCue:
        recurring = c.theme_size > 1
        top_mood = next(iter(c.mood), None)
        why = (
            f"music for {c.duration:.0f} s; theme {c.theme_id} "
            + (
                f"recurs in {c.theme_size} cues (fit {c.confidence:.2f})"
                if recurring and c.confidence is not None
                else "appears once"
            )
            + (f"; mood {top_mood}" if top_mood else "")
            + (f"; {len(c.drops)} drop(s)" if c.drops else "")
            + (f"; split: {c.split_reason}" if c.split_reason else "")
        )
        return BgmCue(
            movie_id=movie_id,
            start_s=c.start_s,
            end_s=c.end_s,
            theme_id=c.theme_id,
            energy=c.energy,
            mood=c.mood,
            confidence=c.confidence,
            data={
                "recurring": recurring,
                "theme_size": c.theme_size,
                "drops": c.drops,
                "windows": len(c.windows),
                "split_reason": c.split_reason,
                "rationale": why,
            },
        )

    def _embed_and_split(
        self,
        ctx: StageContext,
        embedder: MusicEmbedder,
        music: Any,
        cues: list[svc.Cue],
        cfg: BgmCuesConfig,
    ) -> list[svc.Cue]:
        inf = audio_io.info(music)
        batch = ctx.batch(cfg.batch)
        out: list[svc.Cue] = []
        for i, c in enumerate(cues):
            ctx.check_cancelled()
            a, b = round(c.start_s * inf.sample_rate), round(c.end_s * inf.sample_rate)
            x = audio_io.read(music, a, max(1, b - a), mono=True, sr_out=embedder.sample_rate)
            clips = []
            for ws, we in c.windows:
                lo = round((ws - c.start_s) * embedder.sample_rate)
                hi = round((we - c.start_s) * embedder.sample_rate)
                clips.append(x[max(0, lo) : max(lo + 1, hi)])
            emb = np.concatenate(
                [embedder.embed(clips[j : j + batch]) for j in range(0, len(clips), batch)]
            )
            out.extend(svc.split_cue(c, emb, cfg.cues))
            ctx.progress(
                0.05 + 0.85 * (i + 1) / len(cues),
                f"embedding cue {i + 1}/{len(cues)} ({embedder.device})",
            )
        return out

    @staticmethod
    def _load(ctx: StageContext, cfg: BgmCuesConfig) -> MusicEmbedder:
        from amm.ml.device import resolve_device

        if cfg.embedder == "chroma":
            return load_music_embedder("chroma", "", "cpu")
        try:
            return load_music_embedder("clap", cfg.model, resolve_device(cfg.device))
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            ctx.log(
                f"Could not load CLAP {cfg.model} ({exc}); using chroma embeddings (no mood).",
                "warning",
            )
            return load_music_embedder("chroma", "", "cpu")
