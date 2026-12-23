"""Keep the entity registry in step with the picked control targets."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from ..const import DOMAIN
from ..coordinator import FirewallaConfigEntry
from .entities import (
    build_control_buttons,
    build_control_numbers,
    build_control_selects,
    build_control_sensors,
    build_control_switches,
)

_CONTROL_MARKER = "_control_"


async def async_reconcile_control_entities(
    hass: HomeAssistant, entry: FirewallaConfigEntry
) -> None:
    """Remove control entities whose target or control was deselected."""
    expected = {
        entity.unique_id
        for entity in (
            *build_control_switches(entry),
            *build_control_selects(entry),
            *build_control_numbers(entry),
            *build_control_sensors(entry),
            *build_control_buttons(entry),
        )
        if entity.unique_id
    }
    registry = er.async_get(hass)
    for entity_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity_entry.platform != DOMAIN:
            continue
        if _CONTROL_MARKER not in entity_entry.unique_id:
            continue
        if entity_entry.unique_id not in expected:
            registry.async_remove(entity_entry.entity_id)
