"""Phase 4-N.4 finding: concurrent first use of a freshly ``shapely.prepare``d geometry corrupts the heap.

    python -X faulthandler -m hererisk.research.prepared_race --n03 <N03 ZIP> --pref 13 --mode prepared|warmed

Builds the prefecture's N03 union (as ``flood_provider._Region`` / ``tsunami_provider._Region`` do), prepares
it and its boundary, then lets 16 threads use them at the same moment (``dwithin`` / ``contains``), with a
new prepared geometry per iteration. ``prepared``: the process aborts (glibc "unaligned tcache chunk" /
"corrupted size", or a segmentation fault; Python 3.14.3, shapely 2.2.0, GEOS 3.14.1, aarch64 Linux).
``warmed``: one single-threaded use right after ``prepare`` -> no abort. No Loader, no SQLite involved.
Research only: it changes nothing; the providers are fixed (or not) by a separate, approved change.
"""

from __future__ import annotations

import argparse
import json
import threading

import shapely

from hererisk.location.n03_municipality import _read_file


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m hererisk.research.prepared_race")
    p.add_argument("--n03", required=True)
    p.add_argument("--pref", required=True)
    p.add_argument("--mode", choices=("prepared", "warmed"), required=True)
    p.add_argument("--iterations", type=int, default=40)
    p.add_argument("--threads", type=int, default=16)
    a = p.parse_args(argv)
    _, items = _read_file(a.n03, a.pref)
    wkb = shapely.to_wkb(shapely.union_all([g for _, g, _ in items]))
    c = shapely.from_wkb(wkb).representative_point()
    for _ in range(a.iterations):
        geom = shapely.from_wkb(wkb)
        edge = geom.boundary
        shapely.prepare(geom)
        shapely.prepare(edge)
        if a.mode == "warmed":
            shapely.dwithin(geom, c, 1e-4), shapely.dwithin(edge, c, 1e-4), geom.contains(c)
        bar = threading.Barrier(a.threads)

        def work():
            bar.wait()
            for _ in range(3):
                shapely.dwithin(geom, c, 1e-4), geom.contains(c), shapely.dwithin(edge, c, 1e-4)
        ts = [threading.Thread(target=work) for _ in range(a.threads)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    print(json.dumps({"mode": a.mode, "iterations": a.iterations, "survived": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
