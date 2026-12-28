"""Load `profiles.yaml`: pipeline settings, per-stage config and the fast/standard/deep overrides.

Also computes each stage's fingerprint (`stage_runs.config_hash`): a hash of the stage name,
version, effective config and the fingerprints of its dependencies. A version bump or config
change in a stage therefore changes the hash of everything downstream of it too.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from amm.pipeline.registry import Registry

PROFILES_FILE = Path(__file__).with_name("profiles.yaml")
PROFILE_NAMES = ("fast", "standard", "deep")


class RetryPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_attempts: int = Field(ge=1)
    backoff_base_s: float = Field(ge=0)
    backoff_max_s: float = Field(ge=0)

    def delay(self, attempt: int) -> float:
        """Backoff after failed attempt number `attempt` (1-based)."""
        return float(min(self.backoff_max_s, self.backoff_base_s * 2 ** (attempt - 1)))


class OverlapSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lanes: int = Field(ge=0, le=8)
    min_free_memory_gb: float = Field(ge=0)


class PipelineSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    heartbeat_s: float = Field(gt=0)
    stale_after_s: float = Field(gt=0)
    poll_s: float = Field(gt=0)
    progress_flush_s: float = Field(ge=0)
    memory_sample_s: float = Field(gt=0)
    low_memory_gb: float = Field(default=0.0, ge=0)
    low_memory_after_s: float = Field(default=20.0, ge=0)
    overlap: OverlapSettings
    max_crashes: int = Field(ge=1)
    min_free_gb: float = Field(ge=0)
    disk_mb_per_min: dict[str, float]
    retry: RetryPolicy
    weights: dict[str, float]


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str
    stages: dict[str, dict[str, Any]] = {}


class ProfilesFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    pipeline: PipelineSettings
    stages: dict[str, dict[str, Any]]
    profiles: dict[str, Profile]


class PipelineConfig:
    def __init__(self, data: ProfilesFile) -> None:
        missing = [p for p in PROFILE_NAMES if p not in data.profiles]
        if missing:
            raise ValueError(f"profiles.yaml is missing profiles {missing}")
        self.data = data

    @property
    def settings(self) -> PipelineSettings:
        return self.data.pipeline

    def weight(self, stage: str) -> float:
        return float(self.data.pipeline.weights.get(stage, 1.0))

    def raw_stage_config(self, stage: str, profile: str) -> dict[str, Any]:
        if profile not in self.data.profiles:
            raise ValueError(f"unknown profile {profile!r}")
        return deep_merge(
            self.data.stages.get(stage, {}), self.data.profiles[profile].stages.get(stage, {})
        )

    def stage_config(self, registry: Registry, stage: str, profile: str) -> Any:
        return registry.get(stage).config_model.model_validate(
            self.raw_stage_config(stage, profile)
        )

    def validate(self, registry: Registry) -> None:
        """Every registered stage's config must parse under every profile."""
        for profile in self.data.profiles:
            for name in registry.names:
                self.stage_config(registry, name, profile)

    def fingerprints(
        self, registry: Registry, profile: str, pinned: dict[str, str] | None = None
    ) -> dict[str, str]:
        """`pinned`: stages kept from an earlier run, with the hash they ran under."""
        out: dict[str, str] = {}
        for name in registry.names:
            if pinned and name in pinned:
                out[name] = pinned[name]
                continue
            cls = registry.get(name)
            cfg = self.stage_config(registry, name, profile)
            payload: dict[str, Any] = {
                "stage": name,
                "version": cls.version,
                "config": cfg.model_dump(mode="json", exclude=set(getattr(cfg, "speed_only", ()))),
                "deps": {d: out[d] for d in cls.depends_on},
            }
            # only when present, so stages without extra inputs keep their fingerprints
            if inputs := cls.fingerprint_inputs():
                payload["inputs"] = inputs
            blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
            out[name] = hashlib.sha256(blob.encode()).hexdigest()
        return out


def load_pipeline_config(path: Path = PROFILES_FILE) -> PipelineConfig:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return PipelineConfig(ProfilesFile.model_validate(raw))


@lru_cache
def get_pipeline_config() -> PipelineConfig:
    return load_pipeline_config()


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """`override` on top of `base`; nested dicts merge key by key, anything else is replaced."""
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out
