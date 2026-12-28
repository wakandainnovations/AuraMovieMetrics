"""Which stage runs next, and where: the main lane plus helper lanes for `overlap` stages.

Rules:
- The calling thread takes the stages that are not `overlap`, strictly in plan order, each once its
  dependencies are done.
- Helper threads take `overlap` stages whose dependencies are done, in plan order, while enough
  memory is free (a helper never waits for memory when nothing else runs).
- After a stage fails or stops, nothing new starts; stages already running finish.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

import psutil

from amm.pipeline.registry import Registry

RANK = {"ok": 0, "failed": 1, "stopped": 2}


def available_memory_gb() -> float:
    return float(psutil.virtual_memory().available / 1024**3)


class Lanes:
    def __init__(
        self,
        registry: Registry,
        plan: list[str],
        run: Callable[[str], str],
        helpers: int,
        *,
        min_free_gb: float = 0.0,
        free_gb: Callable[[], float] = available_memory_gb,
        poll_s: float = 2.0,
    ) -> None:
        self.run_stage = run
        self.helpers = helpers
        self.min_free_gb, self.free_gb, self.poll_s = min_free_gb, free_gb, poll_s
        known = set(plan)
        self.deps = {n: set(registry.get(n).depends_on) & known for n in plan}
        side = {n for n in plan if registry.get(n).overlap} if helpers else set()
        self.main = [n for n in plan if n not in side]
        self.side = [n for n in plan if n in side]
        self.done: set[str] = set()
        self.running: set[str] = set()
        self.result = "ok"
        self.error: BaseException | None = None
        self.cond = threading.Condition()

    def run(self) -> str:
        """→ 'ok' | 'failed' | 'stopped'. An exception from a stage runner is raised here."""
        threads = [
            threading.Thread(target=self._helper, daemon=True, name=f"lane-{i + 1}")
            for i in range(min(self.helpers, len(self.side)))
        ]
        for t in threads:
            t.start()
        try:
            self._main()
        except BaseException as exc:
            # a dying worker (SystemExit, KeyboardInterrupt) does not wait for the helpers
            with self.cond:
                self.error = self.error or exc
                self.cond.notify_all()
            raise
        for t in threads:
            t.join()
        if self.error is not None:
            raise self.error
        return self.result

    def _stopping(self) -> bool:
        return self.result != "ok" or self.error is not None

    def _ready(self, name: str) -> bool:
        return self.deps[name] <= self.done

    def _execute(self, name: str) -> None:
        try:
            result = self.run_stage(name)
        except BaseException as exc:
            with self.cond:
                self.error = self.error or exc
                self.running.discard(name)
                self.cond.notify_all()
            raise
        with self.cond:
            self.running.discard(name)
            if result == "ok":
                self.done.add(name)
            elif RANK[result] > RANK[self.result]:
                self.result = result
            self.cond.notify_all()

    def _main(self) -> None:
        for name in self.main:
            with self.cond:
                self.cond.wait_for(lambda n=name: self._ready(n) or self._stopping())  # type: ignore[misc]
                if self._stopping():
                    return
                self.running.add(name)
            self._execute(name)

    def _helper(self) -> None:
        while True:
            with self.cond:
                name = None
                while name is None:
                    if self._stopping() or not self.side:
                        return
                    name = next((n for n in self.side if self._ready(n)), None)
                    if name is None:
                        self.cond.wait()
                    elif self.running and self.free_gb() < self.min_free_gb:
                        name = None
                        self.cond.wait(self.poll_s)
                self.side.remove(name)
                self.running.add(name)
            try:
                self._execute(name)
            except BaseException:
                return  # kept in self.error; raised by run()


def makespan(registry: Registry, left: dict[str, float], done: set[str], helpers: int) -> float:
    """Seconds until every stage in `left` (seconds each still needs) is finished, run the way
    `Lanes` runs them: the main lane in plan order, `overlap` stages beside it."""
    plan = registry.order([n for n in left if n in registry])
    side = [n for n in plan if registry.get(n).overlap] if helpers else []
    main = [n for n in plan if n not in side]
    end: dict[str, float] = {}
    lanes = [0.0] * (helpers + 1)  # when each lane is free; 0 = main

    def ready_at(n: str) -> float | None:
        deps = [d for d in registry.get(n).depends_on if d in left and d not in done]
        return max((end[d] for d in deps), default=0.0) if all(d in end for d in deps) else None

    while main or side:
        options = [(max(lanes[0], r), 0, main[0]) for r in [ready_at(main[0])] if r is not None] \
            if main else []  # fmt: skip
        if side:
            lane = min(range(1, helpers + 1), key=lanes.__getitem__)
            options += [(max(lanes[lane], r), lane, n) for n in side
                        if (r := ready_at(n)) is not None]  # fmt: skip
        if not options:  # a dependency that will never run: count the rest one after another
            return max(lanes) + sum(left[n] for n in (*main, *side))
        start, lane, name = min(options, key=lambda o: o[0])
        end[name] = lanes[lane] = start + left[name]
        (side if name in side else main).remove(name)
    return max(lanes)
