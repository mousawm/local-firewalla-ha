"""Find the apps each picked device and user uses, for automatic app entities.

The box counts minutes for the apps it recognises. A user's minutes for today
come with every init payload; a device's have to be asked for one by one, so
they are read less often. An app used long enough is remembered for good: its
entities stay when it is not used, and automations can rely on them.

App time limits set in the Firewalla app are found and remembered the same way,
on the target each one is set on.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, tzinfo
from typing import TYPE_CHECKING, Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..api.exceptions import FirewallaApiError, FirewallaProtocolError
from ..const import DOMAIN, LOGGER
from .catalog import (
    AUTO_APP_KINDS,
    AUTO_APP_MINUTES,
    TIME_LIMIT_INTERNET,
    TargetKind,
)
from .model import ControlTarget
from .options import get_control_options

if TYPE_CHECKING:
    from ..coordinator import FirewallaConfigEntry

# How often each picked device is asked for its app minutes.
DEVICE_READ_SECONDS: Final = 30 * 60
_STORAGE_VERSION: Final = 1


def found_apps_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, list[str]]]:
    """Return where an entry keeps the apps it found, by target key."""
    return Store(hass, _STORAGE_VERSION, f"{DOMAIN}.{entry_id}.found_apps")


def found_limits_store(
    hass: HomeAssistant, entry_id: str
) -> Store[dict[str, list[str]]]:
    """Return where an entry keeps the app time limits it found, by target key."""
    return Store(hass, _STORAGE_VERSION, f"{DOMAIN}.{entry_id}.found_time_limits")


def read_app_minutes(raw: object) -> dict[str, int]:
    """Return minutes by app from the box's `appTimeUsage` or `appTimeUsageToday`.

    A user's minute on two devices at once counts once, as for a time limit.
    """
    minutes: dict[str, int] = {}
    for app_id, usage in raw.items() if isinstance(raw, Mapping) else ():
        if not isinstance(usage, Mapping):
            continue  # `totalMins` and `uniqueMins` of all apps together
        value = usage.get("uniqueMins", usage.get("totalMins"))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            minutes[str(app_id)] = int(value)
    return minutes


class FirewallaAppUsage:
    """Today's app minutes and the apps found so far, for one entry."""

    def __init__(self, hass: HomeAssistant, entry: FirewallaConfigEntry) -> None:
        """Initialize without reading anything yet."""
        self._hass = hass
        self._entry = entry
        self._store = found_apps_store(hass, entry.entry_id)
        self._found: dict[str, list[str]] = {}
        self._limits_store = found_limits_store(hass, entry.entry_id)
        self._found_limits: dict[str, list[str]] = {}
        # Per device: the box's day the minutes are for, and the minutes.
        self._device_minutes: dict[str, tuple[date, dict[str, int]]] = {}
        self._time_zone: tzinfo = UTC
        self._next_device_read = 0.0
        self._updating = False
        self._usage_listeners: list[Callable[[], None]] = []
        self._found_listeners: list[Callable[[ControlTarget, list[str]], None]] = []
        self._limit_listeners: list[
            Callable[[list[tuple[ControlTarget, str]]], None]
        ] = []

    @property
    def enabled(self) -> bool:
        """Return whether apps are added automatically."""
        return get_control_options(self._entry.options).auto_apps

    async def async_load(self) -> None:
        """Read the apps and time limits found before."""
        if self.enabled:
            self._found = await self._store.async_load() or {}
            self._found_limits = await self._limits_store.async_load() or {}

    @callback
    def async_start(self) -> None:
        """Look for apps now and after every update of the box."""
        if not self.enabled:
            return
        self._entry.async_on_unload(
            self._entry.runtime_data.coordinator.async_add_listener(
                self._async_schedule_update
            )
        )
        self._async_schedule_update()

    def apps(self, target: ControlTarget) -> list[str]:
        """Return the apps that get entities on this target."""
        options = get_control_options(self._entry.options)
        if not options.auto_apps or target.kind not in AUTO_APP_KINDS:
            return []
        return [
            app_id
            for app_id in self._found.get(target.unique_key, [])
            if app_id not in options.auto_apps_excluded
        ]

    def limits(self, target: ControlTarget) -> list[str]:
        """Return the found app time limits that get entities on this target."""
        options = get_control_options(self._entry.options)
        if not options.auto_apps:
            return []
        return [
            key
            for key in self._found_limits.get(target.unique_key, [])
            # One limit can cover several apps, as "roblox+minecraft".
            if not set(key.split("+")) & set(options.auto_apps_excluded)
        ]

    def known_apps(self) -> set[str]:
        """Return every app found on any target."""
        return {app_id for apps in self._found.values() for app_id in apps} | {
            app_id
            for keys in self._found_limits.values()
            for key in keys
            for app_id in key.split("+")
        }

    def minutes(self, target: ControlTarget) -> dict[str, int] | None:
        """Return today's minutes by app, or None while they are not known."""
        if target.kind is TargetKind.USER:
            payload = self._entry.runtime_data.coordinator.last_init_payload or {}
            users = payload.get("userTags")
            user = users.get(target.target_id) if isinstance(users, Mapping) else None
            raw = user.get("appTimeUsageToday") if isinstance(user, Mapping) else None
            return read_app_minutes(raw) if isinstance(raw, Mapping) else None
        if target.unique_key not in self._device_minutes:
            return None
        day, minutes = self._device_minutes[target.unique_key]
        # Read before midnight: nothing is known of the new day yet but its start.
        return minutes if day == self._now().date() else {}

    def add_usage_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call `listener` when devices' minutes were read."""
        self._usage_listeners.append(listener)
        return lambda: self._usage_listeners.remove(listener)

    def add_found_listener(
        self, listener: Callable[[ControlTarget, list[str]], None]
    ) -> Callable[[], None]:
        """Call `listener` with a target and the apps newly found on it."""
        self._found_listeners.append(listener)
        return lambda: self._found_listeners.remove(listener)

    def add_limit_listener(
        self, listener: Callable[[list[tuple[ControlTarget, str]]], None]
    ) -> Callable[[], None]:
        """Call `listener` with the targets and keys of newly found time limits."""
        self._limit_listeners.append(listener)
        return lambda: self._limit_listeners.remove(listener)

    def _now(self) -> datetime:
        return dt_util.now(self._time_zone)

    @callback
    def _async_schedule_update(self) -> None:
        if not self._updating:
            self._updating = True
            self._entry.async_create_background_task(
                self._hass, self._async_update(), f"{DOMAIN} app usage"
            )

    async def _async_update(self) -> None:
        # Imported here because `entities` builds on this module.
        from .entities import control_manager_for, selected_targets

        try:
            picked = selected_targets(
                control_manager_for(self._entry),
                get_control_options(self._entry.options),
            )
            await self._async_find_limits(picked)
            targets = [target for target in picked if target.kind in AUTO_APP_KINDS]
            await self._async_read_devices(
                [t for t in targets if t.kind is TargetKind.DEVICE]
            )
            await self._async_find(targets)
        finally:
            self._updating = False

    async def _async_read_devices(self, devices: list[ControlTarget]) -> None:
        """Ask the box for each device's minutes, one at a time."""
        if not devices or time.monotonic() < self._next_device_read:
            return
        self._next_device_read = time.monotonic() + DEVICE_READ_SECONDS
        runtime = self._entry.runtime_data
        if name := runtime.coordinator.data.appliance_runtime.timezone_name:
            self._time_zone = await dt_util.async_get_time_zone(name) or UTC
        else:
            self._time_zone = dt_util.get_default_time_zone()
        for device in devices:
            now = self._now()
            begin = now.replace(hour=0, minute=0, second=0, microsecond=0)
            try:
                raw = await runtime.client.async_get_usage_history_payload(
                    scope_type="host",
                    target=device.target_id,
                    begin_timestamp=int(begin.timestamp()),
                    end_timestamp=int(now.timestamp()),
                    granularity="day",
                    app_ids=None,
                )
            except FirewallaProtocolError as err:
                LOGGER.debug("No app usage for %s: %s", device.name, err)
                continue
            except FirewallaApiError as err:
                # The box did not answer; the next update tries again.
                LOGGER.debug("Reading app usage stopped: %s", err)
                self._next_device_read = 0.0
                break
            self._device_minutes[device.unique_key] = (
                now.date(),
                read_app_minutes(raw.get("appTimeUsage")),
            )
        for listener in list(self._usage_listeners):
            listener()

    async def _async_find_limits(self, targets: list[ControlTarget]) -> None:
        """Remember the app time limits set on each target, and announce new ones."""
        new: list[tuple[ControlTarget, str]] = []
        for target in targets:
            found = self._found_limits.get(target.unique_key, [])
            keys = sorted(
                key
                for key, limit in target.time_limits.items()
                # A device's group or user keeps its own limit: only that target
                # can change it.
                if key != TIME_LIMIT_INTERNET
                and not limit.inherited
                and key not in found
            )
            if keys:
                self._found_limits[target.unique_key] = sorted([*found, *keys])
                new.extend((target, key) for key in keys)
        if not new:
            return
        await self._limits_store.async_save(self._found_limits)
        # Limits picked in the options have their entities already.
        picked = get_control_options(self._entry.options).time_limits
        wanted = [
            (target, key)
            for target, key in new
            if key not in picked and key in self.limits(target)
        ]
        if wanted:
            for listener in list(self._limit_listeners):
                listener(wanted)

    async def _async_find(self, targets: list[ControlTarget]) -> None:
        """Remember the apps used long enough today, and announce new ones."""
        new: list[tuple[ControlTarget, list[str]]] = []
        for target in targets:
            found = self._found.get(target.unique_key, [])
            used = [
                app_id
                for app_id, minutes in (self.minutes(target) or {}).items()
                if minutes >= AUTO_APP_MINUTES and app_id not in found
            ]
            if used:
                self._found[target.unique_key] = sorted([*found, *used])
                new.append((target, sorted(used)))
        if not new:
            return
        await self._store.async_save(self._found)
        for target, used in new:
            wanted = [app_id for app_id in used if app_id in self.apps(target)]
            if wanted:
                for listener in list(self._found_listeners):
                    listener(target, wanted)
