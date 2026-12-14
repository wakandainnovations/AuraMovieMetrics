from __future__ import annotations

import platform
from typing import Any

import fastapi
import sqlalchemy
from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from amm import __version__
from amm.core.config import Settings, get_settings
from amm.core.db import db_status
from amm.core.system import device_status, disk_status, ffmpeg_status
from amm.taxonomy import load_emotions, load_scene_types

router = APIRouter(tags=["system"])


def collect_health(settings: Settings) -> dict[str, Any]:
    db = db_status(settings)
    ffmpeg = ffmpeg_status()
    disk = disk_status(settings.amm_data_dir)
    migrated = bool(db.get("ok") and db.get("migration_revision"))
    checks = {
        "db": bool(db.get("ok")),
        "migrations": migrated,
        "ffmpeg": bool(ffmpeg["ok"]),
        "disk": bool(disk["ok"]),
    }
    return {
        "status": "ok" if all(checks.values()) else "degraded",
        "checks": checks,
        "versions": {
            "amm": __version__,
            "python": platform.python_version(),
            "fastapi": fastapi.__version__,
            "sqlalchemy": sqlalchemy.__version__,
            "emotion_taxonomy": load_emotions().version,
            "scene_taxonomy": load_scene_types().version,
        },
        "db": db,
        "ffmpeg": ffmpeg,
        "device": device_status(),
        "disk": disk,
        "llm_provider": settings.amm_llm_provider,
        "secrets_present": settings.secret_presence(),
    }


@router.get("/health")
async def health(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return await run_in_threadpool(collect_health, settings)
