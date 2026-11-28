"""Phase 4-N.4 check: Regional Index Loader + ``relation.ComponentIndex`` against the full in-memory engine.

    python -m hererisk.research.loader_compare --regions <regions with tsunami_sources> \
        --index <v0.1 tsunami index> --index-v2 <v0.2 file> [--flood-index <flood index>] [--report-dir DIR]

1. ``independent``: the Phase 4-M independent check (``hererisk.tsunami.verify``: GML read without
   shapely, 9,297 compared points) run with a provider whose engine search goes through the Loader; at
   every point the Loader's answer must also equal the full in-memory ``ComponentIndex``
2. ``exhaustive``: every vertex of every component, every bounding-box corner and its float64 neighbours,
   every R-tree (float32) corner, edge midpoints with both sides, with the cache off and on
3. ``concurrent``: the same points from 16 threads with a tiny cache, against the sequential answers
4. ``two_sources``: a measurement-only copy of the index under another source id (same geometry), both
   searched in one session, against one full engine holding both
5. ``huge``: the largest flood component (read only, ``--flood-index``) as a one-component index: points
   around it, a cache smaller than the polygon (used uncached), and a transient pool too small (refused)

Research only; nothing is adopted or registered. Copies are written to a temporary directory.
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import math
import random
import shutil
import sqlite3
import sys
import tempfile
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import shapely

from hererisk.common.loader import layout, resources
from hererisk.common.loader.control import LoaderError
from hererisk.common.loader.loader import RegionalIndexLoader
from hererisk.common.polygon import relation

REPO = Path(__file__).resolve().parents[3]


def _full(index_v01: Path, source_rename: dict[str, str] | None = None, extra: list | None = None):
    db = sqlite3.connect(f"file:{index_v01}?mode=ro", uri=True)
    rows = db.execute("SELECT source_id, zone_ref, wkb, validity, detail FROM components ORDER BY rowid").fetchall()
    db.close()
    cands = [relation.Candidate(sid, ref, wkb, val, det) for sid, ref, wkb, val, det in rows]
    return relation.ComponentIndex(cands + (extra or [])), rows


def _search(loader, refs, x, y, max_features=relation.MAX_FEATURES):
    with loader.session(refs) as s:
        return relation.ComponentIndex(s.candidates(x, y)).search(x, y, max_features=max_features)


def independent(regions: Path, index_v01: Path, ref: layout.IndexRef, settings) -> dict[str, Any]:
    from hererisk.tsunami import reference_v01 as tp
    from hererisk.tsunami import verify
    loader = RegionalIndexLoader(settings)
    diff = Counter()
    real = tp.ReferenceTsunamiProviderV01

    class _Via:
        def __init__(self, full):
            self.full = full

        def search(self, x, y, *, max_features=relation.MAX_FEATURES):
            got = _search(loader, [ref], x, y, max_features)
            diff["equal" if got == self.full.search(x, y, max_features=max_features) else "DIFFERS"] += 1
            return got

    class LoaderProvider(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self._index = _Via(self._index)
    tp.ReferenceTsunamiProviderV01 = LoaderProvider
    try:
        out = verify.run(regions, index_v01, 3000)
    finally:
        tp.ReferenceTsunamiProviderV01 = real
    return {"verify_failed": out["failed"], "point_equals_independent": out["checks"].get("point_equals_independent"),
            "point_kinds": out["point_kinds"], "loader_vs_full": dict(diff), "loader": loader.stats()}


def exhaustive_points(index_v2: Path, rows) -> list[tuple[str, float, float]]:
    pts = []
    db = sqlite3.connect(f"file:{index_v2}?mode=ro", uri=True)
    for minx, miny, maxx, maxy, rminx, rminy, rmaxx, rmaxy in db.execute(
            "SELECT c.minx, c.miny, c.maxx, c.maxy, r.minx, r.miny, r.maxx, r.maxy FROM components c "
            "JOIN component_rtree r ON r.id = c.id"):
        for x, y in ((minx, miny), (minx, maxy), (maxx, miny), (maxx, maxy)):
            pts.append(("bbox_corner", x, y))
            pts.append(("bbox_corner_out", math.nextafter(x, x + (-1 if x == minx else 1)),
                        math.nextafter(y, y + (-1 if y == miny else 1))))
            pts.append(("bbox_corner_in", math.nextafter(x, x + (1 if x == minx else -1)),
                        math.nextafter(y, y + (1 if y == miny else -1))))
        pts.append(("rtree_corner", rminx, rminy))
        pts.append(("rtree_corner", rmaxx, rmaxy))
    db.close()
    rnd = random.Random(20261127)
    for *_, wkb, _, _ in rows:
        g = shapely.from_wkb(wkb)
        for ring in [g.exterior, *g.interiors]:
            cs = list(ring.coords)
            pts += [("vertex", x, y) for x, y in cs[:-1]]
            i = rnd.randrange(len(cs) - 1)
            (ax, ay), (bx, by) = cs[i], cs[i + 1]
            L = math.hypot(bx - ax, by - ay) or 1.0
            mx, my, nx, ny = (ax + bx) / 2, (ay + by) / 2, -(by - ay) / L, (bx - ax) / L
            pts += [("edge_mid", mx, my), ("edge_side", mx + nx * 2e-7, my + ny * 2e-7),
                    ("edge_side", mx - nx * 2e-7, my - ny * 2e-7)]
    return pts


def exhaustive(full, refs, pts, settings, cache_bytes) -> dict[str, Any]:
    loader = RegionalIndexLoader(replace(settings, geometry_cache_bytes=cache_bytes))
    kinds, rel, bad, errors = Counter(), Counter(), [], Counter()
    t0 = time.perf_counter()
    for kind, x, y in pts:
        try:
            got = _search(loader, refs, x, y)
        except LoaderError as exc:
            errors[exc.reason] += 1
            continue
        if got != full.search(x, y):
            bad.append({"kind": kind})
        kinds[kind] += 1
        for f in got["features"] or []:
            rel[f["relation"] or f["evaluation"]] += 1
    return {"points": len(pts), "point_kinds": dict(kinds), "relations": dict(rel), "differs": len(bad),
            "loader_errors": dict(errors), "seconds": round(time.perf_counter() - t0, 1), "loader": loader.stats()}


def concurrent(full, refs, pts, settings) -> dict[str, Any]:
    expect = [json.dumps(full.search(x, y), sort_keys=True) for _, x, y in pts]
    loader = RegionalIndexLoader(replace(settings, geometry_cache_bytes=256 * 1024, max_concurrent=8, max_connections=4,
                                         acquire_wait_s=1.9, open_wait_s=1.9))
    errors = Counter()

    def one(i):
        _, x, y = pts[i]
        try:
            return json.dumps(_search(loader, refs, x, y), sort_keys=True) == expect[i]
        except LoaderError as exc:
            errors[exc.reason] += 1
            return None
    t0 = time.perf_counter()
    with cf.ThreadPoolExecutor(16) as pool:
        res = list(pool.map(one, range(len(pts))))
    return {"threads": 16, "points": len(pts), "equal": res.count(True), "differs": res.count(False),
            "errors": dict(errors), "seconds": round(time.perf_counter() - t0, 1), "loader": loader.stats()}


def _copy_as(src: Path, out: Path, source_id: str, generation: str) -> layout.IndexRef:
    shutil.copyfile(src, out)
    db = sqlite3.connect(out)
    db.execute("UPDATE meta SET value = ? WHERE key = 'source_id'", (json.dumps(source_id),))
    db.execute("UPDATE meta SET value = ? WHERE key = 'generation'", (json.dumps(generation),))
    db.execute("UPDATE meta SET value = ? WHERE key = 'publish_state'", (json.dumps("measurement_copy"),))
    db.commit()
    db.close()
    return layout.describe(out)


def huge(flood_index: Path, tmp: Path, settings) -> dict[str, Any]:
    db = sqlite3.connect(f"file:{flood_index}?mode=ro", uri=True)
    ref_id, wkb = db.execute("SELECT zone_ref, wkb FROM components WHERE usable = 1 ORDER BY length(wkb) DESC LIMIT 1").fetchone()
    db.close()
    g = shapely.from_wkb(wkb)
    t = tmp / ".huge.tmp"
    out = layout.create(t, "label TEXT")
    minx, miny, maxx, maxy = g.bounds
    out.execute("INSERT INTO components VALUES (1, ?, 'valid', NULL, ?, ?, ?, ?, ?, ?)",
                (ref_id, minx, miny, maxx, maxy, int(shapely.get_num_coordinates(g)), wkb))
    out.execute("INSERT INTO component_rtree VALUES (1, ?, ?, ?, ?)", (minx, maxx, miny, maxy))
    out.execute("INSERT INTO attributes VALUES (1, 'measurement')")
    layout.finish(out, {"index_format": "measurement-huge-v0", "source_id": "measurement-huge", "generation": "m1",
                        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    out.close()
    layout.publish_file(t, tmp / "huge.sqlite")
    ref = layout.describe(tmp / "huge.sqlite")
    full = relation.ComponentIndex([relation.Candidate("measurement-huge", ref_id, g, "valid")])
    rnd = random.Random(7)
    cs = list(g.exterior.coords)
    pts = [(cs[i][0], cs[i][1]) for i in rnd.sample(range(len(cs) - 1), 200)]
    pts += [(rnd.uniform(minx, maxx), rnd.uniform(miny, maxy)) for _ in range(300)]
    s = replace(settings, geometry_cache_bytes=1024 * 1024)
    need = s.cost.peak(len(wkb), int(shapely.get_num_coordinates(g)))      # resident + read peak (4-N.4.2)
    s = replace(s, transient_budget_bytes=max(s.transient_budget_bytes, need))
    loader = RegionalIndexLoader(s)
    differs, ms = 0, []
    for x, y in pts:
        t0 = time.perf_counter()
        got = _search(loader, [ref], x, y)
        ms.append((time.perf_counter() - t0) * 1000)
        differs += got != full.search(x, y)
    refused = None
    try:
        with RegionalIndexLoader(replace(s, transient_budget_bytes=need - 1)).session([ref]):
            pass
    except LoaderError as exc:
        refused = exc.reason
    ms.sort()
    return {"wkb_bytes": len(wkb), "vertices": int(shapely.get_num_coordinates(g)), "reserved_bytes_per_search": need,
            "points": len(pts), "differs": differs, "search_ms": {"median": round(ms[len(ms) // 2], 2),
                                                                  "p95": round(ms[int(0.95 * (len(ms) - 1))], 2),
                                                                  "max": round(ms[-1], 2)},
            "cache": loader.stats()["cache"], "pool_one_byte_short": refused}


def run(regions: Path, index_v01: Path, index_v2: Path, flood_index: Path | None, log=lambda m: None) -> dict[str, Any]:
    settings = resources.load(REPO)
    ref = layout.describe(index_v2)
    out: dict[str, Any] = {"started_at": datetime.now(timezone.utc).isoformat(), "index_v2": ref.view(),
                           "settings": resources.as_items(settings)}
    log("independent")
    out["independent"] = independent(regions, index_v01, ref, settings)
    full, rows = _full(index_v01)
    log("exhaustive points")
    pts = exhaustive_points(index_v2, rows)
    for name, cache in (("exhaustive_cache_off", 0), ("exhaustive_cache_on", settings.geometry_cache_bytes)):
        log(name)
        out[name] = exhaustive(full, [ref], pts, settings, cache)
    log("concurrent")
    sub = random.Random(3).sample(pts, 60000)
    out["concurrent"] = concurrent(full, [ref], sub, settings)
    with tempfile.TemporaryDirectory() as d:
        log("two sources")
        copy = _copy_as(index_v2, Path(d) / "copy.sqlite", "measurement-copy-a40", "m1")
        extra = [relation.Candidate("measurement-copy-a40", r[1], r[2], r[3], r[4]) for r in rows]
        full2, _ = _full(index_v01, extra=extra)
        two_pts = random.Random(5).sample(pts, 40000)
        out["two_sources"] = exhaustive(full2, [ref, copy], two_pts, settings, settings.geometry_cache_bytes)
        if flood_index:
            log("huge")
            out["huge"] = huge(flood_index, Path(d), settings)
    out["differs_total"] = (out["independent"]["loader_vs_full"].get("DIFFERS", 0) + len(out["independent"]["verify_failed"])
                            + sum(out[k]["differs"] for k in ("exhaustive_cache_off", "exhaustive_cache_on", "concurrent",
                                                              "two_sources")) + (out.get("huge", {}).get("differs", 0)))
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="python -m hererisk.research.loader_compare")
    p.add_argument("--regions", type=Path, required=True)
    p.add_argument("--index", type=Path, required=True)
    p.add_argument("--index-v2", type=Path, required=True)
    p.add_argument("--flood-index", type=Path)
    p.add_argument("--report-dir", type=Path)
    a = p.parse_args(argv)
    out = run(a.regions, a.index, a.index_v2, a.flood_index, log=lambda m: sys.stderr.write(f"loader compare: {m}\n"))
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if a.report_dir:
        d = a.report_dir / f"loader-compare-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
        d.mkdir(parents=True)
        (d / "summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)
    return 1 if out["differs_total"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
