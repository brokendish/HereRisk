"""HereRisk UI server (Phase UI-1): the result screen and a fixed relay to the Location API, same origin.

    python -m hererisk.ui.server [--host 127.0.0.1] [--port 8020] [--location-api http://127.0.0.1:8001]
        [--map-api http://127.0.0.1:8030]

* static files: exactly ``/`` (index.html), ``/app.js``, ``/view.js``, ``/zones.js``, ``/map.js``, ``/app.css`` and the vendored
  Leaflet 1.9.4 (``/vendor/leaflet-1.9.4/leaflet.js`` / ``leaflet.css`` / ``LICENSE``, BSD-2-Clause, unmodified)
  from this package. Nothing else is served (no directory listing, no path from the request reaches the file system)
* relay: only ``GET`` / ``HEAD`` ``/api/v1/location`` with its query, to the one Location API given at start
  (``--location-api``: ``http://127.0.0.1:<port>``, or ``http://location-api:<port>`` with ``--container``).
  It is not a general proxy: no other path, method, host or header is forwarded; the query is passed as it is
  (the Location API validates it: 422 stays 422). The upstream's status and JSON body are returned unchanged.
  An unreachable / timed-out upstream -> 502 / 504 with this server's own small JSON
  (``{"error": {"code": "ui_upstream_unreachable" | "ui_upstream_timeout", ...}}``), never a guessed answer
* second fixed relay, only with ``--map-api`` (Phase MAP-1C, local verification): ``GET`` / ``HEAD``
  ``/api/v1/map/features`` and ``/api/v1/map/datasets`` (MAP-1D) to the one map display API (``http://127.0.0.1:<port>``, or ``http://map-api:<port>`` with
  ``--container``), under the same rules. Without ``--map-api``: 404 ``ui_map_not_configured``
* loopback bind only, unless ``--container`` (then the host exposure is the compose port mapping,
  127.0.0.1 only). Local verification only: not a public deployment
* no request line, path, query or position is logged; no token or internal path is sent to the browser
* map (Phase UI-3B): background tiles are images from one provider only, GSI 地理院タイル (``MAP_TILE_ORIGIN``,
  attribution required, no application for real-time display, no Referer required): CSP ``img-src`` adds that
  origin and ``data:`` (Leaflet blanks removed tiles with a data: GIF). Scripts, styles and connections stay
  ``'self'`` only; ``Referrer-Policy: no-referrer`` is kept (tile requests send no Referer)
* headers: Content-Security-Policy (``default-src 'self'``, no inline script), ``nosniff``, ``no-referrer``,
  ``no-store``, ``Permissions-Policy: geolocation=(self)``. No CORS header (same origin only)

Geolocation needs a secure context: ``http://127.0.0.1`` / ``http://localhost`` are; a phone reaching this
server over a LAN by plain http is not (the browser refuses the position; typed coordinates still work).
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Sequence
from urllib.parse import urlsplit

API_PATH = "/api/v1/location"
MAP_PATHS = ("/api/v1/map/features", "/api/v1/map/datasets")     # exactly these, to the one map display API
MAX_QUERY_CHARS = 256                     # the Location API's own limit (api.MAX_QUERY_CHARS)
UPSTREAM_TIMEOUT_S = 10.0                 # the API answers within its orchestrator deadline (2 s) + margin
MAX_BODY_BYTES = 4 << 20
SOCKET_TIMEOUT_S = 10
STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"), "/view.js": ("view.js", "text/javascript; charset=utf-8"),
          "/zones.js": ("zones.js", "text/javascript; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"), "/map.js": ("map.js", "text/javascript; charset=utf-8"),
          "/vendor/leaflet-1.9.4/leaflet.js": ("vendor/leaflet-1.9.4/leaflet.js", "text/javascript; charset=utf-8"),
          "/vendor/leaflet-1.9.4/leaflet.css": ("vendor/leaflet-1.9.4/leaflet.css", "text/css; charset=utf-8"),
          "/vendor/leaflet-1.9.4/LICENSE": ("vendor/leaflet-1.9.4/LICENSE", "text/plain; charset=utf-8")}
MAP_TILE_ORIGIN = "https://cyberjapandata.gsi.go.jp"   # GSI 地理院タイル (map.js TILE_URL); images only
SECURITY_HEADERS = {
    "Content-Security-Policy": f"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: {MAP_TILE_ORIGIN}; "
                               "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
    "Permissions-Policy": "geolocation=(self)", "X-Frame-Options": "DENY"}
CONTAINER_UPSTREAM_HOSTS = {"location-api"}
CONTAINER_MAP_HOSTS = {"map-api"}


def check_upstream(url: str, *, container: bool, option: str = "--location-api",
                   hosts: set[str] = CONTAINER_UPSTREAM_HOSTS) -> str:
    """The relay target: http, a loopback address (or a compose service name with --container), a port,
    no path / query / credentials. Returns the base URL without a trailing slash."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "http" or not parts.port or parts.path not in ("", "/") or parts.query or parts.username:
        raise ValueError(f"{option} must be http://<host>:<port>")
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == "localhost"
    if not (loopback or (container and host in hosts)):
        raise ValueError(f"{option} must be a loopback address (or http://{min(hosts)}:<port> with --container)")
    return f"http://{host}:{parts.port}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):          # a redirect is never followed (the target stays fixed)
        return None


# no proxy from the environment (HTTP_PROXY ...), no redirect: the request goes to the fixed Location API only
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _static(name: str) -> bytes:
    return resources.files("hererisk.ui").joinpath("static", *name.split("/")).read_bytes()


def make_handler(upstream: str, map_upstream: str | None = None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "HereRisk-UI"
        sys_version = ""
        timeout = SOCKET_TIMEOUT_S

        def log_message(self, format, *args):  # noqa: A002 - would log the path and the query (a position)
            return

        def log_error(self, format, *args):  # noqa: A002
            return

        def _send(self, status: int, ctype: str, body: bytes, extra: dict[str, str] | None = None) -> None:
            self.close_connection = True
            self.send_response(status)
            for k, v in {"Content-Type": ctype, "Content-Length": str(len(body)), "Connection": "close",
                         **SECURITY_HEADERS, **(extra or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _own_error(self, status: int, code: str, message: str, extra: dict[str, str] | None = None) -> None:
            body = json.dumps({"error": {"code": code, "message": message}}, ensure_ascii=False).encode("utf-8")
            self._send(status, "application/json; charset=utf-8", body, extra)

        def _dispatch(self) -> None:
            parts = urlsplit(self.path)
            if parts.path == API_PATH:
                if self.command not in ("GET", "HEAD"):
                    return self._own_error(405, "ui_method_not_allowed", "このメソッドは利用できません。",
                                           {"Allow": "GET, HEAD"})
                return self._relay(f"{upstream}{API_PATH}", parts.query, "Location API", ("application/json",))
            if parts.path in MAP_PATHS:
                if self.command not in ("GET", "HEAD"):
                    return self._own_error(405, "ui_method_not_allowed", "このメソッドは利用できません。",
                                           {"Allow": "GET, HEAD"})
                if map_upstream is None:
                    return self._own_error(404, "ui_map_not_configured", "区域表示APIは接続されていません。")
                return self._relay(f"{map_upstream}{parts.path}", parts.query, "区域表示API",
                                   ("application/json", "application/geo+json"))
            if parts.path in STATIC and not parts.query:
                if self.command not in ("GET", "HEAD"):
                    return self._own_error(405, "ui_method_not_allowed", "このメソッドは利用できません。",
                                           {"Allow": "GET, HEAD"})
                name, ctype = STATIC[parts.path]
                return self._send(200, ctype, _static(name))
            return self._own_error(404, "ui_not_found", "このページはありません。")

        def _relay(self, target: str, query: str, name: str, ctypes: tuple[str, ...]) -> None:
            if len(query) > MAX_QUERY_CHARS:          # the API would refuse it (422); no long URL is forwarded
                query = query[:MAX_QUERY_CHARS + 1]
            req = urllib.request.Request(f"{target}?{query}", method="GET",
                                         headers={"Accept": ", ".join(ctypes)})
            try:
                with _OPENER.open(req, timeout=UPSTREAM_TIMEOUT_S) as resp:     # fixed host, no proxy, no redirect
                    status, body, ctype = resp.status, resp.read(MAX_BODY_BYTES + 1), resp.headers.get("Content-Type")
            except urllib.error.HTTPError as err:     # 4xx / 5xx of the API: passed through
                status, body, ctype = err.code, err.read(MAX_BODY_BYTES + 1), err.headers.get("Content-Type")
            except TimeoutError:
                return self._own_error(504, "ui_upstream_timeout", f"{name}の応答が時間内にありませんでした。")
            except (urllib.error.URLError, OSError):
                return self._own_error(502, "ui_upstream_unreachable", f"{name}に接続できませんでした。")
            kind = (ctype or "").split(";")[0].strip()
            if len(body) > MAX_BODY_BYTES or kind not in ctypes:
                return self._own_error(502, "ui_upstream_invalid", f"{name}の応答を確認できませんでした。")
            self._send(status, f"{kind}; charset=utf-8", body)

        do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _dispatch

    return Handler


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:
        # the browser closed the connection (a map request that is no longer needed): nothing to tell
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def build_server(host: str, port: int, location_api: str, *, map_api: str | None = None, container: bool = False) -> ThreadingHTTPServer:
    if not container and not ipaddress.ip_address(host).is_loopback:
        raise ValueError("the UI server is only served on a loopback address (local verification)")
    upstream = check_upstream(location_api, container=container)
    map_upstream = check_upstream(map_api, container=container, option="--map-api", hosts=CONTAINER_MAP_HOSTS) if map_api else None
    server = _Server((host, port), make_handler(upstream, map_upstream))
    server.daemon_threads = True
    return server


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="hererisk-ui", allow_abbrev=False)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8020)
    p.add_argument("--location-api", default="http://127.0.0.1:8001", help="the Location API to relay to (fixed)")
    p.add_argument("--map-api", help="the map display API to relay to (fixed; local verification only). Omitted: no real zones")
    p.add_argument("--container", action="store_true",
                   help="inside a container: allow a non-loopback bind and http://location-api:<port>, http://map-api:<port>")
    args = p.parse_args(argv)
    try:
        server = build_server(args.host, args.port, args.location_api, map_api=args.map_api, container=args.container)
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"hererisk-ui: not serving ({exc})\n")
        return 3
    sys.stderr.write(f"hererisk-ui: serving on http://{args.host}:{server.server_address[1]} "
                     f"(relay to the Location API{' and the map display API' if args.map_api else ''}; local verification only)\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
