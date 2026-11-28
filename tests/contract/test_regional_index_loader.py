"""Phase 4-N.4: per-source index layout, tsunami v0.2 index, Regional Index Loader, resource settings.

Synthetic data only. The Loader's candidates fed to the shared ``relation.ComponentIndex`` must give the
same official relation as the full in-memory ``ComponentIndex`` (vertices, edges, bounding-box corners,
R-tree float32 rounding, invalid components, several sources, cache on / off, concurrency). Real-data
checks: ``python -m hererisk.research.loader_compare`` (docs/api/regional-index-loader-impl-v0.1.md).
"""

from __future__ import annotations

import ast
import json
import math
import sqlite3
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

shapely = pytest.importorskip("shapely")

from hererisk.common.config import ConfigurationError                       # noqa: E402
from hererisk.common.loader import layout, resources                        # noqa: E402
from hererisk.common.loader.control import (ByteBudget, GeometryCache, IndexUnavailable, LoaderBusy,  # noqa: E402
                                            LoaderError, LoaderLimit, Slots)
from hererisk.common.loader.loader import RegionalIndexLoader               # noqa: E402
from hererisk.common.polygon import relation, validity                      # noqa: E402

REPO = Path(__file__).resolve().parents[2]
MiB = 1 << 20


def settings(**kw) -> resources.ResourceSettings:
    base = resources.load(REPO)
    kw.setdefault("acquire_wait_s", 0.3)
    kw.setdefault("open_wait_s", 0.3)
    return replace(base, **kw)


# odd coordinates: not representable in float32, so the R-tree boxes are rounded (outwards)
X0, Y0 = 139.123456789012, 35.987654321098
U = 0.000731


def P(*rings):
    return shapely.Polygon(rings[0], rings[1:])


def box(i, j, w=1.0, h=1.0):
    x, y = X0 + i * U, Y0 + j * U
    return [(x, y), (x + w * U, y), (x + w * U, y + h * U), (x, y + h * U), (x, y)]


SELF_TOUCH = [(X0 + 6 * U, Y0), (X0 + 7 * U, Y0), (X0 + 6.7 * U, Y0 + 0.5 * U), (X0 + 7.3 * U, Y0 + 0.5 * U),
              (X0 + 7 * U, Y0), (X0 + 8 * U, Y0), (X0 + 8 * U, Y0 + 2 * U), (X0 + 6 * U, Y0 + 2 * U), (X0 + 6 * U, Y0)]
SHAPES = [P(box(0, 0, 3, 3), box(1, 1)), P(box(2.5, 2.5)), P(SELF_TOUCH), P(box(3, 0)), P(box(0, 4, 2, 1)),
          P(box(6.5, 0.5, 0.2, 0.2)), P(box(10, 10, 5, 5))]


def comps(shapes, prefix):
    out = []
    for i, g in enumerate(shapes):
        rings = [[list(xy) for xy in r.coords] for r in [g.exterior, *g.interiors]]
        c = validity.classify_components([rings])[0]
        out.append((f"{prefix}-{i}", c.geometry, c.validity, c.detail))
    return out


def make_index(d: Path, source_id: str, generation: str, components, *, label="x", fmt="test-index-v1") -> layout.IndexRef:
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".{source_id}-{generation}.tmp"
    db = layout.create(tmp, "label TEXT NOT NULL")
    for n, (ref, g, val, det) in enumerate(components, 1):
        minx, miny, maxx, maxy = g.bounds
        db.execute("INSERT INTO components VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (n, ref, val, det, minx, miny, maxx, maxy, int(shapely.get_num_coordinates(g)), shapely.to_wkb(g)))
        db.execute("INSERT INTO component_rtree VALUES (?,?,?,?,?)", (n, minx, maxx, miny, maxy))
        db.execute("INSERT INTO attributes VALUES (?,?)", (n, f"{label}:{ref}"))
    layout.finish(db, {"index_format": fmt, "source_id": source_id, "generation": generation,
                       "built_at": "2026-11-27T00:00:00Z"})
    db.close()
    final = d / f"{source_id}-{generation}.sqlite"
    layout.publish_file(tmp, final)
    return layout.describe(final)


@pytest.fixture
def two(tmp_path):
    a = make_index(tmp_path, "src-a", "g1", comps(SHAPES, "a"))
    b = make_index(tmp_path, "src-b", "g1", comps([P(box(1.5, 1.5, 3, 3)), P(SELF_TOUCH)], "b"))
    return a, b


def full_index(*comp_lists):
    return relation.ComponentIndex(relation.Candidate(sid, ref, g, val, det)
                                   for sid, cl in comp_lists for ref, g, val, det in cl)


def points_of(shapes):
    pts = set()
    for g in shapes:
        minx, miny, maxx, maxy = g.bounds
        for x, y in [(minx, miny), (minx, maxy), (maxx, miny), (maxx, maxy)]:
            pts.add((x, y))
            for dx in (-1, 0, 1):          # one float64 step around the corners: the R-tree rounding border
                for dy in (-1, 0, 1):
                    pts.add((math.nextafter(x, x + dx) if dx else x, math.nextafter(y, y + dy) if dy else y))
        for ring in [g.exterior, *g.interiors]:
            cs = list(ring.coords)
            for (ax, ay), (bx, by) in zip(cs, cs[1:]):
                pts.add((ax, ay))
                mx, my = (ax + bx) / 2, (ay + by) / 2
                pts |= {(mx, my), (mx + 1e-9, my + 1e-9), (mx - 1e-9, my - 1e-9)}
    for i in range(-2, 64):
        for j in range(-2, 64):
            pts.add((X0 + i * U / 4, Y0 + j * U / 4))
    return sorted(pts)


def search(loader, refs, x, y):
    with loader.session(refs) as s:
        return relation.ComponentIndex(s.candidates(x, y)).search(x, y)


# 1. layout and the tsunami v0.2 index ------------------------------------------------------------------
def test_layout_meta_and_rtree_hold_the_exact_boxes(two) -> None:
    a, _ = two
    meta = layout.read_meta(a.path)
    assert meta["layout"] == layout.LAYOUT and meta["status"] == "complete"
    assert meta["publish_state"] == "local_verification_only" and meta["generation_kind"] == "local_build"
    assert meta["components"] == len(SHAPES) and meta["max_wkb_bytes"] == max(len(shapely.to_wkb(g)) for g in SHAPES)
    db = sqlite3.connect(a.path)
    for cminx, cminy, cmaxx, cmaxy, rminx, rminy, rmaxx, rmaxy in db.execute(
            "SELECT c.minx, c.miny, c.maxx, c.maxy, r.minx, r.miny, r.maxx, r.maxy FROM components c "
            "JOIN component_rtree r ON r.id = c.id"):
        assert rminx <= cminx and rminy <= cminy and rmaxx >= cmaxx and rmaxy >= cmaxy
        assert (rminx, rmaxx) != (cminx, cmaxx)          # really rounded: float64 boxes are not float32


def test_layout_refuses_incomplete_foreign_and_existing(tmp_path, two) -> None:
    a, _ = two
    bad = tmp_path / "bad.sqlite"
    db = layout.create(bad, "label TEXT")
    db.execute("INSERT INTO meta VALUES ('layout', ?)", (json.dumps(layout.LAYOUT),))
    db.commit()
    db.close()
    with pytest.raises(layout.IndexLayoutError):
        layout.read_meta(bad)                                  # no status: incomplete
    with pytest.raises(layout.IndexLayoutError):
        layout.publish_file(bad, a.path)                       # never replaces a file
    before = a.path.read_bytes()
    with pytest.raises(layout.IndexLayoutError):
        make_index(tmp_path, "src-a", "g1", comps(SHAPES, "a"))   # same generation again: refused
    assert a.path.read_bytes() == before


def test_tsunami_v02_equals_v01_and_formats_are_not_mixed(tmp_path) -> None:
    from test_tsunami_provider import regions_file, t_source, write_a40
    from hererisk.tsunami import index as v01
    from hererisk.tsunami import index_v2
    from hererisk.tsunami.errors import TsunamiIndexError
    (tmp_path / "a40").mkdir()
    write_a40(tmp_path / "a40" / "A40-23_13_GML.zip")
    regions = regions_file(tmp_path, [t_source()])
    v01.build_index(regions, tmp_path / "t1.sqlite")
    [ref] = index_v2.build(regions, tmp_path / "v2")
    p2 = Path(ref["path"])
    assert p2.parent.name == "local-a40-2023-13" and ref["publish_state"] == "local_verification_only"
    db = sqlite3.connect(p2)
    db.execute("ATTACH ? AS o", (str(tmp_path / "t1.sqlite"),))
    n = db.execute("SELECT count(*) FROM o.components").fetchone()[0]
    same = db.execute(
        "SELECT count(*) FROM components c JOIN attributes a ON a.id = c.id JOIN o.components v ON v.zone_ref = c.feature_ref "
        "WHERE v.rowid = c.id AND v.wkb = c.wkb AND v.validity = c.validity AND v.detail IS c.detail AND v.kind IS a.kind "
        "AND v.minx = c.minx AND v.maxy = c.maxy AND v.depth_label = a.depth_label AND v.fid = a.fid "
        "AND v.zip_sha256 = a.zip_sha256 AND v.polygon_index = a.polygon_index").fetchone()[0]
    assert n == same == 8
    assert db.execute("SELECT count(*) FROM components WHERE validity != 'valid'").fetchone()[0] \
        == db.execute("SELECT count(*) FROM o.components WHERE validity != 'valid'").fetchone()[0] == 4
    db.close()
    assert index_v2.read_meta(p2)["source_id"] == "local-a40-2023-13"
    with pytest.raises(TsunamiIndexError):
        v01.read_meta(p2)                                      # a v0.1 reader never takes the v0.2 file
    with pytest.raises(TsunamiIndexError):
        index_v2.read_meta(tmp_path / "t1.sqlite")             # and the reverse
    # a failed build leaves the earlier generation and no temporary file
    write_a40(tmp_path / "a40" / "A40-23_13_GML.zip", geojson="{")
    with pytest.raises(Exception):
        index_v2.build(regions, tmp_path / "v2")
    assert sorted(p.name for p in p2.parent.iterdir()) == [p2.name]


# 2. candidates and the official relation ---------------------------------------------------------------
@pytest.mark.parametrize("cache_bytes", [0, 64 * MiB])
def test_loader_equals_the_full_in_memory_engine(two, cache_bytes) -> None:
    a, b = two
    ca, cb = comps(SHAPES, "a"), comps([P(box(1.5, 1.5, 3, 3)), P(SELF_TOUCH)], "b")
    full = full_index(("src-a", ca), ("src-b", cb))
    loader = RegionalIndexLoader(settings(geometry_cache_bytes=cache_bytes))
    pts = points_of(SHAPES + [g for _, g, _, _ in cb])
    kinds = {"inside": 0, "on_boundary": 0, "pending_geometry": 0}
    for x, y in pts:
        got = search(loader, [a, b], x, y)
        assert got == full.search(x, y), (x, y)
        for f in got["features"]:
            kinds[f["relation"] or f["evaluation"]] += 1
    assert all(kinds.values())                                 # every kind of answer was exercised
    st = loader.stats()
    assert st["transient"]["used_bytes"] == 0 and st["errors"] == {}
    assert (st["cache"]["entries"] == 0) == (cache_bytes == 0)
    loader.close()


def test_pending_box_is_decided_in_float64_not_by_the_rtree(two) -> None:
    a, _ = two
    g = SHAPES[2]                                              # the invalid component
    minx, miny, maxx, maxy = g.bounds
    loader = RegionalIndexLoader(settings())
    for x, y, expect in [(minx, miny, True), (maxx, maxy, True), (math.nextafter(minx, 0), miny, False),
                         (maxx, math.nextafter(maxy, 99), False)]:
        with loader.session([a]) as s:
            refs = {c.feature_ref for c in s.candidates(x, y)}
        assert ("a-2" in refs) is expect


def test_attributes_and_generation_of_a_session(two) -> None:
    a, b = two
    loader = RegionalIndexLoader(settings())
    with loader.session([a, b]) as s:
        assert s.generations == {"src-a": "g1", "src-b": "g1"}
        assert s.attributes("src-a", ["a-0", "a-3"]) == {"a-0": {"label": "x:a-0"}, "a-3": {"label": "x:a-3"}}
        with pytest.raises(LoaderError):
            s.attributes("src-a", ["a-0", "nope"])            # never a partial mapping
        with pytest.raises(LoaderError):
            s.attributes("src-z", ["a-0"])
    with pytest.raises(LoaderError):
        loader.session([a, a])                                 # one generation per source per request


# 3. limits and failures: never a partial list ----------------------------------------------------------
def test_candidate_and_byte_limits(two) -> None:
    a, b = two
    x, y = X0 + 2.7 * U, Y0 + 2.7 * U                          # a-0, a-1, b-0
    with RegionalIndexLoader(settings(max_candidates=2)).session([a, b]) as s:
        with pytest.raises(LoaderLimit) as e:
            s.candidates(x, y)
    assert e.value.reason == "too_many_candidates"
    with RegionalIndexLoader(settings(max_candidate_wkb_bytes=200)).session([a, b]) as s:
        with pytest.raises(LoaderLimit):
            s.candidates(x, y)
    tiny = RegionalIndexLoader(settings(transient_budget_bytes=3 * 4096 + 600, expansion_fixed_bytes=4096))
    with tiny.session([a, b]) as s:
        with pytest.raises(LoaderLimit) as e:                  # needs more than the whole pool
            s.candidates(x, y)
    assert e.value.reason == "transient_budget_exceeded" and tiny.budget.used == 0


def test_an_index_larger_than_the_transient_pool_is_refused(tmp_path) -> None:
    big = P([(X0 + math.cos(t / 400 * math.tau) * U, Y0 + math.sin(t / 400 * math.tau) * U) for t in range(401)])
    ref = make_index(tmp_path, "src-big", "g1", comps([big], "g"))
    s = settings(transient_budget_bytes=4 * MiB)
    w, n = len(shapely.to_wkb(big)), 401
    peak = s.cost.peak(w, n)                                # resident + raw WKB + read transients (V-N2-03)
    assert peak > s.cost.resident(w, n) + w
    with pytest.raises(IndexUnavailable) as e:              # its read could never be reserved
        RegionalIndexLoader(replace(s, transient_budget_bytes=peak - 1)).session([ref]).__enter__()
    assert e.value.reason == "index_exceeds_transient_budget"
    with RegionalIndexLoader(replace(s, transient_budget_bytes=peak, geometry_cache_bytes=0)).session([ref]) as se:
        assert len(se.candidates(X0, Y0)) == 1              # exactly the pool: searchable
    # enough pool, cache smaller than the polygon: used for the search only, never cached
    loader = RegionalIndexLoader(replace(s, geometry_cache_bytes=1024))
    with loader.session([ref]) as se:
        assert relation.ComponentIndex(se.candidates(X0, Y0)).search(X0, Y0)["features"][0]["relation"] == "inside"
        assert loader.budget.used == s.cost.resident(w, n)  # after the read: the geometry stays reserved
        assert loader.budget.peak == peak                   # during the read: the raw WKB too
    assert loader.stats()["cache"]["uncached"] == 1 and len(loader.cache) == 0 and loader.budget.used == 0


@pytest.mark.parametrize("case", ["missing", "sha", "generation", "format", "incomplete"])
def test_unusable_indexes_are_not_opened(two, tmp_path, case) -> None:
    a, _ = two
    ref = {"missing": replace(a, path=tmp_path / "nope.sqlite"), "sha": replace(a, sha256="0" * 64),
           "generation": replace(a, generation="g2"), "format": replace(a, index_format="other-v9")}.get(case)
    if case == "incomplete":
        db = sqlite3.connect(a.path)
        db.execute("DELETE FROM meta WHERE key = 'status'")
        db.commit()
        db.close()
        ref = replace(a, sha256=layout.sha256_file(a.path))
    loader = RegionalIndexLoader(settings())
    with pytest.raises(IndexUnavailable):
        with loader.session([ref]):
            pass
    assert loader.handles() == [] and loader.search_slots.in_use == 0


def test_prepare_opens_once_and_stops_on_a_wrong_file(two) -> None:
    a, b = two
    loader = RegionalIndexLoader(settings())
    loader.prepare([a, b])
    assert sorted((h["source_id"], h["refs"]) for h in loader.handles()) == [("src-a", 0), ("src-b", 0)]
    assert loader.close_idle() == 2
    with loader.session([a]):
        pass
    assert loader.stats()["sha256_computed"] == 2              # the unchanged file is not hashed again
    with pytest.raises(IndexUnavailable):
        loader.prepare([replace(b, sha256="1" * 64)])


def test_read_failure_and_memory_error_are_errors(two, monkeypatch) -> None:
    a, _ = two
    loader = RegionalIndexLoader(settings())
    from hererisk.common.loader import loader as mod

    def boom(_):
        raise shapely.errors.GEOSException("x")
    monkeypatch.setattr(mod.shapely, "from_wkb", boom)
    with loader.session([a]) as s:
        with pytest.raises(LoaderError) as e:
            s.candidates(X0 + U, Y0 + U)
    assert e.value.reason == "read_failed"

    def oom(_):
        raise MemoryError
    monkeypatch.setattr(mod.shapely, "from_wkb", oom)
    with loader.session([a]) as s:
        with pytest.raises(LoaderError) as e:
            s.candidates(X0 + U, Y0 + U)
    assert e.value.reason == "memory" and loader.budget.used == 0 and len(loader.cache) == 0


def test_deadline_and_busy_slots(two) -> None:
    a, _ = two
    loader = RegionalIndexLoader(settings(max_concurrent=1, acquire_wait_s=0.05))
    with pytest.raises(LoaderBusy):
        loader.session([a], deadline=time.monotonic() - 1).__enter__()
    held = loader.session([a]).__enter__()
    try:
        with pytest.raises(LoaderBusy) as e:
            loader.session([a]).__enter__()
        assert e.value.reason == "search_busy"
    finally:
        held.__exit__(None, None, None)
    assert search(loader, [a], X0 + U / 2, Y0 + U / 2)["complete"]


# 4. cache, pins, single-flight, generations, concurrency ------------------------------------------------
def test_cache_never_evicts_a_pinned_entry() -> None:
    c = GeometryCache(100)
    v, cached = c.load("a", 60, lambda: "A", 1)
    assert cached and c.pins("a") == 1
    v, cached = c.load("b", 60, lambda: "B", 1)               # would need "a" evicted: it is pinned
    assert v == "B" and not cached and c.used == 60
    c.unpin("a")
    assert c.load("b", 60, lambda: "B", 1)[1] and "a" not in c._entries and c.used == 60
    with pytest.raises(RuntimeError):
        c.unpin("a")


def test_budget_and_slots_wait_then_fail() -> None:
    b = ByteBudget(100)
    b.reserve(80, 0)
    with pytest.raises(LoaderBusy):
        b.reserve(30, 0.05)
    threading.Timer(0.05, b.release, (80,)).start()
    b.reserve(30, 1.0)
    with pytest.raises(LoaderLimit):
        b.reserve(101, 1.0)
    s = Slots(1, "x")
    s.acquire(0)
    with pytest.raises(LoaderBusy):
        s.acquire(0.01)


def test_slots_and_budget_grant_in_arrival_order() -> None:
    s = Slots(1, "x")
    s.acquire(0)
    order = []

    def wait(tag):
        s.acquire(2)
        order.append(tag)
        time.sleep(0.01)
        s.release()
    ts = []
    for tag in range(5):
        ts.append(threading.Thread(target=wait, args=(tag,)))
        ts[-1].start()
        time.sleep(0.02)                                       # arrival order 0..4
    s.release()
    [t.join() for t in ts]
    assert order == [0, 1, 2, 3, 4] and s.in_use == 0
    b = ByteBudget(100)
    b.reserve(90, 0)
    got = []
    big = threading.Thread(target=lambda: (b.reserve(60, 2), got.append("big")))
    big.start()
    time.sleep(0.02)
    small = threading.Thread(target=lambda: (b.reserve(5, 2), got.append("small")))
    small.start()                                              # would fit now, but arrived after "big"
    time.sleep(0.05)
    assert got == []
    b.release(90)
    big.join(), small.join()
    assert sorted(got) == ["big", "small"] and b.used == 65     # FIFO shown above: "small" waited behind "big"


def test_cache_pinned_bytes_stay_consistent() -> None:
    c = GeometryCache(1000)
    for i in range(20):
        c.load(i, 100, lambda i=i: i, 1)
        if i % 3:
            c.unpin(i)
        assert c.pinned == 100 * sum(1 for e in c._entries.values() if e.pins) and c.used <= 1000
    assert c.used == sum(e.cost for e in c._entries.values())


def test_same_point_at_once_opens_and_parses_once(two) -> None:
    a, b = two
    loader = RegionalIndexLoader(settings(max_concurrent=32, max_connections=4))
    full = full_index(("src-a", comps(SHAPES, "a")), ("src-b", comps([P(box(1.5, 1.5, 3, 3)), P(SELF_TOUCH)], "b")))
    x, y = X0 + 2.7 * U, Y0 + 2.7 * U
    start = threading.Barrier(32)
    out = []

    def run():
        start.wait()
        out.append(search(loader, [a, b], x, y))
    ts = [threading.Thread(target=run) for _ in range(32)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    st = loader.stats()
    assert all(r == full.search(x, y) for r in out) and len(out) == 32
    assert st["opens"] == 2 and st["sha256_computed"] == 2                 # one open per source x generation
    assert st["cache"]["loads"] == 3                                       # one parse per component
    assert st["connections"]["peak"] <= 4 and st["transient"]["used_bytes"] == 0


def test_scattered_concurrent_searches_with_a_tiny_cache(two) -> None:
    a, b = two
    cb = comps([P(box(1.5, 1.5, 3, 3)), P(SELF_TOUCH)], "b")
    full = full_index(("src-a", comps(SHAPES, "a")), ("src-b", cb))
    pts = points_of(SHAPES)[::3]
    expect = [full.search(x, y) for x, y in pts]
    loader = RegionalIndexLoader(settings(geometry_cache_bytes=5000, max_concurrent=6, max_connections=3,
                                          acquire_wait_s=1.5, open_wait_s=1.5))
    bad, errors = [], []

    def run(k):
        for i in range(k, len(pts), 12):
            try:
                if search(loader, [a, b], *pts[i]) != expect[i]:
                    bad.append(i)
            except LoaderBusy:
                errors.append(i)
    ts = [threading.Thread(target=run, args=(k,)) for k in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    st = loader.stats()
    assert bad == [] and errors == []
    assert st["cache"]["evictions"] > 0 and st["cache"]["peak_bytes"] <= 5000
    assert st["transient"]["used_bytes"] == 0 and loader.cache.used <= 5000
    assert all(e.pins == 0 for e in loader.cache._entries.values())


def test_generation_switch_keeps_the_old_one_until_released(tmp_path) -> None:
    g1 = make_index(tmp_path, "src-a", "g1", comps(SHAPES[:2], "old"), label="old")
    g2 = make_index(tmp_path, "src-a", "g2", comps(SHAPES[:2], "new"), label="new")
    loader = RegionalIndexLoader(settings(max_open_indexes=2))
    x, y = X0 + U / 2, Y0 + U / 2
    old = loader.session([g1]).__enter__()
    with loader.session([g2]) as s:
        assert {c.feature_ref for c in s.candidates(x, y)} == {"new-0"}
        assert sorted((h["generation"], h["refs"]) for h in loader.handles()) == [("g1", 1), ("g2", 1)]
    assert {c.feature_ref for c in old.candidates(x, y)} == {"old-0"}          # the old view is intact
    third = make_index(tmp_path, "src-b", "g1", comps(SHAPES[:1], "b"))
    with pytest.raises(LoaderBusy):                         # g1 in use, g2 idle -> g2 is closed for src-b
        loader.session([third, g2], deadline=time.monotonic() + 0.2).__enter__()
    old.__exit__(None, None, None)
    assert loader.close_idle() >= 1 and loader.handles() == []
    # concurrent switching: every answer comes from one generation only
    mixed = []

    def run(ref, tag):
        for _ in range(40):
            with loader.session([ref]) as s:
                refs = {c.feature_ref.split("-")[0] for c in s.candidates(x, y)}
                attrs = s.attributes("src-a", [f"{tag}-0"])
                if refs != {tag} or attrs[f"{tag}-0"]["label"] != f"{tag}:{tag}-0":
                    mixed.append(tag)
    ts = [threading.Thread(target=run, args=(r, t)) for r, t in [(g1, "old"), (g2, "new")] * 4]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert mixed == []


# 5. resource settings ----------------------------------------------------------------------------------
def test_conf_common_definitions_load_and_fit_the_budget() -> None:
    s = resources.load(REPO)
    b = s.budget()
    assert b["sum"] <= b["B_process"] <= b["L_container_x_r"]
    assert s.request_timeout_s == 2.0 and s.acquire_wait_s < 2.0 and s.open_wait_s < 2.0
    doc = json.loads((REPO / "conf" / "common" / "location-resources.json").read_text("utf-8"))
    assert doc["status"] == "proposed_pending_owner_approval"
    assert set(doc["items"]) == set(resources.ITEM_FIELDS)


@pytest.mark.parametrize("env, ok", [
    ({}, True),
    ({"search.transient_budget_bytes": 16 * 64 * MiB}, False),           # the withdrawn 16 x 64 MiB
    ({"loader.max_connections": 128, "loader.sqlite_cache_kib": 8192}, False),   # the withdrawn 32 x 4 x 8 MiB
    ({"search.acquire_wait_s": 2.0}, False),
    ({"memory.process_budget_bytes": 1024 * MiB}, False),               # above L x r
    ({"search.coordinate_bytes": 16}, False),                           # not settable by an environment
    ({"resolver.union_node_bytes": 1}, False),                          # not settable by an environment
    ({"loader.max_connections": 0}, False),
    ({"no.such.item": 1}, False),
])
def test_inconsistent_settings_do_not_start(env, ok) -> None:
    doc = json.loads((REPO / "conf" / "common" / "location-resources.json").read_text("utf-8"))
    if ok:
        resources.resolve(doc, env)
    else:
        with pytest.raises(ConfigurationError):
            resources.resolve(doc, env)


def test_env_sample_is_valid_and_strict(tmp_path) -> None:
    for p in sorted((REPO / "env" / "samples").glob("location-resources.*.json")):
        resources.load(REPO, p)
    bad = tmp_path / "e.json"
    bad.write_text(json.dumps({"schema_version": "location-resources-env-v0.1", "environment": "x",
                               "values": {"search.max_concurrent": 4}, "extra": 1}))
    with pytest.raises(ConfigurationError):
        resources.load(REPO, bad)


# 6. dependencies: common only; in the product only the tsunami provider uses the Loader (Phase 4-N.5) ---------------------------
def _imports(path: Path) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
        elif isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
    return out


def test_loader_imports_only_common_and_is_not_used_by_the_product() -> None:
    src = REPO / "src" / "hererisk"
    for p in (src / "common" / "loader").glob("*.py"):
        # a shared geometry is never prepared: GEOS builds the prepared index lazily on first use, and a
        # concurrent first use corrupts the heap (found in Phase 4-N.4, research.prepared_race)
        assert "shapely.prepare" not in p.read_text("utf-8"), p.name
        assert all(not m.startswith("hererisk.") or m.startswith("hererisk.common.") for m in _imports(p)), p.name
    for p in (src / "common" / "polygon").glob("*.py"):
        assert not any(m.startswith("hererisk.common.loader") for m in _imports(p))
    users = {"tsunami_provider.py", "server.py", "common_base.py", "flood_provider.py"}   # 4-N.5 tsunami, 4-N.6 flood
    for p in list((src / "location").glob("*.py")) + list((src / "flood").glob("*.py")):
        if p.parent.name == "location" and p.name in users:
            continue
        if p.parent.name == "flood" and p.name in ("index.py", "index_v2.py", "verify.py"):
            continue                                 # Phase 4-N.6: the flood v0.2 builder and its CLI / check
        assert not any(m.startswith("hererisk.common.loader") or m == "hererisk.tsunami.index_v2" for m in _imports(p)), p.name


# 7. Phase 4-N.4.1 audit: close during use, single-flight failures ---------------------------------------
def test_close_refuses_new_sessions_and_keeps_active_ones_valid(two) -> None:
    a, b = two
    loader = RegionalIndexLoader(settings())
    x, y = X0 + U / 2, Y0 + U / 2
    active = loader.session([a]).__enter__()
    loader.close()
    with pytest.raises(LoaderError) as e:                  # a closed loader opens nothing again
        loader.session([b]).__enter__()
    assert e.value.reason == "loader_closed" and loader.search_slots.in_use == 1
    assert [h["refs"] for h in loader.handles()] == [1]     # the referenced handle is not closed under it
    assert {c.feature_ref for c in active.candidates(x, y)} == {"a-0"}
    active.__exit__(None, None, None)
    assert loader.handles() == [] and loader.pool.total == 0 and loader.budget.used == 0
    assert len(loader.cache) == 0


def test_a_failed_single_flight_load_frees_its_key_and_every_waiter_gets_an_error() -> None:
    c = GeometryCache(1000)
    started, release = threading.Event(), threading.Event()

    def boom():
        started.set()
        release.wait(2)
        raise LoaderError("read_failed")
    errors = []

    def owner():
        try:
            c.load("k", 10, boom, 2)
        except LoaderError as exc:
            errors.append(("owner", exc.reason))

    def waiter():
        try:
            c.load("k", 10, lambda: "never", 2)
        except LoaderError as exc:
            errors.append(("waiter", exc.reason))
    t1 = threading.Thread(target=owner)
    t1.start()
    started.wait(2)
    ws = [threading.Thread(target=waiter) for _ in range(4)]
    [w.start() for w in ws]
    time.sleep(0.05)
    release.set()
    t1.join(), [w.join() for w in ws]
    assert sorted(errors) == [("owner", "read_failed")] + [("waiter", "read_failed")] * 4
    assert c._flights == {} and c.used == 0 and c.pinned == 0
    assert c.load("k", 10, lambda: "ok", 1) == ("ok", True)             # the key can be loaded again


def test_a_failed_shared_open_gives_each_waiter_its_own_error(two, monkeypatch) -> None:
    a, _ = two
    loader = RegionalIndexLoader(settings(max_concurrent=8))
    from hererisk.common.loader import loader as mod
    real = mod.RegionalIndexLoader._open_handle
    gate = threading.Event()

    def slow_fail(self, ref, *rest):
        gate.wait(2)
        raise IndexUnavailable("index_unreadable")
    monkeypatch.setattr(mod.RegionalIndexLoader, "_open_handle", slow_fail)
    caught = []

    def run():
        try:
            loader.session([a]).__enter__()
        except LoaderError as exc:
            caught.append(exc)
    ts = [threading.Thread(target=run) for _ in range(5)]
    [t.start() for t in ts]
    time.sleep(0.1)
    gate.set()
    [t.join() for t in ts]
    assert len(caught) == 5 and {e.reason for e in caught} == {"index_unreadable"}
    assert len({id(e) for e in caught}) == 5                 # never one exception object raised in 5 threads
    assert loader._opening == {} and loader.search_slots.in_use == 0
    monkeypatch.setattr(mod.RegionalIndexLoader, "_open_handle", real)
    assert search(loader, [a], X0 + U / 2, Y0 + U / 2)["complete"]     # a later open works


# 8. Phase 4-N.4.1 correction: close() while an index is being opened ------------------------------------
def _gate_open(monkeypatch):
    """``_open_handle`` waits for the returned event, then opens for real (the open is in progress)."""
    from hererisk.common.loader import loader as mod
    real = mod.RegionalIndexLoader._open_handle
    entered, gate = threading.Event(), threading.Event()

    def gated(self, ref, *rest):
        entered.set()
        gate.wait(5)
        return real(self, ref, *rest)
    monkeypatch.setattr(mod.RegionalIndexLoader, "_open_handle", gated)
    return entered, gate


def _assert_nothing_left(loader) -> None:
    assert loader.handles() == [] and loader._opening == {}
    assert loader.pool.total == 0 and loader.budget.used == 0 and len(loader.cache) == 0
    assert loader.search_slots.in_use == 0 and loader.open_slots.in_use == 0


def test_close_during_an_open_registers_no_handle_and_ends_every_waiter(two, monkeypatch) -> None:
    a, _ = two
    loader = RegionalIndexLoader(settings(max_concurrent=8, open_wait_s=1.0, acquire_wait_s=1.0))
    entered, gate = _gate_open(monkeypatch)
    caught = []

    def run():
        try:
            with loader.session([a], deadline=time.monotonic() + 1.9) as s:
                s.candidates(X0 + U / 2, Y0 + U / 2)
            caught.append("searched")
        except LoaderError as exc:
            caught.append(exc.reason)
    ts = [threading.Thread(target=run) for _ in range(5)]  # 1 owner of the open + 4 single-flight waiters
    [t.start() for t in ts]
    assert entered.wait(2)
    time.sleep(0.05)
    loader.close()                                          # the owner has passed the _closed check
    gate.set()
    [t.join(3) for t in ts]
    assert not any(t.is_alive() for t in ts)
    assert caught == ["loader_closed"] * 5
    _assert_nothing_left(loader)


def test_close_while_waiting_for_a_free_index_slot_ends_the_wait(two) -> None:
    a, b = two
    loader = RegionalIndexLoader(settings(max_open_indexes=1, open_wait_s=1.0, acquire_wait_s=1.0))
    held = loader.session([a]).__enter__()                  # the only open index is in use
    caught = []

    def run():
        t0 = time.monotonic()
        try:
            loader.session([b], deadline=time.monotonic() + 1.9).__enter__()
            caught.append(("opened", 0))
        except LoaderError as exc:
            caught.append((exc.reason, time.monotonic() - t0))
    t = threading.Thread(target=run)
    t.start()
    time.sleep(0.2)                                         # b is opened and waits in _insert
    loader.close()
    t.join(3)
    assert not t.is_alive() and caught[0][0] == "loader_closed" and caught[0][1] < 0.6
    assert [h["source_id"] for h in loader.handles()] == ["src-a"]
    held.__exit__(None, None, None)
    _assert_nothing_left(loader)


# 9. Phase 4-N.4.2 (V-N2-01): idle handles closed while a new one is registered -------------------------
def _age(loader, *refs, by=601.0):
    """Makes the handles of ``refs`` look unused for ``by`` seconds (the idle_close_s branch, no waiting)."""
    for h in loader._handles.values():
        if any(h.key == r.key for r in refs):
            h.last_used -= by


def _left_after(loader) -> None:
    assert loader._opening == {} and loader.search_slots.in_use == 0 and loader.open_slots.in_use == 0
    assert loader.budget.used == 0 and loader.cache.pinned == 0
    assert all(h["refs"] == 0 for h in loader.handles())
    assert all(not h.closed for h in loader._handles.values())


@pytest.mark.parametrize("idle", [0, 1, 3])
def test_idle_handles_closed_on_insert_do_not_replace_the_new_handle(tmp_path, idle) -> None:
    olds = [make_index(tmp_path, f"src-o{i}", "g1", comps([P(box(0, 0))], f"o{i}")) for i in range(3)]
    new_source = make_index(tmp_path, "src-new", "g1", comps([P(box(0, 0))], "n"))
    loader = RegionalIndexLoader(settings())
    loader.prepare(olds)
    _age(loader, *olds[:idle])
    x, y = X0 + U / 2, Y0 + U / 2
    with loader.session([new_source]) as s:
        assert {c.feature_ref for c in s.candidates(x, y)} == {"n-0"}
        assert s.generations == {"src-new": "g1"}
    keys = [(h["source_id"], h["generation"]) for h in loader.handles()]
    assert ("src-new", "g1") in keys
    assert sorted(k for k in keys if k[0] != "src-new") == [(f"src-o{i}", "g1") for i in range(idle, 3)]
    _left_after(loader)
    loader.close()
    _assert_nothing_left(loader)


def test_idle_old_generation_closed_while_the_new_generation_is_registered(tmp_path) -> None:
    g1 = make_index(tmp_path, "src-a", "g1", comps([P(box(0, 0))], "g1"))
    g2 = make_index(tmp_path, "src-a", "g2", comps([P(box(0, 0))], "g2"))
    loader = RegionalIndexLoader(settings())
    loader.prepare([g1])
    _age(loader, g1)
    assert search(loader, [g2], X0 + U / 2, Y0 + U / 2)["complete"]
    assert loader.handles() == [{"source_id": "src-a", "generation": "g2", "refs": 0}]
    _left_after(loader)
    with loader.session([g1]) as s:                         # the closed generation reopens, not revived
        assert s.generations == {"src-a": "g1"}
        assert {c.feature_ref for c in s.candidates(X0 + U / 2, Y0 + U / 2)} == {"g1-0"}
    assert loader.counters["opens"] == 3 and loader.counters["closes"] == 1
    _left_after(loader)


def test_idle_close_with_the_handle_limit_and_concurrent_opens(tmp_path) -> None:
    refs = [make_index(tmp_path, f"src-{i}", "g1", comps([P(box(0, 0))], f"s{i}")) for i in range(6)]
    loader = RegionalIndexLoader(settings(max_open_indexes=3, max_concurrent=8, open_wait_s=1.0, acquire_wait_s=1.0))
    loader.prepare(refs[:3])
    _age(loader, *refs[:3])
    out, errors = [], []

    def run(r):
        try:
            out.append(search(loader, [r], X0 + U / 2, Y0 + U / 2)["complete"])
        except Exception as exc:                            # noqa: BLE001 - any exception is a failure here
            errors.append(repr(exc))
    ts = [threading.Thread(target=run, args=(r,)) for r in refs[3:] for _ in range(3)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    assert errors == [] and out == [True] * 9
    assert sorted(h["source_id"] for h in loader.handles()) == ["src-3", "src-4", "src-5"]
    _left_after(loader)
    loader.close()
    _assert_nothing_left(loader)


def test_idle_close_racing_close_leaves_nothing(tmp_path, monkeypatch) -> None:
    old = make_index(tmp_path, "src-old", "g1", comps([P(box(0, 0))], "o"))
    new = make_index(tmp_path, "src-new", "g1", comps([P(box(0, 0))], "n"))
    loader = RegionalIndexLoader(settings(open_wait_s=1.0, acquire_wait_s=1.0))
    loader.prepare([old])
    _age(loader, old)
    entered, gate = _gate_open(monkeypatch)
    caught = []

    def run():
        try:
            search(loader, [new], X0 + U / 2, Y0 + U / 2)
            caught.append("searched")
        except LoaderError as exc:
            caught.append(exc.reason)
    t = threading.Thread(target=run)
    t.start()
    assert entered.wait(2)
    loader.close()
    gate.set()
    t.join(3)
    assert caught == ["loader_closed"]
    _assert_nothing_left(loader)


# 10. Phase 4-N.4.2 (V-N2-02): a failure after the parse, in the cache admission or the pin bookkeeping ----
class _FailOnce:
    """Raises MemoryError the first ``times`` calls, then calls the real function."""

    def __init__(self, real, times=1):
        self.real, self.times, self.calls = real, times, 0

    def __call__(self, *a, **k):
        self.calls += 1
        if self.calls <= self.times:
            raise MemoryError("injected")
        return self.real(*a, **k)


def _cache_consistent(c: GeometryCache) -> None:
    assert c._flights == {}
    assert c.used == sum(e.cost for e in c._entries.values())
    assert c.pinned == sum(e.cost for e in c._entries.values() if e.pins > 0)


@pytest.mark.parametrize("where", ["admit", "entry", "pin", "used_counter"])
def test_a_memory_error_in_cache_admission_frees_the_flight_and_recovers(two, monkeypatch, where) -> None:
    a, _ = two
    loader = RegionalIndexLoader(settings())
    from hererisk.common.loader import control
    x, y = X0 + U / 2, Y0 + U / 2
    reference = search(loader, [a], x, y)
    loader.close()
    loader = RegionalIndexLoader(settings())
    c = loader.cache
    if where == "admit":
        monkeypatch.setattr(c, "_admit", _FailOnce(c._admit))
    elif where == "entry":
        monkeypatch.setattr(control, "_Entry", _FailOnce(control._Entry))
    elif where == "pin":
        monkeypatch.setattr(c, "_pin_locked", _FailOnce(c._pin_locked))
    else:                                                   # after the entry is in the dict: roll it back
        real_pin = c._pin_locked
        state = {"n": 0}

        def pin_then_fail(e):
            real_pin(e)
            state["n"] += 1
            if state["n"] == 1:
                raise MemoryError("injected")
        monkeypatch.setattr(c, "_pin_locked", pin_then_fail)
    with pytest.raises(LoaderError) as e:
        search(loader, [a], x, y)
    assert e.value.reason == "memory"
    _cache_consistent(c)
    assert loader.budget.used == 0 and loader.search_slots.in_use == 0 and c.pinned == 0
    assert search(loader, [a], x, y) == reference           # the same geometries load again
    _cache_consistent(c)
    assert c.pinned == 0 and loader.budget.used == 0


def test_waiters_of_a_flight_that_fails_in_admission_end_in_bounded_time() -> None:
    c = GeometryCache(10_000)
    started, release = threading.Event(), threading.Event()
    real_admit = c._admit

    def slow_value():
        started.set()
        release.wait(2)
        return "value"

    def failing_admit(*a):
        raise MemoryError("injected")
    c._admit = failing_admit
    results = []

    def owner():
        try:
            c.load("k", 10, slow_value, 2)
        except MemoryError:
            results.append("owner:memory")

    def waiter():
        t0 = time.monotonic()
        try:
            c.load("k", 10, lambda: "never", 1.5)
            results.append("waiter:value")
        except LoaderError as exc:
            results.append(f"waiter:{exc.reason}:{time.monotonic() - t0 < 1.0}")
    t1 = threading.Thread(target=owner)
    t1.start()
    started.wait(2)
    ws = [threading.Thread(target=waiter) for _ in range(4)]
    [w.start() for w in ws]
    time.sleep(0.05)
    release.set()
    t1.join(3), [w.join(3) for w in ws]
    assert sorted(results) == ["owner:memory"] + ["waiter:memory:True"] * 4
    _cache_consistent(c)
    c._admit = real_admit
    assert c.load("k", 10, lambda: "ok", 1) == ("ok", True)
    _cache_consistent(c)


@pytest.mark.parametrize("site", ["load", "pin"])
def test_a_memory_error_recording_a_pin_does_not_leak_the_pin(two, monkeypatch, site) -> None:
    """The session's pin list cannot grow (MemoryError) after the cache pinned an entry for it."""
    a, _ = two
    loader = RegionalIndexLoader(settings())
    x, y = X0 + U / 2, Y0 + U / 2
    if site == "pin":
        search(loader, [a], x, y)                           # cached: the next search pins with cache.pin
    from hererisk.common.loader import loader as mod

    class FailingList(list):
        def append(self, v):
            raise MemoryError("injected")
    real_init = mod.Session.__init__

    def init(self, *args, **kw):
        real_init(self, *args, **kw)
        self._pins = FailingList()
    monkeypatch.setattr(mod.Session, "__init__", init)
    with pytest.raises(LoaderError) as e:
        search(loader, [a], x, y)
    assert e.value.reason == "memory"
    monkeypatch.setattr(mod.Session, "__init__", real_init)
    _cache_consistent(loader.cache)
    assert loader.cache.pinned == 0 and loader.budget.used == 0 and loader.search_slots.in_use == 0
    assert search(loader, [a], x, y)["complete"]


# 11. Phase 4-N.4.2 (V-N2-03): resident cost and read peak are reserved separately ------------------------
def test_geometry_cost_defaults_equal_the_definitions() -> None:
    s = settings()
    assert s.cost == resources.GeometryCost()                # the dataclass defaults are the conf defaults


def test_resident_cost_counts_rings_and_parts_from_the_row() -> None:
    c = resources.GeometryCost()
    simple = shapely.Polygon([(i, (i * 7) % 5) for i in range(100)] + [(0, 0)]).buffer(0)
    tri = [[(0, 0), (1, 0), (0, 1), (0, 0)]]
    holes = shapely.Polygon([(0, 0), (100, 0), (100, 100), (0, 100)],
                            [[(x + .1, y + .1), (x + .5, y + .1), (x + .1, y + .5), (x + .1, y + .1)]
                             for x in range(1, 90, 2) for y in range(1, 90, 2)])
    multi = shapely.MultiPolygon([shapely.Polygon([(x, y), (x + .5, y), (x, y + .5)]) for x in range(60) for y in range(60)])
    for g, parts in [(simple, 1), (holes, 1 + 45 * 45), (multi, 3600)]:
        w, n = len(shapely.to_wkb(g)), int(shapely.get_num_coordinates(g))
        assert c.parts(w, n) >= parts                         # an upper bound of the rings and parts
        assert c.resident(w, n) >= c.coordinate_bytes * n + c.part_bytes * parts + c.fixed_bytes
    del tri
    # the factor k = 2 of Phase 4-N.4 was below the measured 3.6 x / 4.3 x for tiny rings / parts
    for g in (holes, multi):
        w, n = len(shapely.to_wkb(g)), int(shapely.get_num_coordinates(g))
        assert c.resident(w, n) > 3 * w


def test_the_read_peak_is_reserved_before_the_read_and_released_after_it(two, monkeypatch) -> None:
    a, _ = two
    loader = RegionalIndexLoader(settings(geometry_cache_bytes=0))
    x, y = X0 + U / 2, Y0 + U / 2
    seen = []
    native = shapely.from_wkb
    from hererisk.common.loader import loader as mod

    def watch(raw):
        seen.append((len(raw), loader.budget.used))
        return native(raw)
    monkeypatch.setattr(mod.shapely, "from_wkb", watch)
    with loader.session([a]) as s:
        cands = s.candidates(x, y)
        after = loader.budget.used
    w = seen[0][0]
    db = sqlite3.connect(f"file:{a.path}?mode=ro", uri=True)
    n = db.execute("SELECT vertices FROM components WHERE feature_ref = 'a-0'").fetchone()[0]
    db.close()
    c = loader.settings.cost
    assert len(cands) == 1 and seen[0][1] == c.resident(w, n) + c.read(w)     # reserved while parsing
    assert after == c.resident(w, n)                                          # the raw part given back
    assert loader.budget.used == 0


def test_a_failed_read_returns_the_whole_reservation(two, monkeypatch) -> None:
    a, _ = two
    loader = RegionalIndexLoader(settings(geometry_cache_bytes=0))
    from hererisk.common.loader import loader as mod

    def boom(raw):
        raise shapely.errors.GEOSException("injected")
    monkeypatch.setattr(mod.shapely, "from_wkb", boom)
    with loader.session([a]) as s:
        with pytest.raises(LoaderError) as e:
            s.candidates(X0 + U / 2, Y0 + U / 2)
        assert loader.budget.used == 0                      # nothing kept for a geometry that does not exist
    assert e.value.reason == "read_failed" and loader.budget.used == 0


def test_a_row_whose_vertices_do_not_match_its_wkb_is_a_read_failure(tmp_path) -> None:
    ref = make_index(tmp_path, "src-a", "g1", comps([P(box(0, 0))], "a"))
    db = sqlite3.connect(ref.path)
    db.execute("UPDATE components SET vertices = 2")         # an index that would under-reserve
    db.commit()
    db.close()
    ref = layout.describe(Path(ref.path))
    loader = RegionalIndexLoader(settings())
    with loader.session([ref]) as s:
        with pytest.raises(LoaderError) as e:
            s.candidates(X0 + U / 2, Y0 + U / 2)
    assert e.value.reason == "read_failed" and loader.budget.used == 0 and loader.cache._flights == {}


def test_attributes_are_reserved_before_they_are_read(two) -> None:
    a, _ = two
    loader = RegionalIndexLoader(settings())
    with loader.session([a]) as s:
        before = loader.budget.used
        attrs = s.attributes("src-a", ["a-0", "a-1"])
        assert set(attrs) == {"a-0", "a-1"} and loader.budget.used > before
    assert loader.budget.used == 0
    tiny = RegionalIndexLoader(settings(transient_budget_bytes=1 << 20))
    with tiny.session([a]) as s:
        tiny.budget.reserve(tiny.budget.total - 100, 0.1)   # almost nothing left
        with pytest.raises(LoaderBusy):
            s.attributes("src-a", ["a-0"])
        tiny.budget.release(tiny.budget.total - 100)
    assert tiny.budget.used == 0


# 12. Phase 4-N.4.2 (V-N2-05): the open check uses a pooled connection --------------------------------------
def test_the_open_check_connection_counts_in_the_pool_maximum(two, monkeypatch) -> None:
    a, b = two
    loader = RegionalIndexLoader(settings(max_connections=1, open_wait_s=0.3, acquire_wait_s=0.3))
    seen = []
    real = layout.read_meta

    def observe(path, conn=None):
        seen.append((loader.pool.total, conn.execute("PRAGMA cache_size").fetchone()[0]))
        return real(path, conn)
    from hererisk.common.loader import loader as mod
    monkeypatch.setattr(mod.layout, "read_meta", observe)
    s = loader.session([a]).__enter__()
    s.candidates(X0 + U / 2, Y0 + U / 2)                    # a's connection is now idle in the pool
    held = loader.pool.acquire(s._handles[0], 0.1)          # ... and now in use: no free connection
    with pytest.raises(LoaderBusy) as e:
        loader.session([b]).__enter__()                     # the open check waits for a connection
    assert e.value.reason == "connection_busy" and loader.pool.total == 1
    loader.pool.release(s._handles[0], held)
    with loader.session([b]) as sb:                         # an idle one is closed to make room
        assert sb.generations == {"src-b": "g1"}
    s.__exit__(None, None, None)
    assert all(total == 1 for total, _ in seen)             # the check's connection is the only one
    assert {cache for _, cache in seen} == {-loader.settings.sqlite_cache_kib}
    assert loader.pool.peak == 1
    loader.close()
    assert loader.pool.total == 0


def test_a_failed_open_check_leaves_no_connection(two, monkeypatch) -> None:
    a, _ = two
    loader = RegionalIndexLoader(settings())
    from hererisk.common.loader import loader as mod

    def broken(path, conn=None):
        raise sqlite3.DatabaseError("injected")
    monkeypatch.setattr(mod.layout, "read_meta", broken)
    with pytest.raises(IndexUnavailable) as e:
        loader.session([a]).__enter__()
    assert e.value.reason == "index_unreadable" and loader.pool.total == 0 and loader._opening == {}


# 13. Phase 4-N.4.3 (R1-H01): attribute values are counted in full before they are read --------------------
def _attr_index(tmp_path, values, name="src-attr"):
    p = tmp_path / f"{name}.sqlite"
    db = layout.create(p, "v")
    for i, v in enumerate(values, 1):
        db.execute("INSERT INTO components VALUES (?, ?, 'valid', NULL, ?, ?, ?, ?, 5, ?)",
                   (i, str(i), X0, Y0, X0 + U, Y0 + U, shapely.to_wkb(shapely.box(X0, Y0, X0 + U, Y0 + U))))
        db.execute("INSERT INTO component_rtree VALUES (?, ?, ?, ?, ?)", (i, X0, X0 + U, Y0, Y0 + U))
        db.execute("INSERT INTO attributes VALUES (?, ?)", (i, v))
    layout.finish(db, {"source_id": name, "generation": "g1", "index_format": "test-attr-v1", "built_at": "t"})
    db.close()
    return layout.describe(p)


@pytest.mark.parametrize("value", ["x\x00" + "a" * (2 << 20), "a" * (2 << 20)], ids=["nul", "plain"])
def test_a_long_text_attribute_beyond_the_pool_is_refused_before_it_is_read(tmp_path, value) -> None:
    """The audit's case (R1-H01): SQLite length() stops at a NUL; the value returned to Python does not."""
    ref = _attr_index(tmp_path, [value])
    loader = RegionalIndexLoader(settings(transient_budget_bytes=1 << 20))
    with loader.session([ref]) as s:
        with pytest.raises(LoaderLimit) as e:
            s.attributes(ref.source_id, ["1"])
        assert e.value.reason == "transient_budget_exceeded" and loader.budget.used == 0
    assert loader.budget.used == 0 and loader.pool.total <= loader.settings.max_connections
    loader.close()
    _assert_nothing_left(loader)


@pytest.mark.parametrize("value", ["x\x00" + "a" * 5000, "津波" * 3000, "\U0001F30A" + "a" * 5000, "é" * 4000,
                                   b"\x00\x01" * 3000, 2 ** 62, 3.5, None],
                         ids=["nul", "japanese", "ucs4", "latin1", "blob", "integer", "real", "null"])
def test_every_attribute_type_is_reserved_at_least_its_python_size(tmp_path, value) -> None:
    import sys
    ref = _attr_index(tmp_path, [value])
    loader = RegionalIndexLoader(settings())
    with loader.session([ref]) as s:
        attrs = s.attributes(ref.source_id, ["1"])
        assert attrs["1"]["v"] == value                     # returned in full, NUL included
        kept = loader.budget.used
        assert kept >= sys.getsizeof(attrs["1"]) + sys.getsizeof(attrs["1"]["v"]) + sys.getsizeof("1")
    assert loader.budget.used == 0


def test_the_attribute_read_copy_is_given_back_after_the_read(tmp_path, monkeypatch) -> None:
    ref = _attr_index(tmp_path, ["a" * 100_000, "b" * 10])
    loader = RegionalIndexLoader(settings())
    seen = []
    real = loader.budget.release
    monkeypatch.setattr(loader.budget, "release", lambda n: seen.append(n) or real(n))
    with loader.session([ref]) as s:
        before = loader.budget.used
        s.attributes(ref.source_id, ["1", "2"])
        kept = loader.budget.used - before
        assert seen and seen[0] >= 100_000                  # SQLite's copy of the largest row, after reading
        assert kept >= 4 * 100_010                          # the values themselves stay reserved
    assert loader.budget.used == 0


@pytest.mark.parametrize("fault", ["sqlite", "memory"])
def test_a_failed_attribute_read_leaves_nothing_after_the_session(tmp_path, fault) -> None:
    ref = _attr_index(tmp_path, ["a" * 1000, "b" * 1000])
    loader = RegionalIndexLoader(settings())
    from hererisk.common.loader import loader as mod
    real = mod._Conn.execute

    def failing(self, sql, *a):
        if sql.startswith("SELECT c.feature_ref, a.*"):
            raise sqlite3.OperationalError("injected") if fault == "sqlite" else MemoryError()
        return real(self, sql, *a)
    with loader.session([ref]) as s:
        s.candidates(X0 + U / 2, Y0 + U / 2)
        mod._Conn.execute = failing
        try:
            with pytest.raises(LoaderError) as e:
                s.attributes(ref.source_id, ["1", "2"])
        finally:
            mod._Conn.execute = real
        assert e.value.reason == ("read_failed" if fault == "sqlite" else "memory")
        assert s.attributes(ref.source_id, ["1"])["1"]["v"] == "a" * 1000     # the session still works
    loader.close()
    _assert_nothing_left(loader)
