"""TMDB v3 client: rate-limited, retried, cached on disk; images cached locally.

* Auth: the v4 read-access token (`TMDB_API_READ_ACCESS_TOKEN`, env/.env or AuraPredictor's
  secrets file) as a Bearer header. It is never logged and never stored with the responses.
* Rate limit: at most `rate_per_s` requests per second across threads (TMDB allows ~50/s); a 429
  is retried after its `Retry-After`, 5xx and network errors with backoff.
* Cache: every GET is stored as `<cache_dir>/api/<sha>.json` (`{"request", "fetched_at",
  "data"}`) and reused for `ttl_days`. With `offline=True` only the cache is read and a miss
  raises `TmdbMiss`: the recorded test fixtures are such a cache, so tests never call TMDB.
* Images: `image(path, size)` downloads `https://image.tmdb.org/t/p/<size><path>` once into
  `<cache_dir>/images/<size>/` and returns the local file (None offline or on failure).
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

API = "https://api.themoviedb.org/3"
IMAGES = "https://image.tmdb.org/t/p"
_SAFE_IMG = re.compile(r"^/[A-Za-z0-9_\-]+\.(?:jpg|jpeg|png|webp)$")
SIZES = frozenset({"w92", "w154", "w185", "w300", "w342", "w500", "w780", "h632", "original"})


class TmdbError(RuntimeError):
    pass


class TmdbMiss(TmdbError):
    """Offline mode and the request is not in the cache."""


class TmdbUnavailable(TmdbError):
    """No token configured."""


class _Limiter:
    def __init__(self, rate_per_s: float) -> None:
        self.interval = 1.0 / max(rate_per_s, 0.1)
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            time.sleep(delay)


def request_key(path: str, params: dict[str, Any]) -> str:
    blob = json.dumps({"path": path, "params": {k: params[k] for k in sorted(params)}},
                      sort_keys=True, ensure_ascii=False)  # fmt: skip
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


class TmdbClient:
    def __init__(
        self,
        token: str | None,
        cache_dir: Path,
        *,
        rate_per_s: float = 20.0,
        timeout_s: float = 20.0,
        ttl_days: float = 30.0,
        offline: bool = False,
        max_retries: int = 4,
    ) -> None:
        if not token and not offline:
            raise TmdbUnavailable("TMDB_API_READ_ACCESS_TOKEN is not set")
        self._token = token
        self.cache_dir = cache_dir
        self.offline = offline
        self.ttl_s = ttl_days * 86400
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self._limiter = _Limiter(rate_per_s)
        self._client: Any = None
        self.stats = {"requests": 0, "cache_hits": 0, "retries": 0, "images": 0}

    # -- http ---------------------------------------------------------------------------------
    def _http(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.Client(
                timeout=self.timeout_s,
                headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"},
                follow_redirects=True,
            )
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        f = self.cache_dir / "api" / f"{request_key(path, params)}.json"
        if f.is_file():
            try:
                doc = json.loads(f.read_text("utf-8"))
                age = time.time() - float(doc.get("fetched_ts", 0))
                if self.offline or age < self.ttl_s:
                    self.stats["cache_hits"] += 1
                    data: dict[str, Any] = doc["data"]
                    return data
            except (OSError, json.JSONDecodeError, KeyError):
                pass
        if self.offline:
            raise TmdbMiss(f"no recorded TMDB response for {path} {params}")
        data = self._fetch(path, params)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "request": {"path": path, "params": params},
                    "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "fetched_ts": time.time(),
                    "data": data,
                },
                ensure_ascii=False,
            )
        )
        tmp.replace(f)
        return data

    def _fetch(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        import httpx

        delay = 1.0
        for attempt in range(self.max_retries + 1):
            self._limiter.wait()
            self.stats["requests"] += 1
            try:
                r = self._http().get(API + path, params=params)
            except httpx.HTTPError as exc:
                if attempt >= self.max_retries:
                    raise TmdbError(f"TMDB {path}: {type(exc).__name__}") from exc
                self.stats["retries"] += 1
                time.sleep(delay)
                delay = min(delay * 2, 30)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt >= self.max_retries:
                    raise TmdbError(f"TMDB {path}: HTTP {r.status_code}")
                self.stats["retries"] += 1
                wait = float(r.headers.get("Retry-After") or delay)
                time.sleep(min(wait, 60))
                delay = min(delay * 2, 30)
                continue
            if r.status_code == 401:
                raise TmdbUnavailable("TMDB rejected the token (401)")
            if r.status_code == 404:
                raise TmdbError(f"TMDB {path}: not found")
            if r.status_code >= 400:
                raise TmdbError(f"TMDB {path}: HTTP {r.status_code}")
            data: dict[str, Any] = r.json()
            return data
        raise TmdbError(f"TMDB {path}: retries exhausted")  # pragma: no cover

    # -- endpoints ----------------------------------------------------------------------------
    def search_movie(
        self, query: str, *, year: int | None = None, language: str = "en-US"
    ) -> list[dict[str, Any]]:
        data = self.get(
            "/search/movie",
            {
                "query": query,
                "primary_release_year": year,
                "include_adult": "false",
                "language": language,
            },
        )
        return list(data.get("results") or [])

    def movie(self, tmdb_id: int, *, image_languages: str = "en,null") -> dict[str, Any]:
        return self.get(
            f"/movie/{int(tmdb_id)}",
            {
                "append_to_response": "credits,keywords,images,release_dates",
                "include_image_language": image_languages,
                "language": "en-US",
            },
        )

    def find_imdb(self, imdb_id: str) -> int | None:
        """The TMDB movie id of an IMDb title id, or None."""
        data = self.get(f"/find/{imdb_id}", {"external_source": "imdb_id"})
        hits = data.get("movie_results") or []
        return int(hits[0]["id"]) if hits else None

    def movie_brief(self, tmdb_id: int) -> dict[str, Any]:
        """Details and keywords only (no credits or images): the overview for P24's tagging."""
        return self.get(
            f"/movie/{int(tmdb_id)}", {"append_to_response": "keywords", "language": "en-US"}
        )

    def person(self, person_id: int) -> dict[str, Any]:
        return self.get(f"/person/{int(person_id)}", {"language": "en-US"})

    # -- images -------------------------------------------------------------------------------
    def image(self, path: str | None, size: str) -> Path | None:
        """The cached local file for a TMDB image path (downloaded once)."""
        if not path or not _SAFE_IMG.match(path) or size not in SIZES:
            return None
        f = self.cache_dir / "images" / size / path.lstrip("/")
        if f.is_file() and f.stat().st_size > 0:
            return f
        if self.offline:
            return None
        import httpx

        self._limiter.wait()
        try:
            r = httpx.get(f"{IMAGES}/{size}{path}", timeout=self.timeout_s, follow_redirects=True)
        except httpx.HTTPError:
            return None
        if r.status_code != 200 or not r.content:
            return None
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f.suffix + ".tmp")
        tmp.write_bytes(r.content)
        tmp.replace(f)
        self.stats["images"] += 1
        return f


def image_cache_dir(data_dir: Path) -> Path:
    return data_dir / "_cache" / "tmdb"


def safe_image_file(cache_dir: Path, size: str, name: str) -> Path | None:
    """The cached image file for an API request, or None (validates size + file name)."""
    if size not in SIZES or not _SAFE_IMG.match("/" + name):
        return None
    f = (cache_dir / "images" / size / name).resolve()
    root = (cache_dir / "images").resolve()
    if root not in f.parents or not f.is_file():
        return None
    return f
