"""Display geometry of component polygons for a map view (Phase MAP-1B). For drawing only.

``shapes(geometries, usable, view)`` -> one ``Shape`` (or None: not in the view) per component, in order:

* a usable (valid) component: the part inside the view box, simplified with ``view.tolerance`` (degrees; topology
  preserved, so no zone and no hole disappears) and rounded to ``view.decimals``. If a step gives an invalid or
  changed structure, the step before it is used (``Shape.steps``). Always a valid Polygon / MultiPolygon
* any other component: never an area (its inside is undecided). Only its rings as lines, cut at the view box,
  simplified and rounded; ``geometry`` None when no line of it is in the view: the component may still cover the
  view, so the caller must say so (``kind`` "hidden"), never drop it

The inputs are never changed or repaired, and nothing here may be used to decide a point: that is
``hererisk.common.polygon.relation`` on the stored geometry. No hazard meaning, no merging.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
import shapely

AREA, OUTLINE, HIDDEN = "area", "outline", "hidden"
FULL, NOT_ROUNDED, CLIPPED_ONLY = "simplified_rounded", "simplified", "clipped_only"


@dataclass(frozen=True)
class View:
    """``box``: minx, miny, maxx, maxy; ``tolerance``: the largest simplification distance, in degrees."""
    box: tuple[float, float, float, float]
    tolerance: float
    decimals: int = 6


@dataclass(frozen=True)
class Shape:
    kind: str                       # AREA / OUTLINE / HIDDEN
    geometry: Any | None
    steps: str | None = None        # which steps were kept
    vertices_clipped: int = 0       # inside the view, before the simplification
    area_clipped: float = 0.0       # squared degrees (AREA only)
    area: float = 0.0


def _polygons(g: Any) -> Any | None:
    """The polygon parts of ``g`` (an intersection may add points / lines where only edges touch)."""
    parts = [p for p in shapely.get_parts(g) if p.geom_type == "Polygon" and not p.is_empty] \
        if g.geom_type != "Polygon" else ([] if g.is_empty else [g])
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else shapely.multipolygons(parts)


def _clip_area(g: Any, clipped: Any, view: Any) -> Any | None:
    """``clip_by_rect`` (fast) when it gave a valid result, else the exact intersection."""
    if not clipped.is_empty and clipped.is_valid:
        p = _polygons(clipped)
        if p is not None:
            return p
    return _polygons(shapely.intersection(g, view))


def _structure(g: Any) -> tuple[int, int]:
    return shapely.get_num_geometries(g), int(sum(shapely.get_num_interior_rings(shapely.get_parts(g))))


def _round(g: Any, decimals: int) -> Any:
    return shapely.transform(g, lambda a: np.round(a, decimals))


def _area(g: Any, view: View) -> Shape:
    chosen, steps = g, CLIPPED_ONLY
    s = shapely.simplify(g, view.tolerance, preserve_topology=True)
    if not s.is_empty and s.is_valid and _structure(s) == _structure(g):
        chosen, steps = s, NOT_ROUNDED
        r = _round(s, view.decimals)
        if r.is_valid and r.area > 0:
            chosen, steps = r, FULL
    return Shape(AREA, shapely.orient_polygons(chosen), steps, int(shapely.get_num_coordinates(g)), g.area, chosen.area)


def _outline(g: Any, view: View) -> Shape:
    lines = [p for p in shapely.get_parts(shapely.clip_by_rect(shapely.boundary(g), *view.box))
             if p.geom_type in ("LineString", "LinearRing") and p.length > 0]
    if not lines:
        return Shape(HIDDEN, None)
    n = int(sum(shapely.get_num_coordinates(p) for p in lines))
    out, steps = [], FULL
    for line in lines:
        s = shapely.simplify(line, view.tolerance, preserve_topology=True)
        r = _round(s, view.decimals)
        if r.length > 0:
            out.append(r)
        else:                                     # shorter than the rounding step: kept as it is
            out.append(line)
            steps = CLIPPED_ONLY
    return Shape(OUTLINE, out[0] if len(out) == 1 else shapely.multilinestrings(out), steps, n)


def shapes(geometries: Sequence[Any], usable: Sequence[bool], view: View) -> list[Shape | None]:
    if len(geometries) != len(usable):
        raise ValueError("one usable flag per geometry")
    if not len(geometries):
        return []
    gs = np.asarray(geometries, dtype=object)
    ok = np.asarray(usable, dtype=bool)
    rect = shapely.box(*view.box)
    clipped = np.full(len(gs), None, dtype=object)
    clipped[ok] = shapely.clip_by_rect(gs[ok], *view.box)
    out: list[Shape | None] = []
    for g, c, valid in zip(gs, clipped, ok):
        if not valid:
            out.append(_outline(g, view))
            continue
        p = _clip_area(g, c, rect)
        out.append(None if p is None else _area(p, view))     # None: at most an edge touches the view
    return out
