"""Song detection (P15 `songs_detect`): full songs from per-second evidence.

1. **Evidence** on a 1 s grid: the singing / music / speech posteriors of P06's audio classes,
   lyric lines (P07 `kind = lyrics`), the scene the second is in (P13 types `song` /
   `item_number`, the `song` key segments) and P06's song regions.
2. **Seeds**: smoothed song-likeness `max(singing, lyric·w) + scene·music·w` over `seed_on`,
   at least `seed_min_s` long.
3. **Merge** neighbouring seeds into one song when the gap is short, or instrumental (music
   in the gap), or a dialogue interruption no longer than `interrupt_max_s` whose two sides
   sound like the same song (chroma profile cosine ≥ `same_song_chroma`). Interruptions are
   kept, so a song interrupted by dialogue is one song with a hole in it.
4. **Extent**: the start is pulled back over the instrumental intro (music before the first
   sung line) and the end pushed over the outro, each bounded and never across a scene
   boundary (P05: the score under the next scene is not the song's outro) nor past the
   nearest strong change in the music (novelty of the music stem's mel + chroma
   self-similarity, peak ≥ `edge_novelty_min` of the window's strongest, searched outward from
   the first / last sung second): a background song laid over a longer score cue ends where
   its music does. Then snapped to a shot cut within `snap_s` (songs start and end on cuts).
5. **Vocal check**: when the vocals stem is known, a song needs `min_vocal_s` seconds where the
   vocals stem is above `vocal_on_db` and `vocal_margin_db` over the dialogue stem (P06 puts
   speech in both stems alike, singing in the vocals stem only), or lyric lines: the
   singing classifier alone also fires on instrumental score with a lead melody.
6. Songs shorter than `min_song_s` are dropped; those under `full_song_s` are `bit` songs
   (a snippet or reprise). Dropped candidates are returned with the reason.

Every song keeps its evidence and a rationale. Presentation (performance vs background) is a
first guess from dance (pose) and faces; the LLM (song_lyrics) gets the last word.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

Span = tuple[float, float]


@dataclass(frozen=True)
class DetectConfig:
    smooth_s: float = 5.0
    seed_on: float = 0.35
    seed_min_s: float = 6.0
    lyric_weight: float = 0.8
    scene_weight: float = 0.3
    merge_gap_s: float = 8.0
    instrumental_gap_s: float = 30.0
    instrumental_share: float = 0.55
    interrupt_max_s: float = 60.0
    same_song_chroma: float = 0.85
    chroma_window_s: float = 20.0
    extend_on: float = 0.5
    intro_max_s: float = 40.0
    outro_max_s: float = 30.0
    snap_s: float = 2.0
    min_song_s: float = 25.0
    full_song_s: float = 60.0
    speech_veto: float = 0.5
    min_vocal_s: float = 8.0
    seed_vocal_share: float = 0.2
    edge_novelty_min: float = 0.5
    edge_inside_s: float = 1.0


@dataclass
class Evidence:
    """Per-second arrays (index = floor(t)). `vocal` (0/1: the vocals stem is sounding and
    louder than the dialogue stem) is None when there are no stems."""

    singing: np.ndarray
    music: np.ndarray
    speech: np.ndarray
    lyric: np.ndarray
    scene_song: np.ndarray
    vocal: np.ndarray | None = None

    @property
    def n(self) -> int:
        return int(self.singing.size)


@dataclass
class SongCandidate:
    start_s: float
    end_s: float
    parts: list[Span]
    interruptions: list[dict[str, Any]] = field(default_factory=list)
    evidence: dict[str, float] = field(default_factory=dict)
    kind: str = "song"
    confidence: float = 0.0
    extended: dict[str, float] = field(default_factory=dict)
    snapped: dict[str, float] = field(default_factory=dict)
    rationale: str = ""

    @property
    def duration(self) -> float:
        return self.end_s - self.start_s

    @property
    def sung_s(self) -> float:
        return sum(b - a for a, b in self.parts)


# --------------------------------------------------------------------------------------------
# evidence
# --------------------------------------------------------------------------------------------
def vocal_presence(
    vocals_db: np.ndarray, dialogue_db: np.ndarray, on_db: float, margin_db: float
) -> np.ndarray:
    """1 where the vocals stem (per-second level, dBFS) is at or above `on_db` and at least
    `margin_db` louder than the dialogue stem; 0 elsewhere. (P06 routes speech to both stems
    alike, singing to the vocals stem only, so speech never passes the margin.)"""
    n = min(vocals_db.size, dialogue_db.size)
    v, d = vocals_db[:n], dialogue_db[:n]
    return ((v >= on_db) & (v >= d + margin_db)).astype(np.float64)


def stem_levels(path: Any, n: int) -> np.ndarray:
    """Per-second RMS level (dBFS, mono mix) of an audio file, streamed; -120 past its end."""
    import soundfile as sf

    out = np.full(n, -120.0)
    with sf.SoundFile(str(path)) as f:
        sr = f.samplerate
        for i in range(n):
            x = f.read(sr, dtype="float32", always_2d=True)
            if len(x) == 0:
                break
            out[i] = 20 * np.log10(float(np.sqrt(np.mean(x.mean(axis=1) ** 2))) + 1e-6)
    return out


def per_second(t: np.ndarray, x: np.ndarray, n: int) -> np.ndarray:
    """Mean of a series in each 1 s bin [k, k+1); NaN-safe; empty bins are 0."""
    out = np.zeros(n, np.float64)
    if t.size == 0:
        return out
    k = np.clip(np.floor(t).astype(int), 0, n - 1)
    ok = np.isfinite(x)
    s = np.bincount(k[ok], weights=x[ok], minlength=n)[:n]
    c = np.bincount(k[ok], minlength=n)[:n]
    out[c > 0] = s[c > 0] / c[c > 0]
    return out


def span_mask(spans: Sequence[Span], n: int) -> np.ndarray:
    """Share of each 1 s bin covered by the spans (0..1)."""
    m = np.zeros(n, np.float64)
    for a, b in spans:
        a, b = max(0.0, float(a)), min(float(n), float(b))
        if b <= a:
            continue
        i0, i1 = int(np.floor(a)), int(np.ceil(b))
        for i in range(i0, min(i1, n)):
            m[i] += max(0.0, min(b, i + 1) - max(a, i))
    return np.clip(m, 0.0, 1.0)


def smooth(x: np.ndarray, width_s: float) -> np.ndarray:
    w = max(1, round(width_s))
    if w <= 1 or x.size == 0:
        return x.astype(np.float64)
    k = np.ones(w) / w
    pad = w // 2
    xp = np.pad(x.astype(np.float64), (pad, w - 1 - pad), mode="edge")
    return np.convolve(xp, k, mode="valid")


def songness(ev: Evidence, cfg: DetectConfig) -> np.ndarray:
    base = np.maximum(ev.singing, cfg.lyric_weight * ev.lyric)
    s = base + cfg.scene_weight * ev.scene_song * np.clip(ev.music + ev.singing, 0, 1)
    return np.asarray(np.clip(smooth(s, cfg.smooth_s), 0.0, 1.0))


def runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """[(start, end)) index runs where mask is true."""
    if mask.size == 0:
        return []
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    return list(zip(starts.tolist(), ends.tolist(), strict=True))


def seeds(ev: Evidence, cfg: DetectConfig) -> list[Span]:
    """Runs of song-likeness. With the vocals stem known, a seed also needs vocals (or lyric
    lines) in `seed_vocal_share` of its seconds."""
    s = songness(ev, cfg)
    out = [(float(a), float(b)) for a, b in runs(s >= cfg.seed_on) if b - a >= cfg.seed_min_s]
    if ev.vocal is None:
        return out
    voc = np.maximum(ev.vocal, ev.lyric)
    return [(a, b) for a, b in out if float(voc[int(a) : int(b)].mean()) >= cfg.seed_vocal_share]


# --------------------------------------------------------------------------------------------
# merging
# --------------------------------------------------------------------------------------------
def gap_kind(ev: Evidence, a: float, b: float, cfg: DetectConfig) -> tuple[str, dict[str, float]]:
    i0, i1 = int(a), max(int(a) + 1, int(np.ceil(b)))
    sl = slice(i0, min(i1, ev.n))
    music = float(np.mean(np.clip(ev.music[sl] + ev.singing[sl], 0, 1))) if i1 > i0 else 0.0
    speech = float(np.mean(ev.speech[sl])) if i1 > i0 else 0.0
    stats = {"music": round(music, 3), "speech": round(speech, 3)}
    if speech >= cfg.speech_veto * 0.6 and speech > music:
        return "dialogue", stats
    if music >= cfg.instrumental_share:
        return "instrumental", stats
    return "other", stats


def merge_seeds(
    seeds_: Sequence[Span],
    ev: Evidence,
    cfg: DetectConfig,
    same_song: Any = None,
) -> list[SongCandidate]:
    """Join seeds into songs. `same_song(left: Span, right: Span) -> float | None` returns the
    similarity of the music either side of an interruption (None when it cannot tell)."""
    out: list[SongCandidate] = []
    for a, b in seeds_:
        if not out:
            out.append(SongCandidate(a, b, [(a, b)]))
            continue
        cur = out[-1]
        gap = a - cur.end_s
        kind, stats = gap_kind(ev, cur.end_s, a, cfg)
        join, why, sim = False, "", None
        if gap <= cfg.merge_gap_s:
            join, why = True, f"gap {gap:.0f} s"
        elif gap <= cfg.instrumental_gap_s and kind == "instrumental":
            join, why = True, f"instrumental break {gap:.0f} s"
        elif gap <= cfg.interrupt_max_s and same_song is not None:
            w = cfg.chroma_window_s
            sim = same_song((max(cur.start_s, cur.end_s - w), cur.end_s), (a, min(b, a + w)))
            if sim is not None and sim >= cfg.same_song_chroma:
                join, why = True, f"{kind} interruption {gap:.0f} s, same song (chroma {sim:.2f})"
        if join:
            if gap > cfg.merge_gap_s:
                cur.interruptions.append(
                    {
                        "start_s": round(cur.end_s, 2),
                        "end_s": round(a, 2),
                        "kind": kind,
                        **stats,
                        **({"chroma_sim": round(sim, 3)} if sim is not None else {}),
                        "why": why,
                    }
                )
            cur.end_s = b
            cur.parts.append((a, b))
        else:
            out.append(SongCandidate(a, b, [(a, b)]))
    return out


# --------------------------------------------------------------------------------------------
# extent
# --------------------------------------------------------------------------------------------
def extend(
    c: SongCandidate,
    ev: Evidence,
    cfg: DetectConfig,
    lo: float = 0.0,
    hi: float | None = None,
) -> None:
    """Pull the start back over an instrumental intro and the end over the outro: seconds with
    smoothed music ≥ `extend_on` and speech below the veto, up to intro/outro_max_s."""
    hi = float(ev.n) if hi is None else hi
    mus = smooth(np.clip(ev.music + ev.singing, 0, 1), 3.0)
    sp = smooth(ev.speech, 3.0)

    def musical(i: int) -> bool:
        return 0 <= i < ev.n and mus[i] >= cfg.extend_on and sp[i] < cfg.speech_veto

    i = int(np.floor(c.start_s)) - 1
    steps = 0
    while steps < cfg.intro_max_s and i >= lo and musical(i):
        i -= 1
        steps += 1
    new_start = max(lo, float(i + 1))
    j = int(np.ceil(c.end_s))
    steps = 0
    while steps < cfg.outro_max_s and j < hi and musical(j):
        j += 1
        steps += 1
    new_end = min(hi, float(j))
    if c.start_s - new_start >= 1:
        c.extended["intro_s"] = round(c.start_s - new_start, 1)
    if new_end - c.end_s >= 1:
        c.extended["outro_s"] = round(new_end - c.end_s, 1)
    c.start_s, c.end_s = min(c.start_s, new_start), max(c.end_s, new_end)


def music_novelty(feats: np.ndarray, hop_s: float, kernel_s: float) -> np.ndarray:
    """Foote novelty of a feature sequence [d, n] (columns L2-normalised inside): a Hann-tapered
    checkerboard kernel of ±`kernel_s` slid along the cosine self-similarity diagonal; ≥ 0,
    scaled so the strongest change is 1."""
    f = feats / (np.linalg.norm(feats, axis=0, keepdims=True) + 1e-9)
    s = f.T @ f
    n, k = s.shape[0], max(1, round(kernel_s / hop_s))
    sign = np.r_[-np.ones(k), np.ones(k)]
    ker = np.outer(sign, sign) * np.outer(np.hanning(2 * k), np.hanning(2 * k))
    pad = np.pad(s, k, mode="edge")
    out = np.array([float(np.sum(pad[i : i + 2 * k, i : i + 2 * k] * ker)) for i in range(n)])
    out = np.maximum(out, 0.0)
    return np.asarray(out / (out.max() + 1e-9))


def nearest_change(
    t: np.ndarray, nov: np.ndarray, edge: float, direction: int, min_peak: float, inside_s: float
) -> float | None:
    """The local novelty peak ≥ `min_peak` nearest to `edge` going outward (direction -1:
    earlier, an intro; +1: later, an outro), allowing `inside_s` inside the edge."""
    pk = [
        i
        for i in range(1, nov.size - 1)
        if nov[i] >= min_peak and nov[i] >= nov[i - 1] and nov[i] >= nov[i + 1]
    ]
    if direction < 0:
        cand = [float(t[i]) for i in pk if t[i] <= edge + inside_s]
        return max(cand) if cand else None
    cand = [float(t[i]) for i in pk if t[i] >= edge - inside_s]
    return min(cand) if cand else None


def snap(t: float, cuts: np.ndarray, within: float) -> float | None:
    if cuts.size == 0:
        return None
    k = int(np.argmin(np.abs(cuts - t)))
    return float(cuts[k]) if abs(cuts[k] - t) <= within else None


def snap_to_cuts(c: SongCandidate, cuts: np.ndarray, cfg: DetectConfig) -> None:
    for end in ("start_s", "end_s"):
        t = getattr(c, end)
        s = snap(t, cuts, cfg.snap_s)
        if s is not None and abs(s - t) > 1e-3:
            c.snapped[end] = round(s - t, 2)
            setattr(c, end, s)


# --------------------------------------------------------------------------------------------
# the whole thing
# --------------------------------------------------------------------------------------------
def describe(c: SongCandidate) -> str:
    e = c.evidence
    bits = [
        f"{len(c.parts)} sung part(s), {c.sung_s:.0f} of {c.duration:.0f} s",
        f"singing {e.get('singing', 0):.0%}, lyrics {e.get('lyric', 0):.0%}, "
        f"music {e.get('music', 0):.0%}",
    ]
    if e.get("scene_song"):
        bits.append(f"scene typed song {e['scene_song']:.2f}")
    if c.extended:
        bits.append(
            "extended over "
            + " and ".join(f"{k.split('_')[0]} {v:.0f} s" for k, v in c.extended.items())
        )
    if c.interruptions:
        bits.append(
            f"{len(c.interruptions)} interruption(s): "
            + "; ".join(str(x["why"]) for x in c.interruptions)
        )
    if c.kind == "bit":
        bits.append("short: a bit song / snippet")
    return "; ".join(bits)


def detect(
    ev: Evidence,
    cfg: DetectConfig,
    *,
    cuts: np.ndarray | None = None,
    same_song: Any = None,
    hard_bounds: Sequence[Span] = (),
    scene_bounds: Sequence[float] = (),
    dropped: list[dict[str, Any]] | None = None,
    music_change: Any = None,
) -> list[SongCandidate]:
    """Songs from evidence. `hard_bounds` are spans a song may not extend across (e.g. the
    start of the end credits); `scene_bounds` are scene start times an intro / outro may not
    extend across (the song's sung part itself may span scenes: montages). Candidates that
    fail a check are appended to `dropped` with the reason. `music_change(edge, direction,
    window_s)` → the nearest strong music change outward from a sung edge (or None)."""
    cands = merge_seeds(seeds(ev, cfg), ev, cfg, same_song)
    cuts = np.asarray(cuts if cuts is not None else [], np.float64)
    sb = np.sort(np.asarray(scene_bounds, np.float64))
    out: list[SongCandidate] = []
    for k, c in enumerate(cands):
        lo = out[-1].end_s if out else 0.0
        hi = cands[k + 1].start_s if k + 1 < len(cands) else float(ev.n)
        for a, _b in hard_bounds:
            if c.start_s >= a > lo:
                lo = a
            if c.end_s <= a < hi:
                hi = a
        before, after = sb[sb <= c.start_s], sb[sb >= c.end_s]
        if before.size:
            lo = max(lo, float(before[-1]))
        if after.size:
            hi = min(hi, float(after[0]))
        a_stop: float | None = None
        b_stop: float | None = None
        if music_change is not None:
            a_stop = music_change(c.start_s, -1, cfg.intro_max_s)
            b_stop = music_change(c.end_s, +1, cfg.outro_max_s)
            if a_stop is not None:
                lo = max(lo, min(a_stop, c.start_s))
                c.extended["intro_stop_s"] = round(a_stop, 1)
            if b_stop is not None:
                hi = min(hi, max(b_stop, c.end_s))
                c.extended["outro_stop_s"] = round(b_stop, 1)
        extend(c, ev, cfg, lo, hi)
        if a_stop is not None or b_stop is not None:  # a change may sit just inside the edge
            if a_stop is not None and c.start_s < a_stop <= c.start_s + cfg.edge_inside_s:
                c.start_s = a_stop
            if b_stop is not None and c.end_s - cfg.edge_inside_s <= b_stop < c.end_s:
                c.end_s = b_stop
        snap_to_cuts(c, cuts, cfg)
        span = f"{c.start_s:.1f}-{c.end_s:.1f}"
        if c.duration < cfg.min_song_s:
            if dropped is not None:
                dropped.append({"span": span, "reason": f"shorter than {cfg.min_song_s:.0f} s"})
            continue
        sl = slice(int(c.start_s), min(ev.n, int(np.ceil(c.end_s))))
        vocal_s = None
        if ev.vocal is not None:
            vocal_s = float(np.maximum(ev.vocal[sl], ev.lyric[sl]).sum())
            if vocal_s < cfg.min_vocal_s:
                if dropped is not None:
                    dropped.append(
                        {
                            "span": span,
                            "reason": f"vocals stem sounds for {vocal_s:.0f} s only "
                            f"(< {cfg.min_vocal_s:.0f} s): instrumental score, not a song",
                        }
                    )
                continue
        sl = slice(int(c.start_s), min(ev.n, int(np.ceil(c.end_s))))
        c.evidence = {
            "singing": round(float(ev.singing[sl].mean()), 3),
            "lyric": round(float(ev.lyric[sl].mean()), 3),
            "music": round(float(np.clip(ev.music[sl] + ev.singing[sl], 0, 1).mean()), 3),
            "speech": round(float(ev.speech[sl].mean()), 3),
            "scene_song": round(float(ev.scene_song[sl].max()), 3),
            "sung_s": round(c.sung_s, 1),
            **({} if vocal_s is None else {"vocal_stem_s": round(vocal_s, 1)}),
        }
        c.kind = "song" if c.duration >= cfg.full_song_s else "bit"
        strength = max(c.evidence["singing"], cfg.lyric_weight * c.evidence["lyric"])
        length = min(1.0, c.duration / cfg.full_song_s)
        c.confidence = round(
            float(
                np.clip(0.4 + 0.6 * strength, 0, 1) * (0.6 + 0.4 * length)
                + 0.1 * c.evidence["scene_song"]
            ),
            3,
        )
        c.confidence = min(1.0, c.confidence)
        c.rationale = describe(c)
        out.append(c)
    return out


# --------------------------------------------------------------------------------------------
# chroma similarity across an interruption
# --------------------------------------------------------------------------------------------
def chroma_profile(x: np.ndarray, sr: int) -> np.ndarray | None:
    """12-bin key profile (mean chroma, L2-normalised) of a clip; None for near-silence."""
    import librosa

    if x.size < sr or float(np.sqrt(np.mean(x**2))) < 1e-4:
        return None
    c = librosa.feature.chroma_stft(y=x.astype(np.float32), sr=sr, n_fft=4096, hop_length=2048)
    p = c.mean(axis=1)
    n = float(np.linalg.norm(p))
    return p / n if n > 0 else None


def profile_similarity(p: np.ndarray | None, q: np.ndarray | None) -> float | None:
    if p is None or q is None:
        return None
    return float(np.dot(p, q))


# --------------------------------------------------------------------------------------------
# credits → song metadata hints
# --------------------------------------------------------------------------------------------
def credit_hints(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """From credit rows ({role, name, song, sources}) → composer(s), and per credited song title
    its singers / lyricists, plus every singer and lyricist named anywhere."""
    composers: list[str] = []
    songs: dict[str, dict[str, list[str]]] = {}
    singers: list[str] = []
    lyricists: list[str] = []
    for r in rows:
        role, name = r.get("role"), r.get("name")
        if not name:
            continue
        if role in ("music_director", "composer") and name not in composers:
            composers.append(name)
        if role == "singer" and name not in singers:
            singers.append(name)
        if role == "lyricist" and name not in lyricists:
            lyricists.append(name)
        title = (r.get("song") or "").strip()
        if title and role in ("singer", "lyricist"):
            d = songs.setdefault(title, {"singers": [], "lyricists": []})
            key = "singers" if role == "singer" else "lyricists"
            if name not in d[key]:
                d[key].append(name)
    return {"composers": composers, "songs": songs, "singers": singers, "lyricists": lyricists}


def provisional_type(scene_types: dict[str, float], tax: Any, presentation: str) -> str:
    """The best song type the containing scenes suggest (P13 types), else background/other."""
    best, best_c = None, 0.0
    for st, conf in scene_types.items():
        t = tax.type_for_scene(st)
        if t and conf > best_c:
            best, best_c = t, conf
    if best:
        return str(best)
    return "background" if presentation == "background" else "other"


def presentation_guess(dance: float | None, faces: float | None, cfg: Any) -> tuple[str, str]:
    """performance | background | mixed from the share of song time with dancing (pose energy)
    and with a clear face on screen."""
    d = dance if dance is not None else 0.0
    f = faces if faces is not None else 0.0
    if d >= cfg.dance_share:
        return "performance", f"dancing {d:.0%} of the song"
    if d < cfg.dance_share / 3 and f < cfg.face_share:
        return "background", f"little dancing ({d:.0%}) and faces {f:.0%}"
    return "mixed", f"dancing {d:.0%}, faces {f:.0%}"
