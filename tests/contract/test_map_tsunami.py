"""Phase MAP-1E-B: the tsunami data sets (A40) of the map API on synthetic data. Real data: local only,
docs/architecture/map-tsunami-display-design-v0.1.md chapter 13."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("shapely")

from hererisk.location.admin_index import build_index as build_admin                        # noqa: E402
from hererisk.map import api as map_api, datasets, server as map_server                     # noqa: E402
from hererisk.map.api import MapApi, MapLimits                                              # noqa: E402
from hererisk.tsunami import a40                                                            # noqa: E402
from hererisk.tsunami.index_v2 import build as build_v2, write_refs                         # noqa: E402
from test_flood_provider import data, service_files, two_sources                            # noqa: E402,F401
from test_map_features import SAMPLE, ask, listed                                           # noqa: E402
from test_tsunami_provider import FEATURES, t_source, write_a40                             # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SID = "local-a40-2023-13"
ALL = (139.0, 35.0, 139.01, 35.01)


@pytest.fixture
def served(data, tmp_path):                                                                 # noqa: F811
    """start(refs) -> MapApi with the two synthetic flood data sets and the tsunami registration."""
    (data / "a40").mkdir()
    servers = []

    def build(features=FEATURES, sources=None):
        write_a40(data / "a40" / "A40-23_13_GML.zip", features)
        regions = two_sources(data)
        doc = json.loads(regions.read_text())
        start.flood_refs, start.admin = service_files(regions, tmp_path / "svc")            # registered without tsunami
        regions = data / "regions-tsunami.json"
        regions.write_text(json.dumps({**doc, "tsunami_sources": sources or [t_source()]}, ensure_ascii=False))
        start.regions, start.refs = regions, tmp_path / "t-refs.json"
        write_refs(start.refs, build_v2(regions, tmp_path / "t-v2"))

    def start(refs="built", **kw):
        s = map_server.build_server("127.0.0.1", 0, regions=start.regions, admin_index=start.admin, flood_index_refs=start.flood_refs,
                                    tsunami_index_refs=start.refs if refs == "built" else refs, resources_env=SAMPLE, **kw)
        servers.append(s)
        return s.map_api
    start.build = build
    yield start
    for s in servers:
        s.server_close()


def test_the_list_and_the_zones_hold_the_source_s_own_values(served) -> None:
    served.build()
    api = served()
    status, doc = listed(api, ALL, "tsunami")
    assert status == 200 and [i["dataset"]["dataset_id"] for i in doc["datasets"]] == [SID]
    [item] = doc["datasets"]
    assert item["usability"] == {"state": "usable"} and item["coverage"] == {
        "view": "inside", "service_prefectures": ["13"], "index_scope": "all", "assessed_extent": "unknown"}
    d = item["dataset"]
    assert "scenario" not in d and "scenario_label" not in d                                # the source does not say one
    assert d["source_caution"] == a40.SOURCE_CAUTION and "影響がないことを意味しません" in d["empty_notice"]
    assert "holdings_note" not in d                                                         # said only of the checked file
    c = d["classification"]
    assert c["attribute"] == "A40_003" and not {"classes", "bounds_inclusion"} & set(c)
    assert c["labels"] == [{"label": "～0.3m未満", "display_order": 1}, {"label": "1m以上 ～ 3m未満", "display_order": 4},
                           {"label": "3m以上 ～ 5m未満", "display_order": 5}, {"label": "20m以上", "display_order": 8}]
    status, doc = ask(api, ALL, SID)
    assert (status, doc["status"], doc["dataset"]) == (200, "available", d)
    got = {}
    for f in doc["features"]:
        p = f["properties"]
        assert list(p["source_attributes"]) == ["FID", "A40_001", "A40_002", "A40_003"] and type(p["source_attributes"]["FID"]) is int
        got.setdefault(p["source_attributes"]["FID"], []).append((p["source_attributes"]["A40_003"], p["display"], f["geometry"]["type"]))
    assert {k: v[0][0] for k, v in got.items()} == {i: label for i, (_, label) in enumerate(FEATURES)}
    assert len(got[5]) == 2                                                                 # one feature, two components
    assert {k for k, v in got.items() if v[0][1] == "outline"} == {2, 3, 5}                 # invalid, or two parts sharing an edge: lines, kept
    assert doc["counts"] == {"features": 8, "areas": 4, "pending": 4, "pending_without_outline": 0}
    text = json.dumps(doc, ensure_ascii=False)
    assert "sha256" not in text and ".zip" not in text.lower() and ".sqlite" not in text


def test_the_hazards_are_apart_and_flood_answers_stay_the_same(served) -> None:
    served.build()
    both, regions = served(), served.regions
    served.regions = regions.parent / "regions.json"                                        # flood only, as before
    flood = served(refs=None)
    assert listed(flood, ALL, "tsunami")[1]["datasets"] == []
    q = "bbox=139.0,35.0,139.01,35.01"
    for path, query in [(map_api.DATASETS_PATH, f"hazard=flood&{q}")] + [(map_api.PATH, f"dataset={d}&{q}&zoom=14") for d in ("src-a", "src-b")]:
        assert both.handle("GET", path, query).body == flood.handle("GET", path, query).body


def test_empty_unknown_and_not_prepared(served) -> None:
    served.build()
    api = served()
    _, doc = ask(api, (139.0085, 35.001, 139.0095, 35.002), SID, 16)
    assert (doc["status"], doc["features"], doc["coverage"]["assessed_extent"]) == ("empty", [], "unknown")
    assert "津波の影響がないことを意味しません" in doc["dataset"]["empty_notice"]
    _, doc = ask(api, (139.0085, 34.999, 139.0095, 35.002), SID, 16)                        # the sea, or not known
    assert (doc["status"], doc["reasons"]) == ("unknown", ["view_extends_beyond_service_region"])
    _, doc = ask(api, (139.015, 35.001, 139.016, 35.002), SID, 16)
    assert (doc["status"], doc["features"]) == ("not_prepared", None)
    _, doc = listed(api, (139.015, 35.001, 139.016, 35.002), "tsunami")
    assert doc["datasets"] == [] and doc["region"]["prefectures"][0]["registration"] == "none_registered"
    few = MapApi(api._base, api._datasets.values(), MapLimits(max_components=7))
    assert ask(few, ALL, SID)[1]["error"]["code"] == "limit_exceeded"


def test_without_a_good_index_it_is_listed_as_unavailable_and_flood_goes_on(served, tmp_path) -> None:
    served.build()

    def usability(refs):
        api = served(refs=refs)
        assert ask(api, ALL, SID)[1]["error"]["code"] == "dataset_unavailable" and ask(api, ALL, "src-a")[0] == 200
        [item] = listed(api, ALL, "tsunami")[1]["datasets"]
        assert not {"generation", "classification", "holdings_note"} & set(item["dataset"])
        return item["usability"]
    assert usability(None) == {"state": "unavailable", "reason": "index_not_registered"}
    failed = {"state": "unavailable", "reason": "index_check_failed"}
    assert usability(tmp_path / "nothing.json") == failed
    assert usability(served.flood_refs) == failed                                           # another hazard's references
    zip_path = served.regions.parent / "a40" / "A40-23_13_GML.zip"
    write_a40(zip_path, FEATURES[:-1])                                                      # not the indexed file any more
    assert usability(served.refs) == failed


def test_labels_are_never_guessed(served) -> None:
    """A label without a checked place (new wording, or another wave dash) is kept as it is, and no place is made up."""
    orders = datasets.read_presentation()["label_orders"]
    known = orders[0]["labels"]
    assert [x["display_order"] for x in datasets.label_classes(known[::-1], orders)] == list(range(1, 9))
    for odd in ("2m以上 ～ 3m未満", known[1].replace("～", "〜"), known[1] + " "):
        got = datasets.label_classes([*known, odd], orders)
        assert {x["label"] for x in got} == {*known, odd} and all(x["display_order"] is None for x in got)
    assert all(x["display_order"] is None for x in datasets.label_classes(known[:2], [*orders, {"labels": known[:3]}]))
    served.build([*FEATURES, ({"type": "Polygon", "coordinates": [[[139.008, 35.001], [139.009, 35.001], [139.009, 35.002], [139.008, 35.001]]]}, "1m以上 〜 3m未満")])
    _, doc = ask(served(), ALL, SID)
    labels = {x["label"]: x["display_order"] for x in doc["dataset"]["classification"]["labels"]}
    assert labels.keys() == {f["properties"]["source_attributes"]["A40_003"] for f in doc["features"]} and set(labels.values()) == {None}


def test_the_holdings_note_belongs_to_the_checked_files_only(served, monkeypatch) -> None:
    served.build()
    doc = datasets.read_presentation()
    sha = a40.sha256_file(served.regions.parent / "a40" / "A40-23_13_GML.zip")
    [real] = doc["holdings"]
    monkeypatch.setattr(datasets, "read_presentation", lambda: {**doc, "holdings": [real, {**real, "files_sha256": [sha], "text": "試験の収録状況"}]})
    note = listed(served(), ALL, "tsunami")[1]["datasets"][0]["dataset"]["holdings_note"]
    assert note == {"basis": "hererisk_check_of_registered_data", "checked_on": real["checked_on"], "text": "試験の収録状況"}


def test_the_presentation_file_agrees_with_the_records(tmp_path) -> None:
    doc = datasets.read_presentation()
    record = json.loads((REPO / "docs/research/tsunami-a40-v0.1/tokyo-a40-verify-summary.json").read_text())
    assert doc["label_orders"][0]["labels"] == list(record["depth_labels_in_gml"])
    ledger = json.loads((REPO / "docs/data-sources/official-source-ledger.json").read_text())["entries"]
    [entry] = [e for e in ledger if e["entry_id"] == "ksj-a40-2024-13"]
    [note] = doc["holdings"]
    assert note["files_sha256"] == [entry["availability"]["download_verification"]["sha256"]]
    for w in ("HereRiskが登録データを調べた結果", "原典が定めた評価の範囲ではありません", "影響がないことを意味しません"):
        assert w in note["text"]
    (tmp_path / "x.json").write_text(json.dumps({**doc, "label_orders": [{"labels": ["a", "a"], "basis": "b"}]}))
    with pytest.raises(ValueError):
        datasets.read_presentation(tmp_path / "x.json")
