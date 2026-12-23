"""The ridge fit shared by the per-persona fits (P25) and the Whistle calibration."""

from __future__ import annotations

from typing import Any

import numpy as np

from amm.taxonomy.persona_rating import PersonaRatingTaxonomy

Array = np.ndarray[Any, Any]


def _penalty(X: Array, w: Array, films: float) -> Array:
    """Ridge strength per term: `films` average films' worth of its own spread."""
    return np.asarray(films * (w[:, None] * X * X).sum(0) / max(float(w.sum()), 1e-9))


def fit_rating(X: Array, y: Array, w: Array, d: Array, cfg: PersonaRatingTaxonomy) -> Array:
    """argmin Σ w (y - X b)² + λ (b - d)², 0 ≤ b ≤ max. A term that is always 0 stays put."""
    lam = _penalty(X, w, cfg.fit.ridge_films)
    H = (w[:, None] * X).T @ X + np.diag(lam)
    g = (w[:, None] * X).T @ y + lam * d
    b = d.copy()
    live = np.diag(H) > 1e-12
    for _ in range(500):
        old = b.copy()
        for k in np.flatnonzero(live):
            r = g[k] - H[k] @ b + H[k, k] * b[k]
            b[k] = min(cfg.max_weight, max(0.0, r / H[k, k]))
        if float(np.abs(b - old).max(initial=0.0)) < 1e-9:
            break
    return b
