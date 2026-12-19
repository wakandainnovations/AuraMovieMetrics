"""characters: screen time, scenes present, faces per frame/scene, dialogue time and lead ranking
from the identified clusters (amm/services/characters).

Writes `characters` rows (replaced), `face_tracks.character_id`, the `faces.people` series (faces,
characters and leads on screen per sample), and `faces/characters.json` (ranking inputs, the
provisional speaker → character map, per-scene presence). `faces/characters_plan.json` keeps the
parameters for API re-derives after a cluster edit.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services.characters import CHARACTERS_JSON
from amm.services.faces_derive import CHARACTERS_PLAN, derive_characters


class LeadConfig(StageConfig):
    w_screen: float
    w_billing: float
    w_dialogue: float
    billing_half: float
    billing_unknown: float
    dialogue_floor: float
    n_leads: int
    role_pool: int


class CharactersConfig(StageConfig):
    min_character_s: float
    min_scene_overlap_s: float
    exclude_regions: list[str]
    speaker_min_share: float
    speaker_min_overlap_s: float
    lead: LeadConfig


@register
class CharactersStage(Stage):
    name = "characters"
    version = "3"  # 2: shot_s (in-shot screen time); 3: dialogue from speaker_identity (P10)
    depends_on = ("identity", "faces", "refine_scenes", "diarization", "speaker_identity")
    resource = "cpu"
    config_model = CharactersConfig
    label = "Characters & leads"
    description = "Screen time, scenes, dialogue time, lead ranking"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: CharactersConfig = ctx.config
        fps = float(ctx.upstream["faces"]["fps"])
        duration = float(ctx.movie.duration_s or 0.0)
        n_frames = int(np.ceil(duration * fps))
        with ctx.atomic(CHARACTERS_PLAN) as tmp:
            Path(tmp).write_text(json.dumps({"params": cfg.model_dump(), "fps": fps,
                                             "n_frames": n_frames}))  # fmt: skip
        ctx.progress(0.2, "screen time, scenes, dialogue")
        with ctx.db() as s:
            rows, summary = derive_characters(s, ctx.movie_dir, ctx.movie.id,
                                              stage_version=self.version)  # fmt: skip
        leads = [r for r in rows if r.is_lead]
        mapped = len(summary["speaker_map"])
        ctx.log(
            f"{len(rows)} characters; leads: "
            + (", ".join(f"{r.label} ({r.lead_role}, {r.screen_s / 60:.1f} min)" for r in leads)
               or "none")
            + f"; {mapped}/{summary['speakers_total']} voice clusters mapped to a character "
            f"({summary['dialogue_source']})"
        )  # fmt: skip
        return {
            "files": [CHARACTERS_PLAN, CHARACTERS_JSON],
            "characters_json": CHARACTERS_JSON,
            "metrics": {
                "characters": len(rows),
                "named": sum(1 for r in rows if r.name or r.person_id is not None),
                "leads": "; ".join(r.label for r in leads),
                "top_screen_min": round(rows[0].screen_s / 60, 2) if rows else 0,
                "speakers_mapped": mapped,
                "speakers": summary["speakers_total"],
            },
        }
