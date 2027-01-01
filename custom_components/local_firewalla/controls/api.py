"""Websocket commands, services and the sidebar panel for the controls.

The panel is a single JavaScript module served from this package. It talks to
Home Assistant only through the websocket commands below, so it needs no token
and follows Home Assistant's own admin check.
"""

from __future__ import annotations

import time
from datetime import datetime
from datetime import time as dt_time
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import panel_custom, websocket_api
from homeassistant.components.http import (  # type: ignore[attr-defined]
    StaticPathConfig,
)
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from ..const import DOMAIN, LOGGER
from .catalog import (
    BLOCK_TILES,
    BLOCK_TILES_BY_KEY,
    POLICY_TOGGLES,
    POLICY_TOGGLES_BY_KEY,
    TIME_LIMIT_INTERNET,
    TIME_LIMIT_MAX_MINUTES,
    TIME_LIMIT_PRESETS,
    TIMER_PRESETS,
    TargetKind,
)
from .insights import (
    build_events,
    build_flow_summary,
    build_health,
    build_rule_hits,
    build_usage_history,
    flow_categories,
    json_safe,
    local_devices,
    outage_seconds,
    shape_flow_records,
    shape_quality_sample,
    shape_speed_test,
    shape_wan_event,
    top_destinations,
)
from .manager import FirewallaControlManager
from .model import ControlTarget
from .rules import (
    ALL_ACTIONS,
    DISTURB_LEVELS,
    QOS_DIRECTIONS,
    QOS_MAX_MBPS,
    QOS_PRIORITIES,
    RULE_ACTIONS,
    RULE_DIRECTIONS,
    RULE_TARGET_TYPES,
    SCHEDULE_MODES,
    WEEKDAYS,
    RuleError,
    RuleSchedule,
    parse_schedule,
)
from .vpn import target_vpn

PANEL_URL_PATH = "local-firewalla"
PANEL_ELEMENT = "local-firewalla-panel"
PANEL_STATIC_URL = "/local_firewalla_static"
PANEL_TITLE = "Firewalla"
PANEL_ICON = "mdi:wall-fire"
_PANEL_VERSION = "3.10.1"
_DATA_SETUP_DONE = f"{DOMAIN}_controls_setup_done"

SERVICE_BLOCK = "block"
SERVICE_UNBLOCK = "unblock"
SERVICE_SET_TOGGLE = "set_toggle"
SERVICE_LIST_TARGETS = "list_control_targets"
SERVICE_SET_TIME_LIMIT = "set_time_limit"
SERVICE_ADD_EXTRA_TIME = "add_extra_time"
SERVICE_ADD_RULE = "add_rule"
SERVICE_SET_RULE_SCHEDULE = "set_rule_schedule"
SERVICE_LIST_RULES = "list_rules"
SERVICE_UPDATE_RULE = "update_rule"
SERVICE_SET_ADBLOCK_MODE = "set_adblock_mode"
SERVICE_SET_VPN_CLIENT = "set_vpn_client"
SERVICE_SET_TARGET_VPN = "set_target_vpn"
SERVICE_LIST_VPN = "list_vpn"
SERVICE_SCAN = "scan"
SERVICE_GET_SCAN_RESULTS = "get_scan_results"
SERVICE_ADD_DNS_OVERRIDE = "add_dns_override"
SERVICE_DAP_RESTART_LEARNING = "dap_restart_learning"
SCAN_KINDS = ("open_ports", "vulnerabilities", "stop")
SERVICE_CREATE_USER = "create_user"
SERVICE_RENAME_USER = "rename_user"
SERVICE_DELETE_USER = "delete_user"
SERVICE_SET_USER_DEVICES = "set_user_devices"
SERVICE_SET_QUARANTINE_GROUP = "set_quarantine_group"
SERVICE_SET_DATA_PLAN = "set_data_plan"


# --- lookup ----------------------------------------------------------------


def _managers(hass: HomeAssistant) -> dict[str, tuple[Any, FirewallaControlManager]]:
    found: dict[str, tuple[Any, FirewallaControlManager]] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        runtime = getattr(entry, "runtime_data", None)
        manager = getattr(runtime, "control_manager", None)
        if manager is not None:
            found[entry.entry_id] = (entry, manager)
    return found


def _manager_for(hass: HomeAssistant, entry_id: str | None) -> FirewallaControlManager:
    managers = _managers(hass)
    if entry_id:
        if entry_id not in managers:
            raise HomeAssistantError(f"No loaded Firewalla box with id {entry_id}")
        return managers[entry_id][1]
    if len(managers) == 1:
        return next(iter(managers.values()))[1]
    if not managers:
        raise HomeAssistantError("No Firewalla box is loaded")
    raise HomeAssistantError("Several Firewalla boxes are loaded; pass entry_id")


def resolve_target(
    hass: HomeAssistant, query: str, entry_id: str | None = None
) -> tuple[FirewallaControlManager, ControlTarget]:
    """Find a target by key, MAC, IP, `kind:id` or name (case-insensitive)."""
    wanted = query.strip().lower()
    candidates = (
        [(entry_id, _manager_for(hass, entry_id))]
        if entry_id
        else [(eid, pair[1]) for eid, pair in _managers(hass).items()]
    )
    matches: list[tuple[FirewallaControlManager, ControlTarget]] = []
    for _eid, manager in candidates:
        for target in manager.snapshot.targets.values():
            keys = {
                target.unique_key.lower(),
                f"{target.kind.value}:{target.target_id}".lower(),
                target.target_id.lower(),
                (target.ip or "").lower(),
            }
            if wanted in keys:
                return manager, target
            if target.name.lower() == wanted:
                matches.append((manager, target))
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ServiceValidationError(
            f"'{query}' matches several targets; use kind:id, e.g. group:5 or a MAC"
        )
    raise ServiceValidationError(
        f"No Firewalla device, group, user or network '{query}'"
    )


def _normalize_block(block: str, manager: FirewallaControlManager) -> str:
    block = block.strip()
    lowered = block.lower()
    if lowered in BLOCK_TILES_BY_KEY:
        return lowered
    for tile in BLOCK_TILES:
        if tile.label.lower() == lowered or tile.rule_target == lowered:
            return tile.key
    app_id = lowered[4:] if lowered.startswith("app:") else lowered
    for known_id, label in manager.snapshot.apps.items():
        if app_id in (known_id.lower(), label.lower()):
            return f"app:{known_id}"
    if lowered.startswith("app:"):
        return f"app:{app_id}"
    raise ServiceValidationError(
        f"Unknown block '{block}'. Use a tile ({', '.join(BLOCK_TILES_BY_KEY)}) "
        "or an app id such as youtube"
    )


def _normalize_limit(limit: str, manager: FirewallaControlManager) -> str:
    lowered = limit.strip().lower()
    if lowered in (TIME_LIMIT_INTERNET, "internet access", "all"):
        return TIME_LIMIT_INTERNET
    app_id = lowered[4:] if lowered.startswith("app:") else lowered
    for known_id, label in manager.snapshot.apps.items():
        if app_id in (known_id.lower(), label.lower()):
            return known_id
    if app_id:
        return app_id
    raise ServiceValidationError("Name a limit: internet or an app id")


def _until_ts(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.timestamp()
    return cv.datetime(value).timestamp()


def _schedule_from_call(data: dict[str, Any]) -> RuleSchedule | None:
    """Return the schedule in service data, None when none was given."""
    mode = data.get("schedule")
    if mode is None:
        return None
    start = data.get("start")
    end = data.get("end")
    if isinstance(start, dt_time):
        start = start.strftime("%H:%M")
    if isinstance(end, dt_time):
        end = end.strftime("%H:%M")
    try:
        return parse_schedule(
            {
                "mode": mode,
                "start": start,
                "end": end,
                "days": data.get("days") or [],
                "start_at": _until_ts(data.get("start_at")),
                "end_at": _until_ts(data.get("end_at")),
            }
        )
    except RuleError as err:
        raise ServiceValidationError(str(err)) from err


def _disturb_method(data: dict[str, Any]) -> dict[str, Any] | None:
    method = {
        key: data[field]
        for field, key in (
            ("rate_limit", "rateLimit"),
            ("packet_loss", "dropPacketRate"),
            ("delay", "increaseLatency"),
        )
        if data.get(field) is not None
    }
    return method or None


def _qos_from_call(data: dict[str, Any]) -> dict[str, Any] | None:
    qos = {
        key: data[field]
        for field, key in (
            ("traffic_direction", "direction"),
            ("priority", "priority"),
            ("rate_limit", "rate_limit"),
        )
        if data.get(field) is not None
    }
    return qos or None


def _route_from_call(data: dict[str, Any]) -> dict[str, Any] | None:
    route = {key: data[key] for key in ("via", "strict") if data.get(key) is not None}
    return route or None


_QOS_ROUTE_SCHEMA = {
    vol.Optional("priority"): vol.In(tuple(QOS_PRIORITIES)),
    vol.Optional("traffic_direction"): vol.In(QOS_DIRECTIONS),
    vol.Optional("via"): cv.string,
    vol.Optional("strict"): cv.boolean,
}


_DISTURB_SCHEMA = {
    vol.Optional("disturb_level"): vol.In(tuple(DISTURB_LEVELS)),
    vol.Optional("rate_limit"): vol.All(
        vol.Coerce(int), vol.Range(min=0, max=QOS_MAX_MBPS)
    ),
    vol.Optional("packet_loss"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
    vol.Optional("delay"): vol.All(vol.Coerce(int), vol.Range(min=0)),
}


_SCHEDULE_SCHEMA = {
    vol.Optional("schedule"): vol.In(SCHEDULE_MODES),
    vol.Optional("start"): cv.time,
    vol.Optional("end"): cv.time,
    vol.Optional("days"): vol.All(cv.ensure_list, [vol.In(WEEKDAYS)]),
    vol.Optional("start_at"): cv.datetime,
    vol.Optional("end_at"): cv.datetime,
}


# --- services ----------------------------------------------------------------


_TARGET_SCHEMA = {
    vol.Required("target"): cv.string,
    vol.Optional("entry_id"): cv.string,
}


async def _handle_block(call: ServiceCall) -> None:
    manager, target = resolve_target(
        call.hass, call.data["target"], call.data.get("entry_id")
    )
    block = _normalize_block(call.data["block"], manager)
    minutes = call.data.get("minutes")
    until = _until_ts(call.data.get("until"))
    schedule = _schedule_from_call(call.data)
    if schedule is not None and (minutes or until):
        raise ServiceValidationError("Use either a schedule or a timer, not both")
    await manager.async_block(
        target.unique_key,
        block,
        minutes=minutes,
        until=until,
        use_timer_choice=minutes is None
        and until is None
        and schedule is None
        and not call.data.get("always", False),
        schedule=schedule,
    )


async def _handle_unblock(call: ServiceCall) -> None:
    manager, target = resolve_target(
        call.hass, call.data["target"], call.data.get("entry_id")
    )
    block = _normalize_block(call.data["block"], manager)
    await manager.async_unblock(target.unique_key, block)


async def _handle_set_toggle(call: ServiceCall) -> None:
    manager, target = resolve_target(
        call.hass, call.data["target"], call.data.get("entry_id")
    )
    toggle = call.data["toggle"]
    if toggle not in POLICY_TOGGLES_BY_KEY:
        raise ServiceValidationError(
            f"Unknown toggle '{toggle}'. Use one of {', '.join(POLICY_TOGGLES_BY_KEY)}"
        )
    await manager.async_set_toggle(
        target.unique_key, toggle, call.data["on"], minutes=call.data.get("minutes")
    )


async def _handle_set_time_limit(call: ServiceCall) -> None:
    manager, target = resolve_target(
        call.hass, call.data["target"], call.data.get("entry_id")
    )
    minutes = call.data.get("minutes")
    paused = call.data.get("paused")
    if minutes is None and paused is None:
        raise ServiceValidationError("Give minutes, paused, or both")
    await manager.async_set_time_limit(
        target.unique_key,
        _normalize_limit(call.data["limit"], manager),
        minutes,
        paused=paused,
    )


async def _handle_add_extra_time(call: ServiceCall) -> None:
    manager, target = resolve_target(
        call.hass, call.data["target"], call.data.get("entry_id")
    )
    await manager.async_add_extra_time(
        target.unique_key,
        _normalize_limit(call.data["limit"], manager),
        call.data["minutes"],
    )


async def _handle_add_rule(call: ServiceCall) -> dict[str, Any]:
    if call.data.get("target"):
        manager, target = resolve_target(
            call.hass, call.data["target"], call.data.get("entry_id")
        )
        scope: str | None = target.unique_key
    else:
        manager, scope = _manager_for(call.hass, call.data.get("entry_id")), None
    rule_id = await manager.async_add_rule(
        action=call.data["action"],
        match=call.data["match"],
        value=call.data.get("value", ""),
        scope=scope,
        direction=call.data.get("direction"),
        schedule=_schedule_from_call(call.data),
        minutes=call.data.get("minutes"),
        notes=call.data.get("notes"),
        name=call.data.get("name"),
        disturb_level=call.data.get("disturb_level"),
        disturb_method=_disturb_method(call.data),
        qos=_qos_from_call(call.data),
        route=_route_from_call(call.data),
    )
    return {"rule_id": rule_id}


async def _handle_update_rule(call: ServiceCall) -> None:
    manager = _manager_for(call.hass, call.data.get("entry_id"))
    rule = manager.require_rule(str(call.data["rule_id"]))
    qos = _qos_from_call(call.data) if rule.action == "qos" else None
    method = None if qos else _disturb_method(call.data)
    level = call.data.get("disturb_level") or ("custom" if method else None)
    await manager.async_update_rule(
        rule.rule_id,
        action=call.data.get("action"),
        notes=call.data.get("notes"),
        name=call.data.get("name"),
        disturb_level=level,
        disturb_method=method,
        qos=qos,
        route=_route_from_call(call.data),
    )


async def _handle_set_vpn_client(call: ServiceCall) -> None:
    manager = _manager_for(call.hass, call.data.get("entry_id"))
    await manager.async_set_vpn_client(call.data["vpn"], call.data["connected"])


async def _handle_set_target_vpn(call: ServiceCall) -> None:
    manager, target = resolve_target(
        call.hass, call.data["target"], call.data.get("entry_id")
    )
    await manager.async_set_target_vpn(target.unique_key, call.data.get("vpn") or None)


async def _handle_list_vpn(call: ServiceCall) -> dict[str, Any]:
    return {
        "boxes": [
            {
                "entry_id": entry_id,
                "title": entry.title,
                "vpn_clients": [c.as_dict() for c in manager.vpn_clients],
                "exits": manager.exits,
            }
            for entry_id, (entry, manager) in _managers(call.hass).items()
        ]
    }


async def _run_scan(manager: FirewallaControlManager, kind: str) -> dict[str, Any]:
    if kind == "open_ports":
        return await manager.async_scan_open_ports()
    if kind == "vulnerabilities":
        return await manager.async_scan_vulnerabilities()
    await manager.async_stop_vulnerability_scan()
    return manager.scan_results


async def _handle_scan(call: ServiceCall) -> dict[str, Any]:
    manager = _manager_for(call.hass, call.data.get("entry_id"))
    return await _run_scan(manager, call.data["kind"])


async def _handle_get_scan_results(call: ServiceCall) -> dict[str, Any]:
    return {
        "boxes": [
            {
                "entry_id": entry_id,
                "title": entry.title,
                **await manager.async_refresh_scans(),
            }
            for entry_id, (entry, manager) in _managers(call.hass).items()
        ]
    }


async def _handle_add_dns_override(call: ServiceCall) -> dict[str, Any]:
    if call.data.get("target"):
        manager, target = resolve_target(
            call.hass, call.data["target"], call.data.get("entry_id")
        )
        scope: str | None = target.unique_key
    else:
        manager, scope = _manager_for(call.hass, call.data.get("entry_id")), None
    rule_id = await manager.async_add_dns_override(
        call.data["domain"], call.data["address"], scope
    )
    return {"rule_id": rule_id}


async def _handle_dap_restart_learning(call: ServiceCall) -> None:
    manager, target = resolve_target(
        call.hass, call.data["target"], call.data.get("entry_id")
    )
    await manager.async_dap_restart_learning(target.unique_key)


async def _handle_create_user(call: ServiceCall) -> dict[str, Any]:
    manager = _manager_for(call.hass, call.data.get("entry_id"))
    return {"user_id": await manager.async_create_user(call.data["name"])}


async def _handle_rename_user(call: ServiceCall) -> None:
    manager, user = resolve_target(
        call.hass, call.data["user"], call.data.get("entry_id")
    )
    await manager.async_rename_user(user.unique_key, call.data["name"])


async def _handle_delete_user(call: ServiceCall) -> None:
    manager, user = resolve_target(
        call.hass, call.data["user"], call.data.get("entry_id")
    )
    await manager.async_delete_user(user.unique_key)


async def _handle_set_user_devices(call: ServiceCall) -> None:
    manager, user = resolve_target(
        call.hass, call.data["user"], call.data.get("entry_id")
    )
    devices = [
        resolve_target(call.hass, device, call.data.get("entry_id"))[1].unique_key
        for device in call.data.get("devices") or []
    ]
    await manager.async_set_user_devices(user.unique_key, devices)


async def _handle_set_quarantine_group(call: ServiceCall) -> None:
    manager, group = resolve_target(
        call.hass, call.data["group"], call.data.get("entry_id")
    )
    await manager.async_set_quarantine_group(group.unique_key)


async def _handle_set_data_plan(call: ServiceCall) -> None:
    manager = _manager_for(call.hass, call.data.get("entry_id"))
    await manager.async_set_data_plan(
        total_gb=call.data.get("total_gb"), reset_day=call.data.get("reset_day")
    )


async def _handle_set_adblock_mode(call: ServiceCall) -> None:
    manager = _manager_for(call.hass, call.data.get("entry_id"))
    await manager.async_set_adblock_mode(call.data["mode"])


async def _handle_set_rule_schedule(call: ServiceCall) -> None:
    manager = _manager_for(call.hass, call.data.get("entry_id"))
    schedule = _schedule_from_call(call.data) or RuleSchedule()
    await manager.async_set_rule_schedule(str(call.data["rule_id"]), schedule)


async def _handle_list_rules(call: ServiceCall) -> dict[str, Any]:
    return {
        "boxes": [
            {
                "entry_id": entry_id,
                "title": entry.title,
                "rules": [rule.as_dict() for rule in manager.rules],
            }
            for entry_id, (entry, manager) in _managers(call.hass).items()
        ]
    }


async def _handle_list(call: ServiceCall) -> dict[str, Any]:
    result: dict[str, Any] = {"boxes": []}
    for entry_id, (entry, manager) in _managers(call.hass).items():
        snapshot = manager.snapshot
        result["boxes"].append(
            {
                "entry_id": entry_id,
                "title": entry.title,
                "apps": snapshot.apps,
                "targets": [
                    {
                        "target": f"{t.kind.value}:{t.target_id}",
                        "name": t.name,
                        "blocked": [k for k, s in t.tiles.items() if s.blocked]
                        + [f"app:{k}" for k, s in t.apps.items() if s.blocked],
                        "toggles": t.toggles,
                        "time_limits": {
                            key: limit.as_dict(time.time())
                            for key, limit in t.time_limits.items()
                        },
                    }
                    for t in snapshot.targets.values()
                ],
            }
        )
    return result


@callback
def _async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_BLOCK):
        return
    hass.services.async_register(
        DOMAIN,
        SERVICE_BLOCK,
        _handle_block,
        schema=vol.Schema(
            {
                **_TARGET_SCHEMA,
                vol.Required("block"): cv.string,
                vol.Exclusive("minutes", "duration"): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=60 * 24 * 30)
                ),
                vol.Exclusive("until", "duration"): cv.datetime,
                vol.Exclusive("always", "duration"): cv.boolean,
                **_SCHEDULE_SCHEMA,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ADD_RULE,
        _handle_add_rule,
        schema=vol.Schema(
            {
                vol.Optional("target"): cv.string,
                vol.Optional("entry_id"): cv.string,
                vol.Required("action"): vol.In(ALL_ACTIONS),
                vol.Required("match"): vol.In(tuple(RULE_TARGET_TYPES)),
                vol.Optional("value", default=""): cv.string,
                vol.Optional("direction"): vol.In(RULE_DIRECTIONS),
                vol.Optional("minutes"): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=60 * 24 * 30)
                ),
                vol.Optional("notes"): cv.string,
                vol.Optional("name"): cv.string,
                **_DISTURB_SCHEMA,
                **_QOS_ROUTE_SCHEMA,
                **_SCHEDULE_SCHEMA,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_VPN_CLIENT,
        _handle_set_vpn_client,
        schema=vol.Schema(
            {
                vol.Required("vpn"): cv.string,
                vol.Required("connected"): cv.boolean,
                vol.Optional("entry_id"): cv.string,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_TARGET_VPN,
        _handle_set_target_vpn,
        schema=vol.Schema({**_TARGET_SCHEMA, vol.Optional("vpn"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_VPN,
        _handle_list_vpn,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SCAN,
        _handle_scan,
        schema=vol.Schema(
            {
                vol.Required("kind"): vol.In(SCAN_KINDS),
                vol.Optional("entry_id"): cv.string,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_SCAN_RESULTS,
        _handle_get_scan_results,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ADD_DNS_OVERRIDE,
        _handle_add_dns_override,
        schema=vol.Schema(
            {
                vol.Required("domain"): cv.string,
                vol.Required("address"): cv.string,
                vol.Optional("target"): cv.string,
                vol.Optional("entry_id"): cv.string,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    entry_schema = {vol.Optional("entry_id"): cv.string}
    hass.services.async_register(
        DOMAIN,
        SERVICE_CREATE_USER,
        _handle_create_user,
        schema=vol.Schema({vol.Required("name"): cv.string, **entry_schema}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RENAME_USER,
        _handle_rename_user,
        schema=vol.Schema(
            {
                vol.Required("user"): cv.string,
                vol.Required("name"): cv.string,
                **entry_schema,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DELETE_USER,
        _handle_delete_user,
        schema=vol.Schema({vol.Required("user"): cv.string, **entry_schema}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_USER_DEVICES,
        _handle_set_user_devices,
        schema=vol.Schema(
            {
                vol.Required("user"): cv.string,
                vol.Optional("devices", default=[]): vol.All(
                    cv.ensure_list, [cv.string]
                ),
                **entry_schema,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_QUARANTINE_GROUP,
        _handle_set_quarantine_group,
        schema=vol.Schema({vol.Required("group"): cv.string, **entry_schema}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_DATA_PLAN,
        _handle_set_data_plan,
        schema=vol.Schema(
            {
                vol.Optional("total_gb"): vol.All(
                    vol.Coerce(float), vol.Range(min=0.001)
                ),
                vol.Optional("reset_day"): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=31)
                ),
                **entry_schema,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DAP_RESTART_LEARNING,
        _handle_dap_restart_learning,
        schema=vol.Schema(_TARGET_SCHEMA),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPDATE_RULE,
        _handle_update_rule,
        schema=vol.Schema(
            {
                vol.Required("rule_id"): cv.string,
                vol.Optional("entry_id"): cv.string,
                vol.Optional("action"): vol.In(RULE_ACTIONS),
                vol.Optional("name"): cv.string,
                vol.Optional("notes"): cv.string,
                **_DISTURB_SCHEMA,
                **_QOS_ROUTE_SCHEMA,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_ADBLOCK_MODE,
        _handle_set_adblock_mode,
        schema=vol.Schema(
            {
                vol.Required("mode"): vol.In(("default", "strict")),
                vol.Optional("entry_id"): cv.string,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_RULE_SCHEDULE,
        _handle_set_rule_schedule,
        schema=vol.Schema(
            {
                vol.Required("rule_id"): cv.string,
                vol.Optional("entry_id"): cv.string,
                **_SCHEDULE_SCHEMA,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_RULES,
        _handle_list_rules,
        schema=vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UNBLOCK,
        _handle_unblock,
        schema=vol.Schema({**_TARGET_SCHEMA, vol.Required("block"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_TOGGLE,
        _handle_set_toggle,
        schema=vol.Schema(
            {
                **_TARGET_SCHEMA,
                vol.Required("toggle"): cv.string,
                vol.Required("on"): cv.boolean,
                vol.Optional("minutes"): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=60 * 24 * 30)
                ),
            }
        ),
    )
    _minutes = vol.All(vol.Coerce(int), vol.Range(min=0, max=TIME_LIMIT_MAX_MINUTES))
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_TIME_LIMIT,
        _handle_set_time_limit,
        schema=vol.Schema(
            {
                **_TARGET_SCHEMA,
                vol.Required("limit"): cv.string,
                vol.Optional("minutes"): _minutes,
                vol.Optional("paused"): cv.boolean,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ADD_EXTRA_TIME,
        _handle_add_extra_time,
        schema=vol.Schema(
            {
                **_TARGET_SCHEMA,
                vol.Required("limit"): cv.string,
                vol.Required("minutes"): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=TIME_LIMIT_MAX_MINUTES)
                ),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_TARGETS,
        _handle_list,
        schema=vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )


# --- websocket ---------------------------------------------------------------


def _entry_view(entry: Any, manager: FirewallaControlManager) -> dict[str, Any]:
    snapshot = manager.snapshot
    coordinator = entry.runtime_data.coordinator
    data = coordinator.data
    alarms: list[dict[str, Any]] = []
    if data is not None:
        for alarm in sorted(data.alarms, key=lambda a: a.fired_at or 0, reverse=True)[
            :30
        ]:
            alarms.append(
                {
                    "id": alarm.alarm_id,
                    "type": alarm.alarm_type,
                    "message": alarm.message,
                    "device": alarm.device_name,
                    "remote": alarm.remote_host or alarm.remote_ip,
                    "category": alarm.remote_category,
                    "fired_at": alarm.fired_at,
                }
            )
    targets = sorted(snapshot.targets.values(), key=lambda t: t.name.lower())
    devices = [t for t in targets if t.kind is TargetKind.DEVICE]
    rules = [rule.as_dict() for rule in manager.rules]
    return {
        "entry_id": entry.entry_id,
        "title": entry.title,
        # Compared with a change's `too_old` to tell whether this shows it yet.
        "read": coordinator.last_completed_read,
        "updated_at": (
            coordinator.last_runtime_data_updated_at.timestamp()
            if getattr(coordinator, "last_runtime_data_updated_at", None)
            else None
        ),
        "summary": {
            "devices": len(devices),
            "online": sum(1 for t in devices if t.online),
            "offline": sum(1 for t in devices if not t.online),
            "rules": snapshot.rule_count,
            "active_alarms": data.active_alarm_count if data is not None else 0,
        },
        "apps": snapshot.apps,
        "alarms": alarms,
        "rules": rules,
        "insights": _insights_view(entry, manager, rules),
        "adblock_mode": manager.adblock_mode,
        "content_filtering": manager.content_filtering,
        # Toggles the app manages with its own rules: read-only here.
        "rule_toggles": sorted(snapshot.rule_toggles),
        "vpn_clients": [c.as_dict() for c in manager.vpn_clients],
        "exits": manager.exits,
        "scan": manager.scan_results,
        "quarantine": manager.quarantine,
        "data_plan": manager.data_plan,
        "user_devices": {
            t.unique_key: [d.unique_key for d in manager.user_devices(t.unique_key)]
            for t in snapshot.targets.values()
            if t.kind is TargetKind.USER
        },
        "targets": [
            {
                **t.as_dict(),
                "timer": manager.timer_choice(t.unique_key),
                "vpn": target_vpn(t.policy),
            }
            for t in targets
        ],
    }


def _speed_tests(entry: Any, limit: int) -> list[dict[str, Any]]:
    integration = getattr(entry.runtime_data, "integration_manager", None)
    if integration is None:
        return []
    return [shape_speed_test(r) for r in integration.get_speed_tests(limit=limit)]


def _insights_view(
    entry: Any, manager: FirewallaControlManager, rules: list[dict[str, Any]]
) -> dict[str, Any]:
    """Return the home page's activity cards: flows, usage, hits, events."""
    payload = entry.runtime_data.coordinator.last_init_payload
    events = build_events(payload, manager.device_names(), manager.wan_names())
    view: dict[str, Any] = json_safe(
        {
            "flows": build_flow_summary(payload),
            "usage": build_usage_history(payload),
            "rule_hits": build_rule_hits(payload, rules),
            # The home card lists the latest few; the Events page asks for all.
            "events": [
                {k: v for k, v in e.items() if k != "items"} for e in events[:8]
            ],
            "event_count": len(events),
            "health": build_health(events, time.time()),
            "speed": _speed_tests(entry, 1)[:1],
            "wans": [
                {"id": uuid, "name": name} for uuid, name in manager.wan_names().items()
            ],
        }
    )
    return view


def _catalog_view() -> dict[str, Any]:
    return {
        "tiles": [
            {
                "key": t.key,
                "label": t.label,
                "icon": t.icon,
                "primary": t.primary,
                "rule_type": t.rule_type,
                "rule_target": t.rule_target,
            }
            for t in BLOCK_TILES
        ],
        "toggles": [
            {
                "key": t.key,
                "label": t.label,
                "icon": t.icon,
                "kinds": [k.value for k in t.kinds],
            }
            for t in POLICY_TOGGLES
        ],
        "timers": [
            {"key": p.key, "label": p.label, "minutes": p.minutes}
            for p in TIMER_PRESETS
        ],
        "time_limit_presets": list(TIME_LIMIT_PRESETS),
        "rule_matches": list(RULE_TARGET_TYPES),
        "disturb_levels": DISTURB_LEVELS,
        "qos_priorities": list(QOS_PRIORITIES),
        "weekdays": list(WEEKDAYS),
    }


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/controls/state"})
@callback
def _ws_state(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    connection.send_result(
        msg["id"],
        {
            "catalog": _catalog_view(),
            "boxes": [
                _entry_view(entry, manager)
                for entry, manager in _managers(hass).values()
            ],
        },
    )


def _ws_done(
    connection: Any,
    msg: dict[str, Any],
    manager: FirewallaControlManager,
    result: dict[str, Any] | None = None,
) -> None:
    """Report a change, and which read of the box is too old to show it."""
    connection.send_result(
        msg["id"], {**(result or {"ok": True}), "too_old": manager.last_refresh_request}
    )


def _ws_error(connection: Any, msg: dict[str, Any], err: Exception) -> None:
    LOGGER.warning("Firewalla control failed: %s", err)
    connection.send_error(msg["id"], "firewalla_control_failed", str(err))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/controls/rule",
        vol.Required("entry_id"): str,
        vol.Required("action"): vol.In(
            (
                "add",
                "schedule",
                "pause",
                "resume",
                "delete",
                "update",
                "adblock_mode",
                "reset_hits",
            )
        ),
        vol.Optional("rule_id"): str,
        vol.Optional("rule"): dict,
        vol.Optional("schedule"): vol.Any(None, dict),
        vol.Optional("minutes"): vol.Any(None, vol.Coerce(int)),
    }
)
@async_response
async def _ws_rule(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    try:
        manager = _manager_for(hass, msg["entry_id"])
        if msg.get("rule_id"):
            async with manager.in_order(f"rule/{msg['rule_id']}"):
                result = await _run_rule_action(manager, msg)
        else:
            result = await _run_rule_action(manager, msg)
    except Exception as err:
        _ws_error(connection, msg, err)
        return
    _ws_done(connection, msg, manager, result)


async def _run_rule_action(
    manager: FirewallaControlManager, msg: dict[str, Any]
) -> dict[str, Any]:
    action = msg["action"]
    rule_id = str(msg.get("rule_id") or "")
    result: dict[str, Any] = {"ok": True}
    try:
        schedule = parse_schedule(msg.get("schedule"))
    except RuleError as err:
        raise HomeAssistantError(str(err)) from err
    if action == "add":
        rule = msg.get("rule") or {}
        result["rule_id"] = await manager.async_add_rule(
            action=str(rule.get("action") or "block"),
            match=str(rule.get("match") or ""),
            value=str(rule.get("value") or ""),
            scope=rule.get("scope") or None,
            direction=rule.get("direction") or None,
            schedule=schedule,
            minutes=msg.get("minutes"),
            notes=rule.get("notes") or None,
            name=rule.get("name") or None,
            disturb_level=rule.get("disturb_level") or None,
            disturb_method=rule.get("disturb_method") or None,
            qos=rule.get("qos") or None,
            route=rule.get("route") or None,
        )
    elif action == "schedule":
        await manager.async_set_rule_schedule(rule_id, schedule)
    elif action == "pause":
        await manager.async_pause_rule(rule_id, minutes=msg.get("minutes"))
    elif action == "resume":
        await manager.async_resume_rule(rule_id)
    elif action == "delete":
        await manager.async_delete_rule(rule_id)
    elif action == "adblock_mode":
        mode = str((msg.get("rule") or {}).get("mode"))
        await manager.async_set_adblock_mode(mode)
    elif action == "reset_hits":
        await manager.async_reset_rule_hits(rule_id or None)
    else:
        rule = msg.get("rule") or {}
        await manager.async_update_rule(
            rule_id,
            action=rule.get("action"),
            notes=rule.get("notes"),
            name=rule.get("name"),
            disturb_level=rule.get("disturb_level"),
            disturb_method=rule.get("disturb_method"),
            qos=rule.get("qos"),
            route=rule.get("route"),
        )
    return result


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/controls/block",
        vol.Required("entry_id"): str,
        vol.Required("target"): str,
        vol.Required("block"): str,
        vol.Optional("minutes"): vol.Any(None, vol.Coerce(int)),
        vol.Optional("until"): vol.Any(None, vol.Coerce(float)),
        vol.Optional("schedule"): vol.Any(None, dict),
    }
)
@async_response
async def _ws_block(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    try:
        manager = _manager_for(hass, msg["entry_id"])
        async with manager.in_order(f"{msg['target']}/{msg['block']}"):
            await manager.async_block(
                msg["target"],
                msg["block"],
                minutes=msg.get("minutes"),
                until=msg.get("until"),
                use_timer_choice=False,
                schedule=parse_schedule(msg.get("schedule"))
                if msg.get("schedule")
                else None,
            )
    except Exception as err:
        _ws_error(connection, msg, err)
        return
    _ws_done(connection, msg, manager)


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/controls/unblock",
        vol.Required("entry_id"): str,
        vol.Required("target"): str,
        vol.Required("block"): str,
    }
)
@async_response
async def _ws_unblock(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        manager = _manager_for(hass, msg["entry_id"])
        async with manager.in_order(f"{msg['target']}/{msg['block']}"):
            await manager.async_unblock(msg["target"], msg["block"])
    except Exception as err:
        _ws_error(connection, msg, err)
        return
    _ws_done(connection, msg, manager)


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/controls/toggle",
        vol.Required("entry_id"): str,
        vol.Required("target"): str,
        vol.Required("toggle"): str,
        vol.Required("on"): bool,
        vol.Optional("minutes"): vol.Any(None, vol.Coerce(int)),
    }
)
@async_response
async def _ws_toggle(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    try:
        manager = _manager_for(hass, msg["entry_id"])
        async with manager.in_order(f"{msg['target']}/policy"):
            await manager.async_set_toggle(
                msg["target"], msg["toggle"], msg["on"], minutes=msg.get("minutes")
            )
    except Exception as err:
        _ws_error(connection, msg, err)
        return
    _ws_done(connection, msg, manager)


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/controls/time_limit",
        vol.Required("entry_id"): str,
        vol.Required("target"): str,
        vol.Required("limit"): str,
        vol.Required("action"): vol.In(["set", "remove", "pause", "resume", "extra"]),
        vol.Optional("minutes"): vol.Any(None, vol.Coerce(int)),
    }
)
@async_response
async def _ws_time_limit(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        manager = _manager_for(hass, msg["entry_id"])
        action = msg["action"]
        minutes = msg.get("minutes")
        async with manager.in_order(f"{msg['target']}/limit/{msg['limit']}"):
            if action == "extra":
                await manager.async_add_extra_time(
                    msg["target"], msg["limit"], int(minutes or 0)
                )
            elif action == "remove":
                await manager.async_set_time_limit(msg["target"], msg["limit"], 0)
            elif action in ("pause", "resume"):
                await manager.async_set_time_limit(
                    msg["target"], msg["limit"], None, paused=action == "pause"
                )
            else:
                if not minutes or minutes < 1:
                    raise HomeAssistantError("Pick how many minutes per day")
                await manager.async_set_time_limit(msg["target"], msg["limit"], minutes)
    except Exception as err:
        _ws_error(connection, msg, err)
        return
    _ws_done(connection, msg, manager)


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/controls/vpn",
        vol.Required("entry_id"): str,
        vol.Required("action"): vol.In(("connect", "disconnect", "use")),
        vol.Optional("vpn"): vol.Any(None, str),
        vol.Optional("target"): str,
    }
)
@async_response
async def _ws_vpn(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    try:
        manager = _manager_for(hass, msg["entry_id"])
        if msg["action"] == "use":
            await manager.async_set_target_vpn(
                str(msg.get("target") or ""), msg.get("vpn") or None
            )
        else:
            await manager.async_set_vpn_client(
                str(msg.get("vpn") or ""), msg["action"] == "connect"
            )
    except Exception as err:
        _ws_error(connection, msg, err)
        return
    _ws_done(connection, msg, manager)


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/controls/scan",
        vol.Required("entry_id"): str,
        vol.Required("action"): vol.In(
            (
                "refresh",
                "open_ports",
                "vulnerabilities",
                "stop",
                "dns",
                "dap_learn",
                "speed_test",
            )
        ),
        vol.Optional("wan"): str,
        vol.Optional("domain"): str,
        vol.Optional("address"): str,
        vol.Optional("target"): str,
    }
)
@async_response
async def _ws_scan(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    """Scan page buttons, Custom DNS Rules and DAP Restart Learning."""
    try:
        manager = _manager_for(hass, msg["entry_id"])
        action = msg["action"]
        result: dict[str, Any] = {"ok": True}
        if action == "refresh":
            result = await manager.async_refresh_scans()
        elif action in SCAN_KINDS:
            await _run_scan(manager, action)
            result = manager.scan_results
        elif action == "dns":
            result = {
                "rule_id": await manager.async_add_dns_override(
                    str(msg.get("domain") or ""),
                    str(msg.get("address") or ""),
                    msg.get("target") or None,
                )
            }
        elif action == "speed_test":
            result = await _run_speed_test(hass, msg["entry_id"], msg.get("wan"))
        else:
            await manager.async_dap_restart_learning(str(msg.get("target") or ""))
    except Exception as err:
        _ws_error(connection, msg, err)
        return
    _ws_done(connection, msg, manager, result)


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/controls/users",
        vol.Required("entry_id"): str,
        vol.Required("action"): vol.In(
            ("create", "rename", "delete", "devices", "quarantine", "data_plan")
        ),
        vol.Optional("target"): str,
        vol.Optional("name"): str,
        vol.Optional("devices"): [str],
        vol.Optional("total_gb"): vol.Any(None, vol.Coerce(float)),
        vol.Optional("reset_day"): vol.Any(None, vol.Coerce(int)),
    }
)
@async_response
async def _ws_users(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    """Users page, New Device Quarantine and the data plan."""
    try:
        manager = _manager_for(hass, msg["entry_id"])
        action = msg["action"]
        target = str(msg.get("target") or "")
        result: dict[str, Any] = {"ok": True}
        if action == "create":
            result["user_id"] = await manager.async_create_user(
                str(msg.get("name") or "")
            )
        elif action == "rename":
            await manager.async_rename_user(target, str(msg.get("name") or ""))
        elif action == "delete":
            await manager.async_delete_user(target)
        elif action == "devices":
            # One order for all users: a device can move between them.
            async with manager.in_order("users/devices"):
                await manager.async_set_user_devices(
                    target, list(msg.get("devices") or [])
                )
        elif action == "quarantine":
            await manager.async_set_quarantine_group(target)
        else:
            await manager.async_set_data_plan(
                total_gb=msg.get("total_gb"), reset_day=msg.get("reset_day")
            )
    except Exception as err:
        _ws_error(connection, msg, err)
        return
    _ws_done(connection, msg, manager, result)


# The flow rollup asks the box for every device's last day, so the Network
# Flows and Local Flows pages share one read for a minute.
_ROLLUP_TTL = 60.0
_DATA_ROLLUPS = f"{DOMAIN}_panel_rollups"
_BOX_TARGET = "0.0.0.0"


async def _box_rollup(hass: HomeAssistant, entry: Any, fresh: bool = False) -> Any:
    cache: dict[str, tuple[float, Any]] = hass.data.setdefault(_DATA_ROLLUPS, {})
    hit = cache.get(entry.entry_id)
    if hit and not fresh and time.monotonic() - hit[0] < _ROLLUP_TTL:
        return hit[1]
    rollup = await entry.runtime_data.flow_manager.async_get_rollup(
        target_type="host", target=_BOX_TARGET, window_hours=24
    )
    cache[entry.entry_id] = (time.monotonic(), rollup)
    return rollup


def _window(rollup: Any) -> dict[str, Any] | None:
    if rollup is None:
        return None
    return {
        "begin": rollup.window.begin_timestamp,
        "end": rollup.window.end_timestamp,
    }


async def _run_speed_test(
    hass: HomeAssistant, entry_id: str, wan: str | None
) -> dict[str, Any]:
    entry, manager = _managers(hass)[entry_id]
    wans = manager.wan_names()
    if not wans:
        raise HomeAssistantError("This box has no WAN to test")
    if wan and wan not in wans:
        raise HomeAssistantError(f"Unknown WAN {wan}")
    uuid = wan or next(iter(wans))
    await entry.runtime_data.integration_manager.async_run_internet_speed_test(uuid)
    await entry.runtime_data.coordinator.async_request_refresh()
    return {"ok": True, "wan": uuid, "results": _speed_tests(entry, 1)}


async def _insights_section(
    hass: HomeAssistant,
    entry: Any,
    manager: FirewallaControlManager,
    msg: dict[str, Any],
) -> dict[str, Any]:
    section = msg["section"]
    payload = entry.runtime_data.coordinator.last_init_payload
    names = manager.device_names()
    if section == "usage":
        return {
            **await manager.async_cycle_usage(),
            "plan": manager.data_plan,
            "history": build_usage_history(payload),
        }
    if section == "events":
        return {"events": build_events(payload, names, manager.wan_names())}
    if section == "health":
        integration = entry.runtime_data.integration_manager
        if not integration.get_internet_quality_samples(limit=1):
            await integration.async_refresh_internet_quality()
        wan_error = None
        try:
            wan_events = [
                shape_wan_event(e)
                for e in await integration.async_get_wan_events(
                    limit=200, offset=0, window_days=1
                )
            ]
        except Exception as err:  # one missing card, not a failed page
            LOGGER.debug("WAN events unavailable: %s", err)
            wan_events, wan_error = [], str(err)
        events = build_events(payload, names, manager.wan_names())
        now = time.time()
        return {
            "speed": _speed_tests(entry, 60),
            "quality": [
                shape_quality_sample(s)
                for s in integration.get_internet_quality_samples(limit=2000)
            ],
            "wan_events": wan_events,
            "wan_error": wan_error,
            "outage": outage_seconds(wan_events, now),
            **build_health(events, now),
            "wans": [{"id": u, "name": n} for u, n in manager.wan_names().items()],
        }
    rollup = await _box_rollup(hass, entry, bool(msg.get("fresh")))
    if section == "local":
        return {
            "window": _window(rollup),
            "summary": build_flow_summary(payload)["local"],
            "devices": local_devices(rollup, names) if rollup else [],
            "available": rollup is not None,
        }
    flows = entry.runtime_data.flow_manager
    if msg.get("blocked"):
        records = await flows.async_get_block_log(
            target_type="host", target=_BOX_TARGET, page_size=_FLOW_PAGE
        )
    else:
        records = await flows.async_get_flow_log(
            target_type="host",
            target=_BOX_TARGET,
            page_size=_FLOW_PAGE,
            include_blocked=True,
        )
    shaped = shape_flow_records(records.records if records else (), names)
    return {
        "window": _window(rollup),
        "summary": build_flow_summary(payload),
        "upload": top_destinations(rollup, "upload", names) if rollup else [],
        "download": top_destinations(rollup, "download", names) if rollup else [],
        "records": shaped,
        "records_available": records is not None,
        "categories": flow_categories(shaped),
        "blocked": bool(msg.get("blocked")),
    }


_FLOW_PAGE = 500


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/controls/insights",
        vol.Required("entry_id"): str,
        vol.Required("section"): vol.In(
            ("usage", "flows", "local", "health", "events")
        ),
        vol.Optional("blocked"): bool,
        # Read the box again instead of the copy kept for a minute.
        vol.Optional("fresh"): bool,
    }
)
@async_response
async def _ws_insights(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    """Data for the Data Usage, Network Flows, Local Flows, Health and Events pages."""
    try:
        if msg["entry_id"] not in _managers(hass):
            raise HomeAssistantError("That Firewalla box is not loaded")
        entry, manager = _managers(hass)[msg["entry_id"]]
        result = json_safe(await _insights_section(hass, entry, manager, msg))
    except Exception as err:
        _ws_error(connection, msg, err)
        return
    connection.send_result(msg["id"], result)


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/controls/refresh",
        vol.Required("entry_id"): str,
    }
)
@async_response
async def _ws_refresh(
    hass: HomeAssistant, connection: Any, msg: dict[str, Any]
) -> None:
    try:
        entry = _managers(hass)[msg["entry_id"]][0]
        await entry.runtime_data.coordinator.async_refresh()
    except Exception as err:
        _ws_error(connection, msg, err)
        return
    connection.send_result(msg["id"], {"ok": True})


async def async_setup_controls_api(hass: HomeAssistant) -> None:
    """Register services, websocket commands and the panel once per hass."""
    if hass.data.get(_DATA_SETUP_DONE):
        return
    hass.data[_DATA_SETUP_DONE] = True
    _async_register_services(hass)
    if "websocket_api" in hass.config.components:
        for handler in (
            _ws_state,
            _ws_block,
            _ws_unblock,
            _ws_toggle,
            _ws_time_limit,
            _ws_rule,
            _ws_vpn,
            _ws_scan,
            _ws_users,
            _ws_refresh,
            _ws_insights,
        ):
            websocket_api.async_register_command(hass, handler)

    if "frontend" not in hass.config.components or getattr(hass, "http", None) is None:
        LOGGER.debug("Frontend not loaded; the Firewalla sidebar panel is skipped")
        return
    frontend_dir = Path(__file__).parent.parent / "frontend"
    if not (frontend_dir / "local-firewalla-panel.js").is_file():
        LOGGER.warning("Firewalla panel files are missing; the sidebar panel is off")
        return
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(PANEL_STATIC_URL, str(frontend_dir), False)]
        )
        await panel_custom.async_register_panel(
            hass,
            webcomponent_name=PANEL_ELEMENT,
            frontend_url_path=PANEL_URL_PATH,
            module_url=f"{PANEL_STATIC_URL}/local-firewalla-panel.js?v={_PANEL_VERSION}",
            sidebar_title=PANEL_TITLE,
            sidebar_icon=PANEL_ICON,
            require_admin=True,
            config={},
        )
    except Exception:
        LOGGER.exception("Could not register the Firewalla sidebar panel")
