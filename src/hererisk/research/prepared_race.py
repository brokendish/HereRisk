"""Phase 4-N.4 / 4-N.4.1: first concurrent use of a freshly ``shapely.prepare``d geometry.

    python -X faulthandler -m hererisk.research.prepared_race --n03 <N03 ZIP> --pref 13 --mode MODE
        [--iterations 40] [--threads 16]

Builds the prefecture's N03 union (as ``flood.reference_v01._Region`` / ``tsunami.reference_v01._Region`` do), then per
iteration a new copy of it and of its boundary, and lets ``--threads`` threads use them at the same moment
(``dwithin`` on the polygon and on the boundary, ``contains``) at four points: inside, central, just outside
the boundary within the envelope, and outside the envelope. Modes:

* ``prepared``    prepare, no warm-up (the code before Phase 4-N.4.1): aborts or hangs
* ``warm_simple`` prepare and one use at one inside point first: survives in the runs made, but the p95 of
                  the concurrent calls stays ~80 ms because other lazy indexes are still built concurrently
                  (incomplete; not adopted)
* ``warm_all``    prepare and one use at every probe point first (complete only for these probe paths)
* ``locked``      prepare, every use under one lock (the Phase 4-N.4.1 fix: safe whatever GEOS builds lazily)
* ``unprepared``  no prepare (safe, about 100 times slower per call on this union)

GEOS builds a prepared geometry's indexes lazily, per operation and per code path, on first use; two threads
doing it at once corrupt the heap (glibc "unaligned tcache chunk" / "corrupted size", segmentation fault) or
hang (Python 3.14.3, shapely 2.2.0, GEOS 3.14.1, aarch64 Linux). Prints the call times. Research only.
"""

from __future__ import annotations

import argparse
import json
import threading
import time

import shapely

from hererisk.location.n03_municipality import _read_file

MODES = ("prepared", "warm_simple", "warm_all", "locked", "unprepared")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m hererisk.research.prepared_race")
    p.add_argument("--n03", required=True)
    p.add_argument("--pref", required=True)
    p.add_argument("--mode", choices=MODES, required=True)
    p.add_argument("--iterations", type=int, default=40)
    p.add_argument("--threads", type=int, default=16)
    a = p.parse_args(argv)
    _, items = _read_file(a.n03, a.pref)
    wkb = shapely.to_wkb(shapely.union_all([g for _, g, _ in items]))
    base = shapely.from_wkb(wkb)
    minx, miny, maxx, maxy = base.bounds
    shell = (base if base.geom_type == "Polygon" else max(base.geoms, key=lambda g: g.area)).exterior
    c = shell.interpolate(0.37, normalized=True)
    centre = shapely.Point((minx + maxx) / 2, (miny + maxy) / 2)
    pts = [base.representative_point(), centre, shapely.Point(c.x + 2e-5, c.y + 2e-5),
           shapely.Point(minx - 0.01, miny - 0.01)]
    lat: list[float] = []
    for _ in range(a.iterations):
        geom = shapely.from_wkb(wkb)
        edge = geom.boundary
        lock = threading.Lock()
        if a.mode != "unprepared":
            shapely.prepare(geom)
            shapely.prepare(edge)
        for q in {"warm_simple": pts[:1], "warm_all": pts}.get(a.mode, []):
            shapely.dwithin(geom, q, 1e-4), geom.contains(q), shapely.dwithin(edge, q, 1e-4)
        bar = threading.Barrier(a.threads)

        def work(k: int) -> None:
            bar.wait()
            for j in range(6):
                q = pts[(k + j) % len(pts)]
                t = time.perf_counter()
                if a.mode == "locked":
                    with lock:
                        shapely.dwithin(geom, q, 1e-4), geom.contains(q), shapely.dwithin(edge, q, 1e-4)
                else:
                    shapely.dwithin(geom, q, 1e-4), geom.contains(q), shapely.dwithin(edge, q, 1e-4)
                lat.append((time.perf_counter() - t) * 1000)
        ts = [threading.Thread(target=work, args=(k,)) for k in range(a.threads)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    lat.sort()
    print(json.dumps({"mode": a.mode, "iterations": a.iterations, "survived": True,
                      "call_ms_median": round(lat[len(lat) // 2], 3), "call_ms_p95": round(lat[int(0.95 * len(lat))], 3)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
