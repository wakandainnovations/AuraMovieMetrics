"""diarization: who speaks when, mapped onto the ASR lines → the `utterances` table.

Backends (`amm.ml.diarize`): pyannote 3.1 with `HF_TOKEN` (overlap-aware), else WeSpeaker
embeddings + clustering on the VAD speech (open model), else MFCC clustering. `auto` tries them
in that order and logs why one was skipped.

Speakers are per-word (max overlap); a line is split where the speaker changes (short runs are
absorbed); a word overlapped by a second speaker's turn marks the line as overlapping. Clusters
become S1..SN by talk time (P10 names them). Lyrics lines have no speaker.

Writes `utterances` (original text, romanization, words, language + code-mixing, ASR evidence),
`speech/diarization.json` (turns + speakers) and `speech/scene_features.parquet` (per-second
speech / speaker / language shares: the scenes stage's transcript continuity signal).
"""

from __future__ import annotations

import json
import time
from typing import Any, Literal

from sqlalchemy import delete

from amm.core.config import get_settings
from amm.db.models import Utterance
from amm.ml import audio_io
from amm.ml.diarize import (
    ClusterConfig,
    DiarizationResult,
    DiarizationUnavailable,
    line_diarize,
    pyannote_diarize,
)
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import speech_text as stx
from amm.services import transcript as tr
from amm.stages.asr import load_lines
from amm.taxonomy.speech import load_speech, speech_taxonomy_hash

DIAR_JSON = "speech/diarization.json"
SCENE_FEATURES = "speech/scene_features.parquet"


class DiarizationConfig(StageConfig):
    backend: Literal["auto", "pyannote", "wespeaker", "mfcc", "none"]
    pyannote_model: str
    device: Literal["auto", "mps", "cpu"]
    threshold: float
    line_min_s: float
    max_embed_s: float
    min_speaker_s: float
    max_speakers: int | None
    window_s: float
    hop_s: float
    split_check_s: float
    split_min_s: float
    split_margin: float
    min_run_words: int
    min_run_s: float
    overlap_min_s: float


def utterance_rows(movie_id: int, lines: list[tr.Line], backend: str) -> list[Utterance]:
    tax = load_speech()
    rows = []
    for i, ln in enumerate(sorted(lines, key=lambda x: (x.start, x.end))):
        roman = (
            stx.romanize(ln.text, tax) if tax.script_of_language(ln.language) != "latin" else None
        )
        rows.append(
            Utterance(
                movie_id=movie_id,
                idx=i,
                start_s=ln.start,
                end_s=ln.end,
                kind=ln.kind,
                speaker_cluster=ln.speaker,
                text_original=ln.text,
                text_roman=roman,
                text_en=ln.text if ln.language == "en" else None,
                language=ln.language,
                source=ln.source,
                confidence=ln.confidence,
                overlap=ln.overlap,
                words=[[round(w.s, 3), round(w.e, 3), w.w, round(w.p, 3)] for w in ln.words],
                data={
                    "asr": ln.asr,
                    "lang_probs": ln.lang_probs,
                    "code_mix": stx.code_mix(ln.text, ln.language, tax),
                    "flags": ln.flags,
                    "speakers_overlapping": ln.speakers_overlapping,
                    "diarization": {"backend": backend, **ln.diar},
                    "translation": {"source": "original"} if ln.language == "en" else {},
                },
            )
        )
    return rows


@register
class DiarizationStage(Stage):
    name = "diarization"
    version = "1"
    depends_on = ("audio_segmentation", "asr")
    resource = "gpu-heavy"
    config_model = DiarizationConfig
    label = "Speaker diarization"
    description = "Speaker turns (pyannote 3.1 / WeSpeaker clustering) → utterances"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        return {"speech_taxonomy": speech_taxonomy_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: DiarizationConfig = ctx.config
        asr = ctx.upstream["asr"]
        lines, asr_data = load_lines(ctx, asr["asr_json"])
        t0 = time.monotonic()
        speech: list[tuple[float, float]] = []
        if asr.get("vad_json"):
            vad = json.loads(ctx.path(asr["vad_json"]).read_text())
            speech = [(float(a), float(b)) for a, b in vad["speech"]]
        if not speech:  # subtitle fallback: speech = the dialogue lines themselves
            from amm.ml.vad import merge

            speech = merge((ln.start, ln.end) for ln in lines if ln.kind == "dialogue")

        units = [(ln.start, ln.end) for ln in lines if ln.kind == "dialogue"]
        result = self._diarize(ctx, cfg, speech, units)
        turns = result.turns if result else []
        ctx.progress(0.85, "mapping speakers onto words")
        lines = tr.assign_speakers(
            lines,
            turns,
            min_run_words=cfg.min_run_words,
            min_run_s=cfg.min_run_s,
            overlap_min_s=cfg.overlap_min_s,
        )
        if result and not result.overlap_capable:
            for ln in lines:
                ln.overlap, ln.speakers_overlapping = False, []
        # margins (embedding backends): the lowest window margin under each line
        if turns and turns[0].margin is not None:
            import bisect

            starts = [t.start for t in turns]
            for ln in lines:
                if ln.speaker is None:
                    continue
                k = max(0, bisect.bisect_right(starts, ln.start) - 1)
                ms = [
                    t.margin
                    for t in turns[k : k + 12]
                    if t.start < ln.end and t.end > ln.start and t.margin is not None
                ]
                if ms:
                    ln.diar["margin"] = round(min(ms), 3)
        mapping, speakers = tr.rename_speakers(lines, turns)
        backend = result.backend if result else "none"

        # scene features + persist
        duration = audio_io.info(
            ctx.path(ctx.upstream["audio_segmentation"]["stems"]["dialogue"])
        ).duration_s
        t, cols = tr.scene_features(lines, duration)
        import pyarrow as pa
        import pyarrow.parquet as pq

        with ctx.atomic(SCENE_FEATURES) as tmp:
            pq.write_table(pa.table({"t": t, **cols}), tmp)
        with ctx.atomic(DIAR_JSON) as tmp:
            tmp.write_text(
                json.dumps(
                    {
                        "backend": backend,
                        "info": result.info if result else {},
                        "overlap_capable": bool(result and result.overlap_capable),
                        "speakers": speakers,
                        "turns": [
                            [t.start, t.end, mapping.get(t.speaker, t.speaker), t.margin]
                            for t in turns
                        ],
                    },
                    separators=(",", ":"),
                )
            )
        rows = utterance_rows(ctx.movie.id, lines, backend)
        with ctx.db() as s:
            s.execute(delete(Utterance).where(Utterance.movie_id == ctx.movie.id))
            s.add_all(rows)
        n_split = sum("split_at_speaker_change" in ln.flags for ln in lines)
        n_ov = sum(ln.overlap for ln in lines)
        ctx.log(
            f"{len(speakers)} speakers via {backend} in {time.monotonic() - t0:.0f} s; "
            f"{len(rows)} utterances ({n_split} from speaker-change splits, {n_ov} overlapping); "
            "talk time "
            + ", ".join(f"{sp['id']} {sp['talk_s'] / 60:.1f} min" for sp in speakers[:6])
        )
        return {
            "files": [DIAR_JSON, SCENE_FEATURES],
            "diarization_json": DIAR_JSON,
            "backend": backend,
            "speakers": len(speakers),
            "utterances": len(rows),
            "film_language": asr_data.get("film_language"),
            "scene_features": {"transcript": SCENE_FEATURES},
            "metrics": {
                "speakers": len(speakers),
                "utterances": len(rows),
                "backend": backend,
                "overlapping": n_ov,
            },
        }

    def _diarize(
        self,
        ctx: StageContext,
        cfg: DiarizationConfig,
        speech: list[tuple[float, float]],
        units: list[tuple[float, float]],
    ) -> DiarizationResult | None:
        """`units`: the dialogue lines (embedding backends cluster one embedding per line)."""
        if cfg.backend == "none" or not speech or not units:
            return None
        from amm.ml.device import resolve_device

        dialogue = ctx.path(ctx.upstream["audio_segmentation"]["stems"]["dialogue"])
        device = resolve_device(cfg.device)
        cc = ClusterConfig(
            threshold=cfg.threshold,
            line_min_s=cfg.line_min_s,
            max_embed_s=cfg.max_embed_s,
            min_speaker_s=cfg.min_speaker_s,
            max_speakers=cfg.max_speakers,
            window_s=cfg.window_s,
            hop_s=cfg.hop_s,
            split_check_s=cfg.split_check_s,
            split_min_s=cfg.split_min_s,
            split_margin=cfg.split_margin,
        )
        order = ["pyannote", "wespeaker", "mfcc"] if cfg.backend == "auto" else [cfg.backend]
        token = get_settings().hf_token
        for b in order:
            ctx.check_cancelled()
            ctx.progress(0.05, f"diarizing ({b})")
            try:
                if b == "pyannote":
                    return pyannote_diarize(
                        dialogue,
                        token.get_secret_value() if token else None,
                        cfg.pyannote_model,
                        device,
                        cfg.max_speakers,
                    )
                return line_diarize(
                    dialogue,
                    units,
                    cc,
                    "wespeaker" if b == "wespeaker" else "mfcc",
                    device,
                    should_stop=lambda: ctx.cancelled,
                )
            except DiarizationUnavailable as exc:
                if cfg.backend != "auto":
                    raise
                ctx.log(f"diarization backend {b} unavailable: {exc}", "warning")
            except InterruptedError:
                ctx.check_cancelled()
                raise
        return None
