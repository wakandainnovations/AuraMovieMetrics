"""Observed audience reception per target (P18, PLAN.md §7.3). Pure.

For every target with links (the film, segments, aspects, scenes, songs, characters, lines):

- `volume`: posts, the weighted volume Σ confidence x reception weight x engagement weight, and
  `buzz` = that volume's share among the targets of the same type (percent).
- `sentiment`: positive / neutral / negative counts and weights, `readme_score` (the
  AuraSocialMediaService README formula: % positive x mean positive score / 100), `net`
  (-100..100) and `approval` (0-100: weighted mean polarity, shrunk towards the film's own approval
  with `shrink_k` pseudo-posts), plus `approval_engaged` (the same weighted by engagement).
- `emotions`: the emotion-family mix of the linked posts' text (lexicon).
- `engagement`: summed likes / comments / shares / views.
- `time`: weighted posts per day around the release and the share in each phase.
- `platforms`, `methods`, and the best few posts as samples.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from typing import Any

from amm.services.social_link import Link, Post
from amm.taxonomy.social import SocialTaxonomy


def _pos_score(p: Post, pol: float) -> float:
    """The 0-100 positivity behind a positive post (the analyser's score when it has one)."""
    s = p.sentiment.get("score")
    if p.sentiment.get("source") == "analyser" and isinstance(s, (int, float)):
        return float(s)
    return 50.0 + 50.0 * pol


def _day(p: Post, release: date | None) -> int | None:
    if release is None or p.posted_at is None:
        return None
    return (p.posted_at.date() - release).days


def aggregate(
    links: Sequence[Link],
    posts: dict[str, Post],
    tax: SocialTaxonomy,
    release: date | None,
    labels: dict[tuple[str, str], str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Reception per target, keyed "<type>:<key>"."""
    k = tax.sentiment.shrink_k
    tp = tax.time_profile
    groups: dict[tuple[str, str], list[Link]] = defaultdict(list)
    for lk in links:
        groups[lk.target].append(lk)

    def _one(ls: list[Link], prior: float | None) -> dict[str, Any]:
        n = 0
        vol = 0.0
        sw = sw_eng = acc = acc_eng = 0.0
        cnt = {"positive": 0, "neutral": 0, "negative": 0}
        wcnt = {"positive": 0.0, "neutral": 0.0, "negative": 0.0}
        pos_w = pos_sum = lab_w = 0.0
        emo: dict[str, float] = defaultdict(float)
        eng: dict[str, int] = defaultdict(int)
        days: dict[int, float] = defaultdict(float)
        plat: dict[str, float] = defaultdict(float)
        meth: dict[str, int] = defaultdict(int)
        seen: set[str] = set()
        for lk in ls:
            p = posts.get(lk.post_key)
            if p is None:
                continue
            meth[lk.method] += 1
            if p.key in seen:
                continue
            seen.add(p.key)
            n += 1
            w = lk.confidence * p.weight
            vol += w * p.eng_weight
            plat[p.platform] += w
            for kk, v in p.engagement.items():
                eng[kk] += int(v or 0)
            d = _day(p, release)
            if d is not None:
                days[d] += w
            sent = lk.sentiment or p.sentiment
            pol = sent.get("polarity") if sent else None
            if isinstance(pol, (int, float)) and w > 0:
                sc = float(sent.get("confidence") or 1.0)
                ws = w * sc
                sw += ws
                sw_eng += ws * p.eng_weight
                acc += ws * (pol + 1) / 2
                acc_eng += ws * p.eng_weight * (pol + 1) / 2
                bucket = "positive" if pol > 0.15 else "negative" if pol < -0.15 else "neutral"
                cnt[bucket] += 1
                wcnt[bucket] += ws
                lab_w += ws
                if bucket == "positive":
                    pos_w += ws
                    pos_sum += ws * _pos_score(p, float(pol))
            for fam, share in p.emotions.items():
                emo[fam] += w * share
        raw = 100.0 * acc / sw if sw > 0 else None
        if sw > 0 or prior is not None:
            pr = prior if prior is not None else 50.0
            approval: float | None = 100.0 * (acc + k * pr / 100.0) / (sw + k) if sw > 0 else None
        else:
            approval = None
        pct_pos = 100.0 * pos_w / lab_w if lab_w > 0 else None
        mean_pos = pos_sum / pos_w if pos_w > 0 else None
        readme = (
            pct_pos * mean_pos / 100.0 if pct_pos is not None and mean_pos is not None else None
        )
        net = 100.0 * (wcnt["positive"] - wcnt["negative"]) / lab_w if lab_w > 0 else None
        etot = sum(emo.values())
        # time profile
        series = [
            {"day": d, "posts": round(days.get(d, 0.0), 2)}
            for d in range(-tp.days_before, tp.days_after + 1)
        ]
        tot_days = sum(days.values())
        phases = {
            name: round(100.0 * sum(v for d, v in days.items() if lo <= d <= hi) / tot_days, 1)
            if tot_days > 0
            else None
            for name, (lo, hi) in tp.phases.items()
        }
        peak_day = max(days, key=lambda d: days[d]) if days else None
        return {
            "volume": {
                "posts": n,
                "weighted": round(vol, 2),
                "labelled": round(lab_w, 2),
                "labelled_n": sum(cnt.values()),
            },
            "sentiment": {
                "counts": cnt,
                "weights": {kk: round(v, 2) for kk, v in wcnt.items()},
                "pct_positive": _r(pct_pos),
                "mean_positive_score": _r(mean_pos),
                "readme_score": _r(readme),
                "net": _r(net),
                "approval_raw": _r(raw),
                "approval": _r(approval),
                "approval_engaged": _r(100.0 * acc_eng / sw_eng if sw_eng > 0 else None),
                "prior": _r(prior),
                "shrink_k": k,
            },
            "emotions": {
                f: round(v / etot, 3) for f, v in sorted(emo.items(), key=lambda kv: -kv[1])[:6]
            }
            if etot > 0
            else {},
            "engagement": dict(eng),
            "time": {"series": series, "phases": phases, "peak_day": peak_day},
            "platforms": {kk: round(v, 2) for kk, v in sorted(plat.items(), key=lambda kv: -kv[1])},
            "methods": dict(meth),
        }

    out: dict[str, dict[str, Any]] = {}
    film_key = ("movie", "film")
    film = _one(groups.get(film_key, []), None)
    prior = film["sentiment"]["approval_raw"]
    out["movie:film"] = {**film, "type": "movie", "key": "film", "label": "The film"}
    for (ttype, tkey), ls in groups.items():
        if (ttype, tkey) == film_key:
            continue
        r = _one(ls, prior)
        out[f"{ttype}:{tkey}"] = {
            **r,
            "type": ttype,
            "key": tkey,
            "label": (labels or {}).get((ttype, tkey), tkey),
        }
    # buzz: share of weighted volume within the type
    tot: dict[str, float] = defaultdict(float)
    for r in out.values():
        tot[r["type"]] += r["volume"]["weighted"]
    for r in out.values():
        t = tot[r["type"]]
        r["volume"]["buzz"] = round(100.0 * r["volume"]["weighted"] / t, 2) if t > 0 else None
    return out


def samples(
    links: Sequence[Link], posts: dict[str, Post], target: tuple[str, str], n: int
) -> list[dict[str, Any]]:
    """The best `n` linked posts of a target: confident, weighted, engaged, with text first."""
    ls = [lk for lk in links if lk.target == target and lk.post_key in posts]
    ls.sort(
        key=lambda lk: (
            -(bool(posts[lk.post_key].text) and posts[lk.post_key].kind != "video"),
            -(lk.confidence * max(posts[lk.post_key].weight, 0.05) * posts[lk.post_key].eng_weight),
        )
    )
    out = []
    seen: set[str] = set()
    for lk in ls:
        if lk.post_key in seen:
            continue
        seen.add(lk.post_key)
        out.append(post_view(posts[lk.post_key], lk))
        if len(out) >= n:
            break
    return out


def post_view(p: Post, lk: Link | None = None) -> dict[str, Any]:
    sent = (lk.sentiment if lk and lk.sentiment else None) or p.sentiment
    return {
        "key": p.key,
        "platform": p.platform,
        "kind": p.kind,
        "posted_at": p.posted_at.isoformat() if p.posted_at else None,
        "text": (p.text or None) and p.text[:500],
        "author": p.author,
        "permalink": p.permalink,
        "intent": p.intent,
        "weight": p.weight,
        "engagement": p.engagement,
        "sentiment": {kk: sent.get(kk) for kk in ("label", "polarity", "score", "source")}
        if sent
        else None,
        "link": {"method": lk.method, "confidence": lk.confidence, "evidence": lk.evidence}
        if lk
        else None,
        "data": {
            kk: v
            for kk, v in p.data.items()
            if kk in ("subject", "detail", "polarity", "post_count")
        },
    }


def _r(x: float | None, nd: int = 1) -> float | None:
    return None if x is None else round(float(x), nd)
