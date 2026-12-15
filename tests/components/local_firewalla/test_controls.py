"""Tests for the app-style controls: state reading and the writes they make."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.local_firewalla.controls import (
    FirewallaControlError,
    FirewallaControlManager,
    TargetKind,
    build_control_snapshot,
)
from custom_components.local_firewalla.controls.options import get_control_options

NOW = 1_800_000_000.0
TV = "AA:BB:CC:00:00:01"
PHONE = "AA:BB:CC:00:00:02"


def _payload() -> dict[str, Any]:
    return {
        "groupName": "Home Box",
        "policy": {
            "adblock": True,
            "safeSearch": {"state": False, "platforms": ["google"]},
        },
        "tags": {
            "5": {
                "uid": "5",
                "name": "IOT",
                "policy": {"isolation": {"external": True}},
            },
            "8": {"uid": "8", "name": "areen backing"},
        },
        "userTags": {
            "7": {"uid": "7", "name": "areen", "affiliatedTag": "8", "policy": {}},
        },
        "networkProfiles": {
            "net-1": {"name": "LAN 1", "policy": {"doh": {"state": True}}},
        },
        "hosts": [
            {
                "mac": TV.lower(),
                "name": "Living room TV",
                "ip": "192.168.1.20",
                "intf": "net-1",
                "lastActiveTimestamp": NOW - 30,
                "policy": {
                    "tags": ["5"],
                    "acl": False,
                    "aclTimer": {"state": True, "time": NOW + 900},
                },
            },
            {
                "mac": PHONE,
                "bname": "Areen phone",
                "ip": "192.168.1.21",
                "lastActiveTimestamp": NOW - 7200,
                "policy": {"userTags": ["7"], "monitor": False},
            },
        ],
        "policyRules": [
            # Permanent gaming block on the IOT group.
            {
                "pid": "10",
                "action": "block",
                "type": "category",
                "target": "games",
                "tag": ["tag:5"],
                "disabled": "0",
            },
            # 30 minute internet block on the TV, 10 minutes in.
            {
                "pid": "11",
                "action": "block",
                "type": "mac",
                "target": TV,
                "disabled": "0",
                "expire": "1800",
                "activatedTime": str(NOW - 600),
            },
            # YouTube blocked for the user (written on the backing tag).
            {
                "pid": "12",
                "action": "block",
                "type": "category",
                "target": "TLX-fw-youtube",
                "app_name": "youtube",
                "tag": ["tag:8"],
                "disabled": "0",
            },
            # A paused social block on the TV.
            {
                "pid": "13",
                "action": "block",
                "type": "category",
                "target": "social",
                "scope": [TV],
                "disabled": "1",
            },
            # An expired video block on the phone.
            {
                "pid": "14",
                "action": "block",
                "type": "category",
                "target": "av",
                "scope": [PHONE],
                "expire": "60",
                "activatedTime": str(NOW - 600),
            },
            # Box-wide porn block.
            {"pid": "15", "action": "block", "type": "category", "target": "porn"},
            # A scheduled rule is a rule, not a tile.
            {
                "pid": "16",
                "action": "block",
                "type": "category",
                "target": "gamble",
                "scope": [PHONE],
                "cronTime": "0 22 * * *",
                "duration": "3600",
            },
            # Product rules are ignored.
            {
                "pid": "17",
                "action": "block",
                "type": "category",
                "target": "drugs",
                "purpose": "family",
            },
            # Allow rules are not blocks.
            {
                "pid": "18",
                "action": "allow",
                "type": "category",
                "target": "violence",
                "scope": [PHONE],
            },
        ],
        "appConfs": {"roblox": {"features": {}}, "brand_new_app": {"features": {}}},
    }


def test_snapshot_targets_and_names() -> None:
    snap = build_control_snapshot(_payload(), now=NOW)
    assert snap.find(TargetKind.BOX, "box").name == "Home Box"
    assert [t.name for t in snap.by_kind(TargetKind.GROUP)] == ["IOT"]
    assert [t.name for t in snap.by_kind(TargetKind.USER)] == ["areen"]
    assert [t.name for t in snap.by_kind(TargetKind.NETWORK)] == ["LAN 1"]
    devices = {t.mac: t for t in snap.by_kind(TargetKind.DEVICE)}
    assert devices[TV].name == "Living room TV"
    assert devices[PHONE].name == "Areen phone"
    assert devices[TV].online is True
    assert devices[PHONE].online is False
    assert devices[TV].group_names == ["IOT"]
    assert snap.find(TargetKind.GROUP, "5").member_count == 1
    assert "brand_new_app" in snap.apps
    assert snap.apps["youtube"] == "YouTube"


def test_tile_states() -> None:
    snap = build_control_snapshot(_payload(), now=NOW)
    iot = snap.find(TargetKind.GROUP, "5")
    tv = snap.find(TargetKind.DEVICE, TV)
    phone = snap.find(TargetKind.DEVICE, PHONE)
    user = snap.find(TargetKind.USER, "7")
    box = snap.find(TargetKind.BOX, "box")

    assert iot.tiles["gaming"].blocked and iot.tiles["gaming"].ends_at is None
    assert iot.tiles["gaming"].rule_ids == ["10"]

    # The TV inherits its group's block and has its own timed internet block.
    assert tv.tiles["gaming"].blocked and tv.tiles["gaming"].inherited
    assert tv.tiles["gaming"].label == "Group On"
    assert tv.tiles["internet"].blocked
    assert tv.tiles["internet"].ends_at == pytest.approx(NOW + 1200)
    # Paused rules are off, but remembered so turning on replaces them.
    assert not tv.tiles["social"].blocked
    assert tv.tiles["social"].paused_rule_ids == ["13"]

    # Expired, scheduled, product and allow rules are not tile blocks.
    assert not phone.tiles["video"].blocked
    assert not phone.tiles["gambling"].blocked
    assert not phone.tiles["violence"].blocked

    # The user's app block is found through the backing tag, and the user's
    # device inherits it.
    assert user.apps["youtube"].blocked and not user.apps["youtube"].inherited
    assert phone.apps["youtube"].blocked and phone.apps["youtube"].inherited

    assert box.tiles["porn"].blocked
    assert "internet" not in box.tiles
    assert not iot.tiles["porn"].blocked


def test_toggle_states() -> None:
    snap = build_control_snapshot(_payload(), now=NOW)
    box = snap.find(TargetKind.BOX, "box")
    tv = snap.find(TargetKind.DEVICE, TV)
    phone = snap.find(TargetKind.DEVICE, PHONE)
    iot = snap.find(TargetKind.GROUP, "5")
    lan = snap.find(TargetKind.NETWORK, "net-1")

    assert box.toggles["ad_block"] is True
    assert box.toggles["safe_search"] is False
    assert box.toggles["rules_active"] is True
    assert tv.toggles["emergency_access"] is True
    assert tv.emergency_until == NOW + 900
    assert tv.toggles["monitoring"] is True
    assert phone.toggles["monitoring"] is False
    assert phone.toggles["emergency_access"] is False
    assert iot.toggles["vqlan"] is True
    assert iot.toggles["device_isolation"] is False
    assert lan.toggles["dns_over_https"] is True
    assert "emergency_access" not in iot.toggles


class _FakeClient:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.policies: list[tuple[str, dict[str, Any]]] = []

    async def async_create_rule_raw(self, value: dict[str, Any]) -> str:
        self.created.append(value)
        return "99"

    async def async_delete_rule(self, rule_id: str) -> None:
        self.deleted.append(rule_id)

    async def async_set_target_policy(self, target: str, value: dict[str, Any]) -> dict:
        self.policies.append((target, value))
        return {}


class _FakeCoordinator:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.last_init_payload = payload
        self.refreshes = 0

    async def async_request_refresh(self) -> None:
        self.refreshes += 1


def _manager() -> tuple[FirewallaControlManager, _FakeClient, _FakeCoordinator]:
    client = _FakeClient()
    coordinator = _FakeCoordinator(_payload())
    return FirewallaControlManager(coordinator, client), client, coordinator


def _key(manager: FirewallaControlManager, kind: TargetKind, target_id: str) -> str:
    return manager.snapshot.find(kind, target_id).unique_key


async def test_block_device_category_for_minutes() -> None:
    manager, client, coordinator = _manager()
    await manager.async_block(
        _key(manager, TargetKind.DEVICE, TV), "social", minutes=30
    )
    # The paused social rule is replaced, not duplicated.
    assert client.deleted == ["13"]
    rule = client.created[0]
    assert rule["type"] == "category"
    assert rule["target"] == "social"
    assert rule["scope"] == [TV]
    assert "tag" not in rule
    assert rule["expire"] == "1800"
    assert rule["autoDeleteWhenExpires"] == "1"
    assert coordinator.refreshes == 1


async def test_block_group_internet_always() -> None:
    manager, client, _ = _manager()
    await manager.async_block(
        _key(manager, TargetKind.GROUP, "5"), "internet", use_timer_choice=False
    )
    rule = client.created[0]
    assert rule["type"] == "mac"
    assert rule["target"] == "TAG"
    assert rule["tag"] == ["tag:5"]
    assert "expire" not in rule


async def test_block_user_app_uses_backing_tag_and_timer_choice() -> None:
    manager, client, _ = _manager()
    key = _key(manager, TargetKind.USER, "7")
    manager.set_timer_choice(key, "1h")
    await manager.async_block(key, "app:tiktok")
    rule = client.created[0]
    assert rule["target"] == "TLX-fw-tiktok"
    assert rule["app_name"] == "tiktok"
    assert rule["tag"] == ["tag:8"]
    assert rule["expire"] == "3600"


async def test_block_until_and_past_time() -> None:
    manager, client, _ = _manager()
    key = _key(manager, TargetKind.DEVICE, PHONE)
    import time as _time

    await manager.async_block(key, "gaming", until=_time.time() + 7200)
    assert 7000 <= int(client.created[0]["expire"]) <= 7200
    with pytest.raises(FirewallaControlError):
        await manager.async_block(key, "gaming", until=_time.time() - 10)


async def test_box_internet_is_refused() -> None:
    manager, _, _ = _manager()
    with pytest.raises(FirewallaControlError):
        await manager.async_block("box_box", "internet")


async def test_unblock_deletes_own_rules_and_refuses_inherited() -> None:
    manager, client, _ = _manager()
    await manager.async_unblock(_key(manager, TargetKind.DEVICE, TV), "internet")
    assert client.deleted == ["11"]
    with pytest.raises(FirewallaControlError):
        await manager.async_unblock(_key(manager, TargetKind.DEVICE, TV), "gaming")


async def test_toggles_write_policy() -> None:
    manager, client, _ = _manager()
    await manager.async_set_toggle("box_box", "safe_search", True)
    assert client.policies[-1] == (
        "0.0.0.0",
        {"safeSearch": {"state": True, "platforms": ["google"]}},
    )
    await manager.async_set_toggle(
        _key(manager, TargetKind.GROUP, "5"), "device_isolation", True
    )
    assert client.policies[-1] == (
        "tag:5",
        {"isolation": {"external": True, "internal": True}},
    )

    phone = _key(manager, TargetKind.DEVICE, PHONE)
    await manager.async_set_toggle(phone, "emergency_access", True, minutes=60)
    target, value = client.policies[-1]
    assert target == PHONE
    assert value["acl"] is False
    assert value["aclTimer"]["state"] is True
    await manager.async_set_toggle(phone, "emergency_access", False)
    assert client.policies[-1] == (PHONE, {"acl": True, "aclTimer": {}})

    with pytest.raises(FirewallaControlError):
        await manager.async_set_toggle(
            _key(manager, TargetKind.GROUP, "5"), "emergency_access", True
        )


def test_options_defaults() -> None:
    options = get_control_options({})
    assert options.box is False
    assert "internet" in options.tiles and "p2p" not in options.tiles
    assert options.devices == ()
    picked = get_control_options(
        {"control_devices": [TV.lower()], "control_apps": ["youtube"]}
    )
    assert picked.devices == (TV,)
    assert picked.apps == ("youtube",)


def test_empty_payload() -> None:
    assert build_control_snapshot(None).targets == {}
    snap = build_control_snapshot({"hosts": "bad", "tags": [], "policyRules": None})
    assert [t.kind for t in snap.targets.values()] == [TargetKind.BOX]
