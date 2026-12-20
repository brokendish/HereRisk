"""Regional Index Loader (Phase 4-N.4): the candidate components of a point from the indexes of the
sources the Source Resolver selected, without loading any data set into memory.

Contract: docs/api/location-resolver-contract-v0.1.md chapter 4 (IL-1..IL-17), implementation notes:
docs/api/regional-index-loader-impl-v0.1.md. Layout: ``hererisk.common.loader.layout``.

    loader = RegionalIndexLoader(settings)                 # ResourceSettings (checked at start)
    with loader.session(refs, deadline=t) as s:            # refs: one IndexRef per selected source
        cands = s.candidates(lon, lat)                     # [relation.Candidate], every source, ref order
        found = relation.ComponentIndex(cands).search(lon, lat)   # the official relation (engine unchanged)
        attrs = s.attributes(source_id, feature_refs)      # the hazard's own columns, opaque here
    loader.close()

Per search: (1) a search slot (``max_concurrent``); (2) each source's handle (one per source x generation,
opened once: single-flight, SHA-256 / format / generation / ``status: complete`` checked; a request uses
one generation per source); (3) per source, the R-tree rows whose box holds the point, streamed with the
WKB length (never ``fetchall``); a row counts only if its exact float64 box holds the point (the R-tree's
32-bit boxes are rounded outwards: no candidate is missed, extra rows are dropped); more than
``max_candidates`` or ``max_candidate_wkb_bytes`` -> ``LoaderLimit``; (4) cached geometries are pinned, the
expanded size of the others is reserved from ``R_transient`` before any is read (wait bounded, else
``LoaderBusy``; larger than the pool -> ``LoaderLimit``); (5) each missing geometry is parsed once
(single-flight) and placed in the cache if it fits without evicting a pinned entry (its bytes then move
from the reservation to the cache), otherwise used for this search only. At the end of the session pins,
reservation, handles and the slot are given back. Any failure raises ``LoaderError``: never a partial list.

``Session.scan`` (Phase MAP-1B, map display) reads the components whose box meets a bounding box, batch by batch,
with the caller's attribute columns: each batch is reserved before it is read and given back when the next one
is asked for; the geometry cache is not used. It decides no relation and changes nothing above.

Shared between requests: immutable parsed geometries, handles, read-only connections (lent one at a
time). Per request: the candidate list, the engine's index, results. Nothing here decides inside /
outside, reads hazard meaning or falls back to a full in-memory load.
"""

from __future__ import annotations

import math
import os
import sqlite3
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

import shapely

from hererisk.common.loader import layout
from hererisk.common.loader.control import (ByteBudget, ConnectionPool, GeometryCache, IndexUnavailable, LoaderBusy,
                                            LoaderError, LoaderLimit, Slots, remaining)
from hererisk.common.loader.resources import ResourceSettings
from hererisk.common.polygon.relation import Candidate

# attribute rows returned by ``attributes`` (Phase 4-N.4.3, R1-H01; measured with research/load_peak.py
# ``attributes``). Sized with SQLite ``octet_length`` (every stored byte, a NUL inside TEXT included; the value
# is not loaded), never ``length`` (characters up to the first NUL). Accepted storage classes: NULL, INTEGER,
# REAL, TEXT (any UTF-8, NUL included), BLOB; the tsunami v0.2 index uses TEXT and INTEGER.
#   kept until the session ends: per value 80 bytes (object header: str 41-76, bytes 33, int <= 36, float 24)
#     + 4 per stored byte (a str is at most 4 bytes per character -- UCS-4 -- and has at least one UTF-8
#     byte per character; measured max 4.0); per row the dict (``sys.getsizeof`` of one with the same keys)
#   during the read only: 1 per stored byte of the largest row (SQLite's assembled copy of an overflowing
#     value; measured peak - live <= 0.94 x bytes) + 64 KiB
_ATTR_VALUE_BYTES = 80
_ATTR_BYTES_PER_BYTE = 4
_ATTR_READ_PER_BYTE = 1
_ATTR_READ_FIXED = 64 << 10
_MIN_SQLITE = (3, 43, 0)          # octet_length
# Prepared statements are kept per connection (Python's cache, default 128; measured 8.4 MB for 300 IN lists of
# different lengths). The Loader uses a few fixed statements and IN lists padded to _IN_SIZES, and keeps at
# most _CACHED_STATEMENTS per connection, inside ``loader.connection_fixed_bytes`` (Phase 4-N.4.3).
_CACHED_STATEMENTS = 16
_IN_SIZES = (1, 10, 100)

_ROWS_SQL = ("SELECT c.id, c.feature_ref, c.validity, c.detail, c.minx, c.miny, c.maxx, c.maxy, length(c.wkb), c.vertices "
             "FROM component_rtree r JOIN components c ON c.id = r.id "
             "WHERE r.minx <= ? AND r.maxx >= ? AND r.miny <= ? AND r.maxy >= ?")


# Session.scan: the WKB bytes read per batch (one larger component is a batch of its own)
SCAN_BATCH_WKB_BYTES = 1 << 20


@dataclass(frozen=True)
class ScanItem:
    """One component of ``Session.scan``: the geometry as stored (never repaired) and the asked columns."""
    feature_ref: str
    geometry: Any
    validity: str
    attributes: dict[str, Any]


class _Conn(sqlite3.Connection):
    deadline: float = 0.0


@dataclass(frozen=True)
class _Row:
    id: int
    feature_ref: str
    validity: str
    detail: str | None
    wkb_bytes: int
    vertices: int


class IndexHandle:
    """One open source x generation. ``refs``: sessions using it (never closed while > 0)."""

    def __init__(self, ref: layout.IndexRef, meta: dict[str, Any]) -> None:
        self.ref = ref
        self.meta = meta
        self.refs = 0
        self.closed = False
        self.last_used = time.monotonic()

    @property
    def key(self) -> tuple[str, str]:
        return self.ref.key


class _Opening:
    __slots__ = ("done", "error")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.error: LoaderError | None = None


class RegionalIndexLoader:
    def __init__(self, settings: ResourceSettings) -> None:
        settings.check()
        if sqlite3.sqlite_version_info < _MIN_SQLITE:          # octet_length sizes attribute values (R1-H01)
            raise LoaderError("sqlite_too_old")
        self.settings = settings
        self._lock = threading.Condition()
        self._handles: OrderedDict[tuple[str, str], IndexHandle] = OrderedDict()
        self._opening: dict[tuple[str, str], _Opening] = {}
        self._verified: dict[tuple, str] = {}             # file identity -> SHA-256 already computed
        self._closed = False                               # close(): no new handle; referenced ones close at 0
        self.search_slots = Slots(settings.max_concurrent, "search")
        self.open_slots = Slots(settings.max_concurrent_opens, "open")
        self.budget = ByteBudget(settings.transient_budget_bytes)
        self.cache = GeometryCache(settings.geometry_cache_bytes)
        self.pool = ConnectionPool(settings.max_connections, self._connect)
        self.counters = {"opens": 0, "open_failures": 0, "closes": 0, "sessions": 0, "searches": 0,
                         "errors": {}, "sha256_computed": 0}
        self._counter_lock = threading.Lock()

    # --- handles ------------------------------------------------------------------------------------
    def _count(self, key: str, sub: str | None = None) -> None:
        with self._counter_lock:
            if sub is None:
                self.counters[key] += 1
            else:
                self.counters[key][sub] = self.counters[key].get(sub, 0) + 1

    def _connect(self, handle: IndexHandle) -> sqlite3.Connection:
        return self._connect_path(handle.ref.path)

    def _connect_path(self, path: Any) -> sqlite3.Connection:
        """Every Loader connection: read only, ``loader.sqlite_cache_kib``, the request deadline as a progress
        handler. Opened only through ``self.pool`` (counted in ``loader.max_connections`` / ``S_sqlite``)."""
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False, factory=_Conn,
                                   cached_statements=_CACHED_STATEMENTS)
            conn.execute(f"PRAGMA cache_size = -{int(self.settings.sqlite_cache_kib)}")
            conn.set_progress_handler(lambda: 1 if conn.deadline and time.monotonic() > conn.deadline else 0, 1000)
        except sqlite3.Error as exc:
            raise IndexUnavailable("index_unreadable") from exc
        return conn

    def _verify_file(self, ref: layout.IndexRef) -> None:
        try:
            st = os.stat(ref.path)
        except OSError as exc:
            raise IndexUnavailable("index_missing") from exc
        identity = (str(ref.path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
        sha = self._verified.get(identity)
        if sha is None:
            try:
                sha = layout.sha256_file(ref.path)
            except OSError as exc:
                raise IndexUnavailable("index_unreadable") from exc
            self._count("sha256_computed")
            self._verified[identity] = sha
        if sha != ref.sha256:
            raise IndexUnavailable("index_sha256_mismatch")

    def _open_handle(self, ref: layout.IndexRef) -> IndexHandle:
        """Checks the file (SHA-256, meta, tables) on a connection lent by the pool like any other (V-N2-05:
        counted in ``loader.max_connections``, the configured cache size, closed before returning)."""
        self._verify_file(ref)
        conn = self.pool.acquire_unbound(lambda: self._connect_path(ref.path), self.settings.open_wait_s)
        try:
            meta = layout.read_meta(ref.path, conn)
            conn.execute("SELECT count(*) FROM component_rtree WHERE id = 0").fetchone()
            conn.execute("SELECT count(*) FROM attributes WHERE id = 0").fetchone()
            peak = conn.execute(self.settings.cost.max_peak_sql("components")).fetchone()[0]
        except layout.IndexLayoutError as exc:
            raise IndexUnavailable("index_not_usable") from exc
        except sqlite3.Error as exc:
            raise IndexUnavailable("index_unreadable") from exc
        finally:
            self.pool.release_unbound(conn)
        if (meta["source_id"], meta["generation"], meta["index_format"]) != (ref.source_id, ref.generation, ref.index_format):
            raise IndexUnavailable("index_generation_mismatch")
        if peak > self.settings.transient_budget_bytes:
            raise IndexUnavailable("index_exceeds_transient_budget")      # its largest read could never be reserved
        return IndexHandle(ref, meta)

    def acquire_handle(self, ref: layout.IndexRef, deadline: float) -> IndexHandle:
        """The handle of ``ref`` with one more reference (single-flight open)."""
        if not isinstance(ref, layout.IndexRef):
            raise TypeError("an IndexRef is required")
        key = ref.key
        while True:
            with self._lock:
                if self._closed:
                    raise LoaderError("loader_closed")
                h = self._handles.get(key)
                if h is not None:
                    if (Path(h.ref.path), h.ref.sha256, h.ref.index_format) != (Path(ref.path), ref.sha256, ref.index_format):
                        raise IndexUnavailable("index_generation_mismatch")
                    h.refs += 1
                    h.last_used = time.monotonic()
                    self._handles.move_to_end(key)
                    return h
                op = self._opening.get(key)
                owner = op is None
                if owner:
                    op = self._opening[key] = _Opening()
            if not owner:
                if not op.done.wait(remaining(deadline, self.settings.open_wait_s)):
                    raise LoaderBusy("index_open_busy")
                if op.error is not None:              # a new exception per waiter (not one object in N threads)
                    raise type(op.error)(op.error.reason)
                continue
            try:
                self.open_slots.acquire(remaining(deadline, self.settings.open_wait_s))
                try:
                    h = self._open_handle(ref)
                finally:
                    self.open_slots.release()
                self._insert(h, deadline)
            except LoaderError as exc:
                self._count("open_failures")
                with self._lock:
                    self._opening.pop(key, None)
                op.error = exc
                op.done.set()
                raise
            except BaseException:
                with self._lock:
                    self._opening.pop(key, None)
                op.error = LoaderError("index_open_failed")
                op.done.set()
                raise
            self._count("opens")
            op.done.set()
            return h

    def _insert(self, h: IndexHandle, deadline: float) -> None:
        """Closes idle handles (``idle_close_s``) and, at ``max_open_indexes``, the least recently used
        unreferenced one; waits (bounded) when every open handle is in use; then adds ``h`` with one
        reference, in the same critical section (the limit holds with concurrent opens). A loader closed
        while ``h`` was being opened, or while waiting here, registers nothing (``loader_closed``)."""
        end = time.monotonic() + remaining(deadline, self.settings.open_wait_s)
        with self._lock:
            if self._closed:
                raise LoaderError("loader_closed")
            now = time.monotonic()
            # ``idle`` / ``victim``, never ``h``: rebinding ``h`` here registered a closed handle (V-N2-01)
            for idle in [o for o in self._handles.values() if o.refs == 0 and now - o.last_used > self.settings.idle_close_s]:
                self._close_locked(idle)
            while len(self._handles) >= self.settings.max_open_indexes:
                victim = next((o for o in self._handles.values() if o.refs == 0), None)
                if victim is not None:
                    self._close_locked(victim)
                    continue
                left = end - time.monotonic()
                if left <= 0:
                    raise LoaderBusy("open_index_limit")
                self._lock.wait(left)
                if self._closed:                       # close() notifies: end the wait now
                    raise LoaderError("loader_closed")
            self._opening.pop(h.key, None)
            h.refs = 1
            self._handles[h.key] = h               # last: nothing after it can fail with h registered

    def _close_locked(self, h: IndexHandle) -> None:
        h.closed = True
        self._handles.pop(h.key, None)
        self.pool.close_handle(h)
        self.cache.drop_where(lambda k, key=h.key: k[:2] == key)
        self.counters["closes"] += 1

    def release_handle(self, h: IndexHandle) -> None:
        with self._lock:
            h.refs -= 1
            if h.refs < 0:
                raise RuntimeError("handle released more than acquired")
            h.last_used = time.monotonic()
            if self._closed and h.refs == 0 and not h.closed:
                self._close_locked(h)                  # the last session of a closed loader ends
            self._lock.notify_all()

    def prepare(self, refs: Iterable[layout.IndexRef], *, deadline_s: float = 600.0) -> None:
        """Opens and checks every index once (start-up): a wrong file stops the start (IndexUnavailable),
        and the first requests do not pay the SHA-256. The handles stay open while unreferenced until
        ``idle_close_s`` / ``max_open_indexes``; a later re-open of the unchanged file is not hashed again."""
        deadline = time.monotonic() + deadline_s
        for r in refs:
            self.release_handle(self.acquire_handle(r, deadline))

    def handles(self) -> list[dict[str, Any]]:
        """The open generations (observable, e.g. before removing an old generation's file)."""
        with self._lock:
            return [{"source_id": h.ref.source_id, "generation": h.ref.generation, "refs": h.refs}
                    for h in self._handles.values()]

    def close_idle(self) -> int:
        with self._lock:
            hs = [h for h in self._handles.values() if h.refs == 0]
            for h in hs:
                self._close_locked(h)
            return len(hs)

    def close(self) -> None:
        """No new session or handle afterwards (``loader_closed``). Unreferenced handles close now; a
        handle a running session still uses stays valid and closes when that session ends."""
        with self._lock:
            self._closed = True
            for h in [h for h in self._handles.values() if h.refs == 0]:
                self._close_locked(h)
            self._lock.notify_all()
        self.pool.close_all()

    # --- searches -----------------------------------------------------------------------------------
    def session(self, refs: Sequence[layout.IndexRef], *, deadline: float | None = None) -> "Session":
        if deadline is None:
            deadline = time.monotonic() + self.settings.request_timeout_s
        return Session(self, list(refs), deadline)

    def stats(self) -> dict[str, Any]:
        c = self.cache
        lookups = c.stats["hits"] + c.stats["misses"]
        return {**{k: (dict(v) if isinstance(v, dict) else v) for k, v in self.counters.items()},
                "cache": {**c.stats, "entries": len(c), "used_bytes": c.used, "peak_bytes": c.peak,
                          "capacity_bytes": c.capacity, "hit_rate": round(c.stats["hits"] / lookups, 4) if lookups else None},
                "transient": {"used_bytes": self.budget.used, "peak_bytes": self.budget.peak,
                              "total_bytes": self.budget.total, "timeouts": self.budget.timeouts,
                              "refused": self.budget.refused},
                "connections": {"open": self.pool.total, "peak": self.pool.peak, "opened": self.pool.opened,
                                "timeouts": self.pool.timeouts},
                "search_slots": {"peak": self.search_slots.peak, "timeouts": self.search_slots.timeouts},
                "open_slots": {"peak": self.open_slots.peak, "timeouts": self.open_slots.timeouts},
                "handles": len(self._handles)}


class Session:
    """One request's view: one generation per source, its pins and its reservation. Not thread-safe
    (one request = one thread); nothing in it is shared with another session."""

    def __init__(self, loader: RegionalIndexLoader, refs: list[layout.IndexRef], deadline: float) -> None:
        if len({r.source_id for r in refs}) != len(refs):
            raise LoaderError("source_given_twice")        # one generation per source per request (IL-13)
        self._loader = loader
        self._refs = refs
        self._deadline = deadline
        self._handles: list[IndexHandle] = []
        self._pins: list[tuple] = []
        self._reserved = 0
        self._slot = False

    def __enter__(self) -> "Session":
        L = self._loader
        L._count("sessions")
        try:
            if time.monotonic() >= self._deadline:
                raise LoaderBusy("deadline")
            L.search_slots.acquire(remaining(self._deadline, L.settings.acquire_wait_s))
            self._slot = True
            for r in self._refs:
                self._handles.append(L.acquire_handle(r, self._deadline))
        except LoaderError as exc:
            L._count("errors", exc.reason)
            self._exit()
            raise
        except BaseException:
            self._exit()
            raise
        return self

    def __exit__(self, *exc: Any) -> None:
        self._exit()

    def _exit(self) -> None:
        L = self._loader
        for key in self._pins:
            L.cache.unpin(key)
        self._pins.clear()
        L.budget.release(self._reserved)
        self._reserved = 0
        for h in self._handles:
            L.release_handle(h)
        self._handles.clear()
        if self._slot:
            L.search_slots.release()
            self._slot = False

    @property
    def generations(self) -> dict[str, str]:
        return {h.ref.source_id: h.ref.generation for h in self._handles}

    def _wait(self) -> float:
        return remaining(self._deadline, self._loader.settings.acquire_wait_s)

    def _reserve(self, n: int) -> None:
        self._loader.budget.reserve(n, self._wait())
        self._reserved += n

    def _unreserve(self, n: int) -> None:
        n = min(n, self._reserved)
        self._loader.budget.release(n)
        self._reserved -= n

    def _rows(self, h: IndexHandle, x: float, y: float, totals: list[int]) -> list[_Row]:
        L, s = self._loader, self._loader.settings
        conn = L.pool.acquire(h, self._wait())
        broken = False
        try:
            conn.deadline = self._deadline
            out = []
            for rid, ref, val, det, minx, miny, maxx, maxy, n, v in conn.execute(_ROWS_SQL, (x, x, y, y)):
                if not (minx <= x <= maxx and miny <= y <= maxy):     # exact float64 box (IL-2)
                    continue
                totals[0] += 1
                totals[1] += n
                if totals[0] > s.max_candidates:
                    raise LoaderLimit("too_many_candidates")
                if totals[1] > s.max_candidate_wkb_bytes:
                    raise LoaderLimit("candidate_bytes_exceeded")
                out.append(_Row(rid, ref, val, det, n, v))
            return out
        except sqlite3.Error as exc:
            broken = True
            raise (LoaderBusy("deadline") if time.monotonic() > self._deadline else LoaderError("read_failed")) from exc
        finally:
            conn.deadline = 0.0
            L.pool.release(h, conn, broken=broken)

    def candidates(self, x: float, y: float) -> list[Candidate]:
        """Every component of every source whose exact bounding box holds (x, y), with its parsed geometry.
        Raises LoaderError (Busy / Limit / IndexUnavailable / read_failed / memory); never a partial list.

        The candidates (and anything built from them, e.g. the engine's index) are valid only inside the
        session: their memory is counted in this session's reservation or kept pinned in the cache until
        the session ends. Keeping them after the session would hold memory the budget no longer counts."""
        if not self._handles:
            raise LoaderError("session_not_open")
        if not all(type(v) in (int, float) and math.isfinite(v) for v in (x, y)):
            raise ValueError("the point is not a pair of finite numbers")
        L = self._loader
        L._count("searches")
        try:
            if time.monotonic() >= self._deadline:
                raise LoaderBusy("deadline")
            return self._candidates(float(x), float(y))
        except LoaderError as exc:
            L._count("errors", exc.reason)
            raise
        except MemoryError:
            L.cache.drop_unpinned()
            L._count("errors", "memory")
            raise LoaderError("memory") from None

    def _candidates(self, x: float, y: float) -> list[Candidate]:
        L, s = self._loader, self._loader.settings
        totals = [0, 0]
        per_source = [(h, self._rows(h, x, y, totals)) for h in self._handles]
        plan: list[tuple[IndexHandle, _Row, Any]] = []
        need = 0
        cost = s.cost
        read_peak = 0
        for h, rows in per_source:
            for r in rows:
                key = (h.ref.source_id, h.ref.generation, r.feature_ref)
                g = L.cache.pin(key, self._pins)            # pinned and recorded together (V-N2-02)
                if g is not None:
                    need += s.expansion_fixed_bytes             # the engine entry and result of a cached one
                else:
                    need += cost.resident(r.wkb_bytes, r.vertices)
                    read_peak = max(read_peak, cost.read(r.wkb_bytes))   # one read at a time (V-N2-03)
                plan.append((h, r, g))
        base = self._reserved
        self._reserve(need + read_peak)                        # before any geometry is read (IL-15)
        try:
            for h in self._handles:
                misses = [(r, i) for i, (hh, r, g) in enumerate(plan) if hh is h and g is None]
                if misses:
                    self._load(h, misses, plan)
        except BaseException:
            self._unreserve(self._reserved - base)             # nothing of this call is returned or kept
            raise
        self._unreserve(read_peak)                             # raw WKB and transients are gone
        out = []
        for h, r, g in plan:
            out.append(Candidate(h.ref.source_id, r.feature_ref, g, r.validity, r.detail))
        return out

    def _load(self, h: IndexHandle, misses: list[tuple[_Row, int]], plan: list) -> None:
        L, s = self._loader, self._loader.settings
        conn = L.pool.acquire(h, self._wait())
        broken = False
        try:
            conn.deadline = self._deadline
            for r, i in misses:
                key = (h.ref.source_id, h.ref.generation, r.feature_ref)
                cost = s.cost.resident(r.wkb_bytes, r.vertices)

                def read(rid=r.id, n=r.wkb_bytes, v=r.vertices):
                    """The raw WKB lives only in here (freed when the parse returns, with the cursor)."""
                    row = conn.execute("SELECT wkb FROM components WHERE id = ?", (rid,)).fetchone()
                    if row is None or len(row[0]) != n:
                        raise LoaderError("read_failed")
                    g = shapely.from_wkb(row[0])
                    if shapely.get_num_coordinates(g) != v:     # the reserved size was computed from v
                        raise LoaderError("read_failed")
                    return g
                g, cached = L.cache.load(key, cost, read, self._wait(), self._pins)
                if cached:
                    self._unreserve(cost - s.expansion_fixed_bytes)   # its bytes are now the cache's
                plan[i] = (h, r, g)
        except sqlite3.Error as exc:
            broken = True
            raise (LoaderBusy("deadline") if time.monotonic() > self._deadline else LoaderError("read_failed")) from exc
        except (shapely.errors.GEOSException, ValueError, TypeError) as exc:
            raise LoaderError("read_failed") from exc
        finally:
            conn.deadline = 0.0
            L.pool.release(h, conn, broken=broken)

    def scan(self, source_id: str, bbox: tuple[float, float, float, float], columns: Sequence[str] = (), *,
             max_components: int, batch_wkb_bytes: int = SCAN_BATCH_WKB_BYTES) -> Iterator[list[ScanItem]]:
        """Every component of ``source_id`` whose exact bounding box meets ``bbox`` (minx, miny, maxx, maxy; edges
        included), in ``feature_ref`` order, in batches. The box is a candidate filter: the caller tests the
        geometry. ``columns``: the hazard's own attribute columns to read (opaque here).

        More than ``max_components`` -> LoaderLimit before any geometry is read. A batch is valid only until the
        next one is asked for: drop it (and anything that keeps its geometries) first, its reservation is
        given back then. Any failure raises LoaderError; batches already given are then not a result."""
        h = next((h for h in self._handles if h.ref.source_id == source_id), None)
        if h is None:
            raise LoaderError("source_not_in_session")
        box = tuple(bbox)
        if len(box) != 4 or not all(type(v) in (int, float) and math.isfinite(v) for v in box) \
                or box[0] > box[2] or box[1] > box[3]:
            raise ValueError("the bounding box is not four finite numbers in order")
        L = self._loader
        L._count("searches")
        try:
            rows, attr_row_bytes = self._scan_rows(h, box, tuple(columns), max_components)
            self._reserve(len(rows) * L.settings.expansion_fixed_bytes)     # the row list, until the session ends
            start = 0
            while start < len(rows):
                end, wkb = start, 0
                while end < len(rows) and (end == start or wkb + rows[end][0].wkb_bytes <= batch_wkb_bytes):
                    wkb += rows[end][0].wkb_bytes
                    end += 1
                part = rows[start:end]
                cost = L.settings.cost
                need = sum(cost.resident(r.wkb_bytes, r.vertices) + attr_row_bytes + _ATTR_BYTES_PER_BYTE * a
                           for r, a in part) \
                    + max(cost.read(r.wkb_bytes) + _ATTR_READ_PER_BYTE * a for r, a in part) + _ATTR_READ_FIXED
                self._reserve(need)                                         # before any geometry is read (IL-15)
                try:
                    yield self._scan_batch(h, [r for r, _ in part], tuple(columns))
                finally:
                    self._unreserve(need)
                start = end
        except LoaderError as exc:
            L._count("errors", exc.reason)
            raise
        except MemoryError:
            L._count("errors", "memory")
            raise LoaderError("memory") from None

    def _scan_rows(self, h: IndexHandle, box: tuple, columns: tuple[str, ...],
                   max_components: int) -> tuple[list[tuple[_Row, int]], int]:
        """[(row, stored attribute bytes)] in feature_ref order and the fixed bytes of one attribute row."""
        L = self._loader
        conn = L.pool.acquire(h, self._wait())
        broken = False
        try:
            conn.deadline = self._deadline
            if not set(columns) <= {r[1] for r in conn.execute("PRAGMA table_info(attributes)")}:
                raise LoaderError("attribute_column_missing")
            size = " + ".join(f'coalesce(octet_length(a."{c}"), 0)' for c in columns) or "0"
            out: list[tuple[_Row, int]] = []
            for rid, ref, val, det, minx, miny, maxx, maxy, n, v, aid, abytes in conn.execute(
                    "SELECT c.id, c.feature_ref, c.validity, c.detail, c.minx, c.miny, c.maxx, c.maxy, length(c.wkb), "
                    f"c.vertices, a.id, {size} FROM component_rtree r JOIN components c ON c.id = r.id "
                    "LEFT JOIN attributes a ON a.id = c.id "
                    "WHERE r.minx <= ? AND r.maxx >= ? AND r.miny <= ? AND r.maxy >= ?", (box[2], box[0], box[3], box[1])):
                if minx > box[2] or maxx < box[0] or miny > box[3] or maxy < box[1]:     # exact float64 boxes
                    continue
                if aid is None:
                    raise LoaderError("attributes_incomplete")
                if len(out) >= max_components:
                    raise LoaderLimit("too_many_components")
                out.append((_Row(rid, ref, val, det, n, v), abytes))
            out.sort(key=lambda p: p[0].feature_ref)
            return out, sys.getsizeof(dict.fromkeys(columns)) + _ATTR_VALUE_BYTES * len(columns)
        except sqlite3.Error as exc:
            broken = True
            raise (LoaderBusy("deadline") if time.monotonic() > self._deadline else LoaderError("read_failed")) from exc
        finally:
            conn.deadline = 0.0
            L.pool.release(h, conn, broken=broken)

    def _scan_batch(self, h: IndexHandle, rows: list[_Row], columns: tuple[str, ...]) -> list[ScanItem]:
        L = self._loader
        conn = L.pool.acquire(h, self._wait())
        broken = False
        names = "".join(f', a."{c}"' for c in columns)
        try:
            conn.deadline = self._deadline
            out = []
            for r in rows:
                if time.monotonic() > self._deadline:
                    raise LoaderBusy("deadline")
                row = conn.execute(f"SELECT c.wkb{names} FROM components c JOIN attributes a ON a.id = c.id "
                                   "WHERE c.id = ?", (r.id,)).fetchone()
                if row is None or len(row[0]) != r.wkb_bytes:
                    raise LoaderError("read_failed")
                g = shapely.from_wkb(row[0])
                if shapely.get_num_coordinates(g) != r.vertices:     # the reserved size was computed from it
                    raise LoaderError("read_failed")
                out.append(ScanItem(r.feature_ref, g, r.validity, dict(zip(columns, row[1:]))))
                del row
            return out
        except sqlite3.Error as exc:
            broken = True
            raise (LoaderBusy("deadline") if time.monotonic() > self._deadline else LoaderError("read_failed")) from exc
        except (shapely.errors.GEOSException, ValueError, TypeError) as exc:
            raise LoaderError("read_failed") from exc
        finally:
            conn.deadline = 0.0
            L.pool.release(h, conn, broken=broken)

    def attributes(self, source_id: str, feature_refs: Iterable[str]) -> dict[str, dict[str, Any]]:
        """The ``attributes`` row of each feature_ref of this session's generation of ``source_id``. A
        missing reference is an error (never a partial mapping)."""
        refs = list(dict.fromkeys(feature_refs))
        h = next((h for h in self._handles if h.ref.source_id == source_id), None)
        if h is None:
            raise LoaderError("source_not_in_session")
        if not refs:
            return {}
        L = self._loader
        conn = L.pool.acquire(h, self._wait())
        broken = False
        out: dict[str, dict[str, Any]] = {}
        try:
            conn.deadline = self._deadline
            cols = [r[1] for r in conn.execute("PRAGMA table_info(attributes)") if r[1] != "id"]
            size = " + ".join(f"coalesce(octet_length(a.\"{c}\"), 0)" for c in cols) or "0"
            row_bytes = sys.getsizeof(dict.fromkeys(["feature_ref", *cols])) + _ATTR_VALUE_BYTES * (len(cols) + 1)
            for i in range(0, len(refs), _IN_SIZES[-1]):
                part = refs[i:i + _IN_SIZES[-1]]
                width = next(n for n in _IN_SIZES if n >= len(part))
                part = part + [part[-1]] * (width - len(part))     # a repeated reference matches the same row
                marks = ",".join("?" * width)
                n, total, largest = conn.execute(
                    f"SELECT count(*), coalesce(sum(r), 0), coalesce(max(r), 0) FROM (SELECT {size} + "
                    f"octet_length(c.feature_ref) AS r FROM components c JOIN attributes a ON a.id = c.id "
                    f"WHERE c.feature_ref IN ({marks}))", part).fetchone()
                read = _ATTR_READ_PER_BYTE * largest + _ATTR_READ_FIXED
                self._reserve(n * row_bytes + _ATTR_BYTES_PER_BYTE * total + read)   # before any value is read
                cur = conn.execute(f"SELECT c.feature_ref, a.* FROM components c JOIN attributes a ON a.id = c.id "
                                   f"WHERE c.feature_ref IN ({marks})", part)
                names = [d[0] for d in cur.description]
                for row in cur:
                    out[row[0]] = {k: v for k, v in zip(names[2:], row[2:])}
                del cur
                self._unreserve(read)                              # SQLite's copy is gone; the values stay
        except sqlite3.Error as exc:
            broken = True
            raise LoaderError("read_failed") from exc
        except MemoryError:
            L._count("errors", "memory")
            raise LoaderError("memory") from None
        finally:
            conn.deadline = 0.0
            L.pool.release(h, conn, broken=broken)
        if len(out) != len(refs):
            raise LoaderError("attributes_incomplete")
        return out
