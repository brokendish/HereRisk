"""Phase 4-N.7 check: the address section with the municipality from the common Location Resolver
(``hererisk.location.address_n03.ResolverMunicipalities``) against the same provider with the N03 polygons in
memory (``N03Municipalities``, Phase 3-D/3-E).

    python -m hererisk.research.address_compare --regions <regions.json> --admin-index <admin.sqlite> \
        [--per-kind 3000] [--threads 8] [--resources-env <json>] [--report-dir DIR]

Points: ``resolver_compare.points`` (N03 vertices and points 5 / 9.9 / 10.1 / 15 m beside N03 edges, border
edges first, uniform over the registered box), the N03 micro-gaps (``source_compare.gap_points``), and
位置参照情報 representative points with points 5 / 50 / 200 m east of them. Each address section is compared
whole (JSON). Any difference, and any error of the new side, fails the run (exit 1): the municipality rules
are the same, so no difference class is accepted here. Also measured: lookup times, RSS of both providers
(separate stages of one process: the new side first), a parallel pass (errors counted apart). Research only.
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import random
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from hererisk.common.loader import resources
from hererisk.research.loader_measure import mem
from hererisk.research.resolver_compare import points
from hererisk.research.source_compare import gap_points

REPO = Path(__file__).resolve().parents[3]


def _stats(v: list[float]) -> dict[str, float] | None:
    if not v:
        return None
    s = sorted(v)
    return {"n": len(s), "median": round(statistics.median(s), 3), "p95": round(s[int(0.95 * (len(s) - 1))], 3),
            "max": round(s[-1], 3)}


def isj_points(regions: Path, per_kind: int) -> list[tuple]:
    from hererisk.location.address_provider import load_points
    from hererisk.location.address_regions import load_regions
    rnd = random.Random(20261129)
    pts = []
    for r in load_regions(regions):
        reps, _ = load_points(Path(r["address_isj"]), r["prefecture_code"])
        for p in rnd.sample(reps, min(per_kind, len(reps))):
            pts.append((p.lon, p.lat, "isj_point"))
            for d in (5.0, 50.0, 200.0):
                pts.append((p.lon + d / (111320.0 * 0.81), p.lat, f"isj_point_{int(d)}m_east"))
    return pts


def run(regions: Path, admin_index: Path, per_kind: int, threads: int, resources_env: Path | None,
        log=lambda m: None) -> dict[str, Any]:
    from hererisk.location.address_n03 import ResolverMunicipalities
    from hererisk.location.address_provider import MlitAddressProvider
    from hererisk.location.address_regions import load_regions
    from hererisk.location.common_base import CommonBase
    from hererisk.location.n03_municipality import N03Municipalities
    regs = load_regions(regions)
    isj = [(r["prefecture_code"], r["address_isj"]) for r in regs]
    out: dict[str, Any] = {"started_at": datetime.now(timezone.utc).isoformat(), "mem": {"start": mem()}}
    settings = resources.load(REPO, resources_env)
    out["settings"] = resources.as_items(settings)
    t = time.perf_counter()
    base = CommonBase(regions, admin_index, settings)
    new = MlitAddressProvider(isj, ResolverMunicipalities(base.resolver))
    out["new_start_s"] = round(time.perf_counter() - t, 2)
    out["mem"]["after_new"] = mem()
    log("points")
    pts = points(regions, None, None, per_kind) + gap_points(regions) + isj_points(regions, per_kind // 3)
    out["mem"]["after_points"] = mem()
    t = time.perf_counter()
    old = MlitAddressProvider(isj, N03Municipalities([(r["prefecture_code"], r["address_n03"]) for r in regs]))
    out["old_start_s"] = round(time.perf_counter() - t, 2)
    out["mem"]["after_old"] = mem()
    checks, diffs, kinds, statuses = Counter(), [], Counter(), Counter()
    ms_new, ms_old, sequential = [], [], []
    log(f"{len(pts)} points: sequential")
    for x, y, kind in pts:
        kinds[kind] += 1
        t = time.perf_counter()
        try:
            a = new.lookup(y, x)
        except Exception as exc:                       # noqa: BLE001 - counted, the run fails
            checks[f"NEW_ERROR:{type(exc).__name__}"] += 1
            diffs.append({"kind": kind, "lon": x, "lat": y, "class": "NEW_ERROR"})
            sequential.append(None)
            continue
        ms_new.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter()
        b = old.lookup(y, x)
        ms_old.append((time.perf_counter() - t) * 1000)
        sequential.append(a)
        statuses[a["status"]] += 1
        if a == b:
            checks["section_equal"] += 1
        else:
            checks["SECTION_DIFFERS"] += 1
            diffs.append({"kind": kind, "lon": x, "lat": y, "new": a, "old": b})
    out["mem"]["after_sequential"] = mem()
    del old
    log("parallel")
    sample = list(zip(pts, sequential))[: min(8000, len(pts))]

    def call(item):
        (x, y, _), want = item
        try:
            got = new.lookup(y, x)
        except Exception:                              # noqa: BLE001
            return "error"
        return "same" if got == want else "DIFFERENT"
    t = time.perf_counter()
    with cf.ThreadPoolExecutor(max_workers=threads) as pool:
        par = Counter(pool.map(call, sample))
    out["parallel"] = {"threads": threads, "points": len(sample), "answers": dict(par),
                       "seconds": round(time.perf_counter() - t, 2)}
    if par.get("DIFFERENT"):
        checks["PARALLEL_DIFFERENT"] += par["DIFFERENT"]
    out["after_requests"] = {"resolver_reserved": base.resolver._budget.used}
    base.close()
    out.update({"points": len(pts), "point_kinds": dict(sorted(kinds.items())), "statuses": dict(statuses),
                "checks": dict(sorted(checks.items())), "failed": sorted(k for k in checks if k.split(":")[0].isupper()),
                "differences": diffs[:200], "differences_total": len(diffs),
                "lookup_ms": {"new": _stats(ms_new), "old": _stats(ms_old)}})
    out["mem"]["end"] = mem()
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="python -m hererisk.research.address_compare")
    p.add_argument("--regions", type=Path, required=True)
    p.add_argument("--admin-index", type=Path, required=True)
    p.add_argument("--per-kind", type=int, default=3000)
    p.add_argument("--threads", type=int, default=8)
    p.add_argument("--resources-env", type=Path)
    p.add_argument("--report-dir", type=Path)
    args = p.parse_args(argv)
    out = run(args.regions, args.admin_index, args.per_kind, args.threads, args.resources_env,
              log=lambda m: sys.stderr.write(f"address compare: {m}\n"))
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if args.report_dir:
        d = Path(args.report_dir) / f"address-compare-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
        d.mkdir(parents=True)
        (d / "summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)
    return 1 if out["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
