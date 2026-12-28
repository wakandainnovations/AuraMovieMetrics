"""Evidence for the P13 LLM stages, read once per film from the DB and the movie dir.

`FilmEvidence.load(session, movie_dir, movie_id)` gathers scenes, shots (keyframes), utterances,
face tracks with characters, characters, audio classes and events, BGM cues and the letterbox.
Everything is matched to a scene **by time**, so it stays right after scene refinement.
`scene_text(i)` renders the text block for one scene; `keyframes(i, n)` prepares 4-8 downscaled
JPEGs (letterbox cropped, cached under `llm/frames/`). The text is deterministic (sorted, fixed
rounding), so the request hash, and with it the response cache, only changes when the evidence
does.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from amm.llm.provider import ImagePart


def tc(t: float) -> str:
    """Film time as m:ss (minutes may exceed 59: `118:21`)."""
    t = max(0.0, float(t))
    return f"{int(t // 60)}:{int(t % 60):02d}"


def dur(s: float) -> str:
    s = max(0.0, float(s))
    return f"{int(s // 60)}m{int(s % 60):02d}s" if s >= 60 else f"{s:.0f}s"


def overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


@dataclass
class SceneSpan:
    id: int
    idx: int
    start_s: float
    end_s: float
    region: str | None
    shot_ids: list[int]
    confidence: float | None
    boundary: dict[str, Any]
    expressed: dict[str, Any]
    visual: dict[str, Any]
    location: str | None
    time_of_day: str | None
    llm: dict[str, Any] = field(default_factory=dict)
    scene_types: list[Any] = field(default_factory=list)
    summary: str | None = None

    @property
    def duration(self) -> float:
        return self.end_s - self.start_s


@dataclass
class CharInfo:
    id: int
    key: str  # C1, C2... (stable within one evidence build: by lead rank, then screen time)
    name: str
    actor: str | None
    gender: int | None
    lead_rank: int | None
    lead_role: str | None
    is_lead: bool
    screen_s: float
    first_s: float | None
    lines: int
    words: int
    billing: int | None

    @property
    def label(self) -> str:
        return (
            f"{self.name} ({self.actor})" if self.actor and self.actor != self.name else self.name
        )


@dataclass
class FilmEvidence:
    movie_id: int
    title: str
    year: int | None
    languages: list[str]
    duration: float
    tmdb: dict[str, Any]
    movie_dir: Path
    scenes: list[SceneSpan]
    shots: list[dict[str, Any]]  # idx, start_s, end_s, keyframes, cinematography brief
    utterances: list[dict[str, Any]]
    tracks: list[tuple[float, float, int]]  # start, end, character_id
    characters: dict[int, CharInfo]
    audio: list[tuple[float, float, str]]
    events: list[tuple[float, float, str]]
    cues: list[dict[str, Any]]
    songs: list[tuple[float, float, str | None]]
    letterbox: tuple[float, float] = (0.0, 1.0)
    note: str = ""  # said under the film line (P27: "this is one unfinished clip")

    # ----------------------------------------------------------------------------------------
    @classmethod
    def load(
        cls,
        session: Any,
        movie_dir: Path,
        movie_id: int,
        letterbox: Sequence[float] | None = None,
        *,
        with_characters: bool = True,
    ) -> FilmEvidence:
        """`with_characters=False` leaves out what the `characters` stage writes (character
        rows, face-track identities): `refine_scenes` runs before that stage and must not read
        it, or each re-run would see the previous run's downstream and ask differently."""
        from sqlalchemy import select

        from amm.db.models import (
            AudioEvent,
            AudioSegment,
            BgmCue,
            Character,
            Credit,
            FaceTrack,
            Movie,
            Person,
            Scene,
            Shot,
            Song,
            Utterance,
        )

        m = session.get(Movie, movie_id)
        scenes = [
            SceneSpan(
                s.id,
                s.idx,
                float(s.start_s),
                float(s.end_s),
                s.region,
                list(s.shot_ids or []),
                s.confidence,
                dict(s.boundary or {}),
                dict(s.expressed_emotion or {}),
                dict(s.visual or {}),
                s.location,
                s.time_of_day,
                dict(s.llm_analysis or {}),
                # without the key-segment copies the `roles` stage adds (it would read its own
                # last answer on a re-run; later stages get key segments from movies.story)
                [t for t in (s.scene_types or []) if (t or {}).get("source") != "roles"],
                s.summary,
            )
            for s in session.scalars(
                select(Scene).where(Scene.movie_id == movie_id).order_by(Scene.idx)
            )
        ]
        shots = [
            {
                "idx": r.idx,
                "start_s": float(r.start_s),
                "end_s": float(r.end_s),
                "keyframes": list(r.keyframe_files or []),
                "cin": dict(r.cinematography or {}),
            }
            for r in session.scalars(
                select(Shot).where(Shot.movie_id == movie_id).order_by(Shot.idx)
            )
        ]
        utts = [
            {
                "idx": u.idx,
                "id": u.id,
                "start_s": float(u.start_s),
                "end_s": float(u.end_s),
                "kind": u.kind,
                "speaker": u.speaker_cluster,
                "character": u.character,
                "text": u.text_original,
                "en": u.text_en,
                "language": u.language,
                "impact": dict(u.impact or {}),
            }
            for u in session.scalars(
                select(Utterance)
                .where(Utterance.movie_id == movie_id)
                .order_by(Utterance.start_s, Utterance.idx)
            )
        ]
        tracks = (
            []
            if not with_characters
            else [
                (float(a), float(b), int(c))
                for a, b, c in session.execute(
                    select(FaceTrack.start_s, FaceTrack.end_s, FaceTrack.character_id).where(
                        FaceTrack.movie_id == movie_id, FaceTrack.character_id.is_not(None)
                    )
                )
            ]
        )
        billing: dict[int, int] = {}
        for pid, order in session.execute(
            select(Credit.person_id, Credit.billing_order).where(
                Credit.movie_id == movie_id,
                Credit.role == "actor",
                Credit.billing_order.is_not(None),
            )
        ):
            if pid is not None and (pid not in billing or order < billing[pid]):
                billing[int(pid)] = int(order)
        rows = (
            list(session.scalars(select(Character).where(Character.movie_id == movie_id)))
            if with_characters
            else []
        )
        people = {
            p.id: p.name
            for p in session.scalars(
                select(Person).where(Person.id.in_([r.person_id for r in rows if r.person_id]))
            )
        }
        rows.sort(
            key=lambda r: (
                r.lead_rank if r.lead_rank is not None else 999,
                -float(r.screen_time_s or 0),
            )
        )
        chars: dict[int, CharInfo] = {}
        for i, r in enumerate(rows):
            st = r.stats or {}
            dl = st.get("dialogue") or {}
            actor = st.get("actor") or (people.get(r.person_id) if r.person_id else None)
            name = r.character_name or actor or st.get("label") or f"Unknown #{r.cluster_id}"
            chars[r.id] = CharInfo(
                r.id,
                f"C{i + 1}",
                str(name),
                actor,
                st.get("gender"),
                r.lead_rank,
                st.get("lead_role"),
                bool(r.is_lead),
                float(r.screen_time_s or 0),
                r.first_appearance_s,
                int(dl.get("lines") or 0),
                int(dl.get("words") or 0),
                billing.get(r.person_id) if r.person_id else None,
            )
        audio = [
            (float(a), float(b), str(lbl))
            for a, b, lbl in session.execute(
                select(AudioSegment.start_s, AudioSegment.end_s, AudioSegment.label).where(
                    AudioSegment.movie_id == movie_id
                )
            )
        ]
        events = [
            (float(a), float(b), str((d or {}).get("display") or lbl))
            for a, b, lbl, d in session.execute(
                select(AudioEvent.start_s, AudioEvent.end_s, AudioEvent.label, AudioEvent.data)
                .where(AudioEvent.movie_id == movie_id)
                .order_by(AudioEvent.start_s)
            )
        ]
        cues = [
            {
                "id": c.id,
                "start_s": float(c.start_s),
                "end_s": float(c.end_s),
                "theme": c.theme_id,
                # set by the later `roles` stage: never shown to scene_understanding, which must
                # not read its own downstream (a re-run would differ from the first run)
                "role": c.theme_role,
                "energy": c.energy,
                "mood": dict(c.mood or {}),
                "drops": len((c.data or {}).get("drops") or []),
                "recurring": bool((c.data or {}).get("recurring")),
                "theme_size": (c.data or {}).get("theme_size"),
            }
            for c in session.scalars(
                select(BgmCue).where(BgmCue.movie_id == movie_id).order_by(BgmCue.start_s)
            )
        ]
        songs = [
            (float(s.start_s), float(s.end_s), s.title)
            for s in session.scalars(select(Song).where(Song.movie_id == movie_id))
        ]
        lb = (float(letterbox[0]), float(letterbox[1])) if letterbox else (0.0, 1.0)
        dur_s = float(m.duration_s or (scenes[-1].end_s if scenes else 0.0))
        return cls(
            movie_id,
            m.title,
            m.year,
            list(m.languages or []),
            dur_s,
            dict(m.tmdb or {}),
            movie_dir,
            scenes,
            shots,
            utts,
            tracks,
            chars,
            audio,
            events,
            cues,
            songs,
            lb,
        )

    # ----------------------------------------------------------------------------------------
    def scene_at(self, t: float) -> SceneSpan | None:
        for s in self.scenes:
            if s.start_s <= t < s.end_s:
                return s
        return self.scenes[-1] if self.scenes and t >= self.scenes[-1].end_s else None

    def lines_in(self, a: float, b: float) -> list[dict[str, Any]]:
        return [u for u in self.utterances if a <= (u["start_s"] + u["end_s"]) / 2 < b]

    def speaker(self, u: dict[str, Any]) -> str:
        if u["kind"] == "lyrics":
            return "♪ (song)"
        return u["character"] or (f"{u['speaker']} (unnamed voice)" if u["speaker"] else "?")

    def on_screen(self, a: float, b: float) -> list[tuple[CharInfo, float]]:
        acc: dict[int, list[tuple[float, float]]] = defaultdict(list)
        for s, e, cid in self.tracks:
            if e > a and s < b and cid in self.characters:
                acc[cid].append((max(a, s), min(b, e)))
        out = []
        for cid, spans in acc.items():
            spans.sort()
            tot, cur_a, cur_b = 0.0, spans[0][0], spans[0][1]
            for x, y in spans[1:]:
                if x > cur_b:
                    tot += cur_b - cur_a
                    cur_a, cur_b = x, y
                else:
                    cur_b = max(cur_b, y)
            tot += cur_b - cur_a
            out.append((self.characters[cid], tot))
        out.sort(key=lambda kv: -kv[1])
        return out

    def audio_shares(self, a: float, b: float) -> dict[str, float]:
        acc: dict[str, float] = defaultdict(float)
        for s, e, lbl in self.audio:
            ov = overlap(a, b, s, e)
            if ov > 0:
                acc[lbl] += ov
        tot = sum(acc.values()) or 1.0
        return {k: v / tot for k, v in sorted(acc.items(), key=lambda kv: -kv[1])}

    # ----------------------------------------------------------------------------------------
    def movie_text(self) -> str:
        g = (
            ", ".join(
                x.get("name", "") for x in (self.tmdb.get("genres") or []) if isinstance(x, dict)
            )
            or "unknown"
        )
        langs = ", ".join(self.languages) or "unknown"
        head = [
            f"{self.title}"
            + (f" ({self.year})" if self.year else "")
            + f" · language {langs} · runtime {tc(self.duration)} · {len(self.scenes)} scenes"
            + f" · TMDB genres: {g}",
            *([self.note] if self.note else []),
        ]
        if not self.characters:  # before the characters stage: who speaks, from the transcript
            talk: dict[str, int] = defaultdict(int)
            for u in self.utterances:
                if u["kind"] != "lyrics" and u["character"]:
                    talk[u["character"]] += 1
            top = sorted(talk.items(), key=lambda kv: (-kv[1], kv[0]))[:12]
            if top:
                head.append("Named speakers (from the transcript, by lines):")
                head += [f"- {n}: {k} lines" for n, k in top]
            return "\n".join(head)
        cast = [c for c in self.characters.values() if c.lead_rank is not None or c.screen_s > 60]
        cast.sort(key=lambda c: (c.lead_rank or 999, -c.screen_s))
        head.append(
            "Main characters (machine-identified; lead rank by screen time, billing and dialogue):"
        )
        for c in cast[:12]:
            gender = {1: "female", 2: "male"}.get(c.gender or 0, "gender unknown")
            head.append(
                f"- {c.label}: {gender}, {c.screen_s / 60:.1f} min on screen, {c.lines} lines"
                + (f", lead #{c.lead_rank}" if c.lead_rank else "")
                + (f", billed #{c.billing + 1}" if c.billing is not None else "")
                + (f", first seen {tc(c.first_s)}" if c.first_s is not None else "")
            )
        return "\n".join(head)

    def scene_text(self, i: int, *, max_lines: int = 220) -> str:
        sc = self.scenes[i]
        a, b = sc.start_s, sc.end_s
        pct = (100 * a / self.duration, 100 * b / self.duration) if self.duration else (0, 0)
        out = [
            f"Scene {i + 1} of {len(self.scenes)} · {tc(a)}-{tc(b)} ({dur(sc.duration)}) · "
            f"{pct[0]:.1f}-{pct[1]:.1f}% of the runtime · {len(sc.shot_ids)} shots"
            + (f" · inside the {sc.region.replace('_', ' ')}" if sc.region else "")
        ]
        people = self.on_screen(a, b)
        speakers = Counter(self.speaker(u) for u in self.lines_in(a, b) if u["kind"] != "lyrics")
        out.append("\nON SCREEN (face time in this scene):")
        if people:
            for c, s in people[:10]:
                if s < 1.0:
                    continue
                out.append(
                    f"- {c.label}: {s:.0f} s"
                    + (f", lead #{c.lead_rank}" if c.lead_rank else "")
                    + (f", {speakers.get(c.name, 0)} lines" if speakers.get(c.name) else "")
                )
        else:
            out.append("- no identified faces")
        lines = self.lines_in(a, b)
        out.append(
            f"\nTRANSCRIPT ({len(lines)} lines; L-number · time · speaker: original | English):"
        )
        shown = lines if len(lines) <= max_lines else lines[:max_lines]
        for u in shown:
            en = u["en"] if u["en"] and u["en"] != u["text"] else None
            out.append(
                f"L{u['idx']} {tc(u['start_s'])} {self.speaker(u)}: {u['text']}"
                + (f" | {en}" if en else "")
            )
        if len(lines) > max_lines:
            out.append(f"... {len(lines) - max_lines} more lines not shown")
        if not lines:
            out.append("- no dialogue")
        sh = self.audio_shares(a, b)
        if sh:
            out.append(
                "\nSOUND: "
                + ", ".join(
                    f"{k.replace('_', ' ')} {100 * v:.0f}%" for k, v in sh.items() if v >= 0.02
                )
            )
        ev: dict[str, list[float]] = defaultdict(list)
        for s, e, lbl in self.events:
            if s < b and e > a:
                ev[lbl].append(s)
        if ev:
            parts = sorted(ev.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:8]
            out.append(
                "Sound events: " + "; ".join(f"{k} x{len(v)} (from {tc(v[0])})" for k, v in parts)
            )
        cues = [q for q in self.cues if overlap(a, b, q["start_s"], q["end_s"]) > 1.0]
        for q in cues[:6]:
            mood = max(q["mood"].items(), key=lambda kv: kv[1]) if q["mood"] else None
            out.append(
                f"BGM cue {tc(q['start_s'])}-{tc(q['end_s'])}"
                + (f", theme {q['theme']}" if q["theme"] is not None else "")
                + (f" (recurring x{q['theme_size']})" if q["recurring"] and q["theme_size"] else "")
                + (f", mood {mood[0]} {mood[1]:.2f}" if mood else "")
                + (f", energy {q['energy']:.2f}" if q["energy"] is not None else "")
                + (f", {q['drops']} drop(s)" if q["drops"] else "")
            )
        for s, e, title in self.songs:
            if overlap(a, b, s, e) > 10:
                out.append(f"SONG {tc(s)}-{tc(e)}" + (f": {title}" if title else ""))
        emo = sc.expressed
        if emo.get("family"):
            srcs = ", ".join(
                f"{k} {100 * float(v.get('share') or 0):.0f}% {v.get('family')}"
                for k, v in sorted(
                    (emo.get("sources") or {}).items(),
                    key=lambda kv: -float(kv[1].get("share") or 0),
                )
            )
            pk = emo.get("peak") or {}
            out.append(
                "\nEMOTION SIGNALS (machine-fused, on screen): "
                f"{emo['family']}/{emo.get('nuance')}, "
                f"intensity {float(emo.get('intensity') or 0):.0f}, valence "
                f"{float(emo.get('valence') or 0):+.2f}, "
                f"arousal {float(emo.get('arousal') or 0):.2f}"
                + (f"; sources {srcs}" if srcs else "")
                + (
                    f"; peak {tc(pk['t'])} {pk.get('family')} {float(pk.get('intensity') or 0):.0f}"
                    if pk.get("t") is not None
                    else ""
                )
            )
        v = sc.visual
        if v:
            single = (v.get("tags") or {}).get("single") or {}
            on = sorted(((v.get("tags") or {}).get("on") or {}).items(), key=lambda kv: -kv[1])
            bits = []
            for g in ("location", "time_of_day", "mood", "crowd"):
                if g in single:
                    bits.append(
                        f"{g.replace('_', ' ')} {single[g].get('label')} "
                        f"({float(single[g].get('share') or 0):.2f})"
                    )
            if on:
                bits.append("tags " + ", ".join(k for k, _ in on[:8]))
            if v.get("cut_rate") is not None:
                bits.append(f"cut rate {float(v['cut_rate']):.1f}/min")
            if v.get("hero_shots"):
                bits.append(f"{len(v['hero_shots'])} hero shot(s)")
            if v.get("slow_motion_shots"):
                bits.append(f"{v['slow_motion_shots']} slow-motion shot(s)")
            out.append("VISUAL SIGNALS (zero-shot tags; weak on place): " + "; ".join(bits))
        out.append("\nKEYFRAMES: the images below, in time order, each labelled with its time.")
        return "\n".join(out)

    # ----------------------------------------------------------------------------------------
    def shots_in(self, a: float, b: float) -> list[dict[str, Any]]:
        return [s for s in self.shots if s["end_s"] > a + 1e-3 and s["start_s"] < b - 1e-3]

    def keyframe_times(
        self, i: int, n_min: int = 4, n_max: int = 8, per_s: float = 25.0
    ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """(shot, keyframe) pairs: one mid keyframe from shots evenly spread over the scene."""
        sc = self.scenes[i]
        shots = [s for s in self.shots_in(sc.start_s, sc.end_s) if s["keyframes"]]
        if not shots:
            return []
        n = max(n_min, min(n_max, math.ceil(sc.duration / per_s)))
        n = min(n, len(shots))
        if n == len(shots):
            pick = shots
        else:
            pick = (
                [shots[round(j * (len(shots) - 1) / (n - 1))] for j in range(n)]
                if n > 1
                else [shots[len(shots) // 2]]
            )
        out = []
        for s in pick:
            kf = next((k for k in s["keyframes"] if k.get("kind") == "mid"), s["keyframes"][0])
            out.append((s, kf))
        return out

    def frame(self, kf: dict[str, Any], width: int = 512) -> ImagePart | None:
        """A downscaled, letterbox-cropped JPEG of a keyframe (cached under llm/frames/)."""
        src = self.movie_dir / str(kf.get("jpg") or "")
        if not src.is_file():
            return None
        top, bot = self.letterbox
        dst = self.movie_dir / "llm" / "frames" / f"w{width}_{int(1000 * top)}_{int(1000 * bot)}"
        dst = dst / src.name
        if not dst.is_file():
            from PIL import Image

            dst.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(src) as raw:
                im = raw.convert("RGB")
                if top > 0 or bot < 1:
                    h = im.height
                    im = im.crop((0, round(top * h), im.width, round(bot * h)))
                if im.width > width:
                    im = im.resize(
                        (width, max(1, round(im.height * width / im.width))),
                        Image.Resampling.LANCZOS,
                    )
                tmp = dst.with_suffix(".tmp.jpg")
                im.save(tmp, "JPEG", quality=82)
                tmp.replace(dst)
        from PIL import Image

        with Image.open(dst) as im:
            w, h = im.size
        return ImagePart(dst, "image/jpeg", w, h)
