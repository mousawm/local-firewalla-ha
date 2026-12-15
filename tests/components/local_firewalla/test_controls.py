"""Tests for the app-style controls: state reading and the writes they make."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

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
from custom_components.local_firewalla.controls.options import get_control_options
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

    async def async_set_feature(self, feature: str, enabled: bool) -> None:
        self.features.append((feature, enabled))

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
            "internet_extra",
        }
        number = hass.states.get(ids["internet_quota"])
        assert float(number.state) == 120
        assert number.attributes["used_minutes"] == 45
        assert hass.states.get(ids["internet_used"]).state == "45"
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
