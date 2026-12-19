"""song_lyrics: every song's lyrics (P15, PLAN §5.4 "Lyrics") and the LLM's reading of them.

1. Lines from P07's lyric utterances (vocals-stem ASR, with P07's translation and romanization);
   songs P07 did not transcribe (P06 found no song region there) are transcribed here from the
   vocals stem with the same Whisper model and hallucination guards.
2. Cleaned + line-segmented, romanized (ISO 15919), measured: coverage, rhyme density,
   repetition, lyric hook (`amm.services.song_lyrics`).
3. One LLM call per song (Sonnet, cached, budgeted; `provider: none` skips it): title match,
   credited singers / lyricist, song type, presentation, theme, imagery, emotional arc,
   singability, chant-ability, quotable lines, cultural resonance, explicitness, narrative fit,
   English for lines without it.

Writes `songs.lyrics` and, when the LLM is confident, `title` / `singers` / `lyricist` /
`song_type` / `presentation` (with `sources`), plus `songs/lyrics.json`.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import numpy as np
from sqlalchemy import select

from amm.db.models import Movie, Scene, Song, Utterance
from amm.llm.provider import LLMError, call_json, purpose_config
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageContext
from amm.services import song_lyrics as sl
from amm.stages import _llm

LYRICS_JSON = "songs/lyrics.json"


class SongLyricsConfig(_llm.LLMStageConfig):
    split_gap_s: float
    max_words: int
    pad_s: float
    repeat_ratio: float
    transcribe_missing: bool
    min_coverage: float  # a song with less lyric coverage than this is transcribed here
    max_lines: int  # lines sent to the LLM
    title_min_confidence: float  # the LLM's title is stored at or above this
    context_scenes: int  # scenes before / after the song described to the LLM


@register
class SongLyricsStage(Stage):
    name = "song_lyrics"
    version = "1"
    depends_on = ("songs_detect", "song_audio", "audio_separation", "translate")
    resource = "io"
    config_model = SongLyricsConfig
    label = "Songs: lyrics (LLM)"
    description = "Lyrics lines, translation, rhyme, repetition; LLM theme, singability, title"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.songs import songs_hash

        return {**_llm.fingerprint("song_lyrics", taxonomies=False), "songs_taxonomy": songs_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.taxonomy.loader import load_emotions
        from amm.taxonomy.songs import load_songs
        from amm.taxonomy.speech import load_speech

        cfg: SongLyricsConfig = ctx.config
        tax = load_songs()
        speech = load_speech()
        lcfg = sl.LyricsConfig(cfg.split_gap_s, cfg.max_words, cfg.pad_s, cfg.repeat_ratio)
        mid = ctx.movie.id
        with ctx.db() as s:
            songs = [
                self._song(r)
                for r in s.scalars(select(Song).where(Song.movie_id == mid).order_by(Song.start_s))
            ]
            utts = [
                {
                    "utterance_id": int(u.id),
                    "start_s": float(u.start_s),
                    "end_s": float(u.end_s),
                    "text": u.text_original or "",
                    "en": u.text_en,
                    "roman": u.text_roman,
                    "language": u.language,
                    "words": list(u.words or []),
                    "source": "p07",
                    "confidence": u.confidence,
                }
                for u in s.scalars(
                    select(Utterance)
                    .where(Utterance.movie_id == mid, Utterance.kind == "lyrics")
                    .order_by(Utterance.start_s)
                )
            ]
            langs = Counter(
                str(x)
                for x in s.scalars(
                    select(Utterance.language).where(
                        Utterance.movie_id == mid, Utterance.language.is_not(None)
                    )
                )
            )
            film = self._film(s, mid, len(songs))
            scenes = [
                (
                    float(r.start_s),
                    float(r.end_s),
                    r.summary,
                    [
                        t.get("type")
                        for t in (r.scene_types or [])
                        if isinstance(t, dict) and float(t.get("confidence") or 0) >= 0.5
                    ],
                )
                for r in s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx))
            ]
        if not songs:
            return self._finish(ctx, [], {}, 0.0, "no songs")
        film_lang = next((k for k, _ in langs.most_common() if k != "en"), None) or (
            langs.most_common(1)[0][0] if langs else "en"
        )
        detect = (
            json.loads(ctx.path("songs/detect.json").read_text())
            if ctx.path("songs/detect.json").is_file()
            else {}
        )
        credits = detect.get("credits") or {
            "composers": [],
            "songs": {},
            "singers": [],
            "lyricists": [],
        }

        # 1. lines (+ transcription of songs P07 skipped)
        per_song: dict[int, list[dict[str, Any]]] = {}
        need: list[dict[str, Any]] = []
        for sg in songs:
            a, b = sg["start_s"] - cfg.pad_s, sg["end_s"] + cfg.pad_s
            mine = [u for u in utts if u["end_s"] > a and u["start_s"] < b]
            per_song[sg["id"]] = mine
            cov = sl.coverage(mine, sg["start_s"], sg["end_s"])
            if cfg.transcribe_missing and cov < cfg.min_coverage:
                need.append(sg)
        if need:
            ctx.progress(0.05, f"transcribing {len(need)} song(s) without P07 lyrics")
            got = self._transcribe(ctx, need, film_lang, speech)
            for sid, lines in got.items():
                per_song[sid] = sorted(per_song[sid] + lines, key=lambda x: x["start_s"])

        # 2. clean + measure
        docs: dict[int, dict[str, Any]] = {}
        for sg in songs:
            lines = sl.clean_lines(per_song[sg["id"]], lcfg)
            for ln in lines:
                if not ln.get("roman"):
                    from amm.services.speech_text import romanize

                    ln["roman"] = romanize(ln["text"], speech)
            rep, hook = sl.repetition(lines, cfg.repeat_ratio)
            lang = Counter(ln.get("language") or film_lang for ln in lines).most_common(1)
            docs[sg["id"]] = {
                "language": lang[0][0] if lang else film_lang,
                "lines": lines,
                "coverage": sl.coverage(lines, sg["start_s"], sg["end_s"]),
                "rhyme_density": sl.rhyme_density(lines),
                "repetition": rep,
                "lyric_hook": hook,
                "sources": dict(Counter(ln.get("source", "p07") for ln in lines)),
            }
        ctx.check_cancelled()

        # 3. the LLM
        cost, note = 0.0, None
        if _llm.resolve(cfg.provider) == "none":
            note = "LLM provider is 'none': no lyric analysis"
            ctx.log(note, "warning")
        else:
            prompt = _llm.prompt("song_lyrics")
            provider = _llm.make_provider(cfg, sl.PURPOSE)
            pc = purpose_config(sl.PURPOSE)
            families = [f.id for f in load_emotions().families]
            system = prompt.render_system(
                song_types=", ".join(tax.type_ids), families=", ".join(families)
            )
            sch = sl.schema(tax.type_ids, families)
            budget = _llm.budget(ctx)
            for k, sg in enumerate(songs):
                ctx.check_cancelled()
                ctx.progress(0.3 + 0.65 * k / len(songs), f"song {k + 1}: LLM analysis")
                d = docs[sg["id"]]
                user = prompt.render_user(
                    evidence=sl.evidence(
                        film,
                        sg,
                        d["lines"],
                        self._context(scenes, sg, cfg.context_scenes, film),
                        credits,
                        cfg.max_lines,
                    )
                )
                try:
                    res = call_json(
                        provider,
                        system,
                        user,
                        sch,
                        max_tokens=int(pc.get("max_tokens", 16000)),
                        effort=pc.get("effort"),
                        cache_dir=_llm.cache_dir(ctx, sl.PURPOSE),
                        purpose=prompt.tag,
                        movie_id=mid,
                        sessions=ctx._sessions,
                        model_cls=sl.SongAnalysis,
                        budget=budget,
                        stage=self.name,
                    )
                except LLMError as exc:
                    from amm.stages.story import _llm_failure

                    raise _llm_failure(exc) from exc
                ans = sl.validate_answer(
                    sl.SongAnalysis.model_validate(res.data),
                    len(d["lines"]),
                    credits.get("singers") or [],
                    credits.get("lyricists") or [],
                    tax.type_ids,
                )
                cost += res.cost_usd
                by_n = {t.line: t.en for t in ans.translations}
                for ln in d["lines"]:
                    if not ln.get("en") and ln["n"] in by_n:
                        ln["en"], ln["en_source"] = by_n[ln["n"]], "llm"
                d["analysis"] = ans.model_dump(exclude={"translations"})
                d["meta"] = {
                    "model": res.model,
                    "prompt": prompt.tag,
                    "cached": res.cached,
                    "cost_usd": round(res.cost_usd, 5),
                }
        return self._finish(ctx, songs, docs, cost, note, cfg.title_min_confidence)

    # ----------------------------------------------------------------------------------------
    @staticmethod
    def _song(r: Song) -> dict[str, Any]:
        return {
            "id": int(r.id),
            "idx": int(r.idx or 0),
            "start_s": float(r.start_s),
            "end_s": float(r.end_s),
            "song_type": r.song_type,
            "presentation": r.presentation,
            "audio_features": dict(r.audio_features or {}),
            "data": dict(r.data or {}),
            "sources": dict(r.sources or {}),
        }

    @staticmethod
    def _film(s: Any, mid: int, n: int) -> dict[str, Any]:
        m = s.get(Movie, mid)
        syn = ((m.story or {}).get("synthesis") or {}) if m else {}
        return {
            "title": m.title if m else "?",
            "year": getattr(m, "year", None),
            "language": ",".join(m.languages or []) if m else None,
            "duration_s": float(m.duration_s or 0) if m else 0.0,
            "n_songs": n,
            "logline": syn.get("logline"),
        }

    @staticmethod
    def _context(
        scenes: list[Any], sg: dict[str, Any], k: int, film: dict[str, Any]
    ) -> dict[str, Any]:
        a, b = sg["start_s"], sg["end_s"]
        idx = [i for i, sc in enumerate(scenes) if sc[1] > a and sc[0] < b]
        if not idx:
            return {"text": None}
        lo, hi = max(0, idx[0] - k), min(len(scenes), idx[-1] + k + 1)
        rows = []
        if film.get("logline"):
            rows.append(f"Logline: {film['logline']}")
        for i in range(lo, hi):
            st, en, summ, types = scenes[i]
            tag = "DURING" if i in idx else ("BEFORE" if i < idx[0] else "AFTER")
            rows.append(f"[{tag}] {sl.tc(st)}-{sl.tc(en)} {types or ''} {summ or '(no summary)'}")
        has_summary = any(scenes[i][2] for i in range(lo, hi))
        return {"text": "\n".join(rows) if has_summary or film.get("logline") else None}

    def _transcribe(
        self, ctx: StageContext, songs: list[dict[str, Any]], lang: str, tax: Any
    ) -> dict[int, list[dict[str, Any]]]:
        """Whisper on the vocals stem of each song, ≤ 28 s chunks, P07's guards."""
        from amm.core.config import get_settings  # noqa: F401
        from amm.ml import audio_io
        from amm.ml.asr import SAMPLE_RATE, AsrUnavailable, DecodeOptions, load_asr
        from amm.pipeline import default_registry
        from amm.pipeline.profiles import get_pipeline_config

        sep = ctx.upstream.get("audio_separation", {})
        rel = (sep.get("stems") or {}).get("vocals")
        if not rel:
            return {}
        vocals = ctx.path(rel)
        acfg = get_pipeline_config().stage_config(default_registry(), "asr", ctx.movie.profile)
        try:
            model = load_asr(
                "auto" if acfg.backend in ("auto", "subtitles") else acfg.backend,
                acfg.mlx_model,
                acfg.faster_model,
                lang_repo=acfg.lang_model,
            )
        except AsrUnavailable as exc:
            ctx.log(f"no ASR model for missing lyrics ({exc})", "warning")
            return {}
        inf = audio_io.info(vocals)
        g = tax.guards
        out: dict[int, list[dict[str, Any]]] = {}
        try:
            for sg in songs:
                lines: list[dict[str, Any]] = []
                t = sg["start_s"]
                while t < sg["end_s"] - 2:
                    ctx.check_cancelled()
                    e = min(sg["end_s"], t + 28.0)
                    x = audio_io.read(
                        vocals,
                        round(t * inf.sample_rate),
                        round((e - t) * inf.sample_rate),
                        mono=True,
                        sr_out=SAMPLE_RATE,
                    )
                    x = np.asarray(x, np.float32).reshape(-1)
                    if float(np.sqrt(np.mean(x**2))) > 1e-3:
                        opts = DecodeOptions(
                            temperatures=(0.0, 0.2, 0.4),
                            compression_ratio_threshold=g.max_compression(
                                tax.script_of_language(lang)
                            ),
                            no_speech_threshold=g.no_speech_prob,
                            word_timestamps=True,
                        )
                        for r in model.transcribe(x, language=lang, task="transcribe", opts=opts):
                            if r.avg_logprob < g.min_avg_logprob or (
                                r.no_speech_prob > g.no_speech_prob and r.avg_logprob < -1.0
                            ):
                                continue
                            if r.compression_ratio > g.max_compression(
                                tax.script_of_language(lang)
                            ):
                                continue
                            lines.append(
                                {
                                    "utterance_id": None,
                                    "start_s": round(t + r.start, 3),
                                    "end_s": round(t + r.end, 3),
                                    "text": r.text.strip(),
                                    "en": None,
                                    "roman": None,
                                    "language": lang,
                                    "words": [
                                        [
                                            round(t + w.start, 3),
                                            round(t + w.end, 3),
                                            w.text,
                                            round(w.prob, 3),
                                        ]
                                        for w in r.words
                                    ],
                                    "source": "song_lyrics_asr",
                                    "confidence": round(float(np.exp(r.avg_logprob)), 3),
                                }
                            )
                    t = e
                out[sg["id"]] = lines
                ctx.log(
                    f"song at {sl.tc(sg['start_s'])}: transcribed {len(lines)} lyric line(s) "
                    "from the vocals stem"
                )
        finally:
            model.close()
        return out

    def _finish(
        self,
        ctx: StageContext,
        songs: list[dict[str, Any]],
        docs: dict[int, dict[str, Any]],
        cost: float,
        note: str | None,
        title_min: float = 0.6,
    ) -> dict[str, Any]:
        updates = []
        # a credited / matched title names one song: the most confident one keeps it
        best_for: dict[str, tuple[float, int]] = {}
        for sid, d in docs.items():
            a = d.get("analysis") or {}
            t, c = (a.get("title") or "").strip(), float(a.get("title_confidence") or 0)
            if t and c >= title_min and c > best_for.get(t.lower(), (-1.0, 0))[0]:
                best_for[t.lower()] = (c, sid)
        with ctx.db() as s:
            for sg in songs:
                row = s.get(Song, sg["id"])
                if row is None:
                    continue
                d = docs.get(sg["id"], {})
                row.lyrics = d
                src = dict(row.sources or {})
                a = d.get("analysis") or {}
                if a:
                    t = (a.get("title") or "").strip()
                    if (
                        t
                        and best_for.get(t.lower(), (0, None))[1] == sg["id"]
                        and src.get("title") != "manual"
                    ):
                        row.title, src["title"] = t, "llm"
                    elif t and src.get("title") != "manual":
                        a["title_note"] = (
                            "not stored: below the confidence floor or a better match elsewhere"
                        )
                    if a.get("singers") and src.get("singers") != "manual":
                        row.singers, src["singers"] = list(a["singers"]), "llm+credits"
                    if a.get("lyricist") and src.get("lyricist") != "manual":
                        row.lyricist, src["lyricist"] = a["lyricist"], "llm+credits"
                    if src.get("song_type") != "manual":
                        row.song_type, src["song_type"] = a.get("song_type") or row.song_type, "llm"
                    if src.get("presentation") != "manual":
                        row.presentation, src["presentation"] = (
                            a.get("presentation") or row.presentation,
                            "llm",
                        )
                row.sources = src
                updates.append((sg["idx"], row.title, len(d.get("lines") or []), d.get("coverage")))
        ctx.path("songs").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(LYRICS_JSON) as tmp:
            tmp.write_text(
                json.dumps(
                    {"version": self.version, "songs": {str(k): v for k, v in docs.items()}},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
        if updates:
            ctx.log(
                "; ".join(
                    f"#{i + 1} {t or '(untitled)'}: {n} lines, coverage {c or 0:.0%}"
                    for i, t, n, c in updates
                )
                + f"; LLM ${cost:.3f}"
            )
        return {
            "files": [LYRICS_JSON],
            "lyrics_json": LYRICS_JSON,
            "count": len(songs),
            "cost_usd": round(cost, 4),
            "available": note is None,
            "reason": note,
            "metrics": {
                "songs": len(songs),
                "lines": sum(len(d.get("lines") or []) for d in docs.values()),
                "titled": sum(1 for _, t, _, _ in updates if t),
                "cost_usd": round(cost, 4),
            },
        }
