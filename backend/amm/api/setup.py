"""First-run checklist and model downloads (Settings page)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from amm.core.config import Settings, get_settings
from amm.pipeline.failures import free_gb
from amm.pipeline.profiles import PROFILE_NAMES, PipelineConfig, get_pipeline_config
from amm.services import setup as svc

router = APIRouter(prefix="/setup", tags=["system"])


class DownloadBody(BaseModel):
    """`ids` empty: every missing model of `profile`."""

    ids: list[str] = []
    profile: str = "standard"


@router.get("")
async def get_setup(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return await run_in_threadpool(svc.checklist, settings)


@router.post("/models", status_code=status.HTTP_202_ACCEPTED)
def download_models(
    body: DownloadBody, settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    known = svc.catalog()
    if unknown := [i for i in body.ids if i not in known]:
        raise HTTPException(422, f"Unknown model(s): {', '.join(unknown)}")
    if not body.ids and body.profile not in PROFILE_NAMES:
        raise HTTPException(422, "Choose fast, standard or deep")
    ids = body.ids or [m.id for m in svc.applicable() if body.profile in m.profiles]
    wanted = [i for i in ids if not svc.is_present(known[i], settings)]
    need = sum(known[i].size_mb for i in wanted) / 1000
    if wanted and free_gb(settings.amm_model_dir) < need + 1:
        raise HTTPException(507, f"Not enough disk space: {need:.1f} GB to download")
    svc.installer.start(wanted, settings)
    return {"queued": wanted}


@router.delete("/models", status_code=status.HTTP_204_NO_CONTENT)
def stop_downloads() -> None:
    svc.installer.cancel()


@router.get("/config")
def get_config(
    settings: Settings = Depends(get_settings),
    pconfig: PipelineConfig = Depends(get_pipeline_config),
) -> dict[str, Any]:
    """What this server runs with (never a secret's value)."""
    ov = pconfig.settings.overlap
    return {
        "paths": {"data": str(settings.amm_data_dir), "models": str(settings.amm_model_dir)},
        "llm_provider": settings.amm_llm_provider,
        "secrets_present": settings.secret_presence(),
        "profiles": [
            {"id": p, "description": pconfig.data.profiles[p].description} for p in PROFILE_NAMES
        ],
        "pipeline": {"parallel_stages": ov.lanes + 1, "max_crashes": pconfig.settings.max_crashes},
    }
