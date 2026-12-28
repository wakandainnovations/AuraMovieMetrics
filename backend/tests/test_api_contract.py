"""The API contract: the committed OpenAPI export is current, and docs/API.md covers every path.
The frontend checks its mock API against the same export (src/mocks/contract.test.ts)."""

from __future__ import annotations

import difflib
import json
import re

import pytest

from amm.api.contract import openapi_spec, openapi_text
from amm.core.config import REPO_ROOT

DOCS = REPO_ROOT / "docs"


def test_the_committed_openapi_export_is_current() -> None:
    old = (DOCS / "openapi.json").read_text(encoding="utf-8").splitlines()
    changed = list(difflib.unified_diff(old, openapi_text().splitlines(), n=0, lineterm=""))
    if changed:
        pytest.fail(
            "the API changed: run `make openapi`, and update docs/API.md if it affects callers\n"
            + "\n".join(changed[:30]),
            pytrace=False,
        )


def test_every_path_is_described_in_api_md() -> None:
    def norm(s: str) -> str:
        return re.sub(r"\{[^}]*\}", "{}", s)

    text = norm((DOCS / "API.md").read_text(encoding="utf-8"))
    paths = openapi_spec()["paths"]
    missing = [p for p in paths if not re.search(re.escape(norm(p)) + r"(?![\w/])", text)]
    assert missing == []


def test_every_operation_answers_errors_as_documented() -> None:
    """Every operation with input declares FastAPI's 422 shape, which the UI's forms read."""
    spec = openapi_spec()
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            if op.get("parameters") or op.get("requestBody"):
                assert "422" in op["responses"], f"{method.upper()} {path}"
    assert json.dumps(spec)  # serialisable


def test_docs_name_real_stages_and_every_model() -> None:
    from amm.pipeline import default_registry
    from amm.services.setup import catalog

    stages = set(default_registry().names)
    features = (DOCS / "FEATURES.md").read_text(encoding="utf-8")
    table = features.split("## What is measured")[1].split("\n## ")[0]
    rows = [line.split("|")[3] for line in table.splitlines() if line.count("|") >= 5][2:]
    named = {n for r in rows for n in re.findall(r"`(\w+)`", r)}
    assert named and named <= stages, named - stages
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert [m.title for m in catalog().values() if m.title not in readme] == []
