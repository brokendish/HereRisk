"""The address provider's N03 municipality decision through the common Location Resolver (Phase 4-N.7).

``ResolverMunicipalities`` answers what ``MlitAddressProvider`` asks of ``N03Municipalities`` (``files``,
``names``, ``meta``, ``is_unassigned``, ``locate``) with the Location Resolver of the process's common base
(the N03 admin index: SQLite + R-tree, nothing loaded at start but the names), instead of loading and merging
every registered prefecture's N03 polygons in memory. The address text (位置参照情報) stays in the address
provider.

``locate(lat, lon)`` maps the resolver's states (same 10 m tolerance and rules, compared on 57,000 points in
Phase 4-N.2 / 4-N.4.5):

    inside (one municipality)                       -> ("inside", code)
    near_boundary                                   -> ("ambiguous", [codes])   every area within 10 m
    outside_admin_area / outside_registered_area    -> ("outside", None)
    failed (busy, memory_limit, read_failed, ...)   -> raises MunicipalityLookupError: the orchestrator
                                                       answers provider_failed, never a guessed address
"""

from __future__ import annotations

from typing import Any

from hererisk.location.n03_municipality import UNASSIGNED_CODE_SUFFIX
from hererisk.location.resolver import FAILED, INSIDE, NEAR, LocationResolver


class MunicipalityLookupError(Exception):
    """The Location Resolver could not decide the point. Fixed message, never shown in a response."""


class ResolverMunicipalities:
    def __init__(self, resolver: LocationResolver) -> None:
        self._resolver = resolver
        self.names, counts = resolver.municipality_names()
        self.files: dict[str, dict[str, Any]] = {
            pref: {"file": f["file"], "prefecture_code": pref, "features": counts.get(pref, 0),
                   "reference_date": f["reference_date"]}
            for pref, f in resolver.meta["files"].items()}
        self.meta = next(iter(self.files.values())) if len(self.files) == 1 else {"files": list(self.files.values())}

    def is_unassigned(self, code: str) -> bool:
        return code.endswith(UNASSIGNED_CODE_SUFFIX)

    def locate(self, lat: float, lon: float) -> tuple[str, Any]:
        loc = self._resolver.resolve(lat, lon)
        if loc.status == FAILED:
            raise MunicipalityLookupError("the municipality could not be decided")
        if loc.status == INSIDE:
            return "inside", loc.municipalities[0]["code"]
        if loc.status == NEAR:
            return "ambiguous", sorted(m["code"] for m in loc.municipalities)
        return "outside", None
