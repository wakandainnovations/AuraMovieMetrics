"""P08 units: names, label matching and the rules parser on synthetic cards, the OCR reader on
rendered frames (Apple Vision; skipped elsewhere), the logo filter, movie search scoring and the
OCR + TMDB merge on recorded data (Maamannan: TMDB responses in `fixtures/tmdb`, the stage's
parsed credits in `fixtures/credits`). No live TMDB or LLM calls."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from amm.services import credits_parse as cp
from amm.services.credits_merge import Merger, from_tmdb_movie, title_on_cards
from amm.services.credits_ocr import Card, CardLine, LogoParams, drop_logos, find_logos
from amm.services.names import clean_raw, display_name, name_key, similarity
from amm.services.tmdb import TmdbClient, TmdbMiss, request_key, safe_image_file
from amm.stages.tmdb_enrich import choose, score_candidate
from amm.taxonomy.credits import credits_taxonomy_hash, load_credits_taxonomy

FIX = Path(__file__).parent / "fixtures"
TMDB_FIX = FIX / "tmdb"
TAX = load_credits_taxonomy()


# -- names --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("a", "b", "at_least"),
    [
        ("AR RAHMAN", "A.R. Rahman", 99),
        ("SAM -CS", "Sam C.S.", 99),
        ("UDHAYANIDHI STALIN", "Udayanidhi Stalin", 95),
        ("மாரி செல்வராஜ்", "Mari Selvaraj", 88),  # Tamil script, transliterated
    ],
)
def test_similar_names_match(a: str, b: str, at_least: float) -> None:
    assert similarity(a, b) >= at_least


def test_different_initials_do_not_match() -> None:
    assert similarity("C RAJA", "K Raja") < TAX.match.accept


def test_clean_and_display() -> None:
    assert clean_raw("K.E.GNANAVEL RAJA") == "K.E. GNANAVEL RAJA"
    assert display_name("K.E. GNANAVEL RAJA") == "K.E. Gnanavel Raja"
    assert display_name("RAVI KUMAR .M") == "Ravi Kumar M"
    assert name_key("A. R. Rahman") == name_key("AR RAHMAN")


# -- taxonomy + labels --------------------------------------------------------------------------
def test_taxonomy_loads_and_hashes() -> None:
    assert TAX.label_index["WRITTEN AND DIRECTED BY"] == ("director", "writer")
    assert TAX.role("cinematographer") is not None
    assert len(credits_taxonomy_hash()) >= 16


@pytest.mark.parametrize(
    ("text", "roles"),
    [
        ("DIRECTED BY", ("director",)),
        ("Director of Photography", ("cinematographer",)),
        ("COSTUME DESIENER", ("costume",)),  # OCR misread, fuzzy
        ("MUSIC", ("music_director",)),
        ("ASSOCIATE DIRECTOR", ()),  # helper credits are ignored, not mistaken for the director
        ("MUSIC SUPERVISOR", ()),
    ],
)
def test_match_label(text: str, roles: tuple[str, ...]) -> None:
    hit = cp.match_label(text, TAX)
    assert hit is not None
    assert tuple(hit.roles) == roles


def test_names_vs_labels() -> None:
    assert cp.looks_like_name("Mari Selvaraj", TAX)
    assert cp.match_label("DIRECTED BY", TAX) is not None  # labels are tested before names
    assert cp.is_company("RED GIANT MOVIES", TAX)
    assert cp.split_names("A. Name, B. Other & C. Third") == ["A. Name", "B. Other", "C. Third"]


# -- rules parser -------------------------------------------------------------------------------
def card(
    lines: list[tuple[str, float, float]],
    *,
    idx: int = 1,
    kind: str = "still",
    span: str = "opening_credits",
    h: float = 0.04,
) -> dict[str, Any]:
    """`lines`: (text, x, y). Centered-ish text, confident OCR."""
    return {
        "idx": idx,
        "kind": kind,
        "span_kind": span,
        "start_s": 10.0 * idx,
        "end_s": 10.0 * idx + 3,
        "frame": f"credits/cards/{idx:04d}.jpg",
        "frame_t": 10.0 * idx,
        "reads": 1,
        "lines": [
            {
                "text": t,
                "conf": 1.0,
                "x": x,
                "y": y,
                "w": 0.04 * max(1, len(t) // 3),
                "h": h,
                "t_first": 10.0 * idx,
                "t_last": 10.0 * idx + 3,
                "seen": 3,
                "engine": "vision",
            }
            for t, x, y in lines
        ],
    }


def roles_of(items: list[cp.Parsed]) -> set[tuple[str, str]]:
    return {(p.role, p.name) for p in items}


def test_label_above_name() -> None:
    out = cp.RulesParser(TAX).parse_card(card([("MUSIC", 0.45, 0.40), ("A.R. RAHMAN", 0.40, 0.46)]))
    assert roles_of(out) == {("music_director", "A.R. Rahman")}


def test_written_and_directed_by() -> None:
    out = cp.RulesParser(TAX).parse_card(
        card([("WRITTEN AND DIRECTED BY", 0.35, 0.40), ("MARI SELVARAJ", 0.38, 0.46)])
    )
    assert roles_of(out) == {("director", "Mari Selvaraj"), ("writer", "Mari Selvaraj")}


def test_names_above_their_label() -> None:
    out = cp.RulesParser(TAX).parse_card(
        card([("THENI ESWAR", 0.40, 0.40), ("CINEMATOGRAPHY", 0.38, 0.46)])
    )
    assert roles_of(out) == {("cinematographer", "Theni Eswar")}


def test_unrelated_text_above_a_label_is_not_credited() -> None:
    # a logo misread above "PRODUCED BY / NAME": the name below is the producer, not the logo
    c = card(
        [("Tharnizh", 0.40, 0.13), ("PRODUCED BY", 0.40, 0.36), ("K.E. GNANAVEL RAJA", 0.36, 0.40)]
    )
    out = cp.RulesParser(TAX).parse_card(c)
    assert ("producer", "K.E. Gnanavel Raja") in roles_of(out)
    assert ("producer", "Tharnizh") not in roles_of(out)


def test_a_film_by_and_presents() -> None:
    out = cp.RulesParser(TAX).parse_card(card([("A MARI SELVARAJ FILM", 0.3, 0.5)]))
    assert ("director", "Mari Selvaraj") in roles_of(out)
    out = cp.RulesParser(TAX).parse_card(
        card(
            [
                ("studio", 0.40, 0.35),
                ("green", 0.48, 0.35),
                ("K.E.GNANAVEL RAJA", 0.36, 0.58),
                ("Proudly Presents", 0.38, 0.68),
            ]
        )
    )
    got = roles_of(out)
    assert ("producer", "K.E. Gnanavel Raja") in got
    assert any(r == "production_house" and n.lower() == "studio green" for r, n in got)
    assert not any(n == "Proudly" for _, n in got)


def test_lone_names_are_unlabeled() -> None:
    out = cp.RulesParser(TAX).parse_card(card([("FAHADH FAASIL", 0.38, 0.48)], h=0.06))
    assert roles_of(out) == {("unlabeled", "Fahadh Faasil")}


def test_crawl_two_columns_and_variant_merge() -> None:
    crawl = card(
        [
            ("EDITOR", 0.20, 1.0),
            ("SELVA RK", 0.60, 1.0),
            ("ART DIRECTOR", 0.20, 1.1),
            ("KUMAR GANGAPPAN", 0.60, 1.1),
            ("COSTUME DESIGNER", 0.20, 1.2),
            ("SOWBARNIKA", 0.60, 1.2),
        ],
        kind="crawl",
        span="end_credits",
        idx=2,
    )
    again = card([("EDIT0R", 0.20, 0.5), ("SELVA R.K", 0.60, 0.5)], idx=3, span="end_credits")
    items = cp.parse_cards([crawl, again], TAX)
    got = roles_of(items)
    assert {("art_director", "Kumar Gangappan"), ("costume", "Sowbarnika")} <= got
    editors = [p for p in items if p.role == "editor"]
    assert len(editors) == 1 and len(editors[0].evidence) == 2  # OCR variants merged


def test_low_confidence_names_are_dropped() -> None:
    c = card([("MUSIC", 0.45, 0.40), ("A.R. RAHMAN", 0.40, 0.46)])
    c["lines"][1]["conf"] = 0.3
    assert cp.RulesParser(TAX).parse_card(c) == []


def test_llm_names_must_be_on_the_card() -> None:
    c = card([("MUSIC", 0.45, 0.40), ("A.R. RAHMAN", 0.40, 0.46)])
    out, rejected = cp.from_llm(
        {
            "credits": [
                {"card": 1, "role": "music_director", "name": "A.R. Rahman"},
                {"card": 1, "role": "director", "name": "Invented Person"},
                {"card": 1, "role": "astronaut", "name": "A.R. Rahman"},
            ]
        },
        {1: c},
        TAX,
    )
    assert roles_of(out) == {("music_director", "A.R. Rahman")} and rejected == 2


# -- OCR reader (Apple Vision) ------------------------------------------------------------------
def _render(lines: list[str], size: tuple[int, int] = (960, 540), offset: int = 0) -> np.ndarray:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", size, (0, 0, 0))
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=34)
    y = 140 - offset
    for ln in lines:
        w = d.textlength(ln, font=font)
        d.text(((size[0] - w) / 2, y), ln, fill=(240, 240, 240), font=font)
        y += 60
    return np.asarray(img)


def test_reader_dedupes_still_cards() -> None:
    from amm.ml.ocr import VisionOcr, vision_available

    if not vision_available():
        pytest.skip("Apple Vision is not available")
    from amm.services.credits_ocr import CreditsReader, ReaderParams, Span

    ocr = VisionOcr(["en-US"], accurate=True)
    r = CreditsReader(ocr.read, ReaderParams(), sample_fps=2.0)
    r.begin_span(Span("opening_credits", 0.0, 6.0))
    a, b = _render(["DIRECTED BY", "A. N. EXAMPLE"]), _render(["MUSIC", "C. SYNTHESIZER"])
    for i in range(12):
        r.feed(i / 2, a if i < 6 else b)
    r.end_span()
    assert len(r.cards) == 2
    assert r.stats["duplicates"] >= 8  # unchanged frames are not re-read
    texts = [" ".join(ln.text.upper() for ln in c.lines) for c in r.cards]
    assert "EXAMPLE" in texts[0] and "SYNTHESIZER" in texts[1]
    items = cp.parse_cards([c.to_json() for c in r.cards], TAX)
    assert ("director", "A. N. Example") in roles_of(items)


# -- logos --------------------------------------------------------------------------------------
def test_logo_filter_drops_recurring_text() -> None:
    def mk(i: int, t: float, texts: list[str]) -> Card:
        c = Card(i, "still", "inline", t, t + 2)
        for j, s in enumerate(texts):
            c.lines.append(CardLine(s, 1.0, 0.85, 0.05 + 0.3 * j, 0.1, 0.04, t, t + 2))
        return c

    cards = [
        mk(i, 700.0 * i, ["KYRA TALKIES"] + ([f"NAME {i}"] if i % 2 else [])) for i in range(6)
    ]
    logos = find_logos(cards, LogoParams())
    assert [lg["text"] for lg in logos] == ["KYRA TALKIES"]
    drop_logos(cards, logos, LogoParams())
    assert all("KYRA" not in ln.text for c in cards for ln in c.lines)


# -- TMDB client (offline, recorded) ------------------------------------------------------------
def test_offline_client_reads_recorded_responses_only(tmp_path: Path) -> None:
    c = TmdbClient(None, TMDB_FIX, offline=True)
    res = c.search_movie("Maamannan")
    assert any(x["id"] == 906223 for x in res)
    m = c.movie(906223)
    assert m["title"] == "Maamannan" and m["credits"]["cast"]
    with pytest.raises(TmdbMiss):
        c.search_movie("A film nobody recorded")
    assert c.image("/x.jpg", "w185") is None  # offline: never downloads


def test_fixtures_hold_no_secrets() -> None:
    for f in (TMDB_FIX / "api").glob("*.json"):
        raw = f.read_text()
        blob = raw.lower()
        assert "bearer" not in blob and "authorization" not in blob and "api_key" not in blob
        req = json.loads(raw)["request"]
        assert f.stem == request_key(req["path"], req["params"])


def test_safe_image_file(tmp_path: Path) -> None:
    (tmp_path / "images" / "w185").mkdir(parents=True)
    (tmp_path / "images" / "w185" / "a.jpg").write_bytes(b"\xff\xd8")
    assert safe_image_file(tmp_path, "w185", "a.jpg") is not None
    assert safe_image_file(tmp_path, "w185", "../../etc/passwd") is None
    assert safe_image_file(tmp_path, "huge", "a.jpg") is None


# -- movie search -------------------------------------------------------------------------------
def test_search_scoring_prefers_the_film_with_our_people() -> None:
    m = TmdbClient(None, TMDB_FIX, offline=True).movie(906223)
    names = ["Mari Selvaraj", "A.R. Rahman", "Fahadh Faasil", "Keerthy Suresh", "Vadivelu"]
    good = score_candidate(
        m, title="Maamannan", year=2023, languages=["ta"], ocr_names=names, tax=TAX
    )
    other = dict(
        m, id=1, release_date="1990-01-01", original_language="te", credits={"cast": [], "crew": []}
    )
    bad = score_candidate(
        other, title="Maamannan", year=2023, languages=["ta"], ocr_names=names, tax=TAX
    )
    assert good["parts"]["people"] == 1.0 and good["score"] > 0.9
    best, how = choose([bad, good], TAX)
    assert best is not None and best["id"] == 906223 and how == "search"
    best, why = choose([good, dict(good, id=2, score=good["score"] - 0.01)], TAX)
    assert best is None and "ambiguous" in why


# -- merge (acceptance on recorded data) --------------------------------------------------------
def test_merge_maamannan_key_roles_and_top_cast() -> None:
    parsed = json.loads((FIX / "credits" / "maamannan_parsed.json").read_text())["credits"]
    tm = from_tmdb_movie(TmdbClient(None, TMDB_FIX, offline=True).movie(906223), TAX)
    merged = Merger(TAX, max_cast=40).merge(parsed, tm)
    by_role: dict[str, list[Any]] = {}
    for m in merged:
        by_role.setdefault(m.role, []).append(m)

    def one(role: str) -> list[str]:
        return [m.name for m in by_role[role] if m.status != "rejected"]

    assert one("director") == ["Mari Selvaraj"]
    assert one("music_director") == ["A.R. Rahman"]
    assert one("cinematographer") == ["Theni Eashwar"]  # OCR "THENI ESWAR", resolved via TMDB
    cast = sorted(by_role["actor"], key=lambda m: (m.billing_order is None, m.billing_order))
    assert [m.name for m in cast[:4]] == [
        "Vadivelu",
        "Udhayanidhi Stalin",
        "Fahadh Faasil",
        "Keerthy Suresh",
    ]
    for m in cast[:4]:
        assert m.sources == {"ocr", "tmdb"} or set(m.sources) == {"ocr", "tmdb"}
        assert m.confidence >= 0.9 and m.data()["rationale"]
    assert not [m for m in merged if m.status == "conflict"]


def test_conflicts_are_flagged_for_key_roles() -> None:
    tm = from_tmdb_movie(TmdbClient(None, TMDB_FIX, offline=True).movie(906223), TAX)
    fake = cp.RulesParser(TAX).parse_card(
        card([("DIRECTED BY", 0.40, 0.40), ("SOMEONE ELSE", 0.40, 0.46)])
    )
    merged = Merger(TAX, max_cast=40).merge([p.to_json() for p in fake], tm)
    directors = [m for m in merged if m.role == "director"]
    assert {m.name for m in directors} == {"Someone Else", "Mari Selvaraj"}
    assert all(m.status == "conflict" for m in directors)
    assert all(m.data()["conflict"]["role"] == "director" for m in directors)


def test_title_card_found() -> None:
    cards = json.loads((FIX / "credits" / "maamannan_ocr.json").read_text())["cards"]
    hit = title_on_cards(cards, ["Maamannan"], TAX.match.title_accept)
    assert hit is not None and hit["start_s"] < 60
