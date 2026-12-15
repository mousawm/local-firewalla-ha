"""Select entities for Local Firewalla: the per-target block timer."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .controls.entities import build_control_selects
from .coordinator import FirewallaConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: FirewallaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the block-timer selects from a config entry."""
    del _hass
    async_add_entities(build_control_selects(entry))
