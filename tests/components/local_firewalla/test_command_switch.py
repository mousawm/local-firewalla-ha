"""Tests for switches showing a command before the box has been read again."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from test_controls import TV, _payload, _snapshot

from custom_components.local_firewalla.const import (
    CONF_AID,
    CONF_EID,
    CONF_GID,
    CONF_HOST,
    CONF_LICENSE,
    CONF_SYMMETRIC_KEY,
    DOMAIN,
)

_CLIENT = "custom_components.local_firewalla.api.client.FirewallaApiClient"


class _Box:
    """A box whose rule writes and reads can be held open or made to fail."""

    def __init__(self) -> None:
        self.payload = _payload()
        self.reads = 0
        self.next_pid = 100
        self.write_gate = asyncio.Event()
        self.write_gate.set()
        self.read_gate = asyncio.Event()
        self.read_gate.set()
        self.write_error: Exception | None = None
        self.drop_writes = False

    def tv_games_rules(self) -> list[str]:
        return [
            rule["pid"]
            for rule in self.payload["policyRules"]
            if rule.get("target") == "games" and rule.get("scope") == [TV]
        ]

    async def read(self, **_: Any) -> dict[str, Any]:
        self.reads += 1
        # What the box holds when the read starts is what the read returns.
        payload = copy.deepcopy(self.payload)
        await self.read_gate.wait()
        return payload

    async def create(self, value: dict[str, Any]) -> str:
        await self.write_gate.wait()
        if self.write_error is not None:
            raise self.write_error
        self.next_pid += 1
        pid = str(self.next_pid)
        if not self.drop_writes:
            self.payload["policyRules"].append({**value, "pid": pid, "disabled": "0"})
        return pid

    async def delete(self, rule_id: str) -> None:
        await self.write_gate.wait()
        rules = self.payload["policyRules"]
        self.payload["policyRules"] = [r for r in rules if r["pid"] != rule_id]


@pytest.fixture
async def box(hass: HomeAssistant) -> AsyncIterator[_Box]:
    """Set up the TV's Gaming block switch against a fake box."""
    fake = _Box()
    # The group's own Gaming block would show on the TV as inherited.
    fake.payload["policyRules"] = [
        r for r in fake.payload["policyRules"] if r["pid"] != "10"
    ]
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="license-123",
        data={
            CONF_LICENSE: "license-123",
            CONF_HOST: "192.168.200.1",
            CONF_GID: "gid-123",
            CONF_EID: "eid-123",
            CONF_AID: "aid-123",
            CONF_SYMMETRIC_KEY: "symmetric-key",
        },
        options={
            "control_devices": [TV],
            "control_tiles": ["gaming"],
            "control_toggles": [],
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(f"{_CLIENT}.async_get_runtime_init_payload", side_effect=fake.read),
        patch(f"{_CLIENT}.build_runtime_snapshot", return_value=_snapshot()),
        patch(f"{_CLIENT}.async_create_rule_raw", side_effect=fake.create),
        patch(f"{_CLIENT}.async_delete_rule", side_effect=fake.delete),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield fake
        # A failed test may leave these closed, which would hang the unload.
        fake.write_gate.set()
        fake.read_gate.set()
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


def _entity_id(hass: HomeAssistant) -> str:
    return next(
        e.entity_id
        for e in er.async_get(hass).entities.values()
        if e.unique_id.endswith("_block_gaming")
    )


def _state(hass: HomeAssistant) -> str:
    state = hass.states.get(_entity_id(hass))
    assert state is not None
    return state.state


async def _switch(hass: HomeAssistant, service: str, *, wait: bool = True) -> None:
    await hass.services.async_call(
        "switch", service, {"entity_id": _entity_id(hass)}, blocking=wait
    )


async def _spin() -> None:
    """Let started tasks run up to whatever they wait on."""
    for _ in range(20):
        await asyncio.sleep(0)


async def _refresh(hass: HomeAssistant) -> None:
    """Run the refresh that the cooldown is holding back."""
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.coordinator.async_refresh()


async def test_state_changes_before_the_box_answers(
    hass: HomeAssistant, box: _Box
) -> None:
    assert _state(hass) == "off"
    box.write_gate.clear()
    box.read_gate.clear()

    await _switch(hass, "turn_on", wait=False)
    await _spin()
    assert box.tv_games_rules() == []
    assert _state(hass) == "on"

    # Still on while the read after the write is running, and once it is in.
    box.write_gate.set()
    await _spin()
    assert _state(hass) == "on"
    box.read_gate.set()
    await hass.async_block_till_done()
    assert _state(hass) == "on"


async def test_state_holds_through_the_refresh_cooldown(
    hass: HomeAssistant, box: _Box
) -> None:
    await _switch(hass, "turn_on")
    reads = box.reads
    # The cooldown of the first refresh holds back the one for this write.
    await _switch(hass, "turn_off")
    assert box.reads == reads
    assert box.tv_games_rules() == []
    assert _state(hass) == "off"
    await _refresh(hass)
    assert _state(hass) == "off"


async def test_a_read_from_before_the_write_does_not_flip_it_back(
    hass: HomeAssistant, box: _Box
) -> None:
    box.read_gate.clear()
    poll = hass.async_create_task(_refresh(hass))
    await _spin()
    # Not waited for: older Home Assistant starts the next read alongside the poll.
    await _switch(hass, "turn_on", wait=False)
    await _spin()
    box.read_gate.set()
    await poll
    await hass.async_block_till_done()
    assert box.tv_games_rules()
    assert _state(hass) == "on"


async def test_undoing_a_block_the_box_has_not_reported_yet(
    hass: HomeAssistant, box: _Box
) -> None:
    await _switch(hass, "turn_on")
    await _switch(hass, "turn_off")
    # This block's rule is not in the last read when it is switched off again.
    await _switch(hass, "turn_on")
    assert box.tv_games_rules()
    await _switch(hass, "turn_off")
    assert box.tv_games_rules() == []
    assert _state(hass) == "off"


async def test_quick_clicks_run_in_order_and_show_the_last(
    hass: HomeAssistant, box: _Box
) -> None:
    box.write_gate.clear()
    await _switch(hass, "turn_on", wait=False)
    await _spin()
    await _switch(hass, "turn_off", wait=False)
    await _spin()
    assert _state(hass) == "off"
    box.write_gate.set()
    await hass.async_block_till_done()
    assert box.tv_games_rules() == []
    assert _state(hass) == "off"


async def test_a_failed_command_goes_back(hass: HomeAssistant, box: _Box) -> None:
    box.write_error = HomeAssistantError("refused")
    with pytest.raises(HomeAssistantError, match="refused"):
        await _switch(hass, "turn_on")
    assert _state(hass) == "off"


async def test_the_box_wins_when_it_disagrees(hass: HomeAssistant, box: _Box) -> None:
    box.drop_writes = True
    await _switch(hass, "turn_on")
    assert _state(hass) == "off"
