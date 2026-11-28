"""Phase 4-N.4.2 (V-N2-03): who owns the memory of reading one component, how long, and its peak.

    python -m hererisk.research.load_peak phases [--real-index PATH ...]     # per phase, per shape
    python -m hererisk.research.load_peak loader [--settings-env FILE]       # the Loader's reservation vs peak
    python -m hererisk.research.load_peak resolver --admin-index PATH        # the Location Resolver's, real N03
    python -m hererisk.research.load_peak attributes                         # attribute values per SQLite type
    python -m hererisk.research.load_peak union                              # union complexity check vs union peak

Linux container only (glibc ``mallinfo2`` / ``malloc_trim``, ``/proc/self/clear_refs``). Each measured step:
``gc.collect(); malloc_trim(0)``, then the peak resident memory (VmHWM) is reset to the current RSS
(``echo 5 > /proc/self/clear_refs``), the step runs, and

* ``peak``  = VmHWM after the step - VmRSS before it: everything the process touched at the worst moment
              (malloc, pymalloc arenas, SQLite, GEOS), including blocks that live only inside the step
* ``live``  = glibc bytes in use after the step - before it (what the step leaves alive)

Run with ``MALLOC_MMAP_THRESHOLD_=65536`` so that large blocks are mapped and unmapped (a freed block is
not kept in the heap and reused unseen by VmHWM); the result is the live-bytes peak, which does not
depend on that allocator setting. The phases of one read (``Session._load``):

1. ``fetch``  SQLite assembles the BLOB (overflow pages through its page cache) and Python copies it into
              a ``bytes`` object (the raw WKB, ``row[0]``)
2. ``parse``  ``shapely.from_wkb(raw)`` while the raw WKB is still alive (GEOS geometry + parser temporaries)
3. ``drop``   the raw WKB and the cursor are released; only the geometry stays

Research only: nothing here is adopted by the product; the coefficients in ``conf/common`` cite it.
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import sqlite3
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

import shapely

from hererisk.common.loader import layout, resources
from hererisk.common.loader.loader import RegionalIndexLoader
from hererisk.common.polygon import relation
from hererisk.research.loader_measure import _libc, _status, heap, mem

REPO = Path(__file__).resolve().parents[3]


def _trim() -> None:
    gc.collect()
    _libc.malloc_trim(0)


def _reset_hwm() -> None:
    with open("/proc/self/clear_refs", "w") as f:
        f.write("5")


def step(fn: Callable[[], Any]) -> tuple[Any, dict[str, int]]:
    _trim()
    r0, h0 = _status("VmRSS"), heap()
    _reset_hwm()
    out = fn()
    peak = _status("VmHWM") - r0
    _trim()
    return out, {"peak": peak, "live": heap() - h0}


# --- shapes -----------------------------------------------------------------------------------------------
def _ring(cx: float, cy: float, r: float, n: int) -> list[tuple[float, float]]:
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def shapes() -> dict[str, Any]:
    out = {f"polygon_{n}": shapely.Polygon(_ring(139.0, 35.0, 0.01, n)) for n in (1_000, 30_000, 300_000)}
    holes = [_ring(139.0 + 0.0004 * (i % 30) - 0.006, 35.0 + 0.0004 * (i // 30) - 0.006, 0.00012, 40) for i in range(900)]
    out["polygon_900_holes"] = shapely.Polygon(_ring(139.0, 35.0, 0.01, 4_000), holes)
    parts = [shapely.Polygon(_ring(139.0 + 0.0003 * (i % 70), 35.0 + 0.0003 * (i // 70), 0.0001, 24)) for i in range(4_900)]
    out["multipolygon_4900_parts"] = shapely.MultiPolygon(parts)
    return out


def _one_row_index(d: Path, name: str, g: Any, copies: int = 1) -> layout.IndexRef:
    p = d / f"{name}.sqlite"
    db = layout.create(p, "label TEXT")
    w = shapely.to_wkb(g)
    b = g.bounds
    for i in range(1, copies + 1):
        db.execute("INSERT INTO components VALUES (?, ?, 'valid', NULL, ?, ?, ?, ?, ?, ?)",
                   (i, f"{name}-{i}", *b, int(shapely.get_num_coordinates(g)), w))
        db.execute("INSERT INTO component_rtree VALUES (?, ?, ?, ?, ?)", (i, b[0], b[2], b[1], b[3]))
        db.execute("INSERT INTO attributes VALUES (?, ?)", (i, name))
    layout.finish(db, {"source_id": name.replace("_", "-")[:60], "generation": "g1", "index_format": "measure",
                       "built_at": "measure"})
    db.close()
    return layout.describe(p)


# --- phases -----------------------------------------------------------------------------------------------
def phases_of(path: Path, rid: Any, cache_kib: int, key: str = "id") -> dict[str, Any]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.execute(f"PRAGMA cache_size = -{cache_kib}")
    conn.execute("SELECT count(*) FROM components").fetchone()
    n = conn.execute(f"SELECT length(wkb) FROM components WHERE {key} = ?", (rid,)).fetchone()[0]
    holder: dict[str, Any] = {}

    def fetch():
        holder["row"] = conn.execute(f"SELECT wkb FROM components WHERE {key} = ?", (rid,)).fetchone()
    _, f = step(fetch)

    def parse():
        holder["g"] = shapely.from_wkb(holder["row"][0])
    _, p = step(parse)

    def drop():
        del holder["row"]
    _, d = step(drop)

    def read_like_the_loader():                 # the whole read as Session._load does it, from nothing
        row = conn.execute(f"SELECT wkb FROM components WHERE {key} = ?", (rid,)).fetchone()
        return shapely.from_wkb(row[0])
    g2, whole = step(read_like_the_loader)
    geom_live = whole["live"]
    del g2, holder["g"]
    conn.close()
    _trim()
    return {"wkb": n, "fetch": f, "parse_with_raw_alive": p, "drop_raw": d, "whole_read": whole,
            "ratios": {"fetch_peak": round(f["peak"] / n, 3), "fetch_live": round(f["live"] / n, 3),
                       "parse_peak_over_wkb": round(p["peak"] / n, 3), "geometry_live": round(geom_live / n, 3),
                       "whole_read_peak": round(whole["peak"] / n, 3),
                       "whole_read_peak_minus_geometry": round((whole["peak"] - geom_live) / n, 3)}}


def run_phases(real: list[str], cache_kib: int) -> dict[str, Any]:
    out: dict[str, Any] = {"env": {"mem_start": mem()}, "shapes": {}, "real": {}}
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        built = {}
        for name, g in shapes().items():
            built[name] = _one_row_index(d, name, g)
        _trim()
        for name, ref in built.items():
            out["shapes"][name] = phases_of(Path(ref.path), 1, cache_kib)
    for path in real:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        cols = {r[1] for r in db.execute("PRAGMA table_info(components)")}
        key = "id" if "id" in cols else "zone_ref"
        rid, n = db.execute(f"SELECT {key}, length(wkb) FROM components ORDER BY length(wkb) DESC LIMIT 1").fetchone()
        db.close()
        out["real"][Path(path).name] = phases_of(Path(path), rid, cache_kib, key)
    return out


# --- the Loader: reservation and cache growth against the peak --------------------------------------------
def _session_peak(loader: RegionalIndexLoader, refs: list, pts: list[tuple[float, float]], threads: int = 1,
                  engine: bool = True) -> dict[str, Any]:
    """Peak of the searches against what the Loader counts for them (reservation peak + cache growth).
    Without a cache the same searches run once first, so that the connections' SQLite page caches are
    already full (``S_sqlite``, counted apart) and are not mistaken for the search's memory."""
    if loader.settings.geometry_cache_bytes == 0:
        for x, y in pts[:1]:
            try:
                with loader.session(refs) as s:
                    s.candidates(x, y)
            except Exception:                                     # noqa: BLE001 - the measured run reports it
                pass
    c0, b0 = loader.cache.used, loader.budget.peak
    loader.budget.peak = loader.budget.used
    errors: list[str] = []

    def one(x, y):
        try:
            with loader.session(refs) as s:
                cands = s.candidates(x, y)
                if engine:
                    relation.ComponentIndex(cands).search(x, y)
        except Exception as exc:                                  # noqa: BLE001 - reported
            errors.append(getattr(exc, "reason", type(exc).__name__))

    def run():
        if threads == 1:
            for x, y in pts:
                one(x, y)
            return
        bar = threading.Barrier(threads)

        def w(k):
            bar.wait()
            for x, y in pts[k::threads]:
                one(x, y)
        ts = [threading.Thread(target=w, args=(k,)) for k in range(threads)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    _, m = step(run)
    reserved_peak = loader.budget.peak
    cache_growth = loader.cache.used - c0
    loader.budget.peak = max(b0, reserved_peak)
    covered = reserved_peak + max(0, cache_growth)
    return {"peak": m["peak"], "live_after": m["live"], "reserved_peak": reserved_peak, "cache_growth": cache_growth,
            "counted": covered, "peak_over_counted": round(m["peak"] / covered, 3) if covered else None,
            "errors": sorted(set(errors)), "error_count": len(errors)}


def run_loader(env_file: str | None) -> dict[str, Any]:
    base = resources.load(REPO, Path(env_file) if env_file else None)
    out: dict[str, Any] = {"settings": resources.as_items(base), "cases": {}}
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        g300 = shapely.Polygon(_ring(139.0, 35.0, 0.01, 300_000))
        big = _one_row_index(d, "huge_300k", g300)
        g20 = shapely.Polygon(_ring(139.0, 35.0, 0.01, 20_000))
        over = _one_row_index(d, "dup_40x20k", g20, copies=40)       # 40 x 0.5 MB resident: above the pool
        dup = _one_row_index(d, "dup_40x3k", shapely.Polygon(_ring(139.0, 35.0, 0.01, 3_000)), copies=40)
        srcs = [_one_row_index(d, f"src_{i}", shapely.Polygon(_ring(139.0, 35.0, 0.01, 30_000))) for i in range(3)]
        many = _one_row_index(d, "parts_4900", shapes()["multipolygon_4900_parts"])
        del g300, g20
        _trim()
        pt = [(139.0, 35.0)]
        for cache in (0, base.geometry_cache_bytes):
            s = replace(base, geometry_cache_bytes=cache)
            tag = f"cache_{cache // (1 << 20)}MiB"
            L = RegionalIndexLoader(s)
            L.prepare([big, dup, over, many, *srcs])
            out["cases"][f"huge_polygon_{tag}"] = _session_peak(L, [big], pt)
            L.close()
            L = RegionalIndexLoader(s)
            L.prepare([dup])
            out["cases"][f"40_duplicate_candidates_{tag}"] = _session_peak(L, [dup], pt)
            L.close()
            L = RegionalIndexLoader(s)
            L.prepare(srcs)
            out["cases"][f"3_sources_{tag}"] = _session_peak(L, srcs, pt)
            L.close()
            L = RegionalIndexLoader(s)
            L.prepare([many])
            out["cases"][f"multipolygon_4900_parts_{tag}"] = _session_peak(L, [many], pt, engine=False)  # engine: polygons
            L.close()
            L = RegionalIndexLoader(s)
            L.prepare(srcs)
            out["cases"][f"4_threads_3_sources_{tag}"] = _session_peak(L, [srcs[0], srcs[1], srcs[2]], pt * 4, threads=4)
            L.close()
        try:
            L = RegionalIndexLoader(replace(base, geometry_cache_bytes=0))
            L.prepare([over])
            out["cases"]["reservation_over_the_pool"] = _session_peak(L, [over], pt)
            L.close()
        except Exception as exc:                                  # noqa: BLE001 - reported
            out["cases"]["reservation_over_the_pool"] = {"refused_at_open": getattr(exc, "reason", repr(exc))}
    out["mem_end"] = mem()
    return out


def run_union(sizes: list[int]) -> dict[str, Any]:
    """Strips n x n (Phase 4-N.4.4): the complexity bound (time, peak against its reserved working memory),
    the union's peak against ``union_node_bytes x nodes + fixed``, and the Resolver's answer at 16 / 40 MiB."""
    import dataclasses
    import zipfile
    from hererisk.location import union_complexity as uc
    from hererisk.location.admin_index import build_index
    from hererisk.location.resolver import LocationResolver, ResolverLimits
    out = {}
    base = ResolverLimits()
    for n in sizes:
        st = .1 / n
        gs = [shapely.MultiPolygon([shapely.box(139 + i * st, 35, 139 + (i + .3) * st, 35.1) for i in range(n)]),
              shapely.MultiPolygon([shapely.box(139, 35 + i * st, 139.1, 35 + (i + .3) * st) for i in range(n)])]
        t0 = time.process_time()
        b, mc = step(lambda: uc.pair_bound(gs, k_cap=10 ** 12, max_segments=10 ** 9, deadline=time.monotonic() + 60))
        cpu = time.process_time() - t0
        r = {"N": b.vertices, "segments": b.segments, "K_bound": b.pairs, "rings": b.rings, "nodes": b.nodes,
             "check_cpu_ms": round(cpu * 1000, 1), "check_peak": mc["peak"], "check_reserved": uc.work_bytes(b.vertices),
             "union_reserved": base.union(b)}
        if n <= 200:
            r["K_true"] = uc.true_pairs(gs)
            u, mu = step(lambda: (lambda g: (int(shapely.get_num_coordinates(g)), int(shapely.get_num_interior_rings(g)
                                                                                     if g.geom_type == "Polygon" else sum(shapely.get_num_interior_rings(p) for p in g.geoms))))(shapely.union_all(gs)))
            r.update(union_out_coords=u[0], union_out_holes=u[1], union_peak=mu["peak"],
                     union_peak_over_reserved=round(mu["peak"] / base.union(b), 3))
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            feats = [{"type": "Feature", "properties": {"N03_001": "m", "N03_004": "c", "N03_007": "01101"},
                      "geometry": shapely.geometry.mapping(g)} for g in gs]
            with zipfile.ZipFile(d / "N03-20260101_01_GML.zip", "w") as z:
                z.writestr("N03-20260101_01.geojson", json.dumps({"type": "FeatureCollection", "features": feats}))
            (d / "regions.json").write_text(json.dumps({"regions": [{"prefecture_code": "01", "address_isj": "x",
                                                                      "address_n03": str(d / "N03-20260101_01_GML.zip")}]}))
            build_index(d / "regions.json", d / "admin.sqlite")
            for mib in (16, 40):
                res = LocationResolver(d / "admin.sqlite", limits=dataclasses.replace(base, reserved_bytes=mib << 20))
                res._budget.peak = 0
                loc, m = step(lambda: res.resolve(35 + st * 0.1, 139 + st * 0.1))
                r[f"resolver_{mib}MiB"] = {"answer": loc.status if loc.complete else f"failed:{loc.reason}",
                                           "peak": m["peak"], "reserved_peak": res._budget.peak,
                                           "peak_over_reserved": round(m["peak"] / res._budget.peak, 3) if res._budget.peak else None,
                                           "used_after": res._budget.used}
                res.close()
        out[f"strips_{n}"] = r
        del gs
        _trim()
    return out


def run_resolver(admin_index: str, points: int, reserved_mib: int | None = None) -> dict[str, Any]:
    """Real N03: points on area boundaries (several candidates, the union) and inside; per point the peak of
    ``resolve`` + ``region_relation`` of every candidate prefecture set against the reservation."""
    import random
    from hererisk.location.resolver import LocationResolver, ResolverLimits
    lim = ResolverLimits.from_settings(resources.load(REPO))
    if reserved_mib:
        lim = replace(lim, reserved_bytes=reserved_mib << 20)
    res = LocationResolver(Path(admin_index), limits=lim, connections=1)
    db = sqlite3.connect(f"file:{admin_index}?mode=ro", uri=True)
    rows = db.execute("SELECT id, length(wkb) FROM areas").fetchall()
    rnd = random.Random(7)
    pick = [r[0] for r in rnd.sample(rows, points)] + [r[0] for r in sorted(rows, key=lambda r: -r[1])[:40]]
    pts = []
    for rid in pick:
        g = shapely.from_wkb(db.execute("SELECT wkb FROM areas WHERE id = ?", (rid,)).fetchone()[0])
        ext = (g if g.geom_type == "Polygon" else max(g.geoms, key=lambda q: q.area)).exterior
        c = ext.coords[rnd.randrange(len(ext.coords))]
        pts.append((c[1], c[0]))
        pts.append((g.representative_point().y, g.representative_point().x))
    db.close()
    del g, ext
    out, statuses, worst = [], {}, None
    for lat, lon in pts:          # warm-up: numpy's first-use buffers and the connections' page cache (M_base /
        loc = res.resolve(lat, lon)   # S_sqlite, counted apart) are not the decision's memory
        if loc.complete and loc.prefectures:
            try:
                res.region_relation(loc, {p["code"] for p in loc.prefectures})
            except Exception:                                     # noqa: BLE001 - the measured pass reports it
                pass
    for lat, lon in pts:
        res._budget.peak = 0

        def work():
            loc = res.resolve(lat, lon)
            rels = []
            if loc.complete and loc.prefectures:
                codes = [p["code"] for p in loc.prefectures]
                for k in range(1, len(codes) + 1):
                    rels.append(res.region_relation(loc, set(codes[:k])))
            return loc, rels
        (loc, rels), m = step(work)
        statuses[loc.status if loc.complete else f"failed:{loc.reason}"] = statuses.get(
            loc.status if loc.complete else f"failed:{loc.reason}", 0) + 1
        r = {"lat": lat, "lon": lon, "status": loc.status if loc.complete else f"failed:{loc.reason}",
             "candidates": len(loc._near), "peak": m["peak"], "reserved_peak": res._budget.peak,
             "peak_over_reserved": round(m["peak"] / res._budget.peak, 3) if res._budget.peak else None}
        out.append(r)
        if r["peak_over_reserved"] and (worst is None or r["peak_over_reserved"] > worst["peak_over_reserved"]):
            worst = r
    res.close()
    big = sorted(out, key=lambda r: -r["reserved_peak"])[:5]
    return {"points": len(out), "statuses": statuses, "limits": {k: getattr(lim, k) for k in (
        "reserved_bytes", "max_candidates", "max_candidate_wkb_bytes", "union_node_bytes", "union_fixed_bytes")},
            "max_peak_over_reserved": worst, "largest_reservations": big,
            "over_reserved_points": sum(1 for r in out if r["peak_over_reserved"] and r["peak_over_reserved"] > 1),
            "over_reserved": [r for r in out if r["peak_over_reserved"] and r["peak_over_reserved"] > 1][:20],
            "max_excess_bytes": max((r["peak"] - r["reserved_peak"] for r in out), default=0)}


ATTRIBUTE_CASES = {
    "ascii_2MiB": "a" * (2 << 20),
    "ascii_with_nul_2MiB": "x\x00" + "a" * (2 << 20),
    "japanese_2Mchars": "津" * (2 << 20),
    "ucs4_one_emoji_2MiB": "\U0001F30A" + "a" * (2 << 20),
    "latin1_2Mchars": "\u00e9" * (2 << 20),
    "blob_2MiB": b"\x00\x01" * (1 << 20),
    "integer": 2 ** 62,
    "real": 3.141592653589793,
    "null": None,
}


def run_attributes() -> dict[str, Any]:
    """Per value: bytes SQLite stores (``length(CAST(v AS BLOB))``: every byte, NUL included), and the peak /
    live memory of reading the row into Python (one row, the Loader's query shape)."""
    out = {}
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "a.sqlite"
        db = sqlite3.connect(p)
        db.execute("CREATE TABLE attributes (id INTEGER PRIMARY KEY, v)")
        for i, (name, v) in enumerate(ATTRIBUTE_CASES.items(), 1):
            db.execute("INSERT INTO attributes VALUES (?, ?)", (i, v))
        db.commit()
        db.close()
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        conn.execute("PRAGMA cache_size = -512")
        for i, name in enumerate(ATTRIBUTE_CASES, 1):
            typ, nbytes, nlen = conn.execute("SELECT typeof(v), coalesce(length(CAST(v AS BLOB)), 0), "
                                             "coalesce(length(v), 0) FROM attributes WHERE id = ?", (i,)).fetchone()
            holder: dict[str, Any] = {}

            def read():
                cur = conn.execute("SELECT * FROM attributes WHERE id = ?", (i,))
                names = [d[0] for d in cur.description]
                for row in cur:
                    holder["row"] = {k: v for k, v in zip(names, row)}
            _, m = step(read)
            v = holder["row"]["v"]
            out[name] = {"sqlite_type": typ, "bytes": nbytes, "sqlite_length": nlen, "python_sizeof": sys.getsizeof(v),
                         "peak": m["peak"], "live": m["live"],
                         "peak_over_bytes": round(m["peak"] / nbytes, 3) if nbytes else None,
                         "live_over_bytes": round(m["live"] / nbytes, 3) if nbytes else None}
            del holder, v
        conn.close()
    # through the Loader: the reservation of ``attributes`` against the peak of the call
    base = replace(resources.load(REPO), transient_budget_bytes=64 << 20)
    with tempfile.TemporaryDirectory() as t:
        for name, v in ATTRIBUTE_CASES.items():
            p = Path(t) / f"{name}.sqlite"
            db = layout.create(p, "v")
            g = shapely.Polygon(_ring(139.0, 35.0, 0.01, 8))
            b = g.bounds
            db.execute("INSERT INTO components VALUES (1, 'f1', 'valid', NULL, ?, ?, ?, ?, 9, ?)", (*b, shapely.to_wkb(g)))
            db.execute("INSERT INTO component_rtree VALUES (1, ?, ?, ?, ?)", (b[0], b[2], b[1], b[3]))
            db.execute("INSERT INTO attributes VALUES (1, ?)", (v,))
            layout.finish(db, {"source_id": "attr-" + name.replace("_", "-").lower()[:50], "generation": "g1",
                               "index_format": "measure", "built_at": "measure"})
            db.close()
            ref = layout.describe(p)
            L = RegionalIndexLoader(base)
            with L.session([ref]) as s:
                s.candidates(139.0, 35.0)
                before = L.budget.used
                L.budget.peak = before
                kept: dict[str, Any] = {}
                _, m = step(lambda: kept.update(s.attributes(ref.source_id, ["f1"])))
                reserved_peak = L.budget.peak - before
                out[name]["loader"] = {"peak": m["peak"], "live": m["live"], "reserved_peak": reserved_peak,
                                       "reserved_kept": L.budget.used - before,
                                       "peak_over_reserved": round(m["peak"] / reserved_peak, 3),
                                       "live_over_kept": round(m["live"] / max(1, L.budget.used - before), 3)}
                del kept
            L.close()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m hererisk.research.load_peak")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("phases")
    p.add_argument("--real-index", action="append", default=[])
    p.add_argument("--cache-kib", type=int, default=512)
    q = sub.add_parser("loader")
    q.add_argument("--settings-env")
    r = sub.add_parser("resolver")
    r.add_argument("--admin-index", required=True)
    r.add_argument("--points", type=int, default=200)
    r.add_argument("--reserved-mib", type=int)
    sub.add_parser("attributes")
    u = sub.add_parser("union")
    u.add_argument("--sizes", default="10,20,60,100,200,400")
    a = ap.parse_args(argv)
    t0 = time.time()
    if a.cmd == "phases":
        res = run_phases(a.real_index, a.cache_kib)
    elif a.cmd == "loader":
        res = run_loader(a.settings_env)
    elif a.cmd == "resolver":
        res = run_resolver(a.admin_index, a.points, a.reserved_mib)
    elif a.cmd == "union":
        res = run_union([int(v) for v in a.sizes.split(",")])
    else:
        res = run_attributes()
    res["seconds"] = round(time.time() - t0, 1)
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
