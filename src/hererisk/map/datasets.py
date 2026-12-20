"""The data sets the map API can serve (Phase MAP-1B) and, per source format, how stored attributes go back to the
original names. The only hazard-aware part of the map packages: a new hazard adds a loader like ``flood`` or
``tsunami`` (Phase MAP-1E-B) here;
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


# --- tsunami (国土数値情報 A40) ---------------------------------------------------------------------------------
TSUNAMI_COLUMNS = ("fid", "prefecture_name", "prefecture_code", "depth_label")
TSUNAMI_PRESENTATION = Path(__file__).resolve().parents[3] / "conf" / "map" / "a40-presentation.json"
TSUNAMI_EMPTY_NOTICE = ("登録されている津波浸水想定の区域は、この範囲にありません。原典は想定を行った範囲を示していないため、"
                        "津波の影響がないことを意味しません。")


def tsunami_attributes(row: dict[str, Any]) -> dict[str, Any]:
    """The four A40 properties as in the source: ``FID`` an integer, ``A40_003`` its own text, unchanged."""
    return {"FID": row["fid"], "A40_001": row["prefecture_name"], "A40_002": row["prefecture_code"],
            "A40_003": row["depth_label"]}


def read_presentation(path: Path = TSUNAMI_PRESENTATION) -> dict[str, Any]:
    """What HereRisk adds to show A40 (no source value): the checked orders of labels, and what was found in certain
    files. A file that is not as expected stops the start (ValueError)."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    texts = lambda v: isinstance(v, list) and v and len(set(v)) == len(v) and all(isinstance(x, str) and x for x in v)   # noqa: E731
    if doc.get("schema_version") != "a40-presentation-v0.1" \
            or not all(texts(o["labels"]) and o["basis"] for o in doc["label_orders"]) \
            or not all(texts(h["files_sha256"]) and h["text"] and h["checked_on"] and h["basis"] for h in doc["holdings"]):
        raise ValueError("the A40 presentation file is not valid")
    return doc


def label_classes(labels: list[str], orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The labels of one data set with the place of each in the one checked order that has them all (byte for byte).
    No such order, or more than one: no place for any. No number is read from a label."""
    found = [o["labels"] for o in orders if set(labels) <= set(o["labels"])]
    if len(found) != 1:
        return [{"label": x, "display_order": None} for x in sorted(labels)]
    return [{"label": x, "display_order": i} for i, x in enumerate(found[0], start=1) if x in labels]


def tsunami(base: CommonBase, regions_file: Path, refs_file: Path | None) -> list[Dataset]:
    """The registered A40 data sets. ``refs_file`` None: registered, but no index is named (listed as such)."""
    from hererisk.tsunami import a40, index_v2
    from hererisk.tsunami.errors import TsunamiIndexError
    from hererisk.tsunami.registry import CATEGORY, CATEGORY_LABEL, load_tsunami_sources, registration_view

    sources = load_tsunami_sources(regions_file)
    if not sources:
        return []
    presentation = read_presentation()
    refs, refs_error = {}, None
    if refs_file is not None:
        try:
            refs = {r["source_id"]: r for r in index_v2.read_refs(refs_file)}
        except TsunamiIndexError as exc:
            refs_error = str(exc)
    out = []
    for s in sources:
        sid, prefectures = s["source_id"], tuple(s["service_prefectures"])
        public = {"dataset_id": sid, "source_id": sid, "hazard": "tsunami", "category": CATEGORY,
                  "category_label": CATEGORY_LABEL, "organization": s["organization"], "title": s["title"],
                  "data_version": s["data_year"], "source_format": s["format"], "source_crs": "EPSG:6668",
                  "attribution": {"text": a40.ATTRIBUTION}, "publish_state": PUBLISH_STATE,
                  "source_caution": a40.SOURCE_CAUTION, "empty_notice": TSUNAMI_EMPTY_NOTICE}
        if not refs_error and sid not in refs:
            out.append(Dataset(sid, prefectures, public, unavailable="no index reference",
                               unavailable_code=INDEX_NOT_REGISTERED))
            continue
        try:
            if refs_error:
                raise TsunamiIndexError(refs_error)
            meta = base.register("tsunami", [s], [refs[sid]], TSUNAMI_COLUMNS)[sid]
            if meta.get("registration") != registration_view(s):
                raise TsunamiIndexError("the index was built from another registration")
            shas = [a40.sha256_file(f["path"]) for f in s["files"]]
            if shas != [(meta["files"].get(f["file_name"]) or {}).get("sha256") for f in s["files"]]:
                raise TsunamiIndexError("a registered file differs from the indexed one")
            editions = {f["spec_edition"] for f in meta["files"].values()}
            if len(editions) != 1:
                raise TsunamiIndexError("the files of one data set are of different specification editions")
            labels = label_classes(list(meta["summary"]["depth_labels"]), presentation["label_orders"])
        except (BaseError, ValueError, OSError, KeyError, TypeError) as exc:     # TsunamiIndexError is a ValueError
            out.append(Dataset(sid, prefectures, public, unavailable=str(exc) or type(exc).__name__,
                               unavailable_code=INDEX_CHECK_FAILED))
            continue
        for h in presentation["holdings"]:
            if sorted(h["files_sha256"]) == sorted(shas):        # said of exactly these files, never of another A40
                public = {**public, "holdings_note": {"basis": "hererisk_check_of_registered_data",
                                                      "checked_on": h["checked_on"], "text": h["text"]}}
        out.append(Dataset(
            sid, prefectures,
            {**public, "generation": meta["generation"],
             "classification": {"attribute": a40.DEPTH_ATTRIBUTE, "scheme_id": "ksj-a40-source-wording",
                                "scheme_version": f"KS-PS-A40-{editions.pop()}", "labels": labels}},
            TSUNAMI_COLUMNS, tsunami_attributes, IndexRef(**refs[sid]), "all"))      # build-v2 takes every feature
    return out
