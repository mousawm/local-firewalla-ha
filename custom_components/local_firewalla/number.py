"""Number entities for Local Firewalla: daily time limits in minutes."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .controls.entities import build_control_numbers
from .coordinator import FirewallaConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: FirewallaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the time-limit numbers from a config entry."""
    del _hass
    async_add_entities(build_control_numbers(entry))
