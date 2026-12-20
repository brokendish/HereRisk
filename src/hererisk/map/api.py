"""GET /api/v1/map/features?dataset=<id>&bbox=<west,south,east,north>&zoom=<14-18> (docs/api/map-features-api-v0.1.md).

Pure request -> response (no sockets). Check order: path -> method -> query -> data set -> view size -> search.
An answer is a GeoJSON FeatureCollection with ``status`` ``available`` / ``empty`` / ``unknown``, or a
``not_prepared`` document (no FeatureCollection). Anything else is an error document. Above a limit the answer is
``limit_exceeded`` and holds no feature. Reasons, paths, positions and exceptions are never in an answer.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import parse_qsl

from hererisk.common.loader.control import IndexUnavailable, LoaderBusy, LoaderError, LoaderLimit

from hererisk.location.api import _NUMBER, MAX_QUERY_CHARS, Response, _json
from hererisk.location.resolver import ResolverBusy, ResolverFailed
from hererisk.map import cover as cover_mod
from hererisk.map.datasets import Dataset
from hererisk.map.engine import DECIMALS, TOLERANCE_PX, MapView, Zone, fetch, map_view

PATH = "/api/v1/map/features"
SCHEMA_VERSION = "map-features-v0.1"
_ZOOM = re.compile(r"(0|[1-9][0-9]?)\Z")
_DATASET = re.compile(r"[a-z0-9][a-z0-9-]{2,63}\Z")
NOTICE = ("地図表示用に切り取り・簡略化した区域です。地点の判定には使えません。"
          "区域が表示されないことは、安全を意味しません。")
DATA_USE_NOTICE = "公式データの利用条件は確認中です。ローカルでの検証に限ります（一般公開の承認はありません）。"

ERRORS = {
    "invalid_input": (422, "dataset・bbox（西,南,東,北）・zoom を1つずつ指定してください。"),
    "view_too_large": (422, "表示範囲が広すぎます。地図を拡大してください。"),
    "limit_exceeded": (422, "区域が多すぎるため表示できません。地図を拡大してください。"),
    "not_found": (404, "このエンドポイントはありません。"),
    "dataset_not_found": (404, "このデータセットは登録されていません。"),
    "method_not_allowed": (405, "このメソッドは利用できません。"),
    "read_failed": (500, "区域データの読み込みに失敗しました。"),
    "dataset_unavailable": (503, "このデータセットは現在利用できません。"),
    "busy": (503, "混み合っています。しばらくしてから再度お試しください。"),
}


@dataclass(frozen=True)
class MapLimits:
    """Contract values of the API (like the Location API's deadline), not request parameters."""
    min_zoom: int = 14
    max_zoom: int = 18
    max_view_px: int = 2048
    max_components: int = 4000
    max_response_bytes: int = 4 << 20            # = the UI relay's own limit
    deadline_s: float = 3.0


class _Rejected(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def error(code: str) -> Response:
    status, message = ERRORS[code]
    doc: dict[str, Any] = {"code": code, "message": message}
    if code in ("view_too_large", "limit_exceeded"):
        doc["hint"] = "zoom_in"
    extra = {"Allow": "GET"} if code == "method_not_allowed" else {"Retry-After": "2"} if code == "busy" else {}
    return _json(status, {"schema_version": SCHEMA_VERSION, "error": doc}, extra)


def parse_query(query: str, limits: MapLimits) -> tuple[str, MapView]:
    """Nothing is clamped, swapped or rounded: a query that does not follow the rules is refused."""
    if len(query) > MAX_QUERY_CHARS:
        raise _Rejected("invalid_input")
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise _Rejected("invalid_input") from exc
    if sorted(k for k, _ in pairs) != ["bbox", "dataset", "zoom"]:
        raise _Rejected("invalid_input")
    q = dict(pairs)
    parts = q["bbox"].split(",")
    if not _DATASET.match(q["dataset"]) or not _ZOOM.match(q["zoom"]) or len(parts) != 4 \
            or not all(_NUMBER.match(p) for p in parts):
        raise _Rejected("invalid_input")
    west, south, east, north = (float(p) for p in parts)
    if not (-180 <= west < east <= 180 and -90 < south < north < 90) or int(q["zoom"]) > limits.max_zoom:
        raise _Rejected("invalid_input")
    view = map_view((west, south, east, north), int(q["zoom"]))
    if view.zoom < limits.min_zoom or max(view.width_px, view.height_px) > limits.max_view_px:
        raise _Rejected("view_too_large")
    return q["dataset"], view


def _encoder(d: Dataset):
    def encode(z: Zone) -> bytes:
        props = {"feature_id": z.feature_ref, "dataset_id": d.dataset_id, "source_id": d.public["source_id"],
                 "geometry_state": z.validity, "display": z.kind, "source_attributes": d.attributes(z.attributes)}
        return (f'{{"type":"Feature","id":{json.dumps(z.feature_ref)},"geometry":{z.geometry_json},"properties":'
                + json.dumps(props, ensure_ascii=False, separators=(",", ":")) + "}").encode("utf-8")
    return encode


class MapApi:
    def __init__(self, base: Any, datasets: Iterable[Dataset], limits: MapLimits = MapLimits()) -> None:
        """``base``: the process's common base (its Loader and Location Resolver)."""
        self._base = base
        self._datasets = {d.dataset_id: d for d in datasets}
        self.limits = limits

    def handle(self, method: str, path: str, query: str) -> Response:
        try:
            if path != PATH:
                raise _Rejected("not_found")
            if method != "GET":
                raise _Rejected("method_not_allowed")
            dataset_id, view = parse_query(query, self.limits)
            d = self._datasets.get(dataset_id)
            if d is None:
                raise _Rejected("dataset_not_found")
            if d.ref is None:
                raise _Rejected("dataset_unavailable")
            return self._features(d, view)
        except _Rejected as rejected:
            return error(rejected.code)
        except (LoaderBusy, ResolverBusy):
            return error("busy")
        except LoaderLimit:
            return error("limit_exceeded")
        except IndexUnavailable:
            return error("dataset_unavailable")
        except (LoaderError, ResolverFailed):
            return error("read_failed")
        except Exception:  # noqa: BLE001 - never leak details
            return error("read_failed")

    def _features(self, d: Dataset, view: MapView) -> Response:
        L = self.limits
        deadline = time.monotonic() + L.deadline_s
        cover = cover_mod.cover(self._base.resolver, view.bbox, d.prefectures)
        got = fetch(self._base.loader, d.ref, view, d.columns, _encoder(d), max_components=L.max_components,
                    max_bytes=L.max_response_bytes, deadline=deadline)
        reasons = []
        if not got.counts["areas"]:
            if got.counts["pending"]:
                reasons.append("pending_geometry")
            if cover.state != cover_mod.INSIDE:
                reasons.append("view_extends_beyond_service_region")
        status = "available" if got.counts["areas"] else "unknown" if reasons else "empty"
        head = {"schema_version": SCHEMA_VERSION, "status": status, "dataset": d.public,
                "view": {"bbox": list(view.bbox), "zoom": view.zoom},
                "coverage": {"view": cover.state, "service_prefectures": list(d.prefectures),
                             "other_prefectures_in_view": list(cover.other_prefectures),
                             "index_scope": d.index_scope, "assessed_extent": "unknown"},
                "notice": NOTICE, "data_use_notice": DATA_USE_NOTICE}
        if not got.counts["features"] and cover.state == cover_mod.OUTSIDE:
            return _json(200, {**head, "status": "not_prepared", "features": None})
        if reasons:
            head["reasons"] = reasons
        head["counts"] = got.counts
        head["geometry_processing"] = {"purpose": "display_only", "clipped_to_view": True,
                                       "simplify_tolerance_px": TOLERANCE_PX, "coordinate_decimals": DECIMALS, **got.change}
        text = json.dumps({"type": "FeatureCollection", **head}, ensure_ascii=False, separators=(",", ":"))
        start = text[:-1].encode("utf-8") + b',"features":['
        if len(start) + sum(len(f) + 1 for f in got.features) + (1 if got.features else 2) > L.max_response_bytes:
            raise LoaderLimit("response_bytes_exceeded")
        body = start + b",".join(got.features) + b"]}"
        return Response(200, {"Content-Type": "application/geo+json; charset=utf-8", "Cache-Control": "no-store"}, body)
