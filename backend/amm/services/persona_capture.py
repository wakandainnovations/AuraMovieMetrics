"""Keep what personas derive from post text past the text's life (P23b).

AuraSocialMediaService deletes a post's text after 28 days and keeps its labels and metadata
(sentiment, intent, author type, region, topic, engagement). Persona traits that come from the
text (names linked, keyword themes and emotions, sub-audience keyword rules, LLM tags, word
count, lexicon polarity, coordinated-burst membership) would vanish with it. So every build,
and a daily capture job between monthly builds, stores those derived signals in
`persona_post_signals` (our schema). A later build reads them back for posts whose text is
gone. The text itself is never stored.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, null, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from amm.db.models import PersonaPostSignal
from amm.services.persona_signals import Burst
from amm.services.persona_source import Post
from amm.taxonomy.personas import PersonaTaxonomy
from amm.taxonomy.social import SocialTaxonomy

# Bump when the code that derives signals from text changes meaning.
EXTRACTOR_CODE = "1"
KEEP_KINDS = ("opinion", "fan", "rival", "burst")


def extractor_hash(tax: PersonaTaxonomy, soc: SocialTaxonomy) -> str:
    """The rules a signal was made with: theme / segment keywords, people config, emotion terms."""
    spec = {
        "code": EXTRACTOR_CODE,
        "themes": [(t.id, t.keywords) for t in tax.themes],
        "segments": [(s.id, [r.keywords for r in s.rules]) for s in tax.segments],
        "people": tax.people.model_dump(),
        "emotions": soc.emotions,
    }
    return hashlib.sha1(json.dumps(spec, sort_keys=True, default=str).encode()).hexdigest()[:12]


def load_stored(sf: sessionmaker[Session]) -> dict[str, PersonaPostSignal]:
    with sf() as s:
        rows = s.scalars(select(PersonaPostSignal)).all()
        for r in rows:
            s.expunge(r)
    return {r.uid: r for r in rows}


def apply_stored(posts: Sequence[Post], stored: dict[str, PersonaPostSignal]) -> dict[str, Any]:
    """Give text-less posts the signals captured while their text existed. Call after classify
    and polarity, before keyword evidence and linking."""
    used = lost = with_text = 0
    for p in posts:
        if p.kind not in ("opinion", "fan"):
            continue
        if p.text:
            with_text += 1
            continue
        row = stored.get(p.uid)
        if row is None:
            lost += 1
            continue
        used += 1
        p.from_capture = True
        p.kw = dict(row.kw or {})
        p.tags = dict(row.tags or {})
        p.stored_words = row.words
        p.text_people = dict(row.people or {})
        if p.polarity is None and row.text_polarity is not None:
            p.polarity, p.polarity_source = row.text_polarity, "lexicon (captured)"
    return {"with_text": with_text, "from_capture": used, "text_lost_uncaptured": lost}


def restore_bursts(
    posts: Sequence[Post], stored: dict[str, PersonaPostSignal], live: list[Burst]
) -> list[Burst]:
    """Bursts found while the text existed, for posts whose text is gone. Merged with the live
    ones (same key = same cluster)."""
    keys = {b.key for b in live}
    groups: dict[str, list[Post]] = defaultdict(list)
    meta: dict[str, dict[str, Any]] = {}
    for p in posts:
        if not p.from_capture or p.kind != "opinion":
            continue
        row = stored.get(p.uid)
        b = row.burst if row is not None else None
        if not b:
            continue
        p.kind = "burst"
        p.flags.append("burst")
        if b["key"] in keys:
            continue
        groups[b["key"]].append(p)
        meta[b["key"]] = b
    out = list(live)
    for k, ps in groups.items():
        m = meta[k]
        out.append(Burst(str(m["target"]), int(m["direction"]), ps, float(m["low"])))
    out.sort(key=lambda b: -len(b.posts))
    return out


def save(
    sf: sessionmaker[Session], posts: Sequence[Post], bursts: Sequence[Burst], extractor: str
) -> int:
    """Upsert the signals of every opinion / fan post that still has its text."""
    in_burst = {p.uid: b.stored() for b in bursts for p in b.posts}
    rows = [
        {
            "uid": p.uid,
            "platform": p.platform,
            "posted_at": p.at,
            "entity": p.entity,
            "extractor": extractor,
            "words": p.words,
            "text_polarity": p.polarity if p.polarity_source == "lexicon" else None,
            "people": p.text_people,
            "kw": p.kw,
            "tags": p.tags,
            "burst": in_burst.get(p.uid, null()),  # SQL NULL, not JSON null
        }
        for p in posts
        if p.text and p.kind in KEEP_KINDS
    ]
    if not rows:
        return 0
    with sf.begin() as s:
        for i in range(0, len(rows), 2000):
            stmt = insert(PersonaPostSignal).values(rows[i : i + 2000])
            stmt = stmt.on_conflict_do_update(
                index_elements=["uid"],
                set_={
                    c: stmt.excluded[c]
                    for c in (
                        "posted_at",
                        "entity",
                        "extractor",
                        "words",
                        "text_polarity",
                        "people",
                        "kw",
                        "tags",
                        "burst",
                    )
                }
                | {"captured_at": func.now()},
            )
            s.execute(stmt)
    return len(rows)
