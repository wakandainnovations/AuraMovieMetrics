"""Credit cards (OCR lines with positions) → role-tagged people.

Two parsers, merged:

* **rules** (always): rows are OCR boxes on one line of a card (same y); a row's first box may be a
  *label* ("MUSIC", "DIRECTOR OF PHOTOGRAPHY", fuzzy for OCR damage) naming one or more roles
  (`credits.yaml`). Names follow their label on the same row (crawls: "LYRICS  Madhan Karky"),
  below it ("MUSIC / AR RAHMAN"), or come just before it ("THENI ESWAR / CINEMATOGRAPHY").
  "AN X FILM" → director, "A X PRODUCTION" / "X PRESENTS" → production house, "X as Y" → cast.
  Under a CAST label two-column rows are actor/character pairs (orientation decided later
  against TMDB). Unknown labels ("ROTO TEAM", "ASSISTANT EDITORS") end the run of names, so
  helpers are not credited as heads of department. A lone name on a card with no label at all
  is kept as `unlabeled` (lead actors' cards); TMDB decides its role.
* **llm** (optional, `parser`): the same cards as text with positions, structured into credits by a
  model through the provider interface. Every name it returns must be found in that card's OCR
  text, so it cannot invent people.

Then OCR variants of one name in one role are merged (rapidfuzz on name keys) and each credit
keeps its evidence: card, timecode, the raw OCR text, the label, the parser.
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from amm.services.names import clean_raw, display_name, name_key, similarity
from amm.taxonomy.credits import CreditsTaxonomy, norm_label


@dataclass
class Evidence:
    card: int
    t: float
    text: str
    label: str | None
    parser: str
    conf: float
    frame: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "card": self.card,
            "t": round(self.t, 2),
            "text": self.text,
            "label": self.label,
            "parser": self.parser,
            "conf": round(self.conf, 2),
            "frame": self.frame,
        }


@dataclass
class Parsed:
    role: str  # a role id, or "unlabeled"
    name: str  # display form
    raw: str
    conf: float
    t: float  # first seen
    span_kind: str
    character: str | None = None
    pair: tuple[str, str] | None = None  # cast list row (left, right): orientation unknown
    song: str | None = None
    company: bool = False
    weak: bool = False  # unlabeled or pattern-only: kept only when TMDB confirms the person
    height: float = 0.0  # lettering height (frame heights)
    evidence: list[Evidence] = field(default_factory=list)
    parsers: set[str] = field(default_factory=set)
    variants: set[str] = field(default_factory=set)

    @property
    def key(self) -> str:
        return name_key(self.name)

    def to_json(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "name": self.name,
            "raw": self.raw,
            "key": self.key,
            "conf": round(self.conf, 3),
            "t": round(self.t, 2),
            "span_kind": self.span_kind,
            "character": self.character,
            "pair": list(self.pair) if self.pair else None,
            "song": self.song,
            "company": self.company,
            "weak": self.weak or self.role == "unlabeled",
            "height": round(self.height, 4),
            "parsers": sorted(self.parsers),
            "variants": sorted(self.variants - {self.name}),
            "evidence": [e.to_json() for e in self.evidence[:8]],
        }


# --------------------------------------------------------------------------------------------
# labels and names
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class LabelHit:
    roles: tuple[str, ...]  # empty: a label we recognise but do not keep
    label: str
    rest: str  # text after the label on the same box


def match_label(text: str, tax: CreditsTaxonomy) -> LabelHit | None:
    """The longest known label that starts the text (exact on normalised words), else a fuzzy
    whole-text match (OCR damage), else a helper-role prefix ("ASSISTANT …")."""
    from rapidfuzz import fuzz

    n = norm_label(text)
    if not n:
        return None
    words = n.split(" ")
    idx = tax.label_index
    fuzzy: tuple[float, str] | None = None
    if len(words) <= 5:
        for lab in idx:
            if abs(len(lab) - len(n)) > 4 or len(lab) < 5:
                continue
            r = fuzz.ratio(n, lab)
            if fuzzy is None or r > fuzzy[0]:
                fuzzy = (r, lab)
        if fuzzy and fuzzy[0] < tax.parse.label_fuzzy:
            fuzzy = None
    for pre in tax.ignore_prefix_list:
        if n == pre or n.startswith(pre + " "):
            return LabelHit((), pre, "")
    for k in range(min(len(words), 6), 0, -1):
        cand = " ".join(words[:k])
        if cand in idx:
            rest = _rest_after(text, k)
            # "COSTUME DESIENER" is the label COSTUME DESIGNER misread, not COSTUME + a name
            if rest and fuzzy is not None and fuzzy[1] != cand and len(rest.split()) == 1:
                return LabelHit(idx[fuzzy[1]], fuzzy[1], "")
            nxt = norm_label(rest).split(" ")[0] if rest else ""
            if nxt and (nxt in tax.label_word_set or nxt in _ROLE_NOUNS):
                return LabelHit((), f"{cand} {nxt}", "")  # "MUSIC SUPERVISOR …", "VFX DIRECTOR …"
            return LabelHit(idx[cand], cand, rest)
    if fuzzy is not None:
        return LabelHit(idx[fuzzy[1]], fuzzy[1], "")
    if len(words) <= 5:
        # fuzzy helper prefix ("ASSACIETE ART CIRECTORS")
        first = words[0]
        if len(first) >= 6 and any(
            fuzz.ratio(first, p.split(" ")[0]) >= 75 for p in tax.ignore_prefix_list
        ):
            return LabelHit((), first, "")
    return None


# words that make "<label> <word>" a different job ("MUSIC DIRECTOR" is a label itself and is
# matched first; "VFX DIRECTOR", "ART DIRECTOR" likewise)
_ROLE_NOUNS = frozenset(
    {"DIRECTOR", "DIRECTORS", "PRODUCER", "PRODUCERS", "DESIGNER", "DESIGNERS", "EDITOR",
     "EDITORS", "FIXER", "MUSICIANS", "PROGRAMMER", "PROGRAMMERS", "ARRANGER", "ARRANGERS"}
)  # fmt: skip


def _rest_after(text: str, n_words: int) -> str:
    """The original text after its first `n_words` label words."""
    t = text.replace("&", " & ")
    toks = [x for x in re.split(r"(\s+)", t) if x]
    seen, i = 0, 0
    while i < len(toks) and seen < n_words:
        if norm_label(toks[i]):
            seen += len(norm_label(toks[i]).split(" "))
        i += 1
    rest = "".join(toks[i:]).strip()
    return re.sub(r"^[\s:\-–—.,]+", "", rest)  # noqa: RUF001


def is_unknown_label(text: str, tax: CreditsTaxonomy) -> bool:
    if is_company(text, tax):
        return False
    words = set(norm_label(text).split(" "))
    n = norm_label(text)
    return bool(words & tax.label_word_set) or any(" " in w and w in n for w in tax.label_word_set)


def is_company(text: str, tax: CreditsTaxonomy) -> bool:
    return bool(set(norm_label(text).split(" ")) & tax.company_word_set)


def looks_like_name(text: str, tax: CreditsTaxonomy) -> bool:
    t = clean_raw(text)
    letters = sum(ch.isalpha() for ch in t)
    if letters < tax.parse.min_name_chars:
        return False
    if sum(ch.isdigit() for ch in t) > 2:
        return False
    words = norm_label(t).split(" ")
    if len(words) > tax.parse.max_name_words:
        return False
    if all(w in tax.not_name_set or len(w) <= 1 for w in words):
        return False
    if any(w in tax.not_name_set for w in words) and len(words) > 3:
        return False
    # OCR garbage: mixed-case noise like "SpbuLd", "IDITTD60160160T"
    alpha = [ch for ch in t if ch.isalpha()]
    if alpha:
        flips = sum(1 for a, b in itertools.pairwise(alpha) if a.isupper() != b.isupper())
        if flips > max(3, len(alpha) // 3):
            return False
    return True


def split_names(text: str) -> list[str]:
    # "Anirudh Ravichandran. Swagatha S. Krishnan": a period after a full word (not an initial)
    text = re.sub(r"(?<=[A-Za-z]{2})\.{1,2}\s+(?=[A-Z])", ", ", text)
    parts = re.split(r"\s*(?:,|&|\band\b|\bAND\b|/|•|·|\||;)\s*", text)
    return [p.strip() for p in parts if p and p.strip()]


# --------------------------------------------------------------------------------------------
# rules parser
# --------------------------------------------------------------------------------------------
@dataclass
class _Seg:
    text: str
    conf: float
    x: float
    y: float
    w: float
    h: float
    t: float


def rows_of(lines: Sequence[dict[str, Any]], min_conf: float, max_words: int) -> list[list[_Seg]]:
    segs = [
        _Seg(ln["text"], ln["conf"], ln["x"], ln["y"], ln["w"], ln["h"], ln["t_first"])
        for ln in lines
        if ln["conf"] >= min_conf and len(ln["text"].split()) <= max_words
    ]
    segs.sort(key=lambda s: s.y + s.h / 2)
    rows: list[list[_Seg]] = []
    for s in segs:
        cy = s.y + s.h / 2
        if rows:
            r = rows[-1]
            rcy = sum(x.y + x.h / 2 for x in r) / len(r)
            if abs(cy - rcy) <= 0.5 * min(min(x.h for x in r), s.h) + 0.004:
                r.append(s)
                continue
        rows.append([s])
    for r in rows:
        r.sort(key=lambda s: s.x)
        # words of one line that OCR returned as separate boxes ("studio" "green")
        joined: list[_Seg] = []
        for s in r:
            if joined:
                prev = joined[-1]
                gap = s.x - (prev.x + prev.w)
                if (
                    -0.01 <= gap <= 0.6 * max(prev.h, s.h)
                    and len(prev.text.split()) <= 2
                    and len(s.text.split()) <= 2
                    and not any(ch in prev.text for ch in ":,")
                ):
                    joined[-1] = _Seg(f"{prev.text} {s.text}", min(prev.conf, s.conf), prev.x,
                                      min(prev.y, s.y), s.x + s.w - prev.x, max(prev.h, s.h),
                                      min(prev.t, s.t))  # fmt: skip
                    continue
            joined.append(s)
        r[:] = joined
        # a crawl stitched from several reads can hold the same text twice on one row
        uniq: list[_Seg] = []
        for s in r:
            if any(similarity(s.text, u.text) >= 92 and abs(s.x - u.x) < 0.05 for u in uniq):
                continue
            uniq.append(s)
        r[:] = uniq
    return rows


class RulesParser:
    def __init__(self, tax: CreditsTaxonomy) -> None:
        self.tax = tax
        p = tax.patterns
        self.re_film = re.compile(p.director_film)
        self.re_prod = re.compile(p.company_production)
        self.re_presents = re.compile(p.presents)
        self.re_as = re.compile(p.as_character)

    def parse_card(self, card: dict[str, Any]) -> list[Parsed]:
        tax = self.tax
        out: list[Parsed] = []
        rows = rows_of(card["lines"], tax.parse.min_line_confidence, tax.parse.max_line_words)
        roles: tuple[str, ...] | None = None  # current label's roles (() = ignored label)
        label: str | None = None
        last_row_y: float | None = None
        pending: list[_Seg] = []  # names seen before any label on this card
        any_label = False
        song: str | None = None
        cast_section = False
        label_right: float | None = None  # right edge of a label whose names sit beside it

        def emit(rs: Sequence[str], seg: _Seg, text: str, lab: str | None, **kw: Any) -> None:
            if seg.conf < tax.parse.min_name_confidence:
                return  # low-confidence readings may be labels, never names
            for nm in split_names(text):
                if not looks_like_name(nm, tax) or is_unknown_label(nm, tax):
                    continue
                if match_label(nm, tax) is not None:
                    continue  # a label read as a name ("LYRICS" after VOCALS on one row)
                company = is_company(nm, tax)
                for r in rs:
                    role = r
                    if company and role in ("producer", "director"):
                        role = "production_house"
                    if not company and role in ("production_house", "distributor"):
                        pass  # a person credited as the banner: keep as written
                    out.append(
                        Parsed(
                            role=role,
                            name=display_name(nm),
                            raw=nm,
                            conf=seg.conf,
                            t=seg.t,
                            span_kind=card["span_kind"],
                            company=company,
                            height=seg.h,
                            song=song if role in ("singer", "lyricist", "music_director") else None,
                            evidence=[
                                Evidence(
                                    card["idx"],
                                    seg.t,
                                    seg.text,
                                    lab,
                                    "rules",
                                    seg.conf,
                                    card.get("frame"),
                                )
                            ],
                            parsers={"rules"},
                            **kw,
                        )
                    )

        for i, row in enumerate(rows):
            first = row[0]
            y = first.y + first.h / 2
            gap = None if last_row_y is None else y - last_row_y
            line_h = max(s.h for s in row)
            # a long gap ends a label's run of names (crawls)
            if roles is not None and gap is not None and gap > 3.2 * line_h:
                roles, label = None, None
                cast_section = False
            if song is not None and gap is not None and gap > 4.0 * line_h:
                song = None
            last_row_y = y
            hit = match_label(first.text, tax)
            text_n = norm_label(first.text)

            # -- patterns on a single box ------------------------------------------------------
            if hit is None and len(row) == 1:
                m = self.re_film.match(text_n)
                if m and not is_company(m.group(1), tax):
                    emit(["director"], first, m.group(1), "A … FILM")
                    continue
                m = self.re_prod.match(text_n) or (m if m else None)
                if m:
                    emit(["production_house"], first, m.group(1), "A … PRODUCTION")
                    continue
                m = self.re_presents.match(text_n)
                if m and m.group(1) in ("PROUDLY", "PROUDLY PROUDLY"):
                    m = None
                if m:
                    emit(["production_house"] if is_company(m.group(1), tax) else ["producer"],
                         first, m.group(1), "… PRESENTS")  # fmt: skip
                    continue
                if norm_label(first.text) in ("PRESENTS", "PROUDLY PRESENTS", "PRESENT",
                                              "PROUDLY PRESENT"):  # fmt: skip
                    for seg in pending:
                        emit(["production_house"] if is_company(seg.text, tax) else ["producer"],
                             seg, seg.text, "PRESENTS")  # fmt: skip
                    pending = []
                    continue
                m = self.re_as.match(text_n)
                if (
                    m
                    and looks_like_name(m.group(1), tax)
                    and looks_like_name(m.group(2), tax)
                    and len(m.group(1).split()) <= 4
                    and len(m.group(2).split()) <= 4
                ):
                    emit(["actor"], first, m.group(1), "AS", character=display_name(m.group(2)),
                         weak=True)  # fmt: skip
                    continue

            # -- a label ----------------------------------------------------------------------
            if hit is not None:
                any_label = True
                roles, label = hit.roles, hit.label
                cast_section = "actor" in hit.roles and hit.label in ("CAST", "STARRING")
                label_right = first.x + first.w if len(row) > 1 and not hit.rest else None
                if hit.rest or len(row) > 1:
                    if hit.rest:
                        emit(roles, first, hit.rest, label)
                    for seg in row[1:]:
                        sub = match_label(seg.text, tax)
                        if sub is not None:  # two label/name pairs on one row
                            roles, label = sub.roles, sub.label
                            if sub.rest:
                                emit(roles, seg, sub.rest, label)
                            continue
                        emit(roles, seg, seg.text, label)
                    pending = []
                elif pending:
                    nxt = rows[i + 1] if i + 1 < len(rows) else None
                    below = (
                        nxt is not None
                        and nxt[0].y - (first.y + first.h) <= 2.5 * line_h
                        and match_label(nxt[0].text, tax) is None
                        and looks_like_name(nxt[0].text, tax)
                        and nxt[0].conf >= tax.parse.min_name_confidence
                    )
                    if below:  # "LABEL / NAME": what came before is not this label's
                        for seg in pending:
                            emit(["unlabeled"], seg, seg.text, None)
                    else:  # names written above their label ("THENI ESWAR / CINEMATOGRAPHY")
                        near = [p for p in pending if first.y - (p.y + p.h) <= 3.0 * line_h]
                        for seg in near:
                            emit(roles, seg, seg.text, label)
                        roles = None  # consumed; what follows needs its own label
                    pending = []
                continue

            # -- not a label ------------------------------------------------------------------
            if is_unknown_label(first.text, tax):
                roles, label = (), None
                cast_section = False
                if len(row) == 1:
                    pending = []
                continue
            # a song title: a non-name line followed by music labels
            if len(row) == 1 and roles is None and self._song_header(rows, i):
                song = display_name(first.text)
                continue
            if cast_section and len(row) >= 2:
                left, right = row[0], row[-1]
                if (
                    looks_like_name(left.text, tax)
                    and looks_like_name(right.text, tax)
                    and min(left.conf, right.conf) >= tax.parse.min_name_confidence
                ):
                    out.append(
                        Parsed(
                            role="actor",
                            name=display_name(left.text),
                            raw=left.text,
                            conf=min(left.conf, right.conf),
                            t=left.t,
                            span_kind=card["span_kind"],
                            pair=(display_name(left.text), display_name(right.text)),
                            height=left.h,
                            evidence=[
                                Evidence(
                                    card["idx"],
                                    left.t,
                                    f"{left.text} | {right.text}",
                                    label,
                                    "rules",
                                    left.conf,
                                    card.get("frame"),
                                )
                            ],
                            parsers={"rules"},
                        )
                    )
                continue
            if roles is not None:
                if label_right is not None and first.x < label_right - 0.02:
                    # two-column crawl: an unknown label in the label column ends the run
                    roles, label = (), None
                    continue
                for seg in row:
                    emit(roles, seg, seg.text, label)
                continue
            pending.extend(s for s in row if s.conf >= tax.parse.min_name_confidence)

        if pending and not any_label:
            for seg in pending:
                if seg.h >= tax.parse.unlabeled_min_height or card["span_kind"] != "end_credits":
                    emit(["unlabeled"], seg, seg.text, None)
        return out

    def _song_header(self, rows: list[list[_Seg]], i: int) -> bool:
        first = rows[i][0]
        if is_unknown_label(first.text, self.tax) or len(first.text) < 4:
            return False
        h = first.h
        y = first.y
        for r in rows[i + 1 : i + 3]:
            if r[0].y - y > 3.0 * h:
                break
            hit = match_label(r[0].text, self.tax)
            if hit is not None and (
                set(hit.roles) & {"singer", "lyricist"}
                or hit.label in ("MUSIC PRODUCER", "MUSIC PRODUCERS", "VOCALS", "BACKING VOCALS")
            ):
                return True
            y = r[0].y
        return False


# --------------------------------------------------------------------------------------------
# LLM parser
# --------------------------------------------------------------------------------------------
LLM_PROMPT_VERSION = "credits-parse-v1"

LLM_SYSTEM = """You structure film credits read by OCR into people and roles.
Input: credit cards. Each line is `[y=<vertical position> h=<letter height>] text`; lines on one
row share y. OCR noise is common: ignore garbage, keep real names exactly as read (do not fix
spelling, do not translate, do not invent anyone).
Roles (use these ids only): {roles}.
Use "unlabeled" for a name shown alone on a card with no role written.
Under a cast list, a row with two names is an actor and a character: give the actor as `name`
and the character as `character` (if you cannot tell which is which, put the left one in name).
Helpers (assistant, associate, team members, technicians) are not heads of department: skip them.
For singers and lyricists, give the song title when the card shows one.
Return every credit with the card index it came from."""


def llm_schema(role_ids: Sequence[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["credits"],
        "properties": {
            "credits": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["card", "role", "name", "character", "song"],
                    "properties": {
                        "card": {"type": "integer"},
                        "role": {"type": "string", "enum": [*role_ids, "unlabeled"]},
                        "name": {"type": "string"},
                        "character": {"type": ["string", "null"]},
                        "song": {"type": ["string", "null"]},
                    },
                },
            }
        },
    }


def card_prompt(cards: Sequence[dict[str, Any]], min_conf: float) -> str:
    parts = []
    for c in cards:
        lines = [ln for ln in c["lines"] if ln["conf"] >= min_conf]
        if not lines:
            continue
        body = "\n".join(
            f"[y={ln['y']:.3f} h={ln['h']:.3f}] {ln['text']}"
            for ln in sorted(lines, key=lambda ln: (round(ln["y"], 2), ln["x"]))
        )
        parts.append(f"## card {c['idx']} ({c['span_kind']}, t={c['start_s']:.1f}s)\n{body}")
    return "\n\n".join(parts)


def from_llm(
    data: dict[str, Any], cards_by_idx: dict[int, dict[str, Any]], tax: CreditsTaxonomy
) -> tuple[list[Parsed], int]:
    """LLM credits whose names are found in their card's OCR text. Returns (kept, rejected)."""
    from rapidfuzz import fuzz

    ids = {r.id for r in tax.roles} | {"unlabeled"}
    out: list[Parsed] = []
    rejected = 0
    for c in data.get("credits") or []:
        card = cards_by_idx.get(int(c.get("card", -1)))
        name = str(c.get("name") or "").strip()
        if card is None or not name or c.get("role") not in ids:
            rejected += 1
            continue
        best: dict[str, Any] | None = None
        best_r = 0.0
        for ln in card["lines"]:
            r = float(fuzz.partial_ratio(norm_label(name), norm_label(ln["text"])))
            if r > best_r:
                best, best_r = ln, r
        if best is None or best_r < 88 or not looks_like_name(name, tax):
            rejected += 1
            continue
        out.append(
            Parsed(
                role=str(c["role"]),
                name=display_name(name),
                raw=name,
                conf=float(best["conf"]),
                t=float(best["t_first"]),
                span_kind=card["span_kind"],
                character=display_name(c["character"]) if c.get("character") else None,
                song=display_name(c["song"]) if c.get("song") else None,
                company=is_company(name, tax),
                height=float(best["h"]),
                evidence=[
                    Evidence(
                        card["idx"],
                        float(best["t_first"]),
                        best["text"],
                        None,
                        "llm",
                        float(best["conf"]),
                        card.get("frame"),
                    )
                ],
                parsers={"llm"},
            )
        )
    return out, rejected


# --------------------------------------------------------------------------------------------
# merging
# --------------------------------------------------------------------------------------------
def merge_variants(items: Sequence[Parsed], tax: CreditsTaxonomy) -> list[Parsed]:
    """One credit per (role, person): OCR variants of a name merge; the best-read spelling
    (most evidence, then confidence) names it. Cast pairs keep their character side."""
    groups: dict[str, list[Parsed]] = {}
    for it in items:
        groups.setdefault(it.role, []).append(it)
    out: list[Parsed] = []
    for _role, its in groups.items():
        merged: list[Parsed] = []
        for it in sorted(its, key=lambda p: p.t):
            tgt = next(
                (m for m in merged if similarity(m.name, it.name) >= tax.parse.variant_merge),
                None,
            )
            if tgt is None:
                it.variants = {it.name}
                merged.append(it)
                continue
            tgt.variants.add(it.name)
            tgt.evidence.extend(it.evidence)
            tgt.parsers |= it.parsers
            tgt.t = min(tgt.t, it.t)
            tgt.height = max(tgt.height, it.height)
            tgt.character = tgt.character or it.character
            tgt.pair = tgt.pair or it.pair
            tgt.song = tgt.song or it.song
            tgt.weak = tgt.weak and it.weak
            if (len(it.evidence), it.conf) > (1, tgt.conf) and it.conf > tgt.conf:
                tgt.name, tgt.raw = it.name, it.raw
            tgt.conf = max(tgt.conf, it.conf)
        out.extend(merged)
    # a name read with a label somewhere is not also "unlabeled"
    labeled = [p for p in out if p.role != "unlabeled"]
    final = list(labeled)
    for p in out:
        if p.role == "unlabeled" and not any(
            similarity(p.name, q.name) >= tax.parse.variant_merge for q in labeled
        ):
            final.append(p)
    return sorted(final, key=lambda p: (p.t, p.role))


def parse_cards(
    cards: Sequence[dict[str, Any]],
    tax: CreditsTaxonomy,
    llm_items: Sequence[Parsed] = (),
) -> list[Parsed]:
    rules = RulesParser(tax)
    items: list[Parsed] = []
    for c in cards:
        items.extend(rules.parse_card(c))
    items.extend(llm_items)
    return merge_variants(items, tax)


def dump(items: Sequence[Parsed]) -> str:
    return json.dumps([p.to_json() for p in items], ensure_ascii=False)
