"""Resource settings of the Location API's index reading (Phase 4-N.4, design chapter 15, 9.3-9.5).

Definitions, types, ranges and defaults: ``conf/common/location-resources.json`` (checked against its
schema by the common Configuration Manager). Per-environment values: a file under ``env/`` (only the
items the definition marks ``env: true``; a real environment file is not tracked by Git, samples are).
Resolved once at start and frozen (basic architecture 6.2); a request never overrides them.

The start-up check (``ResourceSettings.check``, MB-7) refuses a set of values that breaks

    M_base + C_hazard + C_admin + S_sqlite + R_transient + F  <=  B_process  <=  L_container x r

with ``S_sqlite = max_connections x (sqlite_cache_kib x 1024 + per-connection fixed bytes)`` (the process
total, not indexes x connections), or a wait not shorter than the request deadline. The per-index check
``k x largest component WKB + fixed <= R_transient`` is done when an index is opened (the Loader refuses
an index it could never search).
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Mapping

from hererisk.common.config import (ConfigurationError, ConfigurationManager, load_validated_json, parse_strict_json,
                                    read_limited, thaw)

REQUEST_TIMEOUT_S = 2.0          # Location API chapter 7 (Orchestrator deadline): a contract value, not a setting

ITEM_FIELDS = {   # definition item -> ResourceSettings field
    "memory.container_limit_bytes": "container_limit_bytes",
    "memory.headroom_ratio": "headroom_ratio",
    "memory.process_budget_bytes": "process_budget_bytes",
    "memory.base_bytes": "base_bytes",
    "memory.fragmentation_bytes": "fragmentation_bytes",
    "loader.geometry_cache_bytes": "geometry_cache_bytes",
    "resolver.reserved_bytes": "resolver_reserved_bytes",
    "loader.max_connections": "max_connections",
    "loader.sqlite_cache_kib": "sqlite_cache_kib",
    "loader.connection_fixed_bytes": "connection_fixed_bytes",
    "search.transient_budget_bytes": "transient_budget_bytes",
    "search.expansion_factor": "expansion_factor",
    "search.expansion_fixed_bytes": "expansion_fixed_bytes",
    "search.max_concurrent": "max_concurrent",
    "search.acquire_wait_s": "acquire_wait_s",
    "search.max_candidates": "max_candidates",
    "search.max_candidate_wkb_bytes": "max_candidate_wkb_bytes",
    "loader.max_open_indexes": "max_open_indexes",
    "loader.max_concurrent_opens": "max_concurrent_opens",
    "loader.open_wait_s": "open_wait_s",
    "loader.idle_close_s": "idle_close_s",
}


class ResourceSettingsError(ConfigurationError):
    """The resource settings are invalid or do not fit the memory budget (the process does not start)."""


@dataclass(frozen=True)
class ResourceSettings:
    container_limit_bytes: int        # L_container (env; equals the Compose mem_limit)
    headroom_ratio: float             # r
    process_budget_bytes: int         # B_process
    base_bytes: int                   # M_base (measured, MB-1)
    fragmentation_bytes: int          # F (measured, MB-5)
    geometry_cache_bytes: int         # C_hazard (estimated expanded bytes)
    resolver_reserved_bytes: int      # C_admin: the Location Resolver's bound (no cache; its connections)
    max_connections: int              # process-wide SQLite connections of the Loader
    sqlite_cache_kib: int             # page cache per connection (PRAGMA cache_size = -KiB)
    connection_fixed_bytes: int       # measured fixed memory per open connection (MB-4)
    transient_budget_bytes: int       # R_transient (the reservation pool)
    expansion_factor: float           # k: expanded bytes per WKB byte (MB-2 maximum)
    expansion_fixed_bytes: int        # fixed bytes per candidate (geometry object, engine entry, result)
    max_concurrent: int               # concurrent searches (CPU)
    acquire_wait_s: float             # wait for a search slot / reservation / connection
    max_candidates: int               # candidate components per point and search (all sources)
    max_candidate_wkb_bytes: int      # WKB bytes of the candidates per point and search
    max_open_indexes: int             # open index handles
    max_concurrent_opens: int
    open_wait_s: float
    idle_close_s: float
    request_timeout_s: float = REQUEST_TIMEOUT_S

    @property
    def sqlite_bytes(self) -> int:
        return self.max_connections * (self.sqlite_cache_kib * 1024 + self.connection_fixed_bytes)

    def expanded_bytes(self, wkb_bytes: int) -> int:
        """Reservation / cache cost of one parsed component (an upper estimate, never the WKB size)."""
        return int(self.expansion_factor * wkb_bytes) + self.expansion_fixed_bytes

    def budget(self) -> dict[str, int]:
        terms = {"M_base": self.base_bytes, "C_hazard": self.geometry_cache_bytes,
                 "C_admin": self.resolver_reserved_bytes, "S_sqlite": self.sqlite_bytes,
                 "R_transient": self.transient_budget_bytes, "F": self.fragmentation_bytes}
        return {**terms, "sum": sum(terms.values()), "B_process": self.process_budget_bytes,
                "L_container_x_r": int(self.container_limit_bytes * self.headroom_ratio)}

    def check(self) -> None:
        b = self.budget()
        problems = []
        if b["sum"] > self.process_budget_bytes:
            problems.append("budget_terms_exceed_process_budget")
        if self.process_budget_bytes > b["L_container_x_r"]:
            problems.append("process_budget_exceeds_container_limit_x_headroom")
        if self.acquire_wait_s >= self.request_timeout_s or self.open_wait_s >= self.request_timeout_s:
            problems.append("wait_not_shorter_than_request_timeout")
        if self.expansion_factor < 1.0:
            problems.append("expansion_factor_below_one")
        if problems:
            raise ResourceSettingsError("resource settings refused: " + ", ".join(problems))


def _definitions(snapshot_data: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    items = thaw(snapshot_data)["items"]
    if set(items) != set(ITEM_FIELDS):
        raise ResourceSettingsError("the resource definition items do not match this code")
    return items


def _value(name: str, d: Mapping[str, Any], v: Any) -> Any:
    if d["type"] == "integer":
        ok = type(v) is int
    else:
        ok = type(v) in (int, float)
        v = float(v) if ok else v
    if not ok or v < d["minimum"] or ("maximum" in d and v > d["maximum"]):
        raise ResourceSettingsError(f"resource value out of range: {name}")
    return v


def resolve(definitions: Mapping[str, Any], env_values: Mapping[str, Any] | None = None) -> ResourceSettings:
    """Defaults of the definition, then the environment's values (only ``env: true`` items), then checked."""
    items = _definitions(definitions)
    values = {}
    for name, d in items.items():
        values[name] = _value(name, d, d["default"])
    for name, v in (env_values or {}).items():
        d = items.get(name)
        if d is None:
            raise ResourceSettingsError("unknown resource item in the environment file")
        if not d.get("env"):
            raise ResourceSettingsError(f"resource item not settable by the environment: {name}")
        values[name] = _value(name, d, v)
    s = ResourceSettings(**{ITEM_FIELDS[k]: v for k, v in values.items()})
    s.check()
    return s


def load(repo_root: Path, env_file: Path | None = None) -> ResourceSettings:
    """Reads ``conf/common/location-resources.json`` (schema-checked) and the optional environment file."""
    root = Path(repo_root)
    snap = ConfigurationManager(root, root).load("common", "common", "location-resources")
    env_values = None
    if env_file is not None:
        schema = parse_strict_json(read_limited(root / "conf" / "common" / "location-resources-env.schema.json"))
        _, doc = load_validated_json(Path(env_file), schema)
        env_values = doc["values"]
    return resolve(snap.data, env_values)


def as_items(s: ResourceSettings) -> dict[str, Any]:
    back = {v: k for k, v in ITEM_FIELDS.items()}
    return {back[f.name]: getattr(s, f.name) for f in fields(s) if f.name in back}
