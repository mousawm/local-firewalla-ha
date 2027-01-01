"""App-style rules: what the app's Rules page lists and its New Rule form.

A rule's schedule ("Active Time" in the app) is stored on the box as:

- Always: no schedule fields.
- Every Day / Every Week: `cronTime` ("M H * * *" or "M H * * 1,3,5", in
  the box's time zone) and `duration` in seconds. The box turns the rule on at
  the cron time and off `duration` seconds later.
- One-Time Only: `idleTs` (start, epoch seconds) and `expireTs` (end), with
  `autoDeleteWhenExpires` so the box removes it afterwards.

Fields set to "" are deleted by the box, which is how a schedule is cleared.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ..models import FirewallaFlowRecord
from ..utils.flow import build_flow_record
from .catalog import APP_RULE_TARGET_PREFIX, BLOCK_TILES, TargetKind
from .model import (
    ControlSnapshot,
    _as_float,
    _as_list,
    _rule_end,
    _truthy,
    rule_waits_for_start,
)

SCHEDULE_ALWAYS = "always"
SCHEDULE_DAILY = "daily"
SCHEDULE_WEEKLY = "weekly"
SCHEDULE_ONCE = "once"
SCHEDULE_MODES = (SCHEDULE_ALWAYS, SCHEDULE_DAILY, SCHEDULE_WEEKLY, SCHEDULE_ONCE)

# Cron weekday numbers, Sunday first, as the box reads them.
WEEKDAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
_WEEKDAY_LABELS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")

# What a rule matches. Keys are what services and the panel use; the values
# are the box's rule `type`.
RULE_TARGET_TYPES: dict[str, str] = {
    "domain": "dns",
    "ip": "ip",
    "network": "net",
    "country": "country",
    "category": "category",
    "app": "category",
    "internet": "mac",
}
RULE_ACTIONS = ("block", "allow", "disturb")
# Disturb slows traffic down instead of blocking it. The app's "Annoying" and
# "Super Annoying" are these levels; the box looks the limits up in its cloud
# config. "custom" sends `disturbMethod` (Mbps, % packets dropped, ms added).
DISTURB_LEVELS: dict[str, str] = {
    "moderate": "Annoying",
    "high": "Super Annoying",
    "custom": "Custom",
}
DISTURB_TARGET_PREFIX = "TLX-dt-"
# Disturb works on apps, domains, IPs and the Internet in the app.
DISTURB_MATCHES = ("app", "domain", "ip", "network", "internet")
RULE_DIRECTIONS = ("bidirection", "outbound", "inbound")

# Smart Queue rules (`action: qos`): the box gives the traffic its own queue
# with a priority (2 high, 4 medium, 6 low) and an optional speed cap in Mbps
# (`rateLimit`; the box reads anything above 10240 as no cap), per direction.
QOS_PRIORITIES: dict[str, int] = {"high": 2, "medium": 4, "low": 6}
QOS_DIRECTIONS = ("download", "upload")
QOS_MAX_MBPS = 10240
# Routes (`action: route`) send traffic out a WAN or a VPN client. `wanUUID` is
# the WAN's uuid or "VC:<VPN profile id>". A strict ("hard") route blocks the
# traffic while that exit is down; "soft" falls back to the normal route.
VPN_WAN_PREFIX = "VC:"
# What Smart Queue and Routes can match. App rules need the box's own app
# lists for these actions, which the app has not been seen writing.
QOS_MATCHES = ("domain", "ip", "network", "category", "internet")
ROUTE_MATCHES = ("domain", "ip", "network", "category", "internet")
ALL_ACTIONS = (*RULE_ACTIONS, "qos", "route")

_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_DOMAIN = re.compile(
    r"^(\*\.)?([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$", re.I
)
_CATEGORY_LABELS = {
    tile.rule_target: tile.label for tile in BLOCK_TILES if tile.rule_type == "category"
}


class RuleError(ValueError):
    """A rule or schedule the box would not accept."""


# --- schedules ---------------------------------------------------------------


@dataclass(slots=True)
class RuleSchedule:
    """One rule's active time, in the app's terms."""

    mode: str = SCHEDULE_ALWAYS
    start: str | None = None  # "HH:MM" for daily and weekly
    end: str | None = None
    days: list[int] = field(default_factory=list)  # cron weekdays, 0 = Sunday
    start_at: float | None = None  # epoch seconds for once
    end_at: float | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return the schedule for the panel and services."""
        return {
            "mode": self.mode,
            "start": self.start,
            "end": self.end,
            "days": [WEEKDAYS[d] for d in self.days],
            "start_at": self.start_at,
            "end_at": self.end_at,
            "label": describe_schedule(self),
        }


def _minutes(value: str) -> int:
    match = _TIME.match(value.strip())
    if not match:
        raise RuleError(f"'{value}' is not a time like 21:30")
    return int(match.group(1)) * 60 + int(match.group(2))


def _hhmm(total: int) -> str:
    total %= 24 * 60
    return f"{total // 60:02d}:{total % 60:02d}"


def _parse_days(values: Any) -> list[int]:
    days: set[int] = set()
    for value in _as_list(values) if not isinstance(values, list) else values:
        text = str(value).strip().lower()[:3]
        if text.isdigit():
            number = int(text) % 7
        elif text in WEEKDAYS:
            number = WEEKDAYS.index(text)
        else:
            raise RuleError(f"'{value}' is not a weekday")
        days.add(number)
    return sorted(days)


def parse_schedule(data: Mapping[str, Any] | None) -> RuleSchedule:
    """Return a checked schedule from service or panel input."""
    if not data:
        return RuleSchedule()
    mode = str(data.get("mode") or SCHEDULE_ALWAYS)
    if mode not in SCHEDULE_MODES:
        raise RuleError(f"Schedule mode must be one of {', '.join(SCHEDULE_MODES)}")
    if mode == SCHEDULE_ALWAYS:
        return RuleSchedule()
    if mode == SCHEDULE_ONCE:
        start_at = _as_float(data.get("start_at"))
        end_at = _as_float(data.get("end_at"))
        if start_at is None or end_at is None:
            raise RuleError("A one-time schedule needs a start and an end")
        if end_at <= start_at:
            raise RuleError("The end must be after the start")
        if end_at <= time.time():
            raise RuleError("That time has already passed")
        return RuleSchedule(mode=mode, start_at=start_at, end_at=end_at)
    start = data.get("start")
    end = data.get("end")
    if not start or not end:
        raise RuleError("Pick a start and an end time")
    if _minutes(str(start)) == _minutes(str(end)):
        raise RuleError("The start and end times are the same")
    days: list[int] = []
    if mode == SCHEDULE_WEEKLY:
        days = _parse_days(data.get("days"))
        if not days:
            raise RuleError("Pick at least one day")
        if len(days) == 7:
            mode, days = SCHEDULE_DAILY, []
    return RuleSchedule(
        mode=mode,
        start=_hhmm(_minutes(str(start))),
        end=_hhmm(_minutes(str(end))),
        days=days,
    )


def schedule_fields(schedule: RuleSchedule) -> dict[str, Any]:
    """Return the rule fields for a schedule; "" clears a field on the box."""
    fields: dict[str, Any] = {
        "cronTime": "",
        "duration": "",
        "idleTs": "",
        "expireTs": "",
    }
    if schedule.mode in (SCHEDULE_DAILY, SCHEDULE_WEEKLY):
        start = _minutes(schedule.start or "")
        end = _minutes(schedule.end or "")
        days = ",".join(str(d) for d in schedule.days) if schedule.days else "*"
        fields["cronTime"] = f"{start % 60} {start // 60} * * {days}"
        fields["duration"] = str(((end - start) % (24 * 60)) * 60)
    elif schedule.mode == SCHEDULE_ONCE:
        fields["expireTs"] = str(int(schedule.end_at or 0))
        fields["autoDeleteWhenExpires"] = "1"
        if (schedule.start_at or 0) > time.time() + 30:
            # A future start: the rule waits, paused, until `idleTs`, and the
            # box turns it on then.
            fields["idleTs"] = str(int(schedule.start_at or 0))
            fields["disabled"] = "1"
    return fields


def read_schedule(rule: Mapping[str, Any]) -> RuleSchedule:
    """Return the schedule a rule carries (unknown cron forms read as Always)."""
    cron = str(rule.get("cronTime") or "").split()
    duration = _as_float(rule.get("duration"))
    if len(cron) == 5 and duration and cron[0].isdigit() and cron[1].isdigit():
        start = int(cron[1]) * 60 + int(cron[0])
        end = start + int(duration // 60)
        days: list[int] = []
        if cron[4] != "*":
            try:
                days = _parse_days(cron[4].split(","))
            except RuleError:
                days = []
        mode = SCHEDULE_WEEKLY if days and len(days) < 7 else SCHEDULE_DAILY
        return RuleSchedule(
            mode=mode,
            start=_hhmm(start),
            end=_hhmm(end),
            days=days if mode == SCHEDULE_WEEKLY else [],
        )
    expire_ts = _as_float(rule.get("expireTs"))
    if expire_ts:
        start_at = _as_float(rule.get("idleTs")) or _as_float(rule.get("timestamp"))
        return RuleSchedule(mode=SCHEDULE_ONCE, start_at=start_at, end_at=expire_ts)
    return RuleSchedule()


def describe_schedule(schedule: RuleSchedule) -> str:
    """Return the schedule the way the app words it."""
    if schedule.mode == SCHEDULE_DAILY:
        return f"Every day {schedule.start}-{schedule.end}"
    if schedule.mode == SCHEDULE_WEEKLY:
        names = ", ".join(_WEEKDAY_LABELS[d] for d in schedule.days)
        return f"{names} {schedule.start}-{schedule.end}"
    if schedule.mode == SCHEDULE_ONCE:
        return "One time"
    return "Always"


# --- the rules list ------------------------------------------------------------


@dataclass(slots=True)
class RuleEntry:
    """One rule as the app's Rules page shows it."""

    rule_id: str
    action: str
    target_type: str
    target: str
    target_label: str
    scope_key: str | None  # a control target's unique_key, None = all devices
    scope_label: str
    direction: str
    schedule: RuleSchedule
    paused: bool
    ends_at: float | None
    notes: str
    hits: int
    last_hit: float | None
    editable: bool
    name: str = ""
    disturb_level: str | None = None
    disturb_method: dict[str, Any] | None = None
    qos: dict[str, Any] | None = None
    route: dict[str, Any] | None = None
    resolver: str | None = None  # the answer of a Custom DNS Rule
    # What the rule last matched (from the box's `lastHitFlow`): the site or
    # address, and the device id (a MAC, or a VPN peer / interface id).
    last_hit_target: str | None = None
    last_hit_device: str | None = None
    # Every control target the rule names; `scope_key` is the first.
    scope_keys: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """Return the rule for the panel and services."""
        return {
            "id": self.rule_id,
            "action": self.action,
            "target_type": self.target_type,
            "target": self.target,
            "target_label": self.target_label,
            "scope": self.scope_key,
            "scopes": list(self.scope_keys),
            "scope_label": self.scope_label,
            "direction": self.direction,
            "schedule": self.schedule.as_dict(),
            "paused": self.paused,
            "ends_at": self.ends_at,
            "notes": self.notes,
            "hits": self.hits,
            "last_hit": self.last_hit,
            "editable": self.editable,
            "name": self.name,
            "disturb_level": self.disturb_level,
            "disturb_method": self.disturb_method,
            "qos": self.qos,
            "route": self.route,
            "resolver": self.resolver,
            "last_hit_target": self.last_hit_target,
            "last_hit_device": self.last_hit_device,
        }


def _target_of(
    rule: Mapping[str, Any], apps: Mapping[str, str]
) -> tuple[str, str, str]:
    """Return (target type, target, label) in the app's terms."""
    rule_type = str(rule.get("type") or "")
    target = str(rule.get("target") or "")
    for prefix in (APP_RULE_TARGET_PREFIX, DISTURB_TARGET_PREFIX):
        if rule_type == "category" and target.startswith(prefix):
            app = str(rule.get("app_name") or "") or target[len(prefix) :]
            return "app", app, apps.get(app, app.replace("_", " ").title())
    if rule_type == "category":
        return "category", target, _CATEGORY_LABELS.get(target, target.title())
    if rule_type == "mac":
        return "internet", target, "Internet"
    for key, box_type in RULE_TARGET_TYPES.items():
        if box_type == rule_type and key not in ("app", "internet"):
            label = target.upper() if key == "country" else target
            return key, target, label
    return rule_type or "other", target, target or rule_type


def _scope_index(snapshot: ControlSnapshot) -> dict[str, tuple[str, str]]:
    """Map rule refs (`tag:5`, `userTag:7`, `intf:<uuid>`, a MAC) to targets."""
    index: dict[str, tuple[str, str]] = {}
    for target in snapshot.targets.values():
        entry = (target.unique_key, target.name)
        if target.kind is TargetKind.DEVICE and target.mac:
            index[target.mac.lower()] = entry
        for ref in target.rule_tags:
            index.setdefault(ref, entry)
    return index


def read_qos(rule: Mapping[str, Any]) -> dict[str, Any]:
    """Return a Smart Queue rule's settings in the app's terms."""
    number = _as_float(rule.get("priority")) or QOS_PRIORITIES["medium"]
    priority = min(QOS_PRIORITIES, key=lambda k: abs(QOS_PRIORITIES[k] - number))
    rate = _as_float(rule.get("rateLimit"))
    return {
        "direction": str(rule.get("trafficDirection") or "download"),
        "priority": priority,
        "rate_limit": int(rate) if rate and 0 < rate <= QOS_MAX_MBPS else None,
    }


def read_route(rule: Mapping[str, Any], exits: Mapping[str, str]) -> dict[str, Any]:
    """Return a route's exit (WAN or VPN) and whether it is strict."""
    via = str(rule.get("wanUUID") or "")
    return {
        "via": via,
        "via_label": exits.get(via, via.removeprefix(VPN_WAN_PREFIX) or "Unknown"),
        "strict": str(rule.get("routeType") or "hard") == "hard",
    }


def _last_hit_flow(rule: Mapping[str, Any]) -> FirewallaFlowRecord:
    """Return the flow a rule last matched; empty when the box kept none.

    Init sends it as an object; a rule read straight from the box's store keeps
    it as JSON text, so both are read.
    """
    raw = rule.get("lastHitFlow")
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    if not isinstance(raw, Mapping):
        return FirewallaFlowRecord()
    return build_flow_record(raw)


def build_rule_entries(
    payload: Mapping[str, Any] | None,
    snapshot: ControlSnapshot,
    now: float | None = None,
    exits: Mapping[str, str] | None = None,
) -> list[RuleEntry]:
    """Return every user-visible rule, newest first."""
    if not payload:
        return []
    now = time.time() if now is None else now
    raw_rules = payload.get("policyRules")
    if not isinstance(raw_rules, list):
        return []
    scopes = _scope_index(snapshot)
    entries: list[RuleEntry] = []
    for rule in raw_rules:
        if not isinstance(rule, Mapping) or not rule.get("pid"):
            continue
        # Rules the box manages for a feature (bypass prevention...) are not
        # on the app's Rules page.
        if str(rule.get("purpose") or "") in ("dap", "family", "bypass_prevention"):
            continue
        action = str(rule.get("action") or "block")
        target_type, target, label = _target_of(rule, snapshot.apps)
        refs = [s.lower() for s in _as_list(rule.get("scope"))] + _as_list(
            rule.get("tag")
        )
        if target_type == "internet" and target.lower() in scopes:
            refs.insert(0, target.lower())
        # By key, so a user named in both of its forms is listed once.
        named = dict(scopes[ref] for ref in refs if ref in scopes)
        labels = list(named.values())
        if _as_list(rule.get("guids")):
            labels.append("VPN Clients")
        scope_label = ", ".join(labels) or (refs[0] if refs else "All Devices")
        end = _rule_end(rule)
        method = rule.get("disturbMethod")
        if isinstance(method, str) and method.strip():
            try:
                method = json.loads(method)
            except ValueError:
                method = None
        hits = _as_float(rule.get("hitCount"))
        hit_flow = _last_hit_flow(rule)
        last_hit = _as_float(rule.get("lastHitTs")) or hit_flow.timestamp
        if last_hit and last_hit > 1e12:
            last_hit /= 1000
        entries.append(
            RuleEntry(
                rule_id=str(rule["pid"]),
                action=action,
                target_type=target_type,
                target=target,
                target_label=label,
                scope_key=next(iter(named), None),
                scope_keys=list(named),
                scope_label=scope_label,
                direction=str(rule.get("direction") or "bidirection"),
                schedule=read_schedule(rule),
                # A one-time rule waiting for its start is not "paused".
                paused=_truthy(rule.get("disabled"))
                and not rule_waits_for_start(rule, now),
                ends_at=end,
                notes=str(rule.get("notes") or ""),
                hits=int(hits or 0),
                last_hit=last_hit,
                editable=action in ALL_ACTIONS
                and target_type in RULE_TARGET_TYPES
                and not rule.get("appTimeUsage"),
                name=str(rule.get("_name") or ""),
                disturb_level=(
                    str(rule.get("disturbLevel") or "moderate")
                    if action == "disturb"
                    else None
                ),
                disturb_method=dict(method)
                if isinstance(method, Mapping) and method
                else None,
                qos=read_qos(rule) if action == "qos" else None,
                route=read_route(rule, exits or {}) if action == "route" else None,
                resolver=str(rule.get("resolver") or "") or None
                if action == "address"
                else None,
                last_hit_target=hit_flow.destination,
                last_hit_device=hit_flow.device_id,
            )
        )
    entries.sort(
        key=lambda e: _as_float(e.rule_id) or 0,
        reverse=True,
    )
    return entries


# --- new rules -------------------------------------------------------------------


def build_rule_payload(
    *,
    action: str,
    target_type: str,
    value: str,
    scope_kind: TargetKind,
    scope_mac: str | None,
    scope_tags: list[str],
    direction: str | None = None,
    schedule: RuleSchedule | None = None,
    minutes: int | None = None,
    notes: str | None = None,
    name: str | None = None,
    disturb_level: str | None = None,
    disturb_method: Mapping[str, Any] | None = None,
    qos: Mapping[str, Any] | None = None,
    route: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the rule the app's New Rule form would create."""
    if action not in ALL_ACTIONS:
        raise RuleError(f"Action must be one of {', '.join(ALL_ACTIONS)}")
    if action == "disturb" and target_type not in DISTURB_MATCHES:
        raise RuleError(f"Disturb works on {', '.join(DISTURB_MATCHES)}")
    if action == "qos" and target_type not in QOS_MATCHES:
        raise RuleError(f"Smart Queue works on {', '.join(QOS_MATCHES)}")
    if action == "route" and target_type not in ROUTE_MATCHES:
        raise RuleError(f"Routes work on {', '.join(ROUTE_MATCHES)}")
    if target_type not in RULE_TARGET_TYPES:
        raise RuleError(
            f"Match must be one of {', '.join(RULE_TARGET_TYPES)}, not {target_type}"
        )
    value = value.strip()
    if target_type == "domain":
        value = value.lower().removeprefix("http://").removeprefix("https://")
        value = value.split("/")[0]
        if not _DOMAIN.match(value):
            raise RuleError(f"'{value}' is not a domain like example.com")
    elif target_type == "country":
        value = value.upper()
        if not re.fullmatch(r"[A-Z]{2}", value):
            raise RuleError("Use a two-letter country code like US")
    elif target_type in ("ip", "network"):
        if not re.fullmatch(r"[0-9a-fA-F:.]+(/\d{1,3})?", value):
            raise RuleError(f"'{value}' is not an IP address or network")
        if target_type == "ip" and "/" in value:
            target_type = "network"
    elif target_type in ("category", "app"):
        value = value.lower()
        if not re.fullmatch(r"[a-z0-9_.-]+", value):
            raise RuleError(f"'{value}' is not a category or app id")
    elif target_type == "internet":
        if scope_kind is TargetKind.BOX:
            raise RuleError("An Internet rule needs a device, group, user or network")
        value = ""
    elif not value:
        raise RuleError("Say what the rule matches")

    payload: dict[str, Any] = {
        "action": action,
        "type": RULE_TARGET_TYPES[target_type],
        "target": value,
        "direction": direction
        or ("outbound" if target_type in ("app", "domain") else "bidirection"),
        "scope": [],
        "updatedTime": time.time(),
    }
    if payload["direction"] not in RULE_DIRECTIONS:
        raise RuleError(f"Direction must be one of {', '.join(RULE_DIRECTIONS)}")
    if target_type == "app":
        prefix = (
            DISTURB_TARGET_PREFIX if action == "disturb" else APP_RULE_TARGET_PREFIX
        )
        payload["target"] = f"{prefix}{value}"
        payload["app_name"] = value
    if action == "disturb":
        payload.update(disturb_fields(disturb_level, disturb_method))
    elif action == "qos":
        payload.update(qos_fields(qos))
        payload["direction"] = direction or "bidirection"
    elif action == "route":
        payload.update(route_fields(route))
        payload["direction"] = direction or "outbound"
    if target_type == "domain":
        payload["dnsmasq_only"] = False

    if scope_kind is TargetKind.DEVICE:
        if target_type == "internet":
            payload["target"] = scope_mac
        else:
            payload["scope"] = [scope_mac]
    elif scope_kind is not TargetKind.BOX:
        if target_type == "internet":
            payload["target"] = "TAG"
        payload["tag"] = list(scope_tags[:1])

    schedule = schedule or RuleSchedule()
    if schedule.mode != SCHEDULE_ALWAYS:
        if minutes:
            raise RuleError("Use either a schedule or a timer, not both")
        payload.update({k: v for k, v in schedule_fields(schedule).items() if v != ""})
    elif minutes:
        payload["expire"] = str(int(minutes) * 60)
        payload["autoDeleteWhenExpires"] = "1"
    if notes:
        payload["notes"] = notes.strip()
    if name and name.strip():
        payload["_name"] = name.strip()
    return payload


def qos_fields(qos: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return the Smart Queue fields of a qos rule."""
    qos = qos or {}
    direction = str(qos.get("direction") or "download")
    if direction not in QOS_DIRECTIONS:
        raise RuleError(f"Direction must be one of {', '.join(QOS_DIRECTIONS)}")
    priority = str(qos.get("priority") or "medium")
    if priority not in QOS_PRIORITIES:
        raise RuleError(f"Priority must be one of {', '.join(QOS_PRIORITIES)}")
    fields: dict[str, Any] = {
        "trafficDirection": direction,
        "priority": QOS_PRIORITIES[priority],
    }
    rate = qos.get("rate_limit")
    if rate not in (None, "", 0):
        try:
            mbps = int(rate)
        except (TypeError, ValueError) as err:
            raise RuleError("The speed limit is a whole number of Mbps") from err
        if not 1 <= mbps <= QOS_MAX_MBPS:
            raise RuleError(f"The speed limit is 1-{QOS_MAX_MBPS} Mbps")
        fields["rateLimit"] = mbps
    elif "rate_limit" in qos:
        fields["rateLimit"] = ""
    return fields


def route_fields(route: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return the fields of a route rule."""
    route = route or {}
    via = str(route.get("via") or "").strip()
    if not via:
        raise RuleError("Pick the WAN or VPN the traffic goes out")
    strict = route.get("strict")
    return {
        "wanUUID": via,
        "routeType": "soft" if strict is False else "hard",
    }


def disturb_fields(
    level: str | None, method: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Return `disturbLevel` / `disturbMethod` for a Disturb rule."""
    level = level or "moderate"
    if level not in DISTURB_LEVELS:
        raise RuleError(f"Disturb level must be one of {', '.join(DISTURB_LEVELS)}")
    if level != "custom":
        return {"disturbLevel": level, "disturbMethod": {}}
    method = method or {}
    try:
        rate = int(method.get("rateLimit", 0))
        drop = int(method.get("dropPacketRate", 0))
        latency = int(method.get("increaseLatency", 0))
    except (TypeError, ValueError) as err:
        raise RuleError("Custom Disturb needs whole numbers") from err
    if rate > QOS_MAX_MBPS:
        raise RuleError(f"The speed limit is at most {QOS_MAX_MBPS} Mbps")
    if not 0 <= drop <= 100 or rate < 0 or latency < 0:
        raise RuleError("Packet loss is 0-100 %; speed and delay cannot be negative")
    if not (rate or drop or latency):
        raise RuleError("Set a speed limit, packet loss or delay")
    fields: dict[str, Any] = {}
    if rate:
        fields["rateLimit"] = rate
    if drop:
        fields["dropPacketRate"] = drop
    if latency:
        fields["increaseLatency"] = latency
    return {"disturbLevel": "custom", "disturbMethod": fields}
