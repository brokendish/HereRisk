"""Phase 4-N.4.1: prepared geometries shared between request threads are used one thread at a time.

GEOS builds a prepared geometry's indexes lazily, per operation, on first use; a concurrent first use
corrupts the heap or hangs (``python -m hererisk.research.prepared_race``, docs/api/regional-index-loader-
impl-v0.1.md 9.1). The fix is a lock in each owner: ``flood.reference_v01._Region``, ``tsunami.reference_v01._Region``,
``n03_municipality.N03Municipalities``. These tests check that every use of the prepared geometries happens
inside that lock, and that the answers are unchanged. (A crash itself cannot be reproduced reliably inside
pytest: it is probabilistic and would kill the test process; the repeated real runs are in the report.)
"""

from __future__ import annotations

import ast
import threading
from pathlib import Path

import pytest

shapely = pytest.importorskip("shapely")

from hererisk.flood import reference_v01 as flood_reference   # noqa: E402
from hererisk.location import n03_municipality   # noqa: E402
from hererisk.tsunami import reference_v01 as tsunami_reference   # noqa: E402
from test_flood_provider import sq, write_n03                                     # noqa: E402

SRC = Path(__file__).resolve().parents[2] / "src" / "hererisk"


class RecordingLock:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.entered = 0
        self.held = False

    def __enter__(self):
        self._lock.acquire()
        self.entered += 1
        self.held = True
        return self

    def __exit__(self, *exc):
        self.held = False
        self._lock.release()


@pytest.mark.parametrize("module", [flood_reference, tsunami_reference])
def test_region_relation_runs_under_its_lock_and_answers_the_same(module) -> None:
    poly = shapely.Polygon(sq(139.0, 35.0, 139.01, 35.01))
    region = module._Region([poly])
    reference = {"in": "inside", "edge": "boundary", "far": None}
    pts = {"in": (139.005, 35.005), "edge": (139.01, 35.005), "far": (139.2, 35.2)}
    rec = RecordingLock()
    region._lock = rec
    seen = []
    real_dwithin = shapely.dwithin

    def checked(*a, **k):
        seen.append(rec.held)
        return real_dwithin(*a, **k)
    module.shapely.dwithin = checked
    try:
        got = {k: region.relation(shapely.Point(x, y), y) for k, (x, y) in pts.items()}
    finally:
        module.shapely.dwithin = real_dwithin
    assert got == reference
    assert rec.entered == 3 and seen and all(seen)


def test_n03_locate_runs_under_its_lock_and_answers_the_same(tmp_path) -> None:
    path = write_n03(tmp_path / "N03-20260101_13_GML.zip", "13", sq(139.0, 35.0, 139.01, 35.01), "テスト都")
    n03 = n03_municipality.N03Municipalities(path)
    before = [n03.locate(35.005, 139.005), n03.locate(35.005, 139.01), n03.locate(35.2, 139.2)]
    rec = RecordingLock()
    n03._lock = rec
    after = [n03.locate(35.005, 139.005), n03.locate(35.005, 139.01), n03.locate(35.2, 139.2)]
    assert after == before and before[0] == ("inside", "13901") and before[2] == ("outside", None)
    assert rec.entered == 3


def _uses_outside_lock(path: Path, names: set[str]) -> list[str]:
    """Methods (except __init__) that touch the prepared attributes outside a ``with self._lock`` block."""
    bad = []
    tree = ast.parse(path.read_text("utf-8"))
    for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
        for fn in [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name != "__init__"]:
            locked: set[int] = set()
            for w in [n for n in ast.walk(fn) if isinstance(n, ast.With)]:
                if any(ast.unparse(i.context_expr) == "self._lock" for i in w.items):
                    locked |= {id(n) for n in ast.walk(w)}
            for n in ast.walk(fn):
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self" \
                        and n.attr in names and id(n) not in locked:
                    bad.append(f"{cls.name}.{fn.name}.{n.attr}")
    return bad


def test_every_use_of_a_prepared_geometry_is_inside_the_lock() -> None:
    assert _uses_outside_lock(SRC / "flood" / "reference_v01.py", {"geom", "edge"}) == []
    assert _uses_outside_lock(SRC / "tsunami" / "reference_v01.py", {"geom", "edge"}) == []
    assert _uses_outside_lock(SRC / "location" / "n03_municipality.py", {"_geoms", "_edges", "_tree"}) == []


def test_no_other_product_module_prepares_a_shared_geometry() -> None:
    owners = {"reference_v01.py", "n03_municipality.py"}   # Phase 4-N.5: the v0.1 tsunami reference
    for p in SRC.rglob("*.py"):
        if "research" in p.parts or p.name in owners:
            continue
        text = p.read_text("utf-8")
        # flood.verify prepares a geometry it creates and uses in one thread (an offline check)
        if p.parts[-2:] == ("flood", "verify.py"):
            continue
        assert "shapely.prepare(" not in text, p
