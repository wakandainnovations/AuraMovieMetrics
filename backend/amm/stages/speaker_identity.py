"""speaker_identity: diarization clusters → people, from active-speaker evidence (Hungarian
assignment), off-screen voices by voice similarity to the named speakers, line-level fixes and
human reassignments (amm/services/speaker_identity, speaker_derive).

1. Voices: one WeSpeaker embedding per dialogue line (MFCC fallback) → `speaker/voices.npz`
   (keyed by line time, so a re-derive matches them to the current utterances).
2. `speaker/identity_plan.json` keeps the parameters for API re-derives.
3. Derive: utterances get `person_id`, `character`, `data.speaker_id`; `speaker/speakers.json`
   holds the clusters (assignment, candidates, rationale) and the per-person dialogue metrics.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Literal

import numpy as np

from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import speaker_identity as si
from amm.services.speaker_derive import derive_speakers, load_lines


class SpeakerIdentityConfig(StageConfig):
    voice_backend: Literal["auto", "wespeaker", "mfcc", "none"]
    device: Literal["auto", "mps", "cpu"]
    max_embed_s: float
    min_line_frames: int
    min_speak_s: float
    min_rate: float
    min_score: float
    full_score: float
    extra_score: float
    voice_merge_sim: float
    voice_sim: float
    voice_margin: float
    voice_anchor_conf: float
    min_voice_lines: int
    line_p: float
    line_coverage: float
    line_margin: float
    line_other_max: float
    offscreen_coverage: float
    monologue_gap_s: float
    min_character_s: float


@register
class SpeakerIdentityStage(Stage):
    name = "speaker_identity"
    version = "1"
    depends_on = ("active_speaker", "identity", "audio_segmentation", "diarization")
    resource = "gpu-heavy"
    config_model = SpeakerIdentityConfig
    label = "Speaker identity"
    description = "Name the voices: active-speaker evidence → people; off-screen voices"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: SpeakerIdentityConfig = ctx.config
        with ctx.db() as s:
            lines = load_lines(s, ctx.movie.id)
        t0 = time.monotonic()
        backend = self._voices(ctx, cfg, lines)
        voice_s = time.monotonic() - t0
        params = cfg.model_dump(exclude={"voice_backend", "device", "max_embed_s"})
        with ctx.atomic(si.SPEAKER_PLAN) as tmp:
            Path(tmp).write_text(json.dumps({
                "params": params, "voice_backend": backend,
                "asd_method": ctx.upstream["active_speaker"].get("method"),
            }))  # fmt: skip
        ctx.progress(0.8, "assigning voices to people")
        with ctx.db() as s:
            doc = derive_speakers(s, ctx.movie_dir, ctx.movie.id)
        cl = doc["clusters"]
        named = [c for c in cl if c["key"]]
        by_src: dict[str, int] = {}
        for c in named:
            by_src[c["source"]] = by_src.get(c["source"], 0) + 1
        top = list(doc["people"].values())[:6]
        ctx.log(
            f"{len(named)}/{len(cl)} voice clusters named ({by_src}); "
            f"{doc['resolved_share']:.0%} of dialogue attributed; {doc['lines_overridden']} lines "
            f"re-attributed by the picture; voices ({backend}) in {voice_s:.0f} s. Top: "
            + "; ".join(f"{p['label']} {p['dialogue_s'] / 60:.1f} min, {p['lines']} lines"
                        for p in top)
        )  # fmt: skip
        stale = [e for e in doc["edits"] if not e["applied"]]
        if stale:
            ctx.log(f"{len(stale)} speaker edit(s) no longer apply", "warning")
        return {
            "files": [si.SPEAKER_PLAN, si.SPEAKERS_JSON]
            + ([si.VOICES_NPZ] if backend != "none" else []),
            "speakers_json": si.SPEAKERS_JSON,
            "metrics": {
                "clusters": len(cl),
                "named_clusters": len(named),
                "by_visual": by_src.get("visual", 0),
                "by_voice": by_src.get("voice", 0),
                "unresolved": len(cl) - len(named),
                "offscreen": sum(1 for c in cl if c["offscreen"]),
                "resolved_share": doc["resolved_share"],
                "lines_overridden": doc["lines_overridden"],
                "people": len(doc["people"]),
            },
        }

    def _voices(self, ctx: StageContext, cfg: SpeakerIdentityConfig, lines: list[si.Line]) -> str:
        if cfg.voice_backend == "none" or not lines:
            ctx.path(si.VOICES_NPZ).unlink(missing_ok=True)
            return "none"
        from amm.ml.device import resolve_device
        from amm.ml.diarize import DiarizationUnavailable, Embedder, _read_segments, embed_segments

        stem = ctx.path(ctx.upstream["audio_segmentation"]["stems"]["dialogue"])
        order = ["wespeaker", "mfcc"] if cfg.voice_backend == "auto" else [cfg.voice_backend]
        emb_fn = None
        for b in order:
            try:
                emb_fn = Embedder(b, resolve_device(cfg.device))  # type: ignore[arg-type]
                break
            except DiarizationUnavailable as exc:
                ctx.log(f"voice embedder {b} unavailable: {exc}", "warning")
        if emb_fn is None:
            ctx.path(si.VOICES_NPZ).unlink(missing_ok=True)
            return "none"
        ctx.progress(0.05, f"voice embeddings ({emb_fn.backend})")
        wins = [(ln.start, ln.end) for ln in lines]
        out = []
        try:
            for k in range(0, len(wins), 512):
                ctx.check_cancelled()
                segs = _read_segments(stem, wins[k : k + 512], cfg.max_embed_s)
                out.append(embed_segments(emb_fn, segs))
                ctx.progress(0.05 + 0.7 * min(1.0, (k + 512) / len(wins)), "voice embeddings")
        finally:
            emb_fn.close()
        emb = np.concatenate(out).astype(np.float32)
        with ctx.atomic(si.VOICES_NPZ) as tmp, open(tmp, "wb") as fh:
            np.savez_compressed(fh, emb=emb, start_s=np.asarray([w[0] for w in wins]),
                                end_s=np.asarray([w[1] for w in wins]))  # fmt: skip
        return emb_fn.backend
