"""Embedding column type.

The migration creates embedding columns as pgvector `vector(N)` when the extension is available and
as `real[]` otherwise. Python always sees `list[float]`: pgvector has an assignment cast from
`real[]`, and its text output (`[1,2,3]`) is parsed here.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import REAL
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.types import TypeDecorator

FACE_EMBEDDING_DIM = 512


class Embedding(TypeDecorator[list[float]]):
    impl = ARRAY(REAL)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> list[float] | None:
        return None if value is None else [float(x) for x in value]

    def process_result_value(self, value: Any, dialect: Any) -> list[float] | None:
        if value is None:
            return None
        if isinstance(value, str):
            inner = value.strip("[]{} ")
            return [float(x) for x in inner.split(",")] if inner else []
        return [float(x) for x in value]
