"""Pydantic model -> a JSON schema that Claude structured outputs accept, plus validation.

Structured outputs need `additionalProperties: false` on every object and support no numeric or
length constraints, so the schema sent is the model's schema with those removed and every
property required (no optional parameters, no `null` unions). The *Pydantic* model still holds the
real constraints: `validate()` coerces and clamps what the model returned (confidences into
[0, 1], intensities into [0, 100]) and drops ids that are not in the taxonomy instead of failing
a whole scene for one stray label.
"""

from __future__ import annotations

import copy
from typing import Any, TypeVar

from pydantic import BaseModel

_DROP = {
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
    "title",
    "default",
    "examples",
    "format",
}

M = TypeVar("M", bound=BaseModel)


def _clean(node: Any) -> Any:
    if isinstance(node, list):
        return [_clean(x) for x in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for k, v in node.items():
        if k in _DROP:
            continue
        if k == "minItems" and isinstance(v, int) and v > 1:
            out[k] = 1
            continue
        if k == "properties" and isinstance(v, dict):
            out[k] = {pk: _clean(pv) for pk, pv in v.items()}  # property names, not keywords
            continue
        out[k] = _clean(v)
    if out.get("type") == "object" or "properties" in out:
        out["type"] = "object"
        out["additionalProperties"] = False
        out["required"] = list(out.get("properties", {}))
    return out


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema for `output_config.format` (also used by Ollama's `format`)."""
    schema = copy.deepcopy(model.model_json_schema(mode="validation"))
    return dict(_clean(schema))


def validate(model: type[M], data: Any) -> M:
    """Parse model output; raises pydantic.ValidationError on a structural mismatch."""
    return model.model_validate(data)
