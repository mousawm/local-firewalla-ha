"""Home Assistant entities for the app-style controls.

Each device, group, user or network the user picked in the options gets its own
Home Assistant device, and on it:

- one switch per block tile (Internet, Gaming, Social, Video ...),
- one switch per picked app (YouTube, TikTok ...),
- one switch per policy toggle (Ad Block, Safe Search, Emergency Access ...),
- one select for the block timer ("Always", "30 minutes", "1 hour" ...), which
  decides how long the next block switched on from Home Assistant lasts,
- with automatic apps on, per app a picked device or user uses: its block switch
  and a sensor for the minutes used today,
- per picked time limit (Internet or an app): a number for the daily limit in
  minutes (0 removes it), a sensor for the minutes used today, a switch that
  pauses or resumes the limit, and a button that gives 30 more minutes today.

The box itself gets the same set on the main Firewalla device.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any, cast

from homeassistant.components.button import ButtonEntity
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.restore_state import RestoreEntity

from ..const import DOMAIN, LOGGER
from ..coordinator import FirewallaConfigEntry
from ..entity import (
    FirewallaCommandEntity,
    FirewallaCommandSwitch,
    FirewallaEntity,
)
from ..helpers.device_registry import via_device_kwargs
from .app_usage import FirewallaAppUsage
from .catalog import (
    APP_ICONS,
    BLOCK_TILES,
    BLOCK_TILES_BY_KEY,
    POLICY_TOGGLES,
    POLICY_TOGGLES_BY_KEY,
    TIME_LIMIT_DEFAULT_MINUTES,
    TIME_LIMIT_EXTRA_BUTTON_MINUTES,
    TIME_LIMIT_INTERNET,
    TIME_LIMIT_KINDS,
    TIME_LIMIT_MAX_MINUTES,
    TIMER_PRESETS,
    TIMER_PRESETS_BY_KEY,
    TIMER_PRESETS_BY_LABEL,
    TargetKind,
)
from .manager import FirewallaControlManager
from .model import (
    SOURCE_GROUP,
    SOURCE_USER,
    BlockState,
    ControlTarget,
    TimeLimitState,
)
from .options import ControlOptions, get_control_options
from .vpn import VpnClient

_KIND_MODEL = {
    TargetKind.DEVICE: "Device",
    TargetKind.GROUP: "Group",
    TargetKind.USER: "User",
    TargetKind.NETWORK: "Network",
}


def control_manager_for(entry: FirewallaConfigEntry) -> FirewallaControlManager:
    """Return the entry's control manager, which setup always creates."""
    manager = entry.runtime_data.control_manager
    if manager is None:
        raise RuntimeError("Firewalla controls are used before setup finished")
    return manager


def app_usage_for(entry: FirewallaConfigEntry) -> FirewallaAppUsage:
    """Return the entry's app usage, which setup always creates."""
    app_usage = entry.runtime_data.app_usage
    if app_usage is None:
        raise RuntimeError("Firewalla app usage is used before setup finished")
    return app_usage


def selected_targets(
    manager: FirewallaControlManager, options: ControlOptions
) -> list[ControlTarget]:
    """Return the targets the user picked, in app order."""
    snapshot = manager.snapshot
    picked: list[ControlTarget] = []
    for kind, ids, enabled in (
        (TargetKind.BOX, ("box",), options.box),
        (TargetKind.NETWORK, options.networks, True),
        (TargetKind.GROUP, options.groups, True),
        (TargetKind.USER, options.users, True),
        (TargetKind.DEVICE, options.devices, True),
    ):
        if not enabled:
            continue
        for target_id in ids:
            target = snapshot.find(kind, target_id)
            if target is not None:
                picked.append(target)
    return picked


def build_control_switches(
    entry: FirewallaConfigEntry,
) -> list[SwitchEntity]:
    """Return every control switch for the picked targets."""
    manager = control_manager_for(entry)
    options = get_control_options(entry.options)
    entities: list[SwitchEntity] = []
    for target in selected_targets(manager, options):
        for tile in BLOCK_TILES:
            if tile.key in options.tiles and tile.key in target.tiles:
                entities.append(FirewallaBlockSwitch(entry, target, tile.key))
        for app_id in options.apps:
            entities.append(FirewallaBlockSwitch(entry, target, f"app:{app_id}"))
        entities.extend(
            build_app_switches(entry, target, app_usage_for(entry).apps(target))
        )
        for toggle in POLICY_TOGGLES:
            if toggle.key in options.toggles and toggle.key in target.toggles:
                entities.append(FirewallaToggleSwitch(entry, target, toggle.key))
        entities.extend(
            build_limit_switches(
                entry, [(target, key) for key in _limit_keys(entry, target)]
            )
        )
        if target.kind is TargetKind.BOX:
            entities.extend(
                FirewallaVpnClientSwitch(entry, target, client.profile_id)
                for client in manager.vpn_clients
            )
    return entities


def build_app_switches(
    entry: FirewallaConfigEntry, target: ControlTarget, app_ids: list[str]
) -> list[SwitchEntity]:
    """Return the block switches of apps found on a target."""
    picked = get_control_options(entry.options).apps
    return [
        FirewallaBlockSwitch(entry, target, f"app:{app_id}")
        for app_id in app_ids
        if app_id not in picked
    ]


def build_app_sensors(
    entry: FirewallaConfigEntry, target: ControlTarget, app_ids: list[str]
) -> list[SensorEntity]:
    """Return the used-today sensors of apps found on a target."""
    return [FirewallaAppUsedSensor(entry, target, app_id) for app_id in app_ids]


def build_limit_switches(
    entry: FirewallaConfigEntry, limits: list[tuple[ControlTarget, str]]
) -> list[SwitchEntity]:
    """Return the pause switch of each time limit."""
    return [FirewallaTimeLimitSwitch(entry, target, key) for target, key in limits]


def build_limit_numbers(
    entry: FirewallaConfigEntry, limits: list[tuple[ControlTarget, str]]
) -> list[NumberEntity]:
    """Return the daily-limit number of each time limit."""
    return [FirewallaTimeLimitNumber(entry, target, key) for target, key in limits]


def build_limit_sensors(
    entry: FirewallaConfigEntry, limits: list[tuple[ControlTarget, str]]
) -> list[SensorEntity]:
    """Return the time-used-today sensor of each time limit."""
    return [FirewallaTimeUsedSensor(entry, target, key) for target, key in limits]


def build_limit_buttons(
    entry: FirewallaConfigEntry, limits: list[tuple[ControlTarget, str]]
) -> list[ButtonEntity]:
    """Return the extra-time buttons of each time limit."""
    return [
        FirewallaExtraTimeButton(entry, target, key, minutes)
        for target, key in limits
        for minutes in TIME_LIMIT_EXTRA_BUTTON_MINUTES
    ]


def _limit_keys(entry: FirewallaConfigEntry, target: ControlTarget) -> list[str]:
    """Return the time limits that get entities on this target."""
    if target.kind not in TIME_LIMIT_KINDS:
        return []
    picked = get_control_options(entry.options).time_limits
    return [
        *(key for key in picked if key),
        *(key for key in app_usage_for(entry).limits(target) if key not in picked),
    ]


def _limit_pairs(entry: FirewallaConfigEntry) -> list[tuple[ControlTarget, str]]:
    manager = control_manager_for(entry)
    options = get_control_options(entry.options)
    return [
        (target, key)
        for target in selected_targets(manager, options)
        for key in _limit_keys(entry, target)
    ]


def build_control_numbers(entry: FirewallaConfigEntry) -> list[NumberEntity]:
    """Return daily-limit numbers, and the data plan numbers on the box."""
    numbers = build_limit_numbers(entry, _limit_pairs(entry))
    box = _picked_box(entry)
    if box is not None:
        numbers.extend(
            FirewallaDataPlanNumber(entry, box, kind) for kind in ("total", "reset_day")
        )
    return numbers


def _picked_box(entry: FirewallaConfigEntry) -> ControlTarget | None:
    manager = control_manager_for(entry)
    options = get_control_options(entry.options)
    return next(
        (t for t in selected_targets(manager, options) if t.kind is TargetKind.BOX),
        None,
    )


def build_control_sensors(entry: FirewallaConfigEntry) -> list[SensorEntity]:
    """Return time and app used-today sensors, and the Scan results on the box."""
    sensors = build_limit_sensors(entry, _limit_pairs(entry))
    app_usage = app_usage_for(entry)
    for target in selected_targets(
        control_manager_for(entry), get_control_options(entry.options)
    ):
        sensors.extend(build_app_sensors(entry, target, app_usage.apps(target)))
    box = _picked_box(entry)
    if box is not None:
        sensors.extend(FirewallaScanSensor(entry, box, kind) for kind in _SCAN_SENSORS)
        sensors.append(FirewallaDataPlanUsedSensor(entry, box))
    return sensors


def build_control_buttons(entry: FirewallaConfigEntry) -> list[ButtonEntity]:
    """Return extra-time buttons, and the Scan buttons on the box."""
    buttons = build_limit_buttons(entry, _limit_pairs(entry))
    box = _picked_box(entry)
    if box is not None:
        buttons.extend(FirewallaScanButton(entry, box, kind) for kind in _SCAN_BUTTONS)
    return buttons


def build_control_selects(entry: FirewallaConfigEntry) -> list[SelectEntity]:
    """Return a block-timer select per picked target, and its VPN choice."""
    manager = control_manager_for(entry)
    options = get_control_options(entry.options)
    selects: list[SelectEntity] = []
    for target in selected_targets(manager, options):
        selects.append(FirewallaTimerSelect(entry, target))
        if target.kind is not TargetKind.BOX and manager.vpn_clients:
            selects.append(FirewallaVpnSelect(entry, target))
    return selects


class FirewallaControlEntity(FirewallaEntity):
    """Base for entities bound to one control target."""

    def __init__(self, entry: FirewallaConfigEntry, target: ControlTarget) -> None:
        """Initialize the entity."""
        super().__init__(entry, entry.runtime_data.coordinator)
        self._target_key = target.unique_key
        self._target_kind = target.kind
        self._target_name = target.name
        self._target_mac = target.mac

    @property
    def control_manager(self) -> FirewallaControlManager:
        """Return the entry's control manager."""
        return control_manager_for(self._entry)

    @property
    def control_target(self) -> ControlTarget | None:
        """Return the live target, if the box still reports it."""
        return self.control_manager.target(self._target_key)

    @property
    def available(self) -> bool:
        """Return whether the target still exists."""
        return super().available and self.control_target is not None

    def _base_unique_id(self) -> str:
        box = self._entry.unique_id or self._entry.entry_id
        return f"{box}_control_{self._target_key}"

    @property
    def device_info(self) -> DeviceInfo:
        """Attach box controls to the box and the rest to their own device."""
        target = self.control_target
        return target_device_info(
            self.hass,
            self._entry,
            kind=self._target_kind,
            target_key=self._target_key,
            mac=self._target_mac,
            name=target.name if target else self._target_name,
        )


def target_device_info(
    hass: HomeAssistant,
    entry: FirewallaConfigEntry,
    *,
    kind: TargetKind,
    target_key: str,
    mac: str | None,
    name: str,
) -> DeviceInfo:
    """Return the Home Assistant device of one device, group, user or network.

    A device's controls, its tracker and its watched sensor share one device,
    found by MAC; a user's controls and its watched usage sensor share another.
    """
    integration = entry.runtime_data.integration_manager
    if kind is TargetKind.BOX:
        return integration.build_device_info()
    if kind is TargetKind.DEVICE and mac:
        identifier = integration.build_tracked_client_device_identifier(mac)
    else:
        box = entry.unique_id or entry.entry_id
        identifier = (DOMAIN, f"{box}_control_{target_key}")
    primary = integration.build_primary_device_identifier()
    router = dr.async_get(hass).async_get_device(identifiers={primary})
    info = DeviceInfo(
        identifiers={identifier},
        name=name,
        manufacturer="Firewalla",
        model=_KIND_MODEL.get(kind, "Target"),
    )
    if router is None:
        return info
    # Core 2026.8 renamed `via_device`; the helper picks the running name.
    return cast(DeviceInfo, {**info, **via_device_kwargs(router.id, primary)})


class FirewallaBlockSwitch(FirewallaControlEntity, FirewallaCommandSwitch):
    """One block tile or app block, like the app's round buttons."""

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, block_key: str
    ) -> None:
        """Initialize the switch."""
        super().__init__(entry, target)
        self._block_key = block_key
        if block_key.startswith("app:"):
            app_id = block_key[4:]
            label = control_manager_for(entry).snapshot.apps.get(
                app_id, app_id.replace("_", " ").title()
            )
            self._attr_icon = APP_ICONS.get(app_id, "mdi:application-outline")
            self._attr_unique_id = f"{self._base_unique_id()}_app_{app_id}"
        else:
            tile = BLOCK_TILES_BY_KEY[block_key]
            label = tile.label
            self._attr_icon = tile.icon
            self._attr_unique_id = f"{self._base_unique_id()}_block_{block_key}"
        self._attr_name = f"Block {label}"

    def _state(self) -> BlockState | None:
        target = self.control_target
        if target is None:
            return None
        if self._block_key.startswith("app:"):
            # An app the box counts but no rule names is not blocked.
            return target.apps.get(self._block_key[4:], BlockState())
        return target.tiles.get(self._block_key)

    @property
    def live_is_on(self) -> bool | None:
        """Return whether the block is on."""
        state = self._state()
        return None if state is None else state.blocked

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return when a timed block ends and where it comes from."""
        state = self._state()
        if state is None:
            return {}
        ends = (
            datetime.fromtimestamp(state.ends_at, UTC).isoformat()
            if state.ends_at
            else None
        )
        return {
            "status": state.label,
            "ends_at": ends,
            "inherited_from_group": state.source in (SOURCE_GROUP, SOURCE_USER),
            "source": state.source,
            "scheduled": state.scheduled,
            "rule_ids": state.rule_ids,
            "next_block_timer": TIMER_PRESETS_BY_KEY[
                self.control_manager.timer_choice(self._target_key)
            ].label,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Block, for as long as the target's timer select says."""
        await self._async_command(
            True,
            lambda: self.control_manager.async_block(self._target_key, self._block_key),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Unblock."""
        await self._async_command(
            False,
            lambda: self.control_manager.async_unblock(
                self._target_key, self._block_key
            ),
        )


class FirewallaAppUsedSensor(FirewallaControlEntity, SensorEntity):
    """Minutes a device or user spent in one app today."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, app_id: str
    ) -> None:
        """Initialize the sensor."""
        super().__init__(entry, target)
        self._app_id = app_id
        label = control_manager_for(entry).snapshot.apps.get(
            app_id, app_id.replace("_", " ").title()
        )
        self._attr_name = f"{label} used today"
        self._attr_icon = APP_ICONS.get(app_id, "mdi:application-outline")
        self._attr_unique_id = f"{self._base_unique_id()}_app_{app_id}_used"

    async def async_added_to_hass(self) -> None:
        """Follow device minutes, which are read apart from the box's updates."""
        await super().async_added_to_hass()
        self.async_on_remove(
            app_usage_for(self._entry).add_usage_listener(self.async_write_ha_state)
        )

    @property
    def native_value(self) -> int | None:
        """Return today's minutes; unknown until the box was asked."""
        target = self.control_target
        minutes = app_usage_for(self._entry).minutes(target) if target else None
        return None if minutes is None else minutes.get(self._app_id, 0)


class FirewallaToggleSwitch(FirewallaControlEntity, FirewallaCommandSwitch):
    """One policy toggle: Ad Block, Safe Search, Emergency Access ..."""

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, toggle_key: str
    ) -> None:
        """Initialize the switch."""
        super().__init__(entry, target)
        toggle = POLICY_TOGGLES_BY_KEY[toggle_key]
        self._toggle_key = toggle_key
        self._attr_name = toggle.label
        self._attr_icon = toggle.icon
        self._attr_unique_id = f"{self._base_unique_id()}_toggle_{toggle_key}"
        if toggle_key in ("monitoring", "rules_active"):
            self._attr_entity_category = EntityCategory.CONFIG

    @property
    def live_is_on(self) -> bool | None:
        """Return whether the toggle is on."""
        target = self.control_target
        return None if target is None else target.toggles.get(self._toggle_key)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return where the state comes from, and when Emergency Access ends."""
        target = self.control_target
        if target is None:
            return {}
        attributes: dict[str, Any] = {}
        if POLICY_TOGGLES_BY_KEY[self._toggle_key].inherits:
            # "own", or inherited from a "group", the "network" or the "box".
            attributes["source"] = target.toggle_sources.get(self._toggle_key, "own")
            if self._toggle_key in target.all_devices:
                # The box policy: on for every device ("Apply To: All Devices").
                attributes["all_devices"] = target.all_devices[self._toggle_key]
        if self._toggle_key == "emergency_access" and target.emergency_until:
            attributes["ends_at"] = datetime.fromtimestamp(
                target.emergency_until, UTC
            ).isoformat()
        return attributes

    def _timer_minutes(self) -> int | None:
        return TIMER_PRESETS_BY_KEY[
            self.control_manager.timer_choice(self._target_key)
        ].minutes

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the toggle on (Emergency Access honours the timer)."""
        await self._async_command(
            True,
            lambda: self.control_manager.async_set_toggle(
                self._target_key,
                self._toggle_key,
                True,
                minutes=self._timer_minutes()
                if self._toggle_key == "emergency_access"
                else None,
            ),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the toggle off (pausing rules honours the timer)."""
        await self._async_command(
            False,
            lambda: self.control_manager.async_set_toggle(
                self._target_key,
                self._toggle_key,
                False,
                minutes=self._timer_minutes()
                if self._toggle_key == "rules_active"
                else None,
            ),
        )


class FirewallaVpnClientSwitch(FirewallaControlEntity, FirewallaCommandSwitch):
    """One VPN client profile, like its switch on the app's VPN Client page."""

    _attr_icon = "mdi:vpn"

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, profile_id: str
    ) -> None:
        """Initialize the switch."""
        super().__init__(entry, target)
        self._profile_id = profile_id
        client = self._client()
        self._attr_name = f"VPN client {client.name if client else profile_id}"
        self._attr_unique_id = f"{self._base_unique_id()}_vpn_client_{profile_id}"

    def _client(self) -> VpnClient | None:
        return next(
            (
                c
                for c in self.control_manager.vpn_clients
                if c.profile_id == self._profile_id
            ),
            None,
        )

    @property
    def available(self) -> bool:
        """Return whether the profile is still on the box."""
        return super().available and self._client() is not None

    @property
    def live_is_on(self) -> bool | None:
        """Return whether the client is turned on."""
        client = self._client()
        return None if client is None else client.enabled

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the link state as the app shows it."""
        client = self._client()
        if client is None:
            return {}
        return {
            "type": client.vpn_type,
            "connected": client.connected,
            "internet": client.internet,
            "route_exit": client.exit_id,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Connect the client."""
        await self._async_command(
            True,
            lambda: self.control_manager.async_set_vpn_client(self._profile_id, True),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disconnect the client."""
        await self._async_command(
            False,
            lambda: self.control_manager.async_set_vpn_client(self._profile_id, False),
        )


_NO_VPN = "Off"


class FirewallaVpnSelect(
    FirewallaControlEntity, FirewallaCommandEntity[str], SelectEntity
):
    """Which VPN client a device, group, user or network goes through."""

    _attr_icon = "mdi:vpn"
    _attr_name = "VPN client"

    def __init__(self, entry: FirewallaConfigEntry, target: ControlTarget) -> None:
        """Initialize the select."""
        super().__init__(entry, target)
        self._attr_unique_id = f"{self._base_unique_id()}_vpn_client"

    @property
    def options(self) -> list[str]:
        """Return Off and each client's name."""
        return [_NO_VPN, *(c.name for c in self.control_manager.vpn_clients)]

    @property
    def current_option(self) -> str | None:
        """Return the client in use, or Off.

        A client that is turned off carries nothing, so it shows as Off. Home
        Assistant also ignores picking the option already shown, which would
        leave no way to connect it from here.
        """
        if self._commanded is not None:
            return self._commanded
        if self.control_target is None:
            return None
        profile = self.control_manager.target_vpn(self._target_key)
        for client in self.control_manager.vpn_clients:
            if client.profile_id == profile:
                return client.name if client.enabled else _NO_VPN
        return _NO_VPN if profile is None else profile

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the client the box keeps for this target, and its link."""
        if self.control_target is None:
            return {}
        profile = self.control_manager.target_vpn(self._target_key)
        for client in self.control_manager.vpn_clients:
            if client.profile_id == profile:
                return {"assigned": client.name, "connected": client.connected}
        return {"assigned": profile, "connected": False}

    async def async_select_option(self, option: str) -> None:
        """Send the target through a client, or stop."""
        await self._async_command(
            option,
            lambda: self.control_manager.async_set_target_vpn(
                self._target_key, None if option == _NO_VPN else option
            ),
        )


class FirewallaTimerSelect(FirewallaControlEntity, SelectEntity, RestoreEntity):
    """How long the next block from Home Assistant lasts."""

    _attr_icon = "mdi:timer-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_name = "Block timer"

    def __init__(self, entry: FirewallaConfigEntry, target: ControlTarget) -> None:
        """Initialize the select."""
        super().__init__(entry, target)
        self._attr_unique_id = f"{self._base_unique_id()}_block_timer"
        self._attr_options = [preset.label for preset in TIMER_PRESETS]

    async def async_added_to_hass(self) -> None:
        """Restore the last timer and follow changes made from the panel."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in TIMER_PRESETS_BY_LABEL:
            self.control_manager.set_timer_choice(
                self._target_key, TIMER_PRESETS_BY_LABEL[last.state].key
            )
        self.async_on_remove(
            self.control_manager.add_listener(self.async_write_ha_state)
        )

    @property
    def current_option(self) -> str:
        """Return the timer label."""
        return TIMER_PRESETS_BY_KEY[
            self.control_manager.timer_choice(self._target_key)
        ].label

    async def async_select_option(self, option: str) -> None:
        """Pick the timer for the next block."""
        self.control_manager.set_timer_choice(
            self._target_key, TIMER_PRESETS_BY_LABEL[option].key
        )


class FirewallaTimeLimitEntity(FirewallaControlEntity):
    """Base for the entities of one daily time limit."""

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, limit_key: str
    ) -> None:
        """Initialize the entity."""
        super().__init__(entry, target)
        self._limit_key = limit_key
        if limit_key == TIME_LIMIT_INTERNET:
            self._limit_label = "Internet"
            self._attr_icon = "mdi:web-clock"
        else:
            apps = control_manager_for(entry).snapshot.apps
            self._limit_label = " + ".join(
                apps.get(app_id, app_id.replace("_", " ").title())
                for app_id in limit_key.split("+")
            )
            self._attr_icon = APP_ICONS.get(limit_key, "mdi:timer-sand")
        self._unique_base = (
            f"{self._base_unique_id()}_limit_{limit_key.replace('+', '_')}"
        )

    def _limit(self) -> TimeLimitState | None:
        target = self.control_target
        return None if target is None else target.time_limits.get(self._limit_key)

    def _limit_attributes(self) -> dict[str, Any]:
        limit = self._limit()
        if limit is None:
            return {"limit_set": False}
        now = time.time()
        return {
            "limit_set": True,
            "daily_limit_minutes": limit.quota,
            "used_minutes": limit.used,
            "remaining_minutes": limit.remaining(now),
            "extra_minutes": limit.extra_active(now),
            "limit_reached": limit.reached(now),
            "paused": limit.paused,
            "inherited_from_group": limit.source in (SOURCE_GROUP, SOURCE_USER),
            "source": limit.source,
            "rule_id": limit.rule_id,
        }


class FirewallaTimeLimitNumber(FirewallaTimeLimitEntity, NumberEntity):
    """The daily limit in minutes; 0 means no limit."""

    _attr_native_min_value = 0
    _attr_native_max_value = TIME_LIMIT_MAX_MINUTES
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, limit_key: str
    ) -> None:
        """Initialize the number."""
        super().__init__(entry, target, limit_key)
        self._attr_name = f"{self._limit_label} daily limit"
        self._attr_unique_id = f"{self._unique_base}_quota"

    @property
    def native_value(self) -> float | None:
        """Return the daily limit, or 0 when there is none."""
        if self.control_target is None:
            return None
        limit = self._limit()
        return float(limit.quota) if limit is not None else 0.0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return today's usage next to the limit."""
        return self._limit_attributes()

    async def async_set_native_value(self, value: float) -> None:
        """Set the daily limit; 0 removes it."""
        await self.control_manager.async_set_time_limit(
            self._target_key, self._limit_key, int(value)
        )


class FirewallaTimeUsedSensor(FirewallaTimeLimitEntity, SensorEntity):
    """Time used today against the limit, shown as HH:MM:SS.

    The state is text so the dashboard shows `01:03:00` rather than `63m`;
    `minutes_used` keeps the number for automations and templates.
    """

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, limit_key: str
    ) -> None:
        """Initialize the sensor."""
        super().__init__(entry, target, limit_key)
        self._attr_name = f"{self._limit_label} time used today"
        self._attr_unique_id = f"{self._unique_base}_used"
        self._attr_icon = "mdi:timer-sand"

    @property
    def native_value(self) -> str | None:
        """Return the time used today; unknown while no limit is set."""
        limit = self._limit()
        return None if limit is None else _hms(limit.used)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the minutes used, the limit and what is left."""
        limit = self._limit()
        used = {"minutes_used": limit.used} if limit is not None else {}
        return {**used, **self._limit_attributes()}


def _hms(minutes: float | None) -> str:
    """Format minutes as HH:MM:SS, e.g. 63 -> 01:03:00."""
    total = max(0, round((minutes or 0) * 60))
    hours, rest = divmod(total, 3600)
    return f"{hours:02d}:{rest // 60:02d}:{rest % 60:02d}"


class FirewallaTimeLimitSwitch(FirewallaTimeLimitEntity, FirewallaCommandSwitch):
    """Whether the limit is on; off pauses it, like the app's Pause."""

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, limit_key: str
    ) -> None:
        """Initialize the switch."""
        super().__init__(entry, target, limit_key)
        self._attr_name = f"{self._limit_label} time limit"
        self._attr_unique_id = f"{self._unique_base}_active"

    @property
    def live_is_on(self) -> bool | None:
        """Return whether a limit is set and not paused."""
        if self.control_target is None:
            return None
        limit = self._limit()
        return limit is not None and not limit.paused

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return today's usage."""
        return self._limit_attributes()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Resume the limit, or set a 1-hour one if there is none yet."""
        await self._async_command(True, self._async_resume)

    async def _async_resume(self) -> None:
        target = self.control_target
        own = (
            None
            if target is None
            else self.control_manager.own_time_limit(target, self._limit_key)
        )
        if own is None:
            await self.control_manager.async_set_time_limit(
                self._target_key, self._limit_key, TIME_LIMIT_DEFAULT_MINUTES
            )
        else:
            await self.control_manager.async_set_time_limit(
                self._target_key, self._limit_key, None, paused=False
            )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Pause the limit."""
        await self._async_command(
            False,
            lambda: self.control_manager.async_set_time_limit(
                self._target_key, self._limit_key, None, paused=True
            ),
        )


class FirewallaExtraTimeButton(FirewallaTimeLimitEntity, ButtonEntity):
    """Give 15 minutes, 30 minutes or 1 hour more today."""

    def __init__(
        self,
        entry: FirewallaConfigEntry,
        target: ControlTarget,
        limit_key: str,
        minutes: int,
    ) -> None:
        """Initialize the button."""
        super().__init__(entry, target, limit_key)
        self._minutes = minutes
        amount = "1 hour" if minutes == 60 else f"{minutes} minutes"
        self._attr_name = f"{self._limit_label} extra {amount}"
        # The 30-minute button came first and keeps its id.
        suffix = "" if minutes == 30 else f"_{minutes}"
        self._attr_unique_id = f"{self._unique_base}_extra{suffix}"
        self._attr_icon = "mdi:timer-plus-outline"

    async def async_press(self) -> None:
        """Add the extra time."""
        await self.control_manager.async_add_extra_time(
            self._target_key, self._limit_key, self._minutes
        )


# --- Scan page ------------------------------------------------------------------

_SCAN_BUTTONS: dict[str, tuple[str, str]] = {
    "open_ports": ("Scan open ports", "mdi:lan-connect"),
    "vulnerabilities": ("Scan system vulnerabilities", "mdi:shield-search"),
}
_SCAN_SENSORS: dict[str, tuple[str, str]] = {
    "open_ports": ("Open ports from Internet", "mdi:lan-connect"),
    "vulnerabilities": ("Vulnerabilities found", "mdi:shield-alert"),
}


class FirewallaScanButton(FirewallaControlEntity, ButtonEntity):
    """The app's Scan Open Ports and Scan System Vulnerabilities buttons."""

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, kind: str
    ) -> None:
        """Initialize the button."""
        super().__init__(entry, target)
        self._kind = kind
        self._attr_name, self._attr_icon = _SCAN_BUTTONS[kind]
        self._attr_unique_id = f"{self._base_unique_id()}_scan_{kind}"

    async def async_press(self) -> None:
        """Start the scan."""
        if self._kind == "open_ports":
            await self.control_manager.async_scan_open_ports()
        else:
            await self.control_manager.async_scan_vulnerabilities()


class FirewallaScanSensor(FirewallaControlEntity, SensorEntity):
    """How many open ports or weak passwords the last scan found."""

    _attr_native_unit_of_measurement = None

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, kind: str
    ) -> None:
        """Initialize the sensor."""
        super().__init__(entry, target)
        self._kind = kind
        self._attr_name, self._attr_icon = _SCAN_SENSORS[kind]
        self._attr_unique_id = f"{self._base_unique_id()}_scan_result_{kind}"

    async def async_added_to_hass(self) -> None:
        """Follow scan results and fetch them once (they are not in init)."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.control_manager.add_listener(self.async_write_ha_state)
        )
        if self._kind == "open_ports":
            self.hass.async_create_task(self._async_first_fetch())

    async def _async_first_fetch(self) -> None:
        try:
            await self.control_manager.async_refresh_scans()
        except Exception as err:
            LOGGER.debug("Could not fetch Firewalla scan results: %s", err)

    def _result(self) -> dict[str, Any] | None:
        key = "external" if self._kind == "open_ports" else "vulnerabilities"
        result = self.control_manager.scan_results.get(key)
        return result if isinstance(result, dict) else None

    @property
    def native_value(self) -> int | None:
        """Return the number found by the last scan."""
        result = self._result()
        if result is None:
            return None
        if self._kind == "open_ports":
            return int(result.get("open_ports") or 0)
        return len(result.get("findings") or [])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what was found (never passwords)."""
        result = self._result()
        if result is None:
            return {}
        if self._kind == "open_ports":
            return {
                "ports": [
                    {**port, "wan": wan["name"]}
                    for wan in result.get("wans") or []
                    for port in wan.get("ports") or []
                ],
                "scanning": any(w.get("scanning") for w in result.get("wans") or []),
            }
        return {
            "findings": result.get("findings") or [],
            "scanning": bool(result.get("scanning")),
            "last_scan": result.get("last_scan"),
            "devices_scanned": result.get("devices_scanned"),
        }


# --- Data Usage: the monthly data plan ------------------------------------------


class FirewallaDataPlanNumber(FirewallaControlEntity, NumberEntity):
    """The app's Data Plan size (GB) and Reset Date."""

    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, entry: FirewallaConfigEntry, target: ControlTarget, kind: str
    ) -> None:
        """Initialize the number."""
        super().__init__(entry, target)
        self._kind = kind
        self._attr_unique_id = f"{self._base_unique_id()}_data_plan_{kind}"
        self._attr_native_min_value = 1
        self._attr_native_step = 1
        if kind == "total":
            self._attr_name = "Data plan"
            self._attr_icon = "mdi:chart-donut"
            self._attr_native_unit_of_measurement = "GB"
            self._attr_native_max_value = 1_000_000
        else:
            self._attr_name = "Data plan reset day"
            self._attr_icon = "mdi:calendar-refresh"
            self._attr_native_max_value = 31

    @property
    def native_value(self) -> float | None:
        """Return the plan size in GB, or the day of the month it resets."""
        plan = self.control_manager.data_plan
        if self._kind == "total":
            total = plan.get("total")
            return round(total / 1000**3, 2) if total else None
        day = plan.get("reset_day")
        return float(day) if day else None

    async def async_set_native_value(self, value: float) -> None:
        """Write the data plan."""
        if self._kind == "total":
            await self.control_manager.async_set_data_plan(total_gb=value)
        else:
            await self.control_manager.async_set_data_plan(reset_day=int(value))


def _gb(value: Any) -> float | None:
    return round(value / 1000**3, 2) if isinstance(value, int | float) else None


class FirewallaDataPlanUsedSensor(FirewallaControlEntity, SensorEntity):
    """How much of the monthly data plan this cycle has used."""

    _attr_icon = "mdi:chart-donut"
    _attr_native_unit_of_measurement = "%"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, entry: FirewallaConfigEntry, target: ControlTarget) -> None:
        """Initialize the sensor."""
        super().__init__(entry, target)
        self._attr_name = "Data plan used"
        self._attr_unique_id = f"{self._base_unique_id()}_data_plan_used"

    @property
    def native_value(self) -> float | None:
        """Return the share of the plan used this cycle."""
        plan = self.control_manager.data_plan
        if not plan.get("total") or plan.get("used") is None:
            return None
        return round(float(plan["used"]) / float(plan["total"]) * 100, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the plan and the cycle in GB."""
        plan = self.control_manager.data_plan
        end = plan.get("cycle_end")
        return {
            "used_gb": _gb(plan.get("used")),
            "plan_gb": _gb(plan.get("total")),
            "reset_day": plan.get("reset_day"),
            "cycle_end": datetime.fromtimestamp(end, UTC).isoformat() if end else None,
        }
