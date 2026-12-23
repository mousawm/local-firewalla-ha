"""Which targets and controls the user picked in the options."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..const import CONF_DEVICE_TRACKERS, CONF_WATCHED_DEVICES, CONF_WATCHED_USERS
from .catalog import (
    CONF_CONTROL_APPS,
    CONF_CONTROL_AUTO_APPS,
    CONF_CONTROL_AUTO_APPS_EXCLUDED,
    CONF_CONTROL_BOX,
    CONF_CONTROL_DEVICES,
    CONF_CONTROL_GROUPS,
    CONF_CONTROL_NETWORKS,
    CONF_CONTROL_TILES,
    CONF_CONTROL_TIME_LIMITS,
    CONF_CONTROL_TOGGLES,
    CONF_CONTROL_TRACK_DEVICES,
    CONF_CONTROL_USERS,
    CONF_CONTROL_WATCH_DEVICES,
    CONF_CONTROL_WATCH_MERGED,
    DEFAULT_CONTROL_TILES,
    DEFAULT_CONTROL_TIME_LIMITS,
    DEFAULT_CONTROL_TOGGLES,
)


@dataclass(frozen=True, slots=True)
class ControlOptions:
    """Which targets and controls get entities."""

    devices: tuple[str, ...]
    groups: tuple[str, ...]
    users: tuple[str, ...]
    networks: tuple[str, ...]
    box: bool
    tiles: tuple[str, ...]
    apps: tuple[str, ...]
    toggles: tuple[str, ...]
    # "internet" and/or app ids that get time-limit entities.
    time_limits: tuple[str, ...]
    # Picked devices also get a connectivity sensor / a device tracker.
    watch_devices: bool = True
    track_devices: bool = True
    # Apps a picked device or user uses get entities there, except these.
    auto_apps: bool = False
    auto_apps_excluded: tuple[str, ...] = ()


def _strings(
    options: Mapping[str, Any], key: str, default: tuple[str, ...] = ()
) -> tuple[str, ...]:
    value = options.get(key)
    if value is None:
        return default
    if isinstance(value, (list, tuple)):
        return tuple(sorted(str(item) for item in value))
    return default


def get_control_options(options: Mapping[str, Any]) -> ControlOptions:
    """Read the control options with their defaults."""
    return ControlOptions(
        devices=tuple(mac.upper() for mac in _strings(options, CONF_CONTROL_DEVICES)),
        groups=_strings(options, CONF_CONTROL_GROUPS),
        users=_strings(options, CONF_CONTROL_USERS),
        networks=_strings(options, CONF_CONTROL_NETWORKS),
        box=bool(options.get(CONF_CONTROL_BOX, False)),
        tiles=_strings(options, CONF_CONTROL_TILES, DEFAULT_CONTROL_TILES),
        apps=_strings(options, CONF_CONTROL_APPS),
        toggles=_strings(options, CONF_CONTROL_TOGGLES, DEFAULT_CONTROL_TOGGLES),
        time_limits=_strings(
            options, CONF_CONTROL_TIME_LIMITS, DEFAULT_CONTROL_TIME_LIMITS
        ),
        watch_devices=bool(options.get(CONF_CONTROL_WATCH_DEVICES, True)),
        track_devices=bool(options.get(CONF_CONTROL_TRACK_DEVICES, True)),
        auto_apps=bool(options.get(CONF_CONTROL_AUTO_APPS, False)),
        auto_apps_excluded=_strings(options, CONF_CONTROL_AUTO_APPS_EXCLUDED),
    )


def watched_options_for_picks(
    *,
    devices: list[str],
    users: list[str],
    watch_devices: bool,
    track_devices: bool,
) -> dict[str, list[str]]:
    """Return the watched and tracked lists that follow the App controls picks.

    Picked devices get a connectivity sensor and a device tracker, each when
    its switch is on; picked users get their usage sensor.
    """
    picked = sorted(devices)
    return {
        CONF_WATCHED_DEVICES: picked if watch_devices else [],
        # Only MAC-backed hosts can be tracked, not a VPN peer such as
        # `wg_peer:<id>`.
        CONF_DEVICE_TRACKERS: (
            [mac for mac in picked if _is_mac(mac)] if track_devices else []
        ),
        CONF_WATCHED_USERS: sorted(users),
    }


def _is_mac(value: str) -> bool:
    parts = value.split(":")
    return len(parts) == 6 and all(len(part) == 2 for part in parts)


def merge_watched_into_controls(options: Mapping[str, Any]) -> dict[str, Any] | None:
    """Fold the old separate watched and tracked picks into App controls.

    Watched and tracked devices are added to the picked devices, and watched
    users to the picked users, so no sensor or tracker goes away. A switch
    starts on when it was in use, or when no device was picked yet; one never
    used beside picked devices starts off, so no new entity appears unasked.
    The watched and tracked lists stay as they are until App controls is
    saved. Returns None once this has run.
    """
    if options.get(CONF_CONTROL_WATCH_MERGED):
        return None

    def _listed(key: str) -> list[str]:
        value = options.get(key)
        if not isinstance(value, (list, tuple)):
            return []
        return [str(item) for item in value if isinstance(item, str) and item]

    def _union(*lists: list[str]) -> list[str]:
        # Ids keep the case they were stored in: a VPN peer's is lower case.
        seen: dict[str, str] = {}
        for value in (item for values in lists for item in values):
            seen.setdefault(value.lower(), value)
        return sorted(seen.values())

    picked_devices = _listed(CONF_CONTROL_DEVICES)
    watched = _listed(CONF_WATCHED_DEVICES)
    tracked = _listed(CONF_DEVICE_TRACKERS)
    merged = dict(options)
    merged.update(
        {
            CONF_CONTROL_DEVICES: _union(picked_devices, watched, tracked),
            CONF_CONTROL_USERS: _union(
                _listed(CONF_CONTROL_USERS), _listed(CONF_WATCHED_USERS)
            ),
            CONF_CONTROL_WATCH_DEVICES: bool(watched) or not picked_devices,
            CONF_CONTROL_TRACK_DEVICES: bool(tracked) or not picked_devices,
            CONF_CONTROL_WATCH_MERGED: True,
        }
    )
    return merged
