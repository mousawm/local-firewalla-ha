"""The app's Scan page and Custom DNS Rules, read from the box.

- External Open Ports: `cmd startExternalScan {target: "0.0.0.0"}` asks the
  Firewalla cloud to probe each WAN's public address (it can take a minute
  and has a cooldown); `get externalScanResults` returns
  `{results: {<wan uuid>: {state, ts, ets, result: [{ip, scan: [{portid,
  protocol, service..., owner: {type}}]}]}}}`.
- System Vulnerabilities (weak passwords on local services):
  `cmd scheduleWeakPasswordScanTask {type: "host", target: "0.0.0.0"}` starts
  a scan of the Scan Scope, `cmd stopWeakPasswordScanTask` stops it and
  `get weakPasswordScanTasks` returns `{tasks: {<key>: {state, ts, ets,
  results: [{host, ips, result: [{username, password, protocol, port,
  serviceName, ip}]}]}}, lastCompletedScanTs}`. Passwords are dropped here:
  they never reach Home Assistant's state or logs.
- Port Forwarding: init `extension.portforward.maps`.
- Custom DNS Rules: rules with `action: "address"`, the domain in `target`
  and the answer in `resolver`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .model import _as_float

SCAN_STATES_BUSY = ("scanning", "queued")


def _name_for(mac: str, names: Mapping[str, str]) -> str:
    return names.get(mac.lower(), mac)


def parse_external_scan(
    payload: Mapping[str, Any] | None, wan_names: Mapping[str, str]
) -> dict[str, Any]:
    """Return open ports found from the Internet, per WAN."""
    results = (payload or {}).get("results")
    wans: list[dict[str, Any]] = []
    if isinstance(results, Mapping):
        for uuid, wan in results.items():
            if not isinstance(wan, Mapping):
                continue
            ports: list[dict[str, Any]] = []
            for entry in wan.get("result") or []:
                if not isinstance(entry, Mapping):
                    continue
                for port in entry.get("scan") or []:
                    if not isinstance(port, Mapping):
                        continue
                    owner = port.get("owner")
                    ports.append(
                        {
                            "ip": str(entry.get("ip") or ""),
                            "port": str(port.get("portid") or ""),
                            "protocol": str(port.get("protocol") or "tcp").upper(),
                            "service": str(
                                port.get("serviceName") or port.get("name") or ""
                            ),
                            "opened_by": str(owner.get("type") or "")
                            if isinstance(owner, Mapping)
                            else "",
                        }
                    )
            wans.append(
                {
                    "wan": str(uuid),
                    "name": wan_names.get(str(uuid), str(uuid)),
                    "scanning": wan.get("state") == "scanning",
                    "scanned_at": _as_float(wan.get("ets")) or _as_float(wan.get("ts")),
                    "ports": ports,
                }
            )
    return {
        "wans": wans,
        "open_ports": sum(len(w["ports"]) for w in wans),
        "errors": [
            str(e.get("msg") or e.get("err"))
            for e in (payload or {}).get("errors") or []
            if isinstance(e, Mapping)
        ],
    }


def parse_vulnerability_scan(
    payload: Mapping[str, Any] | None, names: Mapping[str, str]
) -> dict[str, Any]:
    """Return weak-password findings from the latest scan, without passwords."""
    tasks = (payload or {}).get("tasks")
    latest: Mapping[str, Any] | None = None
    scanning = False
    if isinstance(tasks, Mapping):
        ordered = sorted(
            (t for t in tasks.values() if isinstance(t, Mapping)),
            key=lambda t: _as_float(t.get("ts")) or 0,
        )
        scanning = any(t.get("state") in SCAN_STATES_BUSY for t in ordered)
        done = [t for t in ordered if t.get("state") == "complete"]
        latest = done[-1] if done else None
    findings: list[dict[str, Any]] = []
    for host in (latest or {}).get("results") or []:
        if not isinstance(host, Mapping):
            continue
        mac = str(host.get("host") or "")
        for item in host.get("result") or []:
            if not isinstance(item, Mapping):
                continue
            findings.append(
                {
                    "device": _name_for(mac, names),
                    "mac": mac,
                    "ip": str(item.get("ip") or ""),
                    "service": str(
                        item.get("serviceName") or item.get("protocol") or ""
                    ),
                    "port": str(item.get("port") or ""),
                    "username": str(item.get("username") or ""),
                }
            )
    last = _as_float((payload or {}).get("lastCompletedScanTs"))
    if latest is not None:
        last = max(last or 0, _as_float(latest.get("ets")) or 0) or last
    return {
        "scanning": scanning,
        "last_scan": last,
        "devices_scanned": len((latest or {}).get("results") or []),
        "findings": findings,
    }


def parse_port_forwards(
    payload: Mapping[str, Any] | None, names: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Return the box's port forwards as the app's Scan page lists them."""
    extension = (payload or {}).get("extension")
    config = extension.get("portforward") if isinstance(extension, Mapping) else None
    maps = config.get("maps") if isinstance(config, Mapping) else None
    forwards: list[dict[str, Any]] = []
    for item in maps or []:
        if not isinstance(item, Mapping):
            continue
        mac = str(item.get("toMac") or "")
        forwards.append(
            {
                "device": _name_for(mac, names) if mac else str(item.get("toIP") or ""),
                "protocol": str(item.get("protocol") or "tcp").upper(),
                "external_port": str(item.get("dport") or ""),
                "internal_port": str(item.get("toPort") or item.get("dport") or ""),
                "description": str(item.get("description") or ""),
                "enabled": item.get("enabled") is not False
                and item.get("state") is not False,
            }
        )
    return forwards
