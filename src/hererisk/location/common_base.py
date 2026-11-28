"""The nationwide common base of the hazard providers (Phase 4-N.5 tsunami, shared with flood in 4-N.6).

One per process (the resource budget counts one Location Resolver and one Regional Index Loader:
``conf/common/location-resources.json``): the server builds it once and every provider on it registers its
sources. Contracts: docs/api/location-resolver-contract-v0.1.md (chapters 2-4).

    base = CommonBase(regions_file, admin_index, settings)      # Location Resolver + Loader
    metas = base.register(hazard, sources, refs, columns)       # each index opened and checked once
    found = base.search(hazard, lat, lon, max_features)          # one point, every selected source

``search``:

1. ``LocationResolver.resolve`` (no geometry kept) and ``SourceResolver.select(hazard)``. A selection that is
   not complete raises ``SearchIncomplete`` (contract S-1: never a guess)
2. no selected source -> ``Found(selection, None)`` (the provider answers ``not_available``, S-2)
3. one Loader session on the selected sources' IndexRefs (the registry snapshot; one generation per source):
   candidates -> ``relation.ComponentIndex`` (the official relation, unchanged) -> the attributes of the
   listed components -> plain values (dicts of strings / numbers), all inside the session. Pins, reservation,
   handles and the slot are given back when it ends. A Loader error or an engine failure raises
   ``SearchIncomplete`` (S-1: no partial answer); more than ``max_features`` -> ``Found(..., limit=True)``

Nothing here knows a hazard's meaning: the provider maps the engine's features and their attribute rows to
its own section and applies the status rules.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from hererisk.common.loader import layout
from hererisk.common.loader.control import LoaderError
from hererisk.common.loader.loader import RegionalIndexLoader
from hererisk.common.loader.resources import ResourceSettings
from hererisk.common.polygon import relation
from hererisk.location.admin_index import AdminIndexError
from hererisk.location.resolver import LocationResolver, ResolverLimits
from hererisk.location.source_resolver import (SourceRegistry, SourceRegistryError, SourceResolver, SourceSelection,
                                               entries_from_registrations)

START_DEADLINE_S = 600.0


class BaseError(Exception):
    """The common base could not start (an index, the N03 admin index or a registration is not usable).
    Text for logs only; the provider turns it into its own start-up error."""


class SearchIncomplete(Exception):
    """A point's selection or search did not complete. Fixed message, never shown in a response."""


@dataclass(frozen=True)
class Found:
    selection: SourceSelection
    features: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] | None   # source -> [(feature, attributes)]
    limit: bool = False


class CommonBase:
    def __init__(self, regions_file: Path, admin_index: Path, settings: ResourceSettings) -> None:
        self.settings = settings
        self.loader: RegionalIndexLoader | None = None
        self.resolver: LocationResolver | None = None
        self._entries: list = []
        self._refs: dict[tuple[str, str], layout.IndexRef] = {}
        self._select: SourceResolver | None = None
        self._closed = False
        self._close_lock = threading.Lock()
        self.closes = 0                                     # observable: the base is closed exactly once
        try:
            self.loader = RegionalIndexLoader(settings)
            self.resolver = LocationResolver(admin_index, regions_file=Path(regions_file).expanduser(),
                                             connections=settings.resolver_connections,
                                             limits=ResolverLimits.from_settings(settings))
        except LoaderError as exc:
            self.close()
            raise BaseError(f"loader not usable ({exc.reason})") from None
        except AdminIndexError as exc:
            self.close()
            raise BaseError(f"location data rejected ({exc})") from None
        except BaseException:
            self.close()
            raise

    # --- start-up ---------------------------------------------------------------------------------------
    def register(self, hazard: str, sources: list[Mapping[str, Any]], refs: list[Mapping[str, Any]],
                 columns: Iterable[str]) -> dict[str, dict[str, Any]]:
        """``refs``: exactly one reference (REF_FIELDS, ``path`` a Path) per registered source. Each index is
        opened once through the Loader (SHA-256, layout, format, generation, ``status: complete``) and must have
        the attribute ``columns``; its meta is returned per source for the provider's own checks. The Source
        Resolver's registry is rebuilt with the hazard's entries (start-up only, before any request)."""
        by_sid = {r["source_id"]: r for r in refs}
        if sorted(by_sid) != sorted(s["source_id"] for s in sources) or len(by_sid) != len(refs):
            raise BaseError("the index references do not name exactly the registered sources")
        metas = {}
        deadline = time.monotonic() + START_DEADLINE_S
        try:
            for s in sources:
                ref = layout.IndexRef(**by_sid[s["source_id"]])
                metas[ref.source_id] = self._check_index(ref, set(columns), deadline)
                self._refs[(hazard, ref.source_id)] = ref
            indexes = {sid: {k: str(r[k]) for k in layout.REF_FIELDS} for sid, r in by_sid.items()}
            self._entries = [e for e in self._entries if e.hazard != hazard] + \
                entries_from_registrations(hazard, sources, indexes)
            self._select = SourceResolver(SourceRegistry(self._entries), self.resolver)
        except LoaderError as exc:
            raise BaseError(f"index rejected ({exc.reason})") from None
        except SourceRegistryError as exc:
            raise BaseError(f"registration rejected ({exc})") from None
        return metas

    def _check_index(self, ref: layout.IndexRef, columns: set[str], deadline: float) -> dict[str, Any]:
        h = self.loader.acquire_handle(ref, deadline)
        try:
            conn = self.loader.pool.acquire(h, self.settings.open_wait_s)
            try:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(attributes)")}
            finally:
                self.loader.pool.release(h, conn)
            if not columns <= cols:
                raise BaseError("an index lacks the attribute columns")
            meta = dict(h.meta)
        finally:
            self.loader.release_handle(h)
        if meta.get("publish_state") != layout.PUBLISH_STATE:
            raise BaseError("an index has an unexpected publish state")
        return meta

    def close(self) -> None:
        """Closes the Loader and the Location Resolver once (the owner calls it: the server for a shared base,
        the provider for its own). Later calls do nothing."""
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            self.closes += 1
        if self.loader is not None:
            self.loader.close()
        if self.resolver is not None:
            self.resolver.close()

    def stats(self) -> dict[str, Any]:
        return {"loader": self.loader.stats(), "resolver_reserved_bytes": self.resolver._budget.used}

    # --- per point --------------------------------------------------------------------------------------
    def select(self, hazard: str, lat: float, lon: float) -> SourceSelection:
        return self._select.select(hazard, self.resolver.resolve(lat, lon))

    def search(self, hazard: str, lat: float, lon: float, *, max_features: int) -> Found:
        selection = self.select(hazard, lat, lon)
        if not selection.complete:
            raise SearchIncomplete("the source selection did not complete")
        if not selection.sources:
            return Found(selection, None)
        refs = [layout.IndexRef(**{**s["index"], "path": Path(s["index"]["path"])}) for s in selection.sources]
        sids = [s["source_id"] for s in selection.sources]
        try:
            with self.loader.session(refs) as session:
                features = _search(session, lon, lat, sids, max_features)
        except LoaderError:
            raise SearchIncomplete("a source search did not complete") from None
        return Found(selection, features, limit=features is None)


def _search(session: Any, lon: float, lat: float, sids: list[str],
            max_features: int) -> dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] | None:
    """Inside the session: candidates, the engine's relation, the attributes, as plain values. The candidates,
    the engine's index and the attribute rows die when this returns (still inside the session)."""
    found = relation.ComponentIndex(session.candidates(lon, lat)).search(lon, lat, max_features=max_features)
    if found["status"] == relation.LIMIT_EXCEEDED:
        return None
    if not found["complete"]:
        raise SearchIncomplete("a source search did not complete")
    wanted: dict[str, list[str]] = {}
    for f in found["features"]:
        if f["source_id"] not in sids:
            raise SearchIncomplete("a source search did not complete")
        wanted.setdefault(f["source_id"], []).append(f["feature_ref"])
    attrs = {sid: session.attributes(sid, refs) for sid, refs in wanted.items()}
    out: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {sid: [] for sid in sids}
    for f in found["features"]:                        # engine order: source order, then feature_ref
        out[f["source_id"]].append((f, attrs[f["source_id"]][f["feature_ref"]]))
    return out
