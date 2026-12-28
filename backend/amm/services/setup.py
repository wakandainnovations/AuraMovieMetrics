"""First-run set-up: which models are on this machine, downloading them, and the checklist the
Settings page and `amm models` show. The catalogue is `amm/ml/models.yaml`.

A download runs in a child process (`amm models download`), one model at a time, so the web server
never imports the ML stack, and progress is how much the model's folders have grown.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from collections import deque
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

from amm.core.config import Settings
from amm.core.db import db_status
from amm.core.system import device_status, disk_status, ffmpeg_status

CATALOG = Path(__file__).resolve().parents[1] / "ml" / "models.yaml"


class HfFiles(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str
    files: list[str]
    cache: Literal["hub", "models"] = "hub"  # the HF cache, or $AMM_MODEL_DIR/hf
    weights: bool = False  # also model.safetensors or pytorch_model.bin, whichever was fetched


class ModelEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    title: str
    used_for: str
    licence: str
    commercial: bool = True
    size_mb: int
    profiles: list[str]
    platform: Literal["any", "apple"] = "any"
    hf: HfFiles | None = None
    local: list[str] = []


@lru_cache
def catalog() -> dict[str, ModelEntry]:
    data = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    return {m["id"]: ModelEntry(**m) for m in data["models"]}


def applicable() -> list[ModelEntry]:
    apple = bool(device_status()["mps_capable"])
    return [m for m in catalog().values() if m.platform == "any" or apple]


def _hf_cache(m: HfFiles, settings: Settings) -> Path:
    if m.cache == "models":
        return settings.amm_model_dir / "hf"
    from huggingface_hub.constants import HF_HUB_CACHE

    return Path(HF_HUB_CACHE)


def is_present(m: ModelEntry, settings: Settings) -> bool:
    if not all((settings.amm_model_dir / f).is_file() for f in m.local):
        return False
    if m.hf is None:
        return True
    from huggingface_hub import try_to_load_from_cache

    cache = _hf_cache(m.hf, settings)
    repo = m.hf.repo

    def have(name: str) -> bool:
        return isinstance(try_to_load_from_cache(repo, name, cache_dir=cache), str)

    ok = all(have(f) for f in m.hf.files)
    if m.hf.weights:
        ok = ok and (have("model.safetensors") or have("pytorch_model.bin"))
    return ok


def download(m: ModelEntry, settings: Settings) -> None:
    """Fetch one model where its stage looks for it. Safe to repeat."""
    d = settings.amm_model_dir
    if m.hf is not None:
        from huggingface_hub import snapshot_download

        patterns = [*m.hf.files, *(["*.json", "*.txt", "pytorch_model.bin"]
                                   if m.hf.weights else [])]  # fmt: skip
        snapshot_download(
            m.hf.repo, allow_patterns=patterns, cache_dir=str(_hf_cache(m.hf, settings))
        )
    if m.id == "insightface":
        from amm.ml.faces import _ensure_weights

        _ensure_weights(d)
    elif m.id == "panns":
        from amm.ml.audioset import ensure_panns_weights

        ensure_panns_weights(d)
    elif m.id == "essentia":
        from amm.ml.essentia_music import ensure_models

        ensure_models(d)
    elif m.id == "aesthetic":
        from amm.ml.aesthetic import ensure_head

        ensure_head(d)
    elif m.id == "light-asd":
        from amm.ml.active_speaker import ensure_weights

        ensure_weights(d)
    elif m.id == "hsemotion":
        from amm.ml.emotion import ensure_hse_weights

        for name in ("enet_b2_8", "enet_b0_8_va_mtl"):
            ensure_hse_weights(d, name)
    elif m.id == "rtmo":
        from amm.ml.pose import ensure_model

        ensure_model(d)


def _watched_dirs(m: ModelEntry, settings: Settings) -> list[Path]:
    out = {settings.amm_model_dir / f.split("/", 1)[0] for f in m.local}
    if m.hf is not None:
        cache = _hf_cache(m.hf, settings)
        out |= {cache / f"models--{m.hf.repo.replace('/', '--')}", cache / "blobs"}
    return list(out)


def _size(dirs: list[Path]) -> int:
    total = 0
    for d in dirs:
        for p in d.rglob("*") if d.is_dir() else ():
            try:
                if not p.is_symlink() and p.is_file():
                    total += p.stat().st_size
            except OSError:  # a part file renamed while we look
                continue
    return total


class Installer:
    """Downloads queued models one after another; `state()` is what the UI polls."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._queue: deque[str] = deque()
        self._current: str | None = None
        self._progress = 0.0
        self._errors: dict[str, str] = {}
        self._child: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None

    def start(self, ids: list[str], settings: Settings) -> None:
        with self._lock:
            for i in ids:
                self._errors.pop(i, None)
                if i != self._current and i not in self._queue:
                    self._queue.append(i)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, args=(settings,), daemon=True, name="model-installer"
                )
                self._thread.start()

    def cancel(self) -> None:
        with self._lock:
            self._queue.clear()
            child = self._child
        if child is not None and child.poll() is None:
            child.terminate()

    def state(self, model_id: str) -> dict[str, Any]:
        with self._lock:
            if model_id == self._current:
                return {"status": "downloading", "progress": round(self._progress, 3)}
            if model_id in self._queue:
                return {"status": "queued"}
            if model_id in self._errors:
                return {"status": "failed", "error": self._errors[model_id]}
        return {}

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._current is not None or bool(self._queue)

    @staticmethod
    def command(model_id: str) -> list[str]:
        return [sys.executable, "-m", "amm.cli", "models", "download", model_id]

    def _run(self, settings: Settings) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._current = None
                    self._thread = None
                    return
                self._current = model_id = self._queue.popleft()
                self._progress = 0.0
            error = None
            try:
                error = self._one(catalog()[model_id], settings)
            except Exception as exc:
                error = str(exc)
            with self._lock:
                self._child = None
                if error:
                    self._errors[model_id] = error

    def _one(self, m: ModelEntry, settings: Settings) -> str | None:
        dirs = _watched_dirs(m, settings)
        before = _size(dirs)
        child = subprocess.Popen(
            self.command(m.id), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
        )
        tail: deque[str] = deque(maxlen=20)
        assert child.stderr is not None
        err = child.stderr
        drain = threading.Thread(target=lambda: tail.extend(err), daemon=True)
        drain.start()
        with self._lock:
            self._child = child
        while child.poll() is None:
            grown = _size(dirs) - before
            with self._lock:
                self._progress = min(0.99, max(0.0, grown / (m.size_mb * 1e6)))
            time.sleep(0.5)
        drain.join(timeout=2)
        if child.returncode == 0:
            return None
        if child.returncode < 0:
            return "Stopped"
        lines = [x.strip() for x in tail if x.strip()]
        return (lines[-1] if lines else f"download failed (exit {child.returncode})")[:300]


installer = Installer()


def models_status(settings: Settings) -> list[dict[str, Any]]:
    out = []
    for m in applicable():
        present = is_present(m, settings)
        state = installer.state(m.id)
        if present and state.get("status") == "failed":
            state = {}
        out.append(
            {
                "id": m.id,
                "title": m.title,
                "used_for": m.used_for,
                "licence": m.licence,
                "commercial": m.commercial,
                "size_mb": m.size_mb,
                "profiles": m.profiles,
                "status": state.get("status") or ("ready" if present else "missing"),
                "progress": state.get("progress"),
                "error": state.get("error"),
            }
        )
    return out


def checklist(settings: Settings) -> dict[str, Any]:
    """The first-run checklist. `required` items must be ok before a film can be analysed."""
    db, ff, disk = db_status(settings), ffmpeg_status(), disk_status(settings.amm_data_dir)
    have = settings.secret_presence()
    models = models_status(settings)
    missing = [m for m in models if m["status"] != "ready" and "standard" in m["profiles"]]
    claude = settings.amm_llm_provider == "claude"
    items: list[dict[str, Any]] = [
        {
            "id": "ffmpeg",
            "title": "ffmpeg",
            "required": True,
            "ok": bool(ff["ok"]),
            "detail": f"Version {ff['ffmpeg']['version']}" if ff["ok"]
            else "Reads and converts the film. It is not installed.",
            "fix": None if ff["ok"] else ff["install_hint"],
        },
        {
            "id": "database",
            "title": "Database",
            "required": True,
            "ok": bool(db.get("ok") and db.get("migration_revision")),
            "detail": "Connected, tables are in place"
            if db.get("ok") and db.get("migration_revision")
            else "Connected, but the tables are not created yet" if db.get("ok")
            else "Cannot connect to Postgres. Set AURA_DB_URL in .env and start Postgres.",
            "fix": None if db.get("migration_revision") else "make migrate" if db.get("ok")
            else None,
        },
        {
            "id": "disk",
            "title": "Disk space",
            "required": True,
            "ok": bool(disk["ok"]),
            "detail": f"{disk['free_gb']:.0f} GB free at {disk['path']}. "
                      "A film takes 5 to 10 GB.",
            "fix": None if disk["ok"] else "Free some space, or point AMM_DATA_DIR at another disk",
        },
        {
            "id": "llm",
            "title": "Claude API key" if claude else "Language model",
            "required": False,
            "ok": have["ANTHROPIC_API_KEY"] if claude else settings.amm_llm_provider != "none",
            "detail": "Translates dialogue, reads scenes and writes the report"
            + ("" if not claude or have["ANTHROPIC_API_KEY"]
               else ". Without it those parts are skipped or simpler"),
            "fix": None if not claude or have["ANTHROPIC_API_KEY"]
            else "Add ANTHROPIC_API_KEY to .env",
        },
        {
            "id": "tmdb",
            "title": "TMDB token",
            "required": False,
            "ok": have["TMDB_API_READ_ACCESS_TOKEN"],
            "detail": "Cast photos, so faces get names, and the poster",
            "fix": None if have["TMDB_API_READ_ACCESS_TOKEN"]
            else "Add TMDB_API_READ_ACCESS_TOKEN to .env",
        },
        {
            "id": "hf",
            "title": "Hugging Face token",
            "required": False,
            "ok": have["HF_TOKEN"],
            "detail": "Optional: a more exact split of who speaks when. "
                      "WeSpeaker is used without it",
            "fix": None if have["HF_TOKEN"]
            else "Add HF_TOKEN to .env and accept the pyannote terms",
        },
        {
            "id": "models",
            "title": "Models",
            "required": False,
            "ok": not missing,
            "detail": "All models for the standard profile are on this machine" if not missing
            else f"{len(missing)} to download "
                 f"({sum(m['size_mb'] for m in missing) / 1000:.1f} GB). "
                 "Otherwise the first film downloads them as it goes",
            "fix": None,
        },
    ]  # fmt: skip
    return {
        "ready": all(i["ok"] for i in items if i["required"]),
        "complete": all(i["ok"] for i in items if i["id"] != "hf"),
        "items": items,
        "models": models,
        "downloading": installer.busy,
    }
