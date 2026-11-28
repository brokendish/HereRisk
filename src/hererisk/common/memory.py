"""Memory accounting shared by the Regional Index Loader and the Location Resolver (Phase 4-N.4.2).

* ``GeometryCost``  the memory of one stored component (WKB length ``W`` and vertices ``N`` of its row)
                    before it is read: resident (parsed) and read peak (raw WKB + transients). Measured with
                    the research tool ``research/load_peak.py`` (docs/api/regional-index-loader-impl-v0.1.md 12.2)
* ``ByteBudget``    a reservation pool granted in arrival order (FIFO); a request larger than the pool is
                    refused at once (``limit_error``), a bounded wait that runs out is ``busy_error``

Nothing here knows a hazard, an index layout or the administrative areas.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass


class BudgetError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class BudgetBusy(BudgetError):
    """The reservation could not be granted within the wait."""


class BudgetLimit(BudgetError):
    """The reservation is larger than the whole pool."""


class _Waiter:
    __slots__ = ("need", "event", "granted")

    def __init__(self, need: int) -> None:
        self.need, self.event, self.granted = need, threading.Event(), False


RAW_FIXED_BYTES = 64             # the Python bytes object's header around the raw WKB (33 bytes, rounded up)


@dataclass(frozen=True)
class GeometryCost:
    """The memory of one component, from its row (``W`` = WKB bytes, ``N`` = vertices) before it is read.
    The defaults equal ``conf/common/location-resources.json`` (a test keeps them equal)."""
    coordinate_bytes: int = 24
    part_bytes: int = 224
    fixed_bytes: int = 1024
    read_transient_factor: float = 2.0
    read_transient_max_bytes: int = 1572864

    @staticmethod
    def parts(wkb_bytes: int, vertices: int) -> int:
        return max(1, -(-(wkb_bytes - 9 - 16 * vertices) // 4))

    def resident(self, wkb_bytes: int, vertices: int) -> int:
        """The parsed geometry (cache cost, or the request's while it uses an uncached one)."""
        return self.coordinate_bytes * vertices + self.part_bytes * self.parts(wkb_bytes, vertices) + self.fixed_bytes

    def read(self, wkb_bytes: int) -> int:
        """On top of the resident part while the component is read (raw WKB + transients)."""
        return wkb_bytes + RAW_FIXED_BYTES + int(min(self.read_transient_factor * wkb_bytes, self.read_transient_max_bytes))

    def peak(self, wkb_bytes: int, vertices: int) -> int:
        return self.resident(wkb_bytes, vertices) + self.read(wkb_bytes)

    def max_peak_sql(self, table: str) -> str:
        """SQL of the largest ``peak`` over a table with ``wkb`` and ``vertices`` (the open checks)."""
        w = "length(wkb)"
        parts = f"max(1, ({w} - 9 - 16 * vertices + 3) / 4)"
        return (f"SELECT coalesce(max({self.coordinate_bytes} * vertices + {self.part_bytes} * {parts} + "
                f"{self.fixed_bytes} + {w} + {RAW_FIXED_BYTES} + min({float(self.read_transient_factor)} * {w}, "
                f"{self.read_transient_max_bytes})), 0) FROM {table}")


class ByteBudget:
    """The transient reservation pool, granted in arrival order: a large request is not overtaken forever
    by small ones; a request larger than the pool is refused at once."""

    busy_error: type[Exception] = BudgetBusy
    limit_error: type[Exception] = BudgetLimit

    def __init__(self, total: int) -> None:
        if total < 1:
            raise ValueError("the transient budget must be positive")
        self.total = total
        self.used = 0
        self.peak = 0
        self.timeouts = 0
        self.refused = 0
        self._lock = threading.Lock()
        self._waiters: deque[_Waiter] = deque()

    def _grant_locked(self) -> None:
        while self._waiters and self.used + self._waiters[0].need <= self.total:
            w = self._waiters.popleft()
            self.used += w.need
            self.peak = max(self.peak, self.used)
            w.granted = True
            w.event.set()

    def reserve(self, n: int, timeout: float) -> None:
        if n <= 0:
            return
        with self._lock:
            if n > self.total:
                self.refused += 1
                raise self.limit_error("transient_budget_exceeded")
            if not self._waiters and self.used + n <= self.total:
                self.used += n
                self.peak = max(self.peak, self.used)
                return
            w = _Waiter(n)
            self._waiters.append(w)
        w.event.wait(timeout)
        with self._lock:
            if w.granted:
                return
            self._waiters.remove(w)
            self.timeouts += 1
            self._grant_locked()               # a removed head may unblock the next ones
        raise self.busy_error("transient_budget_busy")

    def release(self, n: int) -> None:
        if n <= 0:
            return
        with self._lock:
            self.used -= n
            if self.used < 0:                      # a bookkeeping error must not hide: fail loudly in tests
                self.used = 0
                raise RuntimeError("transient budget released more than reserved")
            self._grant_locked()
