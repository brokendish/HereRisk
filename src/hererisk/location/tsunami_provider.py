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

import time
from pathlib import Path
from typing import Any

from hererisk.common.loader import layout
from hererisk.common.loader.control import LoaderError
from hererisk.common.loader.loader import RegionalIndexLoader
from hererisk.common.loader.resources import ResourceSettings
from hererisk.common.polygon import relation
from hererisk.location.admin_index import AdminIndexError
from hererisk.location.model import AVAILABLE, NO_MATCH, NOT_AVAILABLE, UNKNOWN, error_section
from hererisk.location.resolver import INSIDE, LocationResolver, ResolverLimits
from hererisk.location.source_resolver import SourceRegistry, SourceRegistryError, SourceResolver, entries_from_registrations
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
START_DEADLINE_S = 600.0


class TsunamiLookupError(TsunamiIndexError):
    """A search that did not complete (selection or a source). Fixed message; the orchestrator answers
    ``provider_failed`` and never shows it."""


def _columns(text: str) -> list[str]:
    return [c.strip().split()[0] for c in text.split(",")]


class TsunamiProvider:
    id = "tsunami-a40-local"

    def __init__(self, regions_file: Path, index_refs: Path, admin_index: Path, *, settings: ResourceSettings,
                 ledger_file: Path = DEFAULT_LEDGER) -> None:
        regions_file = Path(regions_file).expanduser()
        sources = load_tsunami_sources(regions_file)
        if not sources:
            raise TsunamiIndexError("the regions file has no tsunami_sources")
        refs = index_v2.read_refs(index_refs)
        by_sid = {r["source_id"]: r for r in refs}
        if sorted(by_sid) != sorted(s["source_id"] for s in sources):
            raise TsunamiIndexError("the index references do not name exactly the registered tsunami sources")
        self._loader: RegionalIndexLoader | None = None
        self._resolver: LocationResolver | None = None
        try:
            self._loader = RegionalIndexLoader(settings)
            ledger = load_ledger(ledger_file)
            self._public: dict[str, dict[str, Any]] = {}
            self.meta: dict[str, dict[str, Any]] = {}
            deadline = time.monotonic() + START_DEADLINE_S
            for s in sources:
                sid = s["source_id"]
                ref = layout.IndexRef(**by_sid[sid])
                meta = self._check_index(ref, deadline)
                if meta.get("registration") != registration_view(s):
                    raise TsunamiIndexError("a tsunami index was built from another registration; rebuild it")
                for f in s["files"]:
                    if a40.sha256_file(f["path"]) != (meta["files"].get(f["file_name"]) or {}).get("sha256"):
                        raise TsunamiIndexError("a registered tsunami file differs from the indexed one; rebuild the index")
                if meta.get("publish_state") != layout.PUBLISH_STATE:
                    raise TsunamiIndexError("a tsunami index has an unexpected publish state")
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
                self.meta[sid] = {"generation": ref.generation, "built_at": meta["built_at"],
                                  "validator": meta["validator"], "limitations": meta["limitations"]}
            self._resolver = LocationResolver(admin_index, regions_file=regions_file,
                                              connections=settings.resolver_connections,
                                              limits=ResolverLimits.from_settings(settings))
            indexes = {sid: {k: str(r[k]) for k in index_v2.REF_FIELDS} for sid, r in by_sid.items()}
            self._select = SourceResolver(SourceRegistry(entries_from_registrations(HAZARD, sources, indexes)),
                                          self._resolver)
        except LoaderError as exc:
            self.close()
            raise TsunamiIndexError(f"tsunami index rejected ({exc.reason})") from None
        except (AdminIndexError, SourceRegistryError) as exc:
            self.close()
            raise TsunamiIndexError(f"tsunami location data rejected ({exc})") from None
        except BaseException:
            self.close()
            raise

    def _check_index(self, ref: layout.IndexRef, deadline: float) -> dict[str, Any]:
        """Opens the index once through the Loader (its checks; the handle stays open for the requests) and
        answers its meta; the attribute columns read per point must be there."""
        h = self._loader.acquire_handle(ref, deadline)
        try:
            conn = self._loader.pool.acquire(h, self._loader.settings.open_wait_s)
            try:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(attributes)")}
            finally:
                self._loader.pool.release(h, conn)
            if not set(_columns(index_v2.ATTRIBUTE_COLUMNS)) <= cols or not set(ATTRIBUTES) <= cols:
                raise TsunamiIndexError("a tsunami index lacks the attribute columns")
            return dict(h.meta)
        finally:
            self._loader.release_handle(h)

    def close(self) -> None:
        if self._loader is not None:
            self._loader.close()
        if self._resolver is not None:
            self._resolver.close()

    def stats(self) -> dict[str, Any]:
        return {"loader": self._loader.stats()}

    # --- per point ----------------------------------------------------------------------------------
    def lookup(self, lat: float, lon: float) -> dict[str, Any]:
        base = {"provider": self.id, "synthetic": False, "candidate_scope": "registered_sources_in_service_region",
                "candidate_completeness": "not_guaranteed", "limitations": LIMITATIONS,
                "identifiers": "provisional_local", "data_use_notice": DATA_USE_NOTICE}
        selection = self._select.select(HAZARD, self._resolver.resolve(lat, lon))
        if not selection.complete:
            raise TsunamiLookupError("the tsunami source selection did not complete")      # S-1
        if not selection.sources:
            return {**base, "status": NOT_AVAILABLE, "results": None, "reason": "outside_service_region"}   # S-2
        listed = [(s["source_id"], s["service_region_relation"]) for s in selection.sources]
        refs = [layout.IndexRef(**{**s["index"], "path": Path(s["index"]["path"])}) for s in selection.sources]
        try:
            with self._loader.session(refs) as session:
                by_source = self._search(session, lon, lat, [sid for sid, _ in listed])
        except LoaderError:
            raise TsunamiLookupError("the tsunami search did not complete") from None       # S-1
        if by_source is None:
            return error_section(self.id, "tsunami_response_limit_exceeded")
        sources = [{**self._public[sid], "service_region_relation": rel, "assessed_extent_relation": "unknown",
                    **by_source[sid]} for sid, rel in listed]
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

    @staticmethod
    def _search(session: Any, lon: float, lat: float, sids: list[str]) -> dict[str, dict[str, list]] | None:
        """Inside the session: the candidates, the engine's relation and the attributes, turned into plain
        values. The candidates, the engine's index and the attribute rows die when this returns (still inside
        the session). None: more than MAX_ITEMS listed."""
        found = relation.ComponentIndex(session.candidates(lon, lat)).search(lon, lat, max_features=MAX_ITEMS)
        if found["status"] == relation.LIMIT_EXCEEDED:
            return None
        if not found["complete"]:
            raise TsunamiLookupError("the tsunami search did not complete")
        wanted: dict[str, list[str]] = {}
        for f in found["features"]:
            if f["source_id"] not in sids:
                raise TsunamiLookupError("the tsunami search did not complete")
            wanted.setdefault(f["source_id"], []).append(f["feature_ref"])
        attrs = {sid: session.attributes(sid, refs) for sid, refs in wanted.items()}
        out: dict[str, dict[str, list]] = {sid: {"zones": [], "boundary_contacts": [], "unknowns": []} for sid in sids}
        for f in found["features"]:
            a = attrs[f["source_id"]][f["feature_ref"]]
            if f["evaluation"] == relation.PENDING:
                out[f["source_id"]]["unknowns"].append(
                    {"zone_ref": f["feature_ref"], "reason": f["geometry_state"]["validity"],
                     "invalid_kind": a["kind"], "unknown_level": "L1"})
            else:
                key = "zones" if f["relation"] == relation.INSIDE else "boundary_contacts"
                out[f["source_id"]][key].append(
                    {"zone_ref": f["feature_ref"], "original_class": {"code": None, "label": a["depth_label"]},
                     "source_attribute": a40.DEPTH_ATTRIBUTE})
        return out
