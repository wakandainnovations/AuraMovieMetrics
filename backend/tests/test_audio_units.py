"""P06 unit tests: chunking/crossfade, MPS block convolutions, loudness, onsets/tempo, class fusion
and smoothing, events, BGM cues/themes/drops, the taxonomy, and long-file tagging alignment.
No models are loaded here (see test_audio_models.py)."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

from amm.ml import separation
from amm.ml.audioset import audioset_labels, label_index, tag_long
from amm.ml.separation import Crossfader, patch_long_convs, plan_chunks
from amm.services import audio_classes as ac
from amm.services import audio_events as ae
from amm.services import audio_features as af
from amm.services import bgm
from amm.taxonomy.loader import AUDIO_CLASS_IDS, TaxonomyError, load_audio, load_audio_from


# ------------------------------------------------------------------ chunks + crossfade
@pytest.mark.parametrize("n", [1, 999, 10_000, 44_100 * 7 + 13])
def test_plan_chunks_cover_the_file_and_overlap_by_the_crossfade(n: int) -> None:
    sr = 1000
    chunks = plan_chunks(n, sr, chunk_s=2.0, context_s=0.5, xfade_s=0.2)
    assert chunks[0].keep_start == 0 and chunks[-1].keep_end == n
    for a, b in itertools.pairwise(chunks):
        assert a.keep_end - b.keep_start == 200  # neighbours overlap by exactly the crossfade
    for c in chunks:
        assert 0 <= c.read_start <= c.keep_start < c.keep_end <= c.read_end <= n
        assert c.keep_start - c.read_start <= 500 and c.read_end - c.keep_end <= 500
    assert len(chunks) == 1 or chunks[-1].keep_end - chunks[-1].keep_start >= 2000 // 4


def test_chunks_separated_side_by_side_come_out_in_order_and_unchanged(tmp_path: Path) -> None:
    from amm.ml import audio_io
    from amm.stages.audio_separation import _separated

    sr = 8000
    x = np.random.default_rng(1).normal(0, 0.1, (sr * 7, 2)).astype(np.float32)
    with audio_io.FlacWriter(tmp_path / "x.flac", sr, 2) as w:
        w.write(x)
    chunks = plan_chunks(len(x), sr, chunk_s=1.0, context_s=0.2, xfade_s=0.05)
    sep = separation.HpssSeparator(sr)
    one, many = (list(_separated(sep, tmp_path / "x.flac", chunks, n)) for n in (1, 3))
    assert [c.idx for c, _ in many] == [c.idx for c in chunks]
    assert all(np.array_equal(a, b) for (_, a), (_, b) in zip(one, many, strict=True))


def test_crossfader_rebuilds_a_signal_from_overlapping_parts() -> None:
    rng = np.random.default_rng(0)
    n, sr = 23_456, 1000
    x = rng.standard_normal((n, 3)).astype(np.float32)
    chunks = plan_chunks(n, sr, 3.0, 1.0, 0.25)
    fader = Crossfader(chunks[0].keep_end - chunks[1].keep_start)
    out = np.concatenate(
        [
            fader.push(x[c.keep_start : c.keep_end], c.idx == 0, c.idx == len(chunks) - 1)
            for c in chunks
        ]
    )
    assert out.shape == x.shape
    np.testing.assert_allclose(out, x, atol=1e-6)  # equal-gain fade of identical audio


def test_block_convolutions_match_torch_exactly(monkeypatch: pytest.MonkeyPatch) -> None:
    torch = pytest.importorskip("torch")
    nn = torch.nn
    monkeypatch.setattr(separation, "MPS_MAX_OUT", 1000)
    monkeypatch.setattr(separation, "BLOCK_OUT", 333)
    torch.manual_seed(0)
    model = nn.Sequential(
        nn.Conv1d(2, 8, 8, stride=4, padding=2),
        nn.Conv1d(8, 8, 3, padding=1, dilation=1),
        nn.ConvTranspose1d(8, 4, 8, stride=4, padding=2),
        nn.ConvTranspose1d(4, 2, 5, stride=2, padding=1, output_padding=1),
    )
    x = torch.randn(2, 2, 20_011)
    with torch.no_grad():
        ref = model(x)
        assert patch_long_convs(model) == 4
        assert patch_long_convs(model) == 0  # idempotent
        got = model(x)
    assert got.shape == ref.shape
    assert float((got - ref).abs().max()) < 1e-4


# ------------------------------------------------------------------ loudness + features
def _sine(sr: int, s: float, f: float, amp: float, ch: int = 2) -> np.ndarray:
    t = np.arange(int(sr * s)) / sr
    return np.repeat((amp * np.sin(2 * np.pi * f * t))[:, None], ch, axis=1)


@pytest.mark.parametrize("sr", [44100, 48000, 16000])
def test_integrated_loudness_matches_pyloudnorm(sr: int) -> None:
    pyln = pytest.importorskip("pyloudnorm")
    rng = np.random.default_rng(1)
    x = _sine(sr, 12, 997, 0.2) + 0.05 * rng.standard_normal((sr * 12, 2))
    x[sr * 4 : sr * 6] *= 0.05  # a quiet stretch the gates must handle
    ref = pyln.Meter(sr).integrated_loudness(x)
    kw = af.KWeighter(sr, 2)
    blocks = [kw.feed(x[i : i + 12_345]) for i in range(0, len(x), 12_345)] + [kw.finish()]
    got = af.integrated_lufs(np.concatenate(blocks))
    assert got is not None and abs(got - ref) < 0.2


def test_loudness_of_a_full_scale_1k_sine_is_about_minus_3_lufs() -> None:
    sr = 48000
    kw = af.KWeighter(sr, 1)
    ms = np.concatenate([kw.feed(_sine(sr, 5, 1000, 1.0, 1)[:, 0]), kw.finish()])
    assert abs(af.integrated_lufs(ms) - (-3.01)) < 0.1  # type: ignore[operator]


def test_silence_has_no_integrated_loudness_and_window_means() -> None:
    assert af.integrated_lufs(np.full(50, 1e-14)) is None
    x = np.arange(10, dtype=float)
    np.testing.assert_allclose(af.trailing_mean(x, 3)[2:], [1, 2, 3, 4, 5, 6, 7, 8])
    assert af.centred_mean(x, 3)[5] == 5.0
    st = np.concatenate([np.full(50, -30.0), np.full(50, -10.0)])
    lr = af.local_range(st, 40, 10)
    assert np.nanmax(lr) > 15 and np.nanmin(lr) == 0


def test_onsets_and_tempo_of_a_click_track() -> None:
    fps, sr, hop = 100.0, 16000, 160
    t = np.arange(sr * 20) / sr
    clicks = (np.mod(t, 0.5) < 0.01) * np.sin(2 * np.pi * 2000 * t)  # 120 BPM
    flux = af.stft_flux(clicks.astype(np.float64), 1024, hop)
    onsets = af.pick_onsets(flux, fps)
    assert 36 <= len(onsets) <= 42  # 40 clicks in 20 s
    bpm, strength = af.tempo_track(flux, fps, 8.0, 1.0, (60, 200))
    mid = bpm[4:16]
    assert np.all(np.abs(mid - 120) < 3), mid
    # off-grid tempo (lag 6000/113 = 53.1 frames): interpolation lands within 1 BPM
    clicks2 = (np.mod(t, 60 / 113) < 0.01) * np.sin(2 * np.pi * 2000 * t)
    bpm2, _ = af.tempo_track(
        af.stft_flux(clicks2.astype(np.float64), 1024, hop), fps, 8.0, 1.0, (60, 200)
    )
    assert np.nanmedian(np.abs(bpm2[4:16] - 113)) < 1.0, bpm2
    assert strength[4:16].min() > 0.3


# ------------------------------------------------------------------ classes
def test_viterbi_ignores_blips_and_min_durations_merge() -> None:
    k = len(AUDIO_CLASS_IDS)
    em = np.full((100, k), 0.02)
    em[:, 0] = 0.9
    em[40:42, 0], em[40:42, 3] = 0.02, 0.95  # a 0.2 s music blip inside speech
    em[60:90, 0], em[60:90, 3] = 0.02, 0.95  # a real 3 s music stretch
    em /= em.sum(1, keepdims=True)
    path = ac.viterbi(em, switch_cost=6.0)
    assert set(path[35:50]) == {0} and set(path[62:88]) == {3}
    blip = np.zeros(100, np.int64)
    blip[50:52] = 5
    cleaned = ac.enforce_min_durations(blip, em, 10.0, ac.SmoothingConfig(default_min_s=0.5))
    assert set(cleaned) == {0}


def test_class_scores_follow_the_evidence() -> None:
    cfg = ac.FusionConfig()
    n = 5
    z, o = np.zeros(n), np.ones(n)

    def ev(**kw: np.ndarray) -> dict[str, np.ndarray]:
        base = {k: z.copy() for k in ac.EVIDENCE}
        base.update(kw)
        return base

    loud = {"mix_act": o, "vocal_act": o, "vocal_share": o}
    cases = {
        "silence": ev(),
        "speech": ev(**loud, ina_speech=o, tag_speech=o),
        "speech_over_music": ev(**loud, ina_speech=o, tag_music=o, music_act=o),
        "singing": ev(**loud, tag_singing=o, tag_music=o, music_act=o),
        "music": ev(mix_act=o, music_act=o, ina_music=o),
        "effects": ev(mix_act=o),
    }
    for want, e in cases.items():
        s = ac.class_scores(e, cfg, have_ina=True)
        assert AUDIO_CLASS_IDS[int(np.argmax(s[0]))] == want, (want, s[0].round(2))
    # vocal bleed under loud music is not a voice
    bleed = ev(mix_act=o, music_act=o, ina_music=o, vocal_act=o, tag_speech=o * 0.3)
    assert AUDIO_CLASS_IDS[int(np.argmax(ac.class_scores(bleed, cfg, True)[0]))] == "music"


def test_ina_music_with_vocals_is_singing_only_when_the_tagger_hears_music() -> None:
    """Regression (a feature film's crowd scene): ina calls a shouting crowd "music" and the
    vocal stem is loud, but the tagger hears speech, not music. Evidence means from real
    segments."""
    cfg = ac.FusionConfig()

    def cls(**kw: float) -> str:
        e = {k: np.full(1, kw.get(k, 0.0)) for k in ac.EVIDENCE}
        return AUDIO_CLASS_IDS[int(np.argmax(ac.class_scores(e, cfg, True)[0]))]

    shout = dict(ina_music=1, tag_speech=0.21, tag_singing=0.01, tag_music=0.04,
                 vocal_act=0.99, music_act=0.31, mix_act=1, vocal_share=0.98)  # fmt: skip
    fight = dict(ina_music=1, tag_speech=0.26, tag_singing=0.03, tag_music=0.24,
                 vocal_act=1, music_act=1, mix_act=1, vocal_share=0.86)  # fmt: skip
    song = dict(ina_music=1, tag_speech=0, tag_singing=0.06, tag_music=0.63,
                vocal_act=0.67, music_act=0.7, mix_act=0.88, vocal_share=0.81)  # fmt: skip
    aria = dict(ina_music=1, tag_speech=0.04, tag_singing=0.09, tag_music=0.4,
                vocal_act=0.65, music_act=0.43, mix_act=0.8, vocal_share=0.9)  # fmt: skip
    assert cls(**shout) != "singing" and cls(**fight) != "singing"
    assert cls(**song) == "singing" and cls(**aria) == "singing"


def test_rasterize_song_regions_and_gain() -> None:
    r = ac.rasterize([("speech", 0.25, 0.75), ("music", 0.75, 1.0)], ("speech", "music"), 10, 10)
    assert r[2, 0] == pytest.approx(0.5) and r[3:7, 0].tolist() == [1, 1, 1, 1]
    assert r[7, 0] == pytest.approx(0.5) and r[7, 1] == pytest.approx(0.5)
    segs = [ac.ClassSegment(lab, a, b, 1.0) for lab, a, b in [
        ("singing", 10, 25), ("speech", 25, 28), ("singing", 28, 50),
        ("singing", 80, 85)]]  # fmt: skip
    regions = ac.song_regions(segs, merge_gap_s=6, min_s=20, pad_s=1)
    assert regions == [(9.0, 51.0)]  # the 5 s line at 80 s is not a song
    sr = 100
    g = ac.region_gain(regions, 0, 6000, sr, ramp_s=0.5)
    assert g[800] == 1 and g[2000] == 0 and g[5200] == 1
    assert 0 < g[880] < 1  # ramping down into the region


def test_song_regions_bridge_instrumental_breaks_but_not_dialogue() -> None:
    # a song with a 12 s instrumental break, then a sung bit after a 12 s gap with a line spoken
    segs = [ac.ClassSegment(lab, a, b, 1.0) for lab, a, b in [
        ("singing", 0, 30), ("music", 30, 42), ("singing", 42, 70),
        ("music", 70, 76), ("speech", 76, 80), ("music", 80, 82), ("singing", 82, 110),
        ("music", 110, 150), ("singing", 150, 160)]]  # fmt: skip
    old = ac.song_regions(segs, merge_gap_s=6, min_s=20, pad_s=0)
    assert old == [(0, 30), (42, 70), (82, 110)]
    new = ac.song_regions(segs, merge_gap_s=6, min_s=20, pad_s=0, music_gap_s=25)
    assert new == [(0, 70), (82, 110)]  # speech in the gap keeps them apart; 40 s is too long


# ------------------------------------------------------------------ events
def test_taxonomy_loads_and_validates(tmp_path: Path) -> None:
    tax = load_audio()
    assert [c.id for c in tax.classes] == list(AUDIO_CLASS_IDS)
    names = set(audioset_labels())
    assert all(a in names for e in tax.events for a in e.audioset)
    for need in ("explosion", "gunshot", "punch", "crowd", "cheering", "whistle", "applause",
                 "laughter", "crying", "scream", "siren", "vehicle", "rain", "thunder",
                 "temple_bells", "drums"):  # fmt: skip
        tax.event(need)
    bad = (Path(__file__).parents[1] / "amm/taxonomy/audio.yaml").read_text()
    (tmp_path / "a.yaml").write_text(bad.replace("[Explosion, Boom", "[Kaboom, Boom", 1))
    with pytest.raises(TaxonomyError, match="Kaboom"):
        load_audio_from(tmp_path / "a.yaml")
    (tmp_path / "b.yaml").write_text(bad.replace("release: 0.15", "release: 0.95", 1))
    with pytest.raises(TaxonomyError, match="release"):
        load_audio_from(tmp_path / "b.yaml")


def test_hysteresis_and_merge() -> None:
    s = np.array([0, 0.2, 0.5, 0.3, 0.2, 0.05, 0.4, 0.05, 0.05, 0.05, 0.6, 0.1])
    assert ae.hysteresis(s, 0.4, 0.15) == [(1, 5), (6, 7), (10, 11)]
    assert ae.merge_runs([(1, 5), (6, 7), (10, 11)], 1) == [(1, 7), (10, 11)]
    assert ae.pool_max(np.arange(10.0)[:, None], 5, 1).ravel().tolist() == [4, 9]


def test_detect_finds_events_with_evidence() -> None:
    tax = load_audio()
    idx = label_index()
    n = 30
    mix = np.zeros((n, len(audioset_labels())), np.float32)
    music = mix.copy()
    mix[5:8, idx["Explosion"]] = [0.2, 0.7, 0.3]
    music[6, idx["Boom"]] = 0.5
    mix[15:18, idx["Applause"]] = 0.6  # 3 s of applause
    mix[25, idx["Crowd"]] = 0.9  # crowd needs ≥ 2 s
    events, series = ae.detect(tax, {"mix": mix, "music": music}, 1.0, merge_gap_s=2.0)
    got = {e.category: e for e in events}
    assert set(got) == {"explosion", "applause"}
    ex = got["explosion"]
    assert (ex.start_s, ex.end_s, ex.peak_s) == (5.0, 8.0, 6.5) and ex.peak == pytest.approx(0.7)
    assert ex.top[0] == ("Explosion", 0.7)
    data = ae.event_data(ex, tax.event("explosion"))
    assert data["source"] == "both" and data["icon"] == "bomb" and "peak 0.70" in data["rationale"]
    assert ae.event_data(got["applause"], tax.event("applause"))["source"] == "mix"
    assert series["explosion"].shape == (n,)


# ------------------------------------------------------------------ BGM
def test_music_spans_and_windows() -> None:
    cfg = bgm.CueConfig(merge_gap_s=3, min_cue_s=6)
    segs = [{"label": lab, "start_s": a, "end_s": b} for lab, a, b in [
        ("music", 0, 4), ("speech", 4, 6), ("speech_over_music", 6, 12), ("singing", 12, 40),
        ("music", 40, 43), ("silence", 43, 60), ("music", 60, 64)]]  # fmt: skip
    assert bgm.music_spans(segs, cfg) == [(0.0, 12.0)]  # gap 2 s joins; songs are not BGM
    w = bgm.windows_for(0, 23, bgm.CueConfig(window_s=10, hop_s=5))
    assert w[0] == (0.0, 10.0) and w[-1] == (13.0, 23.0)
    assert bgm.windows_for(0, 7, cfg) == [(0.0, 7.0)]


def test_cues_split_on_a_change_and_cluster_into_recurring_themes() -> None:
    rng = np.random.default_rng(3)
    a, b = rng.standard_normal(16), rng.standard_normal(16)

    def noisy(v: np.ndarray) -> np.ndarray:
        x = v + 0.05 * rng.standard_normal(16)
        return x / np.linalg.norm(x)

    cfg = bgm.CueConfig(window_s=10, hop_s=10, min_cue_s=6, split_distance=0.45)
    cue = bgm.Cue(0, 60, bgm.windows_for(0, 60, cfg))
    emb = np.stack([noisy(a), noisy(a), noisy(a), noisy(b), noisy(b), noisy(b)])
    parts = bgm.split_cue(cue, emb, cfg)
    assert [(p.start_s, p.end_s) for p in parts] == [(0, 30.0), (30.0, 60)]
    assert "music changes" in (parts[1].split_reason or "")
    later = bgm.Cue(100, 130, [(100, 110)])
    later.emb = noisy(a)
    cues = [*parts, later]
    bgm.assign_themes(cues, bgm.ThemeConfig(theme_distance=0.25))
    assert [c.theme_id for c in cues] == [1, 2, 1]
    assert cues[0].theme_size == 2 and cues[1].theme_size == 1 and cues[1].confidence is None
    assert cues[2].confidence is not None and cues[2].confidence > 0.95


def test_bgm_drops_after_a_low() -> None:
    t = np.arange(0, 60, 0.1)
    e = np.full_like(t, 0.6)
    e[(t >= 20) & (t < 25)] = 0.1  # a lull…
    e[t >= 25] = 0.9  # …then the drop at 25 s
    drops = bgm.find_drops(t, e, bgm.DropConfig())
    assert len(drops) == 1 and abs(drops[0]["t"] - 25.0) <= 0.5
    assert drops[0]["low"] < 0.2 and drops[0]["rise"] > 0.6
    flat = bgm.find_drops(t, np.full_like(t, 0.5), bgm.DropConfig())
    assert flat == []


def test_mood_is_a_distribution_over_prompts() -> None:
    text = np.eye(3, 4)
    m = bgm.mood(np.array([0.9, 0.1, 0.0, 0.0]), text, ["heroic", "sad", "calm"], 0.05)
    assert next(iter(m)) == "heroic" and sum(m.values()) == pytest.approx(1.0, abs=0.01)


# ------------------------------------------------------------------ tagging long files
class _RampTagger:
    """Probability of class 0 = the time (s) at the frame centre / 100: checks alignment."""

    name, device, sample_rate, native_hz = "ramp", "cpu", 100, 2.0

    def frames(self, audio: np.ndarray) -> np.ndarray:
        n = int(np.ceil(len(audio) / self.sample_rate * self.native_hz))
        out = np.zeros((n, len(audioset_labels())), np.float32)
        out[:, 0] = audio[:: self.sample_rate // 2][:n] / 100.0  # the audio *is* the time
        return out

    def close(self) -> None:
        pass


def test_tag_long_keeps_time_alignment_across_chunks() -> None:
    sr, total = 100, 100 * 37
    clock = (np.arange(total) / sr).astype(np.float32)
    ctx = 300  # 3 s of context

    def chunks() -> Iterator[tuple[int, np.ndarray]]:
        for s in range(0, total, 1000):
            lo, hi = max(0, s - ctx), min(total, s + 1000 + ctx)
            yield s, clock[lo:hi]

    probs = tag_long(_RampTagger(), chunks(), total, out_hz=1.0, context_samples=ctx)
    assert probs.shape == (37, 527)
    got = probs[:, 0].astype(np.float32) * 100
    np.testing.assert_allclose(got, np.arange(37) + 0.25, atol=0.02)  # mean of t, t+0.5
