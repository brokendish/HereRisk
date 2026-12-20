"""HTTP server of the map display API (Phase MAP-1B). Local verification only, apart from the Location API.

    python -m hererisk.map.server --regions <regions.json> --admin-index <admin.sqlite> \\
        --flood-index-refs <refs.json> [--tsunami-index-refs <refs.json>] \\
        --resources-env env/samples/map-resources.local-verification.json \\
        [--host 127.0.0.1] [--port 8030] [--container]

* loopback only, unless ``--container`` (then only a 127.0.0.1 port mapping may expose it)
* its own common base (Location Resolver + Regional Index Loader) with its own memory settings: nothing is shared
  with the Location API's process
* at most ``MAX_IN_FLIGHT`` requests are handled and sent at once (each may hold one response of up to 4 MiB);
  more wait ``IN_FLIGHT_WAIT_S`` and then get ``busy``
* no request line, path, query or position is logged; only GET; no CORS header
* a data set whose index does not pass its checks is reported on stderr, listed as ``unavailable`` and answers
  ``dataset_unavailable``, also when no data set is usable (the list can tell so). No registered data set, or a
  wrong registration / admin index / setting, stops the start (exit 3)
"""

from __future__ import annotations

import argparse
import ipaddress
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Sequence
from urllib.parse import urlsplit

from hererisk.common.config import ConfigurationError
from hererisk.common.loader import resources
from hererisk.location.address_provider import AddressDataError
from hererisk.location.common_base import BaseError, CommonBase
from hererisk.map import datasets
from hererisk.map.api import MapApi, MapLimits, error

SOCKET_TIMEOUT_S = 10
MAX_IN_FLIGHT = 4
IN_FLIGHT_WAIT_S = 1.0
REPO_ROOT = Path(__file__).resolve().parents[3]


def make_handler(api: MapApi, slots: threading.BoundedSemaphore):
    class Handler(BaseHTTPRequestHandler):
        server_version = "HereRisk"
        sys_version = ""
        timeout = SOCKET_TIMEOUT_S

        def log_message(self, format, *args):  # noqa: A002 - would log the query (a position)
            return

        def log_error(self, format, *args):  # noqa: A002
            return

        def _send(self, response) -> None:
            self.close_connection = True
            self.send_response(response.status)
            for name, value in {**response.headers, "Content-Length": str(len(response.body)), "Connection": "close",
                                "X-Content-Type-Options": "nosniff"}.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(response.body)

        def _dispatch(self) -> None:
            parts = urlsplit(self.path)
            if not slots.acquire(timeout=IN_FLIGHT_WAIT_S):
                return self._send(error("busy", parts.path))
            try:
                self._send(api.handle(self.command, parts.path, parts.query))
            finally:
                slots.release()

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _dispatch

    return Handler


class MapServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64            # a burst gets an answer (busy), not a refused connection (the default is 5)
    common_base: CommonBase | None = None

    def server_close(self) -> None:
        super().server_close()
        if self.common_base is not None:
            self.common_base.close()


def build_server(host: str, port: int, *, regions: Path, admin_index: Path, flood_index_refs: Path,
                 tsunami_index_refs: Path | None = None, resources_env: Path | None = None, container: bool = False,
                 limits: MapLimits = MapLimits(), log=lambda m: None) -> MapServer:
    if not container and not ipaddress.ip_address(host).is_loopback:
        raise ValueError("the map API is only served on a loopback address")
    base = CommonBase(regions, admin_index, resources.load(REPO_ROOT, resources_env))
    try:
        found = [*datasets.flood(base, regions, flood_index_refs), *datasets.tsunami(base, regions, tsunami_index_refs)]
        for d in found:
            log(f"dataset {d.dataset_id}: " + (f"unavailable ({d.unavailable})" if d.ref is None else "ready"))
        if not found:
            raise ValueError("no registered data set")
        if not any(d.ref for d in found):
            log("no data set is usable: every one is listed as unavailable")
        api = MapApi(base, found, limits)
        server = MapServer((host, port), make_handler(api, threading.BoundedSemaphore(MAX_IN_FLIGHT)))
    except BaseException:
        base.close()
        raise
    server.common_base = base
    server.map_api = api                  # the same request -> response function, for in-process checks
    return server


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="hererisk-map-api", allow_abbrev=False)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8030)
    p.add_argument("--regions", type=Path, required=True, help="the regions file (outside Git)")
    p.add_argument("--admin-index", type=Path, required=True, help="the N03 admin index of the same regions file")
    p.add_argument("--flood-index-refs", type=Path, required=True, help="reference file of the flood v0.2 indexes")
    p.add_argument("--tsunami-index-refs", type=Path, help="reference file of the tsunami v0.2 indexes (without it the "
                                                           "registered tsunami data sets are listed as unavailable)")
    p.add_argument("--resources-env", type=Path, help="resource settings of this environment")
    p.add_argument("--container", action="store_true", help="inside a container: allow a non-loopback bind")
    a = p.parse_args(argv)
    say = lambda m: sys.stderr.write(f"hererisk-map-api: {m}\n")      # noqa: E731
    try:
        server = build_server(a.host, a.port, regions=a.regions, admin_index=a.admin_index,
                              flood_index_refs=a.flood_index_refs, tsunami_index_refs=a.tsunami_index_refs,
                              resources_env=a.resources_env, container=a.container, log=say)
    except (BaseError, AddressDataError, ConfigurationError) as exc:
        say(f"not serving ({exc})")
        return 3
    except (ValueError, OSError) as exc:
        say(f"not serving ({type(exc).__name__})")
        return 3
    say(f"serving on http://{a.host}:{server.server_address[1]} (local verification only)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
