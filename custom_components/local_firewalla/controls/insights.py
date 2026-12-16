"""Activity data for the panel: usage, flows, rule hits, events and health.

Everything here reads what the box already sends (the init payload, the
monthly usage item, a flow rollup or flow records), so it is pure and is
tested without a box. The shapes follow the box's own code:

- ``newLast24`` / ``last30`` / ``last12Months`` hold ``[[ts, value], ...]`` per
  metric plus ``total<Metric>`` sums (``totalIntra:lo`` for ``intra:lo``).
  The local metrics (``intra:lo``, ``conn:lo:intra``, ``ipB:lo:intra``) are
  already halved by the box, as each local flow is logged from both ends.
- ``get monthlyDataUsage`` returns daily ``download`` / ``upload`` series for
  the current data-plan cycle and its ``monthlyBeginTs`` / ``monthlyEndTs``.
- ``eventSummary`` is a list of buckets ``{ts, du, key, records}``. A record
  holds the fields named by the key's setting (``mac`` for DAP, ``state_key``
  for a port ...), ``cnt``, ``prev_state`` / ``end_state`` and, for the ping
  keys, ``aggr`` (``maxRtt.rtt`` in ms, ``maxLossrate.lossrate`` a fraction).
- ``recentBlockStatsAggr`` is a list of buckets ``{ts, du, blockStats}``; an
  entry of ``blockStats`` is ``{key, records, identities, ...}`` and a record
  carries its ``dests`` (``{dest, device, cnt, ...}``).
- ``dailyInboundBlockStats`` is a list of ``{ts, records: [{country, cnt}]}``
  per local day.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..models import FirewallaFlowRecord, FirewallaFlowRollup
from ..utils.flow import build_flow_record
from .catalog import BLOCK_TILES
from .model import _as_float

# How many detail lines one event keeps, and how many events are sent.
_EVENT_ITEMS = 50
_EVENTS = 200
# How many destinations and records the flow pages get.
_TOP_DESTINATIONS = 50
_RECORDS = 500

# The block summary keys the box ships with, as words for "Blocked N ... sites".
# The cloud can add keys; those are shown from the key itself.
_BLOCK_LABELS: dict[str, str] = {
    "porn": "porn",
    "gamble": "gambling",
    "violence": "violence",
    "drugs": "drug",
    "nrd": "newly registered",
    "lookalike_domain": "lookalike",
    "vpn": "VPN",
    "doh": "DNS over HTTPS",
    "private_relay": "Apple Private Relay",
}

# Event summary keys, as a title that takes the number of distinct items.
_EVENT_TITLES: dict[str, tuple[str, str, str]] = {
    # key: (title with {n}, icon, what one item is)
    "dap_state": (
        "Active Protect state changed on {n} device{s}",
        "mdi:shield-sync",
        "device",
    ),
    "ethernet_state": ("Ethernet link changed on {n} port{s}", "mdi:ethernet", "port"),
    "nic_speed": ("Port speed changed on {n} port{s}", "mdi:speedometer", "port"),
    "ap_ethernet_state": (
        "Access point link changed on {n} port{s}",
        "mdi:access-point-network",
        "port",
    ),
    "ap_ethernet_speed_change": (
        "Access point port speed changed on {n} port{s}",
        "mdi:access-point-network",
        "port",
    ),
    "switch_port_state": (
        "Switch port link changed on {n} port{s}",
        "mdi:switch",
        "port",
    ),
    "switch_port_speed_change": (
        "Switch port speed changed on {n} port{s}",
        "mdi:switch",
        "port",
    ),
}


# --- small readers -------------------------------------------------------------


def _num(value: Any) -> float | None:
    return _as_float(value)


def _int(value: Any) -> int:
    number = _as_float(value)
    return int(number) if number else 0


def _seconds(value: Any) -> float | None:
    """Return a timestamp in seconds; the box mixes seconds and milliseconds."""
    ts = _as_float(value)
    if not ts:
        return None
    return ts / 1000 if ts > 1e12 else ts


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _series(window: Mapping[str, Any], metric: str) -> list[list[float]]:
    """Return one metric's ``[[ts, value], ...]``, oldest first."""
    points: list[list[float]] = []
    for point in _list(window.get(metric)):
        if not isinstance(point, list | tuple) or len(point) < 2:
            continue
        ts, value = _seconds(point[0]), _num(point[1])
        if ts is not None:
            points.append([ts, value or 0.0])
    points.sort(key=lambda p: p[0])
    return points


def _total(window: Mapping[str, Any], metric: str) -> float | None:
    """Return the box's ``total<Metric>``, else the sum of the series."""
    key = f"total{metric[:1].upper()}{metric[1:]}"
    if key in window:
        return _num(window.get(key)) or 0.0
    series = _series(window, metric)
    return sum(v for _, v in series) if series else None


def _sum_series(*series: Sequence[list[float]]) -> list[list[float]]:
    """Add series point by point, by timestamp."""
    merged: dict[float, float] = {}
    for points in series:
        for ts, value in points:
            merged[ts] = merged.get(ts, 0.0) + value
    return [[ts, merged[ts]] for ts in sorted(merged)]


# Category names as the app shows them, from the block tiles ("av" is Video).
_CATEGORY_LABELS: dict[str, str] = {
    tile.rule_target: tile.label
    for tile in BLOCK_TILES
    if tile.rule_type == "category" and tile.rule_target
} | {"ad": "Ads", "intel": "Intel", "edu": "Education", "search": "Search"}


def category_label(key: str | None) -> str | None:
    """Return the app's name for a flow category key."""
    if not key:
        return None
    return _CATEGORY_LABELS.get(key) or _pretty(key)


def _pretty(key: str) -> str:
    text = re.sub(r"[_:]+", " ", key).strip()
    return text[:1].upper() + text[1:] if text else key


def _plural(n: int) -> str:
    return "" if n == 1 else "s"


# --- home cards ----------------------------------------------------------------


def build_flow_summary(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return the last 24 hours of flows, blocks and transfer for the box.

    ``total`` adds the allowed connections (``conn``) and the blocked ones
    (``ipB`` + ``dnsB``), which is how the app's "Flows in last 24hrs" and
    "Blocked" read together.
    """
    window = _mapping(_mapping(payload).get("newLast24"))
    conn = _total(window, "conn")
    ip_blocked = _total(window, "ipB")
    dns_blocked = _total(window, "dnsB")
    blocked = None
    if ip_blocked is not None or dns_blocked is not None:
        blocked = (ip_blocked or 0) + (dns_blocked or 0)
    total = None
    if conn is not None or blocked is not None:
        total = (conn or 0) + (blocked or 0)
    return {
        "total": total,
        "allowed": conn,
        "blocked": blocked,
        "blocked_ip": ip_blocked,
        "blocked_dns": dns_blocked,
        "upload": _total(window, "upload"),
        "download": _total(window, "download"),
        "series": {
            "upload": _series(window, "upload"),
            "download": _series(window, "download"),
            "conn": _series(window, "conn"),
            "blocked": _sum_series(_series(window, "ipB"), _series(window, "dnsB")),
        },
        "local": {
            "bytes": _total(window, "intra:lo"),
            "flows": _total(window, "conn:lo:intra"),
            "blocked": _total(window, "ipB:lo:intra"),
            "series": _series(window, "intra:lo"),
            "flow_series": _series(window, "conn:lo:intra"),
        },
    }


def build_usage_history(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return monthly (12) and daily (30) Internet use, upload plus download."""
    data = _mapping(payload)
    months = _mapping(data.get("last12Months"))
    days = _mapping(data.get("last30"))
    return {
        "months": _sum_series(_series(months, "download"), _series(months, "upload")),
        "days": _sum_series(_series(days, "download"), _series(days, "upload")),
    }


def build_cycle_usage(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return this data-plan cycle's use per day, from ``get monthlyDataUsage``."""
    data = _mapping(raw)
    download = _series(data, "download")
    upload = _series(data, "upload")
    total = None
    if "totalDownload" in data or "totalUpload" in data:
        total = (_num(data.get("totalDownload")) or 0) + (
            _num(data.get("totalUpload")) or 0
        )
    elif download or upload:
        total = sum(v for _, v in download) + sum(v for _, v in upload)
    return {
        "days": _sum_series(download, upload),
        "download": download,
        "upload": upload,
        "total": total,
        "cycle_start": _seconds(data.get("monthlyBeginTs")),
        "cycle_end": _seconds(data.get("monthlyEndTs")),
    }


def build_rule_hits(
    payload: Mapping[str, Any] | None, rules: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """Return the rule hit totals per action and since when they count."""
    by_action: dict[str, int] = {}
    total = 0
    for rule in rules:
        hits = _int(rule.get("hits"))
        total += hits
        action = str(rule.get("action") or "block")
        by_action[action] = by_action.get(action, 0) + hits
    rule_stats = _mapping(_mapping(_mapping(payload).get("extension")).get("ruleStats"))
    return {
        "total": total,
        "by_action": by_action,
        "since": _seconds(rule_stats.get("initTs")),
    }


# --- events --------------------------------------------------------------------


def _name(names: Mapping[str, str], device: Any) -> str:
    text = str(device or "")
    return names.get(text.lower()) or names.get(text) or text


def _state_events(
    payload: Mapping[str, Any], names: Mapping[str, str], wan_names: Mapping[str, str]
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for bucket in _list(payload.get("eventSummary")):
        if not isinstance(bucket, Mapping):
            continue
        key = str(bucket.get("key") or "")
        ts = _seconds(bucket.get("ts"))
        records = [r for r in _list(bucket.get("records")) if isinstance(r, Mapping)]
        if not key or ts is None or not records:
            continue
        short = key.split("::", 1)[-1]
        if short in ("ping_RTT", "ping_lossrate"):
            events.append(_ping_event(short, ts, bucket, records, wan_names))
            continue
        title, icon, _ = _EVENT_TITLES.get(
            short, (f"{_pretty(short)} on {{n}} item{{s}}", "mdi:information", "item")
        )
        items = []
        for record in sorted(records, key=lambda r: -_int(r.get("cnt"))):
            if short == "dap_state":
                label = _name(names, record.get("mac"))
            else:
                parts = [
                    str(record.get(field))
                    for field in (
                        "state_key",
                        "ap_mac",
                        "switch_mac",
                        "intf",
                        "port",
                    )
                    if record.get(field) not in (None, "")
                ]
                label = " · ".join(
                    _name(names, part) if ":" in part else part for part in parts
                )
            change = ""
            prev, end = record.get("prev_state"), record.get("end_state")
            if prev is not None or end is not None:
                change = f"{prev} → {end}"
            items.append(
                {
                    "label": label or "Unknown",
                    "sub": change,
                    "count": _int(record.get("cnt")),
                }
            )
        n = len(records)
        events.append(
            {
                "ts": ts,
                "duration": _num(bucket.get("du")),
                "key": key,
                "kind": "state",
                "icon": icon,
                "title": title.format(n=n, s=_plural(n)),
                "count": sum(_int(r.get("cnt")) for r in records),
                "items": items[:_EVENT_ITEMS],
            }
        )
    return events


def _ping_event(
    short: str,
    ts: float,
    bucket: Mapping[str, Any],
    records: list[Mapping[str, Any]],
    wan_names: Mapping[str, str],
) -> dict[str, Any]:
    latency = short == "ping_RTT"
    aggr_key, field = ("maxRtt", "rtt") if latency else ("maxLossrate", "lossrate")
    items: list[dict[str, Any]] = []
    worst: float | None = None
    for record in records:
        value = _num(_mapping(_mapping(record.get("aggr")).get(aggr_key)).get(field))
        if value is None:
            continue
        if not latency:
            value = round(value * 100, 2)
        worst = value if worst is None else max(worst, value)
        wan = str(record.get("wan_intf_uuid") or "")
        items.append(
            {
                "label": wan_names.get(wan) or wan or "WAN",
                "sub": str(record.get("target") or ""),
                "value": value,
                "count": _int(record.get("cnt")),
            }
        )
    items.sort(key=lambda i: -(i["value"] or 0))
    unit = "ms" if latency else "%"
    title = (
        f"Highest {'latency' if latency else 'packet loss'}: {worst:g} {unit}"
        if worst is not None
        else ("Latency checked" if latency else "Packet loss checked")
    )
    return {
        "ts": ts,
        "duration": _num(bucket.get("du")),
        "key": f"event::{short}",
        "kind": "health",
        "icon": "mdi:timer-outline" if latency else "mdi:wifi-strength-alert-outline",
        "title": title,
        "value": worst,
        "unit": unit,
        "count": sum(_int(r.get("cnt")) for r in records),
        "items": items[:_EVENT_ITEMS],
    }


def _block_title(short: str, n: int) -> str:
    if short == "default_c":
        return f"{n} site{_plural(n)} auto-blocked by Active Protect"
    if short == "country":
        return f"Blocked {n} site{_plural(n)} in blocked regions"
    label = _BLOCK_LABELS.get(short) or _pretty(short)
    return f"Blocked {n} {label} site{_plural(n)}"


def _block_events(
    payload: Mapping[str, Any], names: Mapping[str, str]
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for bucket in _list(payload.get("recentBlockStatsAggr")):
        if not isinstance(bucket, Mapping):
            continue
        ts = _seconds(bucket.get("ts"))
        if ts is None:
            continue
        for entry in _list(bucket.get("blockStats")):
            if not isinstance(entry, Mapping):
                continue
            key = str(entry.get("key") or "")
            short = key.split("::", 1)[-1]
            who = {
                str(i.get("id")): str(i.get("name") or i.get("id"))
                for i in _list(entry.get("identities"))
                if isinstance(i, Mapping)
            }
            per_dest: dict[str, dict[str, Any]] = {}
            hits = 0
            for record in _list(entry.get("records")):
                if not isinstance(record, Mapping):
                    continue
                hits += _int(record.get("cnt"))
                identity = str(record.get("identity") or "")
                for dest in _list(record.get("dests")):
                    if not isinstance(dest, Mapping) or not dest.get("dest"):
                        continue
                    name = str(dest["dest"])
                    row = per_dest.setdefault(
                        name,
                        {
                            "label": name,
                            "region": dest.get("bTarget")
                            if short == "country"
                            else None,
                            "count": 0,
                            "who": set(),
                        },
                    )
                    row["count"] += _int(dest.get("cnt"))
                    row["who"].add(
                        _name(names, dest.get("device"))
                        if dest.get("device")
                        else who.get(identity, identity)
                    )
            n = _int(entry.get("destCnt")) or len(per_dest)
            if not n and not hits:
                continue
            items = [
                {
                    "label": row["label"],
                    "sub": ", ".join(sorted(w for w in row["who"] if w)),
                    "region": row["region"],
                    "count": row["count"],
                }
                for row in sorted(per_dest.values(), key=lambda r: -r["count"])
            ]
            events.append(
                {
                    "ts": ts,
                    "duration": _num(bucket.get("du")),
                    "key": key,
                    "kind": "block",
                    "icon": "mdi:earth-off" if short == "country" else "mdi:cancel",
                    "title": _block_title(short, n),
                    "count": hits,
                    "who": sorted(set(who.values())),
                    "items": items[:_EVENT_ITEMS],
                }
            )
    return events


def _inbound_events(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for day in _list(payload.get("dailyInboundBlockStats")):
        if not isinstance(day, Mapping):
            continue
        ts = _seconds(day.get("ts"))
        records = [r for r in _list(day.get("records")) if isinstance(r, Mapping)]
        total = sum(_int(r.get("cnt")) for r in records)
        if ts is None or not total:
            continue
        regions = [r for r in records if r.get("country")]
        n = len(regions)
        events.append(
            {
                "ts": ts,
                "duration": 86400.0,
                "key": "inbound::country",
                "kind": "inbound",
                "icon": "mdi:shield-half-full",
                "title": f"Blocked connections from {n} region{_plural(n)}"
                if n
                else f"Blocked {total:,} incoming connections",
                "count": total,
                "items": [
                    {
                        "label": str(r.get("country") or "Unknown"),
                        "region": r.get("country") or None,
                        "count": _int(r.get("cnt")),
                    }
                    for r in sorted(records, key=lambda r: -_int(r.get("cnt")))
                ][:_EVENT_ITEMS],
            }
        )
    return events


def build_events(
    payload: Mapping[str, Any] | None,
    names: Mapping[str, str] | None = None,
    wan_names: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Return the box's event summaries, block summaries and inbound blocks.

    Newest first. A summary covers its whole bucket (a day), so ``ts`` is the
    bucket's start and the panel groups the list by day.
    """
    data = _mapping(payload)
    device_names = names or {}
    events = (
        _state_events(data, device_names, wan_names or {})
        + _block_events(data, device_names)
        + _inbound_events(data)
    )
    order = {"block": 0, "inbound": 1, "state": 2, "health": 3}
    events.sort(key=lambda e: (-e["ts"], order.get(e["kind"], 9), -e["count"]))
    return events[:_EVENTS]


def build_health(
    events: Sequence[Mapping[str, Any]], now: float, window: float = 86400
) -> dict[str, Any]:
    """Return the highest latency and packet loss of the last day's buckets."""
    latency: float | None = None
    loss: float | None = None
    for event in events:
        if event.get("kind") != "health" or event.get("value") is None:
            continue
        if (event.get("ts") or 0) + (event.get("duration") or window) < now - window:
            continue
        value = float(event["value"])
        if event.get("key") == "event::ping_RTT":
            latency = value if latency is None else max(latency, value)
        else:
            loss = value if loss is None else max(loss, value)
    return {"max_latency": latency, "max_loss": loss}


# --- flow pages ----------------------------------------------------------------


def shape_flow_record(
    record: FirewallaFlowRecord, names: Mapping[str, str]
) -> dict[str, Any]:
    """Return one flow or blocked record for the Network Flows history list."""
    return {
        "ts": record.timestamp,
        "dest": record.destination or record.destination_ip,
        "ip": record.destination_ip,
        "port": record.port,
        "protocol": record.protocol,
        "region": record.region,
        "category": record.category,
        "category_label": category_label(record.category),
        "app": record.app,
        "device": record.device_id,
        "device_name": _name(names, record.device_id) if record.device_id else None,
        "blocked": record.ltype == "audit",
        "block_type": record.block_type,
        "rule_id": record.blocked_by_rule_id,
        "upload": record.upload_bytes,
        "download": record.download_bytes,
        "count": record.event_count,
        "duration": record.duration_seconds,
    }


def shape_flow_records(
    raw_records: Iterable[Mapping[str, Any]], names: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Return records newest first, with the categories they carry."""
    shaped = [shape_flow_record(build_flow_record(raw), names) for raw in raw_records]
    shaped.sort(key=lambda r: -(r["ts"] or 0))
    return shaped[:_RECORDS]


def _row_count(row: Mapping[str, Any]) -> int:
    return _int(row.get("count"))


def top_destinations(
    rollup: FirewallaFlowRollup, family: str, names: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Return one byte family's destinations, merged by name, biggest first."""
    merged: dict[str, dict[str, Any]] = {}
    for row in rollup.families.get(family, ()):
        record = build_flow_record(row)
        dest = record.destination or record.destination_ip
        if not dest:
            continue
        entry = merged.setdefault(
            dest,
            {
                "dest": dest,
                "region": record.region,
                "category": record.category,
                "bytes": 0,
                "devices": set(),
            },
        )
        entry["bytes"] += _row_count(row)
        entry["region"] = entry["region"] or record.region
        entry["category"] = entry["category"] or record.category
        if record.device_id:
            entry["devices"].add(_name(names, record.device_id))
    rows = sorted(merged.values(), key=lambda e: -e["bytes"])[:_TOP_DESTINATIONS]
    return [
        {
            **row,
            "category_label": category_label(row["category"]),
            "devices": sorted(row["devices"]),
        }
        for row in rows
    ]


def local_devices(
    rollup: FirewallaFlowRollup, names: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Return each device's traffic inside the network, busiest first."""
    devices: list[dict[str, Any]] = []
    for device_id, counters in rollup.hosts.items():
        upload = _int(counters.get("upload:lo"))
        download = _int(counters.get("download:lo"))
        flows = _int(counters.get("conn:lo:in")) + _int(counters.get("conn:lo:out"))
        blocked = _int(counters.get("ipB:lo:in")) + _int(counters.get("ipB:lo:out"))
        if not (upload or download or flows or blocked):
            continue
        devices.append(
            {
                "device": device_id,
                "name": _name(names, device_id),
                "upload": upload,
                "download": download,
                "bytes": upload + download,
                "flows": flows,
                "blocked": blocked,
            }
        )
    devices.sort(key=lambda d: (-d["bytes"], -d["flows"], d["name"].casefold()))
    return devices


def flow_categories(records: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return the categories the records carry, most common first."""
    counts: dict[str, int] = {}
    for record in records:
        category = record.get("category")
        if category:
            counts[str(category)] = counts.get(str(category), 0) + 1
    return [
        {"key": key, "label": category_label(key), "count": count}
        for key, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]


def json_safe(value: Any) -> Any:
    """Round-trip through JSON so sets and tuples never reach the websocket."""
    return json.loads(json.dumps(value, default=list))


# --- network health ------------------------------------------------------------


def shape_speed_test(result: Any) -> dict[str, Any]:
    """Return one speed test result for the Internet Speed card."""
    return {
        "ts": result.tested_at_timestamp,
        "download": result.download_mbps,
        "upload": result.upload_mbps,
        "latency": result.latency_ms,
        "jitter": result.jitter_ms,
        "loss": result.packet_loss_percent,
        "wan": result.wan_uuid,
        "wan_name": result.wan_name,
        "isp": result.isp,
        "server": result.server_sponsor or result.server_host,
        "server_location": result.server_location,
        "manual": result.manual,
        "ok": result.success,
    }


def shape_quality_sample(sample: Any) -> dict[str, Any]:
    """Return one internet quality sample for the Internet Quality chart."""
    return {
        "ts": sample.timestamp,
        "wan": sample.wan_uuid,
        "wan_name": sample.wan_name,
        "target": sample.target,
        "latency": sample.ping_latency_ms,
        "max": sample.ping_latency_max_ms,
        "median": sample.ping_latency_median_ms,
        "min": sample.ping_latency_min_ms,
        "loss": sample.ping_packet_loss_percent,
    }


def shape_wan_event(event: Any) -> dict[str, Any]:
    """Return one WAN event (link state or a latency / loss fault)."""
    down = None
    if event.event_type == "state" and event.value is not None:
        ok = event.ok_value if event.ok_value is not None else 0
        down = event.value != ok
    return {
        "ts": event.timestamp,
        "family": event.family,
        "type": event.event_type,
        "wan": event.wan_uuid,
        "wan_name": event.wan_name,
        "down": down,
        "kind": event.measurement_kind,
        "value": event.measurement_value,
        "limit": event.threshold_value,
        "target": event.target,
    }


def outage_seconds(
    events: Sequence[Mapping[str, Any]], now: float, window: float = 86400
) -> float | None:
    """Return how long the Internet was down in the window, from WAN states.

    ``overall_wan_state`` covers every WAN together, so it is used when the box
    sent it; otherwise each WAN's ``wan_state`` is read and the longest wins.
    ``None`` means no state event was seen, so nothing is known.
    """
    start = now - window
    states = [e for e in events if e.get("down") is not None]
    overall = [e for e in states if e.get("family") == "overall_wan_state"]
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for event in overall or [e for e in states if e.get("family") == "wan_state"]:
        groups.setdefault(str(event.get("wan") or ""), []).append(event)
    if not groups:
        return None
    worst = 0.0
    for group in groups.values():
        down_since: float | None = None
        total = 0.0
        for event in sorted(group, key=lambda e: e.get("ts") or 0):
            ts = float(event.get("ts") or 0)
            if event["down"] and down_since is None:
                down_since = ts
            elif not event["down"] and down_since is not None:
                total += max(0.0, ts - max(down_since, start))
                down_since = None
        if down_since is not None:
            total += max(0.0, now - max(down_since, start))
        worst = max(worst, total)
    return worst
