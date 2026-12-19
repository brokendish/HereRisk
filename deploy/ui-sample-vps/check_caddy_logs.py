"""Check that the HereRisk change of the Caddyfile touches the logging of the HereRisk host only.

    python3 check_caddy_logs.py <(caddy adapt --config BEFORE --adapter caddyfile) \
                                <(caddy adapt --config AFTER --adapter caddyfile)

Reads two adapted (JSON) Caddy 2.6.2 configurations; changes nothing. Prints only the findings,
never the configuration (it holds the password hash). Exit code 0: OK, 1: problems found.
"""

from __future__ import annotations

import json
import sys

HOST = "hererisk.brokendish.org"
ERROR_LOG = "hererisk_error"


def _logs(config: dict) -> dict:
    return config.get("logging", {}).get("logs", {})


def _names(config: dict) -> dict:
    servers = config.get("apps", {}).get("http", {}).get("servers", {})
    return {host: name for server in servers.values()
            for host, name in ((server.get("logs") or {}).get("logger_names") or {}).items()}


def check(before: dict, after: dict) -> list[str]:
    """The problems found (empty: OK)."""
    problems = []
    logs, names = _logs(after), _names(after)
    name = names.get(HOST)
    if not name:
        return [f"{HOST} has no logger name of its own (no \"log\" directive in its block?)"]
    error_log = logs.get(ERROR_LOG, {})
    if error_log.get("include") != [f"http.log.error.{name}"]:
        problems.append(f"{ERROR_LOG} must include http.log.error.{name}, not {error_log.get('include')}")
    uri = (error_log.get("encoder", {}).get("fields") or {}).get("request>uri", {})
    deleted = {a.get("parameter") for a in uri.get("actions", []) if a.get("type") == "delete"}
    if uri.get("filter") != "query" or not {"lat", "lon"} <= deleted:
        problems.append(f"{ERROR_LOG} does not delete lat and lon from request>uri")
    if logs.get(name, {}).get("writer", {}).get("output") != "discard":
        problems.append(f"the access log of {HOST} is not discarded")

    own = {"default", ERROR_LOG, name}
    if {k: v for k, v in _logs(before).items() if k != "default"} != {k: v for k, v in logs.items() if k not in own}:
        problems.append("the log settings of another site differ")
    if {h: n for h, n in _names(before).items() if h != HOST} != {h: n for h, n in names.items() if h != HOST}:
        problems.append("the logger name of another site differs")
    old, new = dict(_logs(before).get("default", {})), dict(logs.get("default", {}))
    added = set(new.pop("exclude", [])) ^ set(old.pop("exclude", []))
    if old != new or added != {f"http.log.error.{name}", f"http.log.access.{name}"}:
        problems.append("the default log changes by more than leaving out the HereRisk host")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 1
    configs = []
    for path in argv:
        with open(path, encoding="utf-8") as f:
            configs.append(json.load(f))
    problems = check(*configs)
    print("\n".join(f"NG: {p}" for p in problems) or "OK: only the HereRisk host's logging changes")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
