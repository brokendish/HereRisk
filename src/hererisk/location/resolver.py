"""Location Resolver (Phase 4-N.2): a point's relation to the registered N03 administrative areas.

Contract: docs/api/location-resolver-contract-v0.1.md (chapter 2). Reads the index built by
``hererisk.location.admin_index``; nothing is loaded into memory at start but the index metadata.

Per point (``resolve``):

1. the R-tree gives the areas whose bounding box lies within the tolerance (``BOUNDARY_TOLERANCE_M``,
   10 m, as a degree distance on the longitude scale: the same tolerance as ``N03Municipalities`` and the
   providers' ``_Region``). The R-tree stores 32-bit floats rounded outwards, so it never misses an area;
   it is never used as the relation itself
2. only those areas' geometries are read (WKB) and tested with GEOS ``dwithin``; the areas within the
   tolerance are the point's candidates
3. per municipality (and per prefecture set in ``region_relation``) only the candidates are merged (GEOS
   union of the whole candidate features, per point), so seams between features of one municipality, and
   borders inside a prefecture set, are not boundaries; features farther than the tolerance cannot change
   the result. The stored geometries are the N03 features as parsed (nothing merged in the index,
   repaired or simplified)

States: ``inside`` (one municipality, farther than the tolerance from its edge), ``near_boundary`` (every
area within the tolerance listed; never forced to one prefecture), ``outside_admin_area`` (national
registration, no area within the tolerance), ``outside_registered_area`` (partial registration: the
outside may be another prefecture, never called "sea"), ``failed`` (read failure or no free connection:
no partial candidates).

Concurrency: read-only SQLite connections in a bounded pool; a connection is held for the whole decision of
a point (read, WKB parse, GEOS), so at most ``connections`` decisions run at once. A free one is waited for
at most ``acquire_wait_s``, else ``failed`` (``busy``).

Memory (Phase 4-N.4.2, V-N2-04; ``ResolverLimits``, ``C_admin`` = ``resolver.reserved_bytes``): the candidate
rows are streamed without their WKB; more than ``max_candidates`` or ``max_candidate_wkb_bytes`` is
``failed`` (``too_many_candidates`` / ``candidate_bytes_exceeded``), never "outside". Before any WKB is read,
the decision reserves from one pool of ``reserved_bytes``: the resident geometries, the read peak of one
area at a time and the working memory of the union complexity check. After parsing, the check bounds the
nodes of the unions it will run (``union_complexity``, Phase 4-N.4.4: input vertices + 2 x an upper bound of
the touching / crossing segment pairs + 2 x rings), the read and check memory is given back and the unions'
memory (``union_node_bytes`` x nodes + ``union_fixed_bytes``) is reserved *before* any union runs; a wait
that runs out is ``busy``, a decision that cannot fit the pool is ``failed`` (``memory_limit``; the check
itself may fail with ``too_many_segments`` / ``complexity_timeout`` / ``not_finite``). Only one union is
alive at a time. The geometries
live only inside the decision (``resolve`` and ``region_relation``) and the reservation is given back when it
ends: a ``ResolvedLocation`` holds the candidate areas' ids, not their geometry; ``region_relation`` reads
the areas of the set again (same index, same rows) under its own slot and reservation. The result of a
point is a new object per call; nothing mutable is shared between requests.
"""

from __future__ import annotations

import math
import queue
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import shapely

from hererisk.common.memory import BudgetBusy, BudgetLimit, ByteBudget, GeometryCost
from hererisk.location import union_complexity
from hererisk.location.admin_index import AdminIndexError, read_meta, registration, sha256_file
from hererisk.location.n03_municipality import BOUNDARY_TOLERANCE_M

INSIDE, NEAR, OUTSIDE_ADMIN, OUTSIDE_REGISTERED, FAILED = (
    "inside", "near_boundary", "outside_admin_area", "outside_registered_area", "failed")


class ResolverInputError(ValueError):
    """The point is not a pair of finite numbers in range (the caller validates first)."""


class ResolverFailed(RuntimeError):
    """``region_relation`` could not decide (``reason``: busy / read_failed / too_many_candidates /
    candidate_bytes_exceeded / memory_limit / memory). The caller answers an error, never a guess."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ResolverBusy(ResolverFailed):
    """No resolver slot (or reservation) became free within ``acquire_wait_s``."""

    def __init__(self, reason: str = "busy") -> None:
        super().__init__("busy")


MiB = 1 << 20


@dataclass(frozen=True)
class ResolverLimits:
    """The Location Resolver's bounds (``resolver.*`` in ``conf/common/location-resources.json``; the
    defaults equal its defaults, a test keeps them equal)."""
    reserved_bytes: int = 16 * MiB                 # C_admin
    max_candidates: int = 64
    max_candidate_wkb_bytes: int = 4 * MiB
    union_node_bytes: int = 640                    # GEOS union memory per node of union_complexity.Bound
    union_fixed_bytes: int = MiB
    sqlite_cache_kib: int = 512
    cost: GeometryCost = GeometryCost()
    check_timeout_s: float = 0.5                   # the union complexity check (not a setting)
    decision_fixed_bytes: int = 512 << 10          # per decision: Python objects, cursors, allocator regrowth
                                                   # (measured excess of small decisions <= 214 KB; not a setting)

    @classmethod
    def from_settings(cls, s: Any) -> "ResolverLimits":
        """From ``hererisk.common.loader.resources.ResourceSettings`` (duck-typed: no Loader import here)."""
        return cls(s.resolver_reserved_bytes, s.resolver_max_candidates, s.resolver_max_candidate_wkb_bytes,
                   s.resolver_union_node_bytes, s.resolver_union_fixed_bytes, s.sqlite_cache_kib, s.cost)

    # The memory of one decision (Phase 4-N.4.4, R1-H02), reserved in steps (each a bounded wait):
    #   base:  a fixed part + the parsed areas (resident) + the read peak of one area -- before any WKB is read
    #   after the parse the read peak is given back; when two or more areas are merged, the complexity
    #   check's working memory (``union_complexity.work_bytes`` of the merged areas' vertices) is reserved,
    #   the check runs, its memory is given back, and the union's is reserved *before* the union runs:
    #   union: ``union_node_bytes x Bound.nodes + union_fixed_bytes``; with no merge, one area's boundary
    #          (its resident size) + fixed
    def resident(self, rows: Iterable[tuple[int, int]]) -> int:
        return sum(self.cost.resident(w, n) for w, n in rows)

    def read(self, rows: Iterable[tuple[int, int]]) -> int:
        return max((self.cost.read(w) for w, _ in rows), default=0)

    def check(self, rows: Iterable[tuple[int, int]]) -> int:
        return union_complexity.work_bytes(sum(n for _, n in rows))

    def single(self, rows: Iterable[tuple[int, int]]) -> int:
        """No merge: the largest area's boundary (a copy, its resident size) and the predicates' temporaries
        (``contains`` / ``dwithin`` index the edges: measured up to 0.45 x resident + 214 KB over the old
        reservation) -> 1.5 x resident + 256 KiB (Phase 4-N.4.4, research/load_peak.py resolver)."""
        return int(1.5 * max((self.cost.resident(w, n) for w, n in rows), default=0)) + (256 << 10)

    def union(self, bound: union_complexity.Bound) -> int:
        return self.union_node_bytes * bound.nodes + self.union_fixed_bytes

    def need(self, rows: Iterable[tuple[int, int]]) -> int:
        """What a decision on these areas holds at most before any union is known: the resident areas plus the
        larger of the read peak and one area's boundary (the start check uses it for each area alone)."""
        rows = list(rows)
        return self.decision_fixed_bytes + self.resident(rows) + max(self.read(rows), self.single(rows))


def tolerance_deg(lat: float) -> float:
    return BOUNDARY_TOLERANCE_M / (111320.0 * max(0.01, math.cos(math.radians(lat))))


@dataclass(frozen=True)
class _Area:
    prefecture_code: str
    municipality_code: str
    unassigned: bool
    prefecture_name: str
    municipality_name: str
    geometry: Any


@dataclass(frozen=True)
class _Near:
    """A candidate area of a resolved point: what ``region_relation`` needs to read it again (no geometry)."""
    id: int
    prefecture_code: str
    wkb_bytes: int
    vertices: int


@dataclass(frozen=True)
class ResolvedLocation:
    status: str
    lat: float
    lon: float
    tolerance_deg: float
    coverage: str
    prefectures: tuple[dict[str, Any], ...] = ()
    municipalities: tuple[dict[str, Any], ...] = ()
    reason: str | None = None
    source: dict[str, Any] = field(default_factory=dict)
    _near: tuple[_Near, ...] = field(default=(), repr=False, compare=False)    # the candidate areas' ids only
    _origin: int = field(default=0, repr=False, compare=False)                 # the resolver that made it

    @property
    def complete(self) -> bool:
        return self.status != FAILED

    def view(self) -> dict[str, Any]:
        out = {"status": self.status, "complete": self.complete, "prefectures": list(self.prefectures),
               "municipalities": list(self.municipalities), "tolerance_m": BOUNDARY_TOLERANCE_M,
               "coverage": self.coverage, "source": self.source}
        if self.reason:
            out["reason"] = self.reason
        return out


def _local(areas: Iterable[_Area], x: float, y: float, tol: float) -> Any:
    """The union of the candidate areas (those within the tolerance), not clipped.

    Clipping before the union was tried and rejected (Tokyo comparison): both ``clip_by_rect`` and an
    ``intersection`` with a box rebuild each feature's shared edge on its own, so the union of the clipped
    neighbours keeps a seam (a boundary that the union of the whole features does not have). Areas farther
    than the tolerance cannot change the relation within the tolerance, so only the candidates are merged."""
    parts = [a.geometry for a in areas]
    return shapely.union_all(parts) if len(parts) > 1 else parts[0]


def _relation(areas: list[_Area], pt: Any, x: float, y: float, tol: float) -> str | None:
    """``_Region.relation`` on the union of ``areas`` (all within the tolerance), computed locally."""
    if not areas:
        return None
    g = _local(areas, x, y, tol)
    if g.contains(pt) and not shapely.dwithin(g.boundary, pt, tol):
        return INSIDE
    return "boundary"


class LocationResolver:
    def __init__(self, index: Path, *, regions_file: Path | None = None, connections: int = 4,
                 acquire_wait_s: float = 0.5, verify_sources: bool = True,
                 limits: ResolverLimits | None = None) -> None:
        """Opens the index (complete, this format). With ``regions_file`` the registered prefectures and,
        with ``verify_sources``, the SHA-256 of each N03 ZIP must equal the index's (else AdminIndexError).
        An area that could never be decided within ``limits`` (alone more than the reservation pool or the
        candidate byte limit) stops the start (AdminIndexError)."""
        self.limits = limits or ResolverLimits()
        self._budget = ByteBudget(self.limits.reserved_bytes)
        self._token = id(self)
        self.meta = read_meta(index)
        if regions_file is not None:
            regs = registration(regions_file)
            if [r["prefecture_code"] for r in regs] != self.meta["prefectures"]:
                raise AdminIndexError("the administrative-area index was built from another registration")
            for r in regs:
                f = self.meta["files"][r["prefecture_code"]]
                if r["path"].name != f["file_name"] or (verify_sources and sha256_file(r["path"]) != f["sha256"]):
                    raise AdminIndexError("a registered N03 file differs from the indexed one; rebuild the index")
        self.coverage = self.meta["coverage"]
        self.source = {"dataset": "N03", "index_format": self.meta["index_format"], "built_at": self.meta["built_at"],
                       "files": [{"prefecture_code": p, "file": f["file"], "reference_date": f["reference_date"]}
                                 for p, f in self.meta["files"].items()]}
        self._acquire_wait_s = acquire_wait_s
        self._pool: queue.Queue = queue.Queue()
        self._all: list[sqlite3.Connection] = []
        try:
            for _ in range(max(1, connections)):
                c = sqlite3.connect(f"file:{Path(index)}?mode=ro", uri=True, check_same_thread=False)
                c.execute(f"PRAGMA cache_size = -{int(self.limits.sqlite_cache_kib)}")
                c.execute("SELECT count(*) FROM area_rtree WHERE id = 0").fetchone()
                self._all.append(c)
                self._pool.put(c)
            worst = max((self.limits.need([(w, n)]) for w, n in self._all[0].execute(
                "SELECT length(wkb), vertices FROM areas")), default=0)
            biggest = self._all[0].execute("SELECT coalesce(max(length(wkb)), 0) FROM areas").fetchone()[0]
        except sqlite3.Error as exc:
            self.close()
            raise AdminIndexError("administrative-area index unreadable") from exc
        if worst > self.limits.reserved_bytes or biggest > self.limits.max_candidate_wkb_bytes:
            self.close()
            raise AdminIndexError("an administrative area exceeds the resolver's memory limits")

    def municipality_names(self) -> tuple[dict[str, dict[str, str]], dict[str, int]]:
        """Start-up (Phase 4-N.7, the address provider): every municipality code of the index with its
        prefecture / municipality names as N03 gives them (no geometry is read), and the feature count per
        prefecture. Read on a pooled connection."""
        with self._slot() as conn:
            names, counts = {}, {}
            for code, pref, pref_name, name in conn.execute(
                    "SELECT municipality_code, prefecture_code, prefecture_name, municipality_name FROM areas ORDER BY id"):
                names[code] = {"prefecture": pref_name, "prefecture_code": pref, "municipality": name}
                counts[pref] = counts.get(pref, 0) + 1
        return names, counts

    def close(self) -> None:
        for c in self._all:
            c.close()
        self._all.clear()

    def _failed(self, lat, lon, tol, reason: str) -> ResolvedLocation:
        return ResolvedLocation(FAILED, lat, lon, tol, self.coverage, reason=reason, source=self.source,
                                _origin=self._token)

    @contextmanager
    def _slot(self):
        """One connection = one concurrent decision: the read, the WKB parse and the GEOS work of a point all
        happen while it is held, so the transient memory is bounded by ``connections`` whatever the number of
        calling threads (measured in Phase 4-N.2: without this bound the RSS grew with the threads)."""
        try:
            conn = self._pool.get(timeout=self._acquire_wait_s)
        except queue.Empty:
            raise ResolverBusy("no free resolver slot") from None
        try:
            yield conn
        finally:
            self._pool.put(conn)

    def _rows(self, conn: sqlite3.Connection, x: float, y: float, tol: float) -> list[tuple]:
        """The R-tree candidates without their WKB (streamed; limits checked before anything is parsed)."""
        out, total = [], 0
        for row in conn.execute(
                "SELECT a.id, a.prefecture_code, a.municipality_code, a.unassigned, a.prefecture_name, "
                "a.municipality_name, length(a.wkb), a.vertices FROM area_rtree r JOIN areas a ON a.id = r.id "
                "WHERE r.maxx >= ? AND r.minx <= ? AND r.maxy >= ? AND r.miny <= ? ORDER BY a.id",
                (x - tol, x + tol, y - tol, y + tol)):
            out.append(row)
            total += row[6]
            if len(out) > self.limits.max_candidates:
                raise ResolverFailed("too_many_candidates")
            if total > self.limits.max_candidate_wkb_bytes:
                raise ResolverFailed("candidate_bytes_exceeded")
        return out

    def _geometry(self, conn: sqlite3.Connection, rid: int, wkb_bytes: int, vertices: int) -> Any:
        """One area's geometry; the raw WKB lives only in here. A row that does not match its stored length
        or vertices (the reservation was computed from them) is a read failure."""
        row = conn.execute("SELECT wkb FROM areas WHERE id = ?", (rid,)).fetchone()
        if row is None or len(row[0]) != wkb_bytes:
            raise ResolverFailed("read_failed")
        g = shapely.from_wkb(row[0])
        if shapely.get_num_coordinates(g) != vertices:
            raise ResolverFailed("read_failed")
        return g

    @contextmanager
    def _reserved(self, rows: Iterable[tuple[int, int]]):
        """A reservation held for one decision; starts with the base (resident + read)."""
        rows = list(rows)
        hold = _Hold(self._budget, self._acquire_wait_s)
        try:
            hold.take(self.limits.decision_fixed_bytes + self.limits.resident(rows) + self.limits.read(rows))
            yield hold
        finally:
            hold.close()

    def _bounded_union(self, hold: "_Hold", merged: list[Any]) -> int:
        """The union memory of ``merged`` from the complexity bound, computed on a coarse grid first and on
        finer ones (tighter bound, more working memory) only while the union does not fit the pool. Each
        attempt reserves its working memory first and gives it back after. Every attempt is a valid upper
        bound; the first that fits is used. None fits -> ``memory_limit`` before any union."""
        vertices = int(sum(shapely.get_num_coordinates(g) for g in merged))
        pool = self._budget.total
        room = pool - hold.held                            # what this decision could ever add
        k_cap = max(0, (room - self.limits.union_fixed_bytes) // (2 * self.limits.union_node_bytes)) + 1
        best = None
        for factor in union_complexity.FACTORS:
            work = union_complexity.work_bytes(vertices, factor)
            if work > room:
                break                                       # a finer check could never be reserved
            hold.take(work)
            try:                                            # the time limit counts the check, not the wait above
                bound = union_complexity.pair_bound(merged, k_cap=k_cap, max_segments=vertices,
                                                    deadline=time.monotonic() + self.limits.check_timeout_s,
                                                    assignment_factor=factor)
            except union_complexity.ComplexityError as exc:
                if exc.reason != "complexity_limit":
                    raise ResolverFailed(exc.reason) from None
                bound = None                                 # above what could fit: try a finer grid
            finally:
                hold.give(work)
            if bound is not None and not (bound.pairs >= 0 and bound.nodes >= bound.vertices >= 0):
                raise ResolverFailed("complexity_invalid")    # never reserve from an impossible bound
            if bound is not None:
                best = self.limits.union(bound) if best is None else min(best, self.limits.union(bound))
                if best <= room:
                    return best
        raise ResolverFailed("memory_limit")

    def _union_reservation(self, hold: "_Hold", rows: list[tuple[int, int]], groups: list[list[Any]]) -> None:
        """After the areas are parsed: gives back the read peak and the check's memory, and reserves what the
        unions of ``groups`` (sets of geometries, one union alive at a time) need -- computed from the
        complexity bound of every area merged with another (a superset of each group: a safe bound) -- or
        refuses before any union (``memory_limit`` / the check's reason)."""
        hold.give(self.limits.read(rows))                     # the raw WKB is gone
        merged = list({id(g): g for grp in groups if len(grp) > 1 for g in grp}.values())
        need = self.limits.single(rows)
        if merged:
            need = max(need, self._bounded_union(hold, merged))
        hold.take(need)

    def resolve(self, lat: float, lon: float) -> ResolvedLocation:
        if not all(type(v) in (int, float) and math.isfinite(v) for v in (lat, lon)) \
                or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ResolverInputError("the point is not a pair of finite numbers in range")
        x, y, tol = float(lon), float(lat), tolerance_deg(lat)
        try:
            with self._slot() as conn:
                try:
                    rows = self._rows(conn, x, y, tol)
                except sqlite3.Error:
                    return self._failed(lat, lon, tol, "read_failed")
                with self._reserved((r[6], r[7]) for r in rows) as hold:
                    return self._resolve(conn, rows, hold, lat, lon, x, y, tol)   # its geometries die with it
        except ResolverFailed as exc:
            return self._failed(lat, lon, tol, exc.reason)
        except MemoryError:
            return self._failed(lat, lon, tol, "memory")

    def _resolve(self, conn, rows, hold, lat, lon, x, y, tol) -> ResolvedLocation:
        try:
            boxed = [(_Near(rid, p, w, n), _Area(p, m, bool(u), pn, mn, self._geometry(conn, rid, w, n)))
                     for rid, p, m, u, pn, mn, w, n in rows]
        except (sqlite3.Error, shapely.errors.GEOSException, ValueError, TypeError):
            return self._failed(lat, lon, tol, "read_failed")
        pt = shapely.Point(x, y)
        try:
            hits = [(ref, a) for ref, a in boxed if shapely.dwithin(a.geometry, pt, tol)]
            near = [a for _, a in hits]
            if not near:
                status = OUTSIDE_ADMIN if self.coverage == "national" else OUTSIDE_REGISTERED
                return ResolvedLocation(status, lat, lon, tol, self.coverage, source=self.source, _origin=self._token)
            by_code: dict[str, list[_Area]] = {}
            for a in near:
                by_code.setdefault(a.municipality_code, []).append(a)
            groups = [[a.geometry for a in v] for v in by_code.values()]
            groups += [[a.geometry for a in near if a.prefecture_code == p] for p in {a.prefecture_code for a in near}]
            self._union_reservation(hold, [(r[6], r[7]) for r in rows], groups)
            # one union alive at a time, and one union per distinct set of areas (a prefecture whose areas are
            # one municipality's reuses its answer): the same unions as before, never two at once (R1-H02)
            seen: dict[tuple[int, ...], tuple[bool, bool]] = {}

            def contains_and_edge(areas: list[_Area]) -> tuple[bool, bool]:
                key = tuple(id(a) for a in areas)
                if key not in seen:
                    g = _local(areas, x, y, tol)
                    seen[key] = (bool(g.contains(pt)), bool(shapely.dwithin(g.boundary, pt, tol)))
                    del g
                return seen[key]
            munis = []
            for code in sorted(by_code):
                a0 = by_code[code][0]
                inside_g, edge = contains_and_edge(by_code[code])
                munis.append({"code": code, "prefecture_code": a0.prefecture_code, "unassigned": a0.unassigned,
                              "name": None if a0.unassigned else a0.municipality_name,
                              "prefecture": a0.prefecture_name, "contains_point": inside_g, "_edge_near": edge})
            prefs = sorted({a.prefecture_code for a in near})
            pref_rel = []
            for p in prefs:
                c, e = contains_and_edge([a for a in near if a.prefecture_code == p])
                pref_rel.append({"code": p, "relation": INSIDE if c and not e else "boundary"})
            pref_rel = tuple(pref_rel)
            single = len(munis) == 1 and munis[0]["contains_point"] and not munis[0]["_edge_near"]
            for m in munis:
                del m["_edge_near"]
        except (shapely.errors.GEOSException, ValueError, TypeError):
            return self._failed(lat, lon, tol, "read_failed")
        status = INSIDE if single else NEAR
        return ResolvedLocation(status, lat, lon, tol, self.coverage, pref_rel, tuple(munis), source=self.source,
                                _near=tuple(ref for ref, _ in hits), _origin=self._token)

    def region_relation(self, loc: ResolvedLocation, prefecture_set: Iterable[str]) -> str | None:
        """``inside`` / ``boundary`` / None for the union of the prefectures in the set (the providers'
        ``_Region.relation``). Reads the location's candidate areas of the set again (the same rows of this
        resolver's index) under a slot and a reservation, like ``resolve``. Raises ValueError for a failed
        location or one made by another resolver (never guessed), ResolverBusy when no slot / reservation is
        free, ResolverFailed when the areas cannot be read or exceed the limits."""
        if not loc.complete:
            raise ValueError("the location was not resolved")
        if loc._origin != self._token:
            raise ValueError("the location was resolved by another resolver")
        s = set(prefecture_set)
        refs = [n for n in loc._near if n.prefecture_code in s]
        if not refs:
            return None
        try:
            with self._slot() as conn, self._reserved((n.wkb_bytes, n.vertices) for n in refs) as hold:
                return self._region(conn, refs, loc, hold)
        except (sqlite3.Error, shapely.errors.GEOSException, ValueError, TypeError) as exc:
            raise ResolverFailed("read_failed") from exc
        except MemoryError:
            raise ResolverFailed("memory") from None

    def _region(self, conn, refs: list[_Near], loc: ResolvedLocation, hold: "_Hold") -> str | None:
        areas = [_Area(n.prefecture_code, "", False, "", "", self._geometry(conn, n.id, n.wkb_bytes, n.vertices))
                 for n in refs]
        self._union_reservation(hold, [(n.wkb_bytes, n.vertices) for n in refs], [[a.geometry for a in areas]])
        return _relation(areas, shapely.Point(loc.lon, loc.lat), loc.lon, loc.lat, loc.tolerance_deg)


class _Hold:
    """The bytes one decision holds in the resolver's pool; grows with a bounded wait (FIFO pool), never
    beyond the pool (a request that could never be granted is ``memory_limit`` at once, not a wait), and is
    given back whole by ``close`` (also on every failure)."""

    def __init__(self, budget: ByteBudget, wait_s: float) -> None:
        self._budget, self._wait_s, self.held = budget, wait_s, 0

    def take(self, n: int) -> None:
        if n <= 0:
            return
        if self.held + n > self._budget.total:
            raise ResolverFailed("memory_limit")
        try:
            self._budget.reserve(n, self._wait_s)
        except BudgetBusy:
            raise ResolverBusy() from None
        except BudgetLimit:
            raise ResolverFailed("memory_limit") from None
        self.held += n

    def give(self, n: int) -> None:
        n = min(n, self.held)
        if n > 0:
            self._budget.release(n)
            self.held -= n

    def close(self) -> None:
        self.give(self.held)
