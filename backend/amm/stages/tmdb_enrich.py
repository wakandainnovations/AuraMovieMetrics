"""tmdb_enrich: resolve the movie and its people on TMDB, merge with the OCR credits, store.

1. **Find the movie.** The user-given `tmdb_id`, else a TMDB search on the title (with the year
   when known, then without) scored per candidate (`credits.yaml` `movie_search`): title
   similarity, year, original language in the movie's languages, and the share of OCR names
   found in the candidate's credits (decides between same-titled films). Below `min_score`, or
   with a runner-up within `min_margin`, the movie stays unresolved and the log says why.
2. **Merge** OCR and TMDB credits (`amm.services.credits_merge`).
3. **Images**: poster, backdrop and profile photos (OCR-read people first, then cast by order,
   then key crew; at most `max_profile_images`) into `$AMM_DATA_DIR/_cache/tmdb/images`.
4. **Track records** from AuraPredictor's tables (read-only), before the film's release date.
5. **Store**: `movies` (tmdb_id, year/original title/languages when missing, `tmdb` details),
   `people` (by tmdb_id, else by name), `credits` (replaced, except manual / confirmed /
   rejected rows, which win over a re-derived credit for the same person and role), the title
   card where OCR reads the TMDB title (`regions`, source `ocr`), and `credits/credits.json`.

Without a token (or `enabled: false`) the OCR credits are stored on their own.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from amm.core.config import get_settings
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import credits_merge as cm
from amm.services.names import name_key, similarity
from amm.taxonomy.credits import CreditsTaxonomy, credits_taxonomy_hash, load_credits_taxonomy

CREDITS_JSON = "credits/credits.json"


class TmdbEnrichConfig(StageConfig):
    enabled: bool
    rate_per_s: float
    timeout_s: float
    cache_ttl_days: float
    image_sizes: dict[str, str]
    max_cast: int
    max_profile_images: int
    image_language: list[str | None]
    track_record: bool


# --------------------------------------------------------------------------------------------
# movie search
# --------------------------------------------------------------------------------------------
def score_candidate(
    details: dict[str, Any],
    *,
    title: str,
    year: int | None,
    languages: list[str],
    ocr_names: list[str],
    tax: CreditsTaxonomy,
) -> dict[str, Any]:
    from rapidfuzz import fuzz

    from amm.services.credits_ocr import norm_text

    w = tax.movie_search
    t = norm_text(title)
    titles = [details.get("title"), details.get("original_title")]
    s_title = max((fuzz.ratio(t, norm_text(x)) for x in titles if x), default=0.0) / 100
    ry = str(details.get("release_date") or "")[:4]
    s_year = 0.5 if year is None or not ry.isdigit() else (1.0 if abs(int(ry) - year) <= 1 else 0.0)
    lang = details.get("original_language")
    s_lang = 0.5 if not languages else (1.0 if lang in languages else 0.0)
    cr = details.get("credits") or {}
    tm_names = [x.get("name") or "" for x in (cr.get("cast") or []) + (cr.get("crew") or [])]
    tm_names += [x.get("original_name") or "" for x in cr.get("cast") or []]
    found = 0
    for n in ocr_names:
        if any(similarity(n, m) >= tax.match.accept for m in tm_names if m):
            found += 1
    # a count, not a share: OCR noise dilutes a share, while a handful of real cast and crew
    # names in a candidate's credits is decisive between same-titled films
    s_people = min(1.0, found / w.people_saturation) if ocr_names else None
    parts = {"title": s_title, "year": s_year, "language": s_lang, "people": s_people}
    weights = {"title": w.w_title, "year": w.w_year, "language": w.w_language,
               "people": w.w_people}  # fmt: skip
    if s_people is None:
        weights.pop("people")
    total = sum(weights.values()) or 1.0
    score = sum(weights[k] * float(parts[k] or 0.0) for k in weights) / total
    return {
        "id": details.get("id"),
        "title": details.get("title"),
        "release_date": details.get("release_date"),
        "original_language": lang,
        "score": round(score, 3),
        "parts": {k: None if v is None else round(v, 3) for k, v in parts.items()},
        "ocr_names_found": found,
    }


def choose(scored: list[dict[str, Any]], tax: CreditsTaxonomy) -> tuple[dict[str, Any] | None, str]:
    if not scored:
        return None, "no TMDB search results"
    ranked = sorted(scored, key=lambda c: -c["score"])
    best = ranked[0]
    if best["score"] < tax.movie_search.min_score:
        return None, f"best candidate {best['title']!r} scored {best['score']} (< min_score)"
    if len(ranked) > 1 and best["score"] - ranked[1]["score"] < tax.movie_search.min_margin:
        return None, (
            f"ambiguous: {best['title']!r} ({best['release_date']}) {best['score']} vs "
            f"{ranked[1]['title']!r} ({ranked[1]['release_date']}) {ranked[1]['score']}"
        )
    return best, "search"


@register
class TmdbEnrichStage(Stage):
    name = "tmdb_enrich"
    version = "1"
    depends_on = ("credits_parse", "credits_ocr")
    resource = "io"
    overlap = True
    config_model = TmdbEnrichConfig
    label = "TMDB + cast & crew"
    description = "Find the movie on TMDB, merge with the credits, photos, track records"

    # tests: a directory of recorded TMDB responses (offline client, no live calls)
    fixtures_dir: Path | None = None

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        return {"credits.yaml": credits_taxonomy_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: TmdbEnrichConfig = ctx.config
        tax = load_credits_taxonomy()
        parsed = json.loads(ctx.path(ctx.upstream["credits_parse"]["parsed_json"]).read_text())
        ocr_doc = json.loads(ctx.path(ctx.upstream["credits_ocr"]["ocr_json"]).read_text())
        movie = self._movie_row(ctx)
        note: dict[str, Any] = {}
        client = self._client(ctx, cfg, note)
        details: dict[str, Any] | None = None
        if client is not None:
            try:
                details = self._find(ctx, client, cfg, tax, movie, parsed["credits"], note)
            except Exception as exc:
                from amm.services.tmdb import TmdbError

                if not isinstance(exc, TmdbError):
                    raise
                note.update(status="error", reason=str(exc))
                ctx.log(f"TMDB lookup failed: {exc}; storing OCR credits only", "warning")
        tm = cm.from_tmdb_movie(details, tax) if details else None
        merger = cm.Merger(tax, max_cast=cfg.max_cast)
        merged = merger.merge(parsed["credits"], tm)
        ctx.progress(0.5, "images")

        images: dict[str, Any] = {}
        if client is not None and details:
            images = self._images(ctx, client, cfg, details, merged)
        title_card = None
        if details:
            title_card = cm.title_on_cards(
                ocr_doc.get("cards") or [],
                [details.get("title") or "", details.get("original_title") or "", movie["title"]],
                tax.match.title_accept,
            )
        ctx.progress(0.8, "saving")
        stored = self._store(ctx, cfg, tax, details, merged, images, title_card, note)
        if client is not None:
            note["client"] = dict(client.stats)
            client.close()

        by_status: dict[str, int] = {}
        by_source: dict[str, int] = {}
        for m in merged:
            by_status[m.status] = by_status.get(m.status, 0) + 1
            src = "+".join(sorted(m.sources - {"tmdb_person"})) or "none"
            by_source[src] = by_source.get(src, 0) + 1
        snapshot = {
            "tmdb": note,
            "merge": merger.stats,
            "title_card": title_card,
            "credits": [
                {
                    "role": m.role,
                    "name": m.name,
                    "tmdb_id": m.person.id if m.person else None,
                    "sources": sorted(m.sources),
                    "status": m.status,
                    "confidence": m.confidence,
                    "character": m.character,
                    "billing_order": m.billing_order,
                    **m.data(),
                }
                for m in sorted(merged, key=lambda m: (m.role, m.billing_order or 0, m.name))
            ],
        }
        with ctx.atomic(CREDITS_JSON) as tmp:
            Path(tmp).write_text(json.dumps(snapshot, ensure_ascii=False, indent=1))
        key = {r: [m.name for m in merged if m.role == r and m.status != "unverified"]
               for r in ("director", "music_director", "cinematographer")}  # fmt: skip
        ctx.log(
            f"{len(merged)} credits ({', '.join(f'{k} {v}' for k, v in by_source.items())}); "
            f"status {by_status}; "
            + "; ".join(f"{k}: {', '.join(v) or '-'}" for k, v in key.items())
        )
        return {
            "files": [CREDITS_JSON],
            "credits_json": CREDITS_JSON,
            "tmdb": {k: v for k, v in note.items() if k != "candidates"},
            "metrics": {
                "credits": len(merged),
                "tmdb_id": details.get("id") if details else None,
                **{f"source_{k}": v for k, v in by_source.items()},
                **{f"status_{k}": v for k, v in by_status.items()},
                **merger.stats,
                **stored,
            },
        }

    # -- steps ------------------------------------------------------------------------------
    def _movie_row(self, ctx: StageContext) -> dict[str, Any]:
        from amm.db.models import Movie

        with ctx.db() as s:
            m = s.get(Movie, ctx.movie.id)
            assert m is not None
            return {
                "title": m.title,
                "original_title": m.original_title,
                "year": m.year,
                "languages": list(m.languages or []),
                "tmdb_id": m.tmdb_id,
            }

    def _client(self, ctx: StageContext, cfg: TmdbEnrichConfig, note: dict[str, Any]) -> Any:
        from amm.services.tmdb import TmdbClient, TmdbUnavailable, image_cache_dir

        if not cfg.enabled:
            note["status"] = "disabled"
            return None
        settings = get_settings()
        if self.fixtures_dir is not None:
            return TmdbClient(None, self.fixtures_dir, offline=True)
        token = settings.tmdb_api_read_access_token
        try:
            return TmdbClient(
                token.get_secret_value() if token else None,
                image_cache_dir(settings.amm_data_dir),
                rate_per_s=cfg.rate_per_s,
                timeout_s=cfg.timeout_s,
                ttl_days=cfg.cache_ttl_days,
            )
        except TmdbUnavailable as exc:
            note.update(status="unavailable", reason=str(exc))
            ctx.log(f"TMDB unavailable ({exc}); storing OCR credits only", "warning")
            return None

    def _find(
        self,
        ctx: StageContext,
        client: Any,
        cfg: TmdbEnrichConfig,
        tax: CreditsTaxonomy,
        movie: dict[str, Any],
        parsed: list[dict[str, Any]],
        note: dict[str, Any],
    ) -> dict[str, Any] | None:
        langs = ",".join("null" if x is None else x for x in cfg.image_language)
        if movie["tmdb_id"]:
            note.update(status="ok", method="given", tmdb_id=movie["tmdb_id"])
            details: dict[str, Any] = client.movie(movie["tmdb_id"], image_languages=langs)
            return details
        ocr_names = [
            p["name"]
            for p in sorted(parsed, key=lambda p: (p["span_kind"] == "end_credits", p["t"]))
            if not p.get("company") and p["role"] != "production_house"
        ][:40]
        seen: dict[int, dict[str, Any]] = {}
        queries = [q for q in dict.fromkeys([movie["original_title"], movie["title"]]) if q]
        for q in queries:
            for year in [movie["year"], None] if movie["year"] else [None]:
                for r in client.search_movie(q, year=year):
                    seen.setdefault(int(r["id"]), r)
                if seen:
                    break
        cands = list(seen.values())[: tax.movie_search.max_candidates]
        scored = []
        full: dict[int, dict[str, Any]] = {}
        for c in cands:
            d = client.movie(int(c["id"]), image_languages=langs)
            full[int(c["id"])] = d
            scored.append(
                score_candidate(
                    d,
                    title=movie["title"],
                    year=movie["year"],
                    languages=movie["languages"],
                    ocr_names=ocr_names,
                    tax=tax,
                )
            )
        best, why = choose(scored, tax)
        note["candidates"] = sorted(scored, key=lambda c: -c["score"])
        if best is None:
            note.update(status="unresolved", reason=why)
            ctx.log(f"TMDB movie not resolved: {why}", "warning")
            return None
        note.update(status="ok", method=why, tmdb_id=best["id"], score=best["score"],
                    parts=best["parts"])  # fmt: skip
        ctx.log(
            f"TMDB: {best['title']} ({best['release_date']}, id {best['id']}) score "
            f"{best['score']} {best['parts']}"
        )
        return full[int(best["id"])]

    def _images(
        self,
        ctx: StageContext,
        client: Any,
        cfg: TmdbEnrichConfig,
        details: dict[str, Any],
        merged: list[cm.Merged],
    ) -> dict[str, Any]:
        sizes = cfg.image_sizes
        out: dict[str, Any] = {"profiles": {}}
        for kind, path in (("poster", details.get("poster_path")),
                           ("backdrop", details.get("backdrop_path"))):  # fmt: skip
            f = client.image(path, sizes[kind])
            if f is not None:
                out[kind] = f"{sizes[kind]}/{f.name}"
        key_roles = {"director", "music_director", "cinematographer", "editor", "writer"}

        def prio(m: cm.Merged) -> tuple[int, int]:
            if m.ocr:
                return (0, m.billing_order or 0)
            if m.role == "actor":
                return (1, m.billing_order or 0)
            return (2 if m.role in key_roles else 3, 0)

        people: dict[int, cm.TmdbPerson] = {}
        for m in sorted((m for m in merged if m.person and m.person.profile_path), key=prio):
            assert m.person is not None
            people.setdefault(m.person.id, m.person)
        for i, p in enumerate(list(people.values())[: cfg.max_profile_images]):
            ctx.check_cancelled()
            f = client.image(p.profile_path, sizes["profile"])
            if f is not None:
                out["profiles"][p.id] = f"{sizes['profile']}/{f.name}"
            if i % 10 == 0:
                ctx.progress(0.5 + 0.3 * i / max(1, cfg.max_profile_images), "profile photos")
        return out

    def _store(
        self,
        ctx: StageContext,
        cfg: TmdbEnrichConfig,
        tax: CreditsTaxonomy,
        details: dict[str, Any] | None,
        merged: list[cm.Merged],
        images: dict[str, Any],
        title_card: dict[str, Any] | None,
        note: dict[str, Any],
    ) -> dict[str, int]:
        from sqlalchemy import delete, func, select

        from amm.db.models import Credit, Movie, Person, Region
        from amm.services import track_record as tr

        release = str(details.get("release_date") or "")[:10] if details else None
        stats = {"people_new": 0, "kept_manual": 0, "track_records": 0}
        with ctx.db() as s:
            mv = s.get(Movie, ctx.movie.id)
            assert mv is not None
            if details:
                mv.tmdb_id = int(details["id"])
                if mv.year is None and release and release[:4].isdigit():
                    mv.year = int(release[:4])
                if not mv.original_title and details.get("original_title") not in (None, mv.title):
                    mv.original_title = details.get("original_title")
                if not mv.languages and details.get("original_language"):
                    mv.languages = [str(details["original_language"])]
                mv.tmdb = {
                    "id": details.get("id"),
                    "title": details.get("title"),
                    "original_title": details.get("original_title"),
                    "release_date": release,
                    "original_language": details.get("original_language"),
                    "overview": details.get("overview"),
                    "runtime": details.get("runtime"),
                    "genres": [g.get("name") for g in details.get("genres") or []],
                    "keywords": [
                        k.get("name") for k in (details.get("keywords") or {}).get("keywords") or []
                    ],
                    "popularity": details.get("popularity"),
                    "vote_average": details.get("vote_average"),
                    "vote_count": details.get("vote_count"),
                    "poster_path": details.get("poster_path"),
                    "backdrop_path": details.get("backdrop_path"),
                    "poster_file": images.get("poster"),
                    "backdrop_file": images.get("backdrop"),
                    "production_companies": [
                        c.get("name") for c in details.get("production_companies") or []
                    ],
                    "match": {k: v for k, v in note.items() if k not in ("client",)},
                }
            else:
                mv.tmdb = {"match": dict(note)} if note else {}

            # people
            person_ids: dict[tuple[str, str], int] = {}
            roles_by_person: dict[int, set[str]] = {}
            for m in merged:
                if m.company_id is not None or (m.role == "production_house" and not m.person):
                    continue
                if m.person is not None:
                    p = s.scalar(select(Person).where(Person.tmdb_id == m.person.id))
                    if p is None:
                        p = Person(tmdb_id=m.person.id, name=m.person.name)
                        s.add(p)
                        stats["people_new"] += 1
                    p.name = m.person.name
                    p.original_name = m.person.original_name
                    p.profile_path = m.person.profile_path
                    p.popularity = m.person.popularity
                    p.known_for = m.person.known_for
                    data = dict(p.data or {})
                    if m.person.id in images.get("profiles", {}):
                        data["profile_file"] = images["profiles"][m.person.id]
                    data["gender"] = m.person.gender
                    aliases = set(data.get("aliases") or [])
                    aliases |= {o["name"] for o in m.ocr} - {m.person.name}
                    data["aliases"] = sorted(aliases)
                    p.data = data
                else:
                    p = s.scalar(
                        select(Person).where(
                            Person.tmdb_id.is_(None), func.lower(Person.name) == m.name.lower()
                        )
                    )
                    if p is None:
                        p = Person(name=m.name, data={"aliases": []})
                        s.add(p)
                        stats["people_new"] += 1
                s.flush()
                person_ids[m.key] = p.id
                roles_by_person.setdefault(p.id, set()).add(m.role)

            # track records (AuraPredictor, read-only)
            recs: dict[int, dict[str, Any]] = {}
            if cfg.track_record and not tr.tables_available(s):
                ctx.log("AuraPredictor tables not found: no track records", "warning")
            elif cfg.track_record:
                for m in merged:
                    pid = person_ids.get(m.key)
                    if pid is None or m.status == "unverified" or pid in recs:
                        continue
                    if not ({"actor", "director", "music_director"} & roles_by_person[pid]):
                        continue
                    p = s.get(Person, pid)
                    if p is None:
                        continue
                    if p.track_record and p.track_record.get("before") == release:
                        recs[pid] = p.track_record
                        continue
                    rec = tr.person_record(
                        s,
                        tmdb_person_id=p.tmdb_id,
                        name=p.name,
                        roles=roles_by_person[pid],
                        before=release,
                        tmdb_movie_id=int(details["id"]) if details else None,
                        title=details.get("title") if details else None,
                    )
                    if rec:
                        p.track_record = rec
                        recs[pid] = rec
                        stats["track_records"] += 1

            # credits: keep human decisions, replace the rest
            kept = list(
                s.scalars(
                    select(Credit).where(
                        Credit.movie_id == ctx.movie.id,
                        (Credit.source == "manual") | Credit.status.in_(("confirmed", "rejected")),
                    )
                )
            )
            kept_keys = {(c.person_id, name_key(c.raw_name or ""), c.role) for c in kept}
            for c in kept:  # an edited credit also stands for what it replaced
                rep = (c.data or {}).get("replaces")
                if rep:
                    kept_keys.add((rep.get("person_id"), name_key(rep.get("name") or ""),
                                   rep.get("role")))  # fmt: skip
            s.execute(
                delete(Credit).where(
                    Credit.movie_id == ctx.movie.id,
                    Credit.source != "manual",
                    Credit.status.notin_(("confirmed", "rejected")),
                )
            )
            for m in merged:
                pid = person_ids.get(m.key)
                if (pid, name_key(m.name), m.role) in kept_keys or any(
                    k[2] == m.role and ((pid and k[0] == pid) or k[1] == name_key(m.name))
                    for k in kept_keys
                ):
                    stats["kept_manual"] += 1
                    continue
                srcs = m.sources - {"tmdb_person"}
                source = "+".join(sorted(srcs)) if srcs else "ocr"
                data = m.data()
                data["name"] = m.name  # display: TMDB's spelling when matched
                if m.company_id is not None:
                    data["company_id"] = m.company_id
                if pid in recs:
                    data["track_record"] = recs[pid]  # as of this film's release
                s.add(
                    Credit(
                        movie_id=ctx.movie.id,
                        person_id=pid,
                        raw_name=(m.ocr[0]["raw"] if m.ocr else m.name),
                        role=m.role,
                        character=m.character,
                        billing_order=m.billing_order,
                        source=source,
                        sources=sorted(m.sources),
                        confidence=m.confidence,
                        status=m.status,
                        department=m.department,
                        data=data,
                    )
                )

            # the title card where OCR reads the TMDB title
            s.execute(
                delete(Region).where(
                    Region.movie_id == ctx.movie.id,
                    Region.source == "ocr",
                    Region.kind == "title_card",
                )
            )
            if title_card is not None:
                s.add(
                    Region(
                        movie_id=ctx.movie.id,
                        kind="title_card",
                        start_s=float(title_card["start_s"]),
                        end_s=float(title_card["end_s"]),
                        confidence=round(float(title_card["ratio"]) / 100, 3),
                        source="ocr",
                        data={
                            "text": title_card["text"],
                            "card": title_card["card"],
                            "height": title_card["height"],
                        },
                    )
                )
        return stats
