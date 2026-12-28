"""The OpenAPI document as it is committed in docs/openapi.json (`make openapi`)."""

from __future__ import annotations

import json
import warnings
from typing import Any


def openapi_spec() -> dict[str, Any]:
    from amm.api.app import create_app

    with warnings.catch_warnings():  # GET and HEAD of one handler share an operation id
        warnings.simplefilter("ignore", UserWarning)
        spec: dict[str, Any] = create_app().openapi()
    for ops in spec["paths"].values():  # …ending in whichever method comes first in a set
        for method, op in ops.items():
            stem, _, last = str(op["operationId"]).rpartition("_")
            if last in ("get", "head"):
                op["operationId"] = f"{stem}_{method}"
    return spec


def openapi_text() -> str:
    return json.dumps(openapi_spec(), indent=1, ensure_ascii=False, sort_keys=True) + "\n"
