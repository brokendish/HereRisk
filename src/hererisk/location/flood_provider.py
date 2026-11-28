"""FloodProvider (Phase 4-A, on the nationwide common base since Phase 4-N.6): the Location API
``hazards.flood`` section from registered official flood inundation data (国土数値情報 A31a), searched per
source and independently.

Contracts: docs/api/flood-api-mvp-contract-v0.1.md (the section), docs/api/location-resolver-contract-v0.1.md
3.4 (S-1..S-5, INV-1..INV-5) and chapter 4 (the Loader). Nothing in the section's meaning changed in 4-N.6;
the data is read point by point instead of being loaded whole (the same path as the tsunami provider):

    point -> CommonBase.search("flood")      Location Resolver -> Source Resolver -> one Loader session:
                                              candidates -> relation.ComponentIndex (official relation) ->
                                              attributes of the listed components -> plain values
          -> the section (same fields, order and status rules as Phase 4-A)

The engine's rules are the v0.1 provider's (``relation`` was written from ``_Source.search``): a usable
(``valid``) component that contains the point is a zone, one whose edge holds it a boundary contact; a pending
component (``invalid_geometry`` / ``feature_invalid_component``) whose bounding box holds it (edge included) is
an unknown (L1, never "no zone"). Each list is in ``zone_ref`` order per source.

Start-up (any failure -> FloodIndexError, the server does not start): the registration (``flood_sources``) is
not empty; the explicit local verification reference file (``hererisk.flood.index_v2.read_refs``, written by
``build-v2 --refs-out``) names exactly one v0.2 index per registered source; each is opened once by the Loader
(SHA-256, layout, ``hererisk-flood-index-v0.2``, generation, ``status: complete``) and its meta must hold this
source's registration, the SHA-256 of each registered ZIP, ``publish_state: local_verification_only``, a scope
that covers the registered service region (``all``, or ``service_region`` with the same prefectures and N03
SHA-256: ``hererisk.flood.index_v2``) and the attribute columns read here; the N03 admin index matches the
regions file. No flood geometry is loaded at start.

Per point:

    selection not complete / a selected source's search fails   -> raises (provider_failed)        S-1
    the engine would list more than MAX_ITEMS                    -> error (flood_response_limit_exceeded)
    no selected source                                           -> not_available (outside_service_region) S-2
    a source has zones                                           -> available (every zone of every source) S-3
    no zones; unknowns / boundary_contacts / region boundary
      (a candidate prefecture without a source included)         -> unknown (reasons listed)        S-4
    otherwise                                                    -> no_match (NOT a statement of safety) S-5

Shadow / diagnostic API (``flood_shadow``, ``flood_diagnostics``) wrap this provider through ``lookup`` only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from hererisk.common.loader.resources import ResourceSettings
from hererisk.common.polygon import relation
from hererisk.data_inventory.inventory import DEFAULT_LEDGER, load_ledger
from hererisk.flood import a31a, index_v2
from hererisk.flood.errors import FloodIndexError
from hererisk.flood.index import LIMITATIONS
from hererisk.flood.registry import CATEGORIES, SCENARIO_LABELS, load_flood_sources, registration_view
from hererisk.location.address_regions import load_regions
from hererisk.location.common_base import BaseError, CommonBase, SearchIncomplete
from hererisk.location.model import AVAILABLE, NO_MATCH, NOT_AVAILABLE, UNKNOWN, error_section
from hererisk.location.resolver import INSIDE

HAZARD = "flood"
MAX_ITEMS = 500
NO_MATCH_SCOPE_NOTICE = ("登録されている浸水想定区域に該当しませんでした。原典は評価済みの範囲を示していないため、"
                         "浸水しないことを意味しません。登録されていない公式情報（内水・高潮・他の想定等）もありえます。")
DATA_USE_NOTICE = "公式データの利用条件は確認中です。ローカルでの検証に限ります（一般公開の承認はありません）。"
ATTRIBUTES = ("product_ref", "river_code", "river_name", "manager", "depth_class")


class FloodLookupError(FloodIndexError):
    """A search that did not complete (selection or a source). Fixed message; the orchestrator answers
    ``provider_failed`` and never shows it."""


def _item(a: dict[str, Any], ref: str, depth: bool = True) -> dict[str, Any]:
    item = {"zone_ref": ref, "product_ref": a["product_ref"], "river_code": a["river_code"],
            "river_name_in_source": a["river_name"], "river_manager_in_source": a["manager"]}
    if depth:
        item["depth_class"] = json.loads(a["depth_class"])
    return item


class FloodProvider:
    id = "flood-a31a-local"

    def __init__(self, regions_file: Path, index_refs: Path, admin_index: Path | None = None, *,
                 settings: ResourceSettings | None = None, base: CommonBase | None = None,
                 ledger_file: Path = DEFAULT_LEDGER) -> None:
        """``base``: the process's common base (shared with the tsunami provider by the server). Without it
        the provider builds its own from ``admin_index`` and ``settings`` (closed with the provider)."""
        regions_file = Path(regions_file).expanduser()
        sources = load_flood_sources(regions_file)
        if not sources:
            raise FloodIndexError("the regions file has no flood_sources")
        refs = index_v2.read_refs(index_refs)
        self._own = base is None
        try:
            self._base = base or CommonBase(regions_file, admin_index, settings)
        except BaseError as exc:
            raise FloodIndexError(f"flood {exc}") from None
        try:
            metas = self._base.register(HAZARD, sources, refs, ATTRIBUTES)
            n03 = {r["prefecture_code"]: r["address_n03"] for r in load_regions(regions_file)}
            ledger = {e.get("entry_id"): e for e in load_ledger(ledger_file)}
            self._public: dict[str, dict[str, Any]] = {}
            self._data_use: dict[str, dict[str, Any]] = {}
            self.meta: dict[str, dict[str, Any]] = {}
            self._registration = [registration_view(s) for s in sources]
            for s in sources:
                sid, meta = s["source_id"], metas[s["source_id"]]
                if meta.get("registration") != registration_view(s):
                    raise FloodIndexError("a flood index was built from another registration; rebuild it")
                for f in s["files"]:
                    if a31a.sha256_file(f["path"]) != (meta["files"].get(f["file_name"]) or {}).get("sha256"):
                        raise FloodIndexError("a registered flood file differs from the indexed one; rebuild the index")
                self._check_scope(meta.get("scope"), s, n03)
                self._public[sid] = {"source_id": sid, "organization": s["organization"], "title": s["title"],
                                     "category": s["category"], "category_label": CATEGORIES[s["category"]],
                                     "scenario": s["scenario"], "scenario_label": SCENARIO_LABELS[s["scenario"]],
                                     "data_version": s["data_year"], "attribution": {"text": a31a.ATTRIBUTION}}
                usage = [((ledger.get(f["ledger_entry"]) or {}).get("usage_terms") or {}) for f in s["files"]]
                statuses = sorted({u.get("status", "unknown") for u in usage})
                approved = all(u.get("status") == "approved" and u.get("approval_ref") for u in usage)
                self._data_use[sid] = {"scope": "local_verification_only",
                                       "usage_terms": statuses[0] if len(statuses) == 1 else statuses,
                                       "public_approval": "approved" if approved else "unconfirmed"}
                self.meta[sid] = {"generation": meta["generation"], "built_at": meta["built_at"],
                                  "validator": meta["validator"], "limitations": meta["limitations"],
                                  "files": {k: v["sha256"] for k, v in meta["files"].items()}}
        except BaseError as exc:
            self.close()
            raise FloodIndexError(f"flood {exc}") from None
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _check_scope(scope: Any, source: dict[str, Any], n03: dict[str, Path]) -> None:
        """``all``: every feature of the source. ``service_region``: the v0.1 selection, valid only for the
        registered service prefectures and the same N03 files (else a point near the region could miss one)."""
        if scope == {"kind": "all"}:
            return
        if not isinstance(scope, dict) or scope.get("kind") != "service_region" \
                or scope.get("prefectures") != list(source["service_prefectures"]) \
                or any(a31a.sha256_file(n03[p]) != (scope.get("n03_sha256") or {}).get(p) for p in source["service_prefectures"]):
            raise FloodIndexError("a flood index's scope does not cover the registered service region; rebuild it")

    def check_derived_index(self, flood_index_v01: Path) -> None:
        """Shadow / diagnostic API: the diagnosis index was derived from a v0.1 flood index; that index must
        hold the same registration and the same ZIP SHA-256 as the v0.2 indexes served here (its meta only)."""
        from hererisk.flood.index import read_meta
        meta = read_meta(flood_index_v01)
        want = {name: sha for m in self.meta.values() for name, sha in m["files"].items()}
        if meta["registration"] != self._registration or meta["zip_sha256"] != want:
            raise FloodIndexError("the diagnosis index's flood index differs from the served one; rebuild it")

    _loader = property(lambda self: self._base.loader)
    _resolver = property(lambda self: self._base.resolver)
    _select = property(lambda self: self._base._select)

    def close(self) -> None:
        if self._own and getattr(self, "_base", None) is not None:
            self._base.close()

    def stats(self) -> dict[str, Any]:
        return {"loader": self._base.loader.stats()}

    def lookup(self, lat: float, lon: float) -> dict[str, Any]:
        base = {"provider": self.id, "synthetic": False, "candidate_scope": "registered_sources_in_service_region",
                "candidate_completeness": "not_guaranteed", "limitations": LIMITATIONS,
                "identifiers": "provisional_local", "data_use_notice": DATA_USE_NOTICE}
        try:
            found = self._base.search(HAZARD, lat, lon, max_features=MAX_ITEMS)
        except SearchIncomplete:
            raise FloodLookupError("the flood search did not complete") from None           # S-1
        selection = found.selection
        if not selection.sources:
            return {**base, "status": NOT_AVAILABLE, "results": None, "reason": "outside_service_region"}   # S-2
        if found.limit:
            return error_section(self.id, "flood_response_limit_exceeded")
        sources = []
        for s in selection.sources:
            zones, contacts, unknowns = [], [], []
            for f, a in found.features[s["source_id"]]:
                if f["evaluation"] == relation.PENDING:
                    unknowns.append({**_item(a, f["feature_ref"], depth=False),
                                     "reason": f["geometry_state"]["validity"], "unknown_level": "L1"})
                elif f["relation"] == relation.INSIDE:
                    zones.append(_item(a, f["feature_ref"]))
                else:
                    contacts.append(_item(a, f["feature_ref"]))
            sid = s["source_id"]
            sources.append({**self._public[sid], "service_region_relation": s["service_region_relation"],
                            "assessed_extent_relation": "unknown", "data_use": self._data_use[sid],
                            "zones": zones, "unknowns": unknowns, "boundary_contacts": contacts})
        summary = {"sources_total": len(sources), "sources_with_zones": sum(1 for s in sources if s["zones"]),
                   "sources_with_unknown_or_boundary": sum(1 for s in sources if s["unknowns"] or s["boundary_contacts"])}
        region_state = "inside" if selection.region_state == INSIDE else "region_boundary"   # SR-8 included
        out = {**base, "region_state": region_state, "summary": summary,
               "searched_sources": [s["source_id"] for s in sources], "sources": sources}
        results = [{"source": {k: s[k] for k in ("source_id", "organization", "title", "data_version", "scenario")},
                    "feature_ref": z["zone_ref"], "product_ref": z["product_ref"],
                    "original_class": {"code": z["depth_class"]["class_code"], "label": z["depth_class"]["label"]},
                    "depth_class": z["depth_class"], "river_code": z["river_code"],
                    "river_name_in_source": z["river_name_in_source"]}
                   for s in sources for z in s["zones"]]
        if results:
            return {**out, "status": AVAILABLE, "results": results}                          # S-3
        reasons = [r for r, hit in (("pending_geometry_zone", any(s["unknowns"] for s in sources)),
                                    ("zone_boundary_contact", any(s["boundary_contacts"] for s in sources)),
                                    ("service_region_boundary", region_state == "region_boundary")) if hit]
        if reasons:
            return {**out, "status": UNKNOWN, "results": None, "reasons": reasons}           # S-4
        return {**out, "status": NO_MATCH, "results": [], "scope_notice": NO_MATCH_SCOPE_NOTICE}   # S-5
