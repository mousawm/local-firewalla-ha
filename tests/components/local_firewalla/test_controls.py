"""Tests for the app-style controls: state reading and the writes they make."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.local_firewalla.api.exceptions import (
    FirewallaApiError,
    FirewallaConnectionError,
    FirewallaProtocolError,
)
from custom_components.local_firewalla.const import (
    CONF_AID,
    CONF_EID,
    CONF_GID,
    CONF_HOST,
    CONF_LICENSE,
    CONF_SYMMETRIC_KEY,
    DOMAIN,
)
from custom_components.local_firewalla.controls import (
    FirewallaControlError,
    FirewallaControlManager,
    TargetKind,
    build_control_snapshot,
)
from custom_components.local_firewalla.controls.model import find_vpn_server
from custom_components.local_firewalla.controls.options import get_control_options
from custom_components.local_firewalla.controls.vpn import target_vpn
from custom_components.local_firewalla.models import (
    FirewallaApplianceIdentityInput,
    FirewallaApplianceRuntimeInput,
    FirewallaHostRuntime,
    FirewallaRuntimeSnapshot,
)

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
            # A 2-hour daily Internet limit on the TV, 45 minutes used.
            {
                "pid": "20",
                "action": "app_block",
                "type": "mac",
                "target": TV,
                "disabled": "0",
                "appTimeUsage": {
                    "app": "internet",
                    "apps": ["internet"],
                    "quota": 120,
                    "period": "0 0 * * *",
                    "uniqueMinute": True,
                },
                "appTimeUsed": 45,
            },
            # A 1-hour YouTube limit on the IOT group (sent as a JSON string),
            # used up but with 30 extra minutes granted today.
            {
                "pid": "21",
                "action": "app_block",
                "type": "category",
                "target": "TLX-fw-youtube",
                "app_name": "youtube",
                "tag": ["tag:5"],
                "appTimeUsage": (
                    '{"app": "youtube", "quota": 60, "period": "0 0 * * *",'
                    f' "extraQuota": 30, "extraQuotaUntilTs": {NOW + 3600}}}'
                ),
                "appTimeUsed": 70,
            },
            # A paused TikTok limit on the user, with active hours.
            {
                "pid": "22",
                "action": "app_block",
                "type": "category",
                "target": "TLX-fw-tiktok",
                "tag": ["tag:8"],
                "disabled": "1",
                "cronTime": "0 21 * * *",
                "duration": "36000",
                "appTimeUsage": {"app": "tiktok", "quota": 30, "period": "0 0 * * *"},
                "appTimeUsed": 0,
            },
            # One limit the app made for two apps together.
            {
                "pid": "23",
                "action": "app_block",
                "type": "category",
                "target": "TLX-fw-roblox",
                "scope": [TV],
                "appTimeUsage": {"apps": ["roblox", "minecraft"], "quota": 90},
                "appTimeUsed": 95,
            },
            # Slow-down (QoS) on the phone's internet is not an Internet block.
            {"pid": "24", "action": "qos", "type": "mac", "target": PHONE},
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
        self.updated: list[dict[str, Any]] = []
        self.paused: list[tuple[str, bool]] = []
        self.features: list[tuple[str, bool]] = []
        self.commands: list[tuple[str, dict[str, Any] | None]] = []
        self.replies: dict[str, dict[str, Any]] = {}
        self.sets: list[tuple[str, dict[str, Any], str]] = []
        self.network_configs: list[dict[str, Any]] = []

    async def async_set_network_config(self, config: dict[str, Any]) -> dict[str, Any]:
        self.network_configs.append(config)
        return {"ncid": "new"}

    async def async_set_feature(self, feature: str, enabled: bool) -> None:
        self.features.append((feature, enabled))

    async def async_get_item(
        self, item: str, value: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.commands.append((item, value))
        return self.replies.get(item, {})

    async def async_run_command(
        self, item: str, value: dict[str, Any] | None = None, target: str = "0.0.0.0"
    ) -> dict[str, Any]:
        self.commands.append((item, value))
        return self.replies.get(item, {})

    async def async_set_item(
        self, item: str, value: dict[str, Any], target: str = "0.0.0.0"
    ) -> dict[str, Any]:
        self.sets.append((item, value, target))
        return {}

    async def async_create_rule_raw(self, value: dict[str, Any]) -> str:
        self.created.append(value)
        return "99"

    async def async_delete_rule(self, rule_id: str) -> None:
        self.deleted.append(rule_id)

    async def async_set_target_policy(self, target: str, value: dict[str, Any]) -> dict:
        self.policies.append((target, value))
        return {}

    async def async_update_rule_raw(self, value: dict[str, Any]) -> None:
        self.updated.append(value)

    async def async_update_rule_control_only(
        self, rule_id: str, *, enabled: bool, idle_ts: int | None = None
    ) -> None:
        self.paused.append((rule_id, not enabled))


class _FakeCoordinator:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.last_init_payload = payload
        self.refreshes = 0
        self.last_refresh_request = 0
        self.last_completed_read = 1
        self.last_update_success = True
        self.last_exception: Exception | None = None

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
    # The box's own form for a user's rules.
    assert rule["tag"] == ["userTag:7"]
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


def _shared_payload() -> dict[str, Any]:
    """Return a box where rules cover several groups, a user and VPN clients."""
    payload = _payload()
    # IOT sits inside the user areen, as in the app.
    payload["tags"]["5"]["policy"]["userTags"] = ["7"]
    payload["tags"]["6"] = {"uid": "6", "name": "Kids", "policy": {}}

    def rule(pid: str, target: str, **extra: Any) -> dict[str, Any]:
        return {
            "pid": pid,
            "action": "block",
            "type": "category",
            "target": target,
            **extra,
        }

    payload["policyRules"] = [
        rule("1", "games", tag=["tag:5", "tag:6"]),
        rule("2", "social", tag=["tag:8"]),
        rule("3", "av", tag=["intf:net-1"]),
        rule("4", "gamble", guids=["wg_peer:abc"]),
        rule("5", "drugs", tag=["tag:5"], cronTime="0 20 * * *", duration="3600"),
        rule("6", "porn", scope=[TV, PHONE]),
        rule("7", "p2p", tag=["tag:5"], guids=["wg_peer:abc"]),
        rule(
            "8",
            "TLX-fw-youtube",
            action="app_block",
            tag=["tag:5", "tag:6"],
            appTimeUsage={"app": "youtube", "apps": ["youtube"], "quota": 60},
        ),
        # A one-time block the box holds disabled until it starts.
        rule(
            "9",
            "shopping",
            tag=["tag:5"],
            disabled="1",
            idleTs=str(NOW + 3600),
            expireTs=str(NOW + 7200),
        ),
    ]
    return payload


def _shared_manager() -> tuple[FirewallaControlManager, _FakeClient, _FakeCoordinator]:
    client = _FakeClient()
    coordinator = _FakeCoordinator(_shared_payload())
    return FirewallaControlManager(coordinator, client), client, coordinator


def test_group_blocks_from_a_user_a_network_and_a_schedule() -> None:
    snap = build_control_snapshot(_shared_payload(), now=NOW)
    iot = snap.find(TargetKind.GROUP, "5")
    kids = snap.find(TargetKind.GROUP, "6")
    tv = snap.find(TargetKind.DEVICE, TV)

    # A block on the user covers the group inside it.
    social = iot.tiles["social"]
    assert (social.blocked, social.source, social.label) == (True, "user", "User On")
    assert social.rule_ids == []
    assert not kids.tiles["social"].blocked
    assert tv.tiles["social"].label == "Group On"
    assert tv.tiles["video"].label == "Network On"

    # Active hours show, but are not an always-on block.
    for key in ("drugs", "shopping"):
        tile = iot.tiles[key]
        assert (tile.blocked, tile.label) == (False, "Scheduled")
        assert tile.rule_ids == tile.paused_rule_ids == []
    assert kids.tiles["drugs"].label == "Block Off"

    # A rule for VPN clients only is not a rule for everyone.
    assert not snap.targets["box_box"].tiles["gambling"].blocked


def test_rules_list_names_everyone_on_a_shared_rule() -> None:
    payload = _shared_payload()
    snap = build_control_snapshot(payload, now=NOW)
    rules = {r.rule_id: r for r in build_rule_entries(payload, snap, now=NOW)}
    iot = snap.find(TargetKind.GROUP, "5").unique_key
    kids = snap.find(TargetKind.GROUP, "6").unique_key

    assert rules["1"].scope_label == "IOT, Kids"
    assert rules["1"].as_dict()["scopes"] == [iot, kids]
    assert rules["1"].scope_key == iot
    assert (rules["4"].scope_key, rules["4"].scope_label) == (None, "VPN Clients")
    assert rules["7"].scope_label == "IOT, VPN Clients"


async def test_unblocking_one_of_several_keeps_the_others_blocked() -> None:
    manager, client, _ = _shared_manager()
    iot = _key(manager, TargetKind.GROUP, "5")

    await manager.async_unblock(iot, "gaming")
    await manager.async_unblock(_key(manager, TargetKind.DEVICE, TV), "porn")
    await manager.async_unblock(iot, "p2p")
    await manager.async_set_time_limit(iot, "youtube", 0)

    assert client.deleted == []
    for update in client.updated:
        del update["updatedTime"]
    assert client.updated == [
        {"pid": "1", "tag": ["tag:6"]},
        {"pid": "6", "scope": [PHONE]},
        {"pid": "7", "tag": []},  # still limited to the VPN client
        {"pid": "8", "tag": ["tag:6"]},
    ]


async def test_a_timer_on_one_group_leaves_the_shared_block_on_the_other() -> None:
    manager, client, _ = _shared_manager()
    await manager.async_block(
        _key(manager, TargetKind.GROUP, "5"), "gaming", minutes=30
    )
    assert client.deleted == []
    assert client.updated[0]["tag"] == ["tag:6"]
    assert client.created[0]["tag"] == ["tag:5"]


async def test_two_groups_leaving_a_shared_rule_at_once() -> None:
    manager, client, coordinator = _shared_manager()

    async def update(value: dict[str, Any]) -> None:
        await asyncio.sleep(0)
        client.updated.append(value)

    async def request_refresh() -> None:
        coordinator.last_refresh_request = coordinator.last_completed_read

    async def refresh() -> None:
        # The box's copy, with what was written so far.
        payload = _shared_payload()
        for value in client.updated:
            for rule in payload["policyRules"]:
                if rule["pid"] == value["pid"]:
                    rule.update(value)
        coordinator.last_init_payload = payload
        coordinator.last_completed_read += 1

    client.async_update_rule_raw = update
    coordinator.async_request_refresh = request_refresh
    coordinator.async_refresh = refresh

    await asyncio.gather(
        manager.async_unblock(_key(manager, TargetKind.GROUP, "5"), "gaming"),
        manager.async_unblock(_key(manager, TargetKind.GROUP, "6"), "gaming"),
    )
    # The first leaves the rule to the second, which then deletes it. An update
    # to no groups would block every device.
    assert [value["tag"] for value in client.updated] == [["tag:6"]]
    assert client.deleted == ["1"]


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
    assert options.time_limits == ("internet",)
    assert get_control_options({"control_time_limits": []}).time_limits == ()


def test_empty_payload() -> None:
    assert build_control_snapshot(None).targets == {}
    snap = build_control_snapshot({"hosts": "bad", "tags": [], "policyRules": None})
    assert [t.kind for t in snap.targets.values()] == [TargetKind.BOX]


# --- time limits ---------------------------------------------------------------


def test_time_limit_states() -> None:
    snap = build_control_snapshot(_payload(), now=NOW)
    tv = snap.find(TargetKind.DEVICE, TV)
    iot = snap.find(TargetKind.GROUP, "5")
    areen = snap.find(TargetKind.USER, "7")
    phone = snap.find(TargetKind.DEVICE, PHONE)

    internet = tv.time_limits["internet"]
    assert (internet.rule_id, internet.quota, internet.used) == ("20", 120, 45)
    assert internet.remaining(NOW) == 75 and not internet.reached(NOW)
    assert not internet.inherited

    # The group's YouTube limit shows on the TV too, marked as inherited.
    group_yt = iot.time_limits["youtube"]
    assert not group_yt.inherited
    assert group_yt.extra_active(NOW) == 30
    assert group_yt.remaining(NOW) == 20 and not group_yt.reached(NOW)
    assert group_yt.reached(NOW + 7200)  # the extra time ran out
    assert tv.time_limits["youtube"].inherited

    # Scheduled and paused limits are still read; multi-app limits keep both.
    assert areen.time_limits["tiktok"].paused
    assert not areen.time_limits["tiktok"].reached(NOW)
    assert tv.time_limits["roblox+minecraft"].reached(NOW)
    assert "minecraft" in snap.apps

    # Time limits and slow-down rules are never treated as blocks: a block
    # switch must not delete them.
    assert tv.tiles["internet"].rule_ids == ["11"]
    assert tv.tiles["internet"].paused_rule_ids == []
    assert phone.tiles["internet"].paused_rule_ids == []
    assert not iot.apps["youtube"].blocked and iot.apps["youtube"].paused_rule_ids == []

    assert snap.targets["box_box"].time_limits == {}
    assert snap.targets["box_box"].as_dict(NOW)["time_limits"] is None
    view = tv.as_dict(NOW)["time_limits"]["internet"]
    assert view == {
        "rule_id": "20",
        "quota": 120,
        "used": 45,
        "extra": 0,
        "extra_until": None,
        "remaining": 75,
        "reached": False,
        "paused": False,
        "inherited": False,
        "source": "own",
    }


async def test_create_time_limits_like_the_app() -> None:
    manager, client, coordinator = _manager()
    await manager.async_set_time_limit(
        _key(manager, TargetKind.DEVICE, PHONE), "internet", 90
    )
    rule = client.created[-1]
    assert rule["action"] == "app_block"
    assert rule["type"] == "mac"
    assert rule["target"] == PHONE
    assert rule["appTimeUsage"] == {
        "app": "internet",
        "apps": ["internet"],
        "uniqueMinute": True,
        "quota": 90,
        "period": "0 0 * * *",
    }
    assert "expire" not in rule

    await manager.async_set_time_limit(
        _key(manager, TargetKind.GROUP, "5"), "tiktok", 45
    )
    rule = client.created[-1]
    assert rule["type"] == "category"
    assert rule["target"] == "TLX-fw-tiktok"
    assert rule["app_name"] == "tiktok"
    assert rule["tag"] == ["tag:5"]
    assert rule["appTimeUsage"]["quota"] == 45
    assert coordinator.refreshes == 2
    assert client.deleted == []


async def test_change_pause_and_remove_a_limit() -> None:
    manager, client, _ = _manager()
    tv = _key(manager, TargetKind.DEVICE, TV)

    await manager.async_set_time_limit(tv, "internet", 150)
    assert client.created == []
    update = client.updated[-1]
    assert update["pid"] == "20"
    assert update["appTimeUsage"]["quota"] == 150
    assert update["appTimeUsage"]["period"] == "0 0 * * *"

    await manager.async_set_time_limit(tv, "internet", None, paused=True)
    assert client.paused[-1] == ("20", True)
    await manager.async_set_time_limit(
        _key(manager, TargetKind.USER, "7"), "tiktok", None, paused=False
    )
    assert client.paused[-1] == ("22", False)

    # A multi-app limit keeps its app list when its quota changes.
    await manager.async_set_time_limit(tv, "roblox+minecraft", 120)
    assert client.updated[-1]["appTimeUsage"]["apps"] == ["roblox", "minecraft"]

    await manager.async_set_time_limit(tv, "internet", 0)
    assert client.deleted == ["20"]
    # Removing a limit that is not there does nothing.
    await manager.async_set_time_limit(
        _key(manager, TargetKind.DEVICE, PHONE), "internet", 0
    )
    assert client.deleted == ["20"]


async def test_extra_time_and_inherited_limits() -> None:
    manager, client, _ = _manager()
    iot = _key(manager, TargetKind.GROUP, "5")
    tv = _key(manager, TargetKind.DEVICE, TV)

    import time as _time

    await manager.async_add_extra_time(iot, "youtube", 15)
    usage = client.updated[-1]["appTimeUsage"]
    assert client.updated[-1]["pid"] == "21"
    assert usage["quota"] == 60
    assert usage["app"] == "youtube"
    # New extra time adds to extra time still running (the payload's 30 minutes
    # last until NOW + 1 hour; the manager reads the real clock).
    still_running = 30 if _time.time() < NOW + 3600 else 0
    assert usage["extraQuota"] == 15 + still_running
    assert _time.time() < usage["extraQuotaUntilTs"] <= _time.time() + 86400

    # The TV only inherits the group's YouTube limit: it cannot change it ...
    with pytest.raises(FirewallaControlError):
        await manager.async_add_extra_time(tv, "youtube", 15)
    with pytest.raises(FirewallaControlError):
        await manager.async_set_time_limit(tv, "youtube", None, paused=True)
    # ... but it can get its own.
    await manager.async_set_time_limit(tv, "youtube", 30)
    rule = client.created[-1]
    assert rule["scope"] == [TV]
    assert rule["appTimeUsage"]["quota"] == 30


async def test_time_limit_refusals() -> None:
    manager, _, _ = _manager()
    with pytest.raises(FirewallaControlError):
        await manager.async_set_time_limit("box_box", "internet", 60)
    phone = _key(manager, TargetKind.DEVICE, PHONE)
    with pytest.raises(FirewallaControlError):
        await manager.async_set_time_limit(phone, "internet", 2000)
    with pytest.raises(FirewallaControlError):
        await manager.async_add_extra_time(phone, "internet", 30)
    with pytest.raises(FirewallaControlError):
        await manager.async_add_extra_time(phone, "internet", 0)
    with pytest.raises(FirewallaControlError):
        await manager.async_set_time_limit(phone, "a+b", 30)


async def test_time_limit_entities(hass: HomeAssistant) -> None:
    """The number, sensor, switch and button drive the TV's Internet limit."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="license-123",
        title="Firewalla (192.168.200.1)",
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
            "control_tiles": [],
            "control_toggles": [],
            "control_time_limits": ["internet"],
        },
    )
    entry.add_to_hass(hass)
    client = "custom_components.local_firewalla.api.client.FirewallaApiClient"
    with (
        patch(f"{client}.async_get_runtime_init_payload", return_value=_payload()),
        patch(f"{client}.build_runtime_snapshot", return_value=_snapshot()),
        patch(f"{client}.async_update_rule_raw", new=AsyncMock()) as update,
        patch(
            f"{client}.async_update_rule_control_only", new=AsyncMock()
        ) as control_only,
        patch(f"{client}.async_delete_rule", new=AsyncMock()) as delete,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        ids = {
            e.unique_id.rsplit("_limit_", 1)[1]: e.entity_id
            for e in er.async_entries_for_config_entry(registry, entry.entry_id)
            if "_limit_" in e.unique_id
        }
        assert set(ids) == {
            "internet_quota",
            "internet_used",
            "internet_active",
            "internet_extra_15",
            "internet_extra",
            "internet_extra_60",
        }
        assert (
            hass.states.get(ids["internet_extra_60"])
            .attributes["friendly_name"]
            .endswith("extra 1 hour")
        )
        number = hass.states.get(ids["internet_quota"])
        assert float(number.state) == 120
        assert number.attributes["used_minutes"] == 45
        used = hass.states.get(ids["internet_used"])
        assert used.state == "00:45:00"
        assert used.attributes["minutes_used"] == 45
        assert hass.states.get(ids["internet_active"]).state == "on"

        await hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": ids["internet_quota"], "value": 90},
            blocking=True,
        )
        assert update.await_args.args[0]["appTimeUsage"]["quota"] == 90

        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": ids["internet_active"]}, blocking=True
        )
        assert control_only.await_args.args == ("20",)
        assert control_only.await_args.kwargs == {"enabled": False}

        await hass.services.async_call(
            "button", "press", {"entity_id": ids["internet_extra"]}, blocking=True
        )
        assert update.await_args.args[0]["appTimeUsage"]["extraQuota"] == 30
        for key, minutes in (("internet_extra_15", 15), ("internet_extra_60", 60)):
            await hass.services.async_call(
                "button", "press", {"entity_id": ids[key]}, blocking=True
            )
            assert update.await_args.args[0]["appTimeUsage"]["extraQuota"] == minutes

        await hass.services.async_call(
            DOMAIN,
            "set_time_limit",
            {"target": "Living room TV", "limit": "Internet", "minutes": 0},
            blocking=True,
        )
        assert delete.await_args.args == ("20",)

        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


def _snapshot() -> FirewallaRuntimeSnapshot:
    return FirewallaRuntimeSnapshot(
        appliance_identity=FirewallaApplianceIdentityInput(
            host="192.168.200.1",
            group_name="Firewalla",
            device_name=None,
            model="gold",
            serial_number="serial-123",
            software_version="1.0.0",
        ),
        appliance_runtime=FirewallaApplianceRuntimeInput(),
        policy_rules=(),
        exception_rule_count=0,
        hosts=(
            FirewallaHostRuntime(
                mac="AA:BB:CC:DD:EE:00",
                host_name="Firewalla",
                ip_address="192.168.200.1",
                group_name=None,
                network_name=None,
                connection_type=None,
                last_active=None,
                download_bytes=None,
                upload_bytes=None,
                stale=False,
            ),
        ),
    )


# --- inherited settings and tag forms ---------------------------------------------


def _inheritance_payload() -> dict[str, Any]:
    payload = _payload()
    hosts = payload["hosts"]
    # The TV's group turns Safe Search on; "false" on the group means unset.
    payload["tags"]["5"]["policy"].update(
        {"safeSearch": {"state": True}, "family": False}
    )
    # The phone turned Ad Block explicitly off (null) under a box that has it on.
    hosts[1]["policy"]["adblock"] = None
    # A third device only sits in the user's affiliated group.
    hosts.append(
        {
            "mac": "AA:BB:CC:00:00:03",
            "name": "Areen tablet",
            "lastActiveTimestamp": NOW,
            "policy": {"tags": ["8"], "unbound": {"state": False}},
        }
    )
    # A porn block written the box's way for the user.
    payload["policyRules"].append(
        {
            "pid": "30",
            "action": "block",
            "type": "category",
            "target": "porn",
            "tag": ["userTag:7"],
        }
    )
    return payload


def test_toggles_follow_group_network_and_box() -> None:
    snap = build_control_snapshot(_inheritance_payload(), now=NOW)
    tv = snap.find(TargetKind.DEVICE, TV)
    phone = snap.find(TargetKind.DEVICE, PHONE)
    tablet = snap.find(TargetKind.DEVICE, "AA:BB:CC:00:00:03")
    iot = snap.find(TargetKind.GROUP, "5")
    lan = snap.find(TargetKind.NETWORK, "net-1")

    # Ad Block is on for the whole box, so devices without a setting have it.
    assert (tv.toggles["ad_block"], tv.toggle_sources["ad_block"]) == (True, "box")
    assert (iot.toggles["ad_block"], iot.toggle_sources["ad_block"]) == (True, "box")
    # ... unless they turned it off themselves.
    assert (phone.toggles["ad_block"], phone.toggle_sources["ad_block"]) == (
        False,
        "own",
    )
    # From the group, and from the network.
    assert (tv.toggles["safe_search"], tv.toggle_sources["safe_search"]) == (
        True,
        "group",
    )
    assert (tv.toggles["dns_over_https"], tv.toggle_sources["dns_over_https"]) == (
        True,
        "network",
    )
    assert lan.toggle_sources["dns_over_https"] == "own"
    # `false` is "no setting": the group's family false falls through to the box.
    assert iot.toggles["family_protect"] is False
    assert iot.toggle_sources["family_protect"] == "box"
    assert tablet.toggles["unbound"] is False
    assert tablet.toggle_sources["unbound"] == "box"
    # Non-inheriting toggles always report their own state.
    assert tv.toggle_sources["monitoring"] == "own"
    assert tv.as_dict(NOW)["toggle_sources"]["safe_search"] == "group"


def test_user_rules_in_every_form() -> None:
    snap = build_control_snapshot(_inheritance_payload(), now=NOW)
    areen = snap.find(TargetKind.USER, "7")
    phone = snap.find(TargetKind.DEVICE, PHONE)
    tablet = snap.find(TargetKind.DEVICE, "AA:BB:CC:00:00:03")

    # `userTag:7` (the box's form) and `tag:8` (the user's affiliated group).
    assert areen.tiles["porn"].blocked and not areen.tiles["porn"].inherited
    assert areen.apps["youtube"].blocked
    # Devices of the user, whichever way they joined, inherit both.
    for device in (phone, tablet):
        assert device.tiles["porn"].blocked and device.tiles["porn"].inherited
        assert device.apps["youtube"].blocked and device.apps["youtube"].inherited
        assert device.group_names == ["areen"]
    assert areen.member_count == 2


async def test_turning_an_inherited_toggle_off_writes_null() -> None:
    client = _FakeClient()
    coordinator = _FakeCoordinator(_inheritance_payload())
    manager = FirewallaControlManager(coordinator, client)
    tv = _key(manager, TargetKind.DEVICE, TV)

    await manager.async_set_toggle(tv, "ad_block", False)
    assert client.policies[-1] == (TV, {"adblock": None})
    await manager.async_set_toggle(tv, "safe_search", False)
    assert client.policies[-1] == (TV, {"safeSearch": {"state": None}})
    await manager.async_set_toggle(tv, "ad_block", True)
    assert client.policies[-1] == (TV, {"adblock": True})
    # On the box, off is plain false.
    await manager.async_set_toggle("box_box", "ad_block", False)
    assert client.policies[-1] == ("0.0.0.0", {"adblock": False})
    # Non-inheriting toggles keep plain booleans below the box.
    await manager.async_set_toggle(tv, "monitoring", False)
    assert client.policies[-1] == (TV, {"monitor": False})


# --- the app's main feature switches (Ad Block page, ...) ---------------------


def _feature_payload(**features: bool) -> dict[str, Any]:
    payload = _inheritance_payload()
    payload["runtimeFeatures"] = {"adblock": True, "safe_search": True, **features}
    return payload


def test_box_switch_is_the_app_feature_switch() -> None:
    # Box policy says Ad Block applies to all devices, but the feature is off.
    snap = build_control_snapshot(_feature_payload(adblock=False), now=NOW)
    box = snap.find(TargetKind.BOX, "box")
    tv = snap.find(TargetKind.DEVICE, TV)
    assert box.toggles["ad_block"] is False
    assert box.toggle_sources["ad_block"] == "feature"
    assert box.all_devices["ad_block"] is True
    # With the feature off, it is off everywhere, as in the app.
    assert (tv.toggles["ad_block"], tv.toggle_sources["ad_block"]) == (False, "feature")

    snap = build_control_snapshot(_feature_payload(), now=NOW)
    assert snap.find(TargetKind.BOX, "box").toggles["ad_block"] is True
    tv = snap.find(TargetKind.DEVICE, TV)
    assert (tv.toggles["ad_block"], tv.toggle_sources["ad_block"]) == (True, "box")
    # Safe Search: feature on, the group turns it on for the TV.
    assert tv.toggle_sources["safe_search"] == "group"
    # A feature the box does not report keeps reading the box policy.
    box = snap.find(TargetKind.BOX, "box")
    assert box.toggle_sources["family_protect"] == "own"


async def test_box_switch_sends_enable_and_disable_feature() -> None:
    client = _FakeClient()
    manager = FirewallaControlManager(_FakeCoordinator(_feature_payload()), client)

    await manager.async_set_toggle("box_box", "ad_block", False)
    await manager.async_set_toggle("box_box", "safe_search", True)
    assert client.features == [("adblock", False), ("safe_search", True)]
    assert client.policies == []
    # Devices still get their own policy ("Apply To").
    await manager.async_set_toggle(
        _key(manager, TargetKind.DEVICE, TV), "ad_block", True
    )
    assert client.policies == [(TV, {"adblock": True})]
    # Without runtimeFeatures the box policy is written, as before.
    await manager.async_set_toggle("box_box", "family_protect", True)
    assert client.policies[-1] == ("0.0.0.0", {"family": True})


# --- features the app applies with its own rules (Content Filtering, Bypass) ---

STALE = "AA:BB:CC:00:00:04"


def _family_payload(state: bool = True, mode: str = "native") -> dict[str, Any]:
    """The app's Native-mode Content Filtering and Bypass Prevention, as on a box.

    Both live in `policy.app` and as block rules with `purpose: "family"`; the
    old `family_protect` feature flag stays off. Measured on a real box.
    """
    payload = _feature_payload(family_protect=False, bypass_prevention=True)
    payload["policy"]["app"] = {
        "family": {
            "state": state,
            "mode": mode,
            "setting": {"porn": True, "gamble": True, "violence": False, "vpn": True},
        },
        "bypass_prevention": {"state": True, "setting": {"vpn": True}},
    }
    # A device the box has not seen for a long time, in the TV's group.
    payload["hosts"].append(
        {"mac": STALE, "name": "Old phone", "stale": True, "policy": {"tags": ["5"]}}
    )

    def rule(pid: str, target: str, **where: Any) -> dict[str, Any]:
        return {
            "pid": pid,
            "type": "category",
            "action": "block",
            "purpose": "family",
            "target": target,
            "disabled": "0",
            **where,
        }

    payload["policyRules"] += [
        rule("101", "porn", tag=["tag:5"]),
        rule("102", "gamble", tag=["tag:5"]),
        rule("103", "drugs", scope=[PHONE.lower()]),
        rule("104", "vpn", tag=["tag:5"]),
        {**rule("105", "porn", scope=["aa:bb:cc:00:00:03"]), "disabled": "1"},
    ]
    return payload


def test_native_content_filtering_reads_the_apps_rules() -> None:
    snap = build_control_snapshot(_family_payload(), now=NOW)
    box = snap.find(TargetKind.BOX, "box")
    iot = snap.find(TargetKind.GROUP, "5")
    tv = snap.find(TargetKind.DEVICE, TV)
    phone = snap.find(TargetKind.DEVICE, PHONE)
    tablet = snap.find(TargetKind.DEVICE, "AA:BB:CC:00:00:03")
    stale = snap.find(TargetKind.DEVICE, STALE)

    assert snap.rule_toggles == {"family_protect", "bypass_prevention"}
    # The box switch is `policy.app.family.state`, not the old feature flag.
    assert (box.toggles["family_protect"], box.toggle_sources["family_protect"]) == (
        True,
        "feature",
    )
    assert iot.toggles["family_protect"] is True
    assert (tv.toggles["family_protect"], tv.toggle_sources["family_protect"]) == (
        True,
        "group",
    )
    assert phone.toggle_sources["family_protect"] == "own"
    assert phone.toggles["family_protect"] is True
    # A paused rule does not count.
    assert tablet.toggles["family_protect"] is False
    assert stale.toggles["family_protect"] is True and stale.stale
    # Counted like the app's "Apply To": devices the box has not marked stale.
    assert box.applied_devices["family_protect"] == 2
    assert box.as_dict(NOW)["applied_devices"]["family_protect"] == 2
    # The VPN rule is Bypass Prevention's, not Content Filtering's.
    assert (
        tv.toggles["bypass_prevention"],
        tv.toggle_sources["bypass_prevention"],
    ) == (
        True,
        "group",
    )
    assert phone.toggles["bypass_prevention"] is False
    assert box.toggles["bypass_prevention"] is True
    assert box.applied_devices["bypass_prevention"] == 1
    # These rules are features, not the app's block tiles.
    assert not tv.tiles["porn"].blocked


def test_native_content_filtering_off_and_other_modes() -> None:
    snap = build_control_snapshot(_family_payload(state=False), now=NOW)
    tv = snap.find(TargetKind.DEVICE, TV)
    assert snap.find(TargetKind.BOX, "box").toggles["family_protect"] is False
    assert (tv.toggles["family_protect"], tv.toggle_sources["family_protect"]) == (
        False,
        "feature",
    )
    assert snap.find(TargetKind.BOX, "box").applied_devices["family_protect"] == 0

    # Outside Native mode Content Filtering is the `family` policy, as before.
    snap = build_control_snapshot(_family_payload(mode="dns"), now=NOW)
    assert snap.rule_toggles == {"bypass_prevention"}
    tv = snap.find(TargetKind.DEVICE, TV)
    assert tv.toggle_sources["family_protect"] == "feature"


async def test_rule_managed_toggles_are_changed_in_the_app() -> None:
    client = _FakeClient()
    manager = FirewallaControlManager(_FakeCoordinator(_family_payload()), client)
    tv = _key(manager, TargetKind.DEVICE, TV)

    for key, toggle in (
        ("box_box", "family_protect"),
        (tv, "family_protect"),
        (tv, "bypass_prevention"),
    ):
        with pytest.raises(FirewallaControlError, match="Firewalla app"):
            await manager.async_set_toggle(key, toggle, True)
    assert client.features == []
    assert client.policies == []
    # Bypass Prevention's own switch is still the feature flag.
    await manager.async_set_toggle("box_box", "bypass_prevention", False)
    assert client.features == [("bypass_prevention", False)]

    assert manager.content_filtering == {
        "mode": "native",
        "on": True,
        "blocks": ["gamble", "porn"],
    }
    manager = FirewallaControlManager(_FakeCoordinator(_payload()), _FakeClient())
    assert manager.content_filtering is None


# --- rules and schedules (the app's Rules page) ---------------------------------

from custom_components.local_firewalla.controls.rules import (  # noqa: E402
    RuleError,
    build_rule_entries,
    build_rule_payload,
    parse_schedule,
    read_schedule,
    schedule_fields,
)


def test_schedules_round_trip() -> None:
    daily = parse_schedule({"mode": "daily", "start": "21:00", "end": "7:00"})
    fields = schedule_fields(daily)
    # Overnight: 21:00 to 07:00 is ten hours.
    assert fields["cronTime"] == "0 21 * * *"
    assert fields["duration"] == str(10 * 3600)
    assert fields["idleTs"] == "" and fields["expireTs"] == ""
    assert read_schedule(fields).as_dict()["label"] == "Every day 21:00-07:00"

    weekly = parse_schedule(
        {"mode": "weekly", "start": "18:30", "end": "20:00", "days": ["mon", "wed", 5]}
    )
    fields = schedule_fields(weekly)
    assert fields["cronTime"] == "30 18 * * 1,3,5"
    assert fields["duration"] == "5400"
    back = read_schedule(fields)
    assert (back.mode, back.start, back.end, back.days) == (
        "weekly",
        "18:30",
        "20:00",
        [1, 3, 5],
    )
    assert back.as_dict()["label"] == "Mon, Wed, Fri 18:30-20:00"
    # All seven days is every day.
    assert (
        parse_schedule(
            {"mode": "weekly", "start": "1:00", "end": "2:00", "days": list(range(7))}
        ).mode
        == "daily"
    )

    start = time.time() + 3600
    once = parse_schedule({"mode": "once", "start_at": start, "end_at": start + 1800})
    fields = schedule_fields(once)
    # A future start waits paused until idleTs; the rule deletes itself at the end.
    assert fields["idleTs"] == str(int(start))
    assert fields["disabled"] == "1"
    assert fields["expireTs"] == str(int(start + 1800))
    assert fields["autoDeleteWhenExpires"] == "1"
    assert fields["cronTime"] == ""
    assert read_schedule(fields).mode == "once"
    # Always clears every schedule field.
    assert set(schedule_fields(parse_schedule(None)).values()) == {""}


@pytest.mark.parametrize(
    "data",
    [
        {"mode": "sometimes"},
        {"mode": "daily", "start": "21:00"},
        {"mode": "daily", "start": "25:00", "end": "07:00"},
        {"mode": "daily", "start": "07:00", "end": "7:00"},
        {"mode": "weekly", "start": "07:00", "end": "08:00", "days": []},
        {"mode": "weekly", "start": "07:00", "end": "08:00", "days": ["funday"]},
        {"mode": "once", "start_at": NOW, "end_at": NOW - 1},
        {"mode": "once", "start_at": 100, "end_at": 200},
    ],
)
def test_bad_schedules(data: dict[str, Any]) -> None:
    with pytest.raises(RuleError):
        parse_schedule(data)


def _rules_payload() -> dict[str, Any]:
    payload = _payload()
    payload["policyRules"] += [
        {
            "pid": "40",
            "action": "allow",
            "type": "dns",
            "target": "school.example",
            "tag": ["userTag:7"],
            "hitCount": "12",
            "lastHitTs": str(NOW * 1000),
            "notes": "homework",
        },
        {
            "pid": "41",
            "action": "block",
            "type": "country",
            "target": "ru",
            "tag": ["intf:net-1"],
        },
        {
            "pid": "42",
            "action": "block",
            "type": "dns",
            "target": "ads.example",
            "purpose": "bypass_prevention",
        },
    ]
    return payload


def test_rules_list_like_the_app() -> None:
    payload = _rules_payload()
    snap = build_control_snapshot(payload, now=NOW)
    rules = {r.rule_id: r for r in build_rule_entries(payload, snap, now=NOW)}

    assert "42" not in rules  # feature-managed rules are not listed
    assert [r.rule_id for r in build_rule_entries(payload, snap, now=NOW)][:2] == [
        "41",
        "40",
    ]
    school = rules["40"]
    assert (school.action, school.target_type, school.target) == (
        "allow",
        "domain",
        "school.example",
    )
    assert school.scope_label == "areen"
    assert school.scope_key == snap.find(TargetKind.USER, "7").unique_key
    assert (school.hits, school.last_hit, school.notes) == (12, NOW, "homework")
    assert rules["41"].scope_label == "LAN 1"
    assert rules["41"].target_label == "RU"
    # Category, app, internet, all devices and the backing-tag user form.
    assert (
        rules["10"].target_type,
        rules["10"].target_label,
        rules["10"].scope_label,
    ) == (
        "category",
        "Gaming",
        "IOT",
    )
    assert (rules["12"].target_type, rules["12"].target, rules["12"].scope_label) == (
        "app",
        "youtube",
        "areen",
    )
    assert (rules["11"].target_type, rules["11"].scope_label) == (
        "internet",
        "Living room TV",
    )
    assert rules["11"].ends_at == NOW + 1200
    assert rules["15"].scope_key is None and rules["15"].scope_label == "All Devices"
    assert rules["13"].paused
    # The scheduled gamble rule shows its schedule.
    assert rules["16"].schedule.mode != "always"
    assert rules["40"].as_dict()["schedule"]["label"] == "Always"


def test_new_rule_payloads() -> None:
    def build(**kwargs: Any) -> dict[str, Any]:
        base = {
            "action": "block",
            "target_type": "domain",
            "value": "x.com",
            "scope_kind": TargetKind.BOX,
            "scope_mac": None,
            "scope_tags": [],
        }
        return build_rule_payload(**(base | kwargs))

    rule = build(value="https://Tiktok.com/foo", notes=" no ")
    assert (rule["type"], rule["target"], rule["direction"]) == (
        "dns",
        "tiktok.com",
        "outbound",
    )
    assert rule["scope"] == [] and "tag" not in rule and rule["notes"] == "no"
    rule = build(
        action="allow",
        target_type="ip",
        value="10.0.0.0/8",
        scope_kind=TargetKind.DEVICE,
        scope_mac=TV,
    )
    assert (rule["action"], rule["type"], rule["scope"]) == ("allow", "net", [TV])
    rule = build(
        target_type="country",
        value="cn",
        scope_kind=TargetKind.USER,
        scope_tags=["userTag:7", "tag:8"],
    )
    assert (rule["type"], rule["target"], rule["tag"]) == (
        "country",
        "CN",
        ["userTag:7"],
    )
    rule = build(target_type="app", value="youtube")
    assert (rule["type"], rule["target"], rule["app_name"]) == (
        "category",
        "TLX-fw-youtube",
        "youtube",
    )
    rule = build(
        target_type="internet", value="", scope_kind=TargetKind.DEVICE, scope_mac=TV
    )
    assert (rule["type"], rule["target"], rule["scope"]) == ("mac", TV, [])
    rule = build(
        target_type="internet",
        value="",
        scope_kind=TargetKind.GROUP,
        scope_tags=["tag:5"],
    )
    assert (rule["target"], rule["tag"]) == ("TAG", ["tag:5"])
    rule = build(
        schedule=parse_schedule({"mode": "daily", "start": "22:00", "end": "06:00"})
    )
    assert (rule["cronTime"], rule["duration"]) == ("0 22 * * *", "28800")
    assert "idleTs" not in rule and "expire" not in rule
    rule = build(minutes=30)
    assert (rule["expire"], rule["autoDeleteWhenExpires"]) == ("1800", "1")

    for bad in (
        {"action": "maybe"},
        {"target_type": "port"},
        {"value": "not a domain"},
        {"target_type": "country", "value": "USA"},
        {"target_type": "ip", "value": "evil"},
        {"target_type": "internet", "value": ""},
        {
            "minutes": 5,
            "schedule": parse_schedule(
                {"mode": "daily", "start": "1:00", "end": "2:00"}
            ),
        },
    ):
        with pytest.raises(RuleError):
            build(**bad)


async def test_manager_rule_actions() -> None:
    client = _FakeClient()
    coordinator = _FakeCoordinator(_rules_payload())
    manager = FirewallaControlManager(coordinator, client)
    iot = _key(manager, TargetKind.GROUP, "5")

    rule_id = await manager.async_add_rule(
        action="block",
        match="domain",
        value="roblox.com",
        scope=iot,
        schedule=parse_schedule(
            {"mode": "weekly", "start": "20:00", "end": "23:00", "days": ["fri", "sat"]}
        ),
    )
    assert rule_id == "99"
    created = client.created[-1]
    assert (
        created["target"],
        created["tag"],
        created["cronTime"],
        created["duration"],
    ) == (
        "roblox.com",
        ["tag:5"],
        "0 20 * * 5,6",
        "10800",
    )
    with pytest.raises(FirewallaControlError):
        await manager.async_add_rule(action="block", match="domain", value="bad domain")

    await manager.async_set_rule_schedule(
        "40", parse_schedule({"mode": "daily", "start": "08:00", "end": "15:00"})
    )
    update = client.updated[-1]
    assert (
        update["pid"],
        update["cronTime"],
        update["duration"],
        update["expire"],
    ) == (
        "40",
        "0 8 * * *",
        str(7 * 3600),
        "",
    )
    await manager.async_set_rule_schedule("16", parse_schedule({"mode": "always"}))
    assert client.updated[-1]["cronTime"] == "" and client.updated[-1]["duration"] == ""

    await manager.async_update_rule("40", action="block", notes="  ")
    assert (client.updated[-1]["action"], client.updated[-1]["notes"]) == ("block", "")
    await manager.async_pause_rule("40", minutes=60)
    await manager.async_resume_rule("13")
    assert client.paused[-2:] == [("40", True), ("13", False)]
    await manager.async_delete_rule("41")
    assert client.deleted[-1] == "41"
    with pytest.raises(FirewallaControlError):
        await manager.async_delete_rule("nope")
    assert coordinator.refreshes == 7


async def test_scheduled_block_keeps_the_always_block() -> None:
    manager, client, _ = _manager()
    iot = _key(manager, TargetKind.GROUP, "5")
    await manager.async_block(
        iot,
        "social",
        schedule=parse_schedule({"mode": "daily", "start": "22:00", "end": "07:00"}),
    )
    # A scheduled block is an extra rule; nothing is deleted.
    assert client.deleted == []
    rule = client.created[-1]
    assert (rule["target"], rule["tag"], rule["cronTime"], rule["duration"]) == (
        "social",
        ["tag:5"],
        "0 22 * * *",
        str(9 * 3600),
    )
    assert "expire" not in rule


async def test_rule_services(hass: HomeAssistant) -> None:
    """add_rule, set_rule_schedule, list_rules and a scheduled block service."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="license-123",
        title="Firewalla (192.168.200.1)",
        data={
            CONF_LICENSE: "license-123",
            CONF_HOST: "192.168.200.1",
            CONF_GID: "gid-123",
            CONF_EID: "eid-123",
            CONF_AID: "aid-123",
            CONF_SYMMETRIC_KEY: "symmetric-key",
        },
        options={"control_devices": [], "control_tiles": [], "control_toggles": []},
    )
    entry.add_to_hass(hass)
    client = "custom_components.local_firewalla.api.client.FirewallaApiClient"
    with (
        patch(
            f"{client}.async_get_runtime_init_payload", return_value=_rules_payload()
        ),
        patch(f"{client}.build_runtime_snapshot", return_value=_snapshot()),
        patch(
            f"{client}.async_create_rule_raw", new=AsyncMock(return_value="77")
        ) as create,
        patch(f"{client}.async_update_rule_raw", new=AsyncMock()) as update,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.services.async_call(
            DOMAIN,
            "add_rule",
            {
                "action": "block",
                "match": "domain",
                "value": "roblox.com",
                "target": "IOT",
                "schedule": "weekly",
                "start": "20:00",
                "end": "22:30",
                "days": ["sat", "sun"],
            },
            blocking=True,
            return_response=True,
        )
        assert result == {"rule_id": "77"}
        rule = create.await_args.args[0]
        assert (rule["tag"], rule["cronTime"], rule["duration"]) == (
            ["tag:5"],
            "0 20 * * 0,6",
            "9000",
        )

        await hass.services.async_call(
            DOMAIN,
            "block",
            {
                "target": "box",
                "block": "social",
                "schedule": "daily",
                "start": "09:00",
                "end": "17:00",
            },
            blocking=True,
        )
        assert create.await_args.args[0]["cronTime"] == "0 9 * * *"

        await hass.services.async_call(
            DOMAIN, "set_rule_schedule", {"rule_id": "41"}, blocking=True
        )
        assert update.await_args.args[0]["pid"] == "41"
        assert update.await_args.args[0]["cronTime"] == ""

        listed = await hass.services.async_call(
            DOMAIN, "list_rules", {}, blocking=True, return_response=True
        )
        rules = {r["id"]: r for r in listed["boxes"][0]["rules"]}
        assert rules["40"]["scope_label"] == "areen"
        assert rules["40"]["action"] == "allow"

        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "add_rule",
                {
                    "action": "block",
                    "match": "domain",
                    "value": "x.com",
                    "schedule": "weekly",
                    "start": "20:00",
                    "end": "21:00",
                },
                blocking=True,
            )


# --- Disturb, rule names and the Controls page -------------------------------------


def _disturb_payload() -> dict[str, Any]:
    payload = _rules_payload()
    payload["policyRules"] += [
        {
            "pid": "50",
            "action": "disturb",
            "type": "category",
            "target": "TLX-dt-tiktok",
            "app_name": "tiktok",
            "disturbLevel": "high",
            "disturbMethod": "{}",
            "scope": [TV],
            "_name": "TV TikTok",
        },
        {
            "pid": "51",
            "action": "block",
            "type": "category",
            "target": "nrd",
        },
    ]
    payload["policy"]["adblock_ext"] = {
        "userconfig": {"ads": "on", "ads-adv": "off"},
        "fastmode": True,
    }
    payload["runtimeFeatures"] = {
        "region_blocking_tld": True,
        "bypass_prevention": True,
    }
    payload["hosts"][0]["policy"]["bypass_prevention"] = True
    return payload


def test_disturb_and_names_in_the_rules_list() -> None:
    payload = _disturb_payload()
    snap = build_control_snapshot(payload, now=NOW)
    rules = {r.rule_id: r for r in build_rule_entries(payload, snap, now=NOW)}
    tiktok = rules["50"]
    assert (tiktok.action, tiktok.target_type, tiktok.target) == (
        "disturb",
        "app",
        "tiktok",
    )
    assert (tiktok.disturb_level, tiktok.name) == ("high", "TV TikTok")
    assert tiktok.disturb_method is None
    assert tiktok.as_dict()["name"] == "TV TikTok"
    assert rules["40"].disturb_level is None
    # A Disturb rule is never a block tile.
    tv_tiktok = snap.find(TargetKind.DEVICE, TV).apps.get("tiktok")
    assert tv_tiktok is None or not tv_tiktok.blocked


def test_disturb_payloads() -> None:
    base = {
        "target_type": "app",
        "value": "youtube",
        "scope_kind": TargetKind.DEVICE,
        "scope_mac": TV,
        "scope_tags": [],
    }
    rule = build_rule_payload(action="disturb", name=" Slow YouTube ", **base)
    assert (rule["action"], rule["target"], rule["app_name"]) == (
        "disturb",
        "TLX-dt-youtube",
        "youtube",
    )
    assert (rule["disturbLevel"], rule["disturbMethod"], rule["_name"]) == (
        "moderate",
        {},
        "Slow YouTube",
    )
    rule = build_rule_payload(
        action="disturb",
        disturb_level="custom",
        disturb_method={"rateLimit": 512, "dropPacketRate": 10, "increaseLatency": 0},
        **base,
    )
    assert rule["disturbMethod"] == {"rateLimit": 512, "dropPacketRate": 10}
    for bad in (
        {"disturb_level": "furious"},
        {"disturb_level": "custom"},
        {"disturb_level": "custom", "disturb_method": {"dropPacketRate": 101}},
    ):
        with pytest.raises(RuleError):
            build_rule_payload(action="disturb", **(base | bad))
    with pytest.raises(RuleError):
        build_rule_payload(
            action="disturb", **(base | {"target_type": "country", "value": "RU"})
        )


async def test_change_a_rule_to_and_from_disturb() -> None:
    client = _FakeClient()
    manager = FirewallaControlManager(_FakeCoordinator(_disturb_payload()), client)

    await manager.async_update_rule("12", action="disturb", disturb_level="high")
    update = client.updated[-1]
    assert (update["action"], update["target"], update["disturbLevel"]) == (
        "disturb",
        "TLX-dt-youtube",
        "high",
    )
    await manager.async_update_rule("50", action="block")
    update = client.updated[-1]
    assert (update["action"], update["target"], update["disturbLevel"]) == (
        "block",
        "TLX-fw-tiktok",
        "",
    )
    await manager.async_update_rule(
        "50", disturb_level="custom", disturb_method={"increaseLatency": 300}
    )
    assert client.updated[-1]["disturbMethod"] == {"increaseLatency": 300}
    assert "action" not in client.updated[-1]
    await manager.async_update_rule("40", name=" School ", notes="x")
    assert (client.updated[-1]["_name"], client.updated[-1]["notes"]) == ("School", "x")
    with pytest.raises(FirewallaControlError):
        await manager.async_update_rule("41", action="disturb")  # a country

    rule_id = await manager.async_add_rule(
        action="disturb",
        match="internet",
        value="",
        scope=_key(manager, TargetKind.DEVICE, TV),
        name="Slow TV",
    )
    assert rule_id == "99"
    created = client.created[-1]
    assert (
        created["type"],
        created["target"],
        created["_name"],
        created["disturbLevel"],
    ) == (
        "mac",
        TV,
        "Slow TV",
        "moderate",
    )


async def test_controls_page_items() -> None:
    client = _FakeClient()
    manager = FirewallaControlManager(_FakeCoordinator(_disturb_payload()), client)
    box = manager.snapshot.find(TargetKind.BOX, "box")
    tv = manager.snapshot.find(TargetKind.DEVICE, TV)

    # Threat filtering tiles are on the box only.
    assert (
        box.tiles["new_domains"].blocked and not box.tiles["lookalike_domains"].blocked
    )
    assert "new_domains" not in tv.tiles
    await manager.async_block("box_box", "lookalike_domains", use_timer_choice=False)
    assert (client.created[-1]["type"], client.created[-1]["target"]) == (
        "category",
        "lookalike_domain",
    )
    # Block Regional TLDs is a box feature switch.
    assert box.toggles["regional_tlds"] is True
    assert "regional_tlds" not in tv.toggles
    await manager.async_set_toggle("box_box", "regional_tlds", False)
    assert client.features[-1] == ("region_blocking_tld", False)
    # Bypass Prevention: feature on the box, own setting on the TV.
    assert box.toggles["bypass_prevention"] is True
    assert (
        tv.toggles["bypass_prevention"],
        tv.toggle_sources["bypass_prevention"],
    ) == (
        True,
        "own",
    )
    await manager.async_set_toggle(
        _key(manager, TargetKind.DEVICE, TV), "bypass_prevention", False
    )
    assert client.policies[-1] == (TV, {"bypass_prevention": None})

    # Ad Block mode keeps the rest of the config.
    assert manager.adblock_mode == "default"
    await manager.async_set_adblock_mode("strict")
    assert client.policies[-1] == (
        "0.0.0.0",
        {
            "adblock_ext": {
                "userconfig": {"ads": "on", "ads-adv": "on"},
                "fastmode": True,
            }
        },
    )


async def test_adblock_mode_needs_the_app_first() -> None:
    manager, _, _ = _manager()
    assert manager.adblock_mode is None
    with pytest.raises(FirewallaControlError):
        await manager.async_set_adblock_mode("strict")


# --- Smart Queue, Routes and VPN --------------------------------------------------

WAN_UUID = "wan-0001"


def _network_payload() -> dict[str, Any]:
    payload = _rules_payload()
    payload["policy"]["qos"] = {"state": True, "qdisc": "fq_codel"}
    payload["policy"]["vpn"] = {"state": False, "externalPort": "1194"}
    payload["policy"]["vpnClient"] = {
        "multiClients": [
            {"type": "wireguard", "state": True, "wireguard": {"profileId": "wg1"}}
        ]
    }
    payload["hosts"][0]["policy"]["qos"] = False
    payload["hosts"][0]["policy"]["vpnClient"] = {"state": True, "profileId": "wg1"}
    payload["wgvpnClientProfiles"] = [
        {
            "profileId": "wg1",
            "settings": {"displayName": "Office"},
            "status": True,
            "internet": True,
        }
    ]
    payload["ovpnClientProfiles"] = [
        {"profileId": "ov2", "type": "openvpn", "settings": {}, "status": False}
    ]
    payload["policyRules"] += [
        {
            "pid": "60",
            "action": "qos",
            "type": "category",
            "target": "games",
            "trafficDirection": "download",
            "priority": "2",
            "scope": [TV],
        },
        {
            "pid": "61",
            "action": "route",
            "type": "mac",
            "target": TV,
            "wanUUID": "VC:wg1",
            "routeType": "soft",
        },
    ]
    return payload


def _network_manager() -> tuple[FirewallaControlManager, _FakeClient]:
    client = _FakeClient()
    manager = FirewallaControlManager(
        _FakeCoordinator(_network_payload()),
        client,
        wans=lambda: [(WAN_UUID, "Fiber")],
    )
    return manager, client


def test_smart_queue_and_routes_in_the_rules_list() -> None:
    manager, _ = _network_manager()
    rules = {r.rule_id: r for r in manager.rules}
    games = rules["60"]
    assert (games.action, games.target_type, games.scope_label) == (
        "qos",
        "category",
        "Living room TV",
    )
    assert games.qos == {
        "direction": "download",
        "priority": "high",
        "rate_limit": None,
    }
    assert games.editable
    route = rules["61"]
    assert route.route == {"via": "VC:wg1", "via_label": "Office", "strict": False}
    assert route.target_type == "internet"
    assert rules["40"].qos is None and rules["40"].route is None


def test_smart_queue_and_route_payloads() -> None:
    base = {
        "scope_kind": TargetKind.DEVICE,
        "scope_mac": TV,
        "scope_tags": [],
    }
    rule = build_rule_payload(
        action="qos",
        target_type="category",
        value="av",
        qos={"direction": "upload", "priority": "low", "rate_limit": 20},
        **base,
    )
    assert (rule["trafficDirection"], rule["priority"], rule["rateLimit"]) == (
        "upload",
        6,
        20,
    )
    assert rule["scope"] == [TV]
    rule = build_rule_payload(
        action="route",
        target_type="internet",
        value="",
        route={"via": WAN_UUID},
        **base,
    )
    assert (rule["type"], rule["target"], rule["wanUUID"], rule["routeType"]) == (
        "mac",
        TV,
        WAN_UUID,
        "hard",
    )
    assert rule["direction"] == "outbound"
    for bad in (
        {"action": "qos", "target_type": "app", "value": "youtube"},
        {"action": "qos", "qos": {"priority": "urgent"}},
        {"action": "qos", "qos": {"rate_limit": 20000}},
        {"action": "route", "route": {}},
    ):
        with pytest.raises(RuleError):
            build_rule_payload(
                **({"target_type": "domain", "value": "x.example"} | base | bad)
            )


def test_vpn_clients_and_switches() -> None:
    manager, _ = _network_manager()
    clients = {c.profile_id: c for c in manager.vpn_clients}
    office = clients["wg1"]
    assert (office.name, office.vpn_type, office.enabled, office.connected) == (
        "Office",
        "wireguard",
        True,
        True,
    )
    assert (clients["ov2"].name, clients["ov2"].enabled) == ("ov2", False)
    assert [e["name"] for e in manager.exits] == ["Fiber", "Office", "ov2"]

    box = manager.snapshot.find(TargetKind.BOX, "box")
    tv = manager.snapshot.find(TargetKind.DEVICE, TV)
    assert box.toggles["smart_queue"] is True and box.toggles["vpn_server"] is False
    assert tv.toggles["smart_queue_device"] is False
    phone = manager.snapshot.find(TargetKind.DEVICE, PHONE)
    assert phone.toggles["smart_queue_device"] is True  # on when unset
    assert manager.target_vpn(tv.unique_key) == "wg1"


_WG_KEY = "A" * 43 + "="


def _vpn_server_config() -> dict[str, Any]:
    return {
        "ncid": "n1",
        "ts": 1,
        "interface": {
            "phy": {"eth0": {"enabled": True}},
            "wireguard": {
                "wg0": {
                    "enabled": False,
                    "listenPort": 51820,
                    "privateKey": _WG_KEY,
                    "peers": [{"publicKey": "p1", "presharedKey": "s1"}],
                },
                "wg_ap": {"enabled": True, "assetsController": True},
                "wg1": {"enabled": True, "mspId": "msp-1"},
            },
            "amneziawg": {"awg0": {"enabled": True, "privateKey": _WG_KEY, "jc": 4}},
        },
    }


def _vpn_server_manager() -> tuple[
    FirewallaControlManager, _FakeClient, _FakeCoordinator
]:
    client = _FakeClient()
    coordinator = _FakeCoordinator(_payload() | {"networkConfig": _vpn_server_config()})
    return FirewallaControlManager(coordinator, client), client, coordinator


def test_vpn_server_states() -> None:
    manager, _, _ = _vpn_server_manager()
    box = manager.snapshot.find(TargetKind.BOX, "box")
    # Access point and mesh interfaces are on, but are not the user's server.
    assert box.toggles["wireguard_server"] is False
    assert box.toggles["amneziawg_server"] is True

    # No switch for a server the box does not have.
    plain, _, _ = _manager()
    toggles = plain.snapshot.find(TargetKind.BOX, "box").toggles
    assert "wireguard_server" not in toggles and "amneziawg_server" not in toggles
    assert "vpn_server" in toggles


def test_find_vpn_server_with_several_or_odd_entries() -> None:
    own, other = {"enabled": True}, {"enabled": False}
    both = {"interface": {"wireguard": {"wg5": other, "wg0": own}}}
    assert find_vpn_server(both, "wireguard") is own
    only = {"interface": {"wireguard": {"wg5": other}}}
    assert find_vpn_server(only, "wireguard") is other
    unclear = {"interface": {"wireguard": {"wg5": other, "wg6": own}}}
    assert find_vpn_server(unclear, "wireguard") is None
    for config in (None, {}, {"interface": None}, {"interface": {"wireguard": []}}):
        assert find_vpn_server(config, "wireguard") is None


@pytest.mark.parametrize(
    ("toggle", "category", "interface", "turn_on"),
    [
        ("wireguard_server", "wireguard", "wg0", True),
        ("amneziawg_server", "amneziawg", "awg0", False),
    ],
)
async def test_vpn_server_switch_changes_only_its_flag(
    toggle: str, category: str, interface: str, turn_on: bool
) -> None:
    manager, client, coordinator = _vpn_server_manager()
    # The box changed since the last update: the write builds on a fresh read.
    fresh = _vpn_server_config() | {"ncid": "n2", "dns": {"eth0": {}}}
    client.replies["networkConfig"] = fresh

    await manager.async_set_toggle("box_box", toggle, turn_on)

    expected = _vpn_server_config() | {"ncid": "n2", "dns": {"eth0": {}}}
    expected["interface"][category][interface]["enabled"] = turn_on
    (written,) = client.network_configs
    assert written.pop("ts") > expected.pop("ts")
    assert written == expected
    assert client.policies == []
    assert coordinator.refreshes == 1


async def test_vpn_server_switches_do_not_overlap() -> None:
    manager, client, _ = _vpn_server_manager()
    steps: list[str] = []

    async def _read(item: str, value: dict[str, Any] | None = None) -> dict[str, Any]:
        steps.append("read")
        await asyncio.sleep(0)
        return _vpn_server_config()

    async def _write(config: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(0)
        steps.append("write")
        return {}

    client.async_get_item = _read
    client.async_set_network_config = _write
    await asyncio.gather(
        manager.async_set_toggle("box_box", "wireguard_server", True),
        manager.async_set_toggle("box_box", "amneziawg_server", False),
    )
    assert steps == ["read", "write", "read", "write"]


async def test_vpn_server_switch_refuses_an_unsafe_write() -> None:
    manager, client, _ = _vpn_server_manager()
    for key in (None, "", "*** redacted ***"):
        config = _vpn_server_config()
        config["interface"]["wireguard"]["wg0"]["privateKey"] = key
        client.replies["networkConfig"] = config
        with pytest.raises(FirewallaControlError, match="did not report"):
            await manager.async_set_toggle("box_box", "wireguard_server", True)

    # Removed in the app since the last update.
    client.replies["networkConfig"] = {"interface": {}}
    with pytest.raises(FirewallaControlError, match="not set up"):
        await manager.async_set_toggle("box_box", "wireguard_server", True)

    # Already as asked: nothing to write.
    client.replies["networkConfig"] = _vpn_server_config()
    await manager.async_set_toggle("box_box", "wireguard_server", False)
    assert client.network_configs == []


async def test_vpn_and_route_actions() -> None:
    manager, client = _network_manager()

    await manager.async_set_vpn_client("ov2", True)
    # The command is what connects it; the policy keeps it that way.
    assert client.commands[-1] == (
        "startVpnClient",
        {"type": "openvpn", "profileId": "ov2"},
    )
    assert client.policies[-1] == (
        "0.0.0.0",
        {
            "vpnClient": {
                "multiClients": [
                    {
                        "type": "wireguard",
                        "state": True,
                        "wireguard": {"profileId": "wg1"},
                    },
                    {"type": "openvpn", "state": True, "openvpn": {"profileId": "ov2"}},
                ]
            }
        },
    )
    await manager.async_set_vpn_client("office", False)
    assert client.commands[-1] == (
        "stopVpnClient",
        {"type": "wireguard", "profileId": "wg1"},
    )
    # Like the app: a client that was stopped is taken off the list.
    assert client.policies[-1] == ("0.0.0.0", {"vpnClient": {"multiClients": []}})
    with pytest.raises(FirewallaControlError):
        await manager.async_set_vpn_client("nope", True)

    phone = _key(manager, TargetKind.DEVICE, PHONE)
    await manager.async_set_target_vpn(phone, "Office")
    assert client.policies[-1] == (
        PHONE,
        {"vpnClient": {"state": True, "profileId": "wg1"}},
    )
    tv = _key(manager, TargetKind.DEVICE, TV)
    await manager.async_set_target_vpn(tv, None)
    assert client.policies[-1] == (
        TV,
        {"vpnClient": {"state": False, "profileId": "wg1"}},
    )
    with pytest.raises(FirewallaControlError):
        await manager.async_set_target_vpn(_key(manager, TargetKind.BOX, "box"), "wg1")

    await manager.async_add_rule(
        action="route",
        match="domain",
        value="netflix.com",
        scope=tv,
        route={"via": "fiber", "strict": False},
    )
    created = client.created[-1]
    assert (created["wanUUID"], created["routeType"], created["scope"]) == (
        WAN_UUID,
        "soft",
        [TV],
    )
    with pytest.raises(FirewallaControlError):
        await manager.async_add_rule(
            action="route", match="domain", value="x.example", route={"via": "moon"}
        )

    await manager.async_update_rule("60", qos={"rate_limit": 50})
    update = client.updated[-1]
    assert (update["rateLimit"], update["priority"], update["trafficDirection"]) == (
        50,
        2,
        "download",
    )
    await manager.async_update_rule("61", route={"via": "Fiber"})
    assert client.updated[-1]["wanUUID"] == WAN_UUID
    assert client.updated[-1]["routeType"] == "soft"
    with pytest.raises(FirewallaControlError):
        await manager.async_update_rule("60", action="block")
    with pytest.raises(FirewallaControlError):
        await manager.async_update_rule("40", qos={"priority": "low"})


async def test_network_services_and_entities(hass: HomeAssistant) -> None:
    """Smart Queue / route services, VPN services and the VPN entities."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="license-123",
        title="Firewalla (192.168.200.1)",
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
            "control_toggles": ["smart_queue", "vpn_server", "amneziawg_server"],
        },
    )
    entry.add_to_hass(hass)
    client = "custom_components.local_firewalla.api.client.FirewallaApiClient"
    with (
        patch(
            f"{client}.async_get_runtime_init_payload",
            return_value=_network_payload() | {"networkConfig": _vpn_server_config()},
        ),
        patch(f"{client}.build_runtime_snapshot", return_value=_snapshot()),
        patch(
            f"{client}.async_create_rule_raw", new=AsyncMock(return_value="78")
        ) as create,
        patch(f"{client}.async_update_rule_raw", new=AsyncMock()) as update,
        patch(f"{client}.async_set_network_config", new=AsyncMock()) as set_network,
        patch(
            f"{client}.async_set_target_policy", new=AsyncMock(return_value={})
        ) as set_policy,
        patch(
            f"{client}.async_get_item",
            new=AsyncMock(
                side_effect=lambda item, value=None: {
                    "externalScanResults": _EXTERNAL_SCAN,
                    "weakPasswordScanTasks": _WEAK_SCAN,
                    "networkConfig": _vpn_server_config(),
                }[item]
            ),
        ),
        patch(
            f"{client}.async_run_command", new=AsyncMock(return_value=_WEAK_SCAN)
        ) as run_command,
        patch(f"{client}.async_set_item", new=AsyncMock(return_value={})) as set_item,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # Scan page: buttons and result sensors on the box.
        registry = er.async_get(hass)
        ids = {
            e.unique_id: e.entity_id
            for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        ports = hass.states.get(
            ids["license-123_control_box_box_scan_result_open_ports"]
        )
        assert ports.state == "2"
        # The WAN's name when the box reports it, else its uuid.
        assert ports.attributes["ports"][0]["port"] == "443"
        weak = hass.states.get(
            ids["license-123_control_box_box_scan_result_vulnerabilities"]
        )
        assert weak.state == "1"
        assert "password" not in str(weak.attributes)
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": ids["license-123_control_box_box_scan_vulnerabilities"]},
            blocking=True,
        )
        assert run_command.await_args.args[0] == "scheduleWeakPasswordScanTask"
        found = await hass.services.async_call(
            DOMAIN, "get_scan_results", {}, blocking=True, return_response=True
        )
        assert found["boxes"][0]["external"]["open_ports"] == 2
        await hass.services.async_call(
            DOMAIN,
            "add_dns_override",
            {"domain": "nas.home", "address": "192.168.1.20"},
            blocking=True,
            return_response=True,
        )
        assert create.await_args.args[0]["action"] == "address"
        await hass.services.async_call(
            DOMAIN, "dap_restart_learning", {"target": TV}, blocking=True
        )
        assert run_command.await_args.args[0] == "dap"

        # Users and the data plan.
        await hass.services.async_call(
            DOMAIN, "create_user", {"name": "Kids"}, blocking=True, return_response=True
        )
        assert run_command.await_args.args[0] == "tag:create"
        await hass.services.async_call(
            DOMAIN, "rename_user", {"user": "areen", "name": "Areen"}, blocking=True
        )
        assert set_item.await_args.args == ("tag", {"name": "Areen"})
        await hass.services.async_call(
            DOMAIN,
            "set_user_devices",
            {"user": "user:7", "devices": [TV]},
            blocking=True,
        )
        assert set_policy.await_args_list[-2].args == (
            TV,
            {"userTags": [], "tags": ["5", "8"]},
        )
        await hass.services.async_call(
            DOMAIN, "set_data_plan", {"total_gb": 500, "reset_day": 2}, blocking=True
        )
        assert set_item.await_args.args[0] == "dataPlan"
        assert set_item.await_args.args[1]["total"] == 500_000_000_000
        assert ids["license-123_control_box_box_data_plan_total"]
        assert ids["license-123_control_box_box_data_plan_reset_day"]
        assert ids["license-123_control_box_box_data_plan_used"]

        await hass.services.async_call(
            DOMAIN,
            "add_rule",
            {
                "action": "qos",
                "match": "category",
                "value": "games",
                "priority": "high",
                "traffic_direction": "download",
                "rate_limit": 50,
            },
            blocking=True,
            return_response=True,
        )
        rule = create.await_args.args[0]
        assert (rule["action"], rule["priority"], rule["rateLimit"]) == ("qos", 2, 50)
        assert "disturbMethod" not in rule

        await hass.services.async_call(
            DOMAIN,
            "update_rule",
            {"rule_id": "61", "via": "Office", "strict": True},
            blocking=True,
        )
        change = update.await_args.args[0]
        assert (change["wanUUID"], change["routeType"]) == ("VC:wg1", "hard")

        await hass.services.async_call(
            DOMAIN,
            "update_rule",
            {"rule_id": "60", "rate_limit": 30},
            blocking=True,
        )
        change = update.await_args.args[0]
        assert change["rateLimit"] == 30 and "disturbMethod" not in change

        vpn = await hass.services.async_call(
            DOMAIN, "list_vpn", {}, blocking=True, return_response=True
        )
        box = vpn["boxes"][0]
        assert [c["name"] for c in box["vpn_clients"]] == ["Office", "ov2"]

        await hass.services.async_call(
            DOMAIN,
            "set_target_vpn",
            {"target": PHONE, "vpn": "Office"},
            blocking=True,
        )
        assert set_policy.await_args.args == (
            PHONE,
            {"vpnClient": {"state": True, "profileId": "wg1"}},
        )

        registry = er.async_get(hass)
        ids = {
            e.unique_id: e.entity_id
            for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        switch_id = ids["license-123_control_box_box_vpn_client_wg1"]
        assert hass.states.get(switch_id).state == "on"
        assert hass.states.get(switch_id).attributes["connected"] is True
        tv_key = f"license-123_control_device_{TV.lower().replace(':', '')}_vpn_client"
        select_id = ids[tv_key]
        assert hass.states.get(select_id).state == "Office"
        assert hass.states.get(select_id).attributes["options"] == [
            "Off",
            "Office",
            "ov2",
        ]

        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": select_id, "option": "Off"},
            blocking=True,
        )
        assert set_policy.await_args.args == (
            TV,
            {"vpnClient": {"state": False, "profileId": "wg1"}},
        )
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": switch_id}, blocking=True
        )
        sent = set_policy.await_args.args
        assert sent[0] == "0.0.0.0"
        assert sent[1] == {"vpnClient": {"multiClients": []}}
        assert run_command.await_args.args == (
            "stopVpnClient",
            {"type": "wireguard", "profileId": "wg1"},
        )
        assert ids["license-123_control_box_box_toggle_smart_queue"]

        server_id = ids["license-123_control_box_box_toggle_amneziawg_server"]
        assert hass.states.get(server_id).state == "on"
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": server_id}, blocking=True
        )
        interfaces = set_network.await_args.args[0]["interface"]
        assert interfaces["amneziawg"]["awg0"]["enabled"] is False
        assert interfaces["amneziawg"]["awg0"]["privateKey"] == _WG_KEY


_WEAK_SCAN = {
    "tasks": {
        "cron_1": {
            "state": "complete",
            "ts": 100,
            "ets": 160,
            "results": [
                {
                    "host": TV,
                    "ips": ["192.168.1.30"],
                    "result": [
                        {
                            "username": "admin",
                            "password": "admin",
                            "protocol": "tcp",
                            "port": 22,
                            "serviceName": "ssh",
                            "ip": "192.168.1.30",
                        }
                    ],
                }
            ],
        },
        "0.0.0.0": {"state": "scanning", "ts": 200, "results": []},
    },
    "lastCompletedScanTs": "160",
}
_EXTERNAL_SCAN = {
    "results": {
        WAN_UUID: {
            "state": "idle",
            "ts": 300,
            "ets": 320,
            "result": [
                {
                    "ip": "203.0.113.9",
                    "scan": [
                        {
                            "portid": "443",
                            "protocol": "tcp",
                            "owner": {"type": "portforward"},
                        },
                        {"portid": "1194", "protocol": "udp"},
                    ],
                }
            ],
        }
    },
    "errors": [
        {"err": "cooldown", "msg": "External scan on WAN eth0 is on a cooldown"}
    ],
}


async def test_scan_results_and_buttons() -> None:
    manager, client = _network_manager()
    client.replies = {
        "externalScanResults": _EXTERNAL_SCAN,
        "weakPasswordScanTasks": _WEAK_SCAN,
        "startExternalScan": _EXTERNAL_SCAN,
        "scheduleWeakPasswordScanTask": _WEAK_SCAN,
    }
    assert manager.scan_results["external"] is None

    results = await manager.async_refresh_scans()
    ext = results["external"]
    assert ext["open_ports"] == 2
    assert ext["wans"][0]["name"] == "Fiber"
    assert ext["wans"][0]["ports"][0] == {
        "ip": "203.0.113.9",
        "port": "443",
        "protocol": "TCP",
        "service": "",
        "opened_by": "portforward",
    }
    assert ext["errors"] == ["External scan on WAN eth0 is on a cooldown"]
    vul = results["vulnerabilities"]
    assert vul["scanning"] is True
    assert vul["last_scan"] == 160
    assert vul["findings"] == [
        {
            "device": "Living room TV",
            "mac": TV,
            "ip": "192.168.1.30",
            "service": "ssh",
            "port": "22",
            "username": "admin",
        }
    ]
    # The password the box found never leaves the parser.
    assert "admin" not in str(
        {k: v for f in vul["findings"] for k, v in f.items() if k != "username"}
    )
    assert "password" not in str(results)

    await manager.async_scan_open_ports()
    await manager.async_scan_vulnerabilities()
    await manager.async_stop_vulnerability_scan()
    assert client.commands[-3:] == [
        ("startExternalScan", {"target": "0.0.0.0"}),
        ("scheduleWeakPasswordScanTask", {"type": "host", "target": "0.0.0.0"}),
        ("stopWeakPasswordScanTask", None),
    ]


async def test_port_forwards_dns_override_and_dap() -> None:
    manager, client = _network_manager()
    manager._coordinator.last_init_payload["extension"] = {
        "portforward": {
            "maps": [
                {
                    "toMac": TV,
                    "dport": "443",
                    "toPort": "8443",
                    "protocol": "tcp",
                    "description": "npm",
                },
                {
                    "toIP": "192.168.1.9",
                    "dport": "80",
                    "protocol": "tcp",
                    "state": False,
                },
            ]
        }
    }
    assert manager.port_forwards == [
        {
            "device": "Living room TV",
            "protocol": "TCP",
            "external_port": "443",
            "internal_port": "8443",
            "description": "npm",
            "enabled": True,
        },
        {
            "device": "192.168.1.9",
            "protocol": "TCP",
            "external_port": "80",
            "internal_port": "80",
            "description": "",
            "enabled": False,
        },
    ]

    await manager.async_add_dns_override("NAS.home.", "192.168.1.20")
    rule = client.created[-1]
    assert (rule["action"], rule["type"], rule["target"], rule["resolver"]) == (
        "address",
        "dns",
        "nas.home",
        "192.168.1.20",
    )
    assert rule["scope"] == [] and rule["dnsmasq_only"] is True
    tv = _key(manager, TargetKind.DEVICE, TV)
    await manager.async_add_dns_override("printer.lan", "fd00::5", tv)
    assert client.created[-1]["scope"] == [TV]
    for domain, address in (("not a domain", "1.2.3.4"), ("nas.home", "999.1.1.1")):
        with pytest.raises(FirewallaControlError):
            await manager.async_add_dns_override(domain, address)

    await manager.async_dap_restart_learning(tv)
    assert client.commands[-1] == (
        "dap",
        {
            "method": "POST",
            "path": f"/devices/{TV.upper()}/state",
            "body": {"state": "learning"},
        },
    )
    with pytest.raises(FirewallaControlError):
        await manager.async_dap_restart_learning(_key(manager, TargetKind.BOX, "box"))


async def test_dap_ntp_and_auto_scan_switches() -> None:
    manager, client = _network_manager()
    payload = manager._coordinator.last_init_payload
    payload["runtimeFeatures"] = {"dap": True, "ntp_redirect": False}
    payload["policy"]["weak_password_scan"] = {"state": False, "cron": "0 5 * * 1"}
    box = manager.snapshot.find(TargetKind.BOX, "box")
    assert box.toggles["device_active_protect"] is True
    assert box.toggles["ntp_intercept"] is False
    assert box.toggles["auto_scan"] is False

    await manager.async_set_toggle(box.unique_key, "device_active_protect", False)
    assert client.features[-1] == ("dap", False)

    await manager.async_set_toggle(box.unique_key, "ntp_intercept", True)
    assert client.features[-1] == ("ntp_redirect", True)
    assert client.policies[-1] == ("0.0.0.0", {"ntp_redirect": {"state": True}})

    await manager.async_set_toggle(box.unique_key, "auto_scan", True)
    target, value = client.policies[-1]
    scan = value["weak_password_scan"]
    # The app's schedule is kept.
    assert (target, scan["state"], scan["cron"]) == ("0.0.0.0", True, "0 5 * * 1")
    payload = {**payload, "policy": dict(payload["policy"])}
    del payload["policy"]["weak_password_scan"]
    manager._coordinator.last_init_payload = payload  # a new payload: rebuilt
    await manager.async_set_toggle(box.unique_key, "auto_scan", True)
    assert client.policies[-1][1]["weak_password_scan"]["cron"] == "0 3 * * *"


async def test_users_create_rename_delete_and_devices() -> None:
    manager, client, coordinator = _manager()
    client.replies = {"tag:create": {"uid": "12", "name": "Kids"}}
    areen = _key(manager, TargetKind.USER, "7")
    assert [d.mac for d in manager.user_devices(areen)] == [PHONE]

    assert await manager.async_create_user(" Kids ") == "12"
    item, value = client.commands[-1]
    assert item == "tag:create"
    assert value["name"] == "Kids" and value["obj"] == {"type": "user"}
    assert len(value["affiliated"]["name"]) == 8 and value["affiliated"]["obj"] == {}
    for bad in ("", "AREEN"):
        with pytest.raises(FirewallaControlError):
            await manager.async_create_user(bad)

    await manager.async_rename_user(areen, "Areen K")
    assert client.sets[-1] == ("tag", {"name": "Areen K"}, "7")
    with pytest.raises(FirewallaControlError):
        await manager.async_rename_user(_key(manager, TargetKind.GROUP, "5"), "x")

    # The TV joins areen; the phone leaves. The TV keeps its IOT group.
    tv = _key(manager, TargetKind.DEVICE, TV)
    await manager.async_set_user_devices(areen, [tv])
    assert client.policies[-2:] == [
        (TV, {"userTags": [], "tags": ["5", "8"]}),
        (PHONE, {"userTags": []}),
    ]
    with pytest.raises(FirewallaControlError):
        await manager.async_set_user_devices(areen, [areen])

    client.policies.clear()
    await manager.async_delete_user(areen)
    assert client.policies == [(PHONE, {"userTags": []})]
    assert client.commands[-2:] == [
        ("tag:remove", {"uid": "7", "name": "areen"}),
        ("tag:remove", {"uid": "8", "forceDetach": True}),
    ]
    assert coordinator.refreshes >= 4


async def test_device_in_a_users_hidden_group_leaves_it() -> None:
    manager, client, _ = _manager()
    payload = manager._coordinator.last_init_payload
    payload["hosts"][0]["policy"]["tags"] = ["5", "8"]  # IOT and areen's group
    areen = _key(manager, TargetKind.USER, "7")
    tv = _key(manager, TargetKind.DEVICE, TV)
    assert tv in {d.unique_key for d in manager.user_devices(areen)}
    await manager.async_set_user_devices(areen, [])
    assert (TV, {"userTags": [], "tags": ["5"]}) in client.policies


async def test_quarantine_and_data_plan() -> None:
    manager, client, coordinator = _manager()
    payload = coordinator.last_init_payload
    payload["runtimeFeatures"] = {"new_device_tag": False, "data_plan": False}
    box = _key(manager, TargetKind.BOX, "box")
    assert manager.quarantine == {"group": None, "group_name": None}
    with pytest.raises(FirewallaControlError):
        await manager.async_set_toggle(box, "new_device_quarantine", True)

    await manager.async_set_quarantine_group(_key(manager, TargetKind.GROUP, "5"))
    assert client.policies[-1] == (
        "0.0.0.0",
        {"newDeviceTag": {"tag": "5", "state": True}},
    )
    payload = {**payload, "policy": {**payload["policy"], "newDeviceTag": {"tag": "5"}}}
    coordinator.last_init_payload = payload
    assert manager.quarantine == {"group": "5", "group_name": "IOT"}
    await manager.async_set_toggle(box, "new_device_quarantine", True)
    assert client.features[-1] == ("new_device_tag", True)
    assert client.policies[-1] == (
        "0.0.0.0",
        {"newDeviceTag": {"tag": "5", "state": True}},
    )

    await manager.async_set_toggle(box, "ddns", False)
    assert client.features[-1] == ("ddns", False)

    assert manager.data_plan["total"] is None
    with pytest.raises(FirewallaControlError):
        await manager.async_set_data_plan(reset_day=5)
    await manager.async_set_data_plan(total_gb=1000, reset_day=5)
    assert client.sets[-1] == (
        "dataPlan",
        {"total": 1_000_000_000_000, "date": 5, "wanConfs": {}},
        "0.0.0.0",
    )
    # Saving a plan turns the Monthly Data Plan on, as the app does.
    assert client.features[-1] == ("data_plan", True)

    coordinator.last_init_payload = {
        **payload,
        "dataUsagePlan": {"total": 500_000_000_000, "date": 3, "wanConfs": {"w": {}}},
        "monthlyDataUsage": {
            "totalDownload": 100_000_000_000,
            "totalUpload": 25_000_000_000,
            "monthlyBeginTs": 1,
            "monthlyEndTs": 2,
        },
    }
    plan = manager.data_plan
    assert (plan["total"], plan["reset_day"], plan["used"]) == (
        500_000_000_000,
        3,
        125_000_000_000,
    )
    await manager.async_set_data_plan(reset_day=10)
    assert client.sets[-1][1] == {
        "total": 500_000_000_000,
        "date": 10,
        "wanConfs": {"w": {}},
    }
    with pytest.raises(FirewallaControlError):
        await manager.async_set_data_plan(reset_day=40)

    # A plan set on the WAN wins over the top-level one, in the app and in the
    # box's usage alarms, so it is what is shown and what a save changes.
    coordinator.last_init_payload = {
        **payload,
        "dataUsagePlan": {
            "total": 5_000_000_000_000,
            "date": 1,
            "wanConfs": {
                "wan-a": {"total": 1_000_000_000_000, "date": 1, "enable": True},
                "wan-b": {"enable": False},
            },
        },
    }
    plan = manager.data_plan
    assert (plan["total"], plan["reset_day"]) == (1_000_000_000_000, 1)
    await manager.async_set_data_plan(total_gb=5000)
    assert client.sets[-1][1] == {
        "total": 5_000_000_000_000,
        "date": 1,
        "wanConfs": {
            "wan-a": {"total": 5_000_000_000_000, "date": 1, "enable": True},
            "wan-b": {"enable": False},
        },
    }
    # Changing only the reset day leaves every total as it is.
    await manager.async_set_data_plan(reset_day=15)
    assert client.sets[-1][1] == {
        "total": 5_000_000_000_000,
        "date": 15,
        "wanConfs": {
            "wan-a": {"total": 1_000_000_000_000, "date": 15, "enable": True},
            "wan-b": {"enable": False},
        },
    }

    # WANs that disagree have no single value; the top-level one is shown.
    coordinator.last_init_payload = {
        **payload,
        "dataUsagePlan": {
            "total": 5_000_000_000_000,
            "date": 1,
            "wanConfs": {
                "wan-a": {"total": 1_000_000_000_000},
                "wan-b": {"total": 2_000_000_000_000},
            },
        },
    }
    assert manager.data_plan["total"] == 5_000_000_000_000


def test_time_used_is_shown_as_hours_minutes_seconds() -> None:
    from custom_components.local_firewalla.controls.entities import _hms

    assert _hms(63) == "01:03:00"
    assert _hms(0) == "00:00:00"
    assert _hms(None) == "00:00:00"
    assert _hms(1.5) == "00:01:30"
    assert _hms(1500) == "25:00:00"


def test_watched_and_tracked_picks_fold_into_app_controls() -> None:
    from custom_components.local_firewalla.controls.options import (
        get_control_options,
        merge_watched_into_controls,
    )

    old = {
        "control_devices": ["AA:BB:CC:DD:EE:01"],
        "control_users": ["7"],
        "watched_devices": ["AA:BB:CC:DD:EE:02", "wg_peer:test-peer"],
        "device_trackers": ["aa:bb:cc:dd:ee:01", "AA:BB:CC:DD:EE:03"],
        "watched_users": ["7", "9"],
        "update_interval": 5,
    }
    merged = merge_watched_into_controls(old)
    assert merged is not None
    # Nothing watched or tracked is dropped, and ids keep their stored case.
    assert merged["control_devices"] == [
        "AA:BB:CC:DD:EE:01",
        "AA:BB:CC:DD:EE:02",
        "AA:BB:CC:DD:EE:03",
        "wg_peer:test-peer",
    ]
    assert merged["control_users"] == ["7", "9"]
    # The watched and tracked lists stay until App controls is saved.
    assert merged["watched_devices"] == old["watched_devices"]
    assert merged["device_trackers"] == old["device_trackers"]
    assert merged["update_interval"] == 5
    options = get_control_options(merged)
    assert (options.watch_devices, options.track_devices) == (True, True)
    # It runs once.
    assert merge_watched_into_controls(merged) is None

    # A switch never used beside picked devices starts off; nothing new appears.
    merged = merge_watched_into_controls({"control_devices": ["AA:BB:CC:DD:EE:01"]})
    assert merged is not None
    options = get_control_options(merged)
    assert (options.watch_devices, options.track_devices) == (False, False)

    # A fresh entry starts with both on.
    merged = merge_watched_into_controls({})
    assert merged is not None
    options = get_control_options(merged)
    assert (options.watch_devices, options.track_devices) == (True, True)


# --- A user's settings are on its affiliated group --------------------------------


async def test_a_users_vpn_is_written_to_its_device_group() -> None:
    manager, client = _network_manager()
    areen = _key(manager, TargetKind.USER, "7")
    await manager.async_set_target_vpn(areen, "Office")
    # Its devices are in group 8, and nothing was left on user 7 to clear.
    assert client.policies == [
        ("tag:8", {"vpnClient": {"state": True, "profileId": "wg1"}})
    ]
    await manager.async_set_toggle(areen, "ad_block", True)
    assert [target for target, _ in client.policies] == ["tag:8", "tag:8"]


async def test_saving_a_users_setting_clears_the_misplaced_one() -> None:
    manager, client = _network_manager()
    payload = manager._coordinator.last_init_payload
    payload["userTags"]["7"]["policy"] = {
        "vpnClient": {"state": True, "profileId": "ov2"},
        "adblock": True,
        "family": None,
    }
    areen = _key(manager, TargetKind.USER, "7")
    await manager.async_set_target_vpn(areen, None)
    assert client.policies == [
        ("tag:8", {"vpnClient": {"state": False}}),
        ("tag:7", {"vpnClient": {"state": False, "profileId": "ov2"}}),
    ]
    client.policies.clear()
    await manager.async_set_toggle(areen, "ad_block", True)
    assert client.policies == [
        ("tag:8", {"adblock": True}),
        ("tag:7", {"adblock": False}),
    ]
    client.policies.clear()
    await manager.async_set_toggle(areen, "family_protect", True)
    assert client.policies == [
        ("tag:8", {"family": True}),
        ("tag:7", {"family": False}),
    ]


def test_a_users_settings_are_read_from_its_device_group() -> None:
    payload = _network_payload()
    payload["tags"]["8"]["policy"] = {
        "userTags": ["7"],
        "vpnClient": {"state": True, "profileId": "wg1"},
        "adblock": True,
    }
    # Written by earlier versions; the app does not show it.
    payload["userTags"]["7"]["policy"] = {
        "vpnClient": {"state": True, "profileId": "ov2"},
        "family": True,
    }
    snap = build_control_snapshot(payload, now=NOW)
    areen = snap.find(TargetKind.USER, "7")
    assert target_vpn(areen.policy) == "wg1"
    assert areen.toggles["ad_block"] is True
    assert areen.toggles["family_protect"] is False
    phone = snap.find(TargetKind.DEVICE, PHONE)
    assert phone.toggles["family_protect"] is False


def test_a_user_without_a_device_group_keeps_its_own_settings() -> None:
    payload = _network_payload()
    del payload["userTags"]["7"]["affiliatedTag"]
    payload["userTags"]["7"]["policy"] = {
        "vpnClient": {"state": True, "profileId": "ov2"}
    }
    areen = build_control_snapshot(payload, now=NOW).find(TargetKind.USER, "7")
    assert areen.policy_target == "tag:7"
    assert target_vpn(areen.policy) == "ov2"


async def test_saving_a_users_devices_moves_them_into_its_group() -> None:
    manager, client, _ = _manager()
    areen = _key(manager, TargetKind.USER, "7")
    phone = _key(manager, TargetKind.DEVICE, PHONE)
    # An earlier version put the phone on user 7 itself, outside group 8.
    await manager.async_set_user_devices(areen, [phone])
    assert client.policies == [(PHONE, {"userTags": [], "tags": ["8"]})]

    # Once it is in the group, saving again changes nothing.
    payload = _payload()
    payload["hosts"][1]["policy"] = {"tags": ["8"]}
    manager._coordinator.last_init_payload = payload
    client.policies.clear()
    await manager.async_set_user_devices(areen, [phone])
    assert client.policies == []


async def test_a_user_without_a_device_group_is_set_on_the_device() -> None:
    manager, client, _ = _manager()
    payload = manager._coordinator.last_init_payload
    del payload["userTags"]["7"]["affiliatedTag"]
    areen = _key(manager, TargetKind.USER, "7")
    tv = _key(manager, TargetKind.DEVICE, TV)
    phone = _key(manager, TargetKind.DEVICE, PHONE)
    await manager.async_set_user_devices(areen, [tv, phone])
    assert client.policies == [(TV, {"userTags": ["7"]})]


# --- Apps added automatically ------------------------------------------------------


_TV_KEY = "license-123_control_device_aabbcc000001"
_PHONE_KEY = "license-123_control_device_aabbcc000002"
_USER_KEY = "license-123_control_user_7"


def _usage(**minutes: int) -> dict[str, Any]:
    """Return app usage as the box sends it, with its totals over all apps."""
    apps: dict[str, Any] = {
        app_id: {"category": "none", "totalMins": value + 3, "uniqueMins": value}
        for app_id, value in minutes.items()
    }
    return {**apps, "totalMins": 99, "uniqueMins": 99}


def _user_payload(**minutes: int) -> dict[str, Any]:
    payload = _payload()
    payload["userTags"]["7"]["appTimeUsageToday"] = _usage(**minutes)
    return payload


@asynccontextmanager
async def _auto_apps_entry(
    hass: HomeAssistant, **options: Any
) -> AsyncIterator[tuple[MockConfigEntry, AsyncMock, AsyncMock, AsyncMock]]:
    """Set up an entry; yields it with its init, usage and create-rule mocks."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="license-123",
        title="Firewalla (192.168.200.1)",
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
            "control_tiles": [],
            "control_toggles": [],
            "control_auto_apps": True,
            **options,
        },
    )
    entry.add_to_hass(hass)
    client = "custom_components.local_firewalla.api.client.FirewallaApiClient"
    with (
        patch(
            f"{client}.async_get_runtime_init_payload",
            new=AsyncMock(return_value=_payload()),
        ) as init,
        patch(f"{client}.build_runtime_snapshot", return_value=_snapshot()),
        patch(
            f"{client}.async_get_usage_history_payload",
            new=AsyncMock(return_value={"appTimeUsage": _usage(roblox=20)}),
        ) as history,
        patch(
            f"{client}.async_create_rule_raw", new=AsyncMock(return_value="99")
        ) as create,
    ):
        yield entry, init, history, create
        if hass.config_entries.async_get_entry(entry.entry_id):
            await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()


async def _set_up(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


def _app_ids(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    return {
        e.unique_id: e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if "_app_" in e.unique_id
    }


async def test_apps_are_not_looked_for_unless_turned_on(hass: HomeAssistant) -> None:
    async with _auto_apps_entry(hass, control_auto_apps=False, control_users=["7"]) as (
        entry,
        init,
        history,
        _create,
    ):
        init.return_value = _user_payload(roblox=30)
        await _set_up(hass, entry)
        assert _app_ids(hass, entry) == {}
        history.assert_not_awaited()


async def test_a_used_app_gets_its_entities_on_that_target_only(
    hass: HomeAssistant,
) -> None:
    async with _auto_apps_entry(
        hass,
        control_users=["7"],
        control_apps=["youtube"],
        control_auto_apps_excluded=["netflix"],
    ) as (entry, init, history, create):
        # Four minutes of TikTok is too little; Netflix is on the never-add list.
        history.return_value = {
            "appTimeUsage": _usage(roblox=20, tiktok=4, netflix=50, new_app=5)
        }
        await _set_up(hass, entry)
        # The app picked by hand is on both targets, without a usage sensor.
        picked = {f"{_TV_KEY}_app_youtube", f"{_USER_KEY}_app_youtube"}
        found = {
            f"{_TV_KEY}_app_{app}{suffix}"
            for app in ("roblox", "new_app")
            for suffix in ("", "_used")
        }
        ids = _app_ids(hass, entry)
        assert set(ids) == picked | found
        used = hass.states.get(ids[f"{_TV_KEY}_app_roblox_used"])
        assert used.state == "20"
        assert used.attributes["unit_of_measurement"] == "min"
        assert used.attributes["friendly_name"].endswith("Roblox used today")
        assert hass.states.get(ids[f"{_TV_KEY}_app_new_app"]).state == "off"

        # Asked for the TV itself, from the start of the day until now.
        query = history.await_args.kwargs
        assert (query["scope_type"], query["target"]) == ("host", TV)
        begin = dt_util.as_local(dt_util.utc_from_timestamp(query["begin_timestamp"]))
        assert (begin.hour, begin.minute) == (0, 0)

        # The user opens two apps: entities appear without a reload, and the
        # YouTube switch that was picked by hand is not made twice.
        init.return_value = _user_payload(youtube=9, roblox=6)
        await _refresh(hass, entry)
        ids = _app_ids(hass, entry)
        assert set(ids) == picked | found | {
            f"{_USER_KEY}_app_youtube_used",
            f"{_USER_KEY}_app_roblox",
            f"{_USER_KEY}_app_roblox_used",
        }
        assert hass.states.get(ids[f"{_USER_KEY}_app_youtube_used"]).state == "9"
        # The devices are not asked again with every update.
        assert history.await_count == 1

        await hass.services.async_call(
            "switch",
            "turn_on",
            {"entity_id": ids[f"{_TV_KEY}_app_new_app"]},
            blocking=True,
        )
        assert create.await_args.args[0]["target"] == "TLX-fw-new_app"
        assert create.await_args.args[0]["scope"] == [TV]


async def test_found_apps_stay_until_they_are_excluded(hass: HomeAssistant) -> None:
    async with _auto_apps_entry(hass, control_time_limits=["internet"]) as (
        entry,
        _init,
        history,
        _create,
    ):
        await _set_up(hass, entry)
        ids = _app_ids(hass, entry)
        roblox = {f"{_TV_KEY}_app_roblox", f"{_TV_KEY}_app_roblox_used"}
        assert set(ids) == roblox

        # Renamed by hand, then not used again: same entities after a reload.
        er.async_get(hass).async_update_entity(
            ids[f"{_TV_KEY}_app_roblox_used"], new_entity_id="sensor.my_roblox"
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        history.return_value = {"appTimeUsage": {}}
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert set(_app_ids(hass, entry)) == roblox
        assert hass.states.get("sensor.my_roblox").state == "0"

        hass.config_entries.async_update_entry(
            entry,
            options={**entry.options, "control_auto_apps_excluded": ["roblox"]},
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        assert _app_ids(hass, entry) == {}


async def test_app_minutes_start_over_at_midnight(hass: HomeAssistant) -> None:
    async with _auto_apps_entry(hass) as (entry, _init, _history, _create):
        await _set_up(hass, entry)
        usage = entry.runtime_data.app_usage
        tv = entry.runtime_data.control_manager.snapshot.find(TargetKind.DEVICE, TV)
        assert usage.minutes(tv) == {"roblox": 20}
        tomorrow = dt_util.now() + timedelta(days=1)
        with patch(
            "custom_components.local_firewalla.controls.app_usage.dt_util.now",
            return_value=tomorrow,
        ):
            assert usage.minutes(tv) == {}


@pytest.mark.parametrize(
    ("error", "calls", "calls_after_refresh"),
    [
        # The box answered that it cannot: the other device is still read.
        (FirewallaProtocolError("no"), 2, 2),
        # The box is unreachable: stop, and try again with the next update.
        (FirewallaConnectionError("gone"), 1, 3),
    ],
)
async def test_a_failed_usage_read_does_not_break_the_entry(
    hass: HomeAssistant,
    error: FirewallaApiError,
    calls: int,
    calls_after_refresh: int,
) -> None:
    async with _auto_apps_entry(hass, control_devices=[TV, PHONE]) as (
        entry,
        _init,
        history,
        _create,
    ):
        good = {"appTimeUsage": _usage(roblox=20)}
        history.side_effect = [error, good, good, good]
        await _set_up(hass, entry)
        assert history.await_count == calls
        await _refresh(hass, entry)
        assert history.await_count == calls_after_refresh
        assert entry.runtime_data.coordinator.last_update_success
        assert f"{_PHONE_KEY}_app_roblox" in _app_ids(hass, entry)


async def test_removing_the_entry_forgets_its_apps(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    async with _auto_apps_entry(hass) as (entry, _init, _history, _create):
        await _set_up(hass, entry)
        key = f"{DOMAIN}.{entry.entry_id}.found_apps"
        limits_key = f"{DOMAIN}.{entry.entry_id}.found_time_limits"
        assert hass_storage[key]["data"] == {"device_aabbcc000001": ["roblox"]}
        assert hass_storage[limits_key]["data"] == {
            "device_aabbcc000001": ["roblox+minecraft"]
        }
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
        assert key not in hass_storage
        assert limits_key not in hass_storage


_LIMIT_SUFFIXES = ("active", "extra", "extra_15", "extra_60", "quota", "used")


def _limit_ids(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    return {
        e.unique_id: e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if "_limit_" in e.unique_id
    }


def _limit_set(*bases: str) -> set[str]:
    return {f"{base}_{suffix}" for base in bases for suffix in _LIMIT_SUFFIXES}


def _without_rules(*pids: str) -> dict[str, Any]:
    payload = _payload()
    payload["policyRules"] = [
        rule for rule in payload["policyRules"] if rule["pid"] not in pids
    ]
    return payload


async def test_time_limits_set_in_the_app_get_entities_where_they_are_set(
    hass: HomeAssistant,
) -> None:
    async with _auto_apps_entry(
        hass,
        control_devices=[TV, PHONE],
        control_groups=["5"],
        control_users=["7"],
        control_time_limits=["youtube"],
    ) as (entry, init, _history, create):
        init.return_value = _without_rules("22")
        await _set_up(hass, entry)
        group = "license-123_control_group_5"
        # YouTube is picked by hand for every target and not made twice. The
        # TV's Internet limit was not picked, and stays out.
        youtube = _limit_set(
            *(f"{key}_limit_youtube" for key in (_TV_KEY, _PHONE_KEY, _USER_KEY, group))
        )
        shared = _limit_set(f"{_TV_KEY}_limit_roblox_minecraft")
        ids = _limit_ids(hass, entry)
        assert set(ids) == youtube | shared
        quota = ids[f"{_TV_KEY}_limit_roblox_minecraft_quota"]
        assert hass.states.get(quota).state == "90.0"

        # Set (and paused) in the app later on: added without a reload, on the
        # user only and not on the phone that inherits it.
        init.return_value = _payload()
        await _refresh(hass, entry)
        ids = _limit_ids(hass, entry)
        tiktok = _limit_set(f"{_USER_KEY}_limit_tiktok")
        assert set(ids) == youtube | shared | tiktok
        assert hass.states.get(ids[f"{_USER_KEY}_limit_tiktok_quota"]).state == "30.0"
        assert hass.states.get(ids[f"{_USER_KEY}_limit_tiktok_active"]).state == "off"
        create.assert_not_awaited()


async def test_found_time_limits_stay_until_their_app_is_excluded(
    hass: HomeAssistant,
) -> None:
    async with _auto_apps_entry(hass, control_users=["7"], control_time_limits=[]) as (
        entry,
        init,
        _history,
        _create,
    ):
        await _set_up(hass, entry)
        shared = _limit_set(f"{_TV_KEY}_limit_roblox_minecraft")
        tiktok = _limit_set(f"{_USER_KEY}_limit_tiktok")
        assert set(_limit_ids(hass, entry)) == shared | tiktok

        # Deleted in the app: still there after a reload, showing no limit.
        init.return_value = _without_rules("22")
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        ids = _limit_ids(hass, entry)
        assert set(ids) == shared | tiktok
        assert hass.states.get(ids[f"{_USER_KEY}_limit_tiktok_quota"]).state == "0.0"

        # One excluded app is enough for a limit on two apps.
        assert {"roblox", "minecraft", "tiktok"} <= (
            entry.runtime_data.app_usage.known_apps()
        )
        hass.config_entries.async_update_entry(
            entry,
            options={**entry.options, "control_auto_apps_excluded": ["minecraft"]},
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        assert set(_limit_ids(hass, entry)) == tiktok

        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "control_auto_apps": False}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        assert _limit_ids(hass, entry) == {}
