"""credits_ocr: read the credit cards.

Spans = the credit regions (P05 `credit_regions`, plus any manual ones) padded by `pad_s`, and
short text-on-dark runs anywhere in the film (title cards). Each span is decoded from the source
at `sample_fps` (≤ `max_width` px wide, display aspect) and fed to `CreditsReader`
(`amm.services.credits_ocr`): near-duplicate frames are skipped, crawls are stitched at the text
level, the persistent-text mask from `shots` drops logo / subtitle-band lines.

OCR is Apple Vision. For a movie in an Indic language, frames whose visible text Vision leaves
mostly unread go to EasyOCR when it is installed (`indic: auto`); otherwise they are counted as
`unread_frames` and logged.

Writes `credits/ocr.json` (cards → lines with text, confidence, box, first/last timecode, times
seen, engine) and one JPEG per card (`credits/cards/NNNN.jpg`, the frame with most lines) for
the UI's evidence view.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import formats
from amm.services.credits_ocr import (
    Card,
    CreditsReader,
    LogoParams,
    ReaderParams,
    Span,
    drop_logos,
    find_logos,
    inline_card_spans,
)

OCR_JSON = "credits/ocr.json"
CARDS_DIR = "credits/cards"
REGION_KINDS = ("opening_credits", "title_card", "end_credits")
INDIC = ("ta", "te", "kn", "hi", "mr", "bn")


class ReaderConfig(StageConfig):
    change_level: int
    change_frac: float
    max_ocr_gap_s: float
    scroll_min_s: float
    scroll_ocr_step: float
    scroll_min_response: float
    same_card_jaccard: float
    line_merge_ratio: float
    mask_overlap_max: float
    min_conf: float
    unread_coverage: float
    latin_only: bool


class LogoConfig(StageConfig):
    min_spans: int
    min_share: float
    pad: float


class InlineConfig(StageConfig):
    text_min: float
    dark_min: float
    min_s: float
    max_s: float
    max_cards: int


class CreditsOcrConfig(StageConfig):
    engine: str
    languages: list[str]
    accurate: bool
    language_correction: bool
    indic: str
    sample_fps: float
    max_width: int
    pad_s: float
    card_frame_width: int
    reader: ReaderConfig
    logos: LogoConfig
    inline: InlineConfig


def merge_spans(spans: list[Span]) -> list[Span]:
    """Overlapping spans (opening credits ⊃ title card) are decoded once, as the outer kind."""
    out: list[Span] = []
    for s in sorted(spans, key=lambda s: (s.start_s, -s.end_s)):
        if out and s.start_s <= out[-1].end_s:
            if s.end_s > out[-1].end_s:
                out[-1].end_s = s.end_s
            continue
        out.append(Span(s.kind, s.start_s, s.end_s, s.source, s.confidence))
    return out


def persistent_mask(shots_doc: dict[str, Any]) -> np.ndarray | None:
    pt = shots_doc.get("persistent_text") or {}
    grid = pt.get("grid")
    if not grid:
        return None
    gw, gh = int(grid[0]), int(grid[1])
    m = np.zeros((gh, gw), bool)
    for x, y in pt.get("cells") or []:
        if 0 <= y < gh and 0 <= x < gw:
            m[y, x] = True
    return m


@register
class CreditsOcrStage(Stage):
    name = "credits_ocr"
    version = "1"
    depends_on = ("ingest", "proxy", "shots", "credit_regions")
    resource = "cpu"
    overlap = True
    config_model = CreditsOcrConfig
    label = "Credits OCR"
    description = "Read opening/end credits and title cards (Apple Vision; crawls stitched)"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        import pyarrow.parquet as pq
        from sqlalchemy import select

        from amm.db.models import Region

        cfg: CreditsOcrConfig = ctx.config
        shots_out = ctx.upstream["shots"]
        shots_doc = json.loads(ctx.path(shots_out["shots_json"]).read_text())
        duration = float(ctx.movie.duration_s or ctx.upstream["ingest"].get("duration_s") or 0)
        mask = persistent_mask(shots_doc)

        with ctx.db() as s:
            regions = list(
                s.scalars(
                    select(Region).where(
                        Region.movie_id == ctx.movie.id, Region.kind.in_(REGION_KINDS)
                    )
                )
            )
            region_spans = [
                Span(
                    r.kind,
                    max(0.0, r.start_s - cfg.pad_s),
                    min(duration or r.end_s, r.end_s + cfg.pad_s),
                    "region" if r.source == "auto" else r.source,
                    r.confidence,
                )
                for r in regions
            ]
        table = pq.read_table(ctx.path(shots_out["frame_stats"]))
        stats = {c: np.asarray(table.column(c).to_numpy(), np.float64) for c in table.column_names}
        inline = inline_card_spans(
            stats,
            float(shots_out["sample_fps"]),
            [(s.start_s, s.end_s) for s in region_spans],
            **cfg.inline.model_dump(),
        )
        spans = merge_spans(region_spans) + inline
        spans.sort(key=lambda s: s.start_s)
        total_s = sum(s.end_s - s.start_s for s in spans)
        ctx.log(
            f"{len(spans)} spans to read ({total_s:.0f} s): "
            + ", ".join(f"{s.kind} {s.start_s:.0f}-{s.end_s:.0f}" for s in spans[:8])
            + (" …" if len(spans) > 8 else "")
        )

        engine_note: dict[str, Any] = {"engine": cfg.engine}
        ocr = self._ocr(cfg, engine_note)
        extra = self._indic(cfg, ctx, engine_note) if ocr is not None else None
        cards_dir = ctx.path(CARDS_DIR)
        if cards_dir.exists():
            for f in cards_dir.glob("*.jpg"):
                f.unlink()
        cards_dir.mkdir(parents=True, exist_ok=True)

        reader: CreditsReader | None = None
        t0 = time.monotonic()
        if ocr is not None and spans:
            reader = self._read(ctx, cfg, spans, ocr, extra, mask, total_s)
        cards = reader.cards if reader else []
        stats_out = dict(reader.stats) if reader else {}
        lp = LogoParams(**cfg.logos.model_dump())
        logos = find_logos(cards, lp)
        if logos:
            stats_out["logo_lines"] = drop_logos(cards, logos, lp)
            ctx.log(
                "on-screen logos dropped: "
                + ", ".join(f"{lg['text']!r} ({lg['cards']} cards)" for lg in logos)
            )
        empty = [c for c in cards if not c.lines]
        for c in empty:
            if c.frame:
                ctx.path(c.frame).unlink(missing_ok=True)
        cards = [c for c in cards if c.lines]
        for i, c in enumerate(cards):
            c.idx = i
        if stats_out.get("unread_frames"):
            from amm.ml.ocr import EASYOCR_LANG

            indic = [x for x in ctx.movie.languages or [] if x in EASYOCR_LANG]
            ctx.log(
                f"{stats_out['unread_frames']} frames had text Vision could not read"
                + (f" (likely {', '.join(indic)} script); install the `indic` extra for EasyOCR"
                   if indic else " (stylised or foreign text)"),
                "warning" if indic else "info",
            )  # fmt: skip
        n_lines = sum(len(c.lines) for c in cards)
        doc = {
            "version": 1,
            "engine": engine_note,
            "spans": [vars(s) for s in spans],
            "logos": logos,
            "cards": [c.to_json() for c in cards],
            "stats": stats_out,
        }
        with ctx.atomic(OCR_JSON) as tmp:
            Path(tmp).write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
        secs = time.monotonic() - t0
        ctx.log(
            f"read {stats_out.get('reads', 0)} of {stats_out.get('frames', 0)} frames in "
            f"{secs:.0f} s: {len(cards)} cards, {n_lines} lines"
        )
        return {
            "files": [OCR_JSON],
            "ocr_json": OCR_JSON,
            "engine": engine_note,
            "metrics": {
                "spans": len(spans),
                "span_s": round(total_s, 1),
                "cards": len(cards),
                "lines": n_lines,
                "reads": stats_out.get("reads", 0),
                "frames": stats_out.get("frames", 0),
                "unread_frames": stats_out.get("unread_frames", 0),
                "seconds": round(secs, 1),
            },
        }

    # -- engines ----------------------------------------------------------------------------
    @staticmethod
    def _ocr(cfg: CreditsOcrConfig, note: dict[str, Any]) -> Any:
        if cfg.engine == "none":
            note["status"] = "off"
            return None
        from amm.ml.ocr import OcrUnavailable, VisionOcr

        try:
            v = VisionOcr(
                cfg.languages, accurate=cfg.accurate, language_correction=cfg.language_correction
            )
        except OcrUnavailable as exc:
            note.update(status="unavailable", reason=str(exc))
            return None
        note["status"] = "ok"
        return v.read

    @staticmethod
    def _indic(cfg: CreditsOcrConfig, ctx: StageContext, note: dict[str, Any]) -> Any:
        from amm.ml.ocr import EASYOCR_LANG, EasyOcrBackend, OcrUnavailable

        langs = [EASYOCR_LANG[x] for x in ctx.movie.languages if x in EASYOCR_LANG]
        if cfg.indic == "off" or not langs:
            note["indic"] = "off" if cfg.indic == "off" else "not needed"
            return None
        try:
            backend = EasyOcrBackend(langs)
        except OcrUnavailable as exc:
            note["indic"] = f"unavailable: {exc}"
            ctx.log(str(exc), "warning")
            return None
        note["indic"] = f"easyocr {langs}"
        return backend.read

    # -- decode + read ----------------------------------------------------------------------
    def _read(
        self,
        ctx: StageContext,
        cfg: CreditsOcrConfig,
        spans: list[Span],
        ocr: Any,
        extra: Any,
        mask: np.ndarray | None,
        total_s: float,
    ) -> CreditsReader:
        import cv2

        from amm.ml.frames import TextParams, resize_w, text_boxes
        from amm.services.media import MediaCancelled, RawFrames, video_streams

        ing, proxy = ctx.upstream["ingest"], ctx.upstream["proxy"]
        sw = int(ing.get("width") or proxy.get("width") or 1280)
        pw, ph = int(proxy.get("width") or sw), int(proxy.get("height") or 720)
        w = min(cfg.max_width, sw) // 2 * 2
        h = max(2, round(ph * w / pw / 2) * 2)
        tp = TextParams()
        cards_dir = ctx.path(CARDS_DIR)

        def save_frame(card: Card, t: float, rgb: np.ndarray) -> None:
            f = cards_dir / f"{card.idx:04d}.jpg"
            img = resize_w(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), cfg.card_frame_width)
            cv2.imwrite(str(f), img, [cv2.IMWRITE_JPEG_QUALITY, 82])
            card.frame = ctx.rel(f)

        reader = CreditsReader(
            ocr,
            ReaderParams(**cfg.reader.model_dump()),
            mask,
            sample_fps=cfg.sample_fps,
            text_boxes=lambda g: text_boxes(g, tp),
            extra_ocr=extra,
            on_card_frame=save_frame,
        )
        done_s = 0.0
        # HDR sources: the same tone-map as the proxy (credits read from the original file)
        probe_json = ctx.path("probe.json")
        video = video_streams(json.loads(probe_json.read_text())) if probe_json.is_file() else []
        hdr = bool(video) and formats.hdr_kind(video[0]) and formats.can_tone_map()
        tone = f":{formats.TONE_MAP}" if hdr else ""
        for span in spans:
            ctx.check_cancelled()
            reader.begin_span(span)
            frames = RawFrames(
                ctx.movie.source_path,
                f"fps={cfg.sample_fps:g},scale={w}:{h}:flags=area{tone}",
                w,
                h,
                batch=8,
                input_args=["-ss", f"{span.start_s:.3f}", "-t", f"{span.end_s - span.start_s:.3f}"],
                should_stop=lambda: ctx.cancelled,
                on_pid=ctx.track_child,
            )
            k = 0
            try:
                for batch in frames:
                    for img in batch:
                        reader.feed(span.start_s + k / cfg.sample_fps, img)
                        k += 1
                    ctx.progress(
                        (done_s + min(k / cfg.sample_fps, span.end_s - span.start_s))
                        / max(total_s, 1e-6),
                        f"reading {span.kind.replace('_', ' ')}",
                    )
            except MediaCancelled:
                ctx.check_cancelled()
                raise
            reader.end_span()
            done_s += span.end_s - span.start_s
        return reader
