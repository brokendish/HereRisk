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
