"""Contract tests: Phase UI-3C-VPS deployment files (static checks only).

Nothing is built or started here. The container run, the Caddy reload and the check that no
position reaches the logs are OWNER steps (docs/operations/ui-sample-vps-runbook-v0.1.md).
"""

from __future__ import annotations

import copy
import importlib.util
import re

from e2e_support import REPO

DEPLOY = REPO / "deploy" / "ui-sample-vps"
_SPEC = importlib.util.spec_from_file_location("check_caddy_logs", DEPLOY / "check_caddy_logs.py")
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
check, HOST = _MODULE.check, _MODULE.HOST


def _code(name: str) -> str:
    """The file without its comments."""
    text = (DEPLOY / name).read_text(encoding="utf-8")
    return "\n".join(re.sub(r"(^|\s)#.*$", "", line).rstrip() for line in text.splitlines()) + "\n"


def _service(name: str) -> str:
    services = _code("compose.yaml").split("\nservices:\n")[1].split("\nnetworks:\n")[0]
    match = re.search(rf"^  {name}:\n(.*?)(?=^  [a-z]|\Z)", services, re.M | re.S)
    assert match, name
    return match.group(1)


def _block(text: str, head: str) -> str:
    """The body of one Caddyfile block (balanced braces)."""
    start = text.index(head + " {") + len(head) + 2
    depth = 1
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start:i]
    raise AssertionError(f"unbalanced block: {head}")


def test_compose_is_a_separate_project_without_build_data_or_secrets() -> None:
    compose = _code("compose.yaml")
    assert re.search(r"^name: hererisk-ui-sample$", compose, re.M)
    names = re.findall(r"(?:container_name|^    name): (\S+)", compose, re.M)
    assert len(names) == 4 and all(n.startswith("hererisk-ui-sample-") for n in names), names
    assert "pull_policy: never" in compose
    for forbidden in ("build:", "volumes:", "secrets:", "env_file", "external:", "privileged", "docker.sock",
                      "cap_add", "network_mode", "pid: host", "ipc: host"):
        assert forbidden not in compose, forbidden


def test_only_the_ui_is_published_and_only_on_loopback() -> None:
    assert re.findall(r'- "([^"]*:\d+)"', _code("compose.yaml")) == ["127.0.0.1:8020:8020"]
    api = _service("location-api")
    assert "ports:" not in api and "edge" not in api and "- backend" in api
    assert re.search(r"^  backend:\s*\n    name: \S+\n    internal: true$", _code("compose.yaml"), re.M)


def test_location_api_is_synthetic_and_resources_are_limited() -> None:
    compose, api, ui = _code("compose.yaml"), _service("location-api"), _service("ui")
    assert '"--sample-data"' in api and '"http://location-api:8001"' in ui
    for required in ("read_only: true", "cap_drop:", "no-new-privileges:true", 'user: "10001:10001"',
                     "pids_limit:", "max-size:", "max-file:", "restart: unless-stopped"):
        assert required in compose, required
    total = 0
    for service in (api, ui):
        assert "<<: *hardening" in service and "cpus:" in service and "healthcheck:" in service
        limit = re.search(r"mem_limit: (\d+)m", service).group(1)
        assert f"memswap_limit: {limit}m" in service      # no additional swap
        total += int(limit)
    assert total <= 384


def test_caddy_template_keeps_the_fixture_api_apart_from_basic_auth() -> None:
    site = _block(_code("Caddyfile.example"), "hererisk.brokendish.org")
    fixture = _block(site, "handle /api/v1/elevation*")
    ui = _block(site, "handle")
    assert "reverse_proxy 127.0.0.1:18080" in fixture and "basicauth" not in fixture
    assert "basicauth" in ui and "reverse_proxy 127.0.0.1:8020" in ui
    assert site.count("reverse_proxy") == 2 and "8001" not in site


def test_caddy_template_filters_the_error_log_of_the_hererisk_host_only() -> None:
    caddy = _code("Caddyfile.example")
    assert re.findall(r"^[ \t]*log\b.*$", caddy, re.M) == ["\tlog hererisk_error {", "\tlog {"]   # no default log
    error_log = _block(caddy, "log hererisk_error")
    assert re.search(r"include http\.log\.error\.log\d+$", error_log, re.M)
    assert re.findall(r"delete (\w+)", _block(error_log, "request>uri query")) == ["lat", "lon"]
    site = _block(caddy, "hererisk.brokendish.org")
    assert _block(site, "log").split() == ["output", "discard"]                  # no access log
    assert "handle_errors" not in caddy and "debug" not in caddy
    raw = (DEPLOY / "Caddyfile.example").read_text(encoding="utf-8")
    assert "tester <BCRYPT_HASH>" in raw and "$2" not in raw and "@" not in raw


def _adapted(sites: list[str], error_log: str | None = None) -> dict:
    """The logging part of an adapted configuration, in the shape Caddy 2.6.2's adapter builds."""
    logs, names, exclude = {}, {}, []
    if error_log:
        logs["hererisk_error"] = {
            "include": [f"http.log.error.{error_log}"],
            "encoder": {"format": "filter", "wrap": {"format": "json"}, "fields": {"request>uri": {
                "filter": "query", "actions": [{"type": "delete", "parameter": "lat"},
                                               {"type": "delete", "parameter": "lon"}]}}}}
        exclude.append(f"http.log.error.{error_log}")
    for i, host in enumerate(sites):
        output = {"output": "discard"} if host == HOST else {"output": "file", "filename": f"/var/log/{host}"}
        logs[f"log{i}"] = {"writer": output, "include": [f"http.log.access.log{i}"]}
        names[host] = f"log{i}"
        exclude.append(f"http.log.access.log{i}")
    logs["default"] = {"exclude": exclude}
    return {"logging": {"logs": logs}, "apps": {"http": {"servers": {"srv0": {"logs": {"logger_names": names}}}}}}


def test_log_scope_check_accepts_only_a_change_of_the_hererisk_host() -> None:
    before = _adapted(["a.example", "b.example", "c.example"])
    good = _adapted(["a.example", "b.example", "c.example", HOST], "log3")
    assert check(before, good) == []
    assert check(before, before)                                                        # no own logger name
    assert check(before, _adapted(["a.example", "b.example", "c.example", HOST], "log2"))   # wrong number
    assert check(before, _adapted([HOST, "a.example", "b.example", "c.example"], "log0"))   # others renumbered
    reformatted = copy.deepcopy(good)
    reformatted["logging"]["logs"]["default"]["encoder"] = {"format": "filter"}
    assert check(before, reformatted)                                                   # default log changed
    kept = copy.deepcopy(good)
    kept["logging"]["logs"]["hererisk_error"]["encoder"]["fields"]["request>uri"]["actions"].pop()
    assert check(before, kept)                                                          # lon is not deleted
