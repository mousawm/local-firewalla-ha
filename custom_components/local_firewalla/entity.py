"""Shared entity primitives for Local Firewalla."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTR_ACTIVITY_REFERENCE_AT,
    ATTR_ACTIVITY_REFERENCE_AT_TIMESTAMP,
    ATTR_INTEGRATION,
    ATTR_ONLINE_WINDOW_SECONDS,
    ATTR_PURPOSE,
    DOMAIN,
)
from .coordinator import FirewallaConfigEntry, FirewallaDataUpdateCoordinator
from .managers import (
    FirewallaAlarmManager,
    FirewallaHostManager,
    FirewallaIntegrationManager,
    FirewallaRuleManager,
    FirewallaUserManager,
    FirewallaWirelessManager,
)
from .models import (
    FirewallaSpeedTestResult,
    FirewallaSystemInfo,
    FirewallaSystemStatus,
    FirewallaWatchedUser,
)
from .utils.values import iso_instant


class FirewallaEntity(CoordinatorEntity[FirewallaDataUpdateCoordinator]):
    """Shared base entity for Local Firewalla platforms."""

    _attr_has_entity_name = True

    def __init__(
        self,
        entry: FirewallaConfigEntry,
        coordinator: FirewallaDataUpdateCoordinator,
    ) -> None:
        """Initialize the shared entity state."""
        super().__init__(coordinator)
        self._entry = entry

    @property
    def integration_manager(self) -> FirewallaIntegrationManager:
        """Return the entry-scoped integration manager."""
        return self._entry.runtime_data.integration_manager

    @property
    def alarm_manager(self) -> FirewallaAlarmManager:
        """Return the entry-scoped alarm manager."""
        return self._entry.runtime_data.alarm_manager

    @property
    def host_manager(self) -> FirewallaHostManager:
        """Return the entry-scoped host manager."""
        return self._entry.runtime_data.host_manager

    @property
    def rule_manager(self) -> FirewallaRuleManager:
        """Return the entry-scoped rule manager."""
        return self._entry.runtime_data.rule_manager

    @property
    def wireless_manager(self) -> FirewallaWirelessManager:
        """Return the entry-scoped wireless manager."""
        return self._entry.runtime_data.wireless_manager

    @property
    def user_manager(self) -> FirewallaUserManager:
        """Return the entry-scoped user manager."""
        return self._entry.runtime_data.user_manager

    @property
    def system_info(self) -> FirewallaSystemInfo:
        """Return the shaped appliance identity view."""
        return self.integration_manager.system_info

    @property
    def system_status(self) -> FirewallaSystemStatus | None:
        """Return the shaped appliance status view."""
        return self.integration_manager.system_status

    @property
    def latest_speed_test(self) -> FirewallaSpeedTestResult | None:
        """Return the shaped latest speed-test view."""
        return self.integration_manager.latest_speed_test

    def get_watched_user(self, user_id: str) -> FirewallaWatchedUser | None:
        """Return one manager-owned watched-user view."""
        return self.user_manager.get_user(user_id)

    @property
    def device_info(self) -> DeviceInfo:
        """Return the shared license-anchored device information."""
        return self.integration_manager.build_device_info()

    @property
    def available(self) -> bool:
        """Return coordinator-backed availability for Firewalla entities."""
        return super().available and self.coordinator.data is not None

    def build_state_attributes(
        self,
        purpose: str,
        *,
        purpose_key: str = ATTR_PURPOSE,
    ) -> dict[str, object]:
        """Return the common identifying state attributes for one entity."""
        return {
            purpose_key: purpose,
            ATTR_INTEGRATION: DOMAIN,
        }

    def build_activity_basis_attributes(self) -> dict[str, object]:
        """Return the frame this entity's connectivity values are measured in.

        A connectivity boolean is derived -- ``reference - last_active <=
        window`` -- so it is only checkable by a reader who has all three
        inputs. Without them the reader has a claim, not data, and can only
        compare against wall clock, which disagrees with the entity whenever the
        reference is not now.

        Rendered here rather than per platform so the three keys cannot drift
        apart, and so every surface that publishes the boolean publishes the
        same frame.
        """
        basis = self.host_manager.activity_basis()
        return {
            ATTR_ACTIVITY_REFERENCE_AT: iso_instant(basis.reference_at),
            ATTR_ACTIVITY_REFERENCE_AT_TIMESTAMP: basis.reference_at,
            ATTR_ONLINE_WINDOW_SECONDS: basis.window_seconds,
        }


class FirewallaCommandEntity[StateT](FirewallaEntity):
    """An entity that shows what was asked for while the box catches up.

    A write is followed by a full read of the box, which takes seconds and is
    held back by the refresh cooldown when another one just ran. Until a read
    that started after the write comes in, the entity shows the commanded state;
    from then on the box's own state wins. A failed command drops it at once.
    """

    def __init__(
        self,
        entry: FirewallaConfigEntry,
        coordinator: FirewallaDataUpdateCoordinator,
    ) -> None:
        """Initialize the command state."""
        super().__init__(entry, coordinator)
        self._commanded: StateT | None = None
        self._commands_running = 0
        self._command_lock = asyncio.Lock()
        # The last read that is too old to confirm the finished command.
        self._unconfirmed_since: int | None = None

    async def _async_command(
        self, wanted: StateT, command: Callable[[], Awaitable[None]]
    ) -> None:
        """Show `wanted` right away, then run the command that makes it so."""
        self._commanded = wanted
        self._commands_running += 1
        self.async_write_ha_state()
        succeeded = False
        try:
            async with self._command_lock:
                if self._unconfirmed_since is not None:
                    # Commands act on what the box reported, such as the rules
                    # an unblock deletes, so read what the last one changed.
                    await self.coordinator.async_refresh()
                    if not self.coordinator.last_update_success:
                        raise HomeAssistantError(str(self.coordinator.last_exception))
                await command()
                self._unconfirmed_since = self.coordinator.last_refresh_request
                succeeded = True
        finally:
            self._commands_running -= 1
            if not succeeded and not self._commands_running:
                self._commanded = None
            self._settle_command()
            # The entry can be reloaded while a command waits for the box.
            if self.hass is not None:
                self.async_write_ha_state()

    @callback
    def _settle_command(self) -> None:
        """Hand the state back to the box once it was read after the write."""
        if (
            self._unconfirmed_since is not None
            and self.coordinator.last_completed_read > self._unconfirmed_since
        ):
            self._unconfirmed_since = None
        if self._unconfirmed_since is None and not self._commands_running:
            self._commanded = None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Settle the last command before writing the refreshed state."""
        self._settle_command()
        super()._handle_coordinator_update()


class FirewallaCommandSwitch(FirewallaCommandEntity[bool], SwitchEntity):
    """A switch that shows what was asked for while the box catches up."""

    @property
    def live_is_on(self) -> bool | None:
        """Return the state the box last reported."""
        raise NotImplementedError

    @property
    def is_on(self) -> bool | None:
        """Return the commanded state until the box confirms or refutes it."""
        return self.live_is_on if self._commanded is None else self._commanded
