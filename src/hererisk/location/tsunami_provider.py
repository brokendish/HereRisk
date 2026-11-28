"""TsunamiProvider (Phase 4-M, on the nationwide common base since Phase 4-N.5): the Location API
``hazards.tsunami`` section from registered official tsunami inundation assumptions (国土数値情報 A40).

Contract: docs/api/tsunami-api-mvp-contract-v0.1.md (the section), docs/api/location-resolver-contract-v0.1.md
3.4 (S-1..S-5, INV-1..INV-5) and chapter 4 (the Loader). Nothing in the section's meaning changed in 4-N.5;
the data is now read point by point instead of being loaded whole:

    point -> LocationResolver.resolve (N03 admin index)            ResolvedLocation (no geometry)
          -> SourceResolver.select("tsunami", location)            the sources to search + their IndexRef
          -> RegionalIndexLoader.session(refs)                     one generation per source, pins, reservation
               candidates -> relation.ComponentIndex.search        the official relation (engine unchanged)
               attributes(source, refs)                            A40_003 / kind of the listed components
               -> plain JSON values (strings, lists, dicts)        built inside the session
          <- session closed: pins, reservation, handles, slot given back
          -> the section (same fields and status rules as Phase 4-M)

Start-up (any failure -> TsunamiIndexError, the server does not start; nothing is served from unverified data):

* the registration (``tsunami_sources`` of the regions file) must not be empty
* the index references come from an explicit **local verification** reference file
  (``hererisk.tsunami.index_v2.read_refs``, written by ``build-v2 --refs-out``): exactly one per registered
  source, nothing guessed from file names or times. Each file is opened once by the Loader (``prepare``:
  SHA-256, layout, ``hererisk-tsunami-index-v0.2``, generation, ``status: complete``), then its meta must
  hold this source's registration, the SHA-256 of each registered ZIP, ``publish_state:
  local_verification_only`` and the attribute columns read here
* the Location Resolver opens the N03 admin index of the same regions file (registration and SHA-256)
* the Source Resolver's registry snapshot holds each source's IndexRef; the requests use only those
* no tsunami geometry is loaded at start
* Phase 4-N.6: the Location Resolver, the Loader and the Source Resolver are the process's ``CommonBase``
  (``hererisk.location.common_base``), shared with the flood provider; the session work is done there

Per point (status rules unchanged; S-1..S-5 of the Location Resolver contract):

    selection not complete (location failed / busy / limits)   -> raises (provider_failed)        S-1
    a selected source's search does not complete (Loader error,
      engine failure)                                          -> raises (provider_failed)        S-1
    the engine would list more than MAX_ITEMS                  -> error (tsunami_response_limit_exceeded)
    no selected source                                         -> not_available (outside_service_region) S-2
    a source has zones                                         -> available (every zone of every source) S-3
    no zones; unknowns / boundary_contacts / region boundary
      (a candidate prefecture without a source included)       -> unknown (reasons listed)        S-4
    otherwise                                                  -> no_match (NOT "no tsunami")      S-5

Nothing is merged, ranked, reduced to a maximum or compared across components or sources; each source keeps
its own lists. Internal errors are never put in the section (the orchestrator answers ``provider_failed``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hererisk.common.loader.resources import ResourceSettings
from hererisk.common.polygon import relation
from hererisk.location.common_base import BaseError, CommonBase, SearchIncomplete
from hererisk.location.model import AVAILABLE, NO_MATCH, NOT_AVAILABLE, UNKNOWN, error_section
from hererisk.location.resolver import INSIDE
from hererisk.tsunami import a40, index_v2
from hererisk.tsunami.errors import TsunamiIndexError
from hererisk.tsunami.index import LIMITATIONS
from hererisk.tsunami.registry import (CATEGORY, CATEGORY_LABEL, DEFAULT_LEDGER, load_ledger, load_tsunami_sources,
                                       registration_view)

HAZARD = "tsunami"
MAX_ITEMS = 500
NO_MATCH_SCOPE_NOTICE = ("登録されている津波浸水想定の区域に該当しませんでした。原典は想定を行った範囲を示していないため、"
                         "津波の影響がないことを意味しません。" + a40.SOURCE_CAUTION)
DATA_USE_NOTICE = "公式データの利用条件は確認中です。ローカルでの検証に限ります（一般公開の承認はありません）。"
ATTRIBUTES = ("depth_label", "kind")             # the v0.2 attribute columns this provider reads


class TsunamiLookupError(TsunamiIndexError):
    """A search that did not complete (selection or a source). Fixed message; the orchestrator answers
    ``provider_failed`` and never shows it."""


def _columns(text: str) -> list[str]:
    return [c.strip().split()[0] for c in text.split(",")]


class TsunamiProvider:
    id = "tsunami-a40-local"

    def __init__(self, regions_file: Path, index_refs: Path, admin_index: Path | None = None, *,
                 settings: ResourceSettings | None = None, base: CommonBase | None = None,
                 ledger_file: Path = DEFAULT_LEDGER) -> None:
        """``base``: the process's common base (the server shares one between providers). Without it the
        provider builds its own from ``admin_index`` and ``settings`` (closed with the provider)."""
        regions_file = Path(regions_file).expanduser()
        sources = load_tsunami_sources(regions_file)
        if not sources:
            raise TsunamiIndexError("the regions file has no tsunami_sources")
        refs = index_v2.read_refs(index_refs)
        self._own = base is None
        try:
            self._base = base or CommonBase(regions_file, admin_index, settings)
        except BaseError as exc:
            raise TsunamiIndexError(f"tsunami {exc}") from None
        try:
            columns = set(_columns(index_v2.ATTRIBUTE_COLUMNS)) | set(ATTRIBUTES)
            metas = self._base.register(HAZARD, sources, refs, columns)
            ledger = load_ledger(ledger_file)
            self._public: dict[str, dict[str, Any]] = {}
            self.meta: dict[str, dict[str, Any]] = {}
            for s in sources:
                sid, meta = s["source_id"], metas[s["source_id"]]
                if meta.get("registration") != registration_view(s):
                    raise TsunamiIndexError("a tsunami index was built from another registration; rebuild it")
                for f in s["files"]:
                    if a40.sha256_file(f["path"]) != (meta["files"].get(f["file_name"]) or {}).get("sha256"):
                        raise TsunamiIndexError("a registered tsunami file differs from the indexed one; rebuild the index")
                usage = [((ledger.get(f["ledger_entry"]) or {}).get("usage_terms") or {}) for f in s["files"]]
                statuses = sorted({u.get("status", "unknown") for u in usage})
                approved = all(u.get("status") == "approved" and u.get("approval_ref") for u in usage)
                editions = sorted({meta["files"][f["file_name"]]["spec_edition"] for f in s["files"]})
                self._public[sid] = {
                    "source_id": sid, "organization": s["organization"], "title": s["title"],
                    "category": CATEGORY, "category_label": CATEGORY_LABEL, "data_version": s["data_year"],
                    "spec_edition": editions[0] if len(editions) == 1 else editions,
                    "attribution": {"text": a40.ATTRIBUTION}, "source_caution": a40.SOURCE_CAUTION,
                    "data_use": {"scope": "local_verification_only",
                                 "usage_terms": statuses[0] if len(statuses) == 1 else statuses,
                                 "public_approval": "approved" if approved else "unconfirmed"}}
                self.meta[sid] = {"generation": meta["generation"], "built_at": meta["built_at"],
                                  "validator": meta["validator"], "limitations": meta["limitations"]}
        except BaseError as exc:
            self.close()
            raise TsunamiIndexError(f"tsunami {exc}") from None
        except BaseException:
            self.close()
            raise

    # the common base's parts (tests and measurements look at them)
    _loader = property(lambda self: self._base.loader)
    _resolver = property(lambda self: self._base.resolver)
    _select = property(lambda self: self._base._select)

    def close(self) -> None:
        if self._own and getattr(self, "_base", None) is not None:
            self._base.close()

    def stats(self) -> dict[str, Any]:
        return {"loader": self._base.loader.stats()}

    # --- per point ----------------------------------------------------------------------------------
    def lookup(self, lat: float, lon: float) -> dict[str, Any]:
        base = {"provider": self.id, "synthetic": False, "candidate_scope": "registered_sources_in_service_region",
                "candidate_completeness": "not_guaranteed", "limitations": LIMITATIONS,
                "identifiers": "provisional_local", "data_use_notice": DATA_USE_NOTICE}
        try:
            found = self._base.search(HAZARD, lat, lon, max_features=MAX_ITEMS)
        except SearchIncomplete:
            raise TsunamiLookupError("the tsunami search did not complete") from None       # S-1
        selection = found.selection
        if not selection.sources:
            return {**base, "status": NOT_AVAILABLE, "results": None, "reason": "outside_service_region"}   # S-2
        if found.limit:
            return error_section(self.id, "tsunami_response_limit_exceeded")
        sources = []
        for s in selection.sources:
            lists: dict[str, list] = {"zones": [], "boundary_contacts": [], "unknowns": []}
            for f, a in found.features[s["source_id"]]:
                if f["evaluation"] == relation.PENDING:
                    lists["unknowns"].append({"zone_ref": f["feature_ref"], "reason": f["geometry_state"]["validity"],
                                              "invalid_kind": a["kind"], "unknown_level": "L1"})
                else:
                    lists["zones" if f["relation"] == relation.INSIDE else "boundary_contacts"].append(
                        {"zone_ref": f["feature_ref"], "original_class": {"code": None, "label": a["depth_label"]},
                         "source_attribute": a40.DEPTH_ATTRIBUTE})
            sources.append({**self._public[s["source_id"]], "service_region_relation": s["service_region_relation"],
                            "assessed_extent_relation": "unknown", **lists})
        summary = {"sources_total": len(sources), "sources_with_zones": sum(1 for s in sources if s["zones"]),
                   "sources_with_unknown_or_boundary": sum(1 for s in sources if s["unknowns"] or s["boundary_contacts"])}
        # a candidate prefecture without a tsunami source makes the selection's region_state a boundary (SR-8)
        region_state = "inside" if selection.region_state == INSIDE else "region_boundary"
        out = {**base, "region_state": region_state, "summary": summary, "source_caution": a40.SOURCE_CAUTION,
               "searched_sources": [s["source_id"] for s in sources], "sources": sources}
        results = [{"source": {k: s[k] for k in ("source_id", "organization", "title", "data_version")},
                    "feature_ref": z["zone_ref"], "original_class": z["original_class"],
                    "source_attribute": z["source_attribute"]}
                   for s in sources for z in s["zones"]]
        if results:
            return {**out, "status": AVAILABLE, "results": results}                         # S-3
        reasons = [r for r, hit in (("pending_geometry_zone", any(s["unknowns"] for s in sources)),
                                    ("zone_boundary_contact", any(s["boundary_contacts"] for s in sources)),
                                    ("service_region_boundary", region_state == "region_boundary")) if hit]
        if reasons:
            return {**out, "status": UNKNOWN, "results": None, "reasons": reasons}          # S-4
        return {**out, "status": NO_MATCH, "results": [], "scope_notice": NO_MATCH_SCOPE_NOTICE}   # S-5
