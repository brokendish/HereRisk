"""Phase MAP-1B: the map's common polygon fetch (``Session.scan``, ``common.polygon.display``, ``hererisk.map``) on
synthetic data. Real data: docs/architecture/map-polygon-display-design-v0.1.md chapter 12 (local only)."""

from __future__ import annotations

import ast
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path

import pytest

shapely = pytest.importorskip("shapely")

from hererisk.common.loader import resources                                          # noqa: E402
from hererisk.common.loader.control import IndexUnavailable, LoaderBusy, LoaderError, LoaderLimit   # noqa: E402
from hererisk.common.loader.loader import RegionalIndexLoader                         # noqa: E402
from hererisk.common.polygon import display                                           # noqa: E402
from hererisk.map import api as map_api, server as map_server                         # noqa: E402
from hererisk.map.api import MapApi, MapLimits                                        # noqa: E402
from hererisk.map.engine import fetch, map_view                                       # noqa: E402
from test_flood_provider import (A_FEATURES, B_FEATURES, _REAL_CONNECT, data, service_files, two_sources)   # noqa: E402,F401
from test_regional_index_loader import SHAPES, U, X0, Y0, comps, make_index, settings   # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "env" / "samples" / "map-resources.local-verification.json"


# --- the Loader's scan -------------------------------------------------------------------------------------
def scan(loader, ref, bbox, columns=("label",), **kw):
    kw.setdefault("max_components", 1000)
    with loader.session([ref]) as s:
        return [(i.feature_ref, i.validity, i.geometry.wkb, i.attributes) for b in s.scan(ref.source_id, bbox, columns, **kw)
                for i in b]


def test_scan_equals_an_exhaustive_box_test(tmp_path) -> None:
    shapes = comps(SHAPES, "a")
    ref = make_index(tmp_path, "src-a", "g1", shapes)
    loader = RegionalIndexLoader(settings())
    boxes = [(X0 + i * U / 2, Y0 + j * U / 2, X0 + (i + w) * U / 2, Y0 + (j + w) * U / 2)
             for i in range(-3, 32, 3) for j in range(-3, 32, 3) for w in (0, 1, 7)]
    boxes += [(g.bounds[2], g.bounds[3], g.bounds[2] + U, g.bounds[3] + U) for _, g, _, _ in shapes]      # a corner only
    for q in boxes:
        want = [(r, v, g.wkb, {"label": f"x:{r}"}) for r, g, v, _ in sorted(shapes, key=lambda c: c[0])
                if g.bounds[0] <= q[2] and g.bounds[2] >= q[0] and g.bounds[1] <= q[3] and g.bounds[3] >= q[1]]
        assert scan(loader, ref, q) == want == scan(loader, ref, q, batch_wkb_bytes=1)
    assert loader.budget.used == 0 and len(loader.cache) == 0
    loader.close()


def test_scan_limits_and_failures_give_everything_back(tmp_path) -> None:
    ref = make_index(tmp_path, "src-a", "g1", comps(SHAPES, "a"))
    everywhere = (X0 - 1, Y0 - 1, X0 + 1, Y0 + 1)
    loader = RegionalIndexLoader(settings())
    with pytest.raises(LoaderLimit, match="too_many_components"):
        scan(loader, ref, everywhere, max_components=len(SHAPES) - 1)
    assert len(scan(loader, ref, everywhere, max_components=len(SHAPES))) == len(SHAPES)
    with pytest.raises(LoaderError, match="attribute_column_missing"):
        scan(loader, ref, everywhere, columns=("label", "nope"))
    for bad in ((1, 2, 0, 3), (0, 0, float("nan"), 1), (0, 0, 1)):
        with pytest.raises(ValueError):
            scan(loader, ref, bad)
    with loader.session([ref]) as s:                       # abandoned after one batch
        it = s.scan("src-a", everywhere, max_components=100, batch_wkb_bytes=1)
        next(it)
        assert loader.budget.used > 0
    assert loader.budget.used == 0
    hold = loader.budget.total                             # the pool is taken: a bounded wait, then busy
    loader.budget.reserve(hold, 0)
    with pytest.raises(LoaderBusy, match="transient_budget_busy"):
        scan(loader, ref, everywhere)
    loader.budget.release(hold)
    it_s = loader.session([ref], deadline=time.monotonic() + 0.05)
    with pytest.raises(LoaderBusy):
        with it_s as s:
            for _ in s.scan("src-a", everywhere, max_components=100, batch_wkb_bytes=1):
                time.sleep(0.06)
    assert loader.budget.used == 0 and loader.search_slots.in_use == 0 and loader.pool.total <= 1
    loader.close()


# --- display geometry -----------------------------------------------------------------------------------------
VIEW = display.View((0.0, 0.0, 10.0, 10.0), 0.05, 6)


def test_areas_are_cut_simplified_valid_and_keep_holes() -> None:
    wavy = [(x / 10, 5 + (0.01 if x % 2 else 0)) for x in range(-50, 151)]
    big = shapely.Polygon([(-5, -5), (15, -5), *reversed(wavy)], [[(2, 2), (2.02, 2), (2.02, 2.02), (2, 2.02)]])
    u_shape = shapely.Polygon([(-2, 1), (3, 1), (3, 2), (-1, 2), (-1, 8), (3, 8), (3, 9), (-2, 9)])     # cut into two
    tiny = shapely.box(7, 7, 7.0001, 7.0001)
    touching = shapely.box(10, 2, 12, 4)
    inside_out = shapely.box(-5, -5, 20, 20)                                                             # holds the view
    before = [g.wkb for g in (big, u_shape, tiny, touching, inside_out)]
    a, b, c, d, e = display.shapes([big, u_shape, tiny, touching, inside_out], [True] * 5, VIEW)
    assert [g.wkb for g in (big, u_shape, tiny, touching, inside_out)] == before                         # inputs untouched
    assert a.geometry.geom_type == "Polygon" and len(a.geometry.interiors) == 1                          # a 0.4-tolerance hole stays
    assert shapely.get_num_coordinates(a.geometry) < a.vertices_clipped
    assert b.geometry.geom_type == "MultiPolygon" and len(b.geometry.geoms) == 2
    assert c.kind == display.AREA and c.geometry.area > 0                                                # far below the tolerance: kept
    assert d is None                                                                                     # only an edge touches
    assert e.geometry.equals(shapely.box(*VIEW.box))
    for s in (a, b, c, e):
        assert s.geometry.is_valid and shapely.box(*VIEW.box).buffer(1e-6).contains(s.geometry)


def test_rounding_that_breaks_a_polygon_is_not_used() -> None:
    sliver = shapely.box(1.00000001, 1, 1.00000002, 2)
    [s] = display.shapes([sliver], [True], replace(VIEW, tolerance=1e-12))
    assert s.steps != display.FULL and s.geometry.is_valid and s.geometry.area > 0


def test_an_invalid_component_is_lines_or_hidden_never_an_area_never_lost() -> None:
    bowtie = shapely.Polygon([(2, 2), (8, 8), (8, 2), (2, 8)])
    around = shapely.Polygon([(-9, -9), (30, 30), (30, -9), (-9, 30)])          # its box holds the view; lines cross it
    far = shapely.Polygon([(-50, -50), (50, 50), (60, -50), (-50, 49)])
    ring_only = shapely.Polygon([(-5, -5), (20, -5), (20, 20), (-5, 20)])       # no line in the view
    a, b, c, d = display.shapes([bowtie, around, far, ring_only], [False] * 4, VIEW)
    for s in (a, b, c):
        assert s.kind == display.OUTLINE and s.geometry.geom_type in ("LineString", "MultiLineString")
    assert a.geometry.length == pytest.approx(shapely.boundary(bowtie).length, rel=1e-6)
    assert (d.kind, d.geometry) == (display.HIDDEN, None)


# --- the engine, hazard-neutral --------------------------------------------------------------------------------
def test_the_common_packages_name_no_hazard() -> None:
    src = REPO / "src" / "hererisk"
    files = [*(src / "common").rglob("*.py"), src / "map" / "engine.py", src / "map" / "cover.py"]
    for f in files:
        names = [n.module or "" for n in ast.walk(ast.parse(f.read_text())) if isinstance(n, ast.ImportFrom)]
        names += [a.name for n in ast.walk(ast.parse(f.read_text())) if isinstance(n, ast.Import) for a in n.names]
        assert not [n for n in names if n.startswith(("hererisk.flood", "hererisk.tsunami"))], f
    for word in ("flood", "tsunami", "A31a", "A40", "depth"):
        assert word not in (src / "map" / "engine.py").read_text()
        assert word not in (src / "common" / "polygon" / "display.py").read_text()


def test_the_engine_serves_a_tsunami_index_unchanged(tmp_path) -> None:
    """Another hazard, format and attributes: only the caller's column names differ."""
    from hererisk.common.loader.layout import IndexRef
    from hererisk.tsunami import index_v2
    from test_tsunami_provider import FEATURES, regions_file, t_source, write_a40
    (tmp_path / "a40").mkdir()
    write_a40(tmp_path / "a40" / "A40-23_13_GML.zip")
    [r] = index_v2.build(regions_file(tmp_path, [t_source()]), tmp_path / "v2")
    ref = IndexRef(r["source_id"], r["generation"], Path(r["path"]), r["sha256"], r["index_format"])
    loader = RegionalIndexLoader(settings())
    got = fetch(loader, ref, map_view((138.9, 34.9, 139.2, 35.2), 14), ("depth_label", "feature_index"),
                lambda z: json.dumps([z.kind, z.attributes, json.loads(z.geometry_json)]).encode(),
                max_components=1000, max_bytes=1 << 20, deadline=time.monotonic() + 5)
    rows = [json.loads(b) for b in got.features]
    assert {r[1]["feature_index"] for r in rows} == set(range(len(FEATURES)))
    assert {r[1]["depth_label"] for r in rows} <= {f[1] for f in FEATURES}
    assert got.counts["areas"] and got.counts["areas"] + got.counts["pending"] == len(rows) == r["components"]
    loader.close()


# --- the API -----------------------------------------------------------------------------------------------------
@pytest.fixture
def served(data, tmp_path):                                                                               # noqa: F811
    regions = two_sources(data)
    refs, admin = service_files(regions, tmp_path / "svc")
    servers = []

    def start(**kw):
        s = map_server.build_server("127.0.0.1", 0, regions=regions, admin_index=admin, flood_index_refs=refs,
                                    resources_env=SAMPLE, **kw)
        servers.append(s)
        return s
    start.refs, start.regions, start.admin = refs, regions, admin
    yield start
    for s in servers:
        s.server_close()


def ask(api, bbox, dataset="src-a", zoom=14):
    r = api.handle("GET", map_api.PATH, f"dataset={dataset}&bbox={','.join(map(str, bbox))}&zoom={zoom}")
    return r.status, r.json()


ALL = (139.0, 35.0, 139.01, 35.01)


def test_answer_holds_zones_source_attributes_and_provenance(served) -> None:
    api = served().map_api
    status, doc = ask(api, ALL)
    assert status == 200 and doc["type"] == "FeatureCollection" and doc["status"] == "available"
    assert doc["dataset"]["dataset_id"] == "src-a" and doc["dataset"]["generation"] and doc["dataset"]["attribution"]["text"]
    assert doc["dataset"]["publish_state"] == "local_verification_only"
    assert [c["code"] for c in doc["dataset"]["classification"]["classes"]] == list("123456")
    assert doc["coverage"]["view"] == "inside" and doc["view"] == {"bbox": list(ALL), "zoom": 14}
    # source order is not the answer's order: compare as sets of (attributes, state)
    got = sorted((json.dumps(f["properties"]["source_attributes"], sort_keys=True), f["properties"]["geometry_state"])
                 for f in doc["features"])
    props = [json.dumps(f["properties"], sort_keys=True) for f in A_FEATURES]
    assert got == sorted([(props[0], "valid"), (props[1], "valid"), (props[1], "invalid_geometry"),
                          (props[2], "feature_invalid_component"), (props[2], "feature_invalid_component")])
    assert doc["counts"] == {"features": 5, "areas": 2, "pending": 3, "pending_without_outline": 0}
    ids = [f["id"] for f in doc["features"]]
    assert ids == sorted(ids) and len(set(ids)) == 5
    for f in doc["features"]:
        g = shapely.geometry.shape(f["geometry"])
        assert g.is_valid and (f["properties"]["display"] == "area") == (g.geom_type in ("Polygon", "MultiPolygon"))
        assert f["properties"]["feature_id"] == f["id"] and f["properties"]["dataset_id"] == "src-a"
    hole = next(f for f in doc["features"] if f["properties"]["source_attributes"]["A31a_205"] == 2)
    assert len(hole["geometry"]["coordinates"]) == 2
    text = json.dumps(doc)
    assert "zip" not in text.lower() and "sha256" not in text and ".sqlite" not in text
    _, other = ask(api, ALL, "src-b")                                       # its own data set, never mixed
    assert {f["properties"]["source_id"] for f in other["features"]} == {"src-b"}
    assert [f["properties"]["source_attributes"] for f in other["features"]] == [B_FEATURES[0]["properties"]]


def test_states_never_say_no_zone_where_it_is_not_known(served) -> None:
    api = served().map_api
    status, doc = ask(api, (139.0085, 35.001, 139.0095, 35.002), zoom=16)
    assert (status, doc["status"], doc["features"], doc["coverage"]["view"]) == (200, "empty", [], "inside")
    _, doc = ask(api, (139.0075, 35.0062, 139.0076, 35.0063), zoom=18)      # inside the bow-tie's box, no line of it
    assert doc["status"] == "unknown" and doc["reasons"] == ["pending_geometry"]
    assert doc["counts"] == {"features": 1, "areas": 0, "pending": 1, "pending_without_outline": 1}
    assert doc["features"][0]["geometry"] is None and doc["features"][0]["properties"]["source_attributes"]
    _, doc = ask(api, (139.0085, 35.001, 139.0115, 35.002), zoom=16)        # over the prefecture border
    assert doc["status"] == "unknown" and doc["reasons"] == ["view_extends_beyond_service_region"]
    assert doc["coverage"]["view"] == "partial" and doc["coverage"]["other_prefectures_in_view"] == ["14"]
    _, doc = ask(api, (139.0085, 34.999, 139.0095, 35.002), zoom=16)        # over the outer edge (the sea or unknown)
    assert doc["status"] == "unknown" and doc["coverage"]["other_prefectures_in_view"] == []
    for far in ((139.015, 35.001, 139.016, 35.002), (135.0, 34.0, 135.001, 34.001)):
        status, doc = ask(api, far, zoom=16)
        assert (status, doc["status"], doc["features"]) == (200, "not_prepared", None) and "type" not in doc


@pytest.mark.parametrize("query", [
    "", "dataset=src-a&bbox=139,35,139.01,35.01", "dataset=src-a&bbox=139,35,139.01,35.01&zoom=14&zoom=15",
    "dataset=src-a&bbox=139,35,139.01,35.01&zoom=14&x=1", "dataset=src-a&bbox=139,35,139.01&zoom=14",
    "dataset=src-a&bbox=139.01,35,139,35.01&zoom=14", "dataset=src-a&bbox=139,35,139,35.01&zoom=14",
    "dataset=src-a&bbox=139,35,139.01,95&zoom=14", "dataset=src-a&bbox=nan,35,139.01,35.01&zoom=14",
    "dataset=src-a&bbox=139,35,1e3,35.01&zoom=14", "dataset=src-a&bbox=139,35,139.01,35.01&zoom=14.5",
    "dataset=src-a&bbox=139,35,139.01,35.01&zoom=19", "dataset=../a&bbox=139,35,139.01,35.01&zoom=14",
    "dataset=src-a&bbox=139,35,139.01,35.01&zoom=14" + "0" * 300])
def test_bad_queries_are_refused(query) -> None:
    r = MapApi(None, []).handle("GET", map_api.PATH, query)
    assert r.status == 422 and r.json()["error"]["code"] == "invalid_input"


def test_errors_are_not_feature_collections(served, monkeypatch) -> None:
    server = served()
    api = server.map_api

    def code(bbox=ALL, dataset="src-a", zoom=14, a=api):
        status, doc = ask(a, bbox, dataset, zoom)
        assert "features" not in doc and "type" not in doc
        return status, doc["error"]["code"]
    assert code(zoom=13) == (422, "view_too_large")
    assert code((139.0, 35.0, 139.2, 35.01)) == (422, "view_too_large")           # > 2048 px wide at zoom 14
    assert code(dataset="src-x") == (404, "dataset_not_found")
    assert api.handle("POST", map_api.PATH, "").status == 405
    assert api.handle("GET", "/api/v1/location", "lat=35&lon=139").status == 404
    few = MapApi(server.common_base, api._datasets.values(), MapLimits(max_components=4))
    assert code(a=few) == (422, "limit_exceeded")
    full = len(api.handle("GET", map_api.PATH, "dataset=src-a&bbox=139.0,35.0,139.01,35.01&zoom=14").body)
    for n, want in ((full, 200), (full - 1, 422), (2000, 422)):
        assert ask(MapApi(server.common_base, api._datasets.values(), MapLimits(max_response_bytes=n)), ALL)[0] == want
    budget = server.common_base.loader.budget
    budget.reserve(budget.total, 0)
    assert code() == (503, "busy")
    budget.release(budget.total)
    for exc, want in ((LoaderError("read_failed"), (500, "read_failed")), (RuntimeError("/secret"), (500, "read_failed")),
                      (IndexUnavailable("x"), (503, "dataset_unavailable"))):
        with monkeypatch.context() as m:
            m.setattr(map_api, "fetch", lambda *a, e=exc, **k: (_ for _ in ()).throw(e))
            assert code() == want
    assert ask(api, ALL)[0] == 200 and budget.used == 0


def test_a_broken_index_is_unavailable_and_the_other_still_answers(served) -> None:
    refs = json.loads(served.refs.read_text())
    bad = next(r for r in refs["indexes"] if r["source_id"] == "src-b")
    path = served.refs.parent / bad["path"]
    path.chmod(0o644)
    raw = bytearray(path.read_bytes())
    raw[-1] ^= 1
    path.write_bytes(raw)
    logs = []
    api = served(log=logs.append).map_api
    assert ask(api, ALL, "src-b")[1]["error"]["code"] == "dataset_unavailable"
    assert ask(api, ALL)[0] == 200 and any("src-b: unavailable" in m for m in logs)
    _, doc = listed(api, ALL)
    assert [(i["dataset"]["dataset_id"], i["usability"]) for i in doc["datasets"]] == [
        ("src-a", {"state": "usable"}), ("src-b", {"state": "unavailable", "reason": "index_check_failed"})]
    refs["indexes"] = [bad]                                 # now neither is usable: served all the same, and told
    served.refs.write_text(json.dumps(refs))
    logs.clear()
    api = served(log=logs.append).map_api
    status, doc = listed(api, ALL)
    assert status == 200 and [i["usability"] for i in doc["datasets"]] == [
        {"state": "unavailable", "reason": "index_not_registered"}, {"state": "unavailable", "reason": "index_check_failed"}]
    assert all("generation" not in i["dataset"] and "classification" not in i["dataset"] for i in doc["datasets"])
    assert doc["region"]["prefectures"][0]["registration"] == "registered"             # not "nothing registered"
    assert "sha256" not in json.dumps(doc) and ".sqlite" not in json.dumps(doc) and any("no data set is usable" in m for m in logs)
    assert {ask(api, ALL, d)[1]["error"]["code"] for d in ("src-a", "src-b")} == {"dataset_unavailable"}
    served.refs.unlink()                                    # even the reference file is gone
    _, doc = listed(served().map_api, ALL)
    assert [i["usability"]["reason"] for i in doc["datasets"]] == ["index_check_failed"] * 2


# --- the list of data sets (Phase MAP-1D) --------------------------------------------------------------------------
def listed(api, bbox, hazard="flood"):
    r = api.handle("GET", map_api.DATASETS_PATH, f"hazard={hazard}&bbox={','.join(map(str, bbox))}")
    return r.status, r.json()


def test_the_list_keeps_registered_usable_and_covered_apart(served) -> None:
    api = served().map_api
    r = api.handle("GET", map_api.DATASETS_PATH, "hazard=flood&bbox=139.001,35.001,139.009,35.009")
    doc = r.json()
    assert r.status == 200 and r.headers["Cache-Control"] == "no-store" and "status" not in doc and "features" not in doc
    assert [i["dataset"]["dataset_id"] for i in doc["datasets"]] == ["src-a", "src-b"]                # both, as registered
    for i in doc["datasets"]:
        assert i["dataset"] == ask(api, ALL, i["dataset"]["dataset_id"])[1]["dataset"]                # the same object
        assert i["usability"] == {"state": "usable"} and i["dataset"]["publish_state"] == "local_verification_only"
        assert i["coverage"] == {"view": "inside", "service_prefectures": ["13"],
                                 "index_scope": i["coverage"]["index_scope"], "assessed_extent": "unknown"}
    assert doc["region"] == {"admin_coverage": "partial", "unidentified_area": False, "prefectures": [
        {"prefecture_code": "13", "prefecture_name": "テスト都", "registration": "registered"}]}
    _, doc = listed(api, (139.005, 35.001, 139.015, 35.002))                                          # over the border
    assert [p["registration"] for p in doc["region"]["prefectures"]] == ["registered", "none_registered"]
    assert [i["coverage"]["view"] for i in doc["datasets"]] == ["partial", "partial"]
    _, doc = listed(api, (139.015, 35.001, 139.016, 35.002))                                          # only the other one
    assert doc["datasets"] == [] and [p["prefecture_code"] for p in doc["region"]["prefectures"]] == ["14"]
    assert doc["region"]["unidentified_area"] is False
    _, doc = listed(api, (139.005, 34.999, 139.006, 35.002))                                          # over the outer edge
    assert doc["region"]["unidentified_area"] is True and len(doc["datasets"]) == 2
    _, doc = listed(api, (135.0, 34.0, 135.001, 34.001))                                              # nowhere known
    assert (doc["datasets"], doc["region"]["prefectures"], doc["region"]["unidentified_area"]) == ([], [], True)
    status, doc = listed(api, ALL, "tsunami")                                                         # known, none registered
    assert (status, doc["datasets"], doc["region"]["prefectures"][0]["registration"]) == (200, [], "none_registered")


def test_the_list_takes_any_hazard_and_several_prefectures(served) -> None:
    """Only the registration grows: two more data sets, one of another hazard, one of two prefectures."""
    server = served()
    flood = list(server.map_api._datasets.values())
    wide = replace(flood[0], dataset_id="src-wide", prefectures=("13", "14"), public={**flood[0].public, "dataset_id": "src-wide"})
    wave = replace(flood[0], dataset_id="src-wave", prefectures=("14",), public={**flood[0].public, "dataset_id": "src-wave", "hazard": "tsunami"})
    api = MapApi(server.common_base, [*flood, wide, wave])
    border = (139.005, 35.001, 139.015, 35.002)
    views = lambda h, b=border: [(i["dataset"]["dataset_id"], i["coverage"]["view"]) for i in listed(api, b, h)[1]["datasets"]]   # noqa: E731
    assert views("flood") == [("src-a", "partial"), ("src-b", "partial"), ("src-wide", "inside")]
    assert views("tsunami") == [("src-wave", "partial")]
    assert views("flood", (139.015, 35.001, 139.016, 35.002)) == [("src-wide", "inside")]
    with pytest.raises(ValueError, match="same id"):
        MapApi(server.common_base, [*flood, flood[0]])


def test_one_reading_of_the_region_says_what_cover_says(served) -> None:
    from hererisk.map import cover
    resolver = served().common_base.resolver
    xs = [138.998, 139.0, 139.004, 139.00999, 139.01, 139.0101, 139.02, 139.03, 139.031]
    ys = [34.998, 35.0, 35.005, 35.01, 35.0101]
    states = set()
    for box in [(a, c, b, d) for a in xs for b in xs if a < b for c in ys for d in ys if c < d]:
        found = cover.region(resolver, box, time.monotonic() + 5)
        for mine in (("13",), ("14",), ("13", "14"), ("47",)):
            want = cover.cover(resolver, box, mine)
            assert cover.relation(found, mine) == want.state, (box, mine)
            states.add(want.state)
    assert states == {"inside", "partial", "outside"}


@pytest.mark.parametrize("query", [
    "", "hazard=flood", "bbox=139,35,139.01,35.01", "hazard=flood&hazard=tsunami&bbox=139,35,139.01,35.01",
    "hazard=flood,tsunami&bbox=139,35,139.01,35.01", "hazard=fire&bbox=139,35,139.01,35.01", "hazard=&bbox=139,35,139.01,35.01",
    "hazard=flood&bbox=139,35,139.01,35.01&zoom=14", "hazard=flood&bbox=139.01,35,139,35.01", "hazard=flood&bbox=139,35,139.01",
    "hazard=flood&bbox=139,35,inf,35.01", "hazard=flood&bbox=139,35,139.01,35.01" + "0" * 300])
def test_bad_list_queries_are_refused(query) -> None:
    r = MapApi(None, []).handle("GET", map_api.DATASETS_PATH, query)
    assert (r.status, r.json()["error"]["code"], r.json()["schema_version"]) == (422, "invalid_input", "map-datasets-v0.1")


def test_a_region_that_cannot_be_decided_is_an_error_not_an_empty_list(served, monkeypatch) -> None:
    from hererisk.location.resolver import ResolverBusy, ResolverFailed
    from hererisk.map import cover
    server = served()
    api = server.map_api
    with monkeypatch.context() as m:
        m.setattr(cover, "MAX_AREAS", 0)
        assert [listed(api, ALL)[0], listed(api, ALL)[1]["error"]["code"]] == [503, "region_undetermined"]
    late = MapApi(server.common_base, api._datasets.values(), MapLimits(deadline_s=-1))
    assert listed(late, ALL)[1]["error"]["code"] == "busy"
    for exc, want in ((ResolverBusy(), (503, "busy")), (ResolverFailed("read_failed"), (503, "region_undetermined")),
                      (RuntimeError("/secret"), (500, "read_failed"))):
        with monkeypatch.context() as m:
            m.setattr(cover, "region", lambda *a, e=exc: (_ for _ in ()).throw(e))
            status, doc = listed(api, ALL)
            assert (status, doc["error"]["code"]) == want and "datasets" not in doc and "secret" not in json.dumps(doc)
    assert listed(api, (139.0, 35.0, 139.17, 35.01))[0] == 200                  # what zoom 14 allows, and not more
    assert listed(api, (139.0, 35.0, 139.2, 35.01))[1]["error"] == {**listed(api, (139.0, 35.0, 139.2, 35.01))[1]["error"],
                                                                     "code": "view_too_large", "hint": "zoom_in"}
    r = api.handle("POST", map_api.DATASETS_PATH, "")
    assert (r.status, r.json()["schema_version"]) == (405, "map-datasets-v0.1")


def test_the_list_opens_no_hazard_index(served, monkeypatch) -> None:
    server = served()
    monkeypatch.setattr(server.common_base, "loader", None)
    assert listed(server.map_api, ALL)[0] == 200


def test_http_concurrency_is_bounded_and_answers_are_equal(served, monkeypatch) -> None:
    def local_only(address, *a, **k):
        assert address[0] == "127.0.0.1"
        sock = socket.socket()
        sock.settimeout(10)
        _REAL_CONNECT(sock, address)
        return sock
    monkeypatch.setattr(socket, "create_connection", local_only)
    server = served()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}{map_api.PATH}?dataset=src-a&bbox=139.0,35.0,139.01,35.01&zoom=14"
    want = server.map_api.handle("GET", map_api.PATH, url.split("?")[1]).body
    out = []

    def one():
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                out.append((r.status, r.read() == want, r.headers["Content-Type"], r.headers["Cache-Control"]))
        except urllib.error.HTTPError as e:
            out.append((e.code, json.loads(e.read())["error"]["code"], None, None))
    ts = [threading.Thread(target=one) for _ in range(24)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    server.shutdown()
    ok = (200, True, "application/geo+json; charset=utf-8", "no-store")
    assert len(out) == 24 and out.count(ok) >= 1 and set(out) <= {ok, (503, "busy", None, None)}
    assert server.common_base.loader.search_slots.peak <= 2 and server.common_base.loader.budget.used == 0


def test_the_server_is_loopback_only_and_its_sample_settings_are_valid() -> None:
    with pytest.raises(ValueError):
        map_server.build_server("0.0.0.0", 0, regions=Path("x"), admin_index=Path("x"), flood_index_refs=Path("x"))
    s = resources.load(REPO, SAMPLE)
    assert s.max_concurrent == 2 and s.geometry_cache_bytes == 0
    assert resources.load(REPO).transient_budget_bytes == 16 << 20                   # the Location API's defaults unchanged
