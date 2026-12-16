"""P07 speech: pure logic (no models, no DB)."""

from __future__ import annotations

import numpy as np
import pytest

from amm.ml.asr import RawSegment, RawWord
from amm.ml.vad import intersect, merge, overlap_s, subtract
from amm.services import speech_text as st
from amm.services import transcript as tr
from amm.taxonomy.speech import load_speech


@pytest.fixture(scope="module")
def tax():  # type: ignore[no-untyped-def]
    return load_speech()


# --------------------------------------------------------------------------------------------
# taxonomy + text
# --------------------------------------------------------------------------------------------
def test_taxonomy_languages_and_tags(tax) -> None:  # type: ignore[no-untyped-def]
    assert {"te", "ta", "hi", "kn", "ml", "en"} <= set(tax.candidates)
    assert tax.script_of_language("ta") == "tamil"
    assert tax.script_of_language("en") == "latin"
    assert tax.from_tag("eng") == "en" and tax.from_tag("tel") == "te"
    assert tax.from_tag("ger") is None
    # Indic scripts compress better than Latin: a stricter limit would reject clean Tamil
    assert tax.guards.max_compression("tamil") > tax.guards.max_compression("latin")


def test_scripts_romanize_and_code_mix(tax) -> None:  # type: ignore[no-untyped-def]
    assert st.word_script("வணக்கம்", tax) == "tamil"
    assert st.word_script("hello", tax) == "latin"
    assert st.romanize("வணக்கம்", tax) == "vaṇakkam"
    assert st.romanize("ఏమిటి", tax) == "ēmiṭi"
    assert st.romanize("okay", tax) == "okay"  # Latin words pass through
    mix = st.code_mix("ఏమిటి ఇది okay అన్నా", "te", tax)
    assert mix["own_script"] == "telugu" and float(mix["ratio"]) == 0.25


def test_wer_repeats_and_fold() -> None:
    assert st.wer("the cat sat", "the cat sat") == 0.0
    assert st.wer("the cat sat down", "the dog sat") == pytest.approx(0.5)
    assert st.edit_distance(list("kitten"), list("sitting")) == 3
    toks = ["go", "go", "go", "go", "go", "go", "now"]
    keep = st.collapse_repeats(toks, max_repeats=4)
    assert [toks[i] for i in keep] == ["go", "go", "now"]
    assert st.collapse_repeats(["a", "b", "a", "b", "c"], max_repeats=4) == [0, 1, 2, 3, 4]
    assert st.norm_words("Café, NAÏVE!") == ["café", "naïve"]
    assert st.fold("Café vaṇakkam") == "cafe vanakkam"  # search: diacritic-insensitive
    assert st.fold("வணக்கம்") == "வணக்கம்"  # Indic vowel signs are letters, kept
    assert st.compression_ratio("ha " * 50) > 5 > st.compression_ratio("a perfectly normal line")


def test_region_algebra() -> None:
    assert merge([(0, 1), (0.5, 2), (3, 4)]) == [(0, 2), (3, 4)]
    assert merge([(0, 1), (1.2, 2)], gap_s=0.3) == [(0, 2)]
    assert intersect([(0, 5)], [(1, 2), (4, 6)]) == [(1, 2), (4, 5)]
    assert subtract([(0, 5)], [(1, 2)]) == [(0, 1), (2, 5)]
    assert overlap_s(0.5, 3.5, [(0, 1), (3, 4)]) == pytest.approx(1.0)


# --------------------------------------------------------------------------------------------
# chunks + language
# --------------------------------------------------------------------------------------------
def test_plan_chunks_packs_and_splits() -> None:
    regions = [(0.0, 2.0), (2.5, 5.0), (10.0, 12.0), (20.0, 80.0)]
    ch = tr.plan_chunks(regions, "dialogue", max_s=28.0, join_gap_s=1.5, pad_s=0.0, min_s=0.3)
    spans = [(c.start, c.end) for c in ch]
    assert spans[0] == (0.0, 5.0)  # joined across a 0.5 s gap
    assert spans[1] == (10.0, 12.0)  # 5 s gap: a new chunk
    assert all(c.dur <= 28.0 + 1e-6 for c in ch)
    assert sum(c.dur for c in ch[2:]) == pytest.approx(60.0)  # the 60 s region, cut evenly
    assert [c.idx for c in ch] == list(range(len(ch)))


def test_choose_language_uses_priors() -> None:
    probs = {"en": 0.4, "ta": 0.35, "ja": 0.25}
    code, top = tr.choose_language(probs, ["ta", "te", "en"])
    assert code == "en" and "ja" not in top
    code, _ = tr.choose_language(probs, ["ta", "te", "en"], {"ta": 3.0})
    assert code == "ta"
    assert tr.film_language([("ta", 50.0), ("en", 10.0), ("en", 20.0)]) == "ta"


# --------------------------------------------------------------------------------------------
# guards
# --------------------------------------------------------------------------------------------
def _seg(text: str, s: float = 0.0, e: float = 2.0, **kw: float) -> RawSegment:
    toks = text.split()
    step = (e - s) / max(1, len(toks))
    words = [RawWord(s + i * step, s + (i + 1) * step, " " + t, 0.9) for i, t in enumerate(toks)]
    base = {"avg_logprob": -0.3, "no_speech_prob": 0.05, "compression_ratio": 1.2}
    base.update(kw)
    return RawSegment(s, e, text, temperature=0.0, words=words, **base)


def _build(tax, raw: RawSegment, language: str = "en", speech=None):  # type: ignore[no-untyped-def]
    return tr.build_line(
        raw,
        offset=100.0,
        language=language,
        lang_probs={language: 1.0},
        kind="dialogue",
        speech=speech if speech is not None else [(99.0, 110.0)],
        tax=tax,
        chunk_idx=0,
    )


def test_build_line_accepts_clean_speech(tax) -> None:  # type: ignore[no-untyped-def]
    ln = _build(tax, _seg("we have to follow our passions"))
    assert isinstance(ln, tr.Line)
    assert ln.start == pytest.approx(100.0) and ln.end == pytest.approx(102.0)
    assert len(ln.words) == 6 and ln.text == "we have to follow our passions"
    assert 0.8 < (ln.confidence or 0) <= 0.9


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (_seg("thank you", no_speech_prob=0.9, avg_logprob=-1.5), "no_speech"),
        (_seg("mumble mumble", avg_logprob=-2.0), "low_logprob"),
        (_seg("the cat sat on the mat", compression_ratio=3.0), "compression_ratio"),
        (_seg("a" * 40 + " " + "b" * 40, e=1.0), "chars_per_s"),
        (_seg("thank you for watching", no_speech_prob=0.4), "known_hallucination"),
        (_seg("", e=1.0), "empty"),
    ],
)
def test_build_line_guards(tax, raw: RawSegment, reason: str) -> None:  # type: ignore[no-untyped-def]
    out = _build(tax, raw)
    assert isinstance(out, tr.Rejected) and out.reason == reason


def test_build_line_vad_gating_and_repeats(tax) -> None:  # type: ignore[no-untyped-def]
    # no speech anywhere near: rejected
    assert _build(tax, _seg("hello there"), speech=[(200.0, 210.0)]).reason == "outside_vad"
    # trailing words stretched into silence are trimmed
    ln = _build(tax, _seg("one two three four", e=8.0), speech=[(100.0, 103.0)])
    assert isinstance(ln, tr.Line) and ln.text == "one two" and "edge_word_outside_vad" in ln.flags
    # a hallucinated loop is collapsed, not kept or dropped wholesale
    ln = _build(tax, _seg("no no no no no no no no stop", e=4.0, compression_ratio=3.0))
    assert isinstance(ln, tr.Line) and ln.text == "no no stop" and "repeats_collapsed" in ln.flags


def test_short_fast_line_is_kept(tax) -> None:  # type: ignore[no-untyped-def]
    # Sintel: "Goodnight, scales." squeezed into 0.6 s by DTW must not be called a hallucination
    raw = _seg("Goodnight, scales.", s=0.0, e=1.2)
    raw.words = [RawWord(0.6, 0.9, " Goodnight,", 0.9), RawWord(0.9, 1.2, " scales.", 0.9)]
    assert isinstance(_build(tax, raw), tr.Line)


def test_foreign_script_rejected_for_tamil(tax) -> None:  # type: ignore[no-untyped-def]
    assert (
        _build(tax, _seg("ご視聴ありがとう ございました"), language="ta").reason == "foreign_script"
    )
    assert isinstance(_build(tax, _seg("வணக்கம் okay நண்பா"), language="ta"), tr.Line)


def test_dedupe_lines_drops_overlapping_duplicate() -> None:
    a = tr.Line(0.0, 2.0, "hello there", [], "en", confidence=0.9)
    b = tr.Line(0.2, 2.1, "hello there", [], "en", confidence=0.5)
    c = tr.Line(3.0, 4.0, "bye", [], "en", confidence=0.5)
    out = tr.dedupe_lines([a, b, c])
    assert [ln.text for ln in out] == ["hello there", "bye"] and out[0].confidence == 0.9


# --------------------------------------------------------------------------------------------
# speakers
# --------------------------------------------------------------------------------------------
def _line(words: list[tuple[float, float, str]]) -> tr.Line:
    ws = [tr.Word(s, e, w, 0.9) for s, e, w in words]
    return tr.Line(ws[0].s, ws[-1].e, " ".join(w.w for w in ws), ws, "en", confidence=0.9)


def test_assign_speakers_splits_at_change() -> None:
    ln = _line([(0, 0.5, "are"), (0.5, 1.0, "you"), (1.0, 1.5, "ready"), (2.0, 2.5, "of"),
                (2.5, 3.0, "course"), (3.0, 3.5, "I"), (3.5, 4.0, "am")])  # fmt: skip
    turns = [tr.Turn(0.0, 1.7, "A"), tr.Turn(1.8, 4.2, "B")]
    out = tr.assign_speakers([ln], turns, min_run_words=2, min_run_s=0.6, overlap_min_s=0.15)
    assert [(x.speaker, x.text) for x in out] == [("A", "are you ready"), ("B", "of course I am")]
    assert all("split_at_speaker_change" in x.flags for x in out)


def test_assign_speakers_absorbs_blips_and_flags_overlap() -> None:
    ln = _line([(0, 0.5, "one"), (0.5, 1.0, "two"), (1.0, 1.2, "uh"), (1.2, 1.7, "three"),
                (1.7, 2.2, "four")])  # fmt: skip
    # a 0.2 s one-word blip of B inside A is noise
    turns = [tr.Turn(0.0, 1.0, "A"), tr.Turn(1.0, 1.2, "B"), tr.Turn(1.2, 2.2, "A")]
    out = tr.assign_speakers([ln], turns, min_run_words=2, min_run_s=0.6, overlap_min_s=0.15)
    assert len(out) == 1 and out[0].speaker == "A"
    # pyannote-style overlap: B talks over the whole line
    turns = [tr.Turn(0.0, 2.2, "A"), tr.Turn(0.0, 2.2, "B", None)]
    out = tr.assign_speakers([ln], turns, min_run_words=2, min_run_s=0.6, overlap_min_s=0.15)
    assert out[0].overlap and set(out[0].speakers_overlapping) >= {"B"} - {out[0].speaker}


def test_assign_speakers_leaves_lyrics_alone() -> None:
    ln = _line([(0, 1, "la"), (1, 2, "la")])
    ln.kind = "lyrics"
    out = tr.assign_speakers([ln], [tr.Turn(0, 2, "A")], min_run_words=2, min_run_s=0.6,
                             overlap_min_s=0.15)  # fmt: skip
    assert out[0].speaker is None


def test_rename_speakers_by_talk_time() -> None:
    lines = [_line([(0, 1, "a")]), _line([(2, 3, "b")])]
    lines[0].speaker, lines[1].speaker = "x", "y"
    turns = [tr.Turn(0, 1, "x"), tr.Turn(2, 9, "y")]
    mapping, summary = tr.rename_speakers(lines, turns)
    assert mapping == {"y": "S1", "x": "S2"}
    assert [ln.speaker for ln in lines] == ["S2", "S1"]
    assert summary[0] == {"id": "S1", "raw": "y", "talk_s": 7.0, "lines": 1, "first_s": 2.0}


# --------------------------------------------------------------------------------------------
# subtitles + scene features
# --------------------------------------------------------------------------------------------
def test_subtitle_agreement_measures_wer_and_offset() -> None:
    cues = [tr.Cue(10.0, 12.0, "I'm searching for someone."),
            tr.Cue(13.0, 15.0, "Someone very dear?"),
            tr.Cue(20.0, 22.0, "A dragon.")]  # fmt: skip
    lines = [tr.Line(10.2, 11.8, "I'm searching for someone.", [], "en"),
             tr.Line(13.2, 14.6, "Someone very dear.", [], "en")]  # fmt: skip
    r = tr.subtitle_agreement(lines, cues, window_s=60.0)
    assert r["cues"] == 3 and r["matched"] == 2
    assert r["wer"] == pytest.approx(2 / 10, abs=1e-3)  # "a dragon" missed ("I'm" is 2 tokens)
    assert r["start_offset_s"]["median"] == pytest.approx(0.2)
    assert r["start_offset_s"]["median_abs"] <= 0.3  # the P07 sync bar
    assert 0.4 < r["cue_time_covered"] < 0.7 and r["line_time_covered"] == 1.0


def test_scene_features_columns() -> None:
    a = tr.Line(0.0, 2.0, "x", [], "ta", speaker="S1")
    b = tr.Line(5.0, 6.0, "y", [], "en", speaker="S2")
    t, cols = tr.scene_features([a, b], duration=8.0)
    assert len(t) == 8 and {"speech", "spk_S1", "spk_S2", "lang_ta", "lang_en"} <= set(cols)
    assert cols["speech"][0] == 1.0 and cols["speech"][3] == 0.0
    assert cols["spk_S2"][5] == 1.0 and cols["spk_S1"][5] == 0.0
    assert np.all(cols["lang_ta"][:2] == 1.0)


def test_line_json_round_trip() -> None:
    ln = _line([(1.0, 1.5, "hi"), (1.5, 2.0, "there")])
    ln.speaker, ln.flags = "S1", ["x"]
    back = tr.Line.from_json(ln.to_json())
    assert back == ln


def test_rate_guard_counts_letters_not_code_points(tax) -> None:  # type: ignore[no-untyped-def]
    # Maamannan: a fluent 1.66 s Tamil line is 48 code points but 25 letters (vowel signs and
    # viramas are marks); counting code points rejected 54 real lines as "too fast"
    text = "பிள்ளைகளுக்குப் பாடம் சொல்லிக் கொடுத்துட்டுருக்கோம்"
    assert st.letter_count(text) == 25 and len(text.replace(" ", "")) == 48
    assert isinstance(_build(tax, _seg(text, e=1.66), language="ta"), tr.Line)


def test_first_word_snaps_to_the_speech_onset(tax) -> None:  # type: ignore[no-untyped-def]
    # Whisper's DTW starts a chunk's first word at the chunk start (padded VAD edge): Sintel and
    # ToS lines started a steady 0.40 s before the speech onset until this snap
    raw = _seg("we leave at dawn", s=0.0, e=2.0)
    speech = [(100.2, 102.5)]  # VAD region, padded 0.2 s: the onset is 100.4
    ln = tr.build_line(raw, offset=100.0, language="en", lang_probs={}, kind="dialogue",
                       speech=speech, tax=tax, chunk_idx=0, onset_pad_s=0.2)  # fmt: skip
    assert isinstance(ln, tr.Line)
    assert ln.start == pytest.approx(100.4) and ln.words[0].s == pytest.approx(100.4)
    assert ln.words[1].s == pytest.approx(100.5)  # words already inside speech are untouched
    assert "start_snapped_to_speech" in ln.flags
    # a word after a pause inside the chunk snaps to its own region's onset
    raw = _seg("one two three four", s=0.0, e=4.0)
    ln = tr.build_line(raw, offset=100.0, language="en", lang_probs={}, kind="dialogue",
                       speech=[(100.0, 101.6), (102.6, 104.2)], tax=tax, chunk_idx=0,
                       onset_pad_s=0.2)  # fmt: skip
    assert isinstance(ln, tr.Line)
    assert [round(w.s, 2) for w in ln.words] == [100.2, 101.0, 102.8, 103.0]


def test_split_spans_uses_vad_regions_then_slices() -> None:
    c = tr.Chunk(
        0, 100.0, 125.0, "dialogue", regions=[(99.0, 101.0), (101.5, 101.6), (103.0, 124.0)]
    )
    spans = tr.split_spans(c, 10.0)
    assert spans[0] == (100.0, 101.0)  # clipped to the chunk; the 0.1 s blip dropped
    assert [round(b - a, 2) for a, b in spans[1:]] == [7.0, 7.0, 7.0]  # 21 s → 3 equal slices
    assert tr.split_spans(tr.Chunk(1, 0.0, 5.0, "dialogue"), 10.0) == [(0.0, 5.0)]


def test_short_first_word_snaps_most_of_the_way(tax) -> None:  # type: ignore[no-untyped-def]
    # Sintel 111 s: "It" at 0.00-0.42 in a chunk padded 0.2 s; the onset (111.55) is inside its
    # last 50 ms, so it moves to 50 ms before its end rather than not at all
    raw = _seg("It has shed", s=0.0, e=1.0)
    raw.words[0].end = 0.42
    speech = [(111.35, 114.06)]
    ln = tr.build_line(raw, offset=111.15, language="en", lang_probs={}, kind="dialogue",
                       speech=speech, tax=tax, chunk_idx=0, onset_pad_s=0.2)  # fmt: skip
    assert isinstance(ln, tr.Line)
    assert ln.start == pytest.approx(111.52)


def test_mostly_loop_segment_is_rejected_even_when_collapsed(tax) -> None:  # type: ignore[no-untyped-def]
    # Maamannan 724 s: one phrase over 8 s, ratio 12.3; collapsing it left a garbage line that
    # hid four real ones
    text = " ".join(["காலி பாடும் என்றால்"] * 9)
    out = _build(tax, _seg(text, e=8.0, compression_ratio=12.3), language="ta")
    assert isinstance(out, tr.Rejected) and out.reason == "compression_ratio"
    # a small repeat inside a normal line is still collapsed and kept
    ok = _build(tax, _seg("வா வா வா வா வா வா போலாம் இப்போ", e=3.0, compression_ratio=4.0), language="ta")
    assert isinstance(ok, tr.Line) and "repeats_collapsed" in ok.flags
