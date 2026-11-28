"""HTTP adapter for the Location API v0.1 (standard library ``http.server``).

    python -m hererisk.location.server [--host 127.0.0.1] [--port 8001] [--sample-data]

* loopback addresses only (Phase 3-A is a local service skeleton, not a public deployment)
* ``--container`` (Phase 3-G, compose.yaml): inside a container the API must bind a non-loopback
  address to be reachable through the published port, so ``--container`` allows that; host exposure
  is decided by the port mapping (``127.0.0.1:8001``). It also allows ``--elevation-api
  http://elevation-api:<port>`` (the Compose service name)
* default: every provider is not connected and answers ``not_available``
* ``--sample-data``: synthetic sample providers for screen checks; every section is marked
  ``synthetic: true`` and the response ``mode`` is ``sample``
* ``--elevation-api http://127.0.0.1:<port>`` (Phase 3-B): the ``elevation`` section comes from
  the existing Elevation API; the other providers stay not connected and ``mode`` is ``local``.
  ``--elevation-token-file`` is the Bearer token file of that API (outside Git, 0600).
  ``--elevation-fixture`` declares that the Elevation API serves fixture data: the section is then
  marked ``synthetic: true`` (fixture values are not real elevations). Without it a fixture dataset
  is refused (``synthetic_not_allowed``)
* ``--address-isj <ZIP or CSV>`` (Phase 3-C): the ``address`` section comes from MLIT
  大字・町丁目レベル位置参照情報, read once at startup (nearest representative point, an estimate).
  A missing or malformed file stops the start (exit 3). Can be combined with ``--elevation-api``
* ``--address-n03 <N03 ZIP>`` (Phase 3-D, with ``--address-isj``): decide the municipality with the
  国土数値情報 N03 行政区域 polygons first, then search only that municipality's points.
  Needs shapely (``pip install -e '.[address]'``)
* ``--address-regions <JSON> --admin-index <admin.sqlite>`` (Phase 3-E; Phase 4-N.7): several prefectures at
  once, one entry per prefecture (``hererisk.location.address_regions``). Replaces ``--address-isj`` /
  ``--address-n03``. The municipality is decided by the common Location Resolver on the N03 admin index of the
  same regions file (``hererisk.location.address_n03``; shared with the hazard providers), not by loading the
  N03 polygons; a decision that fails (busy, limits) is an error section, never a guessed address
* ``--flood-index-refs <refs.json> --admin-index <admin.sqlite>`` (Phase 4-A; through the common base since
  Phase 4-N.6, with ``--address-regions``): the ``hazards.flood`` section comes from the ``flood_sources`` of the
  regions file, searched in the per-source v0.2 indexes named by the explicit local verification reference file
  (``python -m hererisk.flood build-v2 --refs-out``; ``hererisk.location.flood_provider``). A registration /
  file / index that does not match stops the start (exit 3). The flood and tsunami providers share one common
  base (one Location Resolver, one Regional Index Loader: ``hererisk.location.common_base``)
* ``--flood-settings <JSON>`` / ``--flood-diag-index <diag.sqlite>`` / ``--flood-index <v0.1 index.sqlite>``
  (Phase 4-E; ``--flood-index`` is, since Phase 4-N.6, only the v0.1 index the diagnosis index was derived
  from: its meta is read and must hold the same registration and ZIP SHA-256 as the v0.2 indexes):
  with ``diagnosis.shadow_enabled`` the flood diagnosis runs in Shadow beside the Flood Provider
  (``hererisk.location.flood_shadow``); the official answer is unchanged and the counters are at
  ``GET /api/v1/diagnostics/flood-shadow``. A missing, incomplete or foreign diagnosis index stops the
  start (exit 3). ``--flood-diag-index`` without Shadow on is refused (exit 2)
* Phase 4-G: with ``diagnosis.api_enabled`` (a separate switch from Shadow, same ``--flood-diag-index``)
  ``GET /api/v1/diagnostics/flood?lat=&lon=`` returns the official flood section and the diagnostic
  interpretation of the point side by side (``hererisk.location.flood_diagnostics``); ``/api/v1/location``
  is unchanged. ``--flood-diag-index`` is needed exactly when Shadow or the diagnostic API is on
* ``--tsunami-index-refs <refs.json> --admin-index <admin.sqlite>`` (Phase 4-N.5, with ``--address-regions``;
  replaces Phase 4-M's ``--tsunami-index``): the ``hazards.tsunami`` section comes from the ``tsunami_sources``
  of the regions file through the nationwide common base (``hererisk.location.tsunami_provider``): the Location
  Resolver on the N03 admin index (``python -m hererisk.location.admin_index build``), the Source Resolver,
  and the Regional Index Loader on the per-source v0.2 indexes named by the explicit local verification
  reference file (``python -m hererisk.tsunami build-v2 --refs-out``). Resource settings:
  ``conf/common/location-resources.json`` (proposed, not approved) and ``--resources-env <json>`` (e.g.
  ``env/samples/location-resources.local-verification.json``). Off by default (``not_available``); local
  verification only. A registration / file / index / reference that does not match stops the start (exit 3)
* no request line, path, query or position is logged (the stdlib access log is disabled)
* the request body is never read; the API only accepts GET
"""

from __future__ import annotations

import argparse
import ipaddress
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Sequence
from urllib.parse import urlsplit

from hererisk.common.config import ConfigurationError
from hererisk.location.address_provider import AddressDataError, MlitAddressProvider
from hererisk.location.address_regions import load_regions
from hererisk.location.api import LocationApi
from hererisk.flood.errors import DiagIndexError, FloodIndexError
from hererisk.flood.registry import FloodRegistrationError
from hererisk.location.elevation_provider import ElevationProvider
from hererisk.location.orchestrator import Orchestrator
from hererisk.location.providers import default_providers, sample_providers
from hererisk.tsunami.errors import A40FormatError, TsunamiIndexError, TsunamiRegistrationError

SOCKET_TIMEOUT_S = 10
REPO_ROOT = Path(__file__).resolve().parents[3]          # conf/common/location-resources.json (/app in the image)


def make_handler(api: LocationApi):
    class Handler(BaseHTTPRequestHandler):
        server_version = "HereRisk"
        sys_version = ""
        timeout = SOCKET_TIMEOUT_S

        def log_message(self, format, *args):  # noqa: A002 - would log path / query
            return

        def log_error(self, format, *args):  # noqa: A002
            return

        def _dispatch(self) -> None:
            parts = urlsplit(self.path)
            response = api.handle(self.command, parts.path, parts.query)
            self.close_connection = True
            self.send_response(response.status)
            for name, value in response.headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(response.body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(response.body)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _dispatch

    return Handler


class LocationServer(ThreadingHTTPServer):
    """The HTTP server; it owns the providers' shared common base (Phase 4-N.6) and closes it once with the
    server (the providers do not close a base they did not build)."""
    common_base = None

    def server_close(self) -> None:
        super().server_close()
        if self.common_base is not None:
            self.common_base.close()


def build_server(host: str, port: int, *, sample_data: bool = False, elevation_api: str | None = None,
                 elevation_token_file: Path | None = None, elevation_fixture: bool = False,
                 address_isj: Path | None = None, address_n03: Path | None = None,
                 address_regions: Path | None = None, flood_index_refs: Path | None = None,
                 flood_index: Path | None = None,
                 flood_settings: Path | None = None, flood_diag_index: Path | None = None,
                 tsunami_index_refs: Path | None = None, admin_index: Path | None = None,
                 resources_env: Path | None = None, container: bool = False) -> ThreadingHTTPServer:
    if not container and not ipaddress.ip_address(host).is_loopback:
        raise ValueError("the Location API skeleton is only served on a loopback address")
    if address_n03 and not address_isj:
        raise ValueError("--address-n03 needs --address-isj")
    if address_regions and (address_isj or address_n03):
        raise ValueError("--address-regions replaces --address-isj / --address-n03")
    hazards = flood_index_refs or tsunami_index_refs
    if hazards and not address_regions:
        raise ValueError("--flood-index-refs / --tsunami-index-refs need --address-regions and --admin-index")
    if address_regions and not admin_index:            # Phase 4-N.7: the N03 decision is the Location Resolver's
        raise ValueError("--address-regions needs --admin-index (the N03 admin index of the same regions file)")
    if (admin_index or resources_env) and not address_regions:
        raise ValueError("--admin-index / --resources-env are used only with --address-regions")
    shadow = diag_api = False
    if flood_settings or flood_diag_index:
        from hererisk.flood.settings import load_settings
        cfg = load_settings(flood_settings)
        shadow, diag_api = cfg["diagnosis"]["shadow_enabled"], cfg["diagnosis"]["api_enabled"]
        if not flood_index_refs or bool(flood_diag_index) != (shadow or diag_api) \
                or bool(flood_index) != bool(flood_diag_index):
            raise ValueError("Shadow / the diagnostic API need --flood-index-refs, --flood-index, --flood-diag-index "
                             "and diagnosis.shadow_enabled / api_enabled together")
    if flood_index and not (shadow or diag_api):
        raise ValueError("--flood-index (the v0.1 index the diagnosis index was derived from) is used only with "
                         "Shadow / the diagnostic API")
    diagnostics = flood_diagnosis = None
    base = None
    address = bool(address_isj or address_regions)
    if sample_data and (elevation_api or address):
        raise ValueError("--sample-data cannot be combined with connected providers")
    if sample_data:
        orchestrator = Orchestrator(sample_providers(), mode="sample", allow_synthetic=True)
    elif elevation_api or address:
        providers = default_providers()
        if elevation_api:
            providers["elevation"] = ElevationProvider(elevation_api, token_file=elevation_token_file,
                                                       fixture=elevation_fixture, container=container)
        if address_regions:
            from hererisk.common.loader import resources                           # needs shapely (below)
            from hererisk.location.common_base import BaseError, CommonBase
            try:                                         # one Location Resolver + Loader for address and hazards
                base = CommonBase(address_regions, admin_index, resources.load(REPO_ROOT, resources_env))
            except BaseError as exc:
                raise ValueError(f"common base not usable ({exc})") from None
            try:
                from hererisk.location.address_n03 import ResolverMunicipalities
                regions = load_regions(address_regions)
                providers["address"] = MlitAddressProvider([(r["prefecture_code"], r["address_isj"]) for r in regions],
                                                           ResolverMunicipalities(base.resolver))
                if flood_index_refs:
                    from hererisk.location.flood_provider import FloodProvider   # needs shapely
                    providers["flood"] = FloodProvider(address_regions, flood_index_refs, base=base)
                    if flood_index:                          # the diagnosis index's source: same registration / ZIPs
                        providers["flood"].check_derived_index(flood_index)
                    if diag_api:
                        from hererisk.flood.settings import radii
                        from hererisk.location.flood_diagnostics import FloodDiagnosisApi
                        flood_diagnosis = FloodDiagnosisApi(providers["flood"], flood_diag_index, flood_index,
                                                            radii(cfg["local_analysis"])).lookup
                    if shadow:
                        from hererisk.flood.settings import radii
                        from hererisk.location.flood_shadow import ShadowFloodProvider
                        providers["flood"] = ShadowFloodProvider(providers["flood"], flood_diag_index, flood_index,
                                                                 radii(cfg["local_analysis"]))
                        diagnostics = providers["flood"].stats
                if tsunami_index_refs:
                    from hererisk.location.tsunami_provider import TsunamiProvider
                    providers["tsunami"] = TsunamiProvider(address_regions, tsunami_index_refs, base=base)
            except BaseException:
                if base is not None:
                    base.close()                             # a failed start leaves nothing open
                raise
        elif address_isj:
            municipalities = None
            if address_n03:
                from hererisk.location.n03_municipality import N03Municipalities   # needs shapely
                municipalities = N03Municipalities(address_n03)
            providers["address"] = MlitAddressProvider(address_isj, municipalities)
        orchestrator = Orchestrator(providers, mode="local", allow_synthetic=elevation_fixture)
    else:
        orchestrator = Orchestrator(default_providers(), mode="mock", allow_synthetic=False)
    api = LocationApi(orchestrator, diagnostics=diagnostics, flood_diagnosis=flood_diagnosis)
    try:
        server = LocationServer((host, port), make_handler(api))
    except BaseException:
        if base is not None:
            base.close()
        raise
    server.common_base = base
    server.daemon_threads = True
    server.location_api = api            # the same request -> response function, for in-process checks
    return server


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hererisk-location-api", allow_abbrev=False)   # an old flag never maps to a new one
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--sample-data", action="store_true",
                        help="serve synthetic sample sections (development screen checks only)")
    parser.add_argument("--elevation-api", metavar="URL",
                        help="connect the elevation section to the Elevation API at http://127.0.0.1:<port>")
    parser.add_argument("--elevation-token-file", type=Path,
                        help="Bearer token file of that Elevation API (outside Git, 0600)")
    parser.add_argument("--elevation-fixture", action="store_true",
                        help="the Elevation API serves fixture data: mark the section synthetic")
    parser.add_argument("--address-isj", type=Path, metavar="ZIP_OR_CSV",
                        help="MLIT 大字・町丁目レベル位置参照情報 (official ZIP or its Shift-JIS CSV)")
    parser.add_argument("--address-n03", type=Path, metavar="N03_ZIP",
                        help="国土数値情報 N03 行政区域 ZIP: municipality by polygon (needs --address-isj)")
    parser.add_argument("--address-regions", type=Path, metavar="JSON",
                        help="regions file: 位置参照情報 and N03 per prefecture (outside Git)")
    parser.add_argument("--flood-index-refs", type=Path, metavar="JSON",
                        help="local verification reference file of the per-source flood v0.2 indexes "
                             "(python -m hererisk.flood build-v2 --refs-out)")
    parser.add_argument("--flood-index", type=Path, metavar="SQLITE",
                        help="Shadow / diagnostic API only: the v0.1 flood index (python -m hererisk.flood build) the "
                             "diagnosis index was derived from (its meta is read; the section comes from --flood-index-refs)")
    parser.add_argument("--flood-settings", type=Path, metavar="JSON",
                        help='flood settings ({"local_analysis": ..., "diagnosis": {"shadow_enabled": ...}})')
    parser.add_argument("--flood-diag-index", type=Path, metavar="SQLITE",
                        help="flood diagnosis index (python -m hererisk.flood diag build) for the Shadow diagnosis")
    parser.add_argument("--tsunami-index-refs", type=Path, metavar="JSON",
                        help="local verification reference file of the per-source tsunami v0.2 indexes "
                             "(python -m hererisk.tsunami build-v2 --refs-out)")
    parser.add_argument("--admin-index", type=Path, metavar="SQLITE",
                        help="N03 admin index of the regions file (python -m hererisk.location.admin_index build)")
    parser.add_argument("--resources-env", type=Path, metavar="JSON",
                        help="resource settings of this environment (conf/common/location-resources-env.schema.json)")
    parser.add_argument("--container", action="store_true",
                        help="inside a container: allow a non-loopback bind and http://elevation-api:<port> "
                             "(expose only via a 127.0.0.1 port mapping)")
    args = parser.parse_args(argv)
    if args.address_n03 and not args.address_isj:
        sys.stderr.write("hererisk-location-api: --address-n03 needs --address-isj\n")
        return 2
    if args.flood_settings or args.flood_diag_index:
        from hererisk.flood.settings import FloodSettingsError, load_settings
        try:
            diag = load_settings(args.flood_settings)["diagnosis"]
        except FloodSettingsError as exc:
            sys.stderr.write(f"hererisk-location-api: {exc}\n")
            return 2
        if not args.flood_index_refs or bool(args.flood_diag_index) != (diag["shadow_enabled"] or diag["api_enabled"]) \
                or bool(args.flood_index) != bool(args.flood_diag_index):
            sys.stderr.write("hererisk-location-api: Shadow / the diagnostic API need --flood-index-refs, --flood-index, "
                             "--flood-diag-index and diagnosis.shadow_enabled / api_enabled together\n")
            return 2
    if (args.elevation_token_file or args.elevation_fixture) and not args.elevation_api:
        sys.stderr.write("hererisk-location-api: --elevation-token-file / --elevation-fixture need --elevation-api\n")
        return 2
    try:
        server = build_server(args.host, args.port, sample_data=args.sample_data, elevation_api=args.elevation_api,
                              elevation_token_file=args.elevation_token_file,
                              elevation_fixture=args.elevation_fixture, address_isj=args.address_isj,
                              address_n03=args.address_n03, address_regions=args.address_regions,
                              flood_index_refs=args.flood_index_refs,
                              flood_index=args.flood_index, flood_settings=args.flood_settings,
                              flood_diag_index=args.flood_diag_index, tsunami_index_refs=args.tsunami_index_refs,
                              admin_index=args.admin_index, resources_env=args.resources_env,
                              container=args.container)
    except ImportError:
        sys.stderr.write("hererisk-location-api: --address-n03 needs shapely (pip install -e '.[address]')\n")
        return 3
    except DiagIndexError as exc:
        sys.stderr.write(f"hererisk-location-api: flood diagnosis index rejected ({exc}); not serving\n")
        return 3
    except (TsunamiRegistrationError, TsunamiIndexError, A40FormatError) as exc:
        sys.stderr.write(f"hererisk-location-api: tsunami data rejected ({exc}); not serving\n")
        return 3
    except (FloodRegistrationError, FloodIndexError) as exc:
        sys.stderr.write(f"hererisk-location-api: flood data rejected ({exc}); not serving\n")
        return 3
    except AddressDataError as exc:
        sys.stderr.write(f"hererisk-location-api: address data rejected ({exc}); not serving\n")
        return 3
    except ConfigurationError:
        sys.stderr.write("hererisk-location-api: resource settings rejected; not serving\n")
        return 3
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"hererisk-location-api: not serving ({type(exc).__name__})\n")
        return 3
    sys.stderr.write(f"hererisk-location-api: serving on http://{args.host}:{server.server_address[1]}"
                     f"{' (sample data: synthetic)' if args.sample_data else ''}"
                     f"{' (elevation: connected)' if args.elevation_api else ''}"
                     f"{' (address: connected)' if args.address_isj or args.address_regions else ''}"
                     f"{' (address regions: file)' if args.address_regions else ''}"
                     f"{' (municipality: N03 polygons)' if args.address_n03 else ''}"
                     f"{' (flood: connected via the common base, local verification)' if args.flood_index_refs else ''}"
                     f"{' (flood diagnosis index: Shadow / diagnostic API, diagnosis only)' if args.flood_diag_index else ''}"
                     f"{' (tsunami: connected via the common base, local verification)' if args.tsunami_index_refs else ''}\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
