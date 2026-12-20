"""The data sets the map API can serve (Phase MAP-1B) and, per source format, how stored attributes go back to the
original names. The only hazard-aware part of the map packages: a new hazard adds a loader like ``flood`` here;
``engine`` / ``cover`` / ``api`` do not change.

``dataset_id`` is the registration's ``source_id`` for now (the Dataset Registry has no hazard entries yet). Every
index is a ``local_verification_only`` generation named by the explicit reference file, opened and checked once at
start (SHA-256, layout, generation, registration, original files). A data set whose index does not pass is kept as
unavailable with a reason for the log: it is never served and never looks like "no zone".
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from hererisk.common.loader.layout import PUBLISH_STATE, IndexRef
from hererisk.location.common_base import BaseError, CommonBase


@dataclass(frozen=True)
class Dataset:
    dataset_id: str
    prefectures: tuple[str, ...]
    public: dict[str, Any]                               # the response's ``dataset`` object
    columns: tuple[str, ...] = ()                        # index columns to read: an allow list
    attributes: Callable[[dict[str, Any]], dict[str, Any]] = dict      # those columns -> original names and values
    ref: IndexRef | None = None
    index_scope: str | None = None
    unavailable: str | None = None                       # for the log only
    unavailable_code: str | None = None                  # for the answer: one of the codes below


INDEX_NOT_REGISTERED = "index_not_registered"            # a registered data set without an index reference
INDEX_CHECK_FAILED = "index_check_failed"                # the index or an original file did not pass, or is not readable


FLOOD_COLUMNS = ("river_code", "river_name", "manager_code", "manager", "depth_class")


def flood_attributes(row: dict[str, Any]) -> dict[str, Any]:
    """The five A31a properties as in the source, ``A31a_205`` with its original JSON type."""
    depth = json.loads(row["depth_class"])
    code = depth["class_code"]
    return {"A31a_201": row["river_code"], "A31a_202": row["river_name"], "A31a_203": row["manager_code"],
            "A31a_204": row["manager"], "A31a_205": int(code) if depth["source_value_type"] == "integer" else code}


def flood(base: CommonBase, regions_file: Path, refs_file: Path) -> list[Dataset]:
    from hererisk.flood import a31a, index_v2
    from hererisk.flood.errors import FloodIndexError
    from hererisk.flood.registry import CATEGORIES, SCENARIO_LABELS, load_flood_sources, registration_view
    from hererisk.location.address_regions import load_regions
    from hererisk.location.flood_provider import FloodProvider

    sources = load_flood_sources(regions_file)
    n03 = {r["prefecture_code"]: r["address_n03"] for r in load_regions(regions_file)}
    try:
        refs, refs_error = {r["source_id"]: r for r in index_v2.read_refs(refs_file)}, None
    except FloodIndexError as exc:
        refs, refs_error = {}, str(exc)
    out = []
    for s in sources:
        sid = s["source_id"]
        public = {"dataset_id": sid, "source_id": sid, "hazard": "flood", "category": s["category"],
                  "category_label": CATEGORIES[s["category"]], "organization": s["organization"], "title": s["title"],
                  "scenario": s["scenario"], "scenario_label": SCENARIO_LABELS[s["scenario"]],
                  "data_version": s["data_year"], "source_format": s["format"], "source_crs": "EPSG:6668",
                  "attribution": {"text": a31a.ATTRIBUTION}, "publish_state": PUBLISH_STATE}
        try:
            if refs_error:
                raise FloodIndexError(refs_error)
            if sid not in refs:
                out.append(Dataset(sid, tuple(s["service_prefectures"]), public, unavailable="no index reference",
                                   unavailable_code=INDEX_NOT_REGISTERED))
                continue
            meta = base.register("flood", [s], [refs[sid]], FLOOD_COLUMNS)[sid]
            if meta.get("registration") != registration_view(s):
                raise FloodIndexError("the index was built from another registration")
            for f in s["files"]:
                if a31a.sha256_file(f["path"]) != (meta["files"].get(f["file_name"]) or {}).get("sha256"):
                    raise FloodIndexError("a registered file differs from the indexed one")
            FloodProvider._check_scope(meta.get("scope"), s, n03)                  # the provider's own rule
            editions = {f["spec_edition"] for f in meta["files"].values()}
            if len(editions) != 1:
                raise FloodIndexError("the files of one data set use different class tables")
        except (BaseError, ValueError, OSError, KeyError, TypeError) as exc:      # FloodIndexError is a ValueError
            out.append(Dataset(sid, tuple(s["service_prefectures"]), public, unavailable=str(exc) or type(exc).__name__,
                               unavailable_code=INDEX_CHECK_FAILED))
            continue
        scheme = a31a.DEPTH_SCHEMES[editions.pop()]
        classes = [{"code": c, "label": label, "lower_m": lo, "upper_m": hi}
                   for c, (label, lo, hi) in scheme["classes"].items()]
        out.append(Dataset(
            sid, tuple(s["service_prefectures"]),
            {**public, "generation": meta["generation"],
             "classification": {"attribute": "A31a_205", "scheme_id": scheme["scheme_id"],
                                "scheme_version": scheme["scheme_version"], "bounds_inclusion": "unspecified",
                                "classes": classes}},
            FLOOD_COLUMNS, flood_attributes, IndexRef(**refs[sid]), meta["scope"]["kind"]))
    return out
