"""transcript_qc: our transcript against the embedded subtitles (when the file has any).

For each text subtitle track in a language we can compare with — the utterances' original
language (→ `text_original`) or English (→ `text_en`) — report a windowed word error rate (the
cue text as reference; "WER-ish": subtitles are condensed, so 0.3-0.5 is normal for good ASR),
time coverage both ways, and the start/end offsets of confidently matched cue ↔ line pairs (the
subtitle sync check). Results go to `speech/qc.json` and the stage outputs.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from amm.db.models import Utterance
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import transcript as tr
from amm.services.segments import parse_vtt
from amm.taxonomy.speech import load_speech

QC_JSON = "speech/qc.json"


class TranscriptQcConfig(StageConfig):
    window_s: float
    match_within_s: float
    min_jaccard: float


@register
class TranscriptQcStage(Stage):
    name = "transcript_qc"
    version = "1"
    depends_on = ("ingest", "translate")
    resource = "cpu"
    overlap = True
    config_model = TranscriptQcConfig
    label = "Transcript check"
    description = "Agreement with embedded subtitles (WER-ish, coverage, timing)"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: TranscriptQcConfig = ctx.config
        tax = load_speech()
        subtitles = ctx.upstream["ingest"].get("subtitles") or []
        with ctx.db() as s:
            rows = list(
                s.scalars(
                    select(Utterance)
                    .where(Utterance.movie_id == ctx.movie.id, Utterance.kind == "dialogue")
                    .order_by(Utterance.start_s)
                )
            )
            for r in rows:
                s.expunge(r)
        asr_rows = [r for r in rows if r.source == "asr"]
        langs = {r.language for r in asr_rows if r.language}
        reports: list[dict[str, Any]] = []
        note: str | None = None
        if rows and not asr_rows:
            # the transcript *is* a subtitle track (ASR fallback): nothing independent to check
            note = "transcript comes from the subtitles (ASR fallback); no independent check"
            subtitles = []
        for i, sub in enumerate(subtitles):
            if sub.get("kind") != "text" or not sub.get("vtt"):
                continue
            lang = tax.from_tag(sub.get("language"))
            if lang in langs:
                which = "text_original"
                lines = [
                    tr.Cue(r.start_s, r.end_s, r.text_original)
                    for r in asr_rows
                    if r.language == lang
                ]
            elif lang == "en":
                which = "text_en"
                lines = [tr.Cue(r.start_s, r.end_s, r.text_en or "") for r in asr_rows if r.text_en]
            else:
                continue
            cues = [
                tr.Cue(a, b, t)
                for a, b, t in parse_vtt(ctx.path(sub["vtt"]).read_text("utf-8", errors="replace"))
            ]
            rep = tr.subtitle_agreement(
                lines,
                cues,
                which="text",
                window_s=cfg.window_s,
                match_within_s=cfg.match_within_s,
                min_jaccard=cfg.min_jaccard,
            )
            rep.update({"track": i, "language": sub.get("language"), "compared": which})
            reports.append(rep)
            so = rep.get("start_offset_s") or {}
            ctx.log(
                f"subtitle track {i} ({sub.get('language')}) vs {which}: WER {rep.get('wer')}, "
                f"cue time covered {rep.get('cue_time_covered')}, {rep.get('matched')} matched "
                f"cues, start offset median {so.get('median')} s (|Δ| median "
                f"{so.get('median_abs')}, p90 {so.get('p90_abs')})"
            )
        if not reports:
            note = note or "no comparable subtitle track (none embedded, or in another language)"
            ctx.log(note)
        with ctx.atomic(QC_JSON) as tmp:
            tmp.write_text(json.dumps({"tracks": reports, "note": note}, separators=(",", ":")))
        best = min(
            (r for r in reports if r.get("wer") is not None),
            key=lambda r: r["wer"],
            default=None,
        )
        return {
            "files": [QC_JSON],
            "qc_json": QC_JSON,
            "tracks": [{k: v for k, v in r.items() if k != "windows"} for r in reports],
            "note": note,
            "metrics": {
                "subtitle_wer": best.get("wer") if best else None,
                "subtitle_start_offset_abs_median_s": (best.get("start_offset_s") or {}).get(
                    "median_abs"
                )
                if best
                else None,
                "tracks_compared": len(reports),
            },
        }
