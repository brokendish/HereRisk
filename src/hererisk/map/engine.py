"""The common polygon fetch of the map (Phase MAP-1B). Knows no hazard: it gets an ``IndexRef``, a view, the
attribute columns to carry (opaque) and limits, and returns encoded features with counts.

    view = map_view(bbox, zoom)
    got = fetch(loader, ref, view, columns, encode, max_components=..., max_bytes=..., deadline=...)

The stored geometries are read batch by batch (``Session.scan``), turned into display geometry
(``hererisk.common.polygon.display``), encoded by the caller's ``encode`` and dropped before the next batch. Above a
limit -> ``LoaderLimit``; any other failure -> ``LoaderError``. Never a partial result.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Sequence

import shapely

from hererisk.common.loader.control import LoaderError, LoaderLimit
from hererisk.common.loader.layout import IndexRef
from hererisk.common.polygon import display
from hererisk.common.polygon.validity import VALID

TILE_PX = 256
TOLERANCE_PX = 0.5
DECIMALS = 6


@dataclass(frozen=True)
class MapView:
    """A view on a Web Mercator map: the box in degrees, its size in pixels at ``zoom``, the display settings."""
    bbox: tuple[float, float, float, float]
    zoom: int
    width_px: float
    height_px: float
    pixel_area: float               # one pixel, in squared degrees, at the view's middle latitude
    display: display.View


def map_view(bbox: tuple[float, float, float, float], zoom: int) -> MapView:
    west, south, east, north = bbox
    px_lon = 360.0 / (TILE_PX * 2 ** zoom)
    px_lat = px_lon * math.cos(math.radians((south + north) / 2))        # the smaller of the two: the stricter one
    return MapView(bbox, zoom, (east - west) / px_lon, (north - south) / px_lat, px_lon * px_lat,
                   display.View(bbox, TOLERANCE_PX * px_lat, DECIMALS))


@dataclass(frozen=True)
class Zone:
    feature_ref: str
    kind: str                       # display.AREA / OUTLINE / HIDDEN
    geometry_json: str              # a GeoJSON geometry, or "null" (HIDDEN)
    validity: str
    attributes: dict[str, Any]


@dataclass(frozen=True)
class Fetched:
    features: list[bytes]
    counts: dict[str, int]
    change: dict[str, Any]          # what the display processing changed (areas only)


def fetch(loader: Any, ref: IndexRef, view: MapView, columns: Sequence[str], encode: Callable[[Zone], bytes], *,
          max_components: int, max_bytes: int, deadline: float) -> Fetched:
    out: list[bytes] = []
    size = 0
    counts = {"features": 0, "areas": 0, "pending": 0, "pending_without_outline": 0}
    before = after = fallback = small = 0
    area0 = area1 = 0.0
    try:
        with loader.session([ref], deadline=deadline) as session:
            for batch in session.scan(ref.source_id, view.bbox, columns, max_components=max_components):
                shapes = display.shapes([c.geometry for c in batch], [c.validity == VALID for c in batch], view.display)
                for item, shape in zip(batch, shapes):
                    if shape is None:                            # only its box meets the view
                        continue
                    if shape.kind == display.AREA:
                        counts["areas"] += 1
                        before += shape.vertices_clipped
                        after += int(shapely.get_num_coordinates(shape.geometry))
                        fallback += shape.steps != display.FULL
                        small += shape.area_clipped < view.pixel_area
                        area0 += shape.area_clipped
                        area1 += shape.area
                    else:
                        counts["pending"] += 1
                        counts["pending_without_outline"] += shape.kind == display.HIDDEN
                    body = encode(Zone(item.feature_ref, shape.kind, "null" if shape.geometry is None
                                       else shapely.to_geojson(shape.geometry), item.validity, item.attributes))
                    size += len(body) + 1
                    if size > max_bytes:
                        raise LoaderLimit("response_bytes_exceeded")
                    out.append(body)
                item = shape = None
                batch.clear()                                    # dropped before the next batch is reserved
                shapes.clear()
    except shapely.errors.GEOSException as exc:
        raise LoaderError("display_geometry_failed") from exc
    counts["features"] = len(out)
    return Fetched(out, counts, {"vertices_in_view": before, "vertices_returned": after, "areas_below_one_pixel": small,
                                 "areas_kept_unsimplified": fallback,
                                 "area_change_ratio": round(area1 / area0 - 1, 6) if area0 else 0.0})
