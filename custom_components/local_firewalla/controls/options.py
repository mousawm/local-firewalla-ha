"""Which targets and controls the user picked in the options."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .catalog import (
    CONF_CONTROL_APPS,
    CONF_CONTROL_BOX,
    CONF_CONTROL_DEVICES,
    CONF_CONTROL_GROUPS,
    CONF_CONTROL_NETWORKS,
    CONF_CONTROL_TILES,
    CONF_CONTROL_TIME_LIMITS,
    CONF_CONTROL_TOGGLES,
    CONF_CONTROL_USERS,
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
    )
