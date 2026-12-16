"""Reading credit cards: which frames to OCR, near-duplicate skipping, scrolling-crawl stitching
and grouping lines into cards. Pure logic over decoded frames; the OCR engine is passed in.

* **Spans.** The P05 credit regions, plus short *text-on-dark* runs anywhere in the film (title
  cards such as "Interval" or "Five years later", and the title itself when the region finder
  missed it), ranked by text density and capped.
* **When to OCR.** A frame is read when enough of it changed since the last frame read (share of
  pixels whose blurred grey value moved by more than `change_level`; the persistent-text mask
  — logo, burned-in subtitle band — is left out), or when `max_ocr_gap_s` passed (fade-ins), or
  when a crawl has moved `scroll_ocr_step` frame heights since the last read. Everything else is
  a duplicate: it only extends the current card's time span.
* **Crawls.** Vertical motion is measured by phase correlation between samples. While the
  content scrolls, an offset (in frame heights) accumulates, and each line read gets a *content*
  y = frame y + offset. Lines seen in several frames of one crawl merge by content position and
  text similarity: the crawl is stitched into one tall card at the text level.
* **Cards.** Text read from still frames joins the current card when its words overlap it
  (Jaccard ≥ `same_card_jaccard`), otherwise it starts a new card. The same line seen several
  times keeps its best reading (confidence, then length) and how often it was seen.
* **Masks.** A line mostly on persistent-text cells is dropped (channel logo, subtitle band).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

from amm.ml.ocr import OcrLine


@dataclass(frozen=True)
class ReaderParams:
    change_level: int = 28  # grey levels (0-255) a pixel must move to count as changed
    change_frac: float = 0.004  # …and this share of pixels must change to read again
    max_ocr_gap_s: float = 2.0  # re-read a still card this often (fade-ins)
    scroll_min_s: float = 0.02  # frame heights / s that count as a crawl
    scroll_ocr_step: float = 0.3  # a crawl is read again after moving this far
    scroll_min_response: float = 0.2  # phase-correlation peak needed to trust a shift
    same_card_jaccard: float = 0.5
    line_merge_ratio: float = 80.0  # rapidfuzz ratio: two readings of one line
    mask_overlap_max: float = 0.5
    min_conf: float = 0.3
    unread_coverage: float = 0.5  # a frame whose text boxes are read below this share → Indic OCR
    latin_only: bool = True  # Vision reads Latin only: other scripts from it are misreads


@dataclass
class Span:
    kind: str  # opening_credits | title_card | end_credits | inline
    start_s: float
    end_s: float
    source: str = "region"  # region | inline
    confidence: float | None = None


@dataclass
class CardLine:
    text: str
    conf: float
    x: float
    y: float  # frame y for still cards, content y (frame heights from the crawl start) for crawls
    w: float
    h: float
    t_first: float
    t_last: float
    seen: int = 1
    engine: str = "vision"
    frame_y: float = 0.0  # where it was on screen when best read

    def to_json(self) -> dict[str, Any]:
        def r(v: float) -> float:
            return round(float(v), 4)

        return {
            "text": self.text,
            "conf": round(self.conf, 3),
            "x": r(self.x),
            "y": r(self.y),
            "w": r(self.w),
            "h": r(self.h),
            "t_first": round(self.t_first, 3),
            "t_last": round(self.t_last, 3),
            "seen": self.seen,
            "engine": self.engine,
        }


@dataclass
class Card:
    idx: int
    kind: str  # still | crawl
    span_kind: str
    start_s: float
    end_s: float
    lines: list[CardLine] = field(default_factory=list)
    frame: str | None = None  # saved JPEG (relative path), set by the stage
    frame_t: float | None = None
    best_n: int = 0  # lines on the saved frame
    reads: int = 0

    def words(self) -> set[str]:
        return confident_words(self.lines)

    def to_json(self) -> dict[str, Any]:
        lines = sorted(self.lines, key=lambda ln: (round(ln.y / max(ln.h, 1e-3) * 0.5), ln.x))
        return {
            "idx": self.idx,
            "kind": self.kind,
            "span_kind": self.span_kind,
            "start_s": round(self.start_s, 3),
            "end_s": round(self.end_s, 3),
            "frame": self.frame,
            "frame_t": None if self.frame_t is None else round(self.frame_t, 3),
            "reads": self.reads,
            "lines": [ln.to_json() for ln in sorted(lines, key=lambda ln: (ln.y, ln.x))],
        }


def confident_words(lines: Sequence[OcrLine | CardLine], min_conf: float = 0.5) -> set[str]:
    """Words of the confident lines (low-confidence readings of footage change every frame)."""
    return {
        w
        for ln in lines
        if ln.conf >= min_conf
        for w in norm_text(ln.text).split()
        if sum(ch.isalpha() for ch in w) >= 2
    }


def norm_text(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).upper()
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def inline_card_spans(
    stats: dict[str, np.ndarray],
    sample_fps: float,
    avoid: Sequence[tuple[float, float]],
    *,
    text_min: float,
    dark_min: float,
    min_s: float,
    max_s: float,
    max_cards: int,
    join_s: float = 1.0,
) -> list[Span]:
    """Short text-on-dark runs outside the credit regions (title cards through the film)."""
    t = stats["t"]
    if len(t) == 0:
        return []
    hit = (stats["text_density"] >= text_min) & (stats["dark_frac"] >= dark_min)
    dt = 1.0 / sample_fps
    runs: list[list[float]] = []
    for i in np.flatnonzero(hit):
        ti = float(t[i])
        if runs and ti - runs[-1][1] <= join_s:
            runs[-1][1] = ti + dt
            runs[-1][2] += float(stats["text_density"][i])
        else:
            runs.append([ti, ti + dt, float(stats["text_density"][i])])
    out: list[tuple[float, Span]] = []
    for a, b, dens in runs:
        if not (min_s <= b - a <= max_s):
            continue
        if any(a < y + 2.0 and b > x - 2.0 for x, y in avoid):
            continue
        n = max(1, round((b - a) * sample_fps))
        out.append((dens / n, Span("inline", round(a, 3), round(b, 3), "inline")))
    out.sort(key=lambda x: -x[0])
    return sorted((s for _, s in out[:max_cards]), key=lambda s: s.start_s)


def mask_overlap(line: OcrLine, mask: np.ndarray | None) -> float:
    """Share of the line's box that lies on persistent-text cells."""
    if mask is None or not mask.any():
        return 0.0
    gh, gw = mask.shape
    x0, x1 = int(line.x * gw), int(np.ceil((line.x + line.w) * gw))
    y0, y1 = int(line.y * gh), int(np.ceil((line.y + line.h) * gh))
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(gw, max(x1, x0 + 1)), min(gh, max(y1, y0 + 1))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return float(mask[y0:y1, x0:x1].mean())


def _ratio(a: str, b: str) -> float:
    from rapidfuzz import fuzz

    return float(fuzz.ratio(a, b))


class CreditsReader:
    """Feed decoded frames span by span; read `cards` at the end.

    `ocr(rgb)` reads a frame; `extra_ocr(rgb, lines)` (optional) may add lines from a second
    engine (Indic scripts) when Vision left visible text unread. `on_card_frame(card, t, rgb)`
    lets the caller save a frame for a card when it has its most lines so far."""

    def __init__(
        self,
        ocr: Callable[[np.ndarray], list[OcrLine]],
        params: ReaderParams,
        mask: np.ndarray | None = None,
        *,
        sample_fps: float,
        text_boxes: Callable[[np.ndarray], list[tuple[float, float, float, float]]] | None = None,
        extra_ocr: Callable[[np.ndarray], list[OcrLine]] | None = None,
        on_card_frame: Callable[[Card, float, np.ndarray], None] | None = None,
    ) -> None:
        self.ocr, self.p, self.mask = ocr, params, mask
        self.fps = sample_fps
        self.text_boxes, self.extra_ocr, self.on_card_frame = text_boxes, extra_ocr, on_card_frame
        self.cards: list[Card] = []
        self.stats = {"frames": 0, "reads": 0, "duplicates": 0, "crawl_reads": 0,
                      "masked_lines": 0, "low_conf_lines": 0, "unread_frames": 0,
                      "extra_reads": 0, "foreign_lines": 0, "logo_lines": 0}  # fmt: skip
        self._span: Span | None = None
        self._card: Card | None = None
        self._ref: np.ndarray | None = None
        self._ref_t = -1e9
        self._offset = 0.0
        self._since = 0.0
        self._scroll: Any = None
        self._small_mask: np.ndarray | None = None

    # -- span lifecycle ---------------------------------------------------------------------
    def begin_span(self, span: Span) -> None:
        from amm.ml.frames import ScrollTracker

        self._span = span
        self._card = None
        self._ref = None
        self._ref_t = -1e9
        self._offset = self._since = 0.0
        self._scroll = ScrollTracker(320, self.p.scroll_min_response)

    def end_span(self) -> None:
        self._card = None
        self._span = None

    # -- frames -----------------------------------------------------------------------------
    def _small(self, gray: np.ndarray) -> np.ndarray:
        s = cv2.GaussianBlur(cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA), (3, 3), 0)
        if self.mask is not None and self.mask.any():
            if self._small_mask is None:
                self._small_mask = (
                    cv2.resize(
                        self.mask.astype(np.uint8), (160, 90), interpolation=cv2.INTER_NEAREST
                    )
                    > 0
                )
            s = s.copy()
            s[self._small_mask] = 0
        return s

    def _changed(self, small: np.ndarray) -> float:
        if self._ref is None:
            return 1.0
        d = cv2.absdiff(small, self._ref)
        return float((d > self.p.change_level).mean())

    def feed(self, t: float, rgb: np.ndarray) -> None:
        assert self._span is not None, "begin_span first"
        self.stats["frames"] += 1
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        dy, _, _ = self._scroll.update(gray)
        small = self._small(gray)
        crawling = dy * self.fps >= self.p.scroll_min_s
        changed = self._changed(small)

        if crawling:
            if self._card is None or self._card.kind != "crawl":
                self._new_card("crawl", t)
                self._offset = self._since = 0.0
                self._read(t, rgb, small)
                return
            self._offset += dy
            self._since += dy
            if self._since >= self.p.scroll_ocr_step:
                self._since = 0.0
                self.stats["crawl_reads"] += 1
                self._read(t, rgb, small)
            else:
                self._extend(t)
            return

        if (
            self._card is not None
            and changed < self.p.change_frac
            and t - self._ref_t < self.p.max_ocr_gap_s
        ):
            self.stats["duplicates"] += 1
            self._extend(t)
            return
        if self._card is not None and self._card.kind == "crawl":
            self._card = None  # the crawl stopped: what follows is still cards
        self._read(t, rgb, small)

    def _extend(self, t: float) -> None:
        if self._card is not None:
            self._card.end_s = max(self._card.end_s, t + 1.0 / self.fps)

    def _new_card(self, kind: str, t: float) -> Card:
        assert self._span is not None
        c = Card(len(self.cards), kind, self._span.kind, t, t + 1.0 / self.fps)
        self.cards.append(c)
        self._card = c
        return c

    def _read(self, t: float, rgb: np.ndarray, small: np.ndarray) -> None:
        self.stats["reads"] += 1
        self._ref, self._ref_t = small, t
        lines = self._clean(self.ocr(rgb))
        if self.extra_ocr is not None and self.text_boxes is not None:
            boxes = self.text_boxes(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
            boxes = [b for b in boxes if not self._box_masked(b)]
            if boxes and _coverage(boxes, lines) < self.p.unread_coverage:
                extra = [x for x in self._clean(self.extra_ocr(rgb)) if not _is_latin(x.text)]
                self.stats["extra_reads"] += 1
                lines.extend(extra)
        elif self.text_boxes is not None:
            boxes = [b for b in self.text_boxes(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
                     if not self._box_masked(b)]  # fmt: skip
            if boxes and _coverage(boxes, lines) < self.p.unread_coverage:
                self.stats["unread_frames"] += 1
        card = self._card
        if card is None or card.kind == "still":
            if not lines:
                if card is not None:
                    self._extend(t)
                return
            words = confident_words(lines)
            if card is None or _jaccard(words, card.words()) < self.p.same_card_jaccard:
                card = self._new_card("still", t)
            self._merge(card, lines, t, offset=0.0)
        else:
            self._merge(card, lines, t, offset=self._offset)
        card.reads += 1
        self._extend(t)
        if self.on_card_frame is not None and len(lines) > card.best_n:
            card.best_n = len(lines)
            card.frame_t = t
            self.on_card_frame(card, t, rgb)

    def _box_masked(self, b: tuple[float, float, float, float]) -> bool:
        ln = OcrLine("", 1.0, b[0], b[1], b[2] - b[0], b[3] - b[1])
        return mask_overlap(ln, self.mask) > self.p.mask_overlap_max

    def _clean(self, lines: list[OcrLine]) -> list[OcrLine]:
        out = []
        for ln in lines:
            if mask_overlap(ln, self.mask) > self.p.mask_overlap_max:
                self.stats["masked_lines"] += 1
                continue
            if ln.conf < self.p.min_conf:
                self.stats["low_conf_lines"] += 1
                continue
            if not any(ch.isalnum() for ch in ln.text):
                continue
            if self.p.latin_only and ln.engine == "vision" and not _is_latin(ln.text):
                self.stats["foreign_lines"] += 1
                continue
            out.append(ln)
        return out

    def _merge(self, card: Card, lines: list[OcrLine], t: float, *, offset: float) -> None:
        for ln in lines:
            y = ln.y + offset
            key = norm_text(ln.text)
            best: CardLine | None = None
            for ex in card.lines:
                if abs(ex.y + ex.h / 2 - (y + ln.h / 2)) > 0.6 * max(ex.h, ln.h) + 0.01:
                    continue
                if min(ex.x + ex.w, ln.x + ln.w) - max(ex.x, ln.x) <= 0:
                    continue
                if _ratio(norm_text(ex.text), key) >= self.p.line_merge_ratio:
                    best = ex
                    break
            if best is None:
                card.lines.append(
                    CardLine(ln.text, ln.conf, ln.x, y, ln.w, ln.h, t, t, 1, ln.engine, ln.y)
                )
                continue
            best.seen += 1
            best.t_last = max(best.t_last, t)
            if (ln.conf, len(ln.text)) > (best.conf, len(best.text)):
                best.text, best.conf, best.engine = ln.text, ln.conf, ln.engine
                best.x, best.w, best.h, best.frame_y = ln.x, ln.w, ln.h, ln.y
                best.y = y


@dataclass(frozen=True)
class LogoParams:
    min_spans: int = 3  # a logo shows up in at least this many spans…
    min_share: float = 0.2  # …and in this share of the cards
    pad: float = 0.03  # partial readings within this distance of a logo's box go too


def find_logos(cards: Sequence[Card], p: LogoParams) -> list[dict[str, Any]]:
    """Text that sits at one place on screen through much of the film: a channel logo or
    watermark the frame-level persistent-text mask missed (it is only seen on some frames)."""
    if not cards:
        return []
    seen: dict[str, dict[str, Any]] = {}
    for c in cards:
        for ln in c.lines:
            if ln.conf < 0.5:
                continue
            key = norm_text(ln.text)
            if len(key) < 3:
                continue
            e = seen.setdefault(key, {"cards": set(), "spans": set(), "boxes": []})
            e["cards"].add(c.idx)
            e["spans"].add((c.span_kind, round(c.start_s // 600)))
            e["boxes"].append((ln.x, ln.frame_y, ln.w, ln.h))
    out = []
    for key, e in seen.items():
        if len(e["spans"]) < p.min_spans or len(e["cards"]) / len(cards) < p.min_share:
            continue
        b = np.median(np.asarray(e["boxes"]), axis=0)
        out.append({"text": key, "cards": len(e["cards"]), "box": [round(float(v), 4) for v in b]})
    return out


def drop_logos(cards: Sequence[Card], logos: Sequence[dict[str, Any]], p: LogoParams) -> int:
    """Remove logo lines, and partial readings of them at the same place ("KYRA" for "KYRA
    TALKIES"). Returns how many lines went."""
    if not logos:
        return 0
    n = 0
    for c in cards:
        keep = []
        for ln in c.lines:
            key = norm_text(ln.text)
            cx, cy = ln.x + ln.w / 2, ln.frame_y + ln.h / 2
            hit = False
            for lg in logos:
                x, y, w, h = lg["box"]
                near = x - p.pad <= cx <= x + w + p.pad and y - p.pad <= cy <= y + h + p.pad
                words = set(key.split())
                if key == lg["text"] or (near and words and _partial_of(words, lg["text"])):
                    hit = True
                    break
            if hit:
                n += 1
            else:
                keep.append(ln)
        c.lines = keep
    return n


def _partial_of(words: set[str], logo: str) -> bool:
    from rapidfuzz import fuzz

    return all(fuzz.partial_ratio(w, logo) >= 75 for w in words)


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / max(1, len(a | b))


def _coverage(boxes: list[tuple[float, float, float, float]], lines: list[OcrLine]) -> float:
    """Share of the detected text-box area that OCR lines cover."""
    total = sum((b[2] - b[0]) * (b[3] - b[1]) for b in boxes)
    if total <= 0:
        return 1.0
    hit = 0.0
    for b in boxes:
        for ln in lines:
            ix = min(b[2], ln.x + ln.w) - max(b[0], ln.x)
            iy = min(b[3], ln.y + ln.h) - max(b[1], ln.y)
            if ix > 0 and iy > 0:
                hit += ix * iy
    return min(1.0, hit / total)


def _is_latin(text: str) -> bool:
    letters = [ch for ch in text if ch.isalpha()]
    return bool(letters) and all(ord(ch) < 0x0250 for ch in letters)
