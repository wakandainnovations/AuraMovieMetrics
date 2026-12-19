"""Versioned prompt files (`llm/prompts/<name>.md`).

A prompt file is YAML front matter (`name`, `version`, `description`) followed by sections that
start with a line `=== system ===` or `=== user ===`. Sections are `string.Template`s (`$name`
placeholders, so the JSON examples in prompts need no escaping). The version and a hash of the
file are part of every request hash and of the stage fingerprints: editing a prompt re-runs the
stages that use it, and only those.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from string import Template
from typing import Any

import yaml

PROMPTS_DIR = Path(__file__).with_name("prompts")
_SECTION = re.compile(r"^=== (system|user) ===\s*$", re.M)


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    description: str
    system: str
    user: str
    file_hash: str

    @property
    def tag(self) -> str:
        """`<name>-v<version>`: the `purpose` written to llm_calls."""
        return f"{self.name}-v{self.version}"

    def render_system(self, **values: Any) -> str:
        return Template(self.system).substitute(**values).strip()

    def render_user(self, **values: Any) -> str:
        return Template(self.user).substitute(**values).strip()


def _parse(text: str, path: Path) -> Prompt:
    if not text.startswith("---"):
        raise ValueError(f"{path.name}: missing front matter")
    _, front, body = text.split("---", 2)
    meta = yaml.safe_load(front) or {}
    parts = _SECTION.split(body)
    sections: dict[str, str] = {}
    for i in range(1, len(parts) - 1, 2):
        sections[parts[i]] = parts[i + 1].strip("\n")
    if "system" not in sections:
        raise ValueError(f"{path.name}: no '=== system ===' section")
    return Prompt(
        name=str(meta.get("name") or path.stem),
        version=str(meta["version"]),
        description=str(meta.get("description") or ""),
        system=sections["system"],
        user=sections.get("user", ""),
        file_hash=hashlib.sha256(text.encode()).hexdigest()[:16],
    )


@lru_cache(maxsize=32)
def _load(path: Path, mtime_ns: int) -> Prompt:
    return _parse(path.read_text("utf-8"), path)


def load_prompt(name: str, directory: Path = PROMPTS_DIR) -> Prompt:
    path = directory / f"{name}.md"
    if not path.is_file():
        raise FileNotFoundError(f"no prompt file {path}")
    return _load(path, path.stat().st_mtime_ns)


def prompt_fingerprint(*names: str) -> str:
    return ",".join(f"{p.tag}:{p.file_hash}" for p in (load_prompt(n) for n in names))
