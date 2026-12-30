"""AuraPredictor features (P19, PLAN.md §8): one flat record per movie plus one per scene and per
song, every value keyed and typed by `taxonomy/predictor.yaml`.

`gather()` reads what earlier stages stored (the scorecard, scenes, songs, characters, credits
with track records, BGM cues, shots, social validation). `movie_features()`, `scene_features()`
and `song_features()` are pure. Every movie feature carries its provenance (source stage and,
where the stage wrote one, the rationale), so the UI can explain it.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from amm.db.models import (
    BgmCue,
    Character,
    Credit,
    Movie,
    MovieScorecard,
    Person,
    Scene,
    Shot,
    Song,
    ValidationResult,
)
from amm.services import aura_history
from amm.services.movie_scorecard import ELEMENTS, SCORECARD_VERSION
from amm.taxonomy.predictor import PredictorSchema, load_predictor

ARC_SHAPES = ("rags_to_riches", "tragedy", "man_in_a_hole", "icarus", "cinderella", "oedipus")
FAMILIES = (
    "joy",
    "love",
    "sadness",
    "fear",
    "anger",
    "surprise",
    "disgust",
    "heroism",
    "tension",
    "calm",
    "devotion",
    "boredom",
)
CRAFT_PARTS = ("sound", "pacing", "performance", "cinematography", "bgm_fit", "dialogue")
COMPONENTS = (
    "engagement",
    "first_act",
    "interval",
    "climax",
    "craft",
    "songs",
    "variety",
    "repeat",
    "story",
    "direction",
    "supporting",
    "emotion",
)
SEGMENT_KEYS = ("first_half", "second_half", "interval", "climax", "bgm")
SKIP_REGIONS = ("opening_credits", "end_credits")
MEMORABLE_AT = 60.0
SUPPORTING_MAX = 4


# -- small helpers ------------------------------------------------------------------------------
def num(x: Any, nd: int = 4) -> float | None:
    """A finite float rounded to `nd` places, else None (bools are not numbers)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    f = float(x)
    return round(f, nd) if math.isfinite(f) else None


def val(d: Any) -> float | None:
    """`d["value"]` of a metric / score block, or a bare number."""
    if isinstance(d, dict):
        return num(d.get("value"))
    return num(d)


def clamp(x: float | None, lo: float, hi: float) -> float | None:
    return None if x is None else min(hi, max(lo, x))


def wmean(pairs: list[tuple[float | None, float]]) -> float | None:
    """Duration-weighted mean over (value, weight), skipping missing values."""
    xs = [(v, w) for v, w in pairs if v is not None and w > 0]
    tot = sum(w for _, w in xs)
    return num(sum(v * w for v, w in xs) / tot) if tot else None


def prior_hit_rate(block: dict[str, Any] | None) -> float | None:
    """Our hit rate from a box-office track record (services/track_record.py): hits / judged
    prior films by india_movies_data_collection's hit_flop_avg verdict. Not AuraPredictor's
    revenue / budget tiers, which services/aura_history.py reproduces."""
    return num(((block or {}).get("prior") or {}).get("hit_rate"))


# -- inputs -------------------------------------------------------------------------------------
@dataclass
class PersonIn:
    name: str
    tmdb_popularity: float | None = None
    track_record: dict[str, Any] = field(default_factory=dict)
    tmdb_id: int | None = None
    # services.aura_history.person(): AuraPredictor's own history for this person and role
    aura: dict[str, Any] | None = None


@dataclass
class SceneRowIn:
    idx: int
    start: float
    end: float
    region: str | None
    types: list[Any]
    expressed: dict[str, Any]
    audience: dict[str, Any]
    engagement: dict[str, Any]
    scores: dict[str, Any]
    visual: dict[str, Any]
    characters: int | None = None


@dataclass
class SongRowIn:
    idx: int
    start: float
    end: float
    title: str | None
    song_type: str | None
    presentation: str | None
    scores: dict[str, Any]
    audio: dict[str, Any]
    placement: dict[str, Any]


@dataclass
class FeatureInputs:
    movie_id: int
    title: str
    duration_s: float | None
    languages: list[str]
    tmdb: dict[str, Any]
    story: dict[str, Any]
    social: dict[str, Any]
    scorecard: dict[str, Any] | None
    scenes: list[SceneRowIn]
    songs: list[SongRowIn]
    lead: PersonIn | None = None
    supporting: list[PersonIn] = field(default_factory=list)
    director: PersonIn | None = None
    music_director: PersonIn | None = None
    named_screen_share: float | None = None
    shots: int = 0
    bgm_cues: int = 0
    bgm_themes: int = 0
    validation: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)
    # whether AuraPredictor's tables were read (else its fields stay null), and the date
    as_of: str | None = None
    aura_checked: bool = False


# -- movie level --------------------------------------------------------------------------------
def _story_scenes(scenes: list[SceneRowIn]) -> list[SceneRowIn]:
    return [s for s in scenes if s.region not in SKIP_REGIONS]


def _language(inp: FeatureInputs, sc: dict[str, Any]) -> str | None:
    mix = ((sc.get("metrics") or {}).get("stats") or {}).get("languages") or {}
    if mix:
        return str(max(mix.items(), key=lambda kv: kv[1])[0])
    if inp.languages:
        return inp.languages[0]
    lang = inp.tmdb.get("original_language")
    return str(lang) if lang else None


def movie_features(
    inp: FeatureInputs, schema: PredictorSchema
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """(values, provenance) for one movie. Every schema key is present; unknown inputs are None."""
    sc = inp.scorecard or {}
    m = sc.get("metrics") or {}
    feats = sc.get("features") or {}
    arc = sc.get("arc") or {}
    rating = sc.get("rating") or {}
    stats = sc.get("stats") or {}
    v: dict[str, Any] = {}
    why: dict[str, str] = {}

    def metric(key: str, name: str, scale: float = 1.0) -> None:
        block = m.get(name) or {}
        x = val(block)
        v[key] = None if x is None else num(x * scale)
        if isinstance(block, dict) and block.get("rationale"):
            why[key] = str(block["rationale"])

    # content
    v["runtime_min"] = num((inp.duration_s or 0) / 60.0, 2) if inp.duration_s else None
    v["story_min"] = num(stats["story_s"] / 60.0, 2) if num(stats.get("story_s")) else None
    v["language"] = _language(inp, sc)
    genres = inp.tmdb.get("genres")
    v["genres"] = [str(g) for g in genres] if isinstance(genres, list) and genres else None
    g = ((inp.story.get("synthesis") or {}).get("genre") or {}) if inp.story else {}
    v["primary_genre"] = str(g["primary"]) if isinstance(g, dict) and g.get("primary") else None
    if isinstance(g, dict) and g.get("why"):
        why["primary_genre"] = str(g["why"])
    story = _story_scenes(inp.scenes)
    v["scene_count"] = len(inp.scenes) if inp.scenes else None
    v["mean_scene_s"] = num(sum(s.end - s.start for s in story) / len(story), 2) if story else None
    v["engagement_mean"] = num(arc.get("mean"))
    v["engagement_p90"] = num(arc.get("p90"))
    metric("first_act_grip", "first_act_grip")
    metric("sagging_middle_min", "sagging_middle")
    metric("second_half_drop", "second_half_drop")
    metric("interval_hook", "interval_hook")
    metric("climax_payoff", "climax_payoff")
    metric("emotional_variety", "variety")
    shape = arc.get("shape") or {}
    v["arc_shape"] = shape.get("id") if shape.get("id") in ARC_SHAPES else None
    v["arc_fit"] = num(shape.get("fit"))
    if shape.get("rationale"):
        why["arc_shape"] = str(shape["rationale"])
    fits = shape.get("fits") or {}
    for a in ARC_SHAPES:
        v[f"arc_fit_{a}"] = num(fits.get(a, feats.get(f"arc_{a}")))
    for i in range(8):
        v[f"fortune_{i}"] = num(feats.get(f"fortune_{i}"))
    v["peak_count"] = len(arc["peaks"]) if isinstance(arc.get("peaks"), list) else None
    metric("whistle_moments", "whistle_moments")
    metric("elevation_moments", "elevation_moments")
    for k in ("whistle_moments", "elevation_moments"):
        v[k] = None if v[k] is None else int(v[k])
    v["fights_per_hour"] = num(feats.get("fights_per_hour"))
    v["comedy_share"] = num(feats.get("comedy_share"))
    v["dialogue_density_wpm"] = num(feats.get("dialogue_density"))
    metric("lead_screen_share", "lead_screen_share")
    metric("hero_villain_balance", "hero_villain_balance")
    metric("certification_risk", "certification")
    cert = m.get("certification") or {}
    v["certification_band"] = cert.get("band") if isinstance(cert, dict) else None
    shares = ((m.get("variety") or {}).get("inputs") or {}).get("families") or {}
    top = sc.get("top_emotions") or []
    v["top_audience_emotion"] = (
        top[0]["family"] if top and top[0].get("family") in FAMILIES else None
    )
    for fam in FAMILIES:
        v[f"audience_share_{fam}"] = num(shares.get(fam, 0.0)) if shares else None

    # music
    songs_m = m.get("songs") or {}
    story_s = num(stats.get("story_s")) or (inp.duration_s or 0.0)
    v["song_count"] = len(inp.songs) if (inp.songs or inp.scorecard) else None
    v["songs_per_hour"] = num(feats.get("songs_per_hour"))
    mins = sum(s.end - s.start for s in inp.songs) / 60.0
    v["song_minutes"] = num(mins, 2) if v["song_count"] is not None else None
    v["song_share"] = (
        num(clamp(mins * 60.0 / story_s, 0, 1)) if story_s and v["song_count"] is not None else None
    )
    overall = [x for x in (val(s.scores.get("overall")) for s in inp.songs) if x is not None]
    viral = [x for x in (val(s.scores.get("virality")) for s in inp.songs) if x is not None]
    v["song_mean_overall"] = num(sum(overall) / len(overall), 2) if overall else None
    v["song_max_overall"] = max(overall) if overall else None
    v["song_mean_virality"] = num(sum(viral) / len(viral), 2) if viral else None
    v["song_max_virality"] = max(viral) if viral else None
    sb = songs_m.get("speed_breakers")
    v["speed_breakers"] = int(sb) if isinstance(sb, (int, float)) else None
    if songs_m.get("rationale"):
        why["song_count"] = str(songs_m["rationale"])
    tempo = [x for x in (num(s.audio.get("tempo_bpm")) for s in inp.songs) if x is not None]
    energy = [x for x in (num(s.audio.get("energy")) for s in inp.songs) if x is not None]
    v["song_mean_tempo_bpm"] = num(sum(tempo) / len(tempo), 2) if tempo else None
    v["song_mean_energy"] = num(sum(energy) / len(energy)) if energy else None
    v["bgm_cue_count"] = inp.bgm_cues if inp.bgm_cues else None
    v["bgm_theme_count"] = inp.bgm_themes if inp.bgm_cues else None

    # star & crew
    def person(prefix: str, p: PersonIn | None, block_key: str, count_key: str) -> float | None:
        """AuraPredictor-named fields from its own definitions (p.aura); our verdict-based hit
        rate from the box-office track record."""
        a = (p.aura if p else None) or {}
        v[f"{prefix}_name"] = p.name if p else None
        v[f"{prefix}_aura_name"] = a.get("name")
        for k in ("prior_films_count", "hits_last3", "flops_last3", "hit_flop_ratio_last3"):
            v[f"{prefix}_{k}"] = a.get(k)
        v[count_key] = a.get("movie_count")
        if p and a:
            why[f"{prefix}_aura_name"] = f"{p.name!r}: {a.get('matched')}" + (
                "" if a.get("name") else " in AuraPredictor's data, so it treats them as unknown"
            )
            recent = ", ".join(
                f"{r['title']} ({str(r['date'])[:4]}, {r['tier'] or 'no budget'})"
                for r in a.get("recent") or []
            )
            why[f"{prefix}_hit_flop_ratio_last3"] = (
                f"last 3 before {a.get('as_of')}: {recent or 'none in its data'}"
            )
        return prior_hit_rate((p.track_record if p else {}).get(block_key))

    lead_r = person("lead_actor", inp.lead, "as_lead", "lead_actor_movie_count")
    v["lead_actor_prior_hit_rate"] = lead_r
    acting = ((inp.lead.track_record if inp.lead else {}).get("acting") or {}).get("prior") or {}
    v["lead_actor_career_films"] = int(acting["films"]) if acting.get("films") else None
    v["lead_actor_prior_mean_rating"] = num(acting.get("mean_rating"))
    v["lead_actor_tmdb_popularity"] = num(inp.lead.tmdb_popularity) if inp.lead else None
    sup = inp.supporting[:SUPPORTING_MAX]
    v["supporting_actors"] = [p.name for p in sup] if sup else None
    v["supporting_actor_count"] = len(sup) if (sup or inp.lead) else None
    v["supporting_actors_aura"] = (
        [(p.aura or {}).get("name") or p.name for p in sup] if inp.aura_checked and sup else None
    )
    v["supporting_actors_known"] = (
        sum(1 for p in sup if (p.aura or {}).get("name")) if inp.aura_checked and sup else None
    )
    rates = [
        r
        for r in (
            prior_hit_rate(p.track_record.get("as_lead"))
            for p in [*([inp.lead] if inp.lead else []), *sup]
        )
        if r is not None
    ]
    v["ensemble_avg_prior_hit_rate"] = num(sum(rates) / len(rates)) if rates else None
    v["named_cast_screen_share"] = num(clamp(inp.named_screen_share, 0, 1))
    d = person("director", inp.director, "director", "director_movie_count")
    v["director_prior_hit_rate"] = d
    person("music_director", inp.music_director, "music_director", "music_director_movie_count")
    pcs = inp.tmdb.get("production_companies")
    v["production_companies"] = [str(x) for x in pcs] if isinstance(pcs, list) and pcs else None
    v["track_record_as_of"] = inp.as_of if inp.aura_checked else None

    # craft
    craft = m.get("craft") or {}
    v["craft_overall"] = num(craft.get("overall"))
    if craft.get("rationale"):
        why["craft_overall"] = str(craft["rationale"])
    parts = craft.get("parts") or {}
    for part in CRAFT_PARTS:
        v[f"craft_{part}"] = val(parts.get(part))
        if isinstance(parts.get(part), dict) and parts[part].get("rationale"):
            why[f"craft_{part}"] = str(parts[part]["rationale"])
    v["aesthetic_mean"] = wmean([(num(s.visual.get("aesthetic")), s.end - s.start) for s in story])
    v["cut_rate_per_min"] = wmean([(num(s.visual.get("cut_rate")), s.end - s.start) for s in story])
    v["mean_shot_s"] = num(story_s / inp.shots, 3) if inp.shots and story_s else None

    # audience model
    v["va_rating"] = num(rating.get("value"))
    v["va_verdict"] = rating.get("verdict")
    if rating.get("rationale"):
        why["va_rating"] = str(rating["rationale"])
    v["va_rating_base"] = num(rating.get("base"))
    comps = rating.get("components") or {}
    for c in COMPONENTS:
        v[f"va_component_{c}"] = val(comps.get(c))
    for c in ELEMENTS:
        metric(f"{c}_score", f"judged_{c}")
    pens = rating.get("penalties") or {}
    v["va_penalty_total"] = (
        num(sum(x for x in pens.values() if isinstance(x, (int, float))), 3) if pens else None
    )
    drags = [bool((s.scores.get("drag") or {}).get("flag")) for s in inp.scenes]
    v["drag_scene_count"] = sum(drags) if inp.scenes else None
    metric("repeat_value", "repeat_value")

    def scene_mean(name: str) -> float | None:
        return wmean([(val(s.scores.get(name)), s.end - s.start) for s in story])

    v["memorability_mean"] = scene_mean("memorability")
    mem = [val(s.scores.get("memorability")) for s in story]
    mem_known = [x for x in mem if x is not None]
    v["memorable_scene_share"] = (
        num(sum(1 for x in mem_known if x >= MEMORABLE_AT) / len(mem_known)) if mem_known else None
    )
    v["novelty_mean"] = scene_mean("novelty")
    v["skippable_mean"] = scene_mean("skippable")
    v["drop_risk_share"] = wmean(
        [(num(s.engagement.get("drop_risk_share")), s.end - s.start) for s in story]
    )

    # social (post-release)
    soc = inp.social or {}
    vr = inp.validation
    film_a = vr.get(("movie", "film", "approval"))
    v["social_matched"] = bool(soc.get("match")) if soc.get("status") else None
    v["social_posts"] = (
        int(film_a["n_posts"]) if film_a and film_a.get("n_posts") is not None else None
    )
    v["social_approval"] = num((film_a or {}).get("observed"), 2)
    rd = vr.get(("movie", "film", "readme_score"))
    v["social_readme_score"] = num((rd or {}).get("observed"), 2)
    obs, pred = (film_a or {}).get("observed"), (film_a or {}).get("predicted")
    v["social_approval_gap"] = num(obs - pred, 2) if obs is not None and pred is not None else None
    for k in SEGMENT_KEYS:
        v[f"social_approval_{k}"] = num(
            (vr.get(("segment", k, "approval")) or {}).get("observed"), 2
        )
    buzz = [num(r.get("observed")) for (t, _, mt), r in vr.items() if t == "song" and mt == "buzz"]
    buzz_known = [b for b in buzz if b is not None]
    v["social_song_max_buzz"] = max(buzz_known) if buzz_known else None
    v["tmdb_vote_average"] = (
        num(inp.tmdb.get("vote_average")) if inp.tmdb.get("vote_count") else None
    )
    vc = inp.tmdb.get("vote_count")
    v["tmdb_vote_count"] = int(vc) if isinstance(vc, (int, float)) and vc else None

    # order + clamp to the schema (a clamp is recorded, never silent)
    out: dict[str, Any] = {}
    prov: dict[str, dict[str, Any]] = {}
    for f in schema.features("movie"):
        x = v.get(f.key)
        p: dict[str, Any] = {"source": f.source}
        if f.key in why:
            p["rationale"] = why[f.key]
        if f.type in ("number", "integer") and isinstance(x, (int, float)) and f.range:
            lo, hi = f.range
            if not lo <= x <= hi:
                p["clamped_from"] = x
                x = type(x)(min(hi, max(lo, x)))
        if f.type == "category" and x is not None and f.values and x not in f.values:
            p["unknown_value"] = x
            x = None
        out[f.key] = x
        prov[f.key] = p
    return out, prov


# -- scene and song level ----------------------------------------------------------------------
def _primary_type(types: list[Any]) -> str | None:
    best = None
    for t in types or []:
        if isinstance(t, dict) and t.get("type"):
            c = float(t.get("confidence") or 0.0)
            if best is None or c > best[1]:
                best = (str(t["type"]), c)
    return best[0] if best else None


def scene_features(inp: FeatureInputs, schema: PredictorSchema) -> list[dict[str, Any]]:
    dur = inp.duration_s or max((s.end for s in inp.scenes), default=0.0)
    spans = [(s.start, s.end) for s in inp.songs]
    rows = []
    for s in inp.scenes:
        eng = s.engagement or {}
        peak = eng.get("peak")
        row = {
            "idx": s.idx,
            "start_s": num(s.start, 3),
            "duration_s": num(s.end - s.start, 3),
            "position": num(clamp(((s.start + s.end) / 2) / dur, 0, 1)) if dur else None,
            "region": s.region,
            "primary_type": _primary_type(s.types),
            "is_song": any(a < s.end and b > s.start for a, b in spans),
            "character_count": s.characters,
            "expressed_family": s.expressed.get("family"),
            "expressed_intensity": num(s.expressed.get("intensity"), 2),
            "audience_family": s.audience.get("family"),
            "audience_intensity": num(s.audience.get("intensity"), 2),
            "engagement_mean": num(eng.get("mean"), 2),
            "engagement_peak": num(peak.get("value"), 2) if isinstance(peak, dict) else num(peak),
            "drop_risk_share": num(eng.get("drop_risk_share")),
            "emotion_score": val(s.scores.get("emotion")),
            "rubric_score": val(s.scores.get("rubric")),
            "memorability": val(s.scores.get("memorability")),
            "novelty": val(s.scores.get("novelty")),
            "skippable": val(s.scores.get("skippable")),
            "drag": bool((s.scores.get("drag") or {}).get("flag")) if s.scores else None,
            "craft_overall": val(s.scores.get("craft_overall")),
            "aesthetic": num(s.visual.get("aesthetic"), 3),
            "cut_rate_per_min": num(s.visual.get("cut_rate"), 3),
        }
        rows.append({k: row.get(k) for k in schema.keys("scene")})
    return rows


def song_features(inp: FeatureInputs, schema: PredictorSchema) -> list[dict[str, Any]]:
    rows = []
    for s in inp.songs:
        sc, au, pl = s.scores or {}, s.audio or {}, s.placement or {}
        hook: dict[str, Any] = sc["hook"] if isinstance(sc.get("hook"), dict) else {}
        row = {
            "idx": s.idx,
            "title": s.title,
            "start_s": num(s.start, 3),
            "duration_s": num(s.end - s.start, 3),
            "position": num(pl.get("position")),
            "presentation": s.presentation,
            "song_type": s.song_type,
            "overall": val(sc.get("overall")),
            "audio_score": val(sc.get("audio")),
            "lyrics_score": val(sc.get("lyrics")),
            "video_score": val(sc.get("video")),
            "placement_score": val(sc.get("placement")),
            "virality": val(sc.get("virality")),
            "hook_strength": num(hook.get("strength")),
            "time_to_hook_s": num(hook.get("time_to_hook_s"), 2),
            "tempo_bpm": num(au.get("tempo_bpm"), 2),
            "energy": num(au.get("energy")),
            "danceability": num(au.get("danceability")),
            "valence": num(au.get("valence")),
            "speed_breaker_risk": num(pl.get("speed_breaker_risk")),
            "engagement_during": num(pl.get("engagement_during"), 2),
        }
        rows.append({k: row.get(k) for k in schema.keys("song")})
    return rows


# -- gathering from the DB ---------------------------------------------------------------------
def _track(c: Credit | None, p: Person | None) -> dict[str, Any]:
    tr = ((c.data or {}).get("track_record") if c else None) or (p.track_record if p else None)
    return dict(tr or {})


def _person_in(c: Credit, p: Person | None) -> PersonIn:
    name = (p.name if p else None) or (c.data or {}).get("name") or c.raw_name or ""
    return PersonIn(
        name=str(name),
        tmdb_popularity=p.popularity if p else None,
        track_record=_track(c, p),
        tmdb_id=p.tmdb_id if p else None,
    )


def _crew(rows: Sequence[tuple[Credit, Person | None]], role: str) -> PersonIn | None:
    cands = [(c, p) for c, p in rows if c.role == role]
    if not cands:
        return None
    # a TMDB-linked person first (OCR picks up player text such as "Skip Intro"), then confidence
    cands.sort(key=lambda cp: (cp[1] is None, -(cp[0].confidence or 0.0), cp[0].id))
    return _person_in(*cands[0])


def _characters_per_scene(movie_dir: Path | None) -> dict[int, int]:
    if movie_dir is None:
        return {}
    try:
        doc = json.loads((movie_dir / "faces" / "characters.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return {
        int(s["idx"]): len(s.get("characters") or [])
        for s in doc.get("scenes") or []
        if isinstance(s, dict) and "idx" in s
    }


def gather(s: Session, movie_id: int, movie_dir: Path | None = None) -> FeatureInputs:
    movie = s.get(Movie, movie_id)
    if movie is None:
        raise LookupError(f"movie {movie_id} not found")
    sc_row = s.scalars(
        select(MovieScorecard).where(
            MovieScorecard.movie_id == movie_id, MovieScorecard.version == SCORECARD_VERSION
        )
    ).first()
    per_scene = _characters_per_scene(movie_dir)
    scenes = [
        SceneRowIn(
            idx=int(r.idx),
            start=float(r.start_s),
            end=float(r.end_s),
            region=r.region,
            types=list(r.scene_types or []),
            expressed=dict(r.expressed_emotion or {}),
            audience=dict(r.audience_emotion or {}),
            engagement=dict(r.engagement or {}),
            scores=dict(r.scores or {}),
            visual=dict(r.visual or {}),
            characters=per_scene.get(int(r.idx)),
        )
        for r in s.scalars(select(Scene).where(Scene.movie_id == movie_id).order_by(Scene.idx))
    ]
    songs = [
        SongRowIn(
            idx=i,
            start=float(r.start_s),
            end=float(r.end_s),
            title=r.title,
            song_type=r.song_type,
            presentation=r.presentation,
            scores=dict(r.scores or {}),
            audio=dict(r.audio_features or {}),
            placement=dict(r.placement or {}),
        )
        for i, r in enumerate(
            s.scalars(select(Song).where(Song.movie_id == movie_id).order_by(Song.start_s))
        )
    ]
    credits = [
        (c, p)
        for c, p in s.execute(
            select(Credit, Person)
            .outerjoin(Person, Person.id == Credit.person_id)
            .where(Credit.movie_id == movie_id, Credit.status != "rejected")
            .order_by(Credit.billing_order.asc().nulls_last(), Credit.id)
        )
    ]
    actors = [(c, p) for c, p in credits if c.role == "actor"]
    chars = list(s.scalars(select(Character).where(Character.movie_id == movie_id)))
    lead_char = min(
        (c for c in chars if c.person_id and c.lead_rank is not None),
        key=lambda c: c.lead_rank or 0,
        default=None,
    )
    lead: PersonIn | None = None
    lead_pid: int | None = None
    if lead_char is not None:
        lead_pid = lead_char.person_id
        cred = next(((c, p) for c, p in actors if c.person_id == lead_pid), None)
        if cred:
            lead = _person_in(*cred)
        else:
            p = s.get(Person, lead_pid)
            if p:
                lead = PersonIn(p.name, p.popularity, dict(p.track_record or {}), p.tmdb_id)
    if lead is None and actors:
        lead = _person_in(*actors[0])
        lead_pid = actors[0][0].person_id
    seen = {lead.name} if lead else set()
    supporting: list[PersonIn] = []
    for c, p in actors:
        pi = _person_in(c, p)
        if pi.name and pi.name not in seen and (lead_pid is None or c.person_id != lead_pid):
            seen.add(pi.name)
            supporting.append(pi)
    total = sum(float(c.screen_time_s or 0) for c in chars)
    named = sum(float(c.screen_time_s or 0) for c in chars if c.person_id)
    n_shots = int(s.scalar(select(func.count()).where(Shot.movie_id == movie_id)) or 0)
    cues, themes = s.execute(
        select(func.count(), func.count(func.distinct(BgmCue.theme_id))).where(
            BgmCue.movie_id == movie_id
        )
    ).one()
    validation: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in s.scalars(select(ValidationResult).where(ValidationResult.movie_id == movie_id)):
        validation[(str(r.target_type), str(r.target_key or r.target_id), str(r.metric))] = {
            "predicted": num(r.predicted),
            "observed": num(r.observed),
            "n_posts": r.n_posts,
        }
    director = _crew(credits, "director")
    music_director = _crew(credits, "music_director")
    tmdb = dict(movie.tmdb or {})
    as_of = str(tmdb.get("release_date") or "")[:10] or None
    checked = aura_history.tables_available(s)
    if checked:
        cfg = load_predictor().aura_predictor.history
        data = aura_history.load(s)
        people: list[PersonIn | None]
        for role, people in (
            ("lead_actor", [lead, *supporting[:SUPPORTING_MAX]]),
            ("director", [director]),
            ("music_director", [music_director]),
        ):
            for who in people:
                if who is not None:
                    who.aura = aura_history.person(s, data, role, who.name, as_of, cfg, who.tmdb_id)
    return FeatureInputs(
        movie_id=movie_id,
        title=movie.title,
        duration_s=movie.duration_s,
        languages=list(movie.languages or []),
        tmdb=tmdb,
        story=dict(movie.story or {}),
        social=dict(movie.social or {}),
        scorecard=dict(sc_row.metrics) if sc_row else None,
        scenes=scenes,
        songs=songs,
        lead=lead,
        supporting=supporting,
        director=director,
        music_director=music_director,
        named_screen_share=(named / total) if total else None,
        shots=n_shots,
        bgm_cues=int(cues or 0),
        bgm_themes=int(themes or 0),
        validation=validation,
        as_of=as_of,
        aura_checked=checked,
    )
