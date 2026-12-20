"""How much of a view lies inside a set of prefectures (Phase MAP-1B), from the N03 admin index.

A data set is prepared for its service prefectures only, so "no zone drawn" outside them says nothing. ``cover``:

* ``inside``   the prefectures hold the whole view (gaps narrower than the Location Resolver's 10 m tolerance, as
               between N03 features, do not count)
* ``partial``  part of the view is outside them: another prefecture, or the sea (N03 has no sea; not told apart)
* ``outside``  none of the view is inside them

Areas are read one at a time and cut to the view, on the Location Resolver's own connections and reservation pool
(its limits are for the few areas near a point, so the whole candidate list is not loaded at once here).

``region`` + ``relation`` (Phase MAP-1D): the same answer for any number of data sets from one reading of the areas.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Iterable

import shapely

from hererisk.location.n03_municipality import BOUNDARY_TOLERANCE_M
from hererisk.location.resolver import LocationResolver, ResolverBusy, ResolverFailed

INSIDE, PARTIAL, OUTSIDE = "inside", "partial", "outside"
MAX_AREAS = 2000
MAX_CUT_VERTICES = 200_000


_AREAS = ("SELECT a.id, a.prefecture_code, a.prefecture_name, length(a.wkb), a.vertices FROM area_rtree r "
          "JOIN areas a ON a.id = r.id WHERE r.maxx >= ? AND r.minx <= ? AND r.maxy >= ? AND r.miny <= ? "
          "ORDER BY a.id LIMIT ?")


@dataclass(frozen=True)
class Region:
    prefectures: dict[str, str]             # code -> name: those found in the view, by code
    unidentified: bool                      # part of the view is in none of them: the sea, or not in the admin index


@dataclass(frozen=True)
class Cover:
    state: str
    other_prefectures: tuple[str, ...]      # registered prefectures in the view that are not in the set


def cover(resolver: LocationResolver, bbox: tuple[float, float, float, float], prefectures: Iterable[str]) -> Cover:
    """Raises ResolverFailed (busy / limits / read failure): never a guess."""
    wanted = set(prefectures)
    view = shapely.box(*bbox)
    mine, others, vertices = [], set(), 0
    try:
        with resolver._slot() as conn:
            rows = conn.execute(
                "SELECT a.id, a.prefecture_code, length(a.wkb), a.vertices FROM area_rtree r JOIN areas a ON a.id = r.id "
                "WHERE r.maxx >= ? AND r.minx <= ? AND r.maxy >= ? AND r.miny <= ? ORDER BY a.id LIMIT ?",
                (bbox[0], bbox[2], bbox[1], bbox[3], MAX_AREAS + 1)).fetchall()
            if len(rows) > MAX_AREAS:
                raise ResolverFailed("too_many_candidates")
            for rid, pref, n, v in rows:
                if pref not in wanted and pref in others:
                    continue
                with resolver._reserved([(n, v)]):
                    g = resolver._geometry(conn, rid, n, v)
                    cut = shapely.intersection(g, view) if shapely.intersects(g, view) else None
                    del g
                if cut is None or cut.area == 0:
                    continue
                if pref not in wanted:
                    others.add(pref)
                    continue
                vertices += int(shapely.get_num_coordinates(cut))
                if vertices > MAX_CUT_VERTICES:
                    raise ResolverFailed("too_many_segments")
                mine.append(cut)
        if not mine:
            return Cover(OUTSIDE, tuple(sorted(others)))
        rest = shapely.difference(view, shapely.union_all(mine))
        gap = BOUNDARY_TOLERANCE_M / 111320.0 / 2
        whole = not others and shapely.buffer(rest, -gap).is_empty
        return Cover(INSIDE if whole else PARTIAL, tuple(sorted(others)))
    except (sqlite3.Error, shapely.errors.GEOSException, ValueError, TypeError) as exc:
        raise ResolverFailed("read_failed") from exc
    except MemoryError:
        raise ResolverFailed("memory") from None


def region(resolver: LocationResolver, bbox: tuple[float, float, float, float], deadline: float) -> Region:
    """The prefectures of a view. Raises ResolverFailed (ResolverBusy after ``deadline``): never a guess."""
    view = shapely.box(*bbox)
    names, cuts, vertices = {}, [], 0
    try:
        with resolver._slot() as conn:
            rows = conn.execute(_AREAS, (bbox[0], bbox[2], bbox[1], bbox[3], MAX_AREAS + 1)).fetchall()
            if len(rows) > MAX_AREAS:
                raise ResolverFailed("too_many_candidates")
            for rid, pref, name, n, v in rows:
                if time.monotonic() > deadline:
                    raise ResolverBusy("deadline")
                with resolver._reserved([(n, v)]):
                    g = resolver._geometry(conn, rid, n, v)
                    cut = shapely.intersection(g, view) if shapely.intersects(g, view) else None
                    del g
                if cut is None or cut.area == 0:
                    continue
                vertices += int(shapely.get_num_coordinates(cut))
                if vertices > MAX_CUT_VERTICES:
                    raise ResolverFailed("too_many_segments")
                names[pref] = name
                cuts.append(cut)
            rest = shapely.difference(view, shapely.union_all(cuts)) if cuts else view
            gap = BOUNDARY_TOLERANCE_M / 111320.0 / 2
            return Region(dict(sorted(names.items())), not shapely.buffer(rest, -gap).is_empty)
    except (sqlite3.Error, shapely.errors.GEOSException, ValueError, TypeError) as exc:
        raise ResolverFailed("read_failed") from exc
    except MemoryError:
        raise ResolverFailed("memory") from None


def relation(found: Region, prefectures: Iterable[str]) -> str:
    """``inside`` / ``partial`` / ``outside`` as ``cover`` says it for these prefectures."""
    here, wanted = set(found.prefectures), set(prefectures)
    if not here & wanted:
        return OUTSIDE
    return INSIDE if here <= wanted and not found.unidentified else PARTIAL
