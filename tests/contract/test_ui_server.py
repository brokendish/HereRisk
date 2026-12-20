"""Phase UI-1: the UI server (static result screen + fixed same-origin relay to the Location API).

The upstream is the real Location API skeleton in sample mode (synthetic sections) or a small fake upstream
for the failure cases. The screen's view model has its own tests (tests/ui/view.test.js, run here with node
when it is installed); the browser checks are tests/ui/browser_check.mjs (Chrome, run by hand or here when
HERERISK_UI_BROWSER=1).
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from hererisk.location import server as location_server
from hererisk.ui import server as ui

REPO = Path(__file__).resolve().parents[2]
STATIC = REPO / "src" / "hererisk" / "ui" / "static"
_REAL_CONNECT = socket.socket.connect
_REAL_CREATE = socket.create_connection
_REAL_GAI = socket.getaddrinfo
_LOOPBACK = ("127.0.0.1", "localhost")


@pytest.fixture(autouse=True)
def loopback_only(monkeypatch):
    """The conftest guard refuses every connection; these tests talk to servers on 127.0.0.1 only."""
    def connect(self, addr):
        if isinstance(addr, tuple) and addr[0] in _LOOPBACK:
            return _REAL_CONNECT(self, addr)
        raise AssertionError("only loopback")

    def create(addr, *a, **k):
        if addr[0] in _LOOPBACK:
            return _REAL_CREATE(addr, *a, **k)
        raise AssertionError("only loopback")
    def gai(host, *a, **k):
        if host in _LOOPBACK:
            return _REAL_GAI(host, *a, **k)
        raise AssertionError("only loopback")
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", create)
    monkeypatch.setattr(socket, "getaddrinfo", gai)


def _serve(httpd):
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def _get(port, path, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    c.request(method, path)
    r = c.getresponse()
    body = r.read()
    headers = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return r.status, headers, body


@pytest.fixture
def api():
    httpd = _serve(location_server.build_server("127.0.0.1", 0, sample_data=True))
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def ui_server(api):
    httpd = _serve(ui.build_server("127.0.0.1", 0, f"http://127.0.0.1:{api.server_address[1]}"))
    yield httpd
    httpd.shutdown()
    httpd.server_close()


class _Fake(BaseHTTPRequestHandler):
    mode = "json"
    seen: list = []

    def log_message(self, *a):
        return

    def do_GET(self):
        _Fake.seen.append(self.path)
        if _Fake.mode == "html":
            body, ctype, status = b"<html>oops</html>", "text/html", 200
        elif _Fake.mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "http://example.com/steal")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        elif _Fake.mode == "slow":
            import time
            time.sleep(2)
            body, ctype, status = b"{}", "application/json", 200
        else:
            body, ctype, status = json.dumps({"x": "<script>alert(1)</script>"}).encode(), "application/json; charset=utf-8", 200
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def fake():
    _Fake.mode, _Fake.seen = "json", []
    httpd = _serve(ThreadingHTTPServer(("127.0.0.1", 0), _Fake))
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def _ui_to(port):
    return _serve(ui.build_server("127.0.0.1", 0, f"http://127.0.0.1:{port}"))


# 1. static ------------------------------------------------------------------------------------------------
def test_static_files_and_security_headers(ui_server) -> None:
    port = ui_server.server_address[1]
    status, h, body = _get(port, "/")
    assert status == 200 and h["content-type"].startswith("text/html") and b"HereRisk" in body
    assert "default-src 'self'" in h["content-security-policy"] and "script-src 'self'" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff" and h["referrer-policy"] == "no-referrer"
    assert h["permissions-policy"] == "geolocation=(self)" and h["cache-control"] == "no-store"
    assert not any(k.startswith("access-control-") for k in h)           # same origin only: no CORS
    # UI-3B: images may come from the one map tile origin (and data:); scripts, styles, connections stay 'self'
    csp = h["content-security-policy"]
    assert "img-src 'self' data: https://cyberjapandata.gsi.go.jp;" in csp and "connect-src 'self';" in csp
    assert "style-src 'self';" in csp and "frame-ancestors 'none'" in csp and "unsafe" not in csp
    for path, ctype in (("/app.js", "text/javascript"), ("/view.js", "text/javascript"), ("/app.css", "text/css"),
                        ("/map.js", "text/javascript"), ("/zones.js", "text/javascript"), ("/vendor/leaflet-1.9.4/leaflet.js", "text/javascript"),
                        ("/vendor/leaflet-1.9.4/leaflet.css", "text/css"), ("/vendor/leaflet-1.9.4/LICENSE", "text/plain")):
        s, hh, b = _get(port, path)
        assert s == 200 and hh["content-type"].startswith(ctype) and b == (STATIC / path[1:]).read_bytes()
    for path in ("/vendor/leaflet-1.9.4/images/layers.png", "/vendor/", "/vendor/leaflet-1.9.4/leaflet-src.js", "/static/app.js", "/../server.py", "/%2e%2e/server.py", "/server.py", "/app.js?x=1", "/api/v1/locations",
                 "/api/v1/diagnostics/flood?lat=35&lon=139", "/api/v1/diagnostics/flood-shadow"):
        assert _get(port, path)[0] == 404, path                           # nothing else, no other API path relayed
    s, h, _ = _get(port, "/", "POST")
    assert s == 405 and h["allow"] == "GET, HEAD"


def test_the_page_has_no_inline_script_and_no_secret() -> None:
    html = (STATIC / "index.html").read_text("utf-8")
    assert "<script>" not in html and "onclick" not in html and "style=" not in html     # CSP: no inline code
    for f in (p for p in STATIC.rglob("*") if p.is_file()):
        text = f.read_text("utf-8").lower()
        assert "token" not in text and "bearer" not in text and "/run/secrets" not in text, f.name
    app = (STATIC / "app.js").read_text("utf-8")
    assert "innerHTML" not in app and "insertAdjacentHTML" not in app and "document.write" not in app   # textContent only
    # UI-3A: saved places stay in this browser: nothing logged, no other storage or network use for them
    view = (STATIC / "view.js").read_text("utf-8")
    for name, text in (("app.js", app), ("view.js", view)):
        assert "console." not in text and "sendBeacon" not in text and "XMLHttpRequest" not in text, name
        assert "sessionStorage" not in text and "indexedDB" not in text and "document.cookie" not in text, name
    assert app.count("fetch(") == 1 and "fetch(`/api/v1/location?${q}`" in app       # the only request: the location
    # UI-2: no inline style in any form, nothing loaded from elsewhere (CSP default-src 'self'; no external fonts)
    assert ".style" not in app and "setAttribute(\"style\"" not in app and "<style" not in html
    # MAP-1C: zones.js asks only the map relay, of the same origin; it draws nothing and stores nothing
    zones = (STATIC / "zones.js").read_text("utf-8")
    assert zones.count("fetch(") == 1 and 'PATH = "/api/v1/map/features"' in zones and "/api/v1/location" not in zones
    for bad in ("console.", "innerHTML", "document.", "localStorage", "sendBeacon", "XMLHttpRequest", "geolocation"):
        assert bad not in zones, bad
    for f in (p for p in STATIC.iterdir() if p.is_file() and p.name != "map.js"):
        text = f.read_text("utf-8")
        assert "@import" not in text and "@font-face" not in text and "url(" not in text, f.name
        assert "https://" not in text and "//fonts." not in text, f.name


def test_the_map_uses_the_pinned_leaflet_and_one_tile_provider() -> None:
    """Phase UI-3B: Leaflet 1.9.4 as published (npm sha512 checked when vendored; pinned here by SHA-256), its
    licence kept; map.js loads only it and the GSI tiles, inserts no HTML of its own, logs nothing, sends nothing."""
    import hashlib
    from hererisk.ui import server as ui
    vendor = STATIC / "vendor/leaflet-1.9.4"
    pinned = {"leaflet.js": "db49d009c841f5ca34a888c96511ae936fd9f5533e90d8b2c4d57596f4e5641a",
              "leaflet.css": "a7837102824184820dfa198d1ebcd109ff6d0ff9a2672a074b9a1b4d147d04c6",
              "LICENSE": "53e8dc25862014e4324741ca18fbe3611e11d42ef69f59f86ea8c5389647d4cb"}
    assert sorted(p.name for p in vendor.iterdir()) == sorted(pinned)
    for name, sha in pinned.items():
        assert hashlib.sha256((vendor / name).read_bytes()).hexdigest() == sha, name
    assert "BSD 2-Clause License" in (vendor / "LICENSE").read_text("utf-8")
    assert "Leaflet 1.9.4" in (vendor / "leaflet.js").read_text("utf-8")[:200]
    import re
    assert set(re.findall(r"url\(([^)]*)\)", (vendor / "leaflet.css").read_text("utf-8"))) <= {
        "images/layers.png", "images/layers-2x.png", "images/marker-icon.png", "#default#VML"}   # relative, unused
    m = (STATIC / "map.js").read_text("utf-8")
    assert 'TILE_URL = "https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png"' in m
    assert ui.MAP_TILE_ORIGIN == "https://cyberjapandata.gsi.go.jp"
    assert set(re.findall(r"https://([a-z0-9.-]+)", m)) == {"cyberjapandata.gsi.go.jp", "maps.gsi.go.jp", "leafletjs.com"}
    for bad in ("innerHTML", "insertAdjacentHTML", "console.", "fetch(", "XMLHttpRequest", "sendBeacon", "localStorage",
                "geolocation", "eval(", ".style", "setAttribute(\"style\""):
        assert bad not in m, bad
    assert '"/vendor/leaflet-1.9.4/leaflet.js"' in m and '"/vendor/leaflet-1.9.4/leaflet.css"' in m


# 2. relay -------------------------------------------------------------------------------------------------
def test_the_relay_returns_the_location_api_answer_unchanged(api, ui_server) -> None:
    ap, up = api.server_address[1], ui_server.server_address[1]
    for q in ("lat=35.681236&lon=139.767125", "lat=-33.8688197&lon=151.2092955", "lat=91&lon=0", "lat=35&lon=139&x=1",
              "lat=35.1234567890123456&lon=139", "lat=%2035&lon=139", "", "lat=35"):
        s1, h1, b1 = _get(ap, f"/api/v1/location?{q}")
        s2, h2, b2 = _get(up, f"/api/v1/location?{q}")
        d1, d2 = json.loads(b1), json.loads(b2)
        d1.pop("evaluated_at", None), d2.pop("evaluated_at", None)
        assert (s1, d1) == (s2, d2), q                                     # 200 and 422 alike
        assert h2["content-type"].startswith("application/json") and h2["cache-control"] == "no-store"
    s, h, b = _get(up, "/api/v1/location?lat=35&lon=139", "HEAD")
    assert s == 200 and b == b""
    for method in ("POST", "PUT", "DELETE", "OPTIONS"):
        s, h, b = _get(up, "/api/v1/location?lat=35&lon=139", method)
        assert s == 405 and json.loads(b)["error"]["code"] == "ui_method_not_allowed"


def test_the_relay_forwards_only_the_fixed_path_and_query(fake) -> None:
    u = _ui_to(fake.server_address[1])
    try:
        port = u.server_address[1]
        _get(port, "/api/v1/location?lat=1&lon=2")
        _get(port, "/api/v1/location/../../admin?lat=1&lon=2")
        _get(port, "//evil.example/api/v1/location?lat=1&lon=2")
        assert _Fake.seen == ["/api/v1/location?lat=1&lon=2"]              # one request, the fixed path only
        long = "lat=" + "1" * 400
        _get(port, f"/api/v1/location?{long}")
        assert len(_Fake.seen[-1]) <= len("/api/v1/location?") + ui.MAX_QUERY_CHARS + 1
    finally:
        u.shutdown(), u.server_close()


def test_upstream_failures_are_the_relay_own_errors(fake, monkeypatch) -> None:
    u = _ui_to(fake.server_address[1])
    port = u.server_address[1]
    try:
        for mode, status, code in (("html", 502, "ui_upstream_invalid"), ("redirect", 502, "ui_upstream_invalid")):
            _Fake.mode = mode
            s, h, b = _get(port, "/api/v1/location?lat=1&lon=2")
            assert (s, json.loads(b)["error"]["code"]) == (status, code), mode
        assert not any("steal" in p for p in _Fake.seen)                    # a redirect is never followed
        _Fake.mode = "slow"
        monkeypatch.setattr(ui, "UPSTREAM_TIMEOUT_S", 0.3)
        s, h, b = _get(port, "/api/v1/location?lat=1&lon=2")
        assert s == 504 and json.loads(b)["error"]["code"] == "ui_upstream_timeout"
    finally:
        u.shutdown(), u.server_close()
    dead = ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
    dead_port = dead.server_address[1]
    dead.server_close()                                                    # nothing listens there now
    u = _ui_to(dead_port)
    try:
        s, h, b = _get(u.server_address[1], "/api/v1/location?lat=1&lon=2")
        assert s == 502 and json.loads(b)["error"]["code"] == "ui_upstream_unreachable"
    finally:
        u.shutdown(), u.server_close()


# 2b. the second relay: the map display API (Phase MAP-1C) ---------------------------------------------------
def test_the_map_relay_is_fixed_optional_and_passes_geojson_and_errors_on(api, fake, monkeypatch) -> None:
    q = "dataset=local-a31a-2025-13&bbox=139.76,35.67,139.77,35.68&zoom=16"
    loc = f"http://127.0.0.1:{api.server_address[1]}"
    with_map = _serve(ui.build_server("127.0.0.1", 0, loc, map_api=f"http://127.0.0.1:{fake.server_address[1]}"))
    without = _serve(ui.build_server("127.0.0.1", 0, loc))
    try:
        port = with_map.server_address[1]
        body = json.dumps({"type": "FeatureCollection", "features": []}).encode()
        for status, ctype in ((200, "application/geo+json; charset=utf-8"), (422, "application/json; charset=utf-8"),
                              (503, "application/json")):
            monkeypatch.setattr(_Fake, "do_GET", lambda self, s=status, c=ctype: (
                _Fake.seen.append(self.path), self.send_response(s), self.send_header("Content-Type", c),
                self.send_header("Content-Length", str(len(body))), self.end_headers(), self.wfile.write(body)))
            s, h, b = _get(port, f"/api/v1/map/features?{q}")
            assert (s, b) == (status, body) and h["content-type"].split(";")[0] == ctype.split(";")[0]
            assert "connect-src 'self'" in h["content-security-policy"] and h["cache-control"] == "no-store"
        assert set(_Fake.seen) == {f"/api/v1/map/features?{q}"}
        n = len(_Fake.seen)
        lq = "hazard=flood&bbox=139.76,35.67,139.77,35.68"
        assert _get(port, f"/api/v1/map/datasets?{lq}")[0] == 503 and _Fake.seen[-1] == f"/api/v1/map/datasets?{lq}"
        n = len(_Fake.seen)
        for path in ("/api/v1/map/datasets/", "/api/v1/map/", "/api/v1/map/features/x", "/api/v1/map/../location"):
            assert _get(port, path)[0] == 404
        assert _get(port, f"/api/v1/map/features?{q}", "POST")[0] == 405 == _get(port, f"/api/v1/map/datasets?{lq}", "POST")[0]
        assert _get(port, "/api/v1/location?lat=35&lon=139")[0] == 200 and len(_Fake.seen) == n   # not mixed up
        for path in (f"features?{q}", f"datasets?{lq}"):
            s, _, b = _get(without.server_address[1], f"/api/v1/map/{path}")
            assert s == 404 and json.loads(b)["error"]["code"] == "ui_map_not_configured"
    finally:
        for x in (with_map, without):
            x.shutdown(), x.server_close()
    assert ui.check_upstream("http://map-api:8030", container=True, option="--map-api", hosts=ui.CONTAINER_MAP_HOSTS)
    for url, container in (("http://map-api:8030", False), ("http://10.0.0.5:8030", True), ("http://location-api:8030", True)):
        with pytest.raises(ValueError, match="--map-api"):
            ui.build_server("127.0.0.1", 0, loc, map_api=url, container=container)


def test_the_location_relay_does_not_accept_geojson(fake, monkeypatch) -> None:
    monkeypatch.setattr(_Fake, "do_GET", lambda self: (self.send_response(200), self.send_header("Content-Type", "application/geo+json"),
                                                        self.send_header("Content-Length", "2"), self.end_headers(), self.wfile.write(b"{}")))
    u = _ui_to(fake.server_address[1])
    try:
        assert _get(u.server_address[1], "/api/v1/location?lat=1&lon=2")[0] == 502
    finally:
        u.shutdown(), u.server_close()


def test_the_local_compose_file_publishes_one_loopback_port() -> None:
    """deploy/map-local: official data on this Mac only (Phase MAP-1C); nothing of it in the VPS files."""
    text = (REPO / "deploy/map-local/compose.yaml").read_text("utf-8")
    assert [x.strip() for x in text.splitlines() if x.strip().startswith("ports:")] == ['ports: ["127.0.0.1:8032:8020"]']
    assert "inner: {internal: true}" in text and "mem_limit: 512m" in text
    for f in (p for d in ("ui-sample-vps", "fixture-vps") for p in (REPO / "deploy" / d).rglob("*") if p.is_file()):
        assert b"map-api" not in f.read_bytes(), f


def test_no_request_is_logged(ui_server, capfd) -> None:
    capfd.readouterr()
    _get(ui_server.server_address[1], "/api/v1/location?lat=35.681236&lon=139.767125")
    _get(ui_server.server_address[1], "/nope?lat=35.681236")
    out, err = capfd.readouterr()
    assert "35.681236" not in out + err and "/api/v1" not in out + err


# 3. boundaries --------------------------------------------------------------------------------------------
def test_the_relay_target_is_fixed_and_local() -> None:
    assert ui.check_upstream("http://127.0.0.1:8001", container=False) == "http://127.0.0.1:8001"
    assert ui.check_upstream("http://localhost:8001/", container=False) == "http://localhost:8001"
    assert ui.check_upstream("http://location-api:8001", container=True) == "http://location-api:8001"
    for bad in ("https://127.0.0.1:8001", "http://127.0.0.1", "http://127.0.0.1:8001/api", "http://10.0.0.5:8001",
                "http://example.com:8001", "http://u:p@127.0.0.1:8001", "http://127.0.0.1:8001?x=1", "file:///etc/passwd"):
        with pytest.raises(ValueError):
            ui.check_upstream(bad, container=False)
    with pytest.raises(ValueError):
        ui.check_upstream("http://location-api:8001", container=False)
    with pytest.raises(ValueError):
        ui.build_server("0.0.0.0", 0, "http://127.0.0.1:8001")              # loopback only unless --container
    assert ui.main(["--host", "0.0.0.0", "--port", "0"]) == 3


def test_the_location_api_is_unchanged_by_the_ui() -> None:
    for name in ("api.py", "orchestrator.py", "model.py"):
        text = (REPO / "src/hererisk/location" / name).read_text("utf-8")
        assert "hererisk.ui" not in text and "Access-Control" not in text, name
    assert "loopback" in (REPO / "src/hererisk/location/server.py").read_text("utf-8")


# 4. the screen's view model (node) and the browser checks (Chrome) ----------------------------------------
@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_view_model_with_node() -> None:
    out = subprocess.run(["node", "--test", str(REPO / "tests/ui/view.test.js"), str(REPO / "tests/ui/zones.test.js")], capture_output=True, text=True,
                         timeout=120)
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-2000:]


@pytest.mark.skipif(os.environ.get("HERERISK_UI_BROWSER") != "1" or shutil.which("node") is None,
                    reason="browser checks run with HERERISK_UI_BROWSER=1 (Chrome + node)")
def test_browser_checks(tmp_path) -> None:
    out = subprocess.run(["node", str(REPO / "tests/ui/browser_check.mjs"), "--out", str(tmp_path)],
                         capture_output=True, text=True, timeout=600, cwd=REPO)
    assert out.returncode == 0, out.stdout[-4000:] + out.stderr[-3000:]
