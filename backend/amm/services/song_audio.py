"""Song audio analysis (P15 `song_audio`), the main-process part.

* **Structure** (self-similarity): beat-synchronous chroma + MFCC frames (fixed 0.5 s frames
  without beats) → a recurrence-weighted self-similarity matrix → checkerboard novelty →
  boundaries (≥ `min_section_s` apart) → sections clustered by their mean feature (average
  linkage, cosine). Labels: a non-vocal first / last section is the intro / outro, non-vocal
  middle sections are interludes, the repeated vocal cluster with the most energy x repeats is
  the **chorus**, other vocal sections are verses, and a vocal section heard once after the
  first chorus is the bridge. Dialogue interruptions (songs_detect) are their own sections.
* **Hook**: the `hook_s` window that recurs most (diagonal stripes of the chroma SSM: mean
  similarity along the window ≥ `hook_sim` and ≥ the row mean + `hook_z` SD, so a repeat must
  stand out from the rest of the song, non-overlapping), weighted by vocal presence and
  energy. Gives its occurrences, the repetition count, time-to-hook (first occurrence - song
  start) and a 0-1 strength = 0.5 · ramp(repeats, 1, 5) + 0.3 · match similarity + 0.2 · lift
  (hook energy above the song's).
* **Melodic memorability** (proxy) from the vocal pitch (pYIN on the vocals stem): notes →
  stepwise share (|interval| ≤ 2 semitones), range fit (7-14 semitones is easy to sing), and
  motif repetition (repeated 3-interval n-grams). 0.35 / 0.25 / 0.4.
* **Mix**: integrated loudness (BS.1770, `audio_features`), loudness range, vocal clarity =
  vocals-stem level minus music-stem level (dB) where the voice is active, spectral centroid of
  the voice (brightness), pitch median and range.
* **Fallback descriptors** without Essentia (tests, offline): librosa beat tracking, a
  Krumhansl key estimate, danceability from beat strength and tempo, energy from level and
  onset rate. Marked `backend: librosa`.
* **Similarity**: CLAP (or chroma) embedding per song vs the songs of benchmark films.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

SR = 22050
HOP = 512


@dataclass(frozen=True)
class AudioConfig:
    frame_s: float = 0.5
    min_section_s: float = 8.0
    novelty_kernel_s: float = 8.0
    cluster_distance: float = 0.12
    hook_s: float = 6.0
    hook_sim: float = 0.82
    hook_z: float = 2.0
    vocal_db: float = -40.0


def _ramp(x: float, lo: float, hi: float) -> float:
    return float(np.clip((x - lo) / (hi - lo), 0.0, 1.0))


# --------------------------------------------------------------------------------------------
# frame features
# --------------------------------------------------------------------------------------------
@dataclass
class Frames:
    t: np.ndarray  # frame start times (s, relative to the clip)
    chroma: np.ndarray  # [n, 12], L2-normalised
    mfcc: np.ndarray  # [n, 13], standardised
    rms_db: np.ndarray  # [n] mix level
    vocal_db: np.ndarray  # [n] vocals level (-inf → -90)

    @property
    def n(self) -> int:
        return int(self.t.size)

    @property
    def step(self) -> float:
        return float(np.median(np.diff(self.t))) if self.n > 1 else 0.5


def _db(x: np.ndarray) -> np.ndarray:
    return np.asarray(20 * np.log10(np.maximum(x, 1e-9)))


def frame_features(
    mix: np.ndarray, vocals: np.ndarray | None, beats: Sequence[float] | None, cfg: AudioConfig
) -> Frames:
    """Beat-synchronous (when ≥ 16 beats) or fixed-frame chroma / MFCC / levels."""
    import librosa

    mix = np.asarray(mix, np.float32)
    chroma = librosa.feature.chroma_cqt(y=mix, sr=SR, hop_length=HOP)
    mfcc = librosa.feature.mfcc(y=mix, sr=SR, n_mfcc=13, hop_length=HOP)
    rms = librosa.feature.rms(y=mix, hop_length=HOP)[0]
    n = chroma.shape[1]
    vrms = (
        librosa.feature.rms(y=np.asarray(vocals, np.float32), hop_length=HOP)[0][:n]
        if vocals is not None and len(vocals)
        else np.zeros(n)
    )
    if vrms.size < n:
        vrms = np.pad(vrms, (0, n - vrms.size))
    ft = librosa.frames_to_time(np.arange(n), sr=SR, hop_length=HOP)
    dur = len(mix) / SR
    b = np.asarray([x for x in (beats or []) if 0 <= x < dur], np.float64)
    if b.size >= 16 and np.median(np.diff(b)) <= 1.0:
        edges = np.concatenate([[0.0], b, [dur]])
    else:
        edges = np.arange(0.0, dur + cfg.frame_s, cfg.frame_s)
    idx = np.searchsorted(ft, edges)
    rows = []
    for i in range(len(edges) - 1):
        a, z = idx[i], max(idx[i] + 1, idx[i + 1])
        if a >= n:
            break
        rows.append(
            (
                edges[i],
                chroma[:, a:z].mean(1),
                mfcc[:, a:z].mean(1),
                float(np.sqrt(np.mean(rms[a:z] ** 2))),
                float(np.sqrt(np.mean(vrms[a:z] ** 2))),
            )
        )
    t = np.asarray([r[0] for r in rows])
    ch = np.asarray([r[1] for r in rows])
    ch = ch / np.maximum(np.linalg.norm(ch, axis=1, keepdims=True), 1e-9)
    mf = np.asarray([r[2] for r in rows])
    mf = (mf - mf.mean(0)) / (mf.std(0) + 1e-6)
    return Frames(
        t,
        ch,
        mf,
        _db(np.asarray([r[3] for r in rows])),
        _db(np.asarray([r[4] for r in rows])),
    )


def ssm(f: Frames, w_chroma: float = 0.6) -> np.ndarray:
    """Self-similarity in [0, 1]: cosine of chroma (key/harmony) and of MFCC (timbre)."""
    c = f.chroma @ f.chroma.T
    m = f.mfcc / np.maximum(np.linalg.norm(f.mfcc, axis=1, keepdims=True), 1e-9)
    mm = (m @ m.T + 1) / 2
    return np.asarray(np.clip(w_chroma * c + (1 - w_chroma) * mm, 0, 1))


def novelty(s: np.ndarray, k: int) -> np.ndarray:
    """Foote checkerboard novelty with a Gaussian-tapered kernel of half-width k frames."""
    n = s.shape[0]
    k = max(2, min(k, n // 4 or 2))
    g = np.exp(-0.5 * (np.linspace(-1, 1, 2 * k) * 2) ** 2)
    ker = np.outer(g, g) * np.sign(
        np.outer(np.r_[-np.ones(k), np.ones(k)], np.r_[-np.ones(k), np.ones(k)])
    )
    pad = np.pad(s, k, mode="edge")
    out = np.zeros(n)
    for i in range(n):
        out[i] = float(np.sum(pad[i : i + 2 * k, i : i + 2 * k] * ker))
    out -= out.min()
    return np.asarray(out / (out.max() + 1e-9))


def boundaries(nov: np.ndarray, step: float, min_gap_s: float) -> list[int]:
    """Novelty peaks (local maxima above the median), at least min_gap_s apart, strongest first."""
    n = nov.size
    gap = max(1, round(min_gap_s / max(step, 1e-6)))
    cand = [i for i in range(1, n - 1) if nov[i] >= nov[i - 1] and nov[i] >= nov[i + 1]]
    thr = float(np.median(nov)) + 0.1
    cand = sorted((i for i in cand if nov[i] >= thr), key=lambda i: -nov[i])
    chosen: list[int] = []
    for i in cand:
        if i < gap or n - i < gap:
            continue
        if all(abs(i - j) >= gap for j in chosen):
            chosen.append(i)
    return sorted(chosen)


def cluster_sections(feats: np.ndarray, distance: float) -> list[int]:
    from scipy.cluster.hierarchy import fcluster, linkage

    if len(feats) < 2:
        return [0] * len(feats)
    z = linkage(feats, method="average", metric="cosine")
    lab = fcluster(z, t=distance, criterion="distance")
    # renumber in order of first appearance (A, B, C…)
    order: dict[int, int] = {}
    return [order.setdefault(int(x), len(order)) for x in lab]


def structure(
    f: Frames,
    cfg: AudioConfig,
    interruptions: Sequence[tuple[float, float]] = (),
) -> list[dict[str, Any]]:
    """Sections [{label, cluster, start, end, vocal, energy_db}] in clip time."""
    if f.n < 8:
        return []
    s = ssm(f)
    nov = novelty(s, round(cfg.novelty_kernel_s / 2 / f.step))
    cuts = boundaries(nov, f.step, cfg.min_section_s)
    end = float(f.t[-1] + f.step)
    edges = [0, *cuts, f.n]
    secs: list[dict[str, Any]] = []
    for a, b in itertools.pairwise(edges):
        feat = np.concatenate([f.chroma[a:b].mean(0), 0.5 * f.mfcc[a:b].mean(0) / 3])
        vocal = float(np.mean(f.vocal_db[a:b] > cfg.vocal_db))
        secs.append(
            {
                "start": float(f.t[a]),
                "end": float(f.t[b]) if b < f.n else end,
                "vocal": round(vocal, 3),
                "energy_db": round(float(np.mean(f.rms_db[a:b])), 2),
                "_feat": feat,
            }
        )
    labels = cluster_sections(np.asarray([x["_feat"] for x in secs]), cfg.cluster_distance)
    for x, c in zip(secs, labels, strict=True):
        x["cluster"] = chr(ord("A") + c % 26)
        x.pop("_feat")
    _label(secs)
    for ia, ib in interruptions:  # dialogue holes in the song
        for x in secs:
            ov = min(ib, x["end"]) - max(ia, x["start"])
            if ov > 0.6 * (x["end"] - x["start"]):
                x["label"] = "interruption"
    for x in secs:
        x["start"], x["end"] = round(x["start"], 2), round(x["end"], 2)
    return secs


def _label(secs: list[dict[str, Any]]) -> None:
    vocal = [x["vocal"] >= 0.3 for x in secs]
    by: dict[str, list[int]] = {}
    for i, x in enumerate(secs):
        if vocal[i]:
            by.setdefault(x["cluster"], []).append(i)
    chorus = None
    best = -1e9
    for c, idx in by.items():
        if len(idx) < 2:
            continue
        e = float(np.mean([secs[i]["energy_db"] for i in idx]))
        score = len(idx) * 3 + e  # repeats first, then loudness (dB)
        if score > best:
            best, chorus = score, c
    first_chorus = min(by[chorus]) if chorus else None
    for i, x in enumerate(secs):
        if not vocal[i]:
            x["label"] = "intro" if i == 0 else "outro" if i == len(secs) - 1 else "interlude"
        elif x["cluster"] == chorus:
            x["label"] = "chorus"
        elif (
            first_chorus is not None
            and i > first_chorus
            and len(by.get(x["cluster"], [])) == 1
            and i < len(secs) - 1
        ):
            x["label"] = "bridge"
        else:
            x["label"] = "verse"


# --------------------------------------------------------------------------------------------
# hook
# --------------------------------------------------------------------------------------------
def hook(
    f: Frames, cfg: AudioConfig, sections: Sequence[dict[str, Any]] = ()
) -> dict[str, Any] | None:
    """The most-recurring vocal window (see module doc). Times are clip-relative."""
    L = max(2, round(cfg.hook_s / f.step))
    if f.n < 3 * L:
        return None
    c = ssm(f)
    n = f.n - L
    # mean similarity along each diagonal window: D[i, j] = mean_k c[i+k, j+k]
    cs = np.zeros((n + 1, n + 1))
    for k in range(L):
        cs += c[k : k + n + 1, k : k + n + 1]
    cs /= L
    vocal = np.convolve((f.vocal_db > cfg.vocal_db).astype(float), np.ones(L) / L, "valid")[: n + 1]
    lvl = np.convolve(f.rms_db, np.ones(L) / L, "valid")[: n + 1]
    lift = (lvl - np.median(f.rms_db)) / 6.0
    best: dict[str, Any] | None = None
    for i in range(n + 1):
        if vocal[i] < 0.5:
            continue
        row = cs[i]
        far = np.abs(np.arange(n + 1) - i) >= L
        mu, sd = float(row[far].mean()), float(row[far].std())
        thr = max(cfg.hook_sim, mu + cfg.hook_z * sd)  # a repeat must stand out in its row
        occ = [i]
        sims = []
        for j in np.argsort(-row):
            if row[j] < thr:
                break
            if all(abs(int(j) - o) >= L for o in occ):
                occ.append(int(j))
                sims.append(float(row[j]))
        reps = len(occ)
        if reps < 2:
            continue
        sim = float(np.mean(sims))
        strength = (
            0.5 * _ramp(reps, 1, 5)
            + 0.3 * _ramp(sim, cfg.hook_sim, 1.0)
            + 0.2 * _ramp(float(lift[i]), -0.5, 1.0)
        )
        score = strength * (0.6 + 0.4 * float(vocal[i]))
        if best is None or score > best["_score"]:
            best = {
                "_score": score,
                "occ": sorted(occ),
                "reps": reps,
                "sim": sim,
                "strength": strength,
                "i": i,
            }
    if best is None:
        return None
    starts = [float(f.t[o]) for o in best["occ"]]
    first = starts[0]
    in_chorus = any(
        s.get("label") == "chorus" and s["start"] - 1 <= first < s["end"] for s in sections
    )
    return {
        "start": round(first, 2),
        "end": round(first + cfg.hook_s, 2),
        "occurrences": [round(x, 2) for x in starts],
        "repetitions": int(best["reps"]),
        "similarity": round(best["sim"], 3),
        "strength": round(float(best["strength"]), 3),
        "in_chorus": in_chorus,
    }


# --------------------------------------------------------------------------------------------
# melody
# --------------------------------------------------------------------------------------------
def vocal_pitch(
    vocals: np.ndarray, sr: int = 16000, min_prob: float = 0.0, floor_db: float = 0.0
) -> tuple[np.ndarray, np.ndarray]:
    """(times, f0 Hz with NaN when unvoiced) from pYIN on the vocals stem.

    `min_prob`: readings the tracker is less sure of are dropped. `floor_db`: so are sounds this
    far under the voice (what separation leaves of the instruments); 0 = keep all."""
    import librosa

    y = np.asarray(vocals, np.float32)
    if y.size < sr:
        return np.zeros(0), np.zeros(0)
    f0, voiced, prob = librosa.pyin(
        y, fmin=80, fmax=1000, sr=sr, frame_length=1024, hop_length=320, fill_na=np.nan
    )
    t = librosa.frames_to_time(np.arange(f0.size), sr=sr, hop_length=320)
    ok = voiced & np.isfinite(f0)
    if floor_db > 0 and ok.any():
        rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=320)[0][: f0.size]
        db = 20 * np.log10(rms + 1e-6)
        ok = ok & (db > np.percentile(db[ok], 90) - floor_db)
    if min_prob > 0:
        ok = ok & (prob > min_prob)
    return t, np.where(ok, f0, np.nan)


def notes(t: np.ndarray, f0: np.ndarray, min_note_s: float = 0.1) -> list[tuple[float, float]]:
    """(pitch in MIDI semitones, seconds held) of note-like runs, octave slips put right."""
    import librosa

    ok = np.isfinite(f0)
    if ok.sum() < 10:
        return []
    m = np.full(f0.shape, np.nan)
    m[ok] = librosa.hz_to_midi(f0[ok])
    out: list[tuple[float, float]] = []
    step = float(np.median(np.diff(t))) if t.size > 1 else 0.02
    run: list[float] = []
    for v in [*m, np.nan]:
        if np.isfinite(v) and (not run or abs(v - np.median(run)) < 0.7):
            run.append(float(v))
            continue
        if len(run) * step >= min_note_s:
            out.append((round(float(np.median(run))), len(run) * step))
        run = [float(v)] if np.isfinite(v) else []
    # merge repeated identical consecutive notes (held across a vibrato break)
    merged: list[tuple[float, float]] = []
    for x, d in fix_octaves(out):
        if merged and merged[-1][0] == x:
            merged[-1] = (x, merged[-1][1] + d)
        else:
            merged.append((x, d))
    return merged


def fix_octaves(seq: Sequence[tuple[float, float]], around: int = 8) -> list[tuple[float, float]]:
    """Trackers slip by exactly one or two octaves. A note more than 9 semitones from the median of
    its neighbours moves by octaves when that brings it clearly closer."""
    p = [x for x, _ in seq]
    out = []
    for i, (x, d) in enumerate(seq):
        mid = float(np.median(p[max(0, i - around) : i + around + 1]))
        best = min((x + s for s in (-24, -12, 0, 12, 24)), key=lambda y: abs(y - mid))
        far = abs(x - mid)
        out.append((best if far > 9 and abs(best - mid) < far - 6 else x, d))
    return out


def sung_range(seq: Sequence[tuple[float, float]]) -> float:
    """Semitones between the 5th and 95th percentile of singing time: a blip is no high note."""
    a = np.asarray(sorted(seq), np.float64)
    c = np.cumsum(a[:, 1]) / a[:, 1].sum()
    return float(a[np.searchsorted(c, 0.95), 0] - a[np.searchsorted(c, 0.05), 0])


def melodic_memorability(note_seq: Sequence[tuple[float, float]]) -> dict[str, Any]:
    if len(note_seq) < 8:
        return {"value": None, "rationale": f"only {len(note_seq)} sung notes found"}
    nt = np.asarray([x for x, _ in note_seq], np.float64)
    iv = np.diff(nt)
    stepwise = float(np.mean(np.abs(iv) <= 2))
    rng = sung_range(note_seq)
    range_fit = 1.0 if 7 <= rng <= 14 else max(0.0, 1 - min(abs(rng - 7), abs(rng - 14)) / 7)
    grams = [tuple(iv[i : i + 3]) for i in range(len(iv) - 2)]
    rep = 1 - len(set(grams)) / max(1, len(grams))
    motif = _ramp(rep, 0.05, 0.5)
    value = 0.35 * stepwise + 0.25 * range_fit + 0.4 * motif
    return {
        "value": round(value, 3),
        "inputs": {
            "notes": len(nt),
            "stepwise": round(stepwise, 3),
            "range_semitones": round(rng, 1),
            "range_fit": round(range_fit, 3),
            "motif_repetition": round(rep, 3),
        },
        "rationale": (
            f"{len(nt)} notes: {stepwise:.0%} stepwise, range {rng:.0f} semitones, "
            f"{rep:.0%} of 3-interval motifs repeat"
        ),
    }


# --------------------------------------------------------------------------------------------
# fallback descriptors (no Essentia)
# --------------------------------------------------------------------------------------------
_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
KEYS = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


def krumhansl_key(chroma_mean: np.ndarray) -> dict[str, Any]:
    best = ("C", "major", -2.0)
    for k in range(12):
        for prof, scale in ((_MAJOR, "major"), (_MINOR, "minor")):
            r = float(np.corrcoef(chroma_mean, np.roll(prof, k))[0, 1])
            if r > best[2]:
                best = (KEYS[k], scale, r)
    return {"key": best[0], "scale": best[1], "strength": round(max(0.0, best[2]), 3)}


def fallback_descriptors(mix: np.ndarray, offset: float) -> dict[str, Any]:
    import librosa

    y = np.asarray(mix, np.float32)
    tempo, beats = librosa.beat.beat_track(y=y, sr=SR, hop_length=HOP, units="time")
    bpm = float(np.atleast_1d(tempo)[0])
    onset = librosa.onset.onset_strength(y=y, sr=SR, hop_length=HOP)
    ac = librosa.autocorrelate(onset - onset.mean())
    ac = ac / (ac[0] + 1e-9)
    lag = round(60.0 / max(bpm, 1e-6) * SR / HOP)
    beat_strength = float(ac[lag]) if 0 < lag < ac.size else 0.0
    chroma = librosa.feature.chroma_cqt(y=y, sr=SR, hop_length=HOP).mean(1)
    rms_db = float(20 * np.log10(np.sqrt(np.mean(y**2)) + 1e-9))
    onsets = librosa.onset.onset_detect(onset_envelope=onset, sr=SR, hop_length=HOP)
    rate = len(onsets) / max(len(y) / SR, 1e-6)
    tempo_fit = 1.0 if 90 <= bpm <= 140 else max(0.0, 1 - min(abs(bpm - 90), abs(bpm - 140)) / 50)
    return {
        "key": krumhansl_key(chroma),
        "rhythm": {
            "bpm": round(bpm, 2),
            "confidence": round(beat_strength, 3),
            "beats": [round(float(b) + offset, 3) for b in beats],
        },
        "danceability_est": round(
            float(np.clip(0.7 * _ramp(beat_strength, 0.05, 0.5) + 0.3 * tempo_fit, 0, 1)), 3
        ),
        "energy_est": round(0.6 * _ramp(rms_db, -35, -12) + 0.4 * _ramp(rate, 1, 6), 3),
    }


# --------------------------------------------------------------------------------------------
# summary of the descriptors
# --------------------------------------------------------------------------------------------
def summarise(ess: dict[str, Any] | None, fb: dict[str, Any] | None) -> dict[str, Any]:
    """The headline numbers (0..1 unless noted) from Essentia, else the fallback."""
    if ess and "error" not in ess:
        moods = {
            "happy": ess["mood_happy"]["happy"],
            "sad": ess["mood_sad"]["sad"],
            "aggressive": ess["mood_aggressive"]["aggressive"],
            "relaxed": ess["mood_relaxed"]["relaxed"],
            "party": ess["mood_party"]["party"],
        }
        emo = ess.get("emomusic") or {}
        arousal = _ramp(float(emo.get("arousal", 5)), 2.5, 7.5)
        val_emo = _ramp(float(emo.get("valence", 5)), 2.5, 7.5)
        valence = 0.6 * val_emo + 0.4 * (0.5 + 0.5 * (moods["happy"] - moods["sad"]))
        energy = 0.6 * arousal + 0.25 * moods["party"] + 0.15 * moods["aggressive"]
        g = ess.get("gender") or {}
        return {
            "backend": "essentia",
            "tempo_bpm": ess["rhythm"]["bpm"],
            "tempo_confidence": ess["rhythm"]["confidence"],
            "key": ess["key"]["key"],
            "mode": ess["key"]["scale"],
            "key_strength": ess["key"]["strength"],
            "energy": round(energy, 3),
            "danceability": round(float(ess["danceability"]["danceable"]), 3),
            "danceability_dfa": ess.get("dfa_danceability"),
            "valence": round(valence, 3),
            "arousal": round(arousal, 3),
            "moods": {k: round(float(v), 3) for k, v in moods.items()},
            "mood_tags": [[k, v] for k, v in ess.get("mtg_jamendo_moodtheme", [])[:5]],
            "genres": [[k, v] for k, v in ess.get("genre_discogs400", [])[:5]],
            "instruments": [[k, v] for k, v in ess.get("mtg_jamendo_instrument", [])[:6]],
            "voice_share": round(float(ess["voice_instrumental"]["voice"]), 3),
            "vocal_gender": {k: round(float(v), 3) for k, v in g.items()} or None,
        }
    fb = fb or {}
    r = fb.get("rhythm") or {}
    k = fb.get("key") or {}
    return {
        "backend": "librosa",
        "tempo_bpm": r.get("bpm"),
        "tempo_confidence": r.get("confidence"),
        "key": k.get("key"),
        "mode": k.get("scale"),
        "key_strength": k.get("strength"),
        "energy": fb.get("energy_est"),
        "danceability": fb.get("danceability_est"),
        "valence": None,
        "arousal": None,
        "moods": {},
        "mood_tags": [],
        "genres": [],
        "instruments": [],
        "voice_share": None,
        "vocal_gender": None,
    }


def clarity(vocal_db: np.ndarray, music_db: np.ndarray, floor_db: float) -> float | None:
    """Vocals level minus music level (dB) where the voice is active."""
    n = min(vocal_db.size, music_db.size)
    v, m = vocal_db[:n], music_db[:n]
    sel = v > floor_db
    if sel.sum() < 4:
        return None
    return round(float(np.median(v[sel] - m[sel])), 2)


def similarity(
    emb: np.ndarray,
    library: Sequence[dict[str, Any]],
    top_k: int = 5,
) -> dict[str, Any]:
    """Nearest library songs (other films) by cosine; hit similarity = best cosine to a song of a
    film labelled `hit`; originality = 1 - the best cosine overall."""
    if not library:
        return {"nearest": [], "hit_similarity": None, "originality": None, "library": 0}
    sims = [(float(np.dot(emb, x["emb"])), x) for x in library]
    sims.sort(key=lambda p: -p[0])
    hits = [s for s, x in sims if x.get("label") == "hit"]
    return {
        "nearest": [
            {
                "movie_id": x["movie_id"],
                "movie": x.get("movie"),
                "idx": x["idx"],
                "title": x.get("title"),
                "label": x.get("label"),
                "similarity": round(s, 3),
            }
            for s, x in sims[:top_k]
        ],
        "hit_similarity": round(max(hits), 3) if hits else None,
        "originality": round(1 - sims[0][0], 3),
        "library": len(library),
    }
