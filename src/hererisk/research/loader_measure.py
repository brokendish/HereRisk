"""Phase 4-N.4 measurement of the Regional Index Loader (design 9.2 / 9.5: M-2, M-3, MB-1..MB-9).

One measurement per process; run it in a container with the memory limit (``docker run -m 1g``):

    synth   --index-v2 F --count N --out-dir D      measurement-only copies of one source, shifted 4 deg
                                                    in longitude per copy (never registered)
    points  --regions R --index F --out P           the Phase 4-M independent-check points (9,366) as JSON lines
    run     --mode loader|full --dir D --count N --points P [--threads 8,32] [--cache-mib M]
                                                    start, steady and peak memory, latency, hit rate (M-2, M-3, MB-1)
    kfactor --index F [--flood-index G]             expanded bytes per WKB byte by vertex bucket, prepare off/on,
                                                    the engine's fixed bytes per candidate (MB-2)
    candsum --index-v2 F --points P [--flood-index G --flood-points Q]   candidate WKB bytes per point (MB-3)
    sqlite  --dir D --count N --points P --connections C --cache-kib K   page cache per connection (MB-4)
    soak    --dir D --count N --points P --seconds S --threads T --cache-mib M   long load (MB-5, MB-6)
    sweep   --dir D --count N --points P --cache-mib 0,1,4,...           cache size vs hit rate and time (MB-9)

Memory: ``VmRSS`` / ``VmHWM`` (/proc/self/status), cgroup v2 ``memory.current`` / ``memory.peak`` /
``memory.stat`` (anon, file), glibc ``mallinfo2`` (bytes in use by malloc, for the expansion factor).
Research only: nothing here is adopted; the settings come from ``conf/common`` unless overridden.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import gc
import json
import os
import platform
import random
import sqlite3
import threading
import time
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
MiB = 1 << 20
SHIFT_DEG = 4.0
RESERVOIR = 20_000            # latency samples kept by a soak (fixed memory)


# --- memory probes ----------------------------------------------------------------------------------------
def _status(key: str) -> int | None:
    try:
        for line in open("/proc/self/status"):
            if line.startswith(key):
                return int(line.split()[1]) * 1024
    except OSError:
        return None
    return None


def _cg(name: str) -> int | None:
    try:
        return int(open(f"/sys/fs/cgroup/{name}").read().split()[0])
    except (OSError, ValueError):
        return None


def _cg_stat() -> dict[str, int]:
    try:
        d = dict(line.split() for line in open("/sys/fs/cgroup/memory.stat"))
        return {k: int(d[k]) for k in ("anon", "file", "kernel", "sock", "shmem", "file_mapped") if k in d}
    except (OSError, ValueError):
        return {}


def mem() -> dict[str, Any]:
    return {"rss": _status("VmRSS"), "hwm": _status("VmHWM"), "cg_current": _cg("memory.current"),
            "cg_peak": _cg("memory.peak"), "cg_stat": _cg_stat()}


class _Mallinfo2(ctypes.Structure):
    _fields_ = [(n, ctypes.c_size_t) for n in ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks",
                                               "fsmblks", "uordblks", "fordblks", "keepcost")]


_libc = ctypes.CDLL(ctypes.util.find_library("c")) if platform.system() == "Linux" else None
if _libc is not None:
    _libc.mallinfo2.restype = _Mallinfo2


def heap() -> int:
    """Bytes in use by malloc (glibc ``mallinfo2``: small blocks + mmapped blocks)."""
    if _libc is None:
        raise RuntimeError("mallinfo2 needs glibc (run in the container)")
    m = _libc.mallinfo2()
    return int(m.uordblks + m.hblkhd)


def _stats(v: list[float]) -> dict[str, float] | None:
    if not v:
        return None
    s = sorted(v)
    return {"n": len(s), "median": round(s[len(s) // 2], 4), "p95": round(s[int(0.95 * (len(s) - 1))], 4),
            "p99": round(s[int(0.99 * (len(s) - 1))], 4), "max": round(s[-1], 4)}


def _settings(**kw) -> resources.ResourceSettings:
    return replace(resources.load(REPO), **kw)


# --- synthetic sources ------------------------------------------------------------------------------------
def synth(index_v2: Path, count: int, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"file:{index_v2}?mode=ro", uri=True)
    rows = src.execute("SELECT c.id, c.feature_ref, c.validity, c.detail, c.vertices, c.wkb, a.depth_label "
                       "FROM components c JOIN attributes a ON a.id = c.id ORDER BY c.id").fetchall()
    src.close()
    t0 = time.perf_counter()
    made = []
    for k in range(count):
        sid, gen = f"measurement-synth-{k + 1:02d}", "m1"
        final = out_dir / f"{sid}.sqlite"
        if final.exists():
            made.append(layout.describe(final).view() | {"path": str(final)})
            continue
        tmp = out_dir / f".{sid}.tmp"
        tmp.unlink(missing_ok=True)
        db = layout.create(tmp, "depth_label TEXT NOT NULL")
        dx = k * SHIFT_DEG
        batch_c, batch_r, batch_a = [], [], []
        for rid, ref, val, det, nv, wkb, label in rows:
            g = shapely.transform(shapely.from_wkb(wkb), lambda c: c + (dx, 0.0)) if dx else shapely.from_wkb(wkb)
            minx, miny, maxx, maxy = g.bounds
            batch_c.append((rid, ref, val, det, minx, miny, maxx, maxy, nv, shapely.to_wkb(g)))
            batch_r.append((rid, minx, maxx, miny, maxy))
            batch_a.append((rid, label))
        db.executemany("INSERT INTO components VALUES (?,?,?,?,?,?,?,?,?,?)", batch_c)
        db.executemany("INSERT INTO component_rtree VALUES (?,?,?,?,?)", batch_r)
        db.executemany("INSERT INTO attributes VALUES (?,?)", batch_a)
        layout.finish(db, {"index_format": "measurement-synth-v0", "source_id": sid, "generation": gen,
                           "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "derived_from": "shifted copy of a local tsunami index (measurement only)"})
        db.close()
        layout.publish_file(tmp, final)
        made.append({"source_id": sid, "path": str(final)})
    total = sum(os.path.getsize(m["path"]) for m in made)
    return {"count": count, "files_bytes": total, "seconds": round(time.perf_counter() - t0, 1)}


def _refs(d: Path, count: int) -> list[layout.IndexRef]:
    return [layout.describe(d / f"measurement-synth-{k + 1:02d}.sqlite") for k in range(count)]


def _load_points(p: Path, count: int, per_source: int | None = None) -> list[tuple[int, float, float]]:
    base = [json.loads(line) for line in p.read_text("utf-8").splitlines() if line.strip()]
    if per_source:
        base = random.Random(11).sample(base, min(per_source, len(base)))
    return [(k, b["lon"] + k * SHIFT_DEG, b["lat"]) for k in range(count) for b in base]


def points(regions: Path, index: Path, out: Path) -> dict[str, Any]:
    """The independent check's points (hererisk.tsunami.verify), recorded through a provider wrapper."""
    from hererisk.location import tsunami_provider as tp
    from hererisk.tsunami import verify
    seen = []
    real = tp.TsunamiProvider

    class Rec(real):
        def lookup(self, lat, lon):
            seen.append({"lon": lon, "lat": lat})
            return super().lookup(lat, lon)
    tp.TsunamiProvider = Rec
    try:
        verify.run(regions, index, 3000)
    finally:
        tp.TsunamiProvider = real
    with open(out, "w", encoding="utf-8") as fh:
        for s in seen:
            fh.write(json.dumps(s) + "\n")
    return {"points": len(seen)}


# --- run: loader vs full, scale ---------------------------------------------------------------------------
def run(mode: str, d: Path, count: int, pts_file: Path, threads: list[int], cache_mib: float | None,
        per_source: int | None, point_sources: int | None = None) -> dict[str, Any]:
    m0 = mem()
    t0 = time.perf_counter()
    refs = _refs(d, count)
    pts = _load_points(pts_file, min(count, point_sources or count), per_source)
    m_pts = mem()
    if mode == "loader":
        kw = {} if cache_mib is None else {"geometry_cache_bytes": int(cache_mib * MiB)}
        loader = RegionalIndexLoader(_settings(**kw))
        start_s = time.perf_counter() - t0

        def call(k, x, y):
            with loader.session([refs[k]]) as s:
                r = relation.ComponentIndex(s.candidates(x, y)).search(x, y)
            return json.dumps(r, sort_keys=True)
    else:
        cands = []
        for r in refs:
            db = sqlite3.connect(f"file:{r.path}?mode=ro", uri=True)
            cands += [relation.Candidate(r.source_id, ref, wkb, val, det) for ref, wkb, val, det in
                      db.execute("SELECT feature_ref, wkb, validity, detail FROM components ORDER BY id")]
            db.close()
        index = relation.ComponentIndex(cands)
        del cands
        gc.collect()
        start_s = time.perf_counter() - t0
        sid = {k: r.source_id for k, r in enumerate(refs)}

        def call(k, x, y):
            r = index.search(x, y)
            r["features"] = [f for f in r["features"] if f["source_id"] == sid[k]]
            return json.dumps(r, sort_keys=True)
    m_start = mem()
    passes = {}
    first = None
    for name in ("cold", "warm"):
        ms, hashes, errors = [], [], {}
        for k, x, y in pts:
            t = time.perf_counter()
            try:
                hashes.append(hash(call(k, x, y)))
            except LoaderError as exc:
                errors[exc.reason] = errors.get(exc.reason, 0) + 1
                hashes.append(None)
            ms.append((time.perf_counter() - t) * 1000)
        passes[name] = {"search_ms": _stats(ms), "errors": errors, "mem_after": mem()}
        if mode == "loader":
            passes[name]["loader"] = loader.stats()
        first = first or hashes
    par = {}
    for n in threads:                      # n worker threads over a shared counter (no future per point)
        errors: dict[str, int] = {}
        res: list[int | None] = [None] * len(pts)
        lat: list[float] = []
        lock = threading.Lock()
        nxt = [0]

        def worker():
            while True:
                with lock:
                    i = nxt[0]
                    nxt[0] += 1
                if i >= len(pts):
                    return
                k, x, y = pts[i]
                t1 = time.perf_counter()
                try:
                    res[i] = hash(call(k, x, y))
                except LoaderError as exc:
                    with lock:
                        errors[exc.reason] = errors.get(exc.reason, 0) + 1
                ms1 = (time.perf_counter() - t1) * 1000
                with lock:
                    lat.append(ms1)
        t = time.perf_counter()
        ts = [threading.Thread(target=worker) for _ in range(n)]
        [x.start() for x in ts]
        [x.join() for x in ts]
        par[str(n)] = {"equal": sum(1 for a, b in zip(first, res) if a == b and a is not None), "points": len(pts),
                       "errors": errors, "seconds": round(time.perf_counter() - t, 2), "search_ms": _stats(lat),
                       "mem_after": mem()}
        if mode == "loader":
            par[str(n)]["loader"] = loader.stats()
    return {"mode": mode, "sources": count, "point_sources": point_sources or count, "points": len(pts), "index_bytes": sum(os.path.getsize(r.path) for r in refs),
            "start_s": round(start_s, 3), "mem_before": m0, "mem_points_loaded": m_pts, "mem_after_start": m_start,
            "passes": passes, "parallel": par, "settings": resources.as_items(loader.settings) if mode == "loader" else None,
            "platform": platform.platform()}


# --- MB-2: expansion factor -------------------------------------------------------------------------------
BUCKETS = [(0, 100), (100, 1000), (1000, 10000), (10000, 100000), (100000, 10 ** 9)]


def _bytes_of(w: bytes, copies: int, prep: bool) -> float:
    """Heap bytes of one parsed geometry: ``copies`` kept alive at once (glibc's tcache keeps a freed
    block counted as in use, so a single parse after a free reads 0)."""
    gc.collect()
    h0 = heap()
    keep = []
    for _ in range(copies):
        g = shapely.from_wkb(w)
        if prep:
            shapely.prepare(g)
            g.contains(shapely.Point(*g.exterior.coords[0]))      # builds the prepared structures
        keep.append(g)
    h1 = heap()
    del keep
    return (h1 - h0) / copies


def kfactor(index: Path, flood_index: Path | None, per_bucket: int = 150) -> dict[str, Any]:
    wkbs: list[bytes] = []
    for path in (index, flood_index):
        if path is None:
            continue
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        by: dict[int, list[bytes]] = {i: [] for i in range(len(BUCKETS))}
        seen = {i: 0 for i in range(len(BUCKETS))}
        rnd = random.Random(2)
        for (w,) in db.execute("SELECT wkb FROM components"):            # valid and pending: both are parsed
            n = (len(w) - 9) // 16
            i = next(i for i, (lo, hi) in enumerate(BUCKETS) if lo <= n < hi)
            seen[i] += 1
            if len(by[i]) < per_bucket:
                by[i].append(w)
            else:
                j = rnd.randrange(seen[i])                                  # reservoir sample
                if j < per_bucket:
                    by[i][j] = w
        big = db.execute("SELECT wkb FROM components ORDER BY length(wkb) DESC LIMIT 3").fetchall()
        db.close()
        for lst in by.values():
            wkbs += lst
        wkbs += [w for (w,) in big if w not in wkbs]
    out, points_ = {}, []
    for i, (lo, hi) in enumerate(BUCKETS):
        sel = [w for w in wkbs if lo <= (len(w) - 9) // 16 < hi]
        if not sel:
            continue
        res = {}
        for prep in (False, True):
            ms = [(_bytes_of(w, 8 if len(w) < 200_000 else 3, prep), len(w)) for w in sel]
            if not prep:
                points_ += ms
            ratios = [a / b for a, b in ms]
            res["prepared" if prep else "plain"] = {
                "n": len(ms), "wkb_bytes_max": max(b for _, b in ms), "bytes_max": int(max(a for a, _ in ms)),
                "ratio_median": round(sorted(ratios)[len(ratios) // 2], 3), "ratio_max": round(max(ratios), 3)}
        out[f"{lo}-{hi}"] = res
    # envelope expanded <= k x wkb + fixed: k from the components of 1000+ vertices (fixed part negligible)
    k = max(a / b for a, b in points_ if b >= 16_000)
    fixed = max(a - k * b for a, b in points_)
    # the engine's per-candidate memory: ComponentIndex over n small candidates, and a search result
    small = [w for w in wkbs if (len(w) - 9) // 16 < 100][:150]
    geoms = [shapely.from_wkb(w) for w in small] * 7
    engine = {}
    for n in (100, 1000):
        cands = [relation.Candidate("s", f"r{i}", g, "valid") for i, g in enumerate(geoms[:n])]
        gc.collect()
        h0 = heap()
        ix = relation.ComponentIndex(cands)
        engine[str(n)] = {"bytes": heap() - h0, "per_candidate": round((heap() - h0) / n, 1)}
        del ix
    return {"buckets": out, "envelope": {"k": round(k, 4), "fixed_bytes": int(fixed) + 1,
                                         "measured_components": len(points_)},
            "engine_index": engine, "platform": platform.platform(),
            "note": "heap = glibc mallinfo2 (malloc'd bytes); Python object headers from pymalloc are not included"}


# --- MB-3: candidate bytes per point ----------------------------------------------------------------------
def candsum(index_v2: Path, pts_file: Path, flood_index: Path | None, flood_points: Path | None) -> dict[str, Any]:
    out = {}

    def per_point(db, sql, pts):
        sums, counts = [], []
        for x, y in pts:
            n, b = db.execute(sql, (x, x, y, y)).fetchone()
            sums.append(b or 0)
            counts.append(n)
        return {"points": len(pts), "wkb_bytes": _stats(sums), "candidates": _stats(counts)}
    pts = [(p["lon"], p["lat"]) for p in map(json.loads, pts_file.read_text("utf-8").splitlines()) if p]
    db = sqlite3.connect(f"file:{index_v2}?mode=ro", uri=True)
    sql = ("SELECT count(*), sum(length(wkb)) FROM components WHERE minx <= ? AND maxx >= ? AND miny <= ? AND maxy >= ?")
    out["tsunami_check_points"] = per_point(db, sql, pts)
    bb = db.execute("SELECT min(minx), min(miny), max(maxx), max(maxy) FROM components").fetchone()
    rnd = random.Random(9)
    boxes = db.execute("SELECT minx, miny, maxx, maxy FROM components").fetchall()
    grid = [(rnd.uniform(b[0], b[2]), rnd.uniform(b[1], b[3])) for b in rnd.sample(boxes, 5000)]
    out["tsunami_in_component_boxes"] = per_point(db, sql, grid)
    out["tsunami_extent"] = bb
    db.close()
    if flood_index and flood_points:
        fp = [json.loads(line) for line in flood_points.read_text("utf-8").splitlines() if line.strip()]
        db = sqlite3.connect(f"file:{flood_index}?mode=ro", uri=True)
        out["flood_601_points"] = per_point(db, sql, [(p["lon"], p["lat"]) for p in fp])
        out["flood_pairs"] = sum(len(p.get("pairs", [])) for p in fp)
        db.close()
    return out


# --- MB-4: SQLite page cache ------------------------------------------------------------------------------
def sqlite_mem(d: Path, count: int, pts_file: Path, connections: int, cache_kib: int) -> dict[str, Any]:
    refs = _refs(d, count)
    pts = _load_points(pts_file, count)
    gc.collect()
    m0 = mem()
    conns = []
    for i in range(connections):
        r = refs[i % len(refs)]
        c = sqlite3.connect(f"file:{r.path}?mode=ro", uri=True, check_same_thread=False)
        c.execute(f"PRAGMA cache_size = -{cache_kib}")
        conns.append((i % len(refs), c))
    m1 = mem()
    for i, (k, c) in enumerate(conns):          # read every page a connection's source has, twice
        for kk, x, y in pts:
            if kk == k:
                c.execute("SELECT c.id, length(c.wkb) FROM component_rtree r JOIN components c ON c.id = r.id WHERE "
                          "r.minx <= ? AND r.maxx >= ? AND r.miny <= ? AND r.maxy >= ?", (x, x, y, y)).fetchall()
        c.execute("SELECT sum(length(wkb)), count(*) FROM components").fetchone()
        c.execute("SELECT max(substr(wkb, 1, 1)) FROM components").fetchone()
    m2 = mem()
    return {"connections": connections, "cache_kib": cache_kib, "sources": count, "mem_before": m0,
            "mem_after_open": m1, "mem_after_reads": m2,
            "rss_per_connection_open": (m1["rss"] - m0["rss"]) / connections if m0["rss"] else None,
            "rss_per_connection_read": (m2["rss"] - m0["rss"]) / connections if m0["rss"] else None,
            "anon_per_connection": ((m2["cg_stat"].get("anon", 0) - m0["cg_stat"].get("anon", 0)) / connections
                                    if m0["cg_stat"] else None)}


# --- MB-5 / MB-6: soak ------------------------------------------------------------------------------------
def _second_generation(d: Path) -> layout.IndexRef:
    """A copy of synthetic source 01 under generation ``m2`` (same rows): for the switch test only."""
    src, dst = d / "measurement-synth-01.sqlite", d / "measurement-synth-01.m2.sqlite"
    if not dst.exists():
        import shutil
        shutil.copyfile(src, dst)
        db = sqlite3.connect(dst)
        db.execute("UPDATE meta SET value = ? WHERE key = 'generation'", (json.dumps("m2"),))
        db.commit()
        db.close()
    return layout.describe(dst)


def soak(d: Path, count: int, pts_file: Path, seconds: float, threads: int, cache_mib: float | None,
         concentrated: float, sample_s: float, settings_over: dict | None, switch_s: float = 0.0,
         server_regions: Path | None = None, flood_index: Path | None = None, real_index: Path | None = None,
         api_share: float = 0.0) -> dict[str, Any]:
    """``real_index``: search that one real index (the points unshifted) instead of the synthetic sources.
    ``server_regions`` + ``flood_index``: the process also holds today's Location API with address and flood
    (full in memory, the 4-N.5 configuration's M_base) and ``api_share`` of the requests call it first."""
    srv = None
    if server_regions:
        from hererisk.location import server
        srv = server.build_server("127.0.0.1", 0, address_regions=server_regions, flood_index=flood_index)
        # one request before the threads: the providers' prepared region geometries (flood / tsunami _Region,
        # shapely.prepare) crash the process when their first use is concurrent (pre-existing, Phase 4-N.4
        # report). This warm-up is the measurement's workaround only; the providers are not changed here
        srv.location_api.handle("GET", "/api/v1/location", "lat=35.68&lon=139.76")
    if real_index:
        refs = [layout.describe(real_index)]
        pts = [(0, b["lon"], b["lat"]) for b in map(json.loads, pts_file.read_text("utf-8").splitlines())]
    else:
        refs = _refs(d, count)
        pts = _load_points(pts_file, count)
    api_calls = {"ok": 0, "other": 0}
    gens = [refs[0], _second_generation(d)] if switch_s else [refs[0]]
    gen_seen: dict[str, int] = {}
    kw = dict(settings_over or {})
    if cache_mib is not None:
        kw["geometry_cache_bytes"] = int(cache_mib * MiB)
    loader = RegionalIndexLoader(_settings(**kw))

    t_start = time.monotonic()

    def call(k, x, y):
        ref = refs[k]
        if k == 0 and switch_s:                  # source 01 switches generation every switch_s seconds
            ref = gens[int((time.monotonic() - t_start) / switch_s) % 2]
        with loader.session([ref]) as s:
            r = relation.ComponentIndex(s.candidates(x, y)).search(x, y)
            if k == 0:
                g = s.generations[ref.source_id]
                with lock:
                    gen_seen[g] = gen_seen.get(g, 0) + 1
        return hash(json.dumps(r, sort_keys=True))
    lock = threading.Lock()
    # expected answers: one sequential pass with a cache of 0 (the answer does not depend on the cache)
    ref_loader = RegionalIndexLoader(_settings(geometry_cache_bytes=0))
    rnd = random.Random(13)
    sample_idx = rnd.sample(range(len(pts)), min(20000, len(pts)))
    expect = {}
    for i in sample_idx:
        k, x, y = pts[i]
        with ref_loader.session([refs[k]]) as s:
            expect[i] = hash(json.dumps(relation.ComponentIndex(s.candidates(x, y)).search(x, y), sort_keys=True))
    ref_loader.close()
    del ref_loader
    gc.collect()
    hot = sample_idx[:50]
    stop = time.monotonic() + seconds
    counts = {"ok": 0, "differs": 0}
    errors: dict[str, int] = {}
    lat: list[float] = []
    timeline = []
    max_handles = [0]
    seen, lat_max = [0], [0.0]

    def worker(seed):
        r = random.Random(seed)
        while time.monotonic() < stop:
            i = r.choice(hot) if r.random() < concentrated else r.choice(sample_idx)
            k, x, y = pts[i]
            t1 = time.perf_counter()
            if srv is not None and r.random() < api_share:
                code = srv.location_api.handle("GET", "/api/v1/location", f"lat={y}&lon={x}").status
                with lock:
                    api_calls["ok" if code == 200 else "other"] += 1
            try:
                h = call(k, x, y)
                ms1 = (time.perf_counter() - t1) * 1000
                with lock:
                    counts["ok" if h == expect[i] else "differs"] += 1
                    seen[0] += 1                    # bounded reservoir: the harness must not grow with time
                    if len(lat) < RESERVOIR:
                        lat.append(ms1)
                    else:
                        j = r.randrange(seen[0])
                        if j < RESERVOIR:
                            lat[j] = ms1
                    lat_max[0] = max(lat_max[0], ms1)
            except LoaderError as exc:
                with lock:
                    errors[exc.reason] = errors.get(exc.reason, 0) + 1
    m0 = mem()
    ts = [threading.Thread(target=worker, args=(s,)) for s in range(threads)]
    [t.start() for t in ts]
    while any(t.is_alive() for t in ts):
        time.sleep(sample_s)
        st = loader.stats()
        max_handles[0] = max(max_handles[0], len(loader.handles()))
        timeline.append({"t": round(seconds - (stop - time.monotonic()), 1), **mem(),
                         "cache_used": st["cache"]["used_bytes"], "transient_used": st["transient"]["used_bytes"],
                         "searches": counts["ok"] + counts["differs"]})
    [t.join() for t in ts]
    lat.sort()
    rss = [p["rss"] for p in timeline if p["rss"]]
    return {"sources": count, "threads": threads, "seconds": seconds, "concentrated_share": concentrated,
            "results": counts, "errors": errors, "search_ms": _stats(lat) | {"max": round(lat_max[0], 4)} if lat else None,
            "latency_samples": len(lat), "mem_start": m0, "mem_end": mem(),
            "rss_max": max(rss) if rss else None, "rss_last": rss[-1] if rss else None,
            "timeline": timeline, "loader": loader.stats(), "settings": resources.as_items(loader.settings),
            "generation_switch_s": switch_s, "generations_seen_for_source_01": gen_seen,
            "max_open_handles_sampled": max_handles[0], "handles_at_end": loader.handles(),
            "with_server": bool(srv), "api_share": api_share, "api_calls": api_calls,
            "index": "real" if real_index else "synthetic"}


# --- MB-1: M_base per configuration ----------------------------------------------------------------------
def mbase(server_parts: list[str], regions: Path, flood_index: Path | None, tsunami_index: Path | None,
          admin_index: Path | None, refs_dir: Path | None, refs_count: int) -> dict[str, Any]:
    """RSS after imports, then after each part is built (no search): the existing Location API providers
    (``address`` / ``flood`` / ``tsunami`` = today's full in-memory tsunami provider), the Location
    Resolver and the Loader with ``refs_count`` index handles opened."""
    from hererisk.location import server
    from hererisk.location.resolver import LocationResolver
    gc.collect()
    steps = [{"part": "imports", **mem()}]
    keep = []
    if server_parts:
        keep.append(server.build_server("127.0.0.1", 0, address_regions=regions,
                                        flood_index=flood_index if "flood" in server_parts else None,
                                        tsunami_index=tsunami_index if "tsunami" in server_parts else None))
        gc.collect()
        steps.append({"part": "server:" + "+".join(server_parts), **mem()})
    if admin_index:
        keep.append(LocationResolver(admin_index, regions_file=regions, verify_sources=False))
        steps.append({"part": "location_resolver", **mem()})
    if refs_dir:
        loader = RegionalIndexLoader(_settings())
        refs = _refs(refs_dir, refs_count)
        for r in refs:                       # opens each handle once (no geometry is read)
            with loader.session([r]):
                pass
        keep.append(loader)
        steps.append({"part": f"loader:{refs_count}_handles", **mem(), "handles": len(loader.handles())})
    return {"steps": steps, "platform": platform.platform()}


# --- MB-9: cache size sweep -------------------------------------------------------------------------------
def sweep(d: Path, count: int, pts_file: Path, sizes: list[float], per_source: int | None) -> dict[str, Any]:
    refs = _refs(d, count)
    pts = _load_points(pts_file, count, per_source)
    rnd = random.Random(17)
    stream = [pts[rnd.randrange(len(pts))] for _ in range(3 * len(pts))]     # repeats, like real traffic
    out = []
    for mib in sizes:
        loader = RegionalIndexLoader(_settings(geometry_cache_bytes=int(mib * MiB)))
        ms = []
        for k, x, y in stream:
            t = time.perf_counter()
            with loader.session([refs[k]]) as s:
                relation.ComponentIndex(s.candidates(x, y)).search(x, y)
            ms.append((time.perf_counter() - t) * 1000)
        st = loader.stats()
        out.append({"cache_mib": mib, "hit_rate": st["cache"]["hit_rate"], "search_ms": _stats(ms),
                    "cache_peak_bytes": st["cache"]["peak_bytes"], "evictions": st["cache"]["evictions"],
                    "rss": _status("VmRSS")})
        loader.close()
        del loader
        gc.collect()
    return {"sources": count, "stream": len(stream), "sizes": out}


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="python -m hererisk.research.loader_measure")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("synth")
    a.add_argument("--index-v2", type=Path, required=True)
    a.add_argument("--count", type=int, required=True)
    a.add_argument("--out-dir", type=Path, required=True)
    a = sub.add_parser("points")
    a.add_argument("--regions", type=Path, required=True)
    a.add_argument("--index", type=Path, required=True)
    a.add_argument("--out", type=Path, required=True)
    for name in ("run", "sqlite", "soak", "sweep"):
        a = sub.add_parser(name)
        a.add_argument("--dir", type=Path, required=True)
        a.add_argument("--count", type=int, required=True)
        a.add_argument("--points", type=Path, required=True)
        a.add_argument("--per-source", type=int)
        if name == "run":
            a.add_argument("--mode", choices=("loader", "full"), required=True)
            a.add_argument("--threads", default="8,32")
            a.add_argument("--cache-mib", type=float)
            a.add_argument("--point-sources", type=int, help="search only the first K sources' points")
        if name == "sqlite":
            a.add_argument("--connections", type=int, required=True)
            a.add_argument("--cache-kib", type=int, required=True)
        if name == "soak":
            a.add_argument("--seconds", type=float, required=True)
            a.add_argument("--threads", type=int, default=16)
            a.add_argument("--cache-mib", type=float)
            a.add_argument("--concentrated", type=float, default=0.3)
            a.add_argument("--sample-s", type=float, default=10.0)
            a.add_argument("--set", default="{}", help="JSON of ResourceSettings fields to override")
            a.add_argument("--switch-s", type=float, default=0.0, help="alternate source 01's generation")
            a.add_argument("--server-regions", type=Path)
            a.add_argument("--flood-index", type=Path)
            a.add_argument("--real-index", type=Path)
            a.add_argument("--api-share", type=float, default=0.0)
        if name == "sweep":
            a.add_argument("--cache-mib", default="0,1,4,16,64,256")
    a = sub.add_parser("mbase")
    a.add_argument("--server", default="", help="comma list of address,flood,tsunami (existing providers)")
    a.add_argument("--regions", type=Path, required=True)
    a.add_argument("--flood-index", type=Path)
    a.add_argument("--tsunami-index", type=Path)
    a.add_argument("--admin-index", type=Path)
    a.add_argument("--refs-dir", type=Path)
    a.add_argument("--refs-count", type=int, default=1)
    a = sub.add_parser("kfactor")
    a.add_argument("--index", type=Path, required=True)
    a.add_argument("--flood-index", type=Path)
    a = sub.add_parser("candsum")
    a.add_argument("--index-v2", type=Path, required=True)
    a.add_argument("--points", type=Path, required=True)
    a.add_argument("--flood-index", type=Path)
    a.add_argument("--flood-points", type=Path)
    x = p.parse_args(argv)
    if x.cmd == "synth":
        out = synth(x.index_v2, x.count, x.out_dir)
    elif x.cmd == "points":
        out = points(x.regions, x.index, x.out)
    elif x.cmd == "run":
        out = run(x.mode, x.dir, x.count, x.points, [int(t) for t in x.threads.split(",") if t], x.cache_mib, x.per_source,
                  x.point_sources)
    elif x.cmd == "mbase":
        out = mbase([v for v in x.server.split(",") if v], x.regions, x.flood_index, x.tsunami_index, x.admin_index,
                    x.refs_dir, x.refs_count)
    elif x.cmd == "kfactor":
        out = kfactor(x.index, x.flood_index)
    elif x.cmd == "candsum":
        out = candsum(x.index_v2, x.points, x.flood_index, x.flood_points)
    elif x.cmd == "sqlite":
        out = sqlite_mem(x.dir, x.count, x.points, x.connections, x.cache_kib)
    elif x.cmd == "soak":
        out = soak(x.dir, x.count, x.points, x.seconds, x.threads, x.cache_mib, x.concentrated, x.sample_s,
                   json.loads(x.set), x.switch_s, x.server_regions, x.flood_index, x.real_index, x.api_share)
    else:
        out = sweep(x.dir, x.count, x.points, [float(v) for v in x.cache_mib.split(",")], x.per_source)
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
