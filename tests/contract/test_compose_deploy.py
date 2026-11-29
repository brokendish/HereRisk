"""Contract tests: Phase 3-G Docker Compose (container bind rule + static checks of compose.yaml).

The real container run (build, start, address search, elevation through the Compose network,
Data Inventory page) is a manual check (README "Docker Compose"); these tests cover the
``--container`` code rule and the safety properties of the deployment files.
"""

from __future__ import annotations

import json

import re

import pytest

from e2e_support import REPO
from hererisk.common.api_auth import write_new_token_file
from hererisk.data_inventory import web
from hererisk.data_inventory.__main__ import main as inventory_cli
from hererisk.location import server as location_server
from hererisk.location.elevation_provider import ElevationConfigError, ElevationProvider

COMPOSE = (REPO / "compose.yaml").read_text(encoding="utf-8")
DOCKERFILE = (REPO / "deploy/app/Dockerfile").read_text(encoding="utf-8")
APP = REPO / "deploy" / "app"


def _service(name: str) -> str:
    """The block of one service in compose.yaml (up to the next top-level service key)."""
    match = re.search(rf"^  {name}:[^\n]*\n(.*?)(?=^  [a-z][a-z-]*:[^\n]*\n|^\S)", COMPOSE, re.M | re.S)
    assert match, name
    return "\n".join(l for l in match.group(1).splitlines() if not l.lstrip().startswith("#")) + "\n"


class FakeServer:
    daemon_threads = False
    bound: list = []

    def __init__(self, address, handler):
        FakeServer.bound.append(address)

    def server_close(self):
        pass


@pytest.fixture
def no_bind(monkeypatch):
    FakeServer.bound = []
    monkeypatch.setattr(location_server, "ThreadingHTTPServer", FakeServer)
    monkeypatch.setattr(location_server, "LocationServer", FakeServer)     # Phase 4-N.6: the server's own class
    monkeypatch.setattr(web, "ThreadingHTTPServer", FakeServer)
    return FakeServer.bound


# --container: non-loopback bind only when asked for ----------------------------------------------
def test_location_api_container_bind(no_bind) -> None:
    with pytest.raises(ValueError):
        location_server.build_server("0.0.0.0", 8001)
    assert no_bind == []
    location_server.build_server("0.0.0.0", 8001, container=True)
    assert no_bind == [("0.0.0.0", 8001)]


def test_elevation_service_name_only_in_container_mode(tmp_path) -> None:
    with pytest.raises(ElevationConfigError):
        ElevationProvider("http://elevation-api:8000")
    ElevationProvider("http://elevation-api:8000", container=True)
    ElevationProvider("http://127.0.0.1:8000", container=True)
    for url in ("http://localhost:8000", "http://10.0.0.1:8000", "http://elevation-api",
                "https://elevation-api:8000", "http://elevation-api:8000/api", "http://u:p@elevation-api:8000",
                "http://data-inventory:8090"):
        with pytest.raises(ElevationConfigError):
            ElevationProvider(url, container=True)
    token = tmp_path / "api-token"
    write_new_token_file(token)
    provider = ElevationProvider("http://elevation-api:8000", token_file=token, container=True)
    assert provider._host == "elevation-api" and provider._port == 8000


def test_location_main_passes_container_flag(monkeypatch) -> None:
    calls = []

    def fake_build(*args, **kw):
        calls.append(kw["container"])
        raise ValueError("stop here")
    monkeypatch.setattr(location_server, "build_server", fake_build)
    assert location_server.main(["--host", "0.0.0.0", "--container"]) == 3
    assert location_server.main(["--host", "0.0.0.0"]) == 3
    assert calls == [True, False]


def test_data_inventory_container_bind(no_bind, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(web, "build_inventory", lambda regions, ledger: {"items": []})
    web.build_server(tmp_path / "regions.json", tmp_path / "ledger.json", 8090)
    web.build_server(tmp_path / "regions.json", tmp_path / "ledger.json", 8090, container=True)
    assert no_bind == [("127.0.0.1", 8090), ("0.0.0.0", 8090)]
    assert inventory_cli(["--regions", str(tmp_path / "regions.json"), "--container"]) == 2   # needs --serve


# compose.yaml ---------------------------------------------------------------------------------
def test_host_ports_are_loopback_only() -> None:
    ports = re.findall(r'^\s+- "([^"]*:\d+:\d+)"$', COMPOSE, re.M)
    assert sorted(ports) == ["127.0.0.1:8000:8000", "127.0.0.1:8001:8001", "127.0.0.1:8011:8001", "127.0.0.1:8012:8001",
                            "127.0.0.1:8013:8001", "127.0.0.1:8020:8020", "127.0.0.1:8020:8020", "127.0.0.1:8090:8090"]
    ui = _service("ui")                                                   # Phase UI-1: local check only, opt-in
    assert 'profiles: ["ui"]' in ui and '"--location-api", "http://location-api:8001"' in ui and "secrets:" not in ui
    # synthetic-data UI check (run instead of "ui" when the real location-api cannot start): opt-in, no data, no
    # secret, no volume, the sample API without a host port and only on its own network
    sample_api, sample_ui = _service("location-api-sample"), _service("ui-sample")
    assert 'profiles: ["ui-sample"]' in sample_api and 'profiles: ["ui-sample"]' in sample_ui
    assert '"--sample-data"' in sample_api and "ports:" not in sample_api
    for svc in (sample_api, sample_ui):
        assert "secrets:" not in svc and "volumes:" not in svc and "public" not in svc and "ui-sample" in svc
    assert 'aliases: ["location-api"]' in sample_api and '"--location-api", "http://location-api:8001"' in sample_ui
    assert "--tsunami-index" not in _service("location-api")                  # Phase 4-M: tsunami only when asked
    assert 'profiles: ["tsunami"]' in _service("location-api-tsunami")
    for forbidden in ("network_mode: host", "privileged", "docker.sock", "/var/run/docker", "cap_add",
                      "pid: host", "ipc: host", "0.0.0.0:", "--private-experiment", "--production"):
        assert forbidden not in COMPOSE, forbidden


def test_hardening_and_read_only_data() -> None:
    for required in ("read_only: true", "cap_drop:", "no-new-privileges:true", 'user: "10001:10001"'):
        assert required in COMPOSE, required
    for name in ("location-api", "data-inventory"):
        assert "${HERERISK_DATA_DIR:-${HOME}/hererisk-data}:/data:ro" in _service(name)
        assert "/data/regions.json" in _service(name)
    assert "elevation-data:/var/lib/hererisk:ro" in _service("elevation-api")
    assert "http://elevation-api:8000" in _service("location-api")
    assert "--elevation-fixture" in _service("location-api")          # fixture stays synthetic: true
    assert "--fixture-demo" in _service("elevation-api")


def test_flood_index_is_built_offline_and_mounted_read_only() -> None:
    build = _service("flood-index")
    assert 'profiles: ["init"]' in build and "network_mode: none" in build
    assert "${HERERISK_DATA_DIR:-${HOME}/hererisk-data}:/data:ro" in build   # official data stays read only
    assert "flood-index:/var/lib/hererisk-flood\n" in build                  # only the index volume is writable
    loc = _service("location-api")                                    # Phase 4-N.6: v0.2 through the common base
    assert "flood-index-v2:/var/lib/hererisk-flood-v2:ro" in loc and "--flood-index-refs" in loc
    assert "admin-index:/var/lib/hererisk-admin:ro" in loc and "environment:" not in loc   # MALLOC_ARENA_MAX: not set
    assert "OOM-killed" in COMPOSE and "MALLOC_ARENA_MAX=2 kept the peak" in COMPOSE   # the 1 GiB limit is stated
    assert "proposed-4n6-unapproved" not in COMPOSE                     # (Phase 4-N.6 proposals, approved in 4-N.7)
    assert "/app/env/samples/location-resources.local-verification.json" in loc   # OWNER's local verification sample
    v2 = _service("flood-index-v2")
    assert 'profiles: ["init"]' in v2 and "network_mode: none" in v2 and "flood-index-v2:/var/lib/hererisk-flood-v2\n" in v2
    assert "name: hererisk-flood-index" in COMPOSE and "name: hererisk-flood-index-v2" in COMPOSE


def test_flood_verify_is_one_shot_and_read_only() -> None:
    v = _service("flood-verify")
    assert 'profiles: ["verify"]' in v and "network_mode: none" in v and 'restart: "no"' in v
    assert "${HERERISK_DATA_DIR:-${HOME}/hererisk-data}:/data:ro" in v and "flood-index:/var/lib/hererisk-flood:ro" in v
    assert "${HERERISK_REPORT_DIR:-${HOME}/.hererisk-local/reports}:/reports" in v   # reports outside Git
    assert "ports:" not in v


def test_flood_local_analysis_is_one_shot_and_read_only() -> None:
    v = _service("flood-local-analysis")
    assert 'profiles: ["verify"]' in v and "network_mode: none" in v and 'restart: "no"' in v
    assert "${HERERISK_DATA_DIR:-${HOME}/hererisk-data}:/data:ro" in v and "flood-index:/var/lib/hererisk-flood:ro" in v
    assert "${HERERISK_REPORT_DIR:-${HOME}/.hererisk-local/reports}:/reports" in v and "ports:" not in v


def test_flood_diag_is_offline_built_and_read_only_when_used() -> None:
    b = _service("flood-diag-build")
    assert 'profiles: ["init"]' in b and "network_mode: none" in b
    assert "${HERERISK_DATA_DIR:-${HOME}/hererisk-data}:/data:ro" in b and "flood-index:/var/lib/hererisk-flood:ro" in b
    assert "flood-diag:/var/lib/hererisk-flood-diag\n" in b                 # its own volume, the only writable one
    v = _service("flood-diag")
    assert 'profiles: ["verify"]' in v and "network_mode: none" in v and 'restart: "no"' in v and "ports:" not in v
    assert "flood-diag:/var/lib/hererisk-flood-diag:ro" in v and "/data" not in v   # no official ZIP at lookup time
    assert "name: hererisk-flood-diag" in COMPOSE and "/var/lib/hererisk-flood-diag" in DOCKERFILE


def test_flood_shadow_is_opt_in_and_read_only() -> None:
    loc = _service("location-api")
    assert "--flood-settings" not in loc and "--flood-diag-index" not in loc        # the default API: no Shadow
    s = _service("location-api-shadow")
    assert 'profiles: ["shadow"]' in s and '"127.0.0.1:8011:8001"' in s
    assert "flood-diag:/var/lib/hererisk-flood-diag:ro" in s and "flood-index:/var/lib/hererisk-flood:ro" in s
    assert "./deploy/flood/flood-settings.shadow.json:/etc/hererisk/flood-settings.json:ro" in s
    v = _service("flood-shadow-verify")
    assert 'profiles: ["verify"]' in v and "network_mode: none" in v and "flood-diag:/var/lib/hererisk-flood-diag:ro" in v
    cfg = json.loads((REPO / "deploy/flood/flood-settings.shadow.json").read_text(encoding="utf-8"))
    assert cfg["diagnosis"]["shadow_enabled"] is True and cfg["local_analysis"]["enabled"] is False


def test_flood_diagnostic_api_is_opt_in_and_read_only() -> None:
    loc = _service("location-api")
    assert "diagnostic-api" not in loc and "--flood-diag-index" not in loc        # the default API: off
    s = _service("location-api-diagnostic")
    assert 'profiles: ["diagnostic-api"]' in s and '"127.0.0.1:8012:8001"' in s and 'restart: "no"' in s
    assert "flood-diag:/var/lib/hererisk-flood-diag:ro" in s and "flood-index:/var/lib/hererisk-flood:ro" in s
    assert "./deploy/flood/flood-settings.diagnostic-api.json:/etc/hererisk/flood-settings.json:ro" in s
    v = _service("flood-diag-api-verify")
    assert 'profiles: ["verify"]' in v and "network_mode: none" in v and "ports:" not in v
    assert "flood-diag:/var/lib/hererisk-flood-diag:ro" in v
    cfg = json.loads((REPO / "deploy/flood/flood-settings.diagnostic-api.json").read_text(encoding="utf-8"))
    assert cfg["diagnosis"] == {"shadow_enabled": False, "api_enabled": True} and cfg["local_analysis"]["enabled"] is False
    shadow = json.loads((REPO / "deploy/flood/flood-settings.shadow.json").read_text(encoding="utf-8"))
    assert "api_enabled" not in shadow["diagnosis"]                       # Shadow alone does not open the API


def test_data_inventory_is_admin_only_and_isolated() -> None:
    inv = _service("data-inventory")
    assert 'profiles: ["admin"]' in inv
    assert re.search(r"networks:\n\s+- admin\n", inv) and "public" not in inv
    assert "secrets:" not in inv                                      # no token for the page
    for name in ("location-api", "elevation-api"):
        svc = _service(name)
        assert "profiles:" not in svc and re.search(r"networks:\n\s+- public\n", svc)
        # not on the admin network (Phase 4-N.6: "--admin-index" is the N03 administrative-area index, not the page)
        assert not re.search(r"networks:\n(\s+- \S+\n)*\s+- admin\n", svc) and "data-inventory" not in svc
    assert "--serve" in inv and "--container" in inv


def test_healthchecks_use_existing_endpoints() -> None:
    assert "/api/v1/elevation" in _service("elevation-api")
    assert "/api/v1/location?" in _service("location-api")
    assert "/inventory.json" in _service("data-inventory")
    assert "/health" not in COMPOSE


def test_secret_and_data_defaults_outside_repository() -> None:
    defaults = re.findall(r"\$\{HERERISK_(?:SECRET|DATA|REPORT)_DIR:-(\$\{HOME\}/[^}]+)\}", COMPOSE)
    assert sorted(set(defaults)) == ["${HOME}/.hererisk-local/reports", "${HOME}/.hererisk-local/secrets",
                                     "${HOME}/hererisk-data"]
    assert len(defaults) == sum(COMPOSE.count(f"${{HERERISK_{k}_DIR:-") for k in ("SECRET", "DATA", "REPORT"))


def test_image_contains_code_only() -> None:
    ignore = (APP / "Dockerfile.dockerignore").read_text().splitlines()
    assert ignore[0] == "*"   # allowlist: nothing enters the image unless listed
    assert {l for l in ignore if l.startswith("!")} == {
        "!src/hererisk", "!api/elevation/conf", "!docs/data-sources/official-source-ledger.json",
        "!tests/fixtures/elevation-fixture", "!deploy/app/requirements.txt", "!deploy/fixture-vps/init-fixture.sh",
        # Phase 4-N.5: resource settings definition (proposed) and its local verification sample: no secrets
        "!conf/common", "!env/samples"}
    dockerfile = (APP / "Dockerfile").read_text()
    assert "USER 10001:10001" in dockerfile and "ARG" not in dockerfile
    instructions = "\n".join(l for l in dockerfile.splitlines() if not l.lstrip().startswith("#"))
    assert "secret" not in instructions.lower() and "token" not in instructions.lower()
    for text in (COMPOSE, dockerfile):
        assert not re.search(r"[A-Za-z0-9_-]{43,}", text.replace("hererisk", "")) and "Bearer ey" not in text


def test_requirements_pinned_binary() -> None:
    reqs = dict(line.split("==") for line in (APP / "requirements.txt").read_text().split())
    assert reqs["pypng"] == "0.20220715.0" and reqs["jsonschema"].startswith("4.")
    assert reqs["shapely"].startswith("2.") and "numpy" in reqs
    fixture_reqs = dict(line.split("==") for line in
                        (REPO / "deploy" / "fixture-vps" / "requirements.txt").read_text().split())
    assert all(reqs[k] == v for k, v in fixture_reqs.items())   # same versions as Phase 1-I
    assert "--only-binary=:all:" in (APP / "Dockerfile").read_text()
