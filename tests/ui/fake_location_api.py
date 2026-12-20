"""A fake Location API for the browser checks of the result screen (Phase UI-1). Test only.

    python tests/ui/fake_location_api.py --port N

``GET /api/v1/location?lat=<scenario>&lon=<any>``: ``lat`` picks a canned location-v0.1 document:

* ``1``  every external string is an HTML / script payload (XSS check)
* ``2``  slow (1.5 s), address "古い応答"; ``3`` fast, address "新しい応答" (answer order check)
* ``4``  several sources and results; flood available with 3 results from 2 sources, tsunami available
* ``5``  section failures: address error, elevation not obtained, flood error, tsunami unknown (reasons)
* ``6``  elevation 0 m;  ``7`` elevation -2.5 m
* ``8``  UI-2 reference screen A: flood available (2 sources, one zone each), tsunami no_match (searched source)
* ``9``  UI-2 reference screen C: address on a municipality boundary, flood unknown (boundary / pending), tsunami
  unknown on the region boundary
* a decimal (``8.0012``, a point held on the map) is taken as its whole number
* anything else: 422 like the real API (``invalid_input``)
"""

from __future__ import annotations

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

XSS = '<img src=x onerror="window.__xss=1"><script>window.__xss=2</script>'


def src(n, title=None, org=None):
    return {"source_id": f"s{n}", "organization": org or f"公式機関{n}", "title": title or f"公式データ{n}",
            "data_version": "2025"}


def na(kind):
    return {"status": "not_available", "provider": kind, "synthetic": False,
            "notice": "このデータはまだ利用できません。安全・危険のどちらも示しません。"}


DATA_USE = "公式データの利用条件は確認中です。ローカルでの検証に限ります（一般公開の承認はありません）。"
FLOOD_ATTR = "「国土数値情報（洪水浸水想定区域データ）」（国土交通省）を加工して作成"
TSUNAMI_ATTR = "「国土数値情報（津波浸水想定データ）」（国土交通省）を加工して作成"
CAUTION = "実際の津波はこの津波浸水想定よりも大きい場合があります。"


def fsrc(n, org, category, **lists):
    """A flood source as the real provider lists it (public fields, the per-source lists)."""
    return {"source_id": f"s{n}", "organization": org, "title": "洪水浸水想定区域（想定最大規模）", "category": "c",
            "category_label": category, "scenario": "maximum", "scenario_label": "想定最大規模", "data_version": "2025",
            "attribution": {"text": FLOOD_ATTR}, "service_region_relation": lists.pop("relation", "inside"),
            "zones": [], "boundary_contacts": [], "unknowns": [], **lists}


def tsrc(n, **lists):
    return {"source_id": f"t{n}", "organization": "東京都", "title": "津波浸水想定（東京都）", "data_version": "2023",
            "attribution": {"text": TSUNAMI_ATTR}, "service_region_relation": lists.pop("relation", "inside"),
            "zones": [], "boundary_contacts": [], "unknowns": [], **lists}


def fresult(s, river, code, label):
    return {"source": {k: s[k] for k in ("source_id", "organization", "title", "data_version", "scenario")},
            "feature_ref": f"z-{river}", "original_class": {"code": code, "label": label}, "river_name_in_source": river}


def doc(lat, lon, address=None, elevation=None, **hazards):
    out = {"schema_version": "location-v0.1", "mode": "local", "location": {"lat": lat, "lon": lon},
           "address": address or {"provider": "mlit_address", "synthetic": False, "status": "available",
                                  "result": {"display_name": "テスト県テスト市本町一丁目付近", "is_confirmed_address": False,
                                             "distance_m": 35.2}, "source": src(9, "大字・町丁目レベル位置参照情報", "国土交通省"),
                                  "notice": "最寄りの代表点による推定です。正式な住所の確定ではありません。"},
           "elevation": elevation or {"provider": "elevation-api", "synthetic": False, "status": "available",
                                      "result": {"elevation_m": 4.1, "unit": "m"}},
           "hazards": {k: hazards.get(k) or na(k) for k in ("flood", "tsunami", "storm_surge", "landslide")},
           "notice": "公式情報の提示です。HereRiskは安全・危険を判定しません。", "evaluated_at": "2026-11-29T10:00:00Z"}
    return out


def scenario(lat: str, lon: float):
    if lat == "1":
        flood = {"provider": XSS, "synthetic": False, "status": "available", "notice": XSS, "scope_notice": XSS,
                 "results": [{"source": src(1, XSS, XSS), "original_class": {"code": XSS, "label": XSS},
                              "river_name_in_source": XSS}],
                 "sources": [{**src(1, XSS, XSS), "service_region_relation": "inside", "zones": [{}],
                              "attribution": {"text": XSS}}]}
        addr = {"provider": "a", "synthetic": False, "status": "available", "notice": XSS,
                "result": {"display_name": XSS, "is_confirmed_address": False}, "source": src(9, XSS, XSS)}
        return 200, doc(1.0, lon, address=addr, flood=flood)
    if lat in ("2", "3"):
        if lat == "2":
            time.sleep(1.5)
        name = "古い応答" if lat == "2" else "新しい応答"
        addr = {"provider": "a", "synthetic": False, "status": "available",
                "result": {"display_name": name, "is_confirmed_address": False}}
        return 200, doc(float(lat), lon, address=addr)
    if lat == "4":
        flood = {"provider": "flood-a31a-local", "synthetic": False, "status": "available", "region_state": "inside",
                 "results": [
                     {"source": {**src(1, "洪水浸水想定区域（想定最大規模）", "東京都"), "scenario": "maximum"}, "feature_ref": "z1",
                      "original_class": {"code": "3", "label": "3.0m以上5.0m未満"}, "river_name_in_source": "隅田川"},
                     {"source": {**src(2, "洪水浸水想定区域（想定最大規模）", "関東地方整備局"), "scenario": "maximum"}, "feature_ref": "z2",
                      "original_class": {"code": "2", "label": "0.5m以上3.0m未満"}, "river_name_in_source": "荒川"},
                     {"source": {**src(2, "洪水浸水想定区域（想定最大規模）", "関東地方整備局"), "scenario": "maximum"}, "feature_ref": "z3",
                      "original_class": {"code": "4", "label": "5.0m以上10.0m未満"}, "river_name_in_source": "中川"}],
                 "searched_sources": ["s1", "s2"],
                 "sources": [{**src(1, "洪水浸水想定区域（想定最大規模）", "東京都"), "service_region_relation": "inside",
                              "scenario": "maximum", "scenario_label": "想定最大規模",
                              "zones": [{}], "boundary_contacts": [], "unknowns": [],
                              "attribution": {"text": "「国土数値情報（洪水浸水想定区域データ）」（国土交通省）を加工して作成"}},
                             {**src(2, "洪水浸水想定区域（想定最大規模）", "関東地方整備局"), "service_region_relation": "inside",
                              "scenario": "maximum", "scenario_label": "想定最大規模",
                              "zones": [{}, {}], "boundary_contacts": [], "unknowns": [{}]}],
                 "data_use_notice": "公式データの利用条件は確認中です。ローカルでの検証に限ります（一般公開の承認はありません）。",
                 "notice": "公式データの情報があります。分類は原典の表記のままです。"}
        tsunami = {"provider": "tsunami-a40-local", "synthetic": False, "status": "available",
                   "results": [{"source": src(5, "津波浸水想定（東京都）", "東京都"), "feature_ref": "loc-tz-1",
                                "original_class": {"code": None, "label": "5m以上 ～ 10m未満"}, "source_attribute": "A40_003"}],
                   "source_caution": "実際の津波はこの津波浸水想定よりも大きい場合があります。",
                   "notice": "公式データの情報があります。分類は原典の表記のままです。"}
        return 200, doc(35.7, lon, flood=flood, tsunami=tsunami)
    if lat == "5":
        addr = {"provider": "mlit_address", "synthetic": False, "status": "error",
                "error": {"code": "provider_failed", "message": "情報の取得処理に失敗しました。"},
                "notice": "情報を取得できませんでした。安全・危険のどちらも示しません。"}
        elev = {"provider": "elevation-api", "synthetic": False, "status": "not_available", "result": None,
                "notice": "このデータはまだ利用できません。安全・危険のどちらも示しません。"}
        flood = {"provider": "flood-a31a-local", "synthetic": False, "status": "error",
                 "error": {"code": "timeout", "message": "情報の取得が時間内に終わりませんでした。"},
                 "notice": "情報を取得できませんでした。安全・危険のどちらも示しません。"}
        tsunami = {"provider": "tsunami-a40-local", "synthetic": False, "status": "unknown", "results": None,
                   "reasons": ["zone_boundary_contact", "service_region_boundary"],
                   "notice": "判定に必要な情報が不足しているため、結果を確定できません。"}
        return 200, doc(35.0, lon, address=addr, elevation=elev, flood=flood, tsunami=tsunami)
    if lat in ("6", "7"):
        elev = {"provider": "elevation-api", "synthetic": False, "status": "available",
                "result": {"elevation_m": 0 if lat == "6" else -2.5, "unit": "m"}}
        return 200, doc(float(lat), lon, elevation=elev)
    if lat == "8":
        a, b = fsrc(1, "東京都", "東京都管理河川", zones=[{}]), fsrc(2, "国土交通省 関東地方整備局", "国管理河川", zones=[{}])
        flood = {"provider": "flood-a31a-local", "synthetic": False, "status": "available", "region_state": "inside",
                 "results": [fresult(a, "隅田川", "2", "0.5m以上3.0m未満"), fresult(b, "荒川", "3", "3.0m以上5.0m未満")],
                 "searched_sources": ["s1", "s2"], "sources": [a, b], "data_use_notice": DATA_USE,
                 "notice": "公式データの情報があります。分類は原典の表記のままです。"}
        tsunami = {"provider": "tsunami-a40-local", "synthetic": False, "status": "no_match", "results": [],
                   "searched_sources": ["t1"], "sources": [tsrc(1)], "source_caution": CAUTION, "data_use_notice": DATA_USE,
                   "scope_notice": "登録されている津波浸水想定の区域に該当しませんでした。原典は想定を行った範囲を示していないため、"
                                   "津波の影響がないことを意味しません。" + CAUTION,
                   "notice": "検索したデータの区域に含まれませんでした。安全であることを意味しません。"}
        return 200, doc(35.681236, lon, flood=flood, tsunami=tsunami)
    if lat == "9":
        addr = {"provider": "mlit_address", "synthetic": False, "status": "unknown", "result": None,
                "reason": "municipality_boundary_ambiguous",
                "candidates": [{"prefecture": "東京都", "municipality": "狛江市"}, {"prefecture": "神奈川県", "municipality": "川崎市多摩区"}],
                "sources": [src(9, "大字・町丁目レベル位置参照情報", "国土交通省")] * 2,
                "notice": "判定に必要な情報が不足しているため、結果を確定できません。"}
        a = fsrc(1, "東京都", "東京都管理河川", relation="boundary")
        b = fsrc(2, "国土交通省 関東地方整備局", "国管理河川", relation="boundary", unknowns=[{"zone_ref": f"u{i}"} for i in range(9)])
        flood = {"provider": "flood-a31a-local", "synthetic": False, "status": "unknown", "results": None,
                 "region_state": "region_boundary", "reasons": ["pending_geometry_zone", "service_region_boundary"],
                 "searched_sources": ["s1", "s2"], "sources": [a, b], "data_use_notice": DATA_USE,
                 "notice": "判定に必要な情報が不足しているため、結果を確定できません。"}
        tsunami = {"provider": "tsunami-a40-local", "synthetic": False, "status": "unknown", "results": None,
                   "region_state": "region_boundary", "reasons": ["service_region_boundary"], "searched_sources": ["t1"],
                   "sources": [tsrc(1, relation="boundary")], "source_caution": CAUTION, "data_use_notice": DATA_USE,
                   "notice": "判定に必要な情報が不足しているため、結果を確定できません。"}
        return 200, doc(35.623307, lon, address=addr, flood=flood, tsunami=tsunami)
    return 422, {"schema_version": "location-v0.1", "error": {"code": "invalid_input",
                 "message": "緯度（lat）・経度（lon）を十進数で指定してください。lat は -90〜90、lon は -180〜180 です。"}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        return

    def do_GET(self):
        parts = urlsplit(self.path)
        q = parse_qs(parts.query)
        status, body = (404, {"error": {"code": "not_found", "message": "no"}}) if parts.path != "/api/v1/location" else \
            scenario((q.get("lat") or [""])[0].split(".")[0], float((q.get("lon") or ["0"])[0] or 0))
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, required=True)
    srv = ThreadingHTTPServer(("127.0.0.1", p.parse_args().port), Handler)
    srv.serve_forever()
