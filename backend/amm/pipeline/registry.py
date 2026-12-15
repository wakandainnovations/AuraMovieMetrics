"""The stage DAG: registration, validation, topological order, upstream/downstream closure."""

from __future__ import annotations

from collections.abc import Iterable

from amm.pipeline.stage import Stage


class RegistryError(ValueError):
    pass


class Registry:
    def __init__(self) -> None:
        self._stages: dict[str, type[Stage]] = {}

    def register(self, cls: type[Stage]) -> type[Stage]:
        """Class decorator. Names are unique; dependencies must already be registered (so the
        graph is acyclic by construction)."""
        if cls.name in self._stages and self._stages[cls.name] is not cls:
            raise RegistryError(f"stage {cls.name!r} registered twice")
        missing = [d for d in cls.depends_on if d not in self._stages]
        if missing:
            raise RegistryError(f"stage {cls.name!r} depends on unregistered {missing}")
        self._stages[cls.name] = cls
        return cls

    def __contains__(self, name: object) -> bool:
        return name in self._stages

    def __len__(self) -> int:
        return len(self._stages)

    def get(self, name: str) -> type[Stage]:
        try:
            return self._stages[name]
        except KeyError:
            raise RegistryError(f"unknown stage {name!r}") from None

    @property
    def names(self) -> list[str]:
        """All stages in a deterministic topological order (registration order is one)."""
        return list(self._stages)

    def order(self, names: Iterable[str]) -> list[str]:
        wanted = set(names)
        for n in wanted:
            self.get(n)
        return [n for n in self._stages if n in wanted]

    def upstream(self, name: str) -> set[str]:
        out: set[str] = set()
        todo = list(self.get(name).depends_on)
        while todo:
            n = todo.pop()
            if n not in out:
                out.add(n)
                todo.extend(self.get(n).depends_on)
        return out

    def downstream(self, name: str) -> set[str]:
        self.get(name)
        out: set[str] = set()
        changed = True
        while changed:
            changed = False
            for n, cls in self._stages.items():
                if n not in out and (name in cls.depends_on or out & set(cls.depends_on)):
                    out.add(n)
                    changed = True
        return out

    def plan(self, targets: Iterable[str], *, downstream: bool = False) -> list[str]:
        """Targets (+ downstream if asked) plus every upstream dependency, in run order."""
        chosen: set[str] = set()
        for t in targets:
            chosen.add(t)
            if downstream:
                chosen |= self.downstream(t)
        for n in list(chosen):
            chosen |= self.upstream(n)
        return self.order(chosen)

    def subset(self, names: Iterable[str]) -> Registry:
        """A new registry with only these stages and everything they depend on (same order).
        Tests use it to run one stage family without the heavy ML stages."""
        sub = Registry()
        for n in self.plan(names):
            sub.register(self.get(n))
        return sub

    def edges(self) -> list[tuple[str, str]]:
        return [(d, n) for n, cls in self._stages.items() for d in cls.depends_on]


REGISTRY = Registry()
register = REGISTRY.register
