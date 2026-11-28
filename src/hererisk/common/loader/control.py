"""Bounded resources of the Regional Index Loader, each testable on its own (Phase 4-N.4).

* ``Slots``           a counting limit (concurrent searches, concurrent index opens) with a bounded wait
* ``ByteBudget``      the transient-memory reservation pool (``R_transient``): a search reserves the expanded
                      size of what it will parse *before* reading it; a request larger than the pool is a
                      limit, never a partial read
* ``ConnectionPool``  every read-only SQLite connection of the Loader (searches, attributes, the open check
                      of an index) under one maximum (``loader.max_connections``; in ``S_sqlite`` with the
                      Location Resolver's), lent per index handle; an idle connection of another handle is
                      closed to make room
* ``GeometryCache``   parsed geometries, bounded by estimated bytes (``C_hazard``), LRU over unpinned
                      entries only, single-flight loading (one parse per key at a time, the others wait)

Every wait is bounded by the caller's deadline (a ``time.monotonic`` value). Nothing here knows a hazard.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections import OrderedDict, deque
from typing import Any, Callable, Hashable

from hererisk.common.memory import ByteBudget as _ByteBudget


class LoaderError(Exception):
    """A search could not be completed: the hazard's section is an error, never a partial or empty result.
    ``reason`` is a fixed word (no paths, no coordinates)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class LoaderBusy(LoaderError):
    """A bounded wait ran out (search slot, open slot, reservation, connection, deadline)."""


class LoaderLimit(LoaderError):
    """The request exceeds a configured limit (candidates, candidate bytes, the whole transient pool)."""


class IndexUnavailable(LoaderError):
    """The index cannot be opened: missing, unreadable, incomplete, another generation, wrong SHA-256."""


def remaining(deadline: float, wait_s: float) -> float:
    return max(0.0, min(wait_s, deadline - time.monotonic()))


class _Waiter:
    __slots__ = ("need", "event", "granted")

    def __init__(self, need: int) -> None:
        self.need, self.event, self.granted = need, threading.Event(), False


class Slots:
    """A counting limit granted in arrival order (FIFO): under saturation no caller starves while later
    ones keep taking the freed slots (``threading.Semaphore`` gives no order)."""

    def __init__(self, n: int, name: str) -> None:
        if n < 1:
            raise ValueError("a limit must be at least 1")
        self.name = name
        self.capacity = n
        self._lock = threading.Lock()
        self._waiters: deque[_Waiter] = deque()
        self.in_use = 0
        self.peak = 0
        self.timeouts = 0

    def acquire(self, timeout: float) -> None:
        with self._lock:
            if self.in_use < self.capacity and not self._waiters:
                self.in_use += 1
                self.peak = max(self.peak, self.in_use)
                return
            w = _Waiter(1)
            self._waiters.append(w)
        w.event.wait(timeout)
        with self._lock:
            if w.granted:
                return
            self._waiters.remove(w)
            self.timeouts += 1
        raise LoaderBusy(f"{self.name}_busy")

    def release(self) -> None:
        with self._lock:
            if self._waiters:                  # hand the slot to the oldest waiter (in_use unchanged)
                w = self._waiters.popleft()
                w.granted = True
                w.event.set()
            else:
                self.in_use -= 1


class ByteBudget(_ByteBudget):
    """The transient reservation pool (``R_transient``), raising the Loader's errors."""

    busy_error = LoaderBusy
    limit_error = LoaderLimit


class ConnectionPool:
    """Process-wide bound on open SQLite connections. ``open_fn(handle)`` opens one for a handle."""

    def __init__(self, max_connections: int, open_fn: Callable[[Any], sqlite3.Connection]) -> None:
        if max_connections < 1:
            raise ValueError("at least one connection")
        self.max = max_connections
        self._open = open_fn
        self._cond = threading.Condition()
        self._idle: OrderedDict[Any, list[sqlite3.Connection]] = OrderedDict()   # handle -> idle connections
        self.total = 0
        self.peak = 0
        self.timeouts = 0
        self.opened = 0

    def _take_slot(self, timeout: float) -> None:
        """One more connection in ``total`` (closing another handle's idle one if needed), bounded wait."""
        end = time.monotonic() + timeout
        with self._cond:
            while True:
                if self.total < self.max:
                    self.total += 1
                    self.peak = max(self.peak, self.total)
                    return
                victim = next((h for h, cs in self._idle.items() if cs), None)
                if victim is not None:
                    self._idle[victim].pop().close()
                    self.total -= 1
                    continue
                left = end - time.monotonic()
                if left <= 0:
                    self.timeouts += 1
                    raise LoaderBusy("connection_busy")
                self._cond.wait(left)

    def acquire_unbound(self, open_fn: Callable[[], sqlite3.Connection], timeout: float) -> sqlite3.Connection:
        """A connection for one short task not bound to a handle (the open check of an index), counted in
        the same maximum; ``release_unbound`` closes it (V-N2-05)."""
        self._take_slot(timeout)
        try:
            conn = open_fn()
        except BaseException:
            with self._cond:
                self.total -= 1
                self._cond.notify_all()
            raise
        with self._cond:
            self.opened += 1
        return conn

    def release_unbound(self, conn: sqlite3.Connection) -> None:
        with self._cond:
            try:
                conn.close()
            finally:
                self.total -= 1
                self._cond.notify_all()

    def acquire(self, handle: Any, timeout: float) -> sqlite3.Connection:
        end = time.monotonic() + timeout
        with self._cond:
            while True:
                idle = self._idle.get(handle)
                if idle:
                    return idle.pop()
                if self.total < self.max:
                    self.total += 1
                    self.peak = max(self.peak, self.total)
                    break
                victim = next((h for h, cs in self._idle.items() if cs), None)
                if victim is not None:                       # close another handle's idle connection
                    self._idle[victim].pop().close()
                    self.total -= 1
                    continue
                left = end - time.monotonic()
                if left <= 0:
                    self.timeouts += 1
                    raise LoaderBusy("connection_busy")
                self._cond.wait(left)
        try:
            conn = self._open(handle)
        except BaseException:
            with self._cond:
                self.total -= 1
                self._cond.notify_all()
            raise
        with self._cond:
            self.opened += 1
        return conn

    def release(self, handle: Any, conn: sqlite3.Connection, *, broken: bool = False) -> None:
        with self._cond:
            if broken or getattr(handle, "closed", False):
                conn.close()
                self.total -= 1
            else:
                self._idle.setdefault(handle, []).append(conn)
                self._idle.move_to_end(handle)
            self._cond.notify_all()

    def close_handle(self, handle: Any) -> None:
        """Closes the handle's idle connections (connections in use are closed when given back)."""
        with self._cond:
            for c in self._idle.pop(handle, []):
                c.close()
                self.total -= 1
            self._cond.notify_all()

    def close_all(self) -> None:
        with self._cond:
            for cs in self._idle.values():
                for c in cs:
                    c.close()
                    self.total -= 1
            self._idle.clear()
            self._cond.notify_all()


class _Entry:
    __slots__ = ("value", "cost", "pins")

    def __init__(self, value: Any, cost: int) -> None:
        self.value, self.cost, self.pins = value, cost, 0


class _Flight:
    __slots__ = ("done", "value", "failed", "reason")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.value = None
        self.failed = False
        self.reason = "read_failed"


class GeometryCache:
    """Bounded by ``capacity`` estimated bytes. Values are immutable (shared parsed geometries).

    ``pin(key, pins)``: the cached value pinned, or None. A pinned entry is never evicted; ``unpin`` after use.
    ``load(key, cost, loader, timeout, pins)``: single-flight. Returns ``(value, cached)``; ``cached`` True
    means the value is in the cache and pinned for the caller (its bytes are counted here, not in the caller's
    reservation). A value larger than the capacity, or one that cannot be placed because every entry is
    pinned, is returned uncached (the caller keeps it in its own reservation and drops it at the end).

    ``pins``: the caller's list of pinned keys. A pin is recorded in it under the cache lock, together with
    the pin itself: if recording fails (MemoryError) the pin is undone, so a pin is never held without the
    caller knowing it must unpin (V-N2-02).

    Failure safety (V-N2-02): the owner of a flight holds it from the parse to the admission; any exception
    in between (the parse, the admission, an allocation of the bookkeeping) removes the flight, removes a
    partly admitted entry, recomputes ``used`` / ``pinned`` from the entries, marks the flight failed and
    wakes every waiter, who raise ``LoaderError`` (``memory`` for a MemoryError). The key can be loaded again.
    """

    def __init__(self, capacity: int) -> None:
        if capacity < 0:
            raise ValueError("the cache capacity cannot be negative")
        self.capacity = capacity
        self.used = 0
        self.pinned = 0                        # bytes of entries with pins > 0
        self.peak = 0
        self._lock = threading.Lock()
        self._entries: OrderedDict[Hashable, _Entry] = OrderedDict()
        self._flights: dict[Hashable, _Flight] = {}
        self.stats = {"hits": 0, "misses": 0, "loads": 0, "shared_loads": 0, "evictions": 0, "uncached": 0,
                      "load_failures": 0}

    def __len__(self) -> int:
        return len(self._entries)

    def _recount_locked(self) -> None:
        """``used`` / ``pinned`` from the entries themselves (after a failure in the middle of an update)."""
        self.used = sum(e.cost for e in self._entries.values())
        self.pinned = sum(e.cost for e in self._entries.values() if e.pins > 0)

    def pin(self, key: Hashable, pins: list | None = None) -> Any | None:
        with self._lock:
            e = self._entries.get(key)
            if e is None:
                self.stats["misses"] += 1
                return None
            self._pin_for_locked(e, key, pins)
            self._entries.move_to_end(key)
            self.stats["hits"] += 1
            return e.value

    def _pin_locked(self, e: _Entry) -> None:
        if e.pins == 0:
            self.pinned += e.cost
        e.pins += 1

    def _unpin_locked(self, e: _Entry) -> None:
        e.pins -= 1
        if e.pins == 0:
            self.pinned -= e.cost

    def _pin_for_locked(self, e: _Entry, key: Hashable, pins: list | None) -> None:
        """Pins ``e`` and records ``key`` in the caller's ``pins``: both or neither."""
        before = e.pins
        try:
            self._pin_locked(e)
            if pins is not None:
                pins.append(key)
        except BaseException:
            e.pins = before
            self._recount_locked()
            raise

    def unpin(self, key: Hashable) -> None:
        with self._lock:
            e = self._entries.get(key)
            if e is None or e.pins <= 0:
                raise RuntimeError("unpin of an entry that is not pinned")
            self._unpin_locked(e)

    def pins(self, key: Hashable) -> int:
        with self._lock:
            e = self._entries.get(key)
            return e.pins if e else 0

    def load(self, key: Hashable, cost: int, loader: Callable[[], Any], timeout: float,
             pins: list | None = None) -> tuple[Any, bool]:
        with self._lock:
            e = self._entries.get(key)
            if e is not None:
                self._pin_for_locked(e, key, pins)
                self._entries.move_to_end(key)
                return e.value, True
            flight = self._flights.get(key)
            owner = flight is None
            if owner:
                flight = self._flights[key] = _Flight()
        if not owner:
            if not flight.done.wait(timeout):
                raise LoaderBusy("geometry_load_busy")
            if flight.failed:
                raise LoaderError(flight.reason)       # a new exception per waiter
            with self._lock:
                self.stats["shared_loads"] += 1
                e = self._entries.get(key)
                if e is not None and e.value is flight.value:
                    self._pin_for_locked(e, key, pins)
                    return e.value, True
            return flight.value, False
        try:
            value = loader()
            with self._lock:
                self.stats["loads"] += 1
                cached = self._admit(key, value, cost, pins)
                flight.value = value
                self._flights.pop(key, None)       # success: nothing after this can fail with the flight held
        except BaseException as exc:
            with self._lock:
                self.stats["load_failures"] += 1
                if self._entries.pop(key, None) is not None and pins is not None and key in pins:
                    pins.remove(key)               # the entry was this flight's (no other writer of the key)
                self._recount_locked()
                flight.failed = True
                flight.reason = (exc.reason if isinstance(exc, LoaderError)
                                 else "memory" if isinstance(exc, MemoryError) else "read_failed")
                flight.value = None
                self._flights.pop(key, None)
            flight.done.set()
            raise
        flight.done.set()
        return value, cached

    def _admit(self, key: Hashable, value: Any, cost: int, pins: list | None = None) -> bool:
        if cost > self.capacity or self.pinned + cost > self.capacity:
            self.stats["uncached"] += 1            # too large, or only pinned entries would remain
            return False
        if self.used + cost > self.capacity:
            victims, freed = [], 0
            for k, e in self._entries.items():     # least recently used first; stops when enough is free
                if e.pins == 0:
                    victims.append(k)
                    freed += e.cost
                    if self.used - freed + cost <= self.capacity:
                        break
            for k in victims:
                self.used -= self._entries.pop(k).cost
            self.stats["evictions"] += len(victims)
        e = _Entry(value, cost)
        self._entries[key] = e
        self.used += cost
        self._pin_for_locked(e, key, pins)
        self.peak = max(self.peak, self.used)
        return True

    def drop_unpinned(self) -> int:
        with self._lock:
            n = 0
            for k in [k for k, e in self._entries.items() if e.pins == 0]:
                self.used -= self._entries.pop(k).cost
                n += 1
            self.stats["evictions"] += n
            return n

    def drop_where(self, pred: Callable[[Hashable], bool]) -> int:
        """Drops unpinned entries whose key matches (e.g. a closed generation). Pinned ones stay."""
        with self._lock:
            n = 0
            for k in [k for k, e in self._entries.items() if e.pins == 0 and pred(k)]:
                self.used -= self._entries.pop(k).cost
                n += 1
            return n
