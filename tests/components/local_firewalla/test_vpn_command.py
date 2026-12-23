"""Tests for connecting VPN clients and for changes that follow each other fast."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from test_controls import TV, _network_payload, _snapshot

from custom_components.local_firewalla.api.exceptions import FirewallaProtocolError
from custom_components.local_firewalla.const import (
    CONF_AID,
    CONF_EID,
    CONF_GID,
    CONF_HOST,
    CONF_LICENSE,
    CONF_SYMMETRIC_KEY,
    DOMAIN,
)
from custom_components.local_firewalla.controls import api as controls_api

_CLIENT = "custom_components.local_firewalla.api.client.FirewallaApiClient"
_TV_KEY = f"device_{TV.lower().replace(':', '')}"


class _Box:
    """A box that starts and stops VPN clients and keeps policies and rules."""

    def __init__(self) -> None:
        self.payload = _network_payload()
        self.gate = asyncio.Event()
        self.gate.set()
        self.error: Exception | None = None
        self.commands: list[tuple[str, dict[str, Any]]] = []
        self.deleted: list[str] = []

    async def read(self, **_: Any) -> dict[str, Any]:
        return copy.deepcopy(self.payload)

    async def command(
        self, item: str, value: dict[str, Any], target: str = ""
    ) -> dict[str, Any]:
        self.commands.append((item, value))
        await self.gate.wait()
        if self.error is not None:
            raise self.error
        for key in ("wgvpnClientProfiles", "ovpnClientProfiles"):
            for profile in self.payload[key]:
                if profile["profileId"] == value["profileId"]:
                    profile["status"] = item == "startVpnClient"
        return {}

    async def set_policy(self, target: str, value: dict[str, Any]) -> dict[str, Any]:
        await self.gate.wait()
        if target == "0.0.0.0":
            self.payload["policy"].update(copy.deepcopy(value))
        for host in self.payload["hosts"]:
            if host["mac"].upper() == target.upper():
                host["policy"].update(copy.deepcopy(value))
        return {}

    async def create(self, value: dict[str, Any]) -> str:
        self.payload["policyRules"].append({**value, "pid": "500", "disabled": "0"})
        return "500"

    async def delete(self, rule_id: str) -> None:
        self.deleted.append(rule_id)
        rules = self.payload["policyRules"]
        self.payload["policyRules"] = [r for r in rules if r["pid"] != rule_id]

    def turned_on(self) -> dict[str, bool]:
        clients = self.payload["policy"]["vpnClient"]["multiClients"]
        return {c[c["type"]]["profileId"]: c["state"] for c in clients}


@pytest.fixture
async def box(hass: HomeAssistant) -> AsyncIterator[_Box]:
    fake = _Box()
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
            "control_box": True,
            "control_devices": [TV],
            "control_tiles": [],
            "control_toggles": [],
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(f"{_CLIENT}.async_get_runtime_init_payload", side_effect=fake.read),
        patch(f"{_CLIENT}.build_runtime_snapshot", return_value=_snapshot()),
        patch(f"{_CLIENT}.async_run_command", side_effect=fake.command),
        patch(f"{_CLIENT}.async_set_target_policy", side_effect=fake.set_policy),
        patch(f"{_CLIENT}.async_create_rule_raw", side_effect=fake.create),
        patch(f"{_CLIENT}.async_delete_rule", side_effect=fake.delete),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield fake
        fake.gate.set()
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


def _id(hass: HomeAssistant, suffix: str) -> str:
    return next(
        e.entity_id
        for e in er.async_get(hass).entities.values()
        if e.unique_id.endswith(suffix)
    )


async def _switch(
    hass: HomeAssistant, service: str, profile: str, *, wait: bool = True
) -> None:
    await hass.services.async_call(
        "switch",
        service,
        {"entity_id": _id(hass, f"_vpn_client_{profile}")},
        blocking=wait,
    )


async def _spin() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


async def _ws(hass: HomeAssistant, handler: Any, **msg: Any) -> dict[str, Any]:
    """Run one panel command the way the websocket does; return its result."""
    connection = MagicMock()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    raw = handler.__wrapped__ if hasattr(handler, "__wrapped__") else handler
    while hasattr(raw, "__wrapped__"):
        raw = raw.__wrapped__
    await raw(hass, connection, {"id": 1, "entry_id": entry.entry_id, **msg})
    connection.send_error.assert_not_called()
    result: dict[str, Any] = connection.send_result.call_args[0][1]
    return result


def _view(hass: HomeAssistant) -> dict[str, Any]:
    connection = MagicMock()
    raw = controls_api._ws_state
    while hasattr(raw, "__wrapped__"):
        raw = raw.__wrapped__
    raw(hass, connection, {"id": 1})
    view: dict[str, Any] = connection.send_result.call_args[0][1]["boxes"][0]
    return view


async def test_connecting_starts_the_tunnel_and_keeps_it_on(
    hass: HomeAssistant, box: _Box
) -> None:
    switch = _id(hass, "_vpn_client_ov2")
    box.gate.clear()
    await _switch(hass, "turn_on", "ov2", wait=False)
    await _spin()
    # Shown at once; the box has the command but has not connected yet.
    assert hass.states.get(switch).state == "on"
    assert box.commands == [("startVpnClient", {"type": "openvpn", "profileId": "ov2"})]
    assert box.turned_on() == {"wg1": True}
    box.gate.set()
    await hass.async_block_till_done()
    assert box.turned_on() == {"wg1": True, "ov2": True}
    assert hass.states.get(switch).state == "on"
    assert hass.states.get(switch).attributes["connected"] is True


async def test_a_client_that_cannot_connect_is_left_off(
    hass: HomeAssistant, box: _Box
) -> None:
    box.error = FirewallaProtocolError("returned code 408: Failed to connect to ov2")
    with pytest.raises(HomeAssistantError, match=r"could not connect ov2.*Failed"):
        await _switch(hass, "turn_on", "ov2")
    assert box.turned_on() == {"wg1": True}
    assert hass.states.get(_id(hass, "_vpn_client_ov2")).state == "off"


async def test_two_clients_switched_together_both_stick(
    hass: HomeAssistant, box: _Box
) -> None:
    # Both are in one policy value; the second must not undo the first.
    await _switch(hass, "turn_on", "ov2", wait=False)
    await _switch(hass, "turn_off", "wg1", wait=False)
    await hass.async_block_till_done()
    assert box.turned_on() == {"ov2": True}


async def test_a_targets_vpn_choice_shows_at_once(
    hass: HomeAssistant, box: _Box
) -> None:
    select = _id(hass, f"_{_TV_KEY}_vpn_client")
    assert hass.states.get(select).state == "Office"
    box.gate.clear()
    await hass.services.async_call(
        "select", "select_option", {"entity_id": select, "option": "ov2"}
    )
    await _spin()
    assert hass.states.get(select).state == "ov2"
    box.gate.set()
    await hass.async_block_till_done()
    assert box.payload["hosts"][0]["policy"]["vpnClient"] == {
        "state": True,
        "profileId": "ov2",
    }
    assert hass.states.get(select).state == "ov2"
    # It was off, so it was connected as well.
    assert box.commands == [("startVpnClient", {"type": "openvpn", "profileId": "ov2"})]
    assert box.turned_on() == {"wg1": True, "ov2": True}


async def test_a_connected_vpn_is_not_restarted_for_another_target(
    hass: HomeAssistant, box: _Box
) -> None:
    select = _id(hass, f"_{_TV_KEY}_vpn_client")
    for option in ("Off", "Office"):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": select, "option": option},
            blocking=True,
        )
        assert hass.states.get(select).state == option
    assert box.commands == []


async def test_a_target_is_not_sent_to_a_vpn_that_cannot_connect(
    hass: HomeAssistant, box: _Box
) -> None:
    box.error = FirewallaProtocolError("returned code 408: Failed to connect")
    select = _id(hass, f"_{_TV_KEY}_vpn_client")
    with pytest.raises(HomeAssistantError, match="could not connect ov2"):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": select, "option": "ov2"},
            blocking=True,
        )
    assert box.payload["hosts"][0]["policy"]["vpnClient"]["profileId"] == "wg1"
    assert hass.states.get(select).state == "Office"


async def test_the_panel_can_tell_when_the_box_caught_up(
    hass: HomeAssistant, box: _Box
) -> None:
    await _ws(hass, controls_api._ws_vpn, action="use", target=_TV_KEY, vpn=None)
    # The cooldown holds this change's read back: the state does not show it.
    done = await _ws(
        hass, controls_api._ws_vpn, action="use", target=_TV_KEY, vpn="ov2"
    )
    view = _view(hass)
    tv = next(t for t in view["targets"] if t["key"] == _TV_KEY)
    assert tv["vpn"] is None
    assert view["read"] <= done["too_old"]
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.coordinator.async_refresh()
    view = _view(hass)
    tv = next(t for t in view["targets"] if t["key"] == _TV_KEY)
    assert tv["vpn"] == "ov2"
    assert view["read"] > done["too_old"]


async def test_panel_clicks_on_one_tile_build_on_each_other(
    hass: HomeAssistant, box: _Box
) -> None:
    tile = {"target": _TV_KEY, "block": "gambling"}
    # Uses up the refresh cooldown.
    await _ws(hass, controls_api._ws_unblock, **tile)
    await _ws(hass, controls_api._ws_block, **tile)
    # The box has not been read since, so this rule is not known yet.
    await _ws(hass, controls_api._ws_unblock, **tile)
    assert box.deleted == ["500"]


async def test_turning_a_vpn_off_while_it_connects_wins(
    hass: HomeAssistant, box: _Box
) -> None:
    box.gate.clear()
    on = hass.async_create_task(
        _ws(hass, controls_api._ws_vpn, action="connect", vpn="ov2")
    )
    use = hass.async_create_task(
        _ws(hass, controls_api._ws_vpn, action="use", target=_TV_KEY, vpn="ov2")
    )
    await _spin()
    off = hass.async_create_task(
        _ws(hass, controls_api._ws_vpn, action="disconnect", vpn="ov2")
    )
    none = hass.async_create_task(
        _ws(hass, controls_api._ws_vpn, action="use", target=_TV_KEY, vpn=None)
    )
    await _spin()
    box.gate.set()
    await asyncio.gather(on, use, off, none)
    assert box.commands[-1][0] == "stopVpnClient"
    assert "ov2" not in box.turned_on()
    assert box.payload["hosts"][0]["policy"]["vpnClient"]["state"] is False


async def test_a_vpn_the_box_will_not_stop_is_still_turned_off(
    hass: HomeAssistant, box: _Box
) -> None:
    box.error = FirewallaProtocolError("returned code 500")
    await _switch(hass, "turn_off", "wg1")
    assert box.turned_on() == {"wg1": False}


async def test_changing_a_rule_back_before_it_was_read_again(
    hass: HomeAssistant, box: _Box
) -> None:
    sent: list[dict[str, Any]] = []

    async def update(value: dict[str, Any]) -> None:
        sent.append(value)
        for rule in box.payload["policyRules"]:
            if rule["pid"] == value["pid"]:
                rule.update(value)

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    rule = next(
        r
        for r in entry.runtime_data.control_manager.rules
        if r.action == "block" and r.editable and r.target_type != "internet"
    )
    with patch(f"{_CLIENT}.async_update_rule_raw", side_effect=update):
        for action in ("allow", "block", "allow", "block"):
            await _ws(
                hass,
                controls_api._ws_rule,
                action="update",
                rule_id=rule.rule_id,
                rule={"action": action},
            )
    assert [v["action"] for v in sent] == ["allow", "block", "allow", "block"]


async def test_a_change_that_fails_halfway_is_read_again(
    hass: HomeAssistant, box: _Box
) -> None:
    tile = {"target": _TV_KEY, "block": "gambling"}
    await _ws(hass, controls_api._ws_block, **tile)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.coordinator.async_refresh()
    with (
        patch(
            f"{_CLIENT}.async_create_rule_raw",
            side_effect=FirewallaProtocolError("refused"),
        ),
        pytest.raises(AssertionError),
    ):
        await _ws(hass, controls_api._ws_block, **tile, minutes=60)
    assert box.deleted == ["500"]
    # The old rule is gone, so the next click must not delete it again.
    await _ws(hass, controls_api._ws_block, **tile)
    assert box.deleted == ["500"]


async def test_an_assigned_vpn_that_is_off_shows_off_and_can_be_picked(
    hass: HomeAssistant, box: _Box
) -> None:
    select = _id(hass, f"_{_TV_KEY}_vpn_client")
    await _switch(hass, "turn_off", "wg1")
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    # The box still keeps the TV on this VPN. Home Assistant sends nothing when
    # the option already shown is picked, so it must not be the one shown.
    state = hass.states.get(select)
    assert state.state == "Off"
    assert state.attributes["assigned"] == "Office"
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": select, "option": "Office"},
        blocking=True,
    )
    assert box.commands[-1] == (
        "startVpnClient",
        {"type": "wireguard", "profileId": "wg1"},
    )
    assert box.turned_on() == {"wg1": True}
    assert hass.states.get(select).state == "Office"


async def test_turning_off_an_only_client_stored_without_a_list(
    hass: HomeAssistant, box: _Box
) -> None:
    # An older box has no list to be taken off, so it is told the client is off.
    single = {"type": "wireguard", "state": True, "wireguard": {"profileId": "wg1"}}
    box.payload["policy"]["vpnClient"] = single
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.coordinator.async_refresh()
    await _switch(hass, "turn_off", "wg1")
    assert box.turned_on() == {"wg1": False}
