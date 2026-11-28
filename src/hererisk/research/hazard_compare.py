"""Phase 4-N.5 / 4-N.6 check: a service hazard provider (common base, v0.2 through the Loader) against its v0.1
reference provider (``hererisk.tsunami.reference_v01`` / ``hererisk.flood.reference_v01``: whole-file index,
N03-union service regions).

    python -m hererisk.research.hazard_compare --hazard tsunami|flood --regions <regions> \
        --admin-index <admin.sqlite> --index-refs <refs.json> --v01-index <v0.1 index> \
        [--baseline <flood-local-analysis-* dir>] [--per-kind 3000] [--threads 8] [--resources-env <json>] \
        [--transient-mib N] [--report-dir DIR]
    python -m hererisk.research.hazard_compare api --hazard tsunami|flood --regions <regions> --admin-index <a> \
        --flood-index-refs <refs> --tsunami-index-refs <refs> --v01-index <v0.1 index of --hazard> [--per-kind 500]

Points: ``resolver_compare.points`` (N03 vertices and points 5 / 9.9 / 10.1 / 15 m beside N03 edges, uniform,
tsunami zone vertices / box centres for tsunami) plus the N03 micro-gaps (``source_compare.gap_points``) and,
for flood, vertices and box centres of components of the v0.1 index (pending ones included). At each point both
sections are compared whole (JSON). A difference is accepted only with a stated cause, and only when every
zone / boundary contact / unknown of every source is the same (the engine's answer is the reference):

* ``o14_source_micro_gap``: the service region relation is ``boundary`` (N03 admin index, ADR-003) where the
  N03 union said ``inside``, at a source micro-gap of N03 (``resolver_compare.MicroGap``)
* ``sr8_missing_forces_boundary``: a candidate prefecture has no source of the hazard (contract SR-8): the
  section is a region boundary where the reference said inside

Anything else (another difference, a provider error) is ``UNCLASSIFIED`` / ``PROVIDER_ERROR`` and the exit
status is 1. Also measured: lookup times (cache on, and a pass with the geometry cache off), a parallel pass
(busy answers are counted apart from the sequential comparison), RSS, the Loader's counters and what is left
after the provider closes. ``--transient-mib`` overrides ``search.transient_budget_bytes`` for a verification
run only (never a setting). Research only.
"""

from __future__ import annotations

import concurrent.futures as cf
import dataclasses
import json
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import shapely

from hererisk.common.loader import resources
from hererisk.research.loader_measure import mem

HAZARDS = {"tsunami": ("hererisk.location.tsunami_provider", "TsunamiProvider", "hererisk.tsunami.reference_v01",
                       "ReferenceTsunamiProviderV01", "hererisk.tsunami.registry", "load_tsunami_sources"),
           "flood": ("hererisk.location.flood_provider", "FloodProvider", "hererisk.flood.reference_v01",
                     "ReferenceFloodProviderV01", "hererisk.flood.registry", "load_flood_sources")}


def _classes(hazard: str):
    import importlib
    m, c, rm, rc, gm, gf = HAZARDS[hazard]
    return (getattr(importlib.import_module(m), c), getattr(importlib.import_module(rm), rc),
            getattr(importlib.import_module(gm), gf))


def flood_points(v01_index: Path, per_kind: int) -> list[tuple]:
    """Vertices and bounding-box centres / corners of components of the v0.1 flood index (every pending one)."""
    import random
    import sqlite3
    rnd = random.Random(20261128)
    db = sqlite3.connect(f"file:{v01_index}?mode=ro", uri=True)
    pend = db.execute("SELECT minx, miny, maxx, maxy, wkb FROM components WHERE usable = 0").fetchall()
    ids = [r[0] for r in db.execute("SELECT rowid FROM components WHERE usable = 1")]
    pts = []
    for minx, miny, maxx, maxy, _ in pend:
        pts += [((minx + maxx) / 2, (miny + maxy) / 2, "flood_pending_box_centre"), (minx, maxy, "flood_pending_box_corner")]
    for rid in rnd.sample(ids, min(per_kind, len(ids))):
        minx, miny, maxx, maxy, wkb = db.execute("SELECT minx, miny, maxx, maxy, wkb FROM components WHERE rowid = ?",
                                                 (rid,)).fetchone()
        c = shapely.from_wkb(wkb).exterior.coords
        pts += [(*c[rnd.randrange(len(c) - 1)], "flood_vertex"), ((minx + maxx) / 2, (miny + maxy) / 2, "flood_box_centre")]
    db.close()
    return pts
from hererisk.research.resolver_compare import MicroGap, points
from hererisk.research.source_compare import gap_points

REPO = Path(__file__).resolve().parents[3]
CONTENT = ("zones", "boundary_contacts", "unknowns")


def _stats(v: list[float]) -> dict[str, float] | None:
    if not v:
        return None
    s = sorted(v)
    return {"n": len(s), "median": round(statistics.median(s), 3), "p95": round(s[int(0.95 * (len(s) - 1))], 3),
            "p99": round(s[int(0.99 * (len(s) - 1))], 3), "max": round(s[-1], 3)}


def _content(section: dict[str, Any]) -> list:
    return [(s["source_id"], [s[k] for k in CONTENT]) for s in section.get("sources") or []]


def classify(new: dict[str, Any], ref: dict[str, Any], sel: Any, gaps: MicroGap, prefs: dict[str, set], x: float,
             y: float, tol: float) -> str:
    if _content(new) != _content(ref):
        return "UNCLASSIFIED"
    got = [(s["source_id"], s["service_region_relation"]) for s in new.get("sources") or []]
    want = [(s["source_id"], s["service_region_relation"]) for s in ref.get("sources") or []]
    if [g[0] for g in got] != [w[0] for w in want]:
        return "UNCLASSIFIED"
    rel_diff = [(g, w) for g, w in zip(got, want) if g[1] != w[1]]
    if rel_diff and all(g[1] == "boundary" and w[1] == "inside" and gaps(prefs[g[0]], x, y, tol) for g, w in rel_diff):
        return "o14_source_micro_gap"
    if not rel_diff and sel.missing and new.get("region_state") == "region_boundary" and ref.get("region_state") == "inside":
        return "sr8_missing_forces_boundary"
    return "UNCLASSIFIED"


def run(regions: Path, admin_index: Path, index_refs: Path, v01_index: Path, baseline: Path | None, per_kind: int,
        threads: int, resources_env: Path | None, log=lambda m: None, hazard: str = "tsunami",
        transient_mib: int | None = None) -> dict[str, Any]:
    from hererisk.location.resolver import tolerance_deg
    TsunamiProvider, ReferenceTsunamiProviderV01, load_tsunami_sources = _classes(hazard)   # names kept: any hazard
    TsunamiIndexError = Exception
    out: dict[str, Any] = {"hazard": hazard, "started_at": datetime.now(timezone.utc).isoformat(), "mem": {"start": mem()}}
    settings = resources.load(REPO, resources_env)
    if transient_mib:
        settings = dataclasses.replace(settings, transient_budget_bytes=transient_mib << 20)   # verification only
        out["transient_override_mib"] = transient_mib
    out["settings"] = resources.as_items(settings)
    t = time.perf_counter()
    new = TsunamiProvider(regions, index_refs, admin_index, settings=settings)
    out["service_start_s"] = round(time.perf_counter() - t, 3)
    out["mem"]["after_service_start"] = mem()
    out["service_meta"] = new.meta
    out["loader_after_start"] = new.stats()["loader"]
    log("points")
    pts = points(regions, baseline, v01_index if hazard == "tsunami" else None, per_kind) + gap_points(regions)
    if hazard == "flood":
        pts += flood_points(v01_index, per_kind)
    out["mem"]["after_points"] = mem()
    log("reference")
    t = time.perf_counter()
    ref = ReferenceTsunamiProviderV01(regions, v01_index)
    out["reference_start_s"] = round(time.perf_counter() - t, 3)
    out["mem"]["after_reference_start"] = mem()
    gaps = MicroGap(regions)
    prefs = {s["source_id"]: set(s["service_prefectures"]) for s in load_tsunami_sources(regions)}
    checks, diffs, kinds, statuses = Counter(), [], Counter(), Counter()
    ms_new: dict[str, list[float]] = {}
    ms_ref: list[float] = []
    sequential = []
    log(f"{len(pts)} points: sequential")
    for x, y, kind in pts:
        kinds[kind] += 1
        t = time.perf_counter()
        try:
            a = new.lookup(y, x)
        except TsunamiIndexError as exc:
            checks[f"PROVIDER_ERROR:{type(exc).__name__}"] += 1
            sequential.append(None)
            diffs.append({"kind": kind, "lon": x, "lat": y, "class": "PROVIDER_ERROR"})
            continue
        group = "boundary" if kind.endswith(("_vertex", "m")) or kind.startswith("micro_gap") else "other"
        ms_new.setdefault(group, []).append((time.perf_counter() - t) * 1000)
        t = time.perf_counter()
        b = ref.lookup(y, x)
        ms_ref.append((time.perf_counter() - t) * 1000)
        sequential.append(a)
        statuses[a["status"]] += 1
        if a == b:
            checks["section_equal"] += 1
            continue
        sel = new._select.select(hazard, new._resolver.resolve(y, x))
        cls = classify(a, b, sel, gaps, prefs, x, y, tolerance_deg(y))
        checks[f"section_differs:{cls}"] += 1
        diffs.append({"kind": kind, "lon": x, "lat": y, "class": cls, "service": {k: a.get(k) for k in ("status", "region_state")},
                      "reference": {k: b.get(k) for k in ("status", "region_state")},
                      "relations": [[s["source_id"], s["service_region_relation"]] for s in a.get("sources") or []],
                      "reference_relations": [[s["source_id"], s["service_region_relation"]] for s in b.get("sources") or []],
                      "missing": [m["prefecture_code"] for m in sel.missing]})
    out["mem"]["after_sequential"] = mem()
    out["loader_after_sequential"] = new.stats()["loader"]
    del ref
    log("parallel")
    sample = list(zip(pts, sequential))[: min(8000, len(pts))]

    def call(item):
        (x, y, _), want = item
        try:
            got = new.lookup(y, x)
        except TsunamiIndexError:
            return "error"
        return "same" if got == want else "DIFFERENT"
    t = time.perf_counter()
    with cf.ThreadPoolExecutor(max_workers=threads) as pool:
        par = Counter(pool.map(call, sample))
    out["parallel"] = {"threads": threads, "points": len(sample), "answers": dict(par),
                       "error_rate": round(par.get("error", 0) / len(sample), 4) if sample else None,
                       "seconds": round(time.perf_counter() - t, 2), "loader": new.stats()["loader"]}
    if par.get("DIFFERENT"):
        checks["PARALLEL_DIFFERENT"] += par["DIFFERENT"]
    out["mem"]["after_parallel"] = mem()
    loader = new._loader
    out["after_requests"] = {"transient_used": loader.budget.used, "handle_refs": [h["refs"] for h in loader.handles()],
                             "resolver_reserved": new._resolver._budget.used,
                             "pinned": sum(1 for k in list(loader.cache._entries) if loader.cache.pins(k))}
    new.close()
    out["after_close"] = {"handles": len(loader.handles()), "connections_open": loader.pool.total}
    log("cache off")
    off = TsunamiProvider(regions, index_refs, admin_index, settings=dataclasses.replace(settings, geometry_cache_bytes=0))
    ms_off = []
    errors_off = 0
    for (x, y, kind), want in list(zip(pts, sequential))[:5000]:
        t = time.perf_counter()
        try:
            got = off.lookup(y, x)
        except TsunamiIndexError:
            errors_off += 1
            continue
        ms_off.append((time.perf_counter() - t) * 1000)
        if got != want:
            checks["CACHE_OFF_DIFFERENT"] += 1
    out["cache_off"] = {"points": len(ms_off) + errors_off, "errors": errors_off, "lookup_ms": _stats(ms_off),
                        "loader": off.stats()["loader"]}
    off.close()
    out.update({"points": len(pts), "point_kinds": dict(sorted(kinds.items())), "statuses": dict(statuses),
                "checks": dict(sorted(checks.items())),
                "failed": sorted(k for k in checks if k.split(":")[0].isupper() or k.endswith("UNCLASSIFIED")),
                "differences": diffs, "differences_total": len(diffs),
                "lookup_ms": {"service": {g: _stats(v) for g, v in ms_new.items()}, "reference": _stats(ms_ref)},
                "shapely": shapely.__version__, "geos": shapely.geos_version_string})
    out["mem"]["end"] = mem()
    return out


def api(regions: Path, admin_index: Path, tsunami_refs: Path, flood_refs: Path, v01_index: Path, per_kind: int,
        resources_env: Path | None, log=lambda m: None, hazard: str = "tsunami") -> dict[str, Any]:
    """The Location API with the tsunami section (common base) against the same API without it and against
    the v0.1 reference section: HTTP status, JSON contract (the orchestrator's ``check_section``), the other
    sections unchanged, the tsunami section equal to the reference (or a classified difference)."""
    from hererisk.location import server as location_server
    from hererisk.location.model import check_section
    from hererisk.location.resolver import tolerance_deg
    _, ReferenceTsunamiProviderV01, load_tsunami_sources = _classes(hazard)
    log("servers")
    on = location_server.build_server("127.0.0.1", 0, address_regions=regions, flood_index_refs=flood_refs,
                                      tsunami_index_refs=tsunami_refs, admin_index=admin_index,
                                      resources_env=resources_env)
    other = {"flood_index_refs": flood_refs} if hazard == "tsunami" else {"tsunami_index_refs": tsunami_refs}
    off = location_server.build_server("127.0.0.1", 0, address_regions=regions, admin_index=admin_index,
                                       resources_env=resources_env, **other)
    ref = ReferenceTsunamiProviderV01(regions, v01_index)
    provider = on.location_api._orchestrator._providers[hazard]
    gaps = MicroGap(regions)
    prefs = {s["source_id"]: set(s["service_prefectures"]) for s in load_tsunami_sources(regions)}
    pts = points(regions, None, v01_index if hazard == "tsunami" else None, per_kind)
    if hazard == "flood":
        pts += flood_points(v01_index, per_kind)
    checks, diffs = Counter(), []
    log(f"{len(pts)} points")
    try:
        for x, y, kind in pts:
            ra = on.location_api.handle("GET", "/api/v1/location", f"lat={y!r}&lon={x!r}")
            rb = off.location_api.handle("GET", "/api/v1/location", f"lat={y!r}&lon={x!r}")
            checks[f"http_{ra.status}"] += 1
            if ra.status != 200 or rb.status != 200:
                checks["HTTP_NOT_200"] += 1
                continue
            a, b = ra.json(), rb.json()
            same_other = all(a[k] == b[k] for k in ("address", "elevation")) and \
                all(a["hazards"][h] == b["hazards"][h] for h in a["hazards"] if h != hazard)
            checks["other_sections_equal" if same_other else "OTHER_SECTIONS_DIFFER"] += 1
            t = a["hazards"][hazard]
            checks[f"tsunami_status:{t['status']}"] += 1
            if t["status"] == "error":
                checks[f"TSUNAMI_ERROR:{t['error']['code']}"] += 1
                continue
            want = check_section("hazard", ref.id, ref.lookup(y, x), allow_synthetic=False)   # as the orchestrator does
            if t == want:
                checks["tsunami_equal_reference"] += 1
                continue
            sel = provider._select.select(hazard, provider._resolver.resolve(y, x))
            cls = classify(t, want, sel, gaps, prefs, x, y, tolerance_deg(y))
            checks[f"tsunami_differs:{cls}"] += 1
            diffs.append({"kind": kind, "lon": x, "lat": y, "class": cls, "status": t["status"], "reference": want["status"]})
    finally:
        on.server_close()
        off.server_close()
        provider._base.close()
    return {"hazard": hazard, "points": len(pts), "checks": dict(sorted(checks.items())), "differences": diffs,
            "failed": sorted(k for k in checks if k.split(":")[0].isupper() or k.endswith("UNCLASSIFIED"))}


def main(argv: list[str] | None = None) -> int:
    import argparse
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["api"]:
        q = argparse.ArgumentParser(prog="python -m hererisk.research.hazard_compare api")
        q.add_argument("--hazard", choices=sorted(HAZARDS), default="tsunami")
        for a in ("--regions", "--admin-index", "--flood-index-refs", "--tsunami-index-refs", "--v01-index"):
            q.add_argument(a, type=Path, required=True)
        q.add_argument("--per-kind", type=int, default=500)
        q.add_argument("--resources-env", type=Path)
        a = q.parse_args(argv[1:])
        out = api(a.regions, a.admin_index, a.tsunami_index_refs, a.flood_index_refs, a.v01_index, a.per_kind,
                  a.resources_env, log=lambda m: sys.stderr.write(f"hazard compare api: {m}\n"), hazard=a.hazard)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 1 if out["failed"] else 0
    p = argparse.ArgumentParser(prog="python -m hererisk.research.hazard_compare")
    p.add_argument("--hazard", choices=sorted(HAZARDS), default="tsunami")
    for a in ("--regions", "--admin-index", "--index-refs", "--v01-index"):
        p.add_argument(a, type=Path, required=True)
    p.add_argument("--baseline", type=Path)
    p.add_argument("--per-kind", type=int, default=3000)
    p.add_argument("--threads", type=int, default=8)
    p.add_argument("--resources-env", type=Path)
    p.add_argument("--transient-mib", type=int, help="verification only: override search.transient_budget_bytes")
    p.add_argument("--report-dir", type=Path)
    args = p.parse_args(argv)
    out = run(args.regions, args.admin_index, args.index_refs, args.v01_index, args.baseline, args.per_kind,
              args.threads, args.resources_env, log=lambda m: sys.stderr.write(f"hazard compare: {m}\n"),
              hazard=args.hazard, transient_mib=args.transient_mib)
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if args.report_dir:
        d = Path(args.report_dir) / f"{args.hazard}-compare-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
        d.mkdir(parents=True)
        (d / "summary.json").write_text(text + "\n", encoding="utf-8")
        sys.stderr.write(f"hazard compare: report {d}\n")
    print(text)
    return 1 if out["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
