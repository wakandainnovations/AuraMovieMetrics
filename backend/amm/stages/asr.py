"""asr: speech → text with word timings, per-chunk language, and hallucination guards.

1. VAD (Silero) on the **dialogue** stem (vocals with songs faded out, from P06) → speech
   regions; inside the song regions, VAD on the **vocals** stem → lyric regions.
2. Regions are packed into ≤ 28 s chunks (`amm.services.transcript.plan_chunks`).
3. Language ID per chunk: Whisper's distribution restricted to `speech.yaml` candidates, with a
   prior for the movie's declared languages and (second pass) the film's majority language.
4. Whisper (mlx large-v3; faster-whisper fallback) with word timestamps, chunk by chunk, into
   `speech/asr_raw.jsonl`. `speech/asr_raw.meta.json` keys it: the language-ID result by model
   + chunk plan, the decode by everything that changes Whisper's output (model, languages,
   temperatures, beam, per-script compression limit). An interrupted run resumes at the next
   chunk, and a run whose decode key is unchanged (say, only a guard threshold moved) re-applies
   the guards without decoding again. `amm rerun` (forced) always decodes fresh.
5. Guards → `speech/asr.json`: kept lines (original script + romanization + code-mixing) and the
   rejected segments with their reason. No DB rows yet: `diarization` writes `utterances`.

Fallback: with no ASR model available and `subtitle_fallback`, the embedded subtitle track in
the film's language becomes the line list (source = subtitle).
"""

from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import Field

from amm.ml import audio_io
from amm.ml.asr import SAMPLE_RATE, AsrModel, AsrUnavailable, DecodeOptions, load_asr
from amm.ml.vad import Region, detect, intersect, merge
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services import transcript as tr
from amm.taxonomy.speech import SpeechTaxonomy, load_speech, speech_taxonomy_hash

ASR_JSON = "speech/asr.json"
RAW = "speech/asr_raw.jsonl"
RAW_META = "speech/asr_raw.meta.json"
SPLIT_V = 2  # version of the loop repair: records repaired by an older one are redone
LEGACY_PARTS = "speech/asr_parts.jsonl"


class AsrConfig(StageConfig):
    backend: Literal["auto", "mlx", "faster", "subtitles"]
    mlx_model: str
    faster_model: str
    lang_model: str | None
    vad: Literal["silero", "energy"]
    vad_threshold: float
    vad_min_speech_s: float
    vad_min_silence_s: float
    vad_pad_s: float
    vad_block_s: float
    retry_piece_s: float = Field(10.0, gt=1.0)
    chunk_max_s: float
    chunk_join_gap_s: float
    chunk_pad_s: float
    chunk_min_s: float
    temperatures: list[float]
    beam_size: int | None
    lyrics: bool
    lyrics_vad_threshold: float
    subtitle_fallback: bool


def load_lines(ctx: StageContext, rel: str) -> tuple[list[tr.Line], dict[str, Any]]:
    data = json.loads(ctx.path(rel).read_text("utf-8"))
    return [tr.Line.from_json(d) for d in data["lines"]], data


def subtitle_lines(
    ctx: StageContext, subtitles: list[dict[str, Any]], prefer: list[str], tax: SpeechTaxonomy
) -> tuple[list[tr.Line], dict[str, Any] | None]:
    """Lines from the embedded subtitle track in the film's language (else the default one)."""
    from amm.services.segments import parse_vtt, pick_subtitle_track

    text = [i for i, s in enumerate(subtitles) if s.get("kind") == "text" and s.get("vtt")]
    track = next((i for i in text if tax.from_tag(subtitles[i].get("language")) in prefer), None)
    if track is None:
        track = pick_subtitle_track(subtitles, None)
    if track is None:
        return [], None
    sub = subtitles[track]
    lang = tax.from_tag(sub.get("language"))
    cues = parse_vtt(ctx.path(sub["vtt"]).read_text("utf-8", errors="replace"))
    lines = [
        tr.Line(
            start=a,
            end=b,
            text=" ".join(t.split()),
            words=[],
            language=lang,
            source="subtitle",
            confidence=None,
        )
        for a, b, t in cues
    ]
    return lines, {"track": track, "language": sub.get("language")}


@register
class AsrStage(Stage):
    name = "asr"
    version = "3"  # 2: onset snap + letters/s rate; 3: loop repair by halving, hard loop cap
    depends_on = ("ingest", "audio_separation", "audio_segmentation")
    resource = "gpu-heavy"
    config_model = AsrConfig
    label = "Speech recognition"
    description = "Whisper large-v3 on the dialogue stem (and lyrics on the vocals stem)"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        return {"speech_taxonomy": speech_taxonomy_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: AsrConfig = ctx.config
        tax = load_speech()
        seg = ctx.upstream["audio_segmentation"]
        sep = ctx.upstream["audio_separation"]
        subtitles = ctx.upstream["ingest"].get("subtitles") or []
        declared = [c for c in (tax.from_tag(x) for x in ctx.movie.languages) if c]
        ctx.path("speech").mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()

        if not seg.get("has_audio"):
            return self._finish(ctx, [], [], [], {}, "none", None, declared, t0, note="no audio")

        if cfg.backend == "subtitles":
            lines, sub = subtitle_lines(ctx, subtitles, declared or ["en"], tax)
            return self._finish(ctx, lines, [], [], {}, "subtitles", sub, declared, t0)

        dialogue = ctx.path(seg["stems"]["dialogue"])
        vocals = ctx.path(seg.get("lyrics_audio") or sep["stems"]["vocals"])
        duration = audio_io.info(dialogue).duration_s
        songs: list[Region] = [(float(a), float(b)) for a, b in seg.get("song_regions") or []]

        # 1. VAD
        def vad(path: Path, thr: float, span: tuple[float, float]) -> list[Region]:
            return detect(
                path,
                cfg.vad,
                threshold=thr,
                min_speech_s=cfg.vad_min_speech_s,
                min_silence_s=cfg.vad_min_silence_s,
                pad_s=cfg.vad_pad_s,
                block_s=cfg.vad_block_s,
                overlap_s=1.0,
                should_stop=lambda: ctx.cancelled,
                on_progress=lambda f: ctx.progress(span[0] + (span[1] - span[0]) * f, "VAD"),
            )

        speech = vad(dialogue, cfg.vad_threshold, (0.0, 0.05))
        ctx.check_cancelled()
        lyric_regions: list[Region] = []
        if cfg.lyrics and songs:
            sung = vad(vocals, cfg.lyrics_vad_threshold, (0.05, 0.07))
            lyric_regions = intersect(merge(sung), merge(songs)) or merge(songs)
        with ctx.atomic("speech/vad.json") as tmp:
            tmp.write_text(
                json.dumps(
                    {
                        "speech": [[round(a, 3), round(b, 3)] for a, b in speech],
                        "lyrics": [[round(a, 3), round(b, 3)] for a, b in lyric_regions],
                        "backend": cfg.vad,
                    }
                )
            )

        # 2. chunks
        kw: dict[str, Any] = {
            "max_s": cfg.chunk_max_s,
            "join_gap_s": cfg.chunk_join_gap_s,
            "pad_s": cfg.chunk_pad_s,
            "min_s": cfg.chunk_min_s,
            "duration": duration,
        }
        chunks = tr.plan_chunks(speech, "dialogue", **kw)
        chunks += tr.plan_chunks(lyric_regions, "lyrics", first_idx=len(chunks), **kw)
        speech_s = sum(b - a for a, b in speech)
        ctx.log(
            f"VAD: {speech_s / 60:.1f} min of speech in {len(speech)} regions "
            f"({100 * speech_s / max(duration, 1):.0f}% of the film); "
            f"{len(chunks)} chunks ({sum(c.kind == 'lyrics' for c in chunks)} lyric)"
        )

        # 3. model (or subtitle fallback)
        try:
            model = load_asr(
                "auto" if cfg.backend == "auto" else cfg.backend,
                cfg.mlx_model,
                cfg.faster_model,
                on_fallback=lambda m: ctx.log(f"ASR backend fallback: {m}", "warning"),
                lang_repo=cfg.lang_model,
            )
        except AsrUnavailable as exc:
            if cfg.subtitle_fallback and subtitles:
                ctx.log(f"No ASR model ({exc}); using the embedded subtitles", "warning")
                lines, sub = subtitle_lines(ctx, subtitles, declared or ["en"], tax)
                return self._finish(ctx, lines, [], chunks, {}, "subtitles", sub, declared, t0)
            raise NonRetryableError(f"no ASR backend: {exc}") from exc

        try:
            lines, rejected, langs = self._transcribe(
                ctx, cfg, tax, model, chunks, dialogue, vocals, speech, lyric_regions, declared
            )
        finally:
            model.close()
        return self._finish(
            ctx, lines, rejected, chunks, langs, model.name, None, declared, t0, speech=speech
        )

    # ----------------------------------------------------------------------------------------
    def _transcribe(
        self,
        ctx: StageContext,
        cfg: AsrConfig,
        tax: SpeechTaxonomy,
        model: AsrModel,
        chunks: list[tr.Chunk],
        dialogue: Path,
        vocals: Path,
        speech: list[Region],
        lyric_regions: list[Region],
        declared: list[str],
    ) -> tuple[list[tr.Line], list[tr.Rejected], dict[str, Any]]:
        inf_d, inf_v = audio_io.info(dialogue), audio_io.info(vocals)

        def audio(c: tr.Chunk, span: tuple[float, float] | None = None) -> np.ndarray:
            path, inf = (vocals, inf_v) if c.kind == "lyrics" else (dialogue, inf_d)
            s0, s1 = span or (c.start, c.end)
            a = round(s0 * inf.sample_rate)
            n = round((s1 - s0) * inf.sample_rate)
            return audio_io.read(path, a, n, mono=True, sr_out=SAMPLE_RATE)

        def decode(
            c: tr.Chunk, lang: str, span: tuple[float, float] | None = None
        ) -> list[dict[str, Any]]:
            """Whisper on the chunk (or a span of it); times relative to the chunk start."""
            o = DecodeOptions(
                temperatures=opts.temperatures,
                compression_ratio_threshold=compression_limit(lang),
                logprob_threshold=-1.0,
                no_speech_threshold=tax.guards.no_speech_prob,
                word_timestamps=True,
                beam_size=opts.beam_size,
            )
            shift = (span[0] - c.start) if span else 0.0
            raws = model.transcribe(audio(c, span), language=lang, task="transcribe", opts=o)
            return [
                {
                    "start": r.start + shift,
                    "end": r.end + shift,
                    "text": r.text,
                    "avg_logprob": r.avg_logprob,
                    "no_speech_prob": r.no_speech_prob,
                    "compression_ratio": r.compression_ratio,
                    "temperature": r.temperature,
                    "words": [[w.start + shift, w.end + shift, w.text, w.prob] for w in r.words],
                }
                for r in raws
            ]

        def compression_limit(lang: str) -> float:
            return tax.guards.max_compression(tax.script_of_language(lang))

        ctx.path(LEGACY_PARTS).unlink(missing_ok=True)
        raw_path = ctx.path(RAW)
        meta = {} if ctx.forced else _read_json(ctx.path(RAW_META))
        plan = [[round(c.start, 3), round(c.end, 3), c.kind] for c in chunks]
        lid_key = _key({"model": model.name, "lang_model": cfg.lang_model, "chunks": plan})

        # language ID pass (cheap: one encoder pass + one token per chunk)
        probs: list[dict[str, float]] = meta.get("lang_probs") or []
        if meta.get("lid_key") != lid_key or len(probs) != len(chunks):
            probs = []
            for i, c in enumerate(chunks):
                ctx.check_cancelled()
                p = model.detect_language(audio(c))
                probs.append({k: round(v, 5) for k, v in p.items() if v >= 1e-4})
                if i % 20 == 0:
                    ctx.progress(0.08 + 0.07 * i / max(1, len(chunks)), "language ID")
            meta = {"lid_key": lid_key, "lang_probs": probs}
            _write_json(ctx, RAW_META, meta)
            raw_path.unlink(missing_ok=True)

        candidates = list(dict.fromkeys([*tax.candidates, *declared]))
        priors = {c: tax.movie_language_prior for c in declared}
        first = [tr.choose_language(p, candidates, priors)[0] for p in probs]
        film = tr.film_language(
            [(lang, c.dur) for lang, c in zip(first, chunks, strict=True) if c.kind == "dialogue"]
        )
        if film:
            priors[film] = priors.get(film, 1.0) * tax.film_language_prior
        decided = [tr.choose_language(p, candidates, priors) for p in probs]

        opts = DecodeOptions(
            temperatures=tuple(cfg.temperatures),
            compression_ratio_threshold=None,  # set per script below
            beam_size=cfg.beam_size,
        )
        decode_key = _key(
            {
                "lid_key": lid_key,
                "languages": [lang for lang, _ in decided],
                "temperatures": list(opts.temperatures),
                "beam_size": opts.beam_size,
                "compression": {
                    lang: tax.guards.max_compression(tax.script_of_language(lang))
                    for lang in {lang for lang, _ in decided}
                },
                "no_speech": tax.guards.no_speech_prob,
            }
        )
        done = 0
        if meta.get("decode_key") == decode_key and raw_path.is_file():
            done = _valid_prefix(raw_path, len(chunks))
        else:
            raw_path.unlink(missing_ok=True)
            meta["decode_key"] = decode_key
            _write_json(ctx, RAW_META, meta)
        if done == len(chunks):
            ctx.log("Decode unchanged: re-applying the guards to the saved Whisper output")
        elif done:
            ctx.log(f"Resuming at chunk {done + 1}/{len(chunks)}")
        t_start = time.monotonic()
        audio_done = 0.0
        with open(raw_path, "a", encoding="utf-8") as fh:
            for i in range(done, len(chunks)):
                ctx.check_cancelled()
                c = chunks[i]
                lang, top = decided[i]
                rec = {"chunk": i, "language": lang, "lang_probs": top, "segments": decode(c, lang)}
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()
                audio_done += c.dur
                speed = audio_done / max(time.monotonic() - t_start, 1e-3)
                ctx.progress(
                    0.15 + 0.83 * (i + 1) / len(chunks),
                    f"chunk {i + 1}/{len(chunks)} ({lang}, {speed:.1f}x realtime)",
                )
                mem = getattr(model, "memory", None)
                if mem is not None and (i + 1) % 50 == 0:
                    ctx.log(f"chunk {i + 1}: MLX memory {mem()}")

        # a decode that ended in a repetition loop at every temperature hides the speech under
        # it (Maamannan 709 s: one phrase x6 over 19 s): decode such a chunk again piece by
        # piece (its VAD regions, or ≤ 10 s slices), where Whisper rarely loops. Also repairs
        # records cached before this pass existed.
        recs = [json.loads(x) for x in raw_path.read_text("utf-8").splitlines()]

        def loops(segs: list[dict[str, Any]], lang: str) -> bool:
            return any(sg["compression_ratio"] > compression_limit(lang) for sg in segs)

        def decode_span(
            c: tr.Chunk, lang: str, span: tuple[float, float], depth: int
        ) -> list[dict[str, Any]]:
            """A piece that loops again is halved and tried again (two levels, ≥ 3 s pieces)."""
            segs = decode(c, lang, span)
            if depth >= 2 or not loops(segs, lang) or span[1] - span[0] < 6.0:
                return segs
            mid = (span[0] + span[1]) / 2
            return [
                *decode_span(c, lang, (span[0], mid), depth + 1),
                *decode_span(c, lang, (mid, span[1]), depth + 1),
            ]

        retried = 0
        for rec in recs:
            c = chunks[rec["chunk"]]
            lang = rec["language"]
            if rec.get("split_v") == SPLIT_V or not loops(rec["segments"], lang):
                continue
            ctx.check_cancelled()
            rec.setdefault("looped", rec["segments"])
            pieces = tr.split_spans(c, cfg.retry_piece_s)
            segs: list[dict[str, Any]] = []
            for span in pieces:
                segs += decode_span(c, lang, span, 0)
            rec.update(split=len(pieces), split_v=SPLIT_V, segments=segs)
            retried += 1
        if retried:
            with ctx.atomic(RAW) as tmp:
                tmp.write_text(
                    "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), "utf-8"
                )
        if retried:
            ctx.log(f"{retried} chunk(s) ended in a repetition loop: decoded again piece by piece")

        # assemble (all parts, including those from an earlier interrupted attempt)
        from amm.ml.asr import RawSegment, RawWord

        lines: list[tr.Line] = []
        rejected: list[tr.Rejected] = []
        for raw_line in raw_path.read_text("utf-8").splitlines():
            rec = json.loads(raw_line)
            c = chunks[rec["chunk"]]
            region_set = lyric_regions if c.kind == "lyrics" else speech
            for s in rec["segments"]:
                raw = RawSegment(
                    s["start"],
                    s["end"],
                    s["text"],
                    s["avg_logprob"],
                    s["no_speech_prob"],
                    s["compression_ratio"],
                    s["temperature"],
                    [RawWord(a, b, t, p) for a, b, t, p in s["words"]],
                )
                out = tr.build_line(
                    raw,
                    offset=c.start,
                    language=rec["language"],
                    lang_probs=rec["lang_probs"],
                    kind=c.kind,
                    speech=region_set,
                    tax=tax,
                    chunk_idx=c.idx,
                    onset_pad_s=cfg.vad_pad_s,
                )
                (lines if isinstance(out, tr.Line) else rejected).append(out)  # type: ignore[arg-type]
        lines = tr.dedupe_lines(lines)
        langs = {
            "film_language": film,
            "declared": declared,
            "chunks": Counter(lang for lang, _ in decided),
            "loop_retries": sum(1 for r in recs if r.get("split_v")),
        }
        return lines, rejected, langs

    # ----------------------------------------------------------------------------------------
    def _finish(
        self,
        ctx: StageContext,
        lines: list[tr.Line],
        rejected: list[tr.Rejected],
        chunks: list[tr.Chunk],
        langs: dict[str, Any],
        backend: str,
        subtitle: dict[str, Any] | None,
        declared: list[str],
        t0: float,
        note: str | None = None,
        speech: list[Region] | None = None,
    ) -> dict[str, Any]:
        lines.sort(key=lambda x: x.start)
        reasons = Counter(r.reason for r in rejected)
        lang_time: dict[str, float] = {}
        for ln in lines:
            if ln.kind == "dialogue" and ln.language:
                lang_time[ln.language] = lang_time.get(ln.language, 0.0) + ln.end - ln.start
        tot = sum(lang_time.values()) or 1.0
        ranked = sorted(lang_time.items(), key=lambda kv: -kv[1])
        lang_share = {k: round(v / tot, 3) for k, v in ranked}
        film = langs.get("film_language") or (ranked[0][0] if ranked else None)
        with ctx.atomic(ASR_JSON) as tmp:
            tmp.write_text(
                json.dumps(
                    {
                        "backend": backend,
                        "film_language": film,
                        "declared_languages": declared,
                        "language_share": lang_share,
                        "subtitle_source": subtitle,
                        "chunks": [
                            {
                                "idx": c.idx,
                                "start": round(c.start, 3),
                                "end": round(c.end, 3),
                                "kind": c.kind,
                            }
                            for c in chunks
                        ],
                        "lines": [ln.to_json() for ln in lines],
                        "rejected": [
                            {
                                "start": round(r.start, 3),
                                "end": round(r.end, 3),
                                "text": r.text,
                                "reason": r.reason,
                                "detail": r.detail,
                            }
                            for r in rejected
                        ],
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
        ctx.clear_checkpoint()
        n_dia = sum(ln.kind == "dialogue" for ln in lines)
        n_lyr = len(lines) - n_dia
        el = time.monotonic() - t0
        audio_s = sum(c.dur for c in chunks)
        ctx.log(
            f"{n_dia} dialogue + {n_lyr} lyric lines via {backend} in {el:.0f} s"
            + (f" ({audio_s / max(el, 1e-3):.1f}x realtime)" if audio_s else "")
            + f"; film language {film}; languages {lang_share}; rejected {dict(reasons)}"
            + (f"; {note}" if note else "")
        )
        files = [ASR_JSON] + (["speech/vad.json"] if ctx.path("speech/vad.json").exists() else [])
        return {
            "files": files,
            "asr_json": ASR_JSON,
            "vad_json": "speech/vad.json" if "speech/vad.json" in files else None,
            "backend": backend,
            "whisper": {
                "backend": ctx.config.backend,
                "mlx_model": ctx.config.mlx_model,
                "faster_model": ctx.config.faster_model,
                "temperatures": list(ctx.config.temperatures),
            },
            "film_language": film,
            "language_share": lang_share,
            "lines": n_dia,
            "lyric_lines": n_lyr,
            "rejected": dict(reasons),
            "loop_retries": langs.get("loop_retries", 0),
            "speech_s": round(sum(b - a for a, b in speech or []), 1),
            "metrics": {
                "lines": n_dia,
                "lyric_lines": n_lyr,
                "backend": backend,
                "film_language": film,
                "realtime_x": round(audio_s / max(el, 1e-3), 2) if audio_s else None,
                "rejected": sum(reasons.values()),
            },
        }

    def discard_partial(self, ctx: StageContext) -> None:
        # the raw decode is a keyed cache, not a leftover: only the pre-cache part file goes
        ctx.path(LEGACY_PARTS).unlink(missing_ok=True)


def _key(obj: Any) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:24]


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(ctx: StageContext, rel: str, data: dict[str, Any]) -> None:
    with ctx.atomic(rel) as tmp:
        tmp.write_text(json.dumps(data, separators=(",", ":")))


def _valid_prefix(path: Path, n_chunks: int) -> int:
    """Complete records numbered 0, 1, 2… at the start of the raw file; the rest (a record cut
    off by a crash) is dropped from the file. Returns how many chunks are done."""
    kept: list[str] = []
    for line in path.read_text("utf-8").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            break
        if rec.get("chunk") != len(kept) or len(kept) >= n_chunks:
            break
        kept.append(line)
    path.write_text("".join(f"{x}\n" for x in kept), "utf-8")
    return len(kept)
