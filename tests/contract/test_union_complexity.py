"""Phase 4-N.4.4 (R1-H02): the union complexity bound never under-counts, and stays within its limits."""

from __future__ import annotations

import random
import time

import pytest

shapely = pytest.importorskip("shapely")
np = pytest.importorskip("numpy")

from hererisk.location import union_complexity as uc   # noqa: E402

FAR = 10 ** 9


def bound(gs, **kw):
    kw.setdefault("k_cap", FAR)
    kw.setdefault("max_segments", FAR)
    kw.setdefault("deadline", time.monotonic() + 30)
    return uc.pair_bound(gs, **kw)


def check(gs):
    """The bound is at least the true pair count, and its nodes at least the union's output coordinates."""
    b = bound(gs)
    assert b.pairs >= uc.true_pairs(gs), (b, uc.true_pairs(gs))
    out = shapely.get_num_coordinates(shapely.union_all(gs))
    assert b.nodes >= out, (b.nodes, out)
    return b


def strips(n, x0=139.0, y0=35.0, w=0.1):
    st = w / n
    return [shapely.MultiPolygon([shapely.box(x0 + i * st, y0, x0 + (i + .3) * st, y0 + w) for i in range(n)]),
            shapely.MultiPolygon([shapely.box(x0, y0 + i * st, x0 + w, y0 + (i + .3) * st) for i in range(n)])]


CASES = {
    "crossing": [shapely.box(0, 0, 2, 2), shapely.box(1, 1, 3, 3)],
    "touching_at_a_vertex": [shapely.box(0, 0, 1, 1), shapely.box(1, 1, 2, 2)],
    "vertex_on_an_edge": [shapely.box(0, 0, 2, 2), shapely.Polygon([(2, 1), (3, 0), (3, 2)])],
    "tangent_point": [shapely.Point(0, 0).buffer(1, 64), shapely.Point(2, 0).buffer(1, 64)],
    "collinear_overlap": [shapely.box(0, 0, 2, 1), shapely.box(1, 1, 3, 2)],
    "shared_border": [shapely.box(0, 0, 1, 1), shapely.box(1, 0, 2, 1)],
    "identical": [shapely.box(0, 0, 1, 1), shapely.box(0, 0, 1, 1)],
    "duplicate_coordinates": [shapely.Polygon([(0, 0), (1, 0), (1, 0), (1, 1), (0, 1), (0, 1)]),
                              shapely.Polygon([(1, 0), (2, 0), (2, 1), (1, 1), (1, 1)])],
    "very_short_segments": [shapely.Polygon([(0, 0), (1, 0), (1 + 1e-12, 1e-12), (1, 1), (0, 1)]),
                            shapely.Polygon([(1, 0), (2, 0), (2, 1), (1, 1)])],
    "thin_slivers": [shapely.Polygon([(0, 0), (10, 1e-9), (10, 2e-9), (0, 1e-9)]),
                     shapely.Polygon([(5, -1), (5 + 1e-9, -1), (5 + 1e-9, 1), (5, 1)])],
    "holes": [shapely.Polygon(shapely.box(0, 0, 10, 10).exterior, [shapely.box(2, 2, 4, 4).exterior,
                                                                   shapely.box(6, 6, 8, 8).exterior]),
              shapely.box(3, 3, 7, 7)],
    "hole_touching_shell": [shapely.Polygon([(0, 0), (4, 0), (4, 4), (0, 4)], [[(0, 2), (1, 1), (1, 3)]]),
                            shapely.box(-1, 1.5, 0.5, 2.5)],
    "multipolygon_and_island": [shapely.MultiPolygon([shapely.box(0, 0, 1, 1), shapely.box(5, 5, 6, 6)]),
                                shapely.box(0.5, 0.5, 5.5, 5.5)],
    "rounding": [shapely.box(0.1 + 0.2, 0.0, 0.7, 0.3), shapely.box(0.3, 0.3, 0.7, 0.6),
                 shapely.Polygon([(0.30000000000000004, 0.1), (0.9, 0.1), (0.9, 0.2)])],
    "rounding_large_coordinates": [shapely.box(139.123456789012, 35.987654321098, 139.123456789912, 35.987654321998),
                                   shapely.box(139.123456789912, 35.987654321098, 139.123456790812, 35.987654321998)],
    "three_features": [shapely.box(0, 0, 2, 2), shapely.box(1, 0, 3, 2), shapely.box(0.5, 1, 2.5, 3)],
    "strips_10": strips(10),
    "strips_20": strips(20),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_no_pair_is_missed(name) -> None:
    check(CASES[name])


def test_random_polygons_never_under_counted() -> None:
    rnd = random.Random(11)
    for _ in range(150):
        gs = []
        for _ in range(rnd.randint(2, 5)):
            cx, cy, r = rnd.uniform(0, 1), rnd.uniform(0, 1), rnd.uniform(0.01, 0.5)
            k = rnd.randint(3, 40)
            pts = [(cx + r * rnd.uniform(0.3, 1) * np.cos(2 * np.pi * i / k),
                    cy + r * rnd.uniform(0.3, 1) * np.sin(2 * np.pi * i / k)) for i in range(k)]
            g = shapely.Polygon(pts)
            if rnd.random() < 0.3:
                g = shapely.Polygon([(round(x, 2), round(y, 2)) for x, y in pts])     # snapped: shared coordinates
            gs.append(g)
        b = bound(gs)
        assert b.pairs >= uc.true_pairs(gs)
        if all(g.is_valid for g in gs):
            assert b.nodes >= shapely.get_num_coordinates(shapely.union_all(gs))


def test_an_invalid_self_crossing_feature_counts_its_own_crossings() -> None:
    zig = shapely.Polygon([(i % 2 * 1.0, i * 0.1) for i in range(40)] + [(0.5, 10)])      # a bow-tie chain
    assert not zig.is_valid
    b = bound([zig, shapely.box(5, 5, 6, 6)])
    assert b.invalid_features == 1 and b.pairs >= uc.true_pairs([zig, shapely.box(5, 5, 6, 6)]) > 0


def test_a_valid_feature_alone_has_no_pairs() -> None:
    g = shapely.Point(0, 0).buffer(1, 256)
    b = bound([g])
    assert b.pairs == 0 and b.nodes == b.vertices + 2 * b.rings


def test_the_strips_bound_grows_with_the_crossings() -> None:
    prev = 0
    for n in (10, 20, 60, 100, 200):
        b = bound(strips(n))
        assert b.pairs >= (2 * n) * (2 * n) and b.pairs > prev       # 2n x 2n long edges cross
        prev = b.pairs


def test_limits_are_explicit_failures() -> None:
    with pytest.raises(uc.ComplexityError) as e:
        bound(strips(200), k_cap=1000)
    assert e.value.reason == "complexity_limit"
    with pytest.raises(uc.ComplexityError) as e:
        bound(strips(20), max_segments=10)
    assert e.value.reason == "too_many_segments"
    with pytest.raises(uc.ComplexityError) as e:
        bound(strips(20), deadline=time.monotonic() - 1)
    assert e.value.reason == "complexity_timeout"
    with pytest.raises(uc.ComplexityError) as e:
        bound([shapely.Polygon([(0, 0), (float("inf"), 0), (1, 1)]), shapely.box(0, 0, 1, 1)])
    assert e.value.reason == "not_finite"


def test_assignments_stay_within_the_factor() -> None:
    long_and_short = [shapely.Polygon([(0, 0), (1000, 0), (1000, 0.001)] + [(1000 - i * 0.001, 0.001 + (i % 2) * 1e-4)
                                                                             for i in range(1, 2000)] + [(0, 0.001)]),
                      shapely.box(10, -1, 10.001, 1)]
    b = bound(long_and_short)
    assert b.assignments <= uc.ASSIGNMENT_FACTOR * b.segments
    assert b.pairs >= uc.true_pairs(long_and_short)


def test_work_bytes_is_linear_in_the_segments() -> None:
    assert uc.work_bytes(2000) - uc.work_bytes(1000) == uc.work_bytes(1000) - uc.work_bytes(0)


# Phase 4-N.4.5 (V-N2-R2 R2-H01): integer ranges -----------------------------------------------------------
from fractions import Fraction   # noqa: E402
import itertools                 # noqa: E402


def exact_pairs(gs):
    """Independent reference: segments read from each ring (not ``segments_of``), exact rational arithmetic,
    bbox + orientation test; pairs of different features, and non-consecutive pairs of an invalid feature."""
    seg = []
    for f, g in enumerate(gs):
        for p in getattr(g, "geoms", [g]):
            for ring in [p.exterior, *p.interiors]:
                c = [(Fraction(x), Fraction(y)) for x, y in ring.coords]
                rid = len(seg)
                for i in range(len(c) - 1):
                    seg.append((f, rid, i, len(c) - 1, c[i], c[i + 1]))

    def orient(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def hit(a, b, c, d):
        if any(max(min(a[k], b[k]), min(c[k], d[k])) > min(max(a[k], b[k]), max(c[k], d[k])) for k in (0, 1)):
            return False
        return orient(a, b, c) * orient(a, b, d) <= 0 and orient(c, d, a) * orient(c, d, b) <= 0
    valid = [g.is_valid for g in gs]
    n = 0
    for a, b in itertools.combinations(seg, 2):
        if a[0] == b[0] and (valid[a[0]] or (a[1] == b[1] and (a[2] - b[2]) % a[3] in (1, a[3] - 1))):
            continue
        n += hit(*a[4:], *b[4:])
    return n


def range_pairs(gs, h):
    """Independent reference of what K counts on the grid of cell size ``h``: the pairs whose cell index ranges
    overlap, computed pair by pair with Python integers (no encoding, no numpy integer arithmetic)."""
    sg = uc.segments_of(gs)
    xy = sg.xy.tolist()
    ox = min(min(s[0], s[2]) for s in xy)
    oy = min(min(s[1], s[3]) for s in xy)
    rr = [(math.floor((min(s[0], s[2]) - ox) / h), math.floor((max(s[0], s[2]) - ox) / h),
           math.floor((min(s[1], s[3]) - oy) / h), math.floor((max(s[1], s[3]) - oy) / h)) for s in xy]
    feat = sg.feature.tolist()
    invalid = {f for f, g in enumerate(gs) if not g.is_valid}
    i, j = uc._adjacent(sg.ring_starts, len(xy))
    adjacent = set(zip(np.minimum(i, j).tolist(), np.maximum(i, j).tolist()))
    n = 0
    for a, b in itertools.combinations(range(len(xy)), 2):
        if feat[a] == feat[b] and (feat[a] not in invalid or (a, b) in adjacent):
            continue
        p, q = rr[a], rr[b]
        n += max(p[0], q[0]) <= min(p[1], q[1]) and max(p[2], q[2]) <= min(p[3], q[3])
    return n


import math   # noqa: E402

H35 = 2.0 ** -35
BASE = shapely.MultiPolygon([shapely.box(0, 0, 1, 1), shapely.box(0, 2 ** 33, 1, 2 ** 33 + 1),
                             shapely.box(2 ** 30 - 2, 0, 2 ** 30 - 1, 1)])


def scaled(gs, f):
    from shapely.affinity import scale
    return [scale(g, xfact=f, yfact=f, origin=(0, 0)) for g in gs]


def codex_e2e(n):
    g = shapely.MultiPolygon([shapely.box(i * 3, y, i * 3 + 1, y + 1) for i in range(n) for y in (0, 2 ** 33)]
                             + [shapely.box(2 ** 30 - 2, 0, 2 ** 30 - 1, 1)])
    return scaled([g, shapely.box(.2, .2, .8, .8)], H35)


R2_CASES = {
    **{f"codex_rect_{i}_{s}": scaled([BASE, shapely.box(*rect)], s)
       for i, rect in enumerate([(.2, .2, .8, .8), (.5, 0, 1.5, 1), (0, 0, 1, 1), (.5, .5, 1.5, 1.5),
                                 (-.5, .5, .5, 1.5)]) for s in (1.0, H35)},
    **{f"codex_e2e_{n}": codex_e2e(n) for n in (1, 2, 4, 50)},
    "index_near_2_52": [shapely.box(0, 0, 1e-3, 1e-3), shapely.box(5e-4, 5e-4, 2e-3, 2e-3),
                        shapely.box(2 ** 52 * 1e-3, 0, 2 ** 52 * 1e-3 + 1e-3, 1e-3)],
    "index_near_2_63": [shapely.box(0, 0, 1, 1), shapely.box(.5, .5, 2, 2), shapely.box(2.0 ** 63, 0, 2.0 ** 63 + 2 ** 12, 1)],
    "tiny_cells": [shapely.box(0, 0, 1e-300, 1e-300), shapely.box(5e-301, 5e-301, 2e-300, 2e-300)],
    "huge_cells": [shapely.box(0, 0, 1e300, 1e300), shapely.box(5e299, 5e299, 2e300, 2e300)],
    "negative": [shapely.box(-140, -36, -139, -35), shapely.box(-139.5, -35.5, -138, -34)],
    "far_apart": [shapely.box(-1e15, -1e15, -1e15 + 1, -1e15 + 1), shapely.box(-1e15 + .5, -1e15 + .5, -1e15 + 2, -1e15 + 2),
                  shapely.box(1e15, 1e15, 1e15 + 1, 1e15 + 1), shapely.box(1e15 + .5, 1e15, 1e15 + 1.5, 1e15 + 1)],
    "many_in_one_cell": [shapely.Point(0, 0).buffer(1, 64), shapely.Point(0, 0).buffer(.999, 64),
                         shapely.box(-.01, -2, .01, 2)],
    "many_features": [shapely.box(i * .1, 0, i * .1 + .25, 1) for i in range(40)],
    "invalid_far": [shapely.Polygon([(0, 0), (2, 2), (0, 2), (2, 0)]),
                    shapely.Polygon([(2 ** 40, 0), (2 ** 40 + 2, 2), (2 ** 40, 2), (2 ** 40 + 2, 0)])],
}


@pytest.mark.parametrize("name", sorted(R2_CASES))
def test_r2_no_pair_is_missed_and_the_count_is_exact(name) -> None:
    gs = R2_CASES[name]
    try:
        b = bound(gs)
    except uc.ComplexityError as e:                 # B: an explicit failure is acceptable, a wrong bound is not
        assert e.reason in ("not_representable", "complexity_timeout"), e.reason
        return
    assert b.pairs >= 0 and b.nodes >= b.vertices
    assert b.pairs >= exact_pairs(gs)
    if sum(shapely.get_num_coordinates(g) for g in gs) <= 800:
        assert b.pairs == range_pairs(gs, b.cell_size)          # the numpy count is the exact grid count
    if all(g.is_valid for g in gs):
        assert b.nodes >= shapely.get_num_coordinates(shapely.union_all(gs))


def test_r2_codex_counter_examples_were_under_counts() -> None:
    """The V-N2-R2 reproductions: true 6 -> K 0, K -16, K -40 / nodes -10, K -592 / nodes -470."""
    b = bound(R2_CASES[f"codex_rect_1_{H35}"])
    assert b.pairs >= 6 == exact_pairs(R2_CASES[f"codex_rect_1_{H35}"])
    for n in (2, 4, 50):
        gs = codex_e2e(n)
        b = bound(gs)
        assert b.pairs >= 0 and b.nodes >= shapely.get_num_coordinates(shapely.union_all(gs))


def test_r2_finite_input_with_an_infinite_extent_fails() -> None:
    for gs in ([shapely.box(-1e308, -1e308, 1e308, 1e308)],
               [shapely.box(-1.7e308, 0, -1.7e308 + 1e300, 1), shapely.box(1.7e308 - 1e300, 0, 1.7e308, 1)]):
        with pytest.raises(uc.ComplexityError) as e:
            bound(gs)
        assert e.value.reason == "not_representable"


def test_r2_random_far_and_near_never_under_counted() -> None:
    rnd = random.Random(20261128)
    for _ in range(60):
        gs = []
        for _ in range(rnd.randint(2, 4)):
            ox = rnd.choice([0.0, 1e6, -1e9, 2.0 ** rnd.randint(20, 60)]) * rnd.choice([1, H35])
            k = rnd.randint(3, 9)
            pts = [(ox + rnd.uniform(-1, 1), rnd.uniform(-1, 1)) for _ in range(k)]
            gs.append(shapely.MultiPolygon([shapely.Polygon(pts), shapely.box(ox, 0, ox + .5, .5)])
                      if rnd.random() < .5 else shapely.Polygon(pts))
        try:
            b = bound(gs)
        except uc.ComplexityError as e:
            assert e.reason == "not_representable"
            continue
        assert b.pairs >= exact_pairs(gs) and b.pairs == range_pairs(gs, b.cell_size)


def test_r2_the_wide_sort_path_equals_the_encoded_one(monkeypatch) -> None:
    rnd = random.Random(5)
    gss = [[shapely.Polygon([(rnd.uniform(0, 1), rnd.uniform(0, 1)) for _ in range(rnd.randint(3, 12))])
            for _ in range(3)] for _ in range(30)] + [CASES["strips_20"], CASES["holes"]]
    encoded = [bound(gs).pairs for gs in gss]
    monkeypatch.setattr(uc, "_MAX_KEY", 0)            # forces lexsort for the cells ...
    with pytest.raises(uc.ComplexityError) as e:      # ... and the (cell, feature) key cannot be proven
        bound(gss[0])
    assert e.value.reason == "not_representable"
    monkeypatch.setattr(uc, "_MAX_KEY", 2 ** 62)
    real = uc._by_cell

    def wide(cx, cy):
        monkeypatch.setattr(uc, "_MAX_KEY", 0)
        try:
            return real(cx, cy)
        finally:
            monkeypatch.setattr(uc, "_MAX_KEY", 2 ** 62)
    monkeypatch.setattr(uc, "_by_cell", wide)
    assert [bound(gs).pairs for gs in gss] == encoded


def test_r2_assignment_counts_never_overflow() -> None:
    big = 2 ** 52
    cap = 2 ** 31
    r = np.array([[0, big, 0, 0], [0, 0, 0, 0]], dtype=np.int64)      # a width above the cap
    assert uc._assignments(r, cap) == cap + 1
    side = 2 ** 31 - 1
    r = np.array([[0, side - 1, 0, side - 1]] * 4, dtype=np.int64)      # products near 2**62, summed
    assert uc._assignments(r, cap) == cap + 1
    r = np.array([[0, 1, 0, 1]] * 3, dtype=np.int64)
    assert uc._assignments(r, cap) == 12
    r = np.array([[0, 0, 0, 0]] * 4, dtype=np.int64)
    assert uc._assignments(r, 4) == 4 and uc._assignments(r, 3) == 4


def test_r2_indices_are_checked_before_the_conversion() -> None:
    xy = np.array([[0.0, 0.0, 1.0, 1.0], [2.0 ** 60, 0.0, 2.0 ** 60 + 1, 1.0]])
    assert uc._ranges(xy, (0.0, 0.0), 1.0) is None              # 2**60 > 2**52
    assert uc._ranges(xy, (0.0, 0.0), 2.0 ** 10) is not None
    assert uc._ranges(xy, (0.0, 0.0), 0.0) is None
    assert uc._ranges(xy, (0.0, 0.0), float("inf")) is None
    assert uc._ranges(np.array([[-1e308, 0, 1e308, 1]]), (-1e308, 0.0), 1.0) is None   # overflow to inf


def test_r2_the_assignment_cap_is_bounded() -> None:
    with pytest.raises(uc.ComplexityError) as e:
        uc.pair_bound(strips(20), k_cap=FAR, max_segments=FAR, deadline=time.monotonic() + 9,
                      assignment_factor=2 ** 30)
    assert e.value.reason == "too_many_segments"
