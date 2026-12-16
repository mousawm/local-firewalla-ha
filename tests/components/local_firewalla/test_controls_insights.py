"""Tests for the panel's activity data: usage, flows, rule hits, events, health."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from test_controls import PHONE, TV, _FakeClient, _FakeCoordinator, _payload

from custom_components.local_firewalla.const import DOMAIN
from custom_components.local_firewalla.controls import (
    FirewallaControlError,
    FirewallaControlManager,
)
from custom_components.local_firewalla.controls import api as controls_api
from custom_components.local_firewalla.controls.insights import (
    build_cycle_usage,
    build_events,
    build_flow_summary,
    build_health,
    build_rule_hits,
    build_usage_history,
    flow_categories,
    json_safe,
    local_devices,
    outage_seconds,
    shape_flow_records,
    shape_quality_sample,
    shape_speed_test,
    shape_wan_event,
    top_destinations,
)
from custom_components.local_firewalla.models import (
    FirewallaFlowRecordSet,
    FirewallaFlowRollup,
    FirewallaFlowWindow,
)

NOW = 1_800_000_000.0
DAY = 86_400
HOUR = 3_600


def _hours(values: list[float], end: float | None = None) -> list[list[float]]:
    """Return an hourly series ending at `end` (default NOW), oldest first."""
    start = (NOW if end is None else end) - (len(values) - 1) * HOUR
    return [[start + i * HOUR, v] for i, v in enumerate(values)]


def _activity_payload() -> dict[str, Any]:
    """Return an init payload carrying every activity section the box sends."""
    payload = _payload()
    upload = [1e9] * 24
    download = [2e9] * 24
    payload["newLast24"] = {
        "upload": _hours(upload),
        "download": _hours(download),
        "conn": _hours([1000.0] * 24),
        "ipB": _hours([300.0] * 24),
        "dnsB": _hours([100.0] * 24),
        "intra:lo": _hours([5e6] * 24),
        "conn:lo:intra": _hours([50.0] * 24),
        "ipB:lo:intra": _hours([0.0] * 24),
        "totalUpload": 24e9,
        "totalDownload": 48e9,
        "totalConn": 24_000,
        "totalIpB": 7_200,
        "totalDnsB": 2_400,
        "totalIntra:lo": 120e6,
        "totalConn:lo:intra": 1_200,
        "totalIpB:lo:intra": 0,
    }
    payload["last30"] = {
        "upload": [[NOW - (29 - i) * DAY, 1e9] for i in range(30)],
        "download": [[NOW - (29 - i) * DAY, 2e9] for i in range(30)],
    }
    payload["last12Months"] = {
        "upload": [[NOW - (11 - i) * 30 * DAY, 30e9] for i in range(12)],
        "download": [[NOW - (11 - i) * 30 * DAY, 60e9] for i in range(12)],
    }
    payload["extension"] = {"ruleStats": {"initTs": 1_772_000_000_000}}
    today = NOW - NOW % DAY
    payload["eventSummary"] = [
        {
            "ts": today,
            "du": DAY,
            "key": "event::dap_state",
            "records": [
                {"mac": TV, "prev_state": 0, "end_state": 1, "cnt": 3},
                {"mac": PHONE, "prev_state": 1, "end_state": 0, "cnt": 1},
            ],
        },
        {
            "ts": today,
            "du": DAY,
            "key": "event::ping_RTT",
            "records": [
                {
                    "wan_intf_uuid": "wan-1",
                    "target": "1.1.1.1",
                    "cnt": 20,
                    "aggr": {"maxRtt": {"rtt": 5.0}},
                }
            ],
        },
        {
            "ts": today,
            "du": DAY,
            "key": "event::ping_lossrate",
            "records": [
                {
                    "wan_intf_uuid": "wan-1",
                    "target": "1.1.1.1",
                    "cnt": 20,
                    "aggr": {"maxLossrate": {"lossrate": 0.003}},
                }
            ],
        },
        {
            "ts": today - DAY,
            "du": DAY,
            "key": "event::ethernet_state",
            "records": [
                {"state_key": "eth1", "prev_state": 1, "end_state": 0, "cnt": 2}
            ],
        },
        {"ts": today, "key": "event::dap_state", "records": []},
        "not a bucket",
    ]
    payload["recentBlockStatsAggr"] = [
        {
            "ts": today,
            "du": DAY,
            "blockStats": [
                {
                    "key": "block::default_c",
                    "records": [
                        {
                            "identity": TV,
                            "cnt": 4,
                            "dests": [{"device": TV, "dest": "bad.example", "cnt": 4}],
                        }
                    ],
                    "identities": [{"id": TV, "name": "Living Room TV"}],
                    "destCnt": 1,
                },
                {
                    "key": "block::vpn",
                    "records": [
                        {
                            "identity": "tag:5",
                            "cnt": 9,
                            "dests": [
                                {"device": PHONE, "dest": "vpn-a.example", "cnt": 6},
                                {"device": TV, "dest": "vpn-b.example", "cnt": 2},
                                {"device": PHONE, "dest": "vpn-c.example", "cnt": 1},
                            ],
                        }
                    ],
                    "identities": [{"id": "tag:5", "name": "IOT"}],
                },
                {
                    "key": "block::country",
                    "records": [
                        {
                            "identity": PHONE,
                            "cnt": 2,
                            "dests": [
                                {
                                    "device": PHONE,
                                    "dest": "ru.example",
                                    "bTarget": "RU",
                                    "cnt": 2,
                                }
                            ],
                        }
                    ],
                },
                {"key": "block::porn", "records": []},
            ],
        }
    ]
    payload["dailyInboundBlockStats"] = [
        {
            "ts": today,
            "records": [
                {"country": "CN", "cnt": 500},
                {"country": "US", "cnt": 70},
                {"cnt": 4},
            ],
        },
        {"ts": today - DAY, "records": []},
    ]
    return payload


def _rollup() -> FirewallaFlowRollup:
    return FirewallaFlowRollup(
        target_type="host",
        target="0.0.0.0",
        window=FirewallaFlowWindow(
            requested_hours=24, begin_timestamp=int(NOW - DAY), end_timestamp=int(NOW)
        ),
        families={
            "download": (
                {
                    "host": "video.example",
                    "ip": "1.1.1.1",
                    "count": 5e9,
                    "device": TV,
                    "country": "US",
                    "category": "av",
                },
                {
                    "host": "video.example",
                    "ip": "1.1.1.2",
                    "count": 1e9,
                    "device": PHONE,
                },
                {"ip": "9.9.9.9", "count": 2e6, "device": PHONE},
            ),
            "upload": ({"host": "backup.example", "count": 7e8, "device": PHONE},),
        },
        hosts={
            TV: {
                "upload:lo": 100,
                "download:lo": 900,
                "conn:lo:in": 3,
                "conn:lo:out": 2,
            },
            PHONE: {
                "upload:lo": 10,
                "download:lo": 0,
                "conn:lo:out": 40,
                "ipB:lo:out": 1,
            },
            "AA:BB:CC:00:00:09": {"download": 5},
        },
    )


def _names() -> dict[str, str]:
    return {TV.lower(): "Living Room TV", PHONE.lower(): "Phone"}


# --- home cards ----------------------------------------------------------------


def test_flow_summary_reads_totals_and_series() -> None:
    summary = build_flow_summary(_activity_payload())
    assert summary["allowed"] == 24_000
    assert summary["blocked"] == 9_600
    assert summary["total"] == 33_600
    assert summary["upload"] == 24e9
    assert summary["download"] == 48e9
    assert len(summary["series"]["upload"]) == 24
    assert summary["series"]["blocked"][0][1] == 400
    assert summary["local"] == {
        "bytes": 120e6,
        "flows": 1_200,
        "blocked": 0,
        "series": summary["local"]["series"],
        "flow_series": summary["local"]["flow_series"],
    }
    assert summary["local"]["series"][-1] == [NOW, 5e6]


def test_flow_summary_sums_series_without_totals_and_handles_nothing() -> None:
    payload = {"newLast24": {"conn": [[NOW * 1000, 5], [NOW - HOUR, 7], "bad"]}}
    summary = build_flow_summary(payload)
    assert summary["allowed"] == 12
    assert summary["blocked"] is None
    assert summary["total"] == 12
    # Milliseconds are read as seconds, and the series is oldest first.
    assert [p[0] for p in summary["series"]["conn"]] == [NOW - HOUR, NOW]
    empty = build_flow_summary(None)
    assert empty["total"] is None
    assert empty["series"]["upload"] == []


def test_usage_history_adds_upload_and_download() -> None:
    usage = build_usage_history(_activity_payload())
    assert len(usage["months"]) == 12
    assert usage["months"][-1] == [NOW, 90e9]
    assert len(usage["days"]) == 30
    assert usage["days"][0][1] == 3e9
    assert build_usage_history({}) == {"months": [], "days": []}


def test_cycle_usage_from_monthly_data_usage() -> None:
    start = NOW - 10 * DAY
    raw = {
        "download": [[start, 4e9], [start + DAY, 2e9]],
        "upload": [[start, 1e9]],
        "totalDownload": 6e9,
        "totalUpload": 1e9,
        "monthlyBeginTs": start,
        "monthlyEndTs": (start + 31 * DAY) * 1000,
    }
    usage = build_cycle_usage(raw)
    assert usage["days"] == [[start, 5e9], [start + DAY, 2e9]]
    assert usage["total"] == 7e9
    assert usage["cycle_start"] == start
    assert usage["cycle_end"] == start + 31 * DAY
    no_totals = build_cycle_usage(
        {"download": [[start, 3.0]], "upload": [[start, 1.0]]}
    )
    assert no_totals["total"] == 4.0
    assert build_cycle_usage(None)["total"] is None


def test_rule_hits_per_action_and_since() -> None:
    rules = [
        {"action": "allow", "hits": 5},
        {"action": "block", "hits": "7"},
        {"action": "block", "hits": None},
        {"hits": 2},
        {"action": "disturb", "hits": 1},
    ]
    hits = build_rule_hits(_activity_payload(), rules)
    assert hits == {
        "total": 15,
        "by_action": {"allow": 5, "block": 9, "disturb": 1},
        "since": 1_772_000_000,
    }
    assert build_rule_hits(None, [])["since"] is None


# --- events --------------------------------------------------------------------


def test_events_from_the_box_summaries() -> None:
    events = build_events(_activity_payload(), _names(), {"wan-1": "Fiber"})
    titles = [e["title"] for e in events]
    today = NOW - NOW % DAY
    # Newest day first, blocks before state changes within a day.
    assert [e["ts"] for e in events] == sorted((e["ts"] for e in events), reverse=True)
    assert titles[:3] == [
        "Blocked 3 VPN sites",
        "1 site auto-blocked by Active Protect",
        "Blocked 1 site in blocked regions",
    ]
    assert "Blocked connections from 2 regions" in titles
    assert "Active Protect state changed on 2 devices" in titles
    assert "Highest latency: 5 ms" in titles
    assert "Highest packet loss: 0.3 %" in titles
    assert "Ethernet link changed on 1 port" in titles
    assert not any("porn" in t for t in titles)  # nothing was blocked

    vpn = events[0]
    assert vpn["ts"] == today
    assert vpn["count"] == 9
    assert vpn["who"] == ["IOT"]
    assert vpn["items"][0] == {
        "label": "vpn-a.example",
        "sub": "Phone",
        "region": None,
        "count": 6,
    }
    country = next(e for e in events if e["key"] == "block::country")
    assert country["items"][0]["region"] == "RU"

    dap = next(e for e in events if e["key"] == "event::dap_state")
    assert [i["label"] for i in dap["items"]] == ["Living Room TV", "Phone"]
    assert dap["items"][0]["sub"] == "0 → 1"
    assert dap["count"] == 4

    inbound = next(e for e in events if e["key"] == "inbound::country")
    assert inbound["count"] == 574
    assert [i["label"] for i in inbound["items"]] == ["CN", "US", "Unknown"]

    rtt = next(e for e in events if e["key"] == "event::ping_RTT")
    assert rtt["items"][0]["label"] == "Fiber"
    assert rtt["value"] == 5.0
    assert rtt["unit"] == "ms"


def test_unknown_keys_are_shown_from_the_key() -> None:
    payload = {
        "eventSummary": [
            {"ts": NOW, "key": "event::new_thing", "records": [{"cnt": 1}]},
            {"ts": NOW, "key": "event::ping_RTT", "records": [{"cnt": 1}]},
        ],
        "recentBlockStatsAggr": [
            {
                "ts": NOW,
                "blockStats": [
                    {
                        "key": "block::private_relay",
                        "records": [{"cnt": 1, "dests": [{"dest": "relay.example"}]}],
                    },
                    {"key": "block::some_new", "destCnt": 2, "records": []},
                ],
            }
        ],
    }
    titles = [e["title"] for e in build_events(payload)]
    assert "Blocked 1 Apple Private Relay site" in titles
    assert "Blocked 2 Some new sites" in titles
    assert "New thing on 1 item" in titles
    assert "Latency checked" in titles
    assert build_events(None) == []


def test_health_uses_the_last_day_only() -> None:
    events = build_events(_activity_payload(), _names())
    health = build_health(events, NOW)
    assert health == {"max_latency": 5.0, "max_loss": 0.3}
    old = [{**e, "ts": e["ts"] - 5 * DAY} for e in events]
    assert build_health(old, NOW) == {"max_latency": None, "max_loss": None}


# --- flow pages ----------------------------------------------------------------


def test_flow_records_for_the_history_list() -> None:
    raw = [
        {
            "ts": NOW - 60,
            "ltype": "flow",
            "host": "a.example",
            "port": 443,
            "device": TV,
            "country": "US",
            "category": "av",
            "upload": 10,
            "download": 20,
        },
        {
            "ts": NOW,
            "ltype": "audit",
            "domain": "blocked.example",
            "device": PHONE,
            "pid": 12,
            "type": "dns",
            "category": "porn",
        },
        {"ts": NOW - 120, "ltype": "flow", "ip": "8.8.8.8", "device": "wg_peer:x"},
    ]
    records = shape_flow_records(raw, _names())
    assert [r["dest"] for r in records] == ["blocked.example", "a.example", "8.8.8.8"]
    assert records[0]["blocked"] is True
    assert records[0]["rule_id"] == 12
    assert records[0]["device_name"] == "Phone"
    assert records[1]["region"] == "US"
    assert records[1]["download"] == 20
    assert records[2]["device_name"] == "wg_peer:x"
    assert records[1]["category_label"] == "Video"
    assert flow_categories(records) == [
        {"key": "av", "label": "Video", "count": 1},
        {"key": "porn", "label": "Porn", "count": 1},
    ]


def test_top_destinations_merge_addresses_of_one_name() -> None:
    rollup = _rollup()
    download = top_destinations(rollup, "download", _names())
    assert download[0] == {
        "dest": "video.example",
        "region": "US",
        "category": "av",
        "bytes": 6e9,
        "category_label": "Video",
        "devices": ["Living Room TV", "Phone"],
    }
    assert download[1]["dest"] == "9.9.9.9"
    assert top_destinations(rollup, "upload", _names())[0]["bytes"] == 7e8
    assert top_destinations(rollup, "local:upload", _names()) == []


def test_local_devices_busiest_first() -> None:
    devices = local_devices(_rollup(), _names())
    assert [d["name"] for d in devices] == ["Living Room TV", "Phone"]
    assert devices[0] == {
        "device": TV,
        "name": "Living Room TV",
        "upload": 100,
        "download": 900,
        "bytes": 1000,
        "flows": 5,
        "blocked": 0,
    }
    assert devices[1]["flows"] == 40
    assert devices[1]["blocked"] == 1


# --- network health ------------------------------------------------------------


def _wan_event(**kw: Any) -> SimpleNamespace:
    base = {
        "family": "overall_wan_state",
        "event_type": "state",
        "timestamp": NOW,
        "value": 0,
        "ok_value": 0,
        "wan_uuid": None,
        "wan_name": None,
        "measurement_kind": None,
        "measurement_value": None,
        "threshold_value": None,
        "target": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_outage_from_wan_states() -> None:
    events = [
        shape_wan_event(_wan_event(timestamp=NOW - 3 * HOUR, value=1)),
        shape_wan_event(_wan_event(timestamp=NOW - 3 * HOUR + 90, value=0)),
        shape_wan_event(_wan_event(timestamp=NOW - 60, value=1)),
        # Per-WAN states are ignored while the overall state is known.
        shape_wan_event(
            _wan_event(family="wan_state", timestamp=NOW - 2 * DAY, value=1)
        ),
    ]
    assert events[0]["down"] is True
    assert outage_seconds(events, NOW) == 150
    per_wan = [
        shape_wan_event(
            _wan_event(
                family="wan_state", wan_uuid="a", timestamp=NOW - 2 * DAY, value=1
            )
        ),
        shape_wan_event(
            _wan_event(family="wan_state", wan_uuid="a", timestamp=NOW - 600, value=0)
        ),
        shape_wan_event(
            _wan_event(
                family="wan_state",
                wan_uuid="b",
                timestamp=NOW - 30,
                value=2,
                ok_value=None,
            )
        ),
    ]
    # WAN a was down from before the window until 10 minutes ago.
    assert outage_seconds(per_wan, NOW) == DAY - 600
    action = shape_wan_event(
        _wan_event(
            event_type="action",
            family="ping_RTT",
            value=None,
            measurement_kind="rtt",
            measurement_value=120.0,
            threshold_value=100.0,
        )
    )
    assert action["down"] is None
    assert action["value"] == 120.0
    assert outage_seconds([action], NOW) is None


def test_speed_and_quality_shapes() -> None:
    speed = SimpleNamespace(
        tested_at_timestamp=NOW,
        download_mbps=900.5,
        upload_mbps=40.0,
        latency_ms=4.0,
        jitter_ms=1.0,
        packet_loss_percent=0.0,
        wan_uuid="wan-1",
        wan_name="Fiber",
        isp="ISP",
        server_sponsor=None,
        server_host="speed.example",
        server_location="X",
        manual=True,
        success=True,
    )
    shaped = shape_speed_test(speed)
    assert shaped["download"] == 900.5
    assert shaped["server"] == "speed.example"
    sample = SimpleNamespace(
        timestamp=NOW,
        wan_uuid="wan-1",
        wan_name="Fiber",
        target="1.1.1.1",
        ping_latency_ms=5.0,
        ping_latency_max_ms=9.0,
        ping_latency_median_ms=4.5,
        ping_latency_min_ms=3.0,
        ping_packet_loss_percent=0.1,
    )
    assert shape_quality_sample(sample)["median"] == 4.5
    assert json_safe({"a": {1, 2}, "b": (1,)}) == {"a": [1, 2], "b": [1]}


# --- rules and the manager ----------------------------------------------------


def _rule_payload() -> dict[str, Any]:
    payload = _payload()
    payload["policyRules"] = [
        {
            "pid": "11",
            "type": "dns",
            "target": "example.com",
            "action": "block",
            "hitCount": "42",
            "lastHitTs": NOW * 1000,
            "lastHitFlow": {
                "ts": NOW,
                "ltype": "audit",
                "domain": "ads.example.com",
                "device": TV,
            },
        },
        {
            "pid": "12",
            "type": "dns",
            "target": "other.com",
            "action": "allow",
            "hitCount": "1",
            "lastHitFlow": json.dumps({"ts": NOW - 50, "host": "cdn.other.com"}),
        },
        {"pid": "13", "type": "dns", "target": "x.com", "lastHitFlow": "not json"},
    ]
    return payload


def _manager(
    payload: dict[str, Any],
) -> tuple[FirewallaControlManager, _FakeClient, _FakeCoordinator]:
    client = _FakeClient()
    coordinator = _FakeCoordinator(payload)
    manager = FirewallaControlManager(
        coordinator,
        client,
        wans=lambda: [("wan-1", "Fiber")],  # type: ignore[arg-type]
    )
    return manager, client, coordinator


def test_rules_carry_what_they_last_hit() -> None:
    manager, _, _ = _manager(_rule_payload())
    rules = {r.rule_id: r.as_dict() for r in manager.rules}
    assert rules["11"]["hits"] == 42
    assert rules["11"]["last_hit"] == NOW
    assert rules["11"]["last_hit_target"] == "ads.example.com"
    assert rules["11"]["last_hit_device"] == TV
    # No lastHitTs: the flow's own time is used.
    assert rules["12"]["last_hit"] == NOW - 50
    assert rules["12"]["last_hit_target"] == "cdn.other.com"
    assert rules["13"]["last_hit"] is None
    assert rules["13"]["last_hit_target"] is None


async def test_reset_hits_and_cycle_usage() -> None:
    manager, client, coordinator = _manager(_rule_payload())
    await manager.async_reset_rule_hits("11")
    assert client.commands[-1] == ("policy:resetStats", {"policyIDs": ["11"]})
    await manager.async_reset_rule_hits()
    assert client.commands[-1] == ("policy:resetStats", {})
    assert coordinator.refreshes == 2
    with pytest.raises(FirewallaControlError):
        await manager.async_reset_rule_hits("nope")

    client.replies["monthlyDataUsage"] = {
        "download": [[NOW, 5.0]],
        "upload": [[NOW, 1.0]],
        "monthlyBeginTs": NOW,
        "monthlyEndTs": NOW + 30 * DAY,
    }
    usage = await manager.async_cycle_usage()
    assert client.commands[-1] == ("monthlyDataUsage", None)
    assert usage["days"] == [[NOW, 6.0]]
    assert manager.device_names()[TV.lower()]
    assert manager.wan_names() == {"wan-1": "Fiber"}


# --- websocket ---------------------------------------------------------------


def _speed_result() -> SimpleNamespace:
    return SimpleNamespace(
        tested_at_timestamp=NOW,
        download_mbps=500.0,
        upload_mbps=50.0,
        latency_ms=5.0,
        jitter_ms=1.0,
        packet_loss_percent=0.0,
        wan_uuid="wan-1",
        wan_name="Fiber",
        isp=None,
        server_sponsor="Sponsor",
        server_host=None,
        server_location=None,
        manual=False,
        success=True,
    )


def _entry(
    hass: HomeAssistant,
) -> tuple[MockConfigEntry, FirewallaControlManager, _FakeClient]:
    payload = _activity_payload()
    payload["policyRules"] = _rule_payload()["policyRules"]
    manager, client, coordinator = _manager(payload)
    client.replies["monthlyDataUsage"] = {
        "download": [[NOW - DAY, 4e9], [NOW, 1e9]],
        "upload": [[NOW, 1e9]],
        "totalDownload": 5e9,
        "totalUpload": 1e9,
        "monthlyBeginTs": NOW - DAY,
        "monthlyEndTs": NOW + 29 * DAY,
    }
    coordinator.data = None  # type: ignore[attr-defined]
    coordinator.async_refresh = AsyncMock()  # type: ignore[attr-defined]
    integration = MagicMock()
    integration.get_speed_tests = MagicMock(return_value=(_speed_result(),))
    integration.get_internet_quality_samples = MagicMock(return_value=())
    integration.async_refresh_internet_quality = AsyncMock()
    integration.async_get_wan_events = AsyncMock(
        return_value=(
            _wan_event(timestamp=NOW - 100, value=1),
            _wan_event(timestamp=NOW - 40),
        )
    )
    integration.async_run_internet_speed_test = AsyncMock(return_value={})
    flows = MagicMock()
    flows.async_get_rollup = AsyncMock(return_value=_rollup())
    record_set = FirewallaFlowRecordSet(
        records=(
            {
                "ts": NOW,
                "ltype": "flow",
                "host": "a.example",
                "device": TV,
                "category": "av",
            },
        )
    )
    flows.async_get_flow_log = AsyncMock(return_value=record_set)
    flows.async_get_block_log = AsyncMock(return_value=None)
    entry = MockConfigEntry(domain=DOMAIN, entry_id="box1", title="Home Box")
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    entry.runtime_data = SimpleNamespace(  # type: ignore[assignment]
        control_manager=manager,
        coordinator=coordinator,
        integration_manager=integration,
        flow_manager=flows,
    )
    return entry, manager, client


async def _ws(hass: HomeAssistant, handler: Any, msg: dict[str, Any]) -> MagicMock:
    connection = MagicMock()
    connection.user.is_admin = True
    handler(hass, connection, {"id": 1, **msg})
    await hass.async_block_till_done(wait_background_tasks=True)
    return connection


async def test_state_carries_the_home_cards(hass: HomeAssistant) -> None:
    entry, manager, _ = _entry(hass)
    view = controls_api._entry_view(entry, manager)
    insights = view["insights"]
    assert insights["flows"]["total"] == 33_600
    assert len(insights["usage"]["months"]) == 12
    assert insights["rule_hits"]["total"] == 43
    assert insights["rule_hits"]["since"] == 1_772_000_000
    assert insights["events"] and all("items" not in e for e in insights["events"])
    assert insights["event_count"] >= len(insights["events"])
    assert insights["health"]["max_latency"] == 5.0
    assert insights["speed"][0]["download"] == 500.0
    assert insights["wans"] == [{"id": "wan-1", "name": "Fiber"}]
    json.dumps(view)  # it goes over the websocket as is


async def test_insights_websocket_sections(hass: HomeAssistant) -> None:
    entry, _, client = _entry(hass)
    handler = controls_api._ws_insights

    connection = await _ws(hass, handler, {"entry_id": "box1", "section": "usage"})
    usage = connection.send_result.call_args[0][1]
    assert usage["total"] == 6e9
    assert usage["days"][-1] == [NOW, 2e9]
    assert usage["plan"]["used"] is None
    assert client.commands[-1] == ("monthlyDataUsage", None)

    connection = await _ws(hass, handler, {"entry_id": "box1", "section": "events"})
    events = connection.send_result.call_args[0][1]["events"]
    assert any(e["items"] for e in events)

    connection = await _ws(hass, handler, {"entry_id": "box1", "section": "health"})
    health = connection.send_result.call_args[0][1]
    assert health["outage"] == 60
    assert health["speed"][0]["server"] == "Sponsor"
    assert health["max_loss"] == 0.3
    entry.runtime_data.integration_manager.async_refresh_internet_quality.assert_awaited()

    connection = await _ws(hass, handler, {"entry_id": "box1", "section": "flows"})
    flows = connection.send_result.call_args[0][1]
    assert flows["download"][0]["dest"] == "video.example"
    assert flows["records"][0]["dest"] == "a.example"
    assert flows["categories"][0]["key"] == "av"
    assert flows["window"] == {"begin": int(NOW - DAY), "end": int(NOW)}
    log = entry.runtime_data.flow_manager.async_get_flow_log
    assert log.call_args.kwargs["target"] == "0.0.0.0"
    assert log.call_args.kwargs["include_blocked"] is True

    connection = await _ws(
        hass, handler, {"entry_id": "box1", "section": "flows", "blocked": True}
    )
    blocked = connection.send_result.call_args[0][1]
    assert blocked["records"] == []
    assert blocked["records_available"] is False
    entry.runtime_data.flow_manager.async_get_block_log.assert_awaited()

    connection = await _ws(hass, handler, {"entry_id": "box1", "section": "local"})
    local = connection.send_result.call_args[0][1]
    assert [d["name"] for d in local["devices"]] == ["Living room TV", "Areen phone"]
    assert local["summary"]["bytes"] == 120e6
    # One rollup read serves both flow pages for a minute.
    assert entry.runtime_data.flow_manager.async_get_rollup.await_count == 1
    # The refresh button asks for a fresh read.
    await _ws(hass, handler, {"entry_id": "box1", "section": "local", "fresh": True})
    assert entry.runtime_data.flow_manager.async_get_rollup.await_count == 2

    connection = await _ws(hass, handler, {"entry_id": "other", "section": "usage"})
    assert connection.send_error.call_args[0][1] == "firewalla_control_failed"


async def test_health_survives_a_failed_wan_event_read(hass: HomeAssistant) -> None:
    entry, _, _ = _entry(hass)
    entry.runtime_data.integration_manager.async_get_wan_events = AsyncMock(
        side_effect=RuntimeError("timeout")
    )
    connection = await _ws(
        hass, controls_api._ws_insights, {"entry_id": "box1", "section": "health"}
    )
    health = connection.send_result.call_args[0][1]
    assert health["wan_events"] == []
    assert health["wan_error"] == "timeout"
    assert health["outage"] is None


async def test_reset_hits_and_speed_test_over_the_websocket(
    hass: HomeAssistant,
) -> None:
    entry, _, client = _entry(hass)
    connection = await _ws(
        hass,
        controls_api._ws_rule,
        {"entry_id": "box1", "action": "reset_hits", "rule_id": "11"},
    )
    assert connection.send_result.call_args[0][1] == {"ok": True}
    assert client.commands[-1] == ("policy:resetStats", {"policyIDs": ["11"]})
    await _ws(hass, controls_api._ws_rule, {"entry_id": "box1", "action": "reset_hits"})
    assert client.commands[-1] == ("policy:resetStats", {})

    connection = await _ws(
        hass, controls_api._ws_scan, {"entry_id": "box1", "action": "speed_test"}
    )
    result = connection.send_result.call_args[0][1]
    assert result["wan"] == "wan-1"
    assert result["results"][0]["download"] == 500.0
    run = entry.runtime_data.integration_manager.async_run_internet_speed_test
    run.assert_awaited_with("wan-1")

    connection = await _ws(
        hass,
        controls_api._ws_scan,
        {"entry_id": "box1", "action": "speed_test", "wan": "nope"},
    )
    assert "Unknown WAN" in connection.send_error.call_args[0][2]
