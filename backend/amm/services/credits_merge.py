"""OCR credits + TMDB credits → one list of credits, each with its sources, confidence, status
and evidence. Pure logic; the stage does the I/O.

Matching an OCR name to a TMDB person: the best `names.similarity` over the person's names
(`name`, `original_name` — often the native script, so transliteration counts) and the OCR
reading's variants, plus `accept_role_bonus` when TMDB credits that person in the same role.
Accepted at `match.accept`. Weak OCR credits (a lone name with no label, an "X as Y" line) need
the bare similarity and take their roles from TMDB; unmatched they are dropped. Cast-list rows
(two names, orientation unknown) are matched on both sides: the side that is a TMDB cast
member is the actor, the other is the character.

Statuses: `auto` (shown), `conflict` (OCR and TMDB name different people for a key role; review),
`unverified` (OCR-only from the end crawl, where helpers are listed next to heads of department;
kept but collapsed in the UI). Manual edits (`confirmed`, `rejected`, source `manual`) are applied
by the stage and survive re-runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from amm.services.names import similarity
from amm.taxonomy.credits import CreditsTaxonomy


@dataclass
class TmdbPerson:
    id: int
    name: str
    original_name: str | None = None
    profile_path: str | None = None
    popularity: float | None = None
    gender: int | None = None
    known_for: str | None = None

    def names(self) -> list[str]:
        return [n for n in (self.name, self.original_name) if n]


@dataclass
class TmdbCredit:
    person_id: int | None  # None: a company
    role: str
    job: str
    character: str | None = None
    order: int | None = None
    credit_id: str | None = None
    company: str | None = None


@dataclass
class Merged:
    role: str
    name: str
    person: TmdbPerson | None = None
    company_id: int | None = None
    sources: set[str] = field(default_factory=set)
    character: str | None = None
    billing_order: int | None = None
    confidence: float = 0.0
    status: str = "auto"
    department: str | None = None
    ocr: list[dict[str, Any]] = field(default_factory=list)  # parsed OCR credits merged in
    tmdb: list[TmdbCredit] = field(default_factory=list)
    match_score: float | None = None
    conflict: dict[str, Any] | None = None
    song: str | None = None
    rationale: str = ""

    @property
    def key(self) -> tuple[str, str]:
        from amm.services.names import name_key

        ident = f"tmdb:{self.person.id}" if self.person else f"name:{name_key(self.name)}"
        return (ident, self.role)

    def data(self) -> dict[str, Any]:
        ev = [e for o in self.ocr for e in o.get("evidence", [])][:8]
        return {
            "rationale": self.rationale,
            "match_score": None if self.match_score is None else round(self.match_score, 1),
            "ocr": {
                "evidence": ev,
                "raw": sorted({o["raw"] for o in self.ocr}),
                "variants": sorted({v for o in self.ocr for v in o.get("variants", [])}),
                "parsers": sorted({p for o in self.ocr for p in o.get("parsers", [])}),
                "span": sorted({o["span_kind"] for o in self.ocr}),
                "first_t": min((o["t"] for o in self.ocr), default=None),
            }
            if self.ocr
            else None,
            "tmdb": [
                {"job": c.job, "character": c.character, "order": c.order, "credit_id": c.credit_id}
                for c in self.tmdb
            ]
            or None,
            "conflict": self.conflict,
            "song": self.song,
        }


@dataclass
class TmdbMovieCredits:
    people: dict[int, TmdbPerson]
    credits: list[TmdbCredit]
    companies: list[dict[str, Any]]  # {id, name, logo_path}

    def roles_of(self, pid: int) -> set[str]:
        return {c.role for c in self.credits if c.person_id == pid}


def from_tmdb_movie(movie: dict[str, Any], tax: CreditsTaxonomy) -> TmdbMovieCredits:
    people: dict[int, TmdbPerson] = {}
    credits: list[TmdbCredit] = []
    cr = movie.get("credits") or {}

    def person(x: dict[str, Any]) -> TmdbPerson:
        pid = int(x["id"])
        if pid not in people:
            people[pid] = TmdbPerson(
                pid,
                str(x.get("name") or ""),
                x.get("original_name") if x.get("original_name") != x.get("name") else None,
                x.get("profile_path"),
                x.get("popularity"),
                x.get("gender"),
                x.get("known_for_department"),
            )
        return people[pid]

    for x in cr.get("cast") or []:
        p = person(x)
        credits.append(TmdbCredit(p.id, "actor", "Actor", x.get("character") or None,
                                  x.get("order"), x.get("credit_id")))  # fmt: skip
    for x in cr.get("crew") or []:
        role = tax.tmdb_job_index.get(str(x.get("job") or "").lower())
        if role is None:
            continue
        p = person(x)
        credits.append(TmdbCredit(p.id, role, str(x.get("job")), None, None, x.get("credit_id")))
    companies = [
        {"id": c.get("id"), "name": c.get("name"), "logo_path": c.get("logo_path")}
        for c in movie.get("production_companies") or []
    ]
    return TmdbMovieCredits(people, credits, companies)


def _fmt_t(t: float | None) -> str:
    if t is None:
        return "?"
    m, s = divmod(int(t), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Merger:
    def __init__(self, tax: CreditsTaxonomy, *, max_cast: int) -> None:
        self.tax = tax
        self.max_cast = max_cast
        self.stats: dict[str, int] = {"matched": 0, "unmatched": 0, "weak_dropped": 0,
                                      "pairs_swapped": 0, "conflicts": 0}  # fmt: skip

    # -- matching -------------------------------------------------------------------------
    def best_person(
        self, names: list[str], role: str | None, tm: TmdbMovieCredits, *, bonus: bool
    ) -> tuple[TmdbPerson | None, float]:
        from amm.services.names import name_key

        best: tuple[TmdbPerson | None, float] = (None, 0.0)
        for p in tm.people.values():
            s = max((similarity(a, b) for a in names for b in p.names()), default=0.0)
            mono = name_key(p.name)
            # a one-word name inside a longer reading ("VAIGAI PUYAL VADIVELU": an honorific)
            if (
                " " not in mono
                and len(mono) >= 6
                and any(similarity(tok, p.name) >= 92 for a in names for tok in name_key(a).split())
            ):
                s = max(s, self.tax.match.accept + 2)
            if s < 60:
                continue
            if bonus and role and role in tm.roles_of(p.id):
                s += self.tax.match.accept_role_bonus
            if s > best[1]:
                best = (p, s)
        return best

    def best_company(self, name: str, tm: TmdbMovieCredits) -> tuple[dict[str, Any] | None, float]:
        best: tuple[dict[str, Any] | None, float] = (None, 0.0)
        for c in tm.companies:
            s = similarity(name, str(c.get("name") or ""))
            if s > best[1]:
                best = (c, s)
        return best

    # -- merge ----------------------------------------------------------------------------
    def merge(self, parsed: list[dict[str, Any]], tm: TmdbMovieCredits | None) -> list[Merged]:
        tax = self.tax
        acc = tax.match.accept
        out: dict[tuple[str, str], Merged] = {}

        def get(m: Merged) -> Merged:
            k = m.key
            if k in out:
                return out[k]
            out[k] = m
            return m

        for p in parsed:
            names = [p["name"], *p.get("variants", [])]
            weak = bool(p.get("weak")) or p["role"] == "unlabeled"
            if tm is None:
                if weak:
                    self.stats["weak_dropped"] += 1
                    continue
                m = get(Merged(p["role"], p["name"]))
                self._add_ocr(m, p)
                continue

            if p.get("company") or p["role"] in ("production_house", "distributor"):
                c, s = self.best_company(p["name"], tm)
                if c is not None and s >= acc:
                    m = get(Merged("production_house", str(c["name"]), company_id=c.get("id")))
                    m.match_score = s
                    self._add_ocr(m, p)
                    continue
                if weak:
                    self.stats["weak_dropped"] += 1
                    continue
                m = get(Merged(p["role"], p["name"]))
                self._add_ocr(m, p)
                continue

            if p.get("pair"):
                left, right = p["pair"]
                pl, sl = self.best_person([left], "actor", tm, bonus=True)
                pr, sr = self.best_person([right], "actor", tm, bonus=True)
                if max(sl, sr) >= acc:
                    if sr > sl:
                        person, score, char = pr, sr, left
                        self.stats["pairs_swapped"] += 1
                    else:
                        person, score, char = pl, sl, right
                    assert person is not None
                    m = get(Merged("actor", person.name, person=person))
                    m.match_score = max(m.match_score or 0.0, score)
                    m.character = m.character or char
                    self._add_ocr(m, p)
                    self.stats["matched"] += 1
                    continue
                # no TMDB match: keep the right-hand side as the actor (most cast lists put the
                # character first); flagged unverified like other OCR-only crawl credits
                m = get(Merged("actor", right))
                m.character = left
                self._add_ocr(m, p)
                self.stats["unmatched"] += 1
                continue

            role = None if p["role"] == "unlabeled" else p["role"]
            person, score = self.best_person(names, role, tm, bonus=not weak)
            if person is not None and score >= acc:
                self.stats["matched"] += 1
                roles = [role] if role else sorted(tm.roles_of(person.id))
                for r in roles:
                    m = get(Merged(r, person.name, person=person))
                    m.match_score = max(m.match_score or 0.0, score)
                    if p.get("character"):
                        m.character = m.character or p["character"]
                    self._add_ocr(m, p)
                continue
            if weak:
                self.stats["weak_dropped"] += 1
                continue
            self.stats["unmatched"] += 1
            m = get(Merged(p["role"], p["name"]))
            self._add_ocr(m, p)

        if tm is not None:
            for tc in tm.credits:
                if tc.person_id is None:
                    continue
                person = tm.people[tc.person_id]
                k = (f"tmdb:{person.id}", tc.role)
                if (
                    k not in out
                    and tc.role == "actor"
                    and tc.order is not None
                    and tc.order >= self.max_cast
                ):
                    continue
                m = get(Merged(tc.role, person.name, person=person))
                m.tmdb.append(tc)
                if tc.role == "actor":
                    m.character = tc.character or m.character
                    m.billing_order = tc.order if m.billing_order is None else m.billing_order
            for co in tm.companies:
                m = get(Merged("production_house", str(co["name"]), company_id=co.get("id")))
                m.tmdb.append(TmdbCredit(None, "production_house", "Production Company",
                                         company=str(co["name"])))  # fmt: skip

        merged = list(out.values())
        self._finish(merged, tm)
        return merged

    def _add_ocr(self, m: Merged, p: dict[str, Any]) -> None:
        m.ocr.append(p)
        if p.get("song"):
            m.song = m.song or p["song"]

    def _finish(self, merged: list[Merged], tm: TmdbMovieCredits | None) -> None:
        tax = self.tax
        conf = tax.confidence
        for m in merged:
            role = tax.role(m.role)
            m.department = role.department if role else None
            if m.ocr:
                m.sources.add("ocr")
            if m.tmdb:
                m.sources.add("tmdb")
            if m.ocr and not m.tmdb and m.person is not None:
                # OCR read a TMDB person in a role TMDB does not list: the person is confirmed
                m.sources.add("tmdb_person")
            ocr_t = min((o["t"] for o in m.ocr), default=None)
            spans = {o["span_kind"] for o in m.ocr}
            llm_agrees = any({"llm", "rules"} <= set(o.get("parsers", [])) for o in m.ocr)
            labels = sorted({e.get("label") or "" for o in m.ocr for e in o.get("evidence", [])})
            raw = m.ocr[0]["raw"] if m.ocr else None
            jobs = ", ".join(sorted({c.job for c in m.tmdb}))
            if m.ocr and m.tmdb:
                m.confidence = conf.both
                m.rationale = (
                    f"Read on a credit card at {_fmt_t(ocr_t)} ({raw!r}"
                    + (f", label {labels[-1]!r}" if labels and labels[-1] else ", no label")
                    + f") and listed by TMDB as {jobs}"
                    + (f" (name match {m.match_score:.0f})" if m.match_score else "")
                )
            elif m.tmdb:
                m.confidence = conf.tmdb_only
                m.rationale = f"Listed by TMDB as {jobs}; not read on a credit card"
            else:
                labeled = any(e.get("label") for o in m.ocr for e in o.get("evidence", []))
                base = conf.ocr_base if labeled else conf.ocr_unlabeled
                if llm_agrees:
                    base += conf.ocr_llm_bonus
                if m.person is not None:
                    base += 0.1
                m.confidence = round(min(0.9, base), 3)
                if spans <= {"end_credits"} and m.person is None:
                    m.status = "unverified"
                    m.confidence = round(m.confidence * 0.7, 3)
                m.rationale = (
                    f"Read on a credit card at {_fmt_t(ocr_t)} ({raw!r}"
                    + (f", label {labels[-1]!r}" if labels and labels[-1] else "")
                    + ")"
                    + (
                        "; the person is on TMDB but not in this role"
                        if m.person is not None
                        else "; not found on TMDB"
                        if tm is not None
                        else "; TMDB not consulted"
                    )
                )
        # billing: TMDB order first, then OCR order of appearance
        actors = [m for m in merged if m.role == "actor"]
        ocr_rank = sorted((m for m in actors if m.ocr), key=lambda m: min(o["t"] for o in m.ocr))
        for i, m in enumerate(ocr_rank):
            if m.billing_order is None:
                m.billing_order = 1000 + i  # after TMDB's order, in on-screen order

        # conflicts: a key role where the cards and TMDB name different people. End-crawl
        # readings count too, but only when TMDB's person is read nowhere on the cards
        if tm is None:
            return
        for key_role in tax.conflicts.key_roles:
            in_role = [m for m in merged if m.role == key_role]
            tmdb_side = [m for m in in_role if m.tmdb]
            ocr_only = [m for m in in_role if m.ocr and not m.tmdb]
            if not tmdb_side or not ocr_only:
                continue
            tmdb_read = [m for m in tmdb_side if m.ocr]
            if tmdb_read:
                # TMDB's person is also on the cards: the extra OCR names are additional credits
                # (co-directors, several producers), not a disagreement
                continue
            note = {
                "role": key_role,
                "ocr": [m.name for m in ocr_only],
                "tmdb": [m.name for m in tmdb_side],
                "note": "the credit cards and TMDB name different people",
            }
            for m in ocr_only + tmdb_side:
                m.status = "conflict"
                m.conflict = note
                self.stats["conflicts"] += 1


def title_on_cards(
    cards: list[dict[str, Any]], titles: list[str], min_ratio: float
) -> dict[str, Any] | None:
    """The card where the film's title is read largest (the title card), or None."""
    from rapidfuzz import fuzz

    from amm.services.credits_ocr import norm_text

    keys = [norm_text(t) for t in titles if t]
    best: tuple[float, dict[str, Any], dict[str, Any], float] | None = None
    for c in cards:
        for ln in c["lines"]:
            t = norm_text(ln["text"])
            if not t:
                continue
            r = max((fuzz.ratio(t, k) for k in keys), default=0.0)
            if r < min_ratio:
                continue
            score = ln["h"] * (r / 100)
            if best is None or score > best[3]:
                best = (r, c, ln, score)
    if best is None:
        return None
    r, c, ln, _ = best
    return {
        "start_s": c["start_s"],
        "end_s": c["end_s"],
        "text": ln["text"],
        "ratio": r,
        "height": ln["h"],
        "card": c["idx"],
    }
