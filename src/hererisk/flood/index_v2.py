"""Per-source flood index with an R-tree (Phase 4-N.6, ``hererisk-flood-index-v0.2``).

    python -m hererisk.flood build-v2 --regions <regions.json> --output-dir <dir> [--refs-out <refs.json>]

One file per registered source and generation, ``<dir>/<source_id>/<generation>.sqlite``, in the common
Loader layout (``hererisk.common.loader.layout``). The rows come from the same reading and classification as
the v0.1 index (``hererisk.flood.a31a``, ``hererisk.flood.index.classify``, ``zone_ref`` / ``product_ref``):
every feature of every scenario member of the registered ZIPs, every component, geometry stored as parsed
(WKB), the source's attributes as read. Nothing is repaired, simplified or clipped.

Scope (``--scope``, recorded in the meta as ``scope``):

* ``all`` (default): **no feature is selected by prefecture**; every feature of the source is kept and the
  service region is decided per point by the Location / Source Resolver. A source that covers several
  prefectures (e.g. a regional bureau's A31a) is one file whatever is registered
* ``service-region``: the v0.1 selection (``hererisk.flood.index.keeps_feature``: features within
  ``SELECT_TOLERANCE_DEG`` of the registered service region's N03 polygons), recorded with the prefectures
  and their N03 SHA-256; the provider starts only when they equal the registration's. Kept because the
  Loader refuses an index whose largest component could never be reserved (``index_exceeds_transient_budget``):
  the real 関東地方整備局 A31a holds components far from Tokyo that need 32 MB with ``search.transient_budget_bytes``
  16 MiB (Phase 4-N.6, an OWNER decision: raise the budget, change the Loader's start check, or keep this scope)

For any point the provider searches (inside the service region or within its 10 m band) both scopes give the
same candidates as v0.1 (v0.1 kept every feature within ``SELECT_TOLERANCE_DEG`` of the region).

Validity in the common layout: ``usable`` -> ``valid``; a pending component keeps its v0.1 reason as its
validity (``invalid_geometry`` / ``feature_invalid_component``, both values of the shared validity
classification) and its detail; the engine evaluates only ``valid`` components.

A local verification artifact (``publish_state: local_verification_only``). ``--refs-out`` writes the built
generations to an explicit local verification reference file (``REFS_SCHEMA``); the Location API reads that
file, never a guessed generation. A failed build leaves every existing file untouched.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import shapely

from hererisk.common.loader import layout
from hererisk.data_inventory.inventory import DEFAULT_LEDGER, load_ledger
from hererisk.flood import a31a
from hererisk.flood.errors import FloodIndexError
from hererisk.flood.index import (LIMITATIONS, SELECT_TOLERANCE_DEG, VALIDATOR, classify, keeps_feature, product_ref,
                                  region_polygons, zone_ref)
from hererisk.flood.registry import load_flood_sources, registration_view

INDEX_FORMAT = "hererisk-flood-index-v0.2"
REFS_SCHEMA = "hererisk-flood-index-refs-v0.1"
ATTRIBUTE_COLUMNS = ("source_id TEXT NOT NULL, product_ref TEXT NOT NULL, file_name TEXT NOT NULL, zip_sha256 TEXT NOT NULL, "
                     "member TEXT NOT NULL, product_id TEXT NOT NULL, spec_edition TEXT NOT NULL, "
                     "feature_index INTEGER NOT NULL, polygon_index INTEGER NOT NULL, river_code TEXT NOT NULL, "
                     "river_name TEXT NOT NULL, manager_code TEXT NOT NULL, manager TEXT NOT NULL, depth_class TEXT NOT NULL")
_FLUSH = 2000


SCOPES = ("all", "service-region")


def build_source(src: dict[str, Any], out_dir: Path, ledger: dict[str, Any], *, scope: str = "all",
                 regions_file: Path | None = None, log=lambda m: None) -> dict[str, Any]:
    if scope not in SCOPES:
        raise FloodIndexError("unknown index scope")
    tree, scope_meta = None, {"kind": "all"}
    if scope == "service-region":
        import shapely as _s
        polys, n03 = region_polygons(Path(regions_file).expanduser(), set(src["service_prefectures"]))
        tree = _s.STRtree(polys)
        scope_meta = {"kind": "service_region", "prefectures": list(src["service_prefectures"]),
                      "n03_sha256": {p: n03[p]["sha256"] for p in src["service_prefectures"]},
                      "select_tolerance_deg": SELECT_TOLERANCE_DEG}
    built_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    files_meta, shas = {}, []
    for f in src["files"]:
        sha = a31a.sha256_file(f["path"])
        shas.append(f"{f['file_name']}:{sha}")
        entry = ledger.get(f["ledger_entry"]) or {}
        files_meta[f["file_name"]] = {"sha256": sha, "ledger_entry": f["ledger_entry"],
                                      "ledger_sha256_match": ((entry.get("availability") or {}).get("download_verification")
                                                              or {}).get("sha256") == sha}
    generation = layout.new_generation(built_at, [INDEX_FORMAT, src["source_id"], json.dumps(scope_meta, sort_keys=True), *shas])
    target_dir = Path(out_dir) / src["source_id"]
    target_dir.mkdir(parents=True, exist_ok=True)
    final = target_dir / f"{generation}.sqlite"
    tmp = target_dir / f".{generation}.sqlite.tmp-{os.getpid()}"
    if tmp.exists() or final.exists():
        raise FloodIndexError("an index file of this generation already exists")
    s_sum = {"source_id": src["source_id"], "products": 0, "features": 0, "components": 0, "usable": 0,
             "invalid_geometry": 0, "feature_invalid_component": 0, "multipolygon_features": 0, "features_not_in_scope": 0}
    db = layout.create(tmp, ATTRIBUTE_COLUMNS)
    try:
        n = 0
        comps, rtree, attrs = [], [], []
        for f in src["files"]:
            log(f"{src['source_id']}: {f['file_name']}")
            sha = files_meta[f["file_name"]]["sha256"]
            with a31a.open_zip(f["path"]) as z:
                edition = a31a.spec_edition(z, f["distribution_code"])
                files_meta[f["file_name"]]["spec_edition"] = edition
                for member in a31a.scenario_members(z, src["scenario"], f["distribution_code"], src["data_year"]):
                    norm = a31a.normalized_member(member)
                    product_id = norm.rsplit("/", 1)[-1][: -len(".geojson")]
                    pref = product_ref(sha, product_id)
                    s_sum["products"] += 1
                    for fi, feat in a31a.iter_features(z, member):
                        props, geom = feat["properties"], feat["geometry"]
                        polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
                        a31a.check_coordinates(polys)
                        if props["A31a_203"] != src["river_manager_code"]:
                            raise FloodIndexError("A31a_203 (river manager) does not match the registration")
                        if not all(isinstance(props[k], str) and props[k] for k in ("A31a_201", "A31a_202", "A31a_203", "A31a_204")):
                            raise FloodIndexError("A31a_201..A31a_204 must be non-empty strings")
                        depth = json.dumps(a31a.depth_class(edition, props["A31a_205"]), ensure_ascii=False)
                        s_sum["features"] += 1
                        s_sum["multipolygon_features"] += geom["type"] == "MultiPolygon"
                        classified = classify(polys)
                        if tree is not None and not keeps_feature(classified, tree):
                            s_sum["features_not_in_scope"] += 1          # counted, never silently lost
                            continue
                        for pi, (comp, usable, reason, detail) in enumerate(classified):
                            n += 1
                            s_sum["components"] += 1
                            s_sum["usable" if usable else reason] += 1
                            wkb = shapely.to_wkb(comp)
                            minx, miny, maxx, maxy = comp.bounds
                            comps.append((n, zone_ref(sha, norm, fi, pi), "valid" if usable else reason,
                                          None if usable else detail, minx, miny, maxx, maxy,
                                          int(shapely.get_num_coordinates(comp)), wkb))
                            rtree.append((n, minx, maxx, miny, maxy))
                            attrs.append((n, src["source_id"], pref, f["file_name"], sha, norm, product_id, edition, fi, pi,
                                          props["A31a_201"], props["A31a_202"], props["A31a_203"], props["A31a_204"], depth))
                        if len(comps) >= _FLUSH:
                            _flush(db, comps, rtree, attrs)
        _flush(db, comps, rtree, attrs)
        if n != s_sum["components"]:
            raise FloodIndexError("component rows do not match the count read")
        meta = layout.finish(db, {
            "index_format": INDEX_FORMAT, "source_id": src["source_id"], "generation": generation,
            "built_at": built_at, "registration": registration_view(src), "files": files_meta, "scope": scope_meta,
            "validator": VALIDATOR, "limitations": LIMITATIONS, "summary": s_sum})
        db.close()
        layout.publish_file(tmp, final)
    except BaseException:
        db.close()
        tmp.unlink(missing_ok=True)
        raise
    return {"source_id": src["source_id"], "generation": generation, "path": str(final),
            "sha256": layout.sha256_file(final), "index_format": INDEX_FORMAT, "components": meta["components"],
            "max_wkb_bytes": meta["max_wkb_bytes"], "publish_state": meta["publish_state"], "summary": s_sum}


def _flush(db, comps, rtree, attrs) -> None:
    if comps:
        db.executemany("INSERT INTO components VALUES (?,?,?,?,?,?,?,?,?,?)", comps)
        db.executemany("INSERT INTO component_rtree VALUES (?,?,?,?,?)", rtree)
        db.executemany("INSERT INTO attributes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", attrs)
        comps.clear(), rtree.clear(), attrs.clear()


def build(regions_file: Path, out_dir: Path, *, scope: str = "all", ledger_file: Path = DEFAULT_LEDGER,
          log=lambda m: None) -> list[dict]:
    sources = load_flood_sources(regions_file)
    if not sources:
        raise FloodIndexError("the regions file has no flood_sources")
    ledger = {e.get("entry_id"): e for e in load_ledger(ledger_file)}
    return [build_source(s, out_dir, ledger, scope=scope, regions_file=regions_file, log=log) for s in sources]


def write_refs(out: Path, built: list[dict[str, Any]]) -> dict[str, Any]:
    return layout.write_refs(out, built, REFS_SCHEMA)


def read_refs(path: Path) -> list[dict[str, Any]]:
    try:
        return layout.read_refs(path, REFS_SCHEMA, INDEX_FORMAT)
    except layout.RefsError as exc:
        raise FloodIndexError(f"flood {exc}") from None
