"""Upper bound of the work of a GEOS union, computed before the union (Phase 4-N.4.4, R1-H02).

A union of polygons is linear in its noded segments. Two features with few vertices can still make a huge
union (200 vertical x 200 horizontal strips: 2,000 input coordinates, 200,402 output coordinates). This module
bounds the nodes of the union from above, without listing segment pairs and with a bounded working memory,
so that the Location Resolver can reserve the union's memory, or refuse it, before running it.

Nodes of the union (``Bound.nodes``) <= ``N + 2 K + 2 R``:

* ``N``  the input coordinates
* ``K``  an upper bound of the pairs of segments that touch, cross or overlap and are not consecutive in one
         ring: every pair from **different features** that shares a grid cell, plus, for a feature that is
         **not valid** (GEOS), every pair of its own non-consecutive segments that shares a cell. Each such
         pair adds at most two nodes (a crossing splits two segments; a touch or a collinear overlap ends at
         at most two points). Consecutive segments share a vertex already in ``N``. Inside a valid polygon
         non-consecutive segments do not cross or overlap (OGC validity)
* ``R``  the rings: in a valid polygon rings may touch each other at single points (a hole touching the
         shell at one point); such a point is a vertex of one ring and may split one segment of the other:
         at most one node for each ring, counted twice (safe side)

Grid counting: every segment is put in each cell of a square grid that its bounding box touches (its index
range ``[lo_x, hi_x] x [lo_y, hi_y]``). A pair of segments whose index ranges overlap is counted exactly
once, in its reference cell ``(max(lo_x), max(lo_y))``: per cell, ``C(n, 2) - C(n_L, 2) - C(n_B, 2) +
C(n_LB, 2)`` where ``n_L`` / ``n_B`` / ``n_LB`` count the segments of the cell that start left of it / below it
/ both (pairs whose ``max(lo_x)`` is left of the cell, or ``max(lo_y)`` below it, are removed by
inclusion-exclusion). Pairs of one feature are counted the same way and subtracted. No pair is listed.

Why no pair is missed: two segments that touch, cross, overlap or share a vertex have intersecting closed
bounding boxes. On each axis let ``m = max(min_1, min_2)``, a stored float with ``min_i <= m <= max_i``. The
cell index ``floor((v - origin) / h)`` is one rounded subtraction and one rounded division by a positive
constant, both monotone (non-decreasing) in IEEE arithmetic, so the index of ``m`` lies in both segments'
index ranges: their index ranges overlap, and the pair is counted (once). No tolerance is used. Pairs whose
index ranges overlap without touching are counted too (safe side).

The counting is exact integer arithmetic (Phase 4-N.4.5, V-N2-R2 R2-H01): cell indices are range-checked before
their conversion, the x and y of a cell are never multiplied into one int64 unless ``W x H <= 2**62`` is proven
(otherwise the two columns are sorted as they are), the (cell, feature) key uses the dense cell rank with
``A x F <= 2**62`` proven, the counts and sums stay below 2**62, and K / nodes are Python integers. A grid whose
values cannot be represented is coarsened, or the call fails (``not_representable``); a negative term fails
(``arithmetic``). A smaller bound is never returned in place of a failure.

Bounded work: the (segment, cell) assignments ``A`` are counted from the index ranges first (``O(S)``) and
the grid is sized so that ``A <= ASSIGNMENT_FACTOR x S``; the finest acceptable size and two coarser ones
are tried, the smallest bound is kept (each is a valid upper bound). Working memory <= ``work_bytes(S)``
(reserved by the caller beforehand). More than ``max_segments`` segments, a bound above ``k_cap``, a passed
deadline or a coordinate that is not finite raise ``ComplexityError``; the caller answers an explicit
failure, never "outside".

Nothing here decides a relation, repairs, clips or simplifies a geometry; it reads coordinates (and asks
GEOS whether each feature is valid).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
import shapely

ASSIGNMENT_FACTOR = 4            # A <= 4 S (cell assignments per segment, on average) by default
FACTORS = (4, 8, 16)             # finer grids (tighter bounds, more working memory) a caller may retry with
REFINEMENTS = 3                  # cell sizes tried: the finest acceptable one and two coarser
# working memory: work_bytes(n, f) = (_BYTES_PER_SEGMENT + _BYTES_PER_ASSIGNMENT x f) x n + _FIXED, where the
# caller passes n = the input *coordinates* (N >= the segments S, so the reservation is on the safe side) and
# f = the assignment factor of the attempt (A <= f x S): 160 + 96 x 4 = 544 bytes per coordinate at the
# default f = 4 (928 at 8, 1,696 at 16), + 256 KiB. Measured peaks (VmHWM, warm process) and the code revision
# of each measurement: docs/research/nationwide-v0.1/union-complexity-4n45-addendum.json. A process's first
# numpy call allocates internal buffers once (about 2.5-3 MB, part of M_base), not per check.
_BYTES_PER_SEGMENT = 160
_BYTES_PER_ASSIGNMENT = 96
_FIXED = 256 << 10
# integer ranges (Phase 4-N.4.5, R2-H01): every cell index is checked <= _MAX_INDEX before its conversion
# (exact in float64 and int64, widths and increments stay far from 2**63); the assignments are <= 2**31; an
# integer key of several fields is built only after its range (<= _MAX_KEY) is proven with Python integers.
_MAX_INDEX = 2 ** 52
_MAX_ASSIGNMENTS = 2 ** 31
_MAX_KEY = 2 ** 62


class ComplexityError(Exception):
    """The bound could not be computed within its limits (``reason``: too_many_segments / complexity_limit /
    complexity_timeout / not_finite / not_representable / arithmetic). Never replaced by a smaller bound."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Bound:
    vertices: int          # N
    segments: int          # S
    rings: int             # R
    pairs: int             # K (upper bound)
    invalid_features: int
    cell_size: float
    assignments: int

    @property
    def nodes(self) -> int:
        return self.vertices + 2 * self.pairs + 2 * self.rings


def work_bytes(segments: int, assignment_factor: int = ASSIGNMENT_FACTOR) -> int:
    """The most memory ``pair_bound`` uses for ``segments`` segments (reserve it before calling)."""
    return (_BYTES_PER_SEGMENT + _BYTES_PER_ASSIGNMENT * assignment_factor) * segments + _FIXED


@dataclass(frozen=True)
class _Segments:
    xy: np.ndarray          # (S, 4) x0, y0, x1, y1
    feature: np.ndarray     # (S,) index of the input geometry
    ring_starts: np.ndarray
    vertices: int


def segments_of(geoms: Sequence[Any]) -> _Segments:
    parts, feats, starts, n, at = [], [], [], 0, 0
    for f, g in enumerate(geoms):
        for ring in shapely.get_rings(shapely.get_parts(g)):
            c = shapely.get_coordinates(ring)
            n += len(c)
            if len(c) >= 2:
                parts.append(np.hstack([c[:-1], c[1:]]))
                feats.append(np.full(len(c) - 1, f, dtype=np.int64))
                starts.append(at)
                at += len(c) - 1
    if not parts:
        return _Segments(np.zeros((0, 4)), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), n)
    return _Segments(np.vstack(parts), np.concatenate(feats), np.asarray(starts, dtype=np.int64), n)


def _adjacent(starts: np.ndarray, s: int) -> tuple[np.ndarray, np.ndarray]:
    """Pairs (i, j) of consecutive segments of each ring, the closing pair (last, first) included."""
    ends = np.append(starts[1:], s)
    i = np.arange(s, dtype=np.int64)
    last = np.zeros(s, dtype=bool)
    last[ends - 1] = True
    j = np.where(last, np.repeat(starts, ends - starts), i + 1)
    keep = j != i
    keep &= ~(np.repeat(ends - starts == 2, ends - starts) & last)   # a two-segment ring: one pair
    return i[keep], j[keep]


def _ranges(xy: np.ndarray, origin: tuple[float, float], h: float) -> np.ndarray | None:
    """The cell index range of every segment, or None when an index is not exactly representable (the caller
    coarsens the grid or fails). Indices are ``floor((v - origin) / h)`` with ``origin`` the minimum, so they
    are >= 0; each is checked finite and <= ``_MAX_INDEX`` *before* the conversion to int64."""
    if not (math.isfinite(h) and h > 0):
        return None
    ox, oy = origin
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        f = np.stack([(np.minimum(xy[:, 0], xy[:, 2]) - ox) / h, (np.maximum(xy[:, 0], xy[:, 2]) - ox) / h,
                      (np.minimum(xy[:, 1], xy[:, 3]) - oy) / h, (np.maximum(xy[:, 1], xy[:, 3]) - oy) / h],
                     axis=1)
    if not np.isfinite(f).all() or f.min() < 0 or f.max() > _MAX_INDEX:
        return None
    return np.floor(f).astype(np.int64)


def _assignments(r: np.ndarray, cap: int) -> int:
    """The (segment, cell) assignments of ``r``, exact when <= ``cap``; ``cap + 1`` means "more than cap".
    Widths are <= 2**52 + 1 (indices in [0, 2**52]); a width above ``cap`` alone is more than cap; otherwise
    each product is <= cap**2 <= 2**62, clipped to cap + 1 before the sum (<= S (cap + 1) <= 2**62)."""
    nx = r[:, 1] - r[:, 0] + 1
    ny = r[:, 3] - r[:, 2] + 1
    if (nx > cap).any() or (ny > cap).any():
        return cap + 1
    return min(int(np.minimum(nx * ny, cap + 1).sum()), cap + 1)


def _cell_keys(r: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """For every assignment: its cell (x and y indices as two separate columns, never multiplied together),
    its segment, and its flags (bit 1: the segment starts left of the cell, bit 2: below it). Called only on a
    grid whose total assignments are <= the cap (<= 2**31), so the counts and their running sums fit, and
    every cell index is <= its segment's high index <= 2**52."""
    nx = r[:, 1] - r[:, 0] + 1
    c = nx * (r[:, 3] - r[:, 2] + 1)
    starts = np.cumsum(c) - c
    owner = np.repeat(np.arange(len(r)), c)
    local = np.arange(int(c.sum()), dtype=np.int64) - starts[owner]
    w = nx[owner]
    dx, dy = local % w, local // w
    del local, w
    cx = r[owner, 0] + dx
    cy = r[owner, 2] + dy
    flags = (dx > 0).astype(np.int8) + 2 * (dy > 0).astype(np.int8)
    return cx, cy, owner, flags


def _by_cell(cx: np.ndarray, cy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The assignments ordered by cell, and where a new cell starts in that order (``new[i]``: between i and
    i + 1). The cell is encoded as ``cy * W + cx`` only when ``W * H <= 2**62`` (checked with Python integers:
    distinct cells then have distinct keys and no product overflows); otherwise the two columns are sorted as
    they are (no encoding at all)."""
    w, hgt = int(cx.max()) + 1, int(cy.max()) + 1
    if w * hgt <= _MAX_KEY:
        key = cy * w + cx
        order = np.argsort(key, kind="stable")
        ks = key[order]
        del key
        return order, ks[1:] != ks[:-1]
    order = np.lexsort((cx, cy))
    a = cx[order]
    new = a[1:] != a[:-1]
    del a
    b = cy[order]
    new |= b[1:] != b[:-1]
    return order, new


def _pairs_once(new: np.ndarray, flags: np.ndarray) -> int:
    """Pairs of assignments with overlapping index ranges, each counted once in its reference cell:
    sum over cells of C(n) - C(n_L) - C(n_B) + C(n_LB) (``flags`` in cell order, ``new`` the cell starts).
    n <= 2**31, so n (n - 1) < 2**62 and the sums of C(n, 2) are <= C(2**31, 2) < 2**61."""
    if len(flags) < 2:
        return 0
    starts = np.flatnonzero(np.concatenate(([True], new)))

    def c2(mask: np.ndarray) -> int:
        n = np.add.reduceat(mask.astype(np.int64), starts)
        return int((n * (n - 1) // 2).sum())
    total = c2(np.ones(len(flags), dtype=bool)) - c2((flags & 1) > 0) - c2((flags & 2) > 0) + c2(flags == 3)
    if total < 0:                                      # each cell's term is >= 0: an arithmetic fault
        raise ComplexityError("arithmetic")
    return total


def _between(r: np.ndarray, feature: np.ndarray) -> int:
    """Pairs of segments of different features whose index ranges overlap (each once): all the pairs minus the
    pairs of one feature, the latter grouped by (cell, feature) with the key ``cell_number * F + feature``
    where ``cell_number`` is the dense rank of the cell (< A <= 2**31) and ``A * F <= 2**62`` is checked."""
    cx, cy, owner, flags = _cell_keys(r)
    feat = feature[owner]
    del owner
    order, new = _by_cell(cx, cy)
    del cx, cy
    flags, feat = flags[order], feat[order]
    del order
    total = _pairs_once(new, flags)
    nf = int(feat.max()) + 1
    if len(flags) * nf > _MAX_KEY:
        raise ComplexityError("not_representable")
    key = np.concatenate(([0], np.cumsum(new, dtype=np.int64))) * nf + feat
    del new, feat
    order = np.argsort(key, kind="stable")
    ks = key[order]
    del key
    same = _pairs_once(ks[1:] != ks[:-1], flags[order])
    if same > total:                                   # a subset of the pairs: an arithmetic fault
        raise ComplexityError("arithmetic")
    return total - same


def _within(r: np.ndarray, adj: tuple[np.ndarray, np.ndarray]) -> int:
    """Pairs of non-consecutive segments with overlapping index ranges (``r``: one feature's segments).
    A consecutive pair shares a vertex, so its ranges overlap: it was counted once and is subtracted once."""
    if len(r) < 2:
        return 0
    cx, cy, _, flags = _cell_keys(r)
    order, new = _by_cell(cx, cy)
    del cx, cy
    k = _pairs_once(new, flags[order]) - len(adj[0])
    if k < 0:
        raise ComplexityError("arithmetic")
    return k


def _bound_at(r: np.ndarray, sg: _Segments, features: int, invalid: list[int],
              adj: tuple[np.ndarray, np.ndarray] | None) -> int:
    k = _between(r, sg.feature) if features > 1 else 0
    for f in invalid:
        m = sg.feature == f
        idx = np.flatnonzero(m)
        remap = np.full(len(m), -1, dtype=np.int64)
        remap[idx] = np.arange(len(idx))
        ai, aj = adj
        keep = m[ai] & m[aj]
        k += _within(r[idx], (remap[ai[keep]], remap[aj[keep]]))
    return k


def _coarsen(h: float, deadline: float) -> float:
    h *= 2.0
    if not math.isfinite(h):
        raise ComplexityError("not_representable")
    if time.monotonic() > deadline:
        raise ComplexityError("complexity_timeout")
    return h


def pair_bound(geoms: Sequence[Any], *, k_cap: int, max_segments: int, deadline: float,
               assignment_factor: int = ASSIGNMENT_FACTOR) -> Bound:
    """An upper bound of the nodes of ``shapely.union_all(geoms)``. Raises ComplexityError instead of ever
    returning a bound below the true count (a grid whose indices, assignments or keys cannot be represented
    exactly is coarsened, or the call fails with ``not_representable``)."""
    geoms = list(geoms)
    sg = segments_of(geoms)
    s = len(sg.xy)
    rings = len(sg.ring_starts)
    if s > max_segments:
        raise ComplexityError("too_many_segments")
    if s and not np.isfinite(sg.xy).all():
        raise ComplexityError("not_finite")
    invalid = [f for f, g in enumerate(geoms) if not shapely.is_valid(g)]
    if s < 2:
        return Bound(sg.vertices, s, rings, 0, len(invalid), 0.0, s)
    cap = assignment_factor * s
    if cap > _MAX_ASSIGNMENTS:
        raise ComplexityError("too_many_segments")
    minx = float(min(sg.xy[:, 0].min(), sg.xy[:, 2].min()))
    miny = float(min(sg.xy[:, 1].min(), sg.xy[:, 3].min()))
    with np.errstate(over="ignore", invalid="ignore"):   # finite inputs may overflow here: checked below
        extent = max(float(max(sg.xy[:, 0].max(), sg.xy[:, 2].max())) - minx,
                     float(max(sg.xy[:, 1].max(), sg.xy[:, 3].max())) - miny)
        lengths = np.maximum(np.abs(sg.xy[:, 2] - sg.xy[:, 0]), np.abs(sg.xy[:, 3] - sg.xy[:, 1]))
        h = float(np.median(lengths))
    del lengths
    if not math.isfinite(extent):
        raise ComplexityError("not_representable")
    if not (math.isfinite(h) and h > 0):
        h = extent / math.sqrt(s) if extent > 0 else 1.0
    if not h > 0:                                      # extent / sqrt(s) underflowed
        h = math.ulp(0.0)
    r = _ranges(sg.xy, (minx, miny), h)
    while r is None or _assignments(r, cap) > cap:     # coarsen until the indices and assignments fit
        h = _coarsen(h, deadline)
        r = _ranges(sg.xy, (minx, miny), h)
    while extent > 0 and h > extent * 1e-9:           # then the finest size that still fits
        finer = _ranges(sg.xy, (minx, miny), h / 2)
        if finer is None or _assignments(finer, cap) > cap:
            break
        h, r = h / 2, finer
        if time.monotonic() > deadline:
            raise ComplexityError("complexity_timeout")
    adj = _adjacent(sg.ring_starts, s) if invalid else None
    best: Bound | None = None
    for _ in range(REFINEMENTS):
        if time.monotonic() > deadline:
            raise ComplexityError("complexity_timeout")
        k = _bound_at(r, sg, len(geoms), invalid, adj)
        if best is None or k < best.pairs:
            best = Bound(sg.vertices, s, rings, k, len(invalid), h, _assignments(r, cap))
        if k == 0 or extent <= 0 or h >= extent or not math.isfinite(h * 2.0):
            break
        h *= 2.0
        r = _ranges(sg.xy, (minx, miny), h)
        if r is None:                                  # cannot happen for a coarser grid; stop with the best
            break
    if not (best.pairs >= 0 and best.nodes >= best.vertices and best.assignments <= cap):
        raise ComplexityError("arithmetic")
    if best.pairs > k_cap:
        raise ComplexityError("complexity_limit")
    return best


def true_pairs(geoms: Sequence[Any]) -> int:
    """The exact number of pairs ``K`` bounds: touching / crossing segments of different features, and of one
    invalid feature when not consecutive (testing and measurement only: one geometry per segment)."""
    geoms = list(geoms)
    sg = segments_of(geoms)
    if len(sg.xy) < 2:
        return 0
    lines = shapely.linestrings(np.stack([sg.xy[:, :2], sg.xy[:, 2:]], axis=1))
    a, b = shapely.STRtree(lines).query(lines, predicate="intersects")
    keep = a < b
    a, b = a[keep], b[keep]
    invalid = {f for f, g in enumerate(geoms) if not shapely.is_valid(g)}
    i, j = _adjacent(sg.ring_starts, len(sg.xy))
    adjacent = set(zip(np.minimum(i, j).tolist(), np.maximum(i, j).tolist()))
    n = 0
    for x, y, f, g in zip(a.tolist(), b.tolist(), sg.feature[a].tolist(), sg.feature[b].tolist()):
        if f != g or (f in invalid and (x, y) not in adjacent):
            n += 1
    return n
