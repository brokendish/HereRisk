"""Phase 4-N.2 check: the Location Resolver against the existing in-memory N03 decisions.

    python -m hererisk.research.resolver_compare --regions <regions.json> --admin-index <admin.sqlite>
        [--baseline <flood-local-analysis-* dir>] [--tsunami-index <t.sqlite>] [--per-kind 3000]
        [--threads 8,32] [--report-dir DIR] [--reserved-mib N] [--allow-resource-refusals]

Exit status (Phase 4-N.4.5, V-N2-R2 R2-M01): 0 only when every check passed. A failure of ``resolve`` or of
``region_relation`` is counted per stage and reason. By default the run requires **no failure at all**: one
failure of any reason exits non-zero. ``--allow-resource-refusals`` accepts the expected resource refusals
(``RESOURCE_REFUSALS``: memory_limit, too_many_candidates, candidate_bytes_exceeded) in the sequential pass;
any other reason (busy, complexity_timeout, memory, read_failed, ...) is unexpected and always exits non-zero.
An unclassified difference always exits non-zero. Every failure (stage, reason, coordinates, prefecture set)
is written to ``failures.jsonl`` in the report directory (no cap); the unexpected ones are listed in full in
the summary as well.

References (unchanged code, memory-resident): ``N03Municipalities.locate`` (address) and the providers'
``_Region.relation`` (flood: ``location.flood_provider._Region``, tsunami: ``location.tsunami_provider._Region``)
for every single prefecture and for every pair of registered prefectures. Points: the Phase 4-C flood
points, tsunami zone vertices and box centres (if a tsunami index is given), N03 vertices and points 5 m,
9.9 m, 10.1 m and 15 m beside N03 edges on both sides (border edges between prefectures first), and
uniform points over the registered area's box. Differences are listed with their distances to the
boundaries so they can be classified. Research only; nothing is adopted.
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import math
import platform
import random
import resource
import sqlite3
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from typing import Any

import shapely

from hererisk.location.address_regions import load_regions
from hererisk.location.n03_municipality import N03Municipalities, _read_file
from hererisk.location.resolver import INSIDE, NEAR, LocationResolver, ResolverFailed, tolerance_deg


def _rss() -> int:
    v = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(v if platform.system() == "Darwin" else v * 1024)


def _cur_rss() -> int | None:
    try:
        for line in open("/proc/self/status"):
            if line.startswith("VmRSS"):
                return int(line.split()[1]) * 1024
    except OSError:
        return None
    return None


def _stats(v: list[float]) -> dict[str, float] | None:
    if not v:
        return None
    s = sorted(v)
    return {"n": len(s), "median": round(statistics.median(s), 4), "p95": round(s[int(0.95 * (len(s) - 1))], 4),
            "max": round(s[-1], 4)}


def expected_locate(state: str, value: Any) -> tuple:
    return (state, value if state != "ambiguous" else tuple(value))


def got_locate(loc) -> tuple:
    if loc.status == INSIDE:
        return ("inside", loc.municipalities[0]["code"])
    if loc.status == NEAR:
        return ("ambiguous", tuple(m["code"] for m in loc.municipalities))
    return ("outside", None)


MICRO_GAP_M2 = 1.0
RESOURCE_REFUSALS = frozenset({"memory_limit", "too_many_candidates", "candidate_bytes_exceeded"})


def classify_failure(reason: str | None, allow_resource_refusals: bool) -> str:
    """``resource_refusal_allowed`` / ``resource_refusal_not_allowed`` / ``unexpected``."""
    if reason in RESOURCE_REFUSALS:
        return "resource_refusal_allowed" if allow_resource_refusals else "resource_refusal_not_allowed"
    return "unexpected"


class MicroGap:
    """ADR-003 ``source_micro_gap``, from the source features only (not the resolver's decision): within
    ``box_tol`` tolerances around the point, every part of the box left uncovered by the registered N03
    features of the set that lies within the tolerance of the point is smaller than ``MICRO_GAP_M2`` (and
    there is at least one). A real outside (sea, another prefecture) is far larger than 1 m2 in that box;
    a sliver between neighbours (closed or opening farther away) is not."""

    def __init__(self, regions: Path, box_tol: float = 3.0) -> None:
        self.box_tol = box_tol
        self.feats = {r["prefecture_code"]: [g for _, g, _ in _read_file(r["address_n03"], r["prefecture_code"])[1]]
                      for r in load_regions(regions)}
        self.trees = {p: shapely.STRtree(g) for p, g in self.feats.items()}

    def __call__(self, prefecture_set, x: float, y: float, tol: float) -> bool:
        r = self.box_tol * tol
        box = shapely.box(x - r, y - r, x + r, y + r)
        feats = [self.feats[p][int(i)] for p in prefecture_set if p in self.trees for i in self.trees[p].query(box)]
        if not feats:
            return False
        uncovered = box.difference(shapely.union_all(feats))
        pt = shapely.Point(x, y)
        k = 111320.0 ** 2 * math.cos(math.radians(y))
        near = [q for q in getattr(uncovered, "geoms", [uncovered]) if not q.is_empty and q.distance(pt) <= tol]
        return bool(near) and all(q.area * k < MICRO_GAP_M2 for q in near)


def points(regions: Path, baseline: Path | None, tsunami_index: Path | None, per_kind: int) -> list[tuple]:
    rnd = random.Random(20261103)
    pts: list[tuple] = []
    if baseline:
        pts += [(p["lon"], p["lat"], "flood_points") for p in
                (json.loads(line) for line in (Path(baseline) / "points.jsonl").read_text("utf-8").splitlines() if line.strip())]
    if tsunami_index:
        db = sqlite3.connect(f"file:{tsunami_index}?mode=ro", uri=True)
        rows = db.execute("SELECT minx, miny, maxx, maxy, wkb FROM components").fetchall()
        db.close()
        for minx, miny, maxx, maxy, wkb in rnd.sample(rows, min(per_kind // 2, len(rows))):
            pts.append(((minx + maxx) / 2, (miny + maxy) / 2, "tsunami_box_centre"))
            c = shapely.from_wkb(wkb).exterior.coords
            pts.append((*c[rnd.randrange(len(c) - 1)], "tsunami_vertex"))
    regs = load_regions(regions)
    by_pref = {r["prefecture_code"]: [g for _, g, _ in _read_file(r["address_n03"], r["prefecture_code"])[1]] for r in regs}
    rings = {p: [list(r.coords) for g in gs for poly in getattr(g, "geoms", [g]) for r in [poly.exterior, *poly.interiors]]
             for p, gs in by_pref.items()}
    verts = {p: {v for r in rs for v in r} for p, rs in rings.items()}
    edges = []          # (border, pref, a, b): a border edge has both ends on another prefecture's vertices
    for p, rs in rings.items():
        others = set().union(*(v for q, v in verts.items() if q != p)) if len(verts) > 1 else set()
        for c in rs:
            for a, b in zip(c, c[1:]):
                edges.append((a in others and b in others, p, a, b))
    border = [e for e in edges if e[0]]
    plain = [e for e in edges if not e[0]]
    chosen = rnd.sample(border, min(per_kind, len(border))) + rnd.sample(plain, min(per_kind, len(plain)))
    for is_border, p, (ax, ay), (bx, by) in chosen:
        tag = "border" if is_border else "edge"
        pts.append((ax, ay, f"{tag}_vertex"))
        L = math.hypot(bx - ax, by - ay) or 1.0
        mx, my = (ax + bx) / 2, (ay + by) / 2
        kx = 111320.0 * math.cos(math.radians(my))
        for d_m in (5.0, 9.9, 10.1, 15.0):
            for side in (1, -1):
                # metres on the ground (the tolerance in degrees is on the longitude scale; these straddle it)
                nx, ny = -(by - ay) / L, (bx - ax) / L
                pts.append((mx + side * nx * d_m / kx, my + side * ny * d_m / 111320.0, f"{tag}_{d_m}m"))
    bounds = [g.bounds for gs in by_pref.values() for g in gs]
    minx, miny = min(b[0] for b in bounds), min(b[1] for b in bounds)
    maxx, maxy = max(b[2] for b in bounds), max(b[3] for b in bounds)
    pts += [(rnd.uniform(minx, maxx), rnd.uniform(miny, maxy), "uniform") for _ in range(per_kind)]
    return pts


def run(regions: Path, admin_index: Path, baseline: Path | None, tsunami_index: Path | None, per_kind: int,
        threads: list[int], log=lambda m: None, reserved_mib: int | None = None,
        allow_resource_refusals: bool = False) -> dict[str, Any]:
    from hererisk.location.flood_provider import _Region as FloodRegion
    from hererisk.location.tsunami_provider import _Region as TsunamiRegion
    out: dict[str, Any] = {"started_at": datetime.now(timezone.utc).isoformat(), "rss": {},
                           "acceptance": {"failures_allowed": sorted(RESOURCE_REFUSALS) if allow_resource_refusals
                                          else [], "unclassified_differences_allowed": False}}
    rss = out["rss"]
    rss["start_cur"] = _cur_rss()
    t0 = time.perf_counter()
    limits = None
    if reserved_mib:                                  # C_admin for a verification run (Phase 4-N.4.4)
        import dataclasses
        from hererisk.location.resolver import ResolverLimits
        limits = dataclasses.replace(ResolverLimits(), reserved_bytes=reserved_mib << 20)
    res = LocationResolver(admin_index, regions_file=regions, limits=limits)
    out["resolver_reserved_bytes"] = res.limits.reserved_bytes
    out["resolver_start_s"] = round(time.perf_counter() - t0, 3)
    rss["after_resolver_start_cur"] = _cur_rss()
    log("points")
    pts = points(regions, baseline, tsunami_index, per_kind)
    rss["after_points_cur"] = _cur_rss()
    log("references")
    regs = load_regions(regions)
    prefs = [r["prefecture_code"] for r in regs]
    t0 = time.perf_counter()
    n03 = N03Municipalities([(r["prefecture_code"], r["address_n03"]) for r in regs])
    out["reference_n03_start_s"] = round(time.perf_counter() - t0, 3)
    polys = {r["prefecture_code"]: [g for _, g, _ in _read_file(r["address_n03"], r["prefecture_code"])[1]] for r in regs}
    sets = [frozenset([p]) for p in prefs] + [frozenset(c) for c in combinations(prefs, 2)]
    regions_ref = {s: (FloodRegion([g for p in sorted(s) for g in polys[p]]),
                       TsunamiRegion([g for p in sorted(s) for g in polys[p]])) for s in sets}
    del polys
    gaps = MicroGap(regions)
    log(f"{len(pts)} points: resolver")
    db = sqlite3.connect(f"file:{admin_index}?mode=ro", uri=True)
    views, ms, cands, wkb_bytes = [], [], [], []
    checks, diffs, kinds = Counter(), [], Counter()
    failures: list[dict[str, Any]] = []                # every explicit failure, both stages, never capped
    reasons = {"resolve": Counter(), "region": Counter()}
    for x, y, kind in pts:            # one point at a time: a resolved location holds its candidates' geometry
        tol = tolerance_deg(y)
        q = (x - tol, x + tol, y - tol, y + tol)
        c = db.execute("SELECT count(*), coalesce(sum(length(a.wkb)), 0) FROM area_rtree r JOIN areas a ON a.id = r.id "
                       "WHERE r.maxx >= ? AND r.minx <= ? AND r.maxy >= ? AND r.miny <= ?", q).fetchone()
        cands.append(c[0])
        wkb_bytes.append(c[1])
        t = time.perf_counter()
        loc = res.resolve(y, x)
        ms.append((time.perf_counter() - t) * 1000)
        views.append(loc.view())
        kinds[kind] += 1
        if not loc.complete:
            checks[f"resolve_failed:{loc.reason}"] += 1
            reasons["resolve"][loc.reason] += 1
            want = expected_locate(*n03.locate(y, x))
            cls = classify_failure(loc.reason, allow_resource_refusals)
            failures.append({"stage": "resolve", "kind": kind, "lon": x, "lat": y, "set": None, "reason": loc.reason,
                             "class": cls, "reference": list(want), "rtree_candidates": c[0],
                             "candidate_wkb_bytes": c[1]})
            if cls != "resource_refusal_allowed":
                checks[f"RESOLVE_FAILED_{cls.upper()}"] += 1
            continue
        want = expected_locate(*n03.locate(y, x))
        have = got_locate(loc)
        checks["locate_equal" if have == want else "LOCATE_DIFFERS"] += 1
        checks[f"state:{have[0]}"] += 1
        if have != want:
            diffs.append({"kind": kind, "lon": x, "lat": y, "what": "locate", "resolver": have, "n03": want})
        pt = shapely.Point(x, y)
        for s, (fr, tr) in regions_ref.items():
            a, b = fr.relation(pt, y), tr.relation(pt, y)
            key = "+".join(sorted(s))
            checks["flood_tsunami_region_equal" if a == b else "FLOOD_TSUNAMI_REGION_DIFFER"] += 1
            try:
                r = res.region_relation(loc, s)
            except ResolverFailed as exc:             # an explicit failure: counted per reason, never compared
                checks[f"region_failed:{key}:{exc.reason}"] += 1
                reasons["region"][exc.reason] += 1
                cls = classify_failure(exc.reason, allow_resource_refusals)
                failures.append({"stage": "region", "kind": kind, "lon": x, "lat": y, "set": key,
                                 "reason": exc.reason, "class": cls, "reference": a, "candidates": len(loc._near)})
                if cls != "resource_refusal_allowed":
                    checks[f"REGION_FAILED_{cls.upper()}"] += 1
                continue
            if r == a:
                checks[f"region_equal:{key}"] += 1
                continue
            # classify: the point's candidates all lie in one prefecture P of the set, and the reference for {P}
            # alone agrees with the resolver -> the reference's answer depends on which other (farther than the
            # tolerance) polygons were in its union (a GEOS overlay effect on a source micro-gap), not the point
            near_prefs = {q["code"] for q in loc.prefectures}
            single = len(near_prefs) == 1 and frozenset(near_prefs) in regions_ref
            cls = ("reference_union_depends_on_set"
                   if single and regions_ref[frozenset(near_prefs)][0].relation(pt, y) == r else "UNCLASSIFIED")
            if cls == "UNCLASSIFIED" and r == "boundary" and gaps(s, x, y, loc.tolerance_deg):
                cls = "source_micro_gap"
            checks[f"region_differs:{key}:{cls}"] += 1
            diffs.append({"kind": kind, "lon": x, "lat": y, "what": f"region {key}", "resolver": r, "region": a,
                          "class": cls})
        if loc.status == NEAR and len({p["code"] for p in loc.prefectures}) > 1:
            checks["near_boundary_with_two_prefectures"] += 1
        del loc
    db.close()
    rss["peak_after_references"] = _rss()
    par = {}
    for n in threads:
        sample = list(zip(pts, views))[: min(4000, len(pts))]
        t = time.perf_counter()
        with cf.ThreadPoolExecutor(max_workers=n) as pool:
            again = list(pool.map(lambda item: res.resolve(item[0][1], item[0][0]).view(), sample))
        same = sum(1 for (p, a), b in zip(sample, again) if a == b)
        busy = sum(1 for b in again if not b["complete"])          # explicit failed (busy): not a wrong answer
        wrong = sum(1 for (p, a), b in zip(sample, again) if b["complete"] and a != b)
        # concurrency beyond the slots answers busy by design; a reason the sequential pass did not give for
        # that point (other than busy) is unexpected
        new = Counter(b.get("reason") for (p, a), b in zip(sample, again)
                      if not b["complete"] and b.get("reason") != "busy" and b.get("reason") != a.get("reason"))
        par[str(n)] = {"points": len(sample), "identical": same, "busy_or_failed": busy, "computed_but_different": wrong,
                       "failure_reasons": dict(Counter(b.get("reason") for b in again if not b["complete"])),
                       "unexpected_failure_reasons": dict(new),
                       "seconds": round(time.perf_counter() - t, 2), "rss_cur_after": _cur_rss()}
        if wrong:
            checks[f"PARALLEL_{n}_DIFFERS"] += 1
        if new:
            checks[f"PARALLEL_{n}_FAILED_UNEXPECTED"] += 1
    res.close()
    out.update({"points": len(pts), "point_kinds": dict(sorted(kinds.items())), "checks": dict(sorted(checks.items())),
                "failed": sorted(k for k in checks if k.isupper() or k.split(":")[0].isupper() or k.endswith("UNCLASSIFIED")),
                "differences": diffs[:200], "differences_total": len(diffs),
                "failure_reasons": {k: dict(sorted(v.items())) for k, v in reasons.items()},
                "failure_reasons_by_set": dict(sorted(Counter(f"{f['set']}:{f['reason']}" for f in failures
                                                              if f["stage"] == "region").items())),
                "resolve_failures_total": sum(reasons["resolve"].values()),
                "region_failures_total": sum(reasons["region"].values()),
                "unexpected_failures": [f for f in failures if f["class"] != "resource_refusal_allowed"],
                "failures_sample": failures[:500], "failures": failures,
                "resolve_ms": _stats(ms), "rtree_candidates": _stats(cands), "candidate_wkb_bytes": _stats(wkb_bytes),
                "parallel": par, "index_bytes": Path(admin_index).stat().st_size, "platform": platform.platform()})
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="python -m hererisk.research.resolver_compare")
    p.add_argument("--regions", type=Path, required=True)
    p.add_argument("--admin-index", type=Path, required=True)
    p.add_argument("--baseline", type=Path)
    p.add_argument("--tsunami-index", type=Path)
    p.add_argument("--per-kind", type=int, default=3000)
    p.add_argument("--threads", default="8,32")
    p.add_argument("--report-dir", type=Path)
    p.add_argument("--dump-points", type=Path, help="write the generated points (JSON lines) for resolver_measure")
    p.add_argument("--reserved-mib", type=int, help="the Location Resolver's C_admin for this run (default: the definition)")
    p.add_argument("--allow-resource-refusals", action="store_true",
                   help="accept memory_limit / too_many_candidates / candidate_bytes_exceeded (default: no failure)")
    args = p.parse_args(argv)
    if args.dump_points:
        with open(args.dump_points, "w", encoding="utf-8") as fh:
            for x, y, kind in points(args.regions, args.baseline, args.tsunami_index, args.per_kind):
                fh.write(json.dumps({"lon": x, "lat": y, "kind": kind}) + "\n")
        return 0
    out = run(args.regions, args.admin_index, args.baseline, args.tsunami_index, args.per_kind,
              [int(t) for t in args.threads.split(",") if t], log=lambda m: sys.stderr.write(f"compare: {m}\n"),
              reserved_mib=args.reserved_mib, allow_resource_refusals=args.allow_resource_refusals)
    return finish(out, args.report_dir)


def finish(out: dict[str, Any], report_dir: Path | None) -> int:
    """Writes the summary (and every failure, one JSON line each) and answers the exit status."""
    failures = out.pop("failures")
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if report_dir:
        d = Path(report_dir) / f"resolver-compare-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
        d.mkdir(parents=True)
        (d / "summary.json").write_text(text + "\n", encoding="utf-8")
        with open(d / "failures.jsonl", "w", encoding="utf-8") as fh:
            for f in failures:
                fh.write(json.dumps(f, ensure_ascii=False) + "\n")
        sys.stderr.write(f"compare: report {d}\n")
    print(text)
    return 1 if out["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
