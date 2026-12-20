"""Phase 4-N.2: the Location Resolver (N03 index with SQLite R-tree) on synthetic N03 files.

Synthetic prefectures 13 and 14 around lon 139.00-139.012, lat 35.00-35.008, plus 47 tiny prefectures for
the national case. The in-memory ``N03Municipalities.locate`` and the providers' ``_Region.relation`` are the
reference. Nothing here is real data (the Tokyo / Kanagawa comparison is ``hererisk.research.resolver_compare``).
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import math
import sqlite3
import time
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

shapely = pytest.importorskip("shapely")

from hererisk.location import resolver as rv                          # noqa: E402
from hererisk.location.admin_index import AdminIndexError, build_index, main as admin_cli   # noqa: E402
from hererisk.flood.reference_v01 import _Region as FloodRegion    # noqa: E402
from hererisk.location.n03_municipality import MunicipalityDataError, N03Municipalities, _read_file   # noqa: E402
from hererisk.tsunami.reference_v01 import _Region as TsunamiRegion   # noqa: E402

REPO = Path(__file__).resolve().parents[2]
LAT = 35.004
KX = 111320.0 * math.cos(math.radians(LAT))       # the resolver's tolerance is on this (longitude) scale


def sq(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]


def feature(code, geometry, pref_name, name):
    return {"type": "Feature", "properties": {"N03_001": pref_name, "N03_002": None, "N03_003": None,
                                              "N03_004": name, "N03_005": None, "N03_007": code},
            "geometry": geometry}


def poly(*rings):
    return {"type": "Polygon", "coordinates": list(rings)}


def write_n03(path, pref, features):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"N03-20260101_{pref}.geojson", json.dumps({"type": "FeatureCollection", "features": features},
                                                               ensure_ascii=False))
    return path


F13 = [
    feature("13101", poly(sq(139.000, 35.000, 139.002, 35.004)), "テスト都", "甲区"),     # 13101 in two features:
    feature("13101", poly(sq(139.002, 35.000, 139.004, 35.004)), "テスト都", "甲区"),     #   the seam x=139.002 is internal
    feature("13102", poly(sq(139.004, 35.000, 139.008, 35.004)), "テスト都", "乙区"),
    feature("13103", {"type": "MultiPolygon", "coordinates": [
        [sq(139.000, 35.004, 139.004, 35.008), sq(139.0015, 35.0055, 139.0025, 35.0065)],   # with a hole
        [sq(139.020, 35.020, 139.021, 35.021)]]}, "テスト都", "丙村"),                       # and an island
    feature("13000", poly(sq(139.004, 35.004, 139.008, 35.008)), "テスト都", "所属未定地"),
]
F14 = [feature("14101", poly(sq(139.008, 35.000, 139.012, 35.008)), "テスト県", "丁市")]


def regions_file(d, prefs, name="regions.json"):
    p = d / name
    p.write_text(json.dumps({"regions": [{"prefecture_code": c, "address_isj": f"{c}.csv",
                                          "address_n03": f"N03-20260101_{c}_GML.zip"} for c in prefs]}), encoding="utf-8")
    return p


@pytest.fixture
def n03(tmp_path):
    write_n03(tmp_path / "N03-20260101_13_GML.zip", "13", F13)
    write_n03(tmp_path / "N03-20260101_14_GML.zip", "14", F14)
    return tmp_path


@pytest.fixture
def both(n03):
    regions = regions_file(n03, ["13", "14"])
    build_index(regions, n03 / "admin.sqlite")
    res = rv.LocationResolver(n03 / "admin.sqlite", regions_file=regions)
    yield res
    res.close()


def m(x_m):            # metres east on the tolerance's scale -> degrees of longitude
    return x_m / KX


# 1. index ------------------------------------------------------------------------------------------------
def test_index_keeps_every_feature_with_an_rtree_entry(n03) -> None:
    regions = regions_file(n03, ["13", "14"])
    out = build_index(regions, n03 / "admin.sqlite")
    assert out["features"] == 6 and out["prefectures"] == ["13", "14"] and out["coverage"] == "partial"
    db = sqlite3.connect(n03 / "admin.sqlite")
    rows = db.execute("SELECT municipality_code, unassigned, minx, maxx, wkb FROM areas ORDER BY id").fetchall()
    assert [r[0] for r in rows] == ["13101", "13101", "13102", "13103", "13000", "14101"]       # not merged
    assert [r[1] for r in rows] == [0, 0, 0, 0, 1, 0]
    assert db.execute("SELECT count(*) FROM area_rtree").fetchone()[0] == 6
    want = [g for p in ("13", "14") for _, g, _ in _read_file(n03 / f"N03-20260101_{p}_GML.zip", p)[1]]
    assert all(shapely.from_wkb(r[4]).equals_exact(g, 0) for r, g in zip(rows, want))           # the source's geometry
    meta = {k: json.loads(v) for k, v in db.execute("SELECT key, value FROM meta")}
    db.close()
    assert meta["status"] == "complete" and meta["index_format"] == "hererisk-admin-index-v0.1"
    assert len(meta["files"]["13"]["sha256"]) == 64 and meta["files"]["13"]["reference_date"] == "2026-01-01"


def test_a_failed_build_keeps_the_existing_index(n03) -> None:
    regions = regions_file(n03, ["13", "14"])
    build_index(regions, n03 / "admin.sqlite")
    before = (n03 / "admin.sqlite").read_bytes()
    (n03 / "N03-20260101_14_GML.zip").write_bytes(b"not a zip")
    with pytest.raises(MunicipalityDataError):                # the existing N03 reader's checks stop the build
        build_index(regions, n03 / "admin.sqlite")
    assert (n03 / "admin.sqlite").read_bytes() == before and not list(n03.glob("admin.sqlite.tmp-*"))
    assert admin_cli(["build", "--regions", str(regions), "--output", str(n03 / "admin.sqlite")]) == 3


def test_resolver_opens_only_a_complete_matching_index(n03) -> None:
    regions = regions_file(n03, ["13", "14"])
    build_index(regions, n03 / "admin.sqlite")
    rv.LocationResolver(n03 / "admin.sqlite", regions_file=regions).close()
    with pytest.raises(AdminIndexError):
        rv.LocationResolver(n03 / "admin.sqlite", regions_file=regions_file(n03, ["13"], "r13.json"))   # registration
    write_n03(n03 / "N03-20260101_14_GML.zip", "14", F14 + F14)
    with pytest.raises(AdminIndexError):
        rv.LocationResolver(n03 / "admin.sqlite", regions_file=regions)                                  # file changed
    db = sqlite3.connect(n03 / "admin.sqlite")
    db.execute("UPDATE meta SET value = '\"building\"' WHERE key = 'status'")
    db.commit()
    db.close()
    with pytest.raises(AdminIndexError, match="incomplete"):
        rv.LocationResolver(n03 / "admin.sqlite")
    (n03 / "junk.sqlite").write_bytes(b"junk" * 100)
    with pytest.raises(AdminIndexError):
        rv.LocationResolver(n03 / "junk.sqlite")


# 2. states -----------------------------------------------------------------------------------------------
def test_inside_seam_and_unassigned(both) -> None:
    loc = both.resolve(35.002, 139.006)
    assert loc.status == "inside" and [x["code"] for x in loc.municipalities] == ["13102"]
    assert loc.prefectures == ({"code": "13", "relation": "inside"},) and loc.complete
    assert loc.municipalities[0]["name"] == "乙区" and loc.source["files"][0]["reference_date"] == "2026-01-01"
    seam = both.resolve(35.002, 139.002)                 # between the two features of 13101: not a boundary
    assert seam.status == "inside" and [x["code"] for x in seam.municipalities] == ["13101"]
    un = both.resolve(35.006, 139.006)
    assert un.status == "inside" and un.municipalities[0]["unassigned"] is True and un.municipalities[0]["name"] is None


def test_municipality_boundary_is_not_a_prefecture_boundary(both) -> None:
    for d in (0.0, 5.0, -5.0):
        loc = both.resolve(35.002, 139.004 + m(d))
        assert loc.status == "near_boundary" and [x["code"] for x in loc.municipalities] == ["13101", "13102"]
        assert loc.prefectures == ({"code": "13", "relation": "inside"},)
    assert both.resolve(35.002, 139.004 + m(10.5)).status == "inside"


def test_prefecture_border_keeps_both_candidates(both) -> None:
    for d in (0.0, 5.0, -5.0, 9.9, -9.9):
        loc = both.resolve(35.002, 139.008 + m(d))
        assert loc.status == "near_boundary", d
        assert {p["code"] for p in loc.prefectures} == {"13", "14"}                         # never forced to one
        assert {p["relation"] for p in loc.prefectures} == {"boundary"}
        assert both.region_relation(loc, {"13", "14"}) == "inside"                          # the seam of the set
        assert both.region_relation(loc, {"13"}) == both.region_relation(loc, {"14"}) == "boundary"
        inside_13 = [x for x in loc.municipalities if x["prefecture_code"] == "13"][0]["contains_point"]
        assert inside_13 is (d < 0)                                                         # which side, kept apart
    far = both.resolve(35.002, 139.008 - m(10.5))
    assert far.status == "inside" and both.region_relation(far, {"14"}) is None


def test_hole_island_and_outside(both) -> None:
    hole = both.resolve(35.006, 139.002)
    assert hole.status == "outside_registered_area" and hole.prefectures == ()
    assert both.resolve(35.0205, 139.0205).municipalities[0]["code"] == "13103"
    sea = both.resolve(35.05, 139.05)
    assert sea.status == "outside_registered_area" and sea.coverage == "partial"           # never "sea"
    coast = both.resolve(35.008 + 5 / 111320.0, 139.010)                                     # 5 m off the outer edge
    assert coast.status == "near_boundary" and coast.prefectures == ({"code": "14", "relation": "boundary"},)


def test_unregistered_neighbour(n03) -> None:
    regions = regions_file(n03, ["13"], "r13.json")
    build_index(regions, n03 / "a13.sqlite")
    res = rv.LocationResolver(n03 / "a13.sqlite", regions_file=regions)
    inside_14 = res.resolve(35.002, 139.010)
    assert inside_14.status == "outside_registered_area"                                    # not "sea", not "outside"
    near = res.resolve(35.002, 139.008 + m(5))
    assert near.status == "near_boundary" and near.prefectures == ({"code": "13", "relation": "boundary"},)
    assert res.region_relation(near, {"13"}) == "boundary" and res.region_relation(near, {"14"}) is None
    res.close()


def test_national_registration(tmp_path) -> None:
    regs = []
    for k in range(1, 48):
        c = f"{k:02d}"
        write_n03(tmp_path / f"N03-20260101_{c}_GML.zip", c,
                  [feature(f"{c}201", poly(sq(130 + k * 0.1, 33.0, 130.05 + k * 0.1, 33.05)), f"県{c}", "市")])
        regs.append(c)
    regions = regions_file(tmp_path, regs)
    assert build_index(regions, tmp_path / "all.sqlite")["coverage"] == "national"
    res = rv.LocationResolver(tmp_path / "all.sqlite", regions_file=regions)
    assert res.resolve(33.02, 130.12).municipalities[0]["code"] == "01201"
    assert res.resolve(30.0, 130.0).status == "outside_admin_area"
    res.close()


def test_bad_input_failure_and_busy(both, n03, monkeypatch) -> None:
    for lat, lon in ((float("nan"), 139.0), (35.0, float("inf")), (91.0, 139.0), (35.0, 181.0), ("35", 139.0), (True, 139.0)):
        with pytest.raises(rv.ResolverInputError):
            both.resolve(lat, lon)
    real = both._rows
    monkeypatch.setattr(both, "_rows", lambda *a: (_ for _ in ()).throw(sqlite3.DatabaseError("disk image is malformed")))
    f = both.resolve(35.002, 139.006)
    assert f.status == "failed" and not f.complete and f.prefectures == () and f.municipalities == ()
    assert f.reason == "read_failed" and "malformed" not in json.dumps(f.view())
    with pytest.raises(ValueError):
        both.region_relation(f, {"13"})                                                      # never guessed
    monkeypatch.setattr(both, "_rows", real)
    real_geometry = both._geometry                                                         # the WKB read itself
    monkeypatch.setattr(both, "_geometry", lambda *a: (_ for _ in ()).throw(sqlite3.DatabaseError("disk")))
    assert both.resolve(35.002, 139.006).reason == "read_failed"
    monkeypatch.setattr(both, "_geometry", real_geometry)
    one = rv.LocationResolver(n03 / "admin.sqlite", connections=1, acquire_wait_s=0.01)
    held = one._pool.get()
    busy = one.resolve(35.002, 139.006)
    assert busy.status == "failed" and busy.reason == "busy"
    one._pool.put(held)
    assert one.resolve(35.002, 139.006).status == "inside"
    one.close()


# 3. equal to the in-memory decisions -----------------------------------------------------------------------
def grid_points():
    pts = [(139.0 + i * 0.00025, 35.0 + j * 0.00025) for i in range(-4, 54) for j in range(-4, 38)]
    for x in (139.002, 139.004, 139.008, 139.012):
        for d in (0.0, 5.0, -5.0, 9.9, -9.9, 10.1, -10.1):
            pts += [(x + m(d), 35.002), (x + m(d), 35.006)]
    pts += [(139.0205, 35.0205), (139.002, 35.006), (139.0015 + m(5), 35.006)]
    return pts


def test_equal_to_n03_municipalities_and_region(both, n03) -> None:
    files = [(p, n03 / f"N03-20260101_{p}_GML.zip") for p in ("13", "14")]
    ref = N03Municipalities(files)
    polys = {p: [g for _, g, _ in _read_file(f, p)[1]] for p, f in files}
    regions = {s: (FloodRegion([g for p in s for g in polys[p]]), TsunamiRegion([g for p in s for g in polys[p]]))
               for s in (("13",), ("14",), ("13", "14"))}
    seen = set()
    for x, y in grid_points():
        loc = both.resolve(y, x)
        state, value = ref.locate(y, x)
        if loc.status == "inside":
            got = ("inside", loc.municipalities[0]["code"])
        elif loc.status == "near_boundary":
            got = ("ambiguous", [x_["code"] for x_ in loc.municipalities])
        else:
            got = ("outside", None)
        assert got == (state, value), (x, y)
        seen.add(loc.status)
        pt = shapely.Point(x, y)
        for s, (fr, tr) in regions.items():
            assert both.region_relation(loc, set(s)) == fr.relation(pt, y) == tr.relation(pt, y), (s, x, y)
    assert seen == {"inside", "near_boundary", "outside_registered_area"}


def test_parallel_resolves_are_identical(both) -> None:
    pts = grid_points()
    first = [both.resolve(y, x).view() for x, y in pts]
    with cf.ThreadPoolExecutor(max_workers=32) as pool:
        again = list(pool.map(lambda p: both.resolve(p[1], p[0]).view(), pts))
    assert again == first


def test_only_the_candidates_are_read(both, monkeypatch) -> None:
    assert not any(isinstance(v, shapely.Geometry) for v in vars(both).values())          # nothing loaded at start
    read = []
    real = both._geometry
    monkeypatch.setattr(both, "_geometry", lambda *a: read.append(a[1]) or real(*a))
    both.resolve(35.002, 139.006)
    first = len(read)
    both.resolve(35.0205, 139.0205)
    assert (first, len(read) - first) == (1, 1)                                              # one area each, not all six


def test_resolver_depends_on_no_hazard_and_is_not_wired_in() -> None:
    code = ("import sys, hererisk.location.resolver, hererisk.location.admin_index; "
            "print(sorted(m for m in sys.modules if m.startswith(('hererisk.flood', 'hererisk.tsunami', "
            "'hererisk.common.polygon', 'hererisk.research'))))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         env={"PYTHONPATH": str(REPO / "src")})
    assert out.stdout.strip() == "[]"
    for path in (REPO / "src/hererisk").rglob("*.py"):
        if "research" in path.parts or path.name in ("resolver.py", "admin_index.py", "source_resolver.py",
                                                      "tsunami_provider.py", "server.py", "common_base.py",
                                                      "flood_provider.py", "address_n03.py") \
                or path.parts[-2:] in (("map", "cover.py"), ("map", "api.py")) \
                or path.parts[-2:] in (("tsunami", "verify.py"), ("flood", "verify.py")):  # CLIs can check the service providers
            continue                                       # Phase 4-N.3 Source Resolver, 4-N.5 tsunami provider, MAP-1B
        text = path.read_text(encoding="utf-8")
        assert "location.resolver" not in text and "admin_index" not in text, path       # no provider / API yet
    text = (REPO / "src/hererisk/location/resolver.py").read_text(encoding="utf-8")
    for banned in ("make_valid", "buffer(", "simplify(", "clip_by_rect("):
        assert banned not in text.split('"""')[-1], banned


def test_concurrent_decisions_are_bounded_by_the_slots(n03, monkeypatch) -> None:
    import threading
    import time as _time
    regions = regions_file(n03, ["13", "14"])
    build_index(regions, n03 / "admin.sqlite")
    res = rv.LocationResolver(n03 / "admin.sqlite", connections=3, acquire_wait_s=5.0)
    active, peak, lock = [0], [0], threading.Lock()
    real = res._resolve

    def counted(*a):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        try:
            _time.sleep(0.002)
            return real(*a)
        finally:
            with lock:
                active[0] -= 1
    monkeypatch.setattr(res, "_resolve", counted)
    with cf.ThreadPoolExecutor(max_workers=32) as pool:
        out = list(pool.map(lambda p: res.resolve(p[1], p[0]).status, grid_points()[:400]))
    assert peak[0] <= 3 and "failed" not in out                     # 32 callers, never more than 3 decisions at once
    loc = res.resolve(35.002, 139.008)
    held = [res._pool.get() for _ in range(3)]
    res._acquire_wait_s = 0.01
    with pytest.raises(rv.ResolverBusy):
        res.region_relation(loc, {"13", "14"})                       # busy is an error, never a guessed relation
    for c in held:
        res._pool.put(c)
    assert res.region_relation(loc, {"13", "14"}) == "inside"
    res.close()


# Phase 4-N.4.2 (V-N2-04): candidate limits, the reservation and the lifetime of the geometries -----------
def test_limits_defaults_equal_the_definitions() -> None:
    from hererisk.common.loader import resources
    s = resources.load(REPO)
    assert rv.ResolverLimits.from_settings(s) == rv.ResolverLimits()


def test_a_resolved_location_holds_no_geometry(both, n03) -> None:
    """The audit's case (V-N2-04): one connection, 20 results kept; nothing parsed outlives a decision."""
    one = rv.LocationResolver(n03 / "admin.sqlite", connections=1)
    held = [one.resolve(35.002 + i * 1e-5, 139.008) for i in range(20)]       # the 13 / 14 border
    assert all(h.status == "near_boundary" for h in held)
    assert not any(isinstance(v, shapely.Geometry) for h in held for n in h._near for v in vars(n).values())
    assert one._budget.used == 0 and one._pool.qsize() == 1
    assert [one.region_relation(h, {"13"}) for h in held] == ["boundary"] * 20
    assert [one.region_relation(h, {"13", "14"}) for h in held] == ["inside"] * 20
    assert one._budget.used == 0
    one.close()


def test_the_decision_reserves_before_reading_and_gives_back(both, monkeypatch) -> None:
    seen = []
    real = both._geometry

    def watch(conn, rid, w, n):
        seen.append(both._budget.used)
        return real(conn, rid, w, n)
    monkeypatch.setattr(both, "_geometry", watch)
    loc = both.resolve(35.002, 139.006)
    rel = both.region_relation(loc, {"13", "14"})
    n = loc._near
    rows = [(a.wkb_bytes, a.vertices) for a in n]
    assert rel == "inside" and seen and seen[0] == (both.limits.decision_fixed_bytes + both.limits.resident(rows)
                                                    + both.limits.read(rows))                          # the base
    assert all(v > 0 for v in seen) and both._budget.used == 0


def _border_rows(index):
    db = sqlite3.connect(index)
    rows = db.execute("SELECT length(wkb), vertices FROM areas WHERE municipality_code IN ('13102', '14101') "
                      "ORDER BY municipality_code").fetchall()
    db.close()
    return rows


@pytest.mark.parametrize("reason", ["too_many_candidates", "candidate_bytes_exceeded"])
def test_candidate_limits_are_failures_never_outside(both, n03, reason) -> None:
    import dataclasses
    rows = _border_rows(n03 / "admin.sqlite")                # the two areas at the 13 / 14 border
    lim = dict(max_candidates=1) if reason == "too_many_candidates" else \
        dict(max_candidate_wkb_bytes=rows[0][0] + rows[1][0] - 1)
    both.limits = dataclasses.replace(both.limits, **lim)    # (at start the largest area must fit the limit)
    f = both.resolve(35.002, 139.008)
    assert f.status == "failed" and f.reason == reason and not f.complete and f.municipalities == ()
    assert both.resolve(35.002, 139.006).status == "inside"  # one area: within the limits
    assert both._budget.used == 0


def test_a_point_larger_than_the_pool_is_a_failure_and_busy_reservations_wait(both, n03) -> None:
    import dataclasses
    from hererisk.common.memory import ByteBudget
    base = rv.ResolverLimits()
    rows = _border_rows(n03 / "admin.sqlite")
    one = max(base.need([r]) for r in rows)
    both._budget = ByteBudget(one)                           # room for one border area, not for both
    both._acquire_wait_s = 0.05
    assert both.resolve(35.002, 139.006).status == "inside"
    f = both.resolve(35.002, 139.008)
    assert f.status == "failed" and f.reason == "memory_limit"
    both._budget.reserve(one, 0.1)                           # the pool is in use: a bounded wait, then busy
    assert both.resolve(35.002, 139.006).reason == "busy"
    both._budget.release(one)
    worst = max(base.need([(w, n)]) for w, n in sqlite3.connect(n03 / "admin.sqlite").execute(
        "SELECT length(wkb), vertices FROM areas"))
    with pytest.raises(AdminIndexError):                     # an area that could never fit: no start
        rv.LocationResolver(n03 / "admin.sqlite", limits=dataclasses.replace(base, reserved_bytes=worst - 1))
    rv.LocationResolver(n03 / "admin.sqlite", limits=dataclasses.replace(base, reserved_bytes=worst)).close()


def test_region_relation_failures_are_explicit(both, monkeypatch) -> None:
    from hererisk.location.source_resolver import SourceEntry, SourceRegistry, SourceResolver
    loc = both.resolve(35.002, 139.006)
    sr = SourceResolver(SourceRegistry([SourceEntry("flood", "f-13", ("13",))]), both)
    monkeypatch.setattr(both, "_geometry", lambda *a: (_ for _ in ()).throw(sqlite3.DatabaseError("disk")))
    with pytest.raises(rv.ResolverFailed) as e:
        both.region_relation(loc, {"13"})
    assert e.value.reason == "read_failed"
    sel = sr.select("flood", loc)
    assert not sel.complete and sel.sources is None and sel.reason == "location_read_failed"

    def oom(*a):
        raise MemoryError
    monkeypatch.setattr(both, "_geometry", oom)
    assert both.resolve(35.002, 139.006).reason == "memory"
    assert sr.select("flood", loc).reason == "location_memory"
    assert both._budget.used == 0 and both._pool.qsize() == len(both._all)


def test_a_location_of_another_resolver_is_refused(both, n03) -> None:
    other = rv.LocationResolver(n03 / "admin.sqlite")
    loc = other.resolve(35.002, 139.006)
    with pytest.raises(ValueError):
        both.region_relation(loc, {"13"})                    # its ids belong to another index / instance
    other.close()


def test_one_union_per_distinct_area_set_and_never_two_alive(both, monkeypatch) -> None:
    """R1-H02 (lifetime only): a prefecture whose areas are one municipality's reuses that union's answer;
    each union is dropped before the next is built. The answers are unchanged (equality tests above)."""
    calls = []
    real = shapely.union_all
    monkeypatch.setattr(rv.shapely, "union_all", lambda gs, *a, **k: calls.append(len(gs)) or real(gs, *a, **k))
    loc = both.resolve(35.002, 139.002)                       # the 13101 seam: 2 features, 1 municipality, 1 prefecture
    assert loc.status == "inside" and calls == [2]
    calls.clear()
    loc = both.resolve(35.002, 139.008)                       # the 13 / 14 border: 2 municipalities, 2 prefectures
    assert loc.status == "near_boundary" and calls == []      # single areas: no union at all


# Phase 4-N.4.4 (R1-H02): the union's memory is bounded and reserved before the union runs ---------------
def _strips_index(tmp_path, n):
    st = .1 / n
    gs = [shapely.MultiPolygon([shapely.box(139 + i * st, 35, 139 + (i + .3) * st, 35.1) for i in range(n)]),
          shapely.MultiPolygon([shapely.box(139, 35 + i * st, 139.1, 35 + (i + .3) * st) for i in range(n)])]
    feats = [feature("13101", shapely.geometry.mapping(g), "テスト都", "甲区") for g in gs]
    write_n03(tmp_path / "N03-20260101_13_GML.zip", "13", feats)
    regions = regions_file(tmp_path, ["13"])
    build_index(regions, tmp_path / "admin.sqlite")
    return tmp_path / "admin.sqlite", (35 + st * 0.1, 139 + st * 0.1)       # a crossing of two strips


def _limits(mib, **kw):
    import dataclasses
    return dataclasses.replace(rv.ResolverLimits(), reserved_bytes=mib * (1 << 20), **kw)


def _count_unions(monkeypatch):
    calls = []
    real = shapely.union_all
    monkeypatch.setattr(rv.shapely, "union_all", lambda gs, *a, **k: calls.append(len(gs)) or real(gs, *a, **k))
    return calls


def test_the_audit_strips_are_refused_before_the_union(tmp_path, monkeypatch) -> None:
    """V-N2-R1 R1-H02: 200 x 200 strips (2 features, 2,000 coordinates; the union has 200,402 coordinates and
    39,601 holes) passed the old reservation of 4.5 MB and made 13.8 MB."""
    index, (lat, lon) = _strips_index(tmp_path, 200)
    calls = _count_unions(monkeypatch)
    for mib in (16, 40):
        res = rv.LocationResolver(index, limits=_limits(mib))
        f = res.resolve(lat, lon)
        assert f.status == "failed" and f.reason == "memory_limit" and not f.complete
        assert calls == [] and res._budget.used == 0 and res._budget.peak <= res._budget.total
        res.close()


def test_small_strips_reserve_their_bound_and_succeed(tmp_path, monkeypatch) -> None:
    from hererisk.location import union_complexity as uc
    index, (lat, lon) = _strips_index(tmp_path, 20)
    res = rv.LocationResolver(index, limits=_limits(40))
    calls, held = [], []
    real = shapely.union_all

    def watch(gs, *a, **k):
        held.append(res._budget.used)
        calls.append(len(gs))
        return real(gs, *a, **k)
    monkeypatch.setattr(rv.shapely, "union_all", watch)
    loc = res.resolve(lat, lon)
    gs = [shapely.from_wkb(w) for (w,) in sqlite3.connect(index).execute("SELECT wkb FROM areas")]
    need = res.limits.union(uc.pair_bound(gs, k_cap=10 ** 9, max_segments=10 ** 9, deadline=time.monotonic() + 9))
    assert loc.status == "inside" and calls == [2]
    assert held[0] >= need + res.limits.resident([(len(shapely.to_wkb(g)), int(shapely.get_num_coordinates(g))) for g in gs])
    assert res.region_relation(loc, {"13"}) == "inside" and res._budget.used == 0
    res.close()


def test_a_tiny_pool_refuses_and_the_union_never_runs(tmp_path, monkeypatch) -> None:
    index, (lat, lon) = _strips_index(tmp_path, 20)
    calls = _count_unions(monkeypatch)
    res = rv.LocationResolver(index, limits=_limits(16))
    import dataclasses
    res._budget = __import__("hererisk.common.memory", fromlist=["ByteBudget"]).ByteBudget(
        res.limits.resident([(w, n) for w, n in sqlite3.connect(index).execute("SELECT length(wkb), vertices FROM areas")])
        + (2 << 20))                                         # room for the areas and their read, not for the union
    f = res.resolve(lat, lon)
    assert f.reason == "memory_limit" and calls == [] and res._budget.used == 0
    res.close()


@pytest.mark.parametrize("where", ["check", "union"])
def test_a_memory_error_in_the_check_or_the_union_is_a_failure(tmp_path, monkeypatch, where) -> None:
    index, (lat, lon) = _strips_index(tmp_path, 20)
    res = rv.LocationResolver(index, limits=_limits(40))
    from hererisk.location import union_complexity as uc

    def oom(*a, **k):
        raise MemoryError
    monkeypatch.setattr(uc if where == "check" else rv.shapely, "pair_bound" if where == "check" else "union_all", oom)
    f = res.resolve(lat, lon)
    assert f.status == "failed" and f.reason == "memory" and res._budget.used == 0
    monkeypatch.undo()
    assert res.resolve(lat, lon).status == "inside" and res._budget.used == 0
    res.close()


def test_the_check_has_a_time_limit(tmp_path) -> None:
    index, (lat, lon) = _strips_index(tmp_path, 20)
    res = rv.LocationResolver(index, limits=_limits(40, check_timeout_s=-1.0))
    f = res.resolve(lat, lon)
    assert f.status == "failed" and f.reason == "complexity_timeout" and res._budget.used == 0
    res.close()


def test_complex_points_at_once_never_exceed_the_pool(tmp_path) -> None:
    index, (lat, lon) = _strips_index(tmp_path, 40)
    res = rv.LocationResolver(index, limits=_limits(40), connections=8, acquire_wait_s=0.2)
    out = []
    with cf.ThreadPoolExecutor(max_workers=16) as pool:
        out = list(pool.map(lambda i: res.resolve(lat + i * 1e-7, lon).view(), range(64)))
    statuses = {(o["status"], o.get("reason")) for o in out}
    assert statuses <= {("inside", None), ("failed", "busy")} and ("inside", None) in statuses
    assert res._budget.peak <= res._budget.total and res._budget.used == 0
    res.close()


def test_the_real_shaped_areas_still_resolve_with_16_mib(both) -> None:
    assert both.limits.reserved_bytes == 16 << 20
    assert both.resolve(35.002, 139.002).status == "inside"          # the 13101 seam: two areas merged
    assert both.resolve(35.002, 139.008).status == "near_boundary"
    assert both._budget.used == 0


def test_a_growing_reservation_never_waits_for_what_cannot_fit() -> None:
    from hererisk.common.memory import ByteBudget
    pool = ByteBudget(1000)
    a = rv._Hold(pool, 5.0)
    a.take(600)
    t0 = time.monotonic()
    with pytest.raises(rv.ResolverFailed) as e:
        a.take(500)                                          # 600 + 500 > 1000: never grantable -> at once
    assert e.value.reason == "memory_limit" and time.monotonic() - t0 < 0.5
    b = rv._Hold(pool, 0.05)
    with pytest.raises(rv.ResolverBusy):
        b.take(500)                                          # grantable later: a bounded wait, then busy
    a.close()
    b.take(500)
    b.close()
    assert pool.used == 0


# Phase 4-N.4.5 (V-N2-R2 R2-H01) ---------------------------------------------------------------------------
def _codex_index(tmp_path, n):
    """The V-N2-R2 public-path reproduction: cell keys that overflowed int64 (K -4 ... -592, nodes -470)."""
    from shapely.affinity import scale
    h = 2.0 ** -35
    g = shapely.MultiPolygon([shapely.box(i * 3, y, i * 3 + 1, y + 1) for i in range(n) for y in (0, 2 ** 33)]
                             + [shapely.box(2 ** 30 - 2, 0, 2 ** 30 - 1, 1)])
    gs = [scale(z, xfact=h, yfact=h, origin=(0, 0)) for z in (g, shapely.box(.2, .2, .8, .8))]
    feats = [feature("13101", shapely.geometry.mapping(z), "テスト都", "甲区") for z in gs]
    write_n03(tmp_path / "N03-20260101_13_GML.zip", "13", feats)
    build_index(regions_file(tmp_path, ["13"]), tmp_path / "admin.sqlite")
    return tmp_path / "admin.sqlite", gs, (.5 * h, .5 * h)


@pytest.mark.parametrize("n", [1, 2, 4, 50])
def test_r2_the_union_runs_only_with_a_true_upper_bound(tmp_path, monkeypatch, n) -> None:
    from hererisk.location import union_complexity as uc
    index, gs, (lat, lon) = _codex_index(tmp_path, n)
    out_nodes = int(shapely.get_num_coordinates(shapely.union_all(gs)))
    res = rv.LocationResolver(index, limits=_limits(40), connections=1)
    seen, real_bound, real_union = [], uc.pair_bound, shapely.union_all

    def watch_bound(*a, **k):
        b = real_bound(*a, **k)
        seen.append(b)
        return b

    def watch_union(g, *a, **k):
        seen.append(("union", res._budget.used))
        return real_union(g, *a, **k)
    monkeypatch.setattr(uc, "pair_bound", watch_bound)
    monkeypatch.setattr(rv.shapely, "union_all", watch_union)
    loc = res.resolve(lat, lon)
    bounds = [b for b in seen if isinstance(b, uc.Bound)]
    assert bounds and all(b.pairs >= 0 and b.nodes >= out_nodes for b in bounds)
    unions = [u for u in seen if isinstance(u, tuple)]
    assert loc.status == "near_boundary" and unions
    assert all(u[1] >= res.limits.union(bounds[-1]) for u in unions)
    assert res._budget.used == 0 and res._pool.qsize() == 1
    res.close()


def test_r2_an_impossible_bound_is_refused_before_the_union(tmp_path, monkeypatch) -> None:
    from hererisk.location import union_complexity as uc
    index, gs, (lat, lon) = _codex_index(tmp_path, 4)
    res = rv.LocationResolver(index, limits=_limits(40), connections=1)
    calls = _count_unions(monkeypatch)
    monkeypatch.setattr(uc, "pair_bound", lambda gs, **k: uc.Bound(20, 16, 4, -40, 0, 1.0, 28))
    f = res.resolve(lat, lon)
    assert f.status == "failed" and f.reason == "complexity_invalid" and calls == []
    assert res._budget.used == 0 and res._pool.qsize() == 1
    monkeypatch.setattr(uc, "pair_bound", lambda gs, **k: (_ for _ in ()).throw(uc.ComplexityError("not_representable")))
    f = res.resolve(lat, lon)
    assert f.status == "failed" and f.reason == "not_representable" and calls == [] and res._budget.used == 0
    res.close()


# Phase 4-N.4.5 (V-N2-R2 R2-M01): the comparison harness never exits 0 with an unexpected failure ------------
def _compare(n03, monkeypatch, tmp_path, *, region=None, resolve=None, allow=False):
    from hererisk.research import resolver_compare as rc
    regions = regions_file(n03, ["13", "14"])
    build_index(regions, n03 / "admin.sqlite")
    if region:
        real = rv.LocationResolver.region_relation
        state = {"n": 0}

        def flaky(self, loc, s):
            state["n"] += 1
            if state["n"] == 3:                        # one failure among many successes
                raise rv.ResolverFailed(region)
            return real(self, loc, s)
        monkeypatch.setattr(rv.LocationResolver, "region_relation", flaky)
    if resolve:
        real_r = rv.LocationResolver.resolve
        st = {"n": 0}

        def flaky_r(self, lat, lon):
            st["n"] += 1
            loc = real_r(self, lat, lon)
            return self._failed(lat, lon, loc.tolerance_deg, resolve) if st["n"] == 2 else loc
        monkeypatch.setattr(rv.LocationResolver, "resolve", flaky_r)
    out = rc.run(regions, n03 / "admin.sqlite", None, None, 20, [], allow_resource_refusals=allow)
    rd = tmp_path / "reports"
    code = rc.finish(out, rd)
    lines = [json.loads(x) for d in rd.iterdir() for x in (d / "failures.jsonl").read_text("utf-8").splitlines()]
    return code, out, lines


@pytest.mark.parametrize("reason", ["complexity_timeout", "memory", "read_failed", "busy", "memory_limit"])
def test_r2_one_region_failure_exits_non_zero(n03, monkeypatch, tmp_path, reason) -> None:
    code, out, lines = _compare(n03, monkeypatch, tmp_path, region=reason)
    assert code == 1 and out["region_failures_total"] == 1 and out["failure_reasons"]["region"] == {reason: 1}
    assert len(lines) == 1 and lines[0]["stage"] == "region" and lines[0]["reason"] == reason
    assert {"lon", "lat", "set"} <= set(lines[0]) and lines[0]["set"]
    assert out["unexpected_failures"] == lines


def test_r2_resource_refusals_pass_only_when_allowed(n03, monkeypatch, tmp_path) -> None:
    code, out, _ = _compare(n03, monkeypatch, tmp_path, region="memory_limit", allow=True)
    assert code == 0 and out["region_failures_total"] == 1 and out["unexpected_failures"] == []
    code, out, _ = _compare(n03, monkeypatch, tmp_path / "b", region="complexity_timeout", allow=True)
    assert code == 1 and "REGION_FAILED_UNEXPECTED" in out["failed"]


def test_r2_a_resolve_failure_is_counted_apart(n03, monkeypatch, tmp_path) -> None:
    code, out, lines = _compare(n03, monkeypatch, tmp_path, resolve="read_failed", allow=True)
    assert code == 1 and out["failure_reasons"]["resolve"] == {"read_failed": 1}
    assert out["failure_reasons"]["region"] == {} and lines[0]["stage"] == "resolve"


def test_r2_a_clean_comparison_exits_zero(n03, monkeypatch, tmp_path) -> None:
    code, out, lines = _compare(n03, monkeypatch, tmp_path)
    assert code == 0 and out["failed"] == [] and lines == [] and out["acceptance"]["failures_allowed"] == []
