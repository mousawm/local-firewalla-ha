"""Carry out what the app's tiles, sheets and toggles do.

One manager per config entry. It reads state through `build_control_snapshot`
on the coordinator's latest init payload and writes through the API client:

- a block tile or app block creates a block rule for the target, timed with
  `expire` when the user picked "Block For ..." or "Block Until ...";
- turning a block off deletes the target's own rules for that tile;
- a toggle writes one policy key with `set policy`;
- Emergency Access and "pause all rules" write `acl` with an `aclTimer` that
  the box uses to switch protection back on by itself;
- a time limit is an `app_block` rule whose `appTimeUsage` holds a daily quota;
  the box only starts blocking once that many minutes were used today. Changing
  the limit, pausing it or giving extra time updates that rule in place.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import secrets
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from ..api.exceptions import FirewallaProtocolError
from ..const import LOGGER
from .catalog import (
    APP_RULE_TARGET_PREFIX,
    BLOCK_TILES_BY_KEY,
    DEFAULT_TIMER_PRESET,
    POLICY_TOGGLES,
    POLICY_TOGGLES_BY_KEY,
    TIME_LIMIT_ACTION,
    TIME_LIMIT_INTERNET,
    TIME_LIMIT_KINDS,
    TIME_LIMIT_MAX_MINUTES,
    TIME_LIMIT_PERIOD_DAILY,
    TIMER_PRESETS_BY_KEY,
    TargetKind,
)
from .insights import build_cycle_usage
from .model import (
    BOX_POLICY_TARGET,
    CONTENT_FILTER_CATEGORIES,
    BlockState,
    ControlSnapshot,
    ControlTarget,
    TimeLimitState,
    _as_float,
    _as_list,
    build_control_snapshot,
    build_toggle_value,
    find_vpn_server,
    scope_without,
)
from .rules import (
    DISTURB_MATCHES,
    DISTURB_TARGET_PREFIX,
    RULE_ACTIONS,
    SCHEDULE_ALWAYS,
    SCHEDULE_ONCE,
    RuleEntry,
    RuleError,
    RuleSchedule,
    build_rule_entries,
    build_rule_payload,
    disturb_fields,
    qos_fields,
    route_fields,
    schedule_fields,
)
from .scan import (
    parse_external_scan,
    parse_port_forwards,
    parse_vulnerability_scan,
)
from .vpn import VpnClient, build_box_vpn_policy, build_vpn_clients, target_vpn

# The app names a user's hidden device group with 8 of these.
_USER_GROUP_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890"

# Automatic Scan needs a cron schedule; nightly at 3:00 when the app set none.
AUTO_SCAN_DEFAULT_CRON = "0 3 * * *"
_DOMAIN_RE = re.compile(
    r"^(\*\.)?([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$", re.I
)

# A WireGuard key: 32 bytes in base64.
_WIREGUARD_KEY_RE = re.compile(r"[A-Za-z0-9+/]{43}=")

if TYPE_CHECKING:
    from ..api import FirewallaApiClient
    from ..coordinator import FirewallaDataUpdateCoordinator


class FirewallaControlError(HomeAssistantError):
    """A control could not be applied."""


def _plan_value(plan: Mapping[str, Any], key: str) -> float | None:
    """Return the data plan's `total` or `date` as the app shows it.

    A value set on the WANs in `wanConfs` wins over the top-level one, which
    only covers WANs that set none. When the WANs disagree there is no single
    value to show, and the top-level one is returned.
    """
    wan_confs = plan.get("wanConfs")
    values = {
        value
        for conf in (wan_confs.values() if isinstance(wan_confs, Mapping) else ())
        if isinstance(conf, Mapping) and (value := _as_float(conf.get(key)))
    }
    if len(values) == 1:
        return values.pop()
    return _as_float(plan.get(key))


# The settings a user can have; false or `state: false` is "no setting".
_USER_POLICY_KEYS: Final = frozenset(
    {"vpnClient"}
    | {
        toggle.policy_key
        for toggle in POLICY_TOGGLES
        if TargetKind.USER in toggle.kinds
    }
)


class FirewallaControlManager:
    """App-style controls for one Firewalla box."""

    def __init__(
        self,
        coordinator: FirewallaDataUpdateCoordinator,
        client: FirewallaApiClient,
        wans: Callable[[], Sequence[tuple[str, str]]] | None = None,
    ) -> None:
        """Initialize the manager."""
        self._coordinator = coordinator
        self._client = client
        # (uuid, name) of each WAN, for routes.
        self._wans = wans or (lambda: [])
        # Scan results are not in init; they are fetched when asked for.
        self._external_scan: dict[str, Any] | None = None
        self._vulnerability_scan: dict[str, Any] | None = None
        self._cached_payload: object = None
        self._snapshot = ControlSnapshot()
        self._rules: list[RuleEntry] = []
        self._rules_payload: object = None
        # Per-target timer choice for the next block ("Always", "1 hour" ...).
        self._timer_choice: dict[str, str] = {}
        self._listeners: list[Callable[[], None]] = []
        # Changes that build on each other, by what they change. See `in_order`.
        self._order_locks: dict[str, asyncio.Lock] = {}
        self._unconfirmed: dict[str, int] = {}

    # --- reading -----------------------------------------------------------

    @property
    def snapshot(self) -> ControlSnapshot:
        """Return the control state for the latest init payload."""
        payload = self._coordinator.last_init_payload
        if payload is not self._cached_payload:
            self._snapshot = build_control_snapshot(payload)
            self._cached_payload = payload
        return self._snapshot

    @property
    def rules(self) -> list[RuleEntry]:
        """Return the rules the app's Rules page lists, newest first."""
        payload = self._coordinator.last_init_payload
        snapshot = self.snapshot
        if payload is not self._rules_payload:
            self._rules = build_rule_entries(
                payload, snapshot, exits={e["id"]: e["name"] for e in self.exits}
            )
            self._rules_payload = payload
        return self._rules

    @property
    def last_refresh_request(self) -> int:
        """Return the last read that started before the latest change."""
        return self._coordinator.last_refresh_request

    @asynccontextmanager
    async def in_order(self, key: str) -> AsyncIterator[None]:
        """Run changes to the same thing one by one, each on current data.

        A change is built from what the box last reported (the rules an unblock
        deletes, the policy a toggle edits), so one that quickly follows another
        waits for it and then reads the box again first.
        """
        async with self._order_locks.setdefault(key, asyncio.Lock()):
            since = self._unconfirmed.get(key)
            if since is not None and self._coordinator.last_completed_read <= since:
                await self._coordinator.async_refresh()
                if not self._coordinator.last_update_success:
                    raise FirewallaControlError(str(self._coordinator.last_exception))
            try:
                yield
            except Exception:
                # It may have failed halfway, so what is known may be wrong now.
                await self._coordinator.async_request_refresh()
                raise
            finally:
                self._unconfirmed[key] = self._coordinator.last_refresh_request

    # --- VPN clients and route exits ------------------------------------------

    def _box_policy(self) -> dict[str, Any]:
        box = self.snapshot.find(TargetKind.BOX, "box")
        return dict(box.policy) if box else {}

    @property
    def vpn_clients(self) -> list[VpnClient]:
        """Return the box's VPN client profiles."""
        return build_vpn_clients(
            self._coordinator.last_init_payload, self._box_policy()
        )

    def require_vpn_client(self, profile: str) -> VpnClient:
        """Return a VPN client by profile id or name, or raise."""
        wanted = profile.strip().casefold()
        for client in self.vpn_clients:
            if wanted in (client.profile_id.casefold(), client.name.casefold()):
                return client
        names = ", ".join(c.name for c in self.vpn_clients) or "none"
        raise FirewallaControlError(f"No VPN client '{profile}' (the box has: {names})")

    @property
    def exits(self) -> list[dict[str, Any]]:
        """Return where a route can send traffic: each WAN and VPN client."""
        exits = [
            {"id": uuid, "name": name, "network_kind": "wan"}
            for uuid, name in self._wans()
        ]
        exits += [
            {"id": c.exit_id, "name": c.name, "network_kind": "vpn"}
            for c in self.vpn_clients
        ]
        return exits

    def _resolve_exit(self, via: str) -> str:
        wanted = via.strip().casefold()
        for exit_ in self.exits:
            if wanted in (str(exit_["id"]).casefold(), str(exit_["name"]).casefold()):
                return str(exit_["id"])
        names = ", ".join(str(e["name"]) for e in self.exits) or "none"
        raise FirewallaControlError(f"No WAN or VPN '{via}' (choices: {names})")

    def target_vpn(self, unique_key: str) -> str | None:
        """Return the VPN profile a target is sent through, if any."""
        return target_vpn(self.require_target(unique_key).policy)

    async def async_set_vpn_client(self, profile: str, enabled: bool) -> None:
        """Connect or disconnect a VPN client, like its switch in the app.

        The command brings the tunnel up or down and answers once that is done
        (the box gives up connecting after a minute). The box policy keeps the
        client that way after a restart; a client that cannot connect is not
        left turned on.
        """
        client = self.require_vpn_client(profile)
        # Turning one off while it connects waits, so the last choice wins.
        async with self.in_order(f"vpn/{client.profile_id}"):
            await self._async_switch_vpn_client(client, enabled)

    async def _async_switch_vpn_client(self, client: VpnClient, enabled: bool) -> None:
        stopped = not enabled
        try:
            await self._client.async_run_command(
                "startVpnClient" if enabled else "stopVpnClient",
                {"type": client.vpn_type, "profileId": client.profile_id},
            )
        except FirewallaProtocolError as err:
            if enabled:
                raise FirewallaControlError(
                    f"The box could not connect {client.name}: {err}"
                ) from err
            # The box also stops a client once its policy says off.
            stopped = False
            LOGGER.warning("Stopping VPN client %s failed: %s", client.name, err)
        # Every client is in one policy value, so never build it on old data.
        async with self.in_order("box/vpnClient"):
            value = build_box_vpn_policy(
                self._box_policy(), client, enabled, stopped=stopped
            )
            await self._client.async_set_target_policy("0.0.0.0", {"vpnClient": value})
            await self._coordinator.async_request_refresh()

    async def async_set_target_vpn(self, unique_key: str, profile: str | None) -> None:
        """Send a device, group, user or network through a VPN client (None = off).

        A client that is down is connected first: the box would keep the choice
        but send nothing through it, or block the target if its kill switch is on.
        """
        target = self.require_target(unique_key)
        if target.kind is TargetKind.BOX:
            raise FirewallaControlError(
                "Pick a device, group, user or network; for all traffic use a route"
            )
        async with self.in_order(f"{unique_key}/vpn"):
            if profile:
                profile_id = self.require_vpn_client(profile).profile_id
                async with self.in_order(f"vpn/{profile_id}"):
                    client = self.require_vpn_client(profile_id)
                    if not (client.enabled and client.connected):
                        await self._async_switch_vpn_client(client, True)
                value: dict[str, Any] = {"state": True, "profileId": profile_id}
            else:
                current = self.require_target(unique_key).policy.get("vpnClient")
                value = dict(current) if isinstance(current, dict) else {}
                value["state"] = False
            await self._async_write_policy(target, {"vpnClient": value})
            await self._coordinator.async_request_refresh()

    async def _async_write_policy(
        self, target: ControlTarget, value: dict[str, Any]
    ) -> None:
        """Write a target's settings.

        Earlier versions wrote a user's settings to the user's own id. The box
        still applies those to the user's devices, but the app does not show
        them, so clear the ones being written now.
        """
        await self._client.async_set_target_policy(target.policy_target, value)
        cleared: dict[str, Any] = {}
        for key in value.keys() & _USER_POLICY_KEYS:
            old = target.misplaced_policy.get(key, False)
            if isinstance(old, Mapping):
                if old.get("state", False) is not False:
                    cleared[key] = {**old, "state": False}
            elif old is not False:
                cleared[key] = False
        if cleared:
            await self._client.async_set_target_policy(
                f"tag:{target.target_id}", cleared
            )

    def require_rule(self, rule_id: str) -> RuleEntry:
        """Return one rule or raise."""
        for rule in self.rules:
            if rule.rule_id == str(rule_id):
                return rule
        raise FirewallaControlError(f"Rule {rule_id} is not on the box any more")

    def target(self, unique_key: str) -> ControlTarget | None:
        """Return one target by its unique key."""
        return self.snapshot.targets.get(unique_key)

    def require_target(self, unique_key: str) -> ControlTarget:
        """Return one target or raise."""
        target = self.target(unique_key)
        if target is None:
            raise FirewallaControlError(
                f"Firewalla target {unique_key} is not on the box any more"
            )
        return target

    def timer_choice(self, unique_key: str) -> str:
        """Return the timer the next block on this target will use."""
        return self._timer_choice.get(unique_key, DEFAULT_TIMER_PRESET)

    def set_timer_choice(self, unique_key: str, preset_key: str) -> None:
        """Remember the timer for the next block on this target."""
        if preset_key not in TIMER_PRESETS_BY_KEY:
            raise FirewallaControlError(f"Unknown timer {preset_key}")
        self._timer_choice[unique_key] = preset_key
        self._notify()

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call `listener` when a local-only setting (the timer) changes."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # --- block tiles and app blocks -------------------------------------

    def _block_state(self, target: ControlTarget, block_key: str) -> BlockState:
        if block_key.startswith("app:"):
            return target.apps.get(block_key[4:], BlockState())
        return target.tiles.get(block_key, BlockState())

    def _minutes_for(
        self,
        target: ControlTarget,
        minutes: int | None,
        until: float | None,
        use_timer_choice: bool,
    ) -> int | None:
        if until is not None:
            remaining = int((until - time.time()) / 60)
            if remaining < 1:
                raise FirewallaControlError("That time has already passed")
            return remaining
        if minutes is not None:
            return minutes if minutes > 0 else None
        if use_timer_choice:
            return TIMER_PRESETS_BY_KEY[self.timer_choice(target.unique_key)].minutes
        return None

    def build_block_payload(
        self, target: ControlTarget, block_key: str, minutes: int | None
    ) -> dict[str, Any]:
        """Return the rule the app would create for this block."""
        payload: dict[str, Any] = {
            "action": "block",
            "appTimeUsage": {},
            "disturbLevel": "",
            "disturbMethod": {},
            "duration": "",
            "scope": [],
            "trust": "",
            "updatedTime": time.time(),
            "useBf": True,
        }
        if block_key.startswith("app:"):
            app_id = block_key[4:]
            payload["type"] = "category"
            payload["target"] = f"{APP_RULE_TARGET_PREFIX}{app_id}"
            payload["app_name"] = app_id
            payload["direction"] = "outbound"
        else:
            tile = BLOCK_TILES_BY_KEY.get(block_key)
            if tile is None:
                raise FirewallaControlError(f"Unknown block tile {block_key}")
            payload["type"] = tile.rule_type
            payload["target"] = tile.rule_target
            payload["direction"] = "bidirection"

        if target.kind is TargetKind.DEVICE:
            if payload["type"] == "mac":
                payload["target"] = target.mac
            else:
                payload["scope"] = [target.mac]
        elif target.kind is TargetKind.BOX:
            if payload["type"] == "mac":
                raise FirewallaControlError(
                    "Blocking the whole internet for every device is not offered"
                )
        else:
            if payload["type"] == "mac":
                payload["target"] = "TAG"
            payload["tag"] = list(target.rule_tags[:1])

        if minutes:
            payload["expire"] = str(int(minutes) * 60)
            payload["autoDeleteWhenExpires"] = "1"
        return payload

    async def _async_release_rule(self, target: ControlTarget, rule_id: str) -> None:
        """Take a target off a rule, and delete the rule if nobody else is on it.

        One rule can cover several groups or devices. Deleting it for one of
        them would also unblock the others.
        """
        # Two targets can leave the same rule at once; the second has to start
        # from what the first one left.
        async with self.in_order(f"rule/{rule_id}"):
            payload = self._coordinator.last_init_payload or {}
            raw_rules = payload.get("policyRules")
            rule = next(
                (
                    rule
                    for rule in (raw_rules if isinstance(raw_rules, list) else [])
                    if isinstance(rule, Mapping) and str(rule.get("pid")) == rule_id
                ),
                None,
            )
            if rule is None:
                return
            changes = scope_without(rule, target)
            if changes is None:
                await self._client.async_delete_rule(rule_id)
            elif changes:
                await self._client.async_update_rule_raw(
                    {"pid": rule_id, **changes, "updatedTime": time.time()}
                )
                # Makes the next one to leave this rule read it again first.
                await self._coordinator.async_request_refresh()

    async def async_block(
        self,
        unique_key: str,
        block_key: str,
        *,
        minutes: int | None = None,
        until: float | None = None,
        use_timer_choice: bool = True,
        schedule: RuleSchedule | None = None,
    ) -> None:
        """Turn one tile or app block on, for a while, always or on a schedule.

        A scheduled block is a separate rule with active hours; it does not
        replace the target's always-on block.
        """
        target = self.require_target(unique_key)
        if schedule is not None and schedule.mode != SCHEDULE_ALWAYS:
            payload = self.build_block_payload(target, block_key, None)
            payload.update(
                {k: v for k, v in schedule_fields(schedule).items() if v != ""}
            )
            await self._client.async_create_rule_raw(payload)
            await self._coordinator.async_request_refresh()
            return
        duration = self._minutes_for(target, minutes, until, use_timer_choice)
        state = self._block_state(target, block_key)
        # Replace the target's own rules so a new timer wins over an old one.
        for rule_id in [*state.rule_ids, *state.paused_rule_ids]:
            await self._async_release_rule(target, rule_id)
        payload = self.build_block_payload(target, block_key, duration)
        LOGGER.debug("Creating Firewalla block rule for %s: %s", unique_key, payload)
        await self._client.async_create_rule_raw(payload)
        await self._coordinator.async_request_refresh()

    async def async_unblock(self, unique_key: str, block_key: str) -> None:
        """Turn one tile or app block off on this target."""
        target = self.require_target(unique_key)
        state = self._block_state(target, block_key)
        rule_ids = [*state.rule_ids, *state.paused_rule_ids]
        if not rule_ids and state.inherited:
            raise FirewallaControlError(
                f"{target.name} is blocked by its {state.source}; "
                f"turn the block off on the {state.source}"
            )
        for rule_id in rule_ids:
            await self._async_release_rule(target, rule_id)
        await self._coordinator.async_request_refresh()

    # --- toggles -------------------------------------------------------------

    async def async_set_toggle(
        self,
        unique_key: str,
        toggle_key: str,
        turn_on: bool,
        *,
        minutes: int | None = None,
    ) -> None:
        """Turn one policy toggle on or off.

        `minutes` is honoured by the two timed toggles: Emergency Access stays
        on for that long, and turning Rules Active off pauses rules that long.
        """
        target = self.require_target(unique_key)
        toggle = POLICY_TOGGLES_BY_KEY.get(toggle_key)
        if toggle is None or target.kind not in toggle.kinds:
            raise FirewallaControlError(
                f"{toggle_key} is not available on {target.name}"
            )
        if toggle.key in self.snapshot.rule_toggles and (
            toggle.key == "family_protect" or target.kind is not TargetKind.BOX
        ):
            # The app applies these with its own block rules. Writing the policy
            # would not change them: for Content Filtering it would turn on the
            # older DNS-based filter alongside.
            raise FirewallaControlError(
                f"{toggle.label} is managed by the Firewalla app on this box. "
                f"Change it in the app (Controls > {toggle.label} > Apply To)"
            )
        if (
            target.kind is TargetKind.BOX
            and toggle.feature
            and (toggle.feature in self.snapshot.features or not toggle.policy_key)
        ):
            # The app's main switch for the feature, on its own page.
            await self._client.async_set_feature(toggle.feature, turn_on)
            box_rule = (
                target.policy.get(toggle.policy_key) if toggle.policy_key else None
            )
            if turn_on and toggle.key == "new_device_quarantine":
                quarantine = box_rule if isinstance(box_rule, dict) else {}
                if not quarantine.get("tag"):
                    raise FirewallaControlError(
                        "Pick the quarantine group first (set_quarantine_group)"
                    )
                if quarantine.get("state") is not True:
                    await self._client.async_set_target_policy(
                        target.policy_target,
                        {"newDeviceTag": {**quarantine, "state": True}},
                    )
            if (
                turn_on
                and toggle.key == "ntp_intercept"
                and not (isinstance(box_rule, dict) and box_rule.get("state") is True)
            ):
                # NTP Intercept also needs its Apply To; default to all networks.
                await self._client.async_set_target_policy(
                    target.policy_target, {toggle.policy_key: {"state": True}}
                )
            await self._coordinator.async_request_refresh()
            return
        if toggle.vpn_server is not None:
            # One at a time: a write makes any config read before it stale.
            async with self._order_locks.setdefault("networkConfig", asyncio.Lock()):
                await self._async_set_vpn_server(
                    toggle.vpn_server, toggle.label, turn_on
                )
            await self._coordinator.async_request_refresh()
            return
        value: dict[str, Any] = {
            toggle.policy_key: build_toggle_value(
                target.policy,
                toggle,
                turn_on,
                below_box=target.kind is not TargetKind.BOX,
            )
        }
        if toggle.key == "auto_scan" and turn_on:
            scan = value["weak_password_scan"]
            # The box needs a schedule; keep the app's, or scan nightly at 3:00.
            scan.setdefault("cron", AUTO_SCAN_DEFAULT_CRON)
            scan["ts"] = int(time.time())
        if toggle.policy_key == "acl":
            acl_off = value["acl"] is False
            if acl_off and minutes:
                value["aclTimer"] = {
                    "state": True,
                    "time": int(time.time() + minutes * 60),
                }
            else:
                value["aclTimer"] = {}
        await self._async_write_policy(target, value)
        await self._coordinator.async_request_refresh()

    async def _async_set_vpn_server(
        self, category: str, label: str, turn_on: bool
    ) -> None:
        """Turn the box's WireGuard or AmneziaWG server on or off.

        The box only takes its whole network config back, so it is read right
        before the write. Its `ncid` goes along, and the box refuses the write
        if anything changed the config in between.
        """
        config = await self._client.async_get_item("networkConfig")
        server = find_vpn_server(config, category)
        if server is None:
            raise FirewallaControlError(
                f"{label} is not set up on this box. Set it up in the Firewalla app"
            )
        if server.get("enabled") is turn_on:
            return
        # Without the server's key the box could not bring the server up, and
        # every client profile would stop working.
        if not _WIREGUARD_KEY_RE.fullmatch(str(server.get("privateKey") or "")):
            raise FirewallaControlError(
                f"The box did not report the {label} key, so writing its settings "
                "back could break it. Change it in the Firewalla app"
            )
        server["enabled"] = turn_on
        config["ts"] = int(time.time() * 1000)
        await self._client.async_set_network_config(config)

    async def async_set_policy(
        self, unique_key: str, policy_value: dict[str, Any]
    ) -> None:
        """Write raw policy keys (for anything the catalog does not name)."""
        target = self.require_target(unique_key)
        await self._async_write_policy(target, policy_value)
        await self._coordinator.async_request_refresh()

    # --- time limits ---------------------------------------------------------

    def _limit_target(self, unique_key: str) -> ControlTarget:
        target = self.require_target(unique_key)
        if target.kind not in TIME_LIMIT_KINDS:
            raise FirewallaControlError(
                f"Time limits are set on devices, groups, users or networks, "
                f"not on {target.name}"
            )
        return target

    def own_time_limit(
        self, target: ControlTarget, limit_key: str
    ) -> TimeLimitState | None:
        """Return the target's own limit (not one it inherits from a group)."""
        limit = target.time_limits.get(limit_key)
        return None if limit is None or limit.inherited else limit

    def _require_own_limit(
        self, target: ControlTarget, limit_key: str
    ) -> TimeLimitState:
        limit = self.own_time_limit(target, limit_key)
        if limit is not None:
            return limit
        if limit_key in target.time_limits:
            source = target.time_limits[limit_key].source
            raise FirewallaControlError(
                f"The {limit_key} time limit on {target.name} comes from its "
                f"{source}; change it on the {source}"
            )
        raise FirewallaControlError(
            f"{target.name} has no {limit_key} time limit; set one first"
        )

    def build_time_limit_payload(
        self, target: ControlTarget, limit_key: str, minutes: int
    ) -> dict[str, Any]:
        """Return the rule the app creates for a daily time limit."""
        block_key = (
            "internet" if limit_key == TIME_LIMIT_INTERNET else f"app:{limit_key}"
        )
        payload = self.build_block_payload(target, block_key, None)
        payload["action"] = TIME_LIMIT_ACTION
        payload["appTimeUsage"] = {
            "app": limit_key,
            "apps": [limit_key],
            "uniqueMinute": True,
            "quota": int(minutes),
            "period": TIME_LIMIT_PERIOD_DAILY,
        }
        return payload

    def _usage_value(self, limit: TimeLimitState, limit_key: str) -> dict[str, Any]:
        """Return the rule's full `appTimeUsage`, which an update replaces."""
        # A limit the app made for several apps at once is keyed "a+b".
        apps = limit_key.split("+")
        value: dict[str, Any] = {
            "app": apps[0],
            "apps": apps,
            "uniqueMinute": True,
            "quota": limit.quota,
            "period": limit.period or TIME_LIMIT_PERIOD_DAILY,
        }
        now = time.time()
        if limit.extra_active(now):
            value["extraQuota"] = limit.extra
            value["extraQuotaUntilTs"] = limit.extra_until
        return value

    async def async_set_time_limit(
        self,
        unique_key: str,
        limit_key: str,
        minutes: int | None,
        *,
        paused: bool | None = None,
    ) -> None:
        """Set, change or remove (`minutes` 0) a daily limit; pause or resume it."""
        target = self._limit_target(unique_key)
        limit = self.own_time_limit(target, limit_key)
        if limit is None and "+" in limit_key:
            raise FirewallaControlError("Set a time limit on one app at a time")
        if minutes is not None and minutes <= 0:
            if limit is None:
                return
            await self._async_release_rule(target, limit.rule_id)
            await self._coordinator.async_request_refresh()
            return
        if minutes is not None and minutes > TIME_LIMIT_MAX_MINUTES:
            raise FirewallaControlError("A daily limit can be at most 24 hours")

        if limit is None:
            if minutes is None:
                self._require_own_limit(target, limit_key)
                return
            payload = self.build_time_limit_payload(target, limit_key, minutes)
            if paused:
                payload["disabled"] = "1"
            LOGGER.debug("Creating time limit for %s: %s", unique_key, payload)
            await self._client.async_create_rule_raw(payload)
        else:
            if minutes is not None and minutes != limit.quota:
                usage = self._usage_value(limit, limit_key)
                usage["quota"] = int(minutes)
                await self._client.async_update_rule_raw(
                    {
                        "pid": limit.rule_id,
                        "appTimeUsage": usage,
                        "updatedTime": time.time(),
                    }
                )
            if paused is not None and paused != limit.paused:
                await self._client.async_update_rule_control_only(
                    limit.rule_id, enabled=not paused
                )
        await self._coordinator.async_request_refresh()

    async def async_add_extra_time(
        self, unique_key: str, limit_key: str, minutes: int
    ) -> None:
        """Give extra minutes for today, like the app's "Extra Time" button."""
        if minutes <= 0:
            raise FirewallaControlError("Extra time must be at least one minute")
        target = self._limit_target(unique_key)
        limit = self._require_own_limit(target, limit_key)
        usage = self._usage_value(limit, limit_key)
        # Extra time is for the current period: it ends at the next midnight.
        midnight = dt_util.start_of_local_day() + timedelta(days=1)
        usage["extraQuota"] = limit.extra_active(time.time()) + int(minutes)
        usage["extraQuotaUntilTs"] = int(midnight.timestamp())
        await self._client.async_update_rule_raw(
            {"pid": limit.rule_id, "appTimeUsage": usage, "updatedTime": time.time()}
        )
        await self._coordinator.async_request_refresh()

    # --- rules (the app's Rules page) ------------------------------------------

    async def async_add_rule(
        self,
        *,
        action: str,
        match: str,
        value: str,
        scope: str | None = None,
        direction: str | None = None,
        schedule: RuleSchedule | None = None,
        minutes: int | None = None,
        notes: str | None = None,
        name: str | None = None,
        disturb_level: str | None = None,
        disturb_method: dict[str, Any] | None = None,
        qos: dict[str, Any] | None = None,
        route: dict[str, Any] | None = None,
    ) -> str | None:
        """Create a rule like the app's New Rule form; `scope` None = all."""
        target = self.require_target(scope) if scope else None
        if action == "route":
            route = {**(route or {})}
            route["via"] = self._resolve_exit(str(route.get("via") or ""))
        try:
            payload = build_rule_payload(
                action=action,
                target_type=match,
                value=value,
                scope_kind=target.kind if target else TargetKind.BOX,
                scope_mac=target.mac if target else None,
                scope_tags=list(target.rule_tags) if target else [],
                direction=direction,
                schedule=schedule,
                minutes=minutes,
                notes=notes,
                name=name,
                disturb_level=disturb_level,
                disturb_method=disturb_method,
                qos=qos,
                route=route,
            )
        except RuleError as err:
            raise FirewallaControlError(str(err)) from err
        LOGGER.debug("Creating Firewalla rule: %s", payload)
        rule_id = await self._client.async_create_rule_raw(payload)
        await self._coordinator.async_request_refresh()
        return rule_id

    async def async_set_rule_schedule(
        self, rule_id: str, schedule: RuleSchedule
    ) -> None:
        """Change when a rule is active (Always clears the schedule)."""
        rule = self.require_rule(rule_id)
        value: dict[str, Any] = {"pid": rule.rule_id, **schedule_fields(schedule)}
        if schedule.mode != SCHEDULE_ALWAYS:
            # A schedule replaces a timer.
            value["expire"] = ""
        if "disabled" not in value and rule.schedule.mode == SCHEDULE_ONCE:
            # A one-time rule waiting for its start is held paused; release it.
            value["disabled"] = "0"
        value["updatedTime"] = time.time()
        await self._client.async_update_rule_raw(value)
        await self._coordinator.async_request_refresh()

    async def async_update_rule(
        self,
        rule_id: str,
        *,
        action: str | None = None,
        notes: str | None = None,
        name: str | None = None,
        disturb_level: str | None = None,
        disturb_method: dict[str, Any] | None = None,
        qos: dict[str, Any] | None = None,
        route: dict[str, Any] | None = None,
    ) -> None:
        """Change a rule's action, Disturb level, Smart Queue, route, name or notes."""
        rule = self.require_rule(rule_id)
        value: dict[str, Any] = {"pid": rule.rule_id, "updatedTime": time.time()}
        new_action = action or rule.action
        try:
            if qos is not None:
                if rule.action != "qos":
                    raise RuleError("That is not a Smart Queue rule")
                value.update(qos_fields({**(rule.qos or {}), **qos}))
            if route is not None:
                if rule.action != "route":
                    raise RuleError("That is not a route")
                merged = {**(rule.route or {}), **route}
                if route.get("via"):
                    merged["via"] = self._resolve_exit(str(route["via"]))
                value.update(route_fields(merged))
        except RuleError as err:
            raise FirewallaControlError(str(err)) from err
        if action is not None and action != rule.action:
            if rule.action in ("qos", "route"):
                raise FirewallaControlError(
                    "Smart Queue rules and routes keep their action; add a new rule"
                )
            if not rule.editable or action not in RULE_ACTIONS:
                raise FirewallaControlError("That rule's action cannot be changed")
            if action == "disturb" and rule.target_type not in DISTURB_MATCHES:
                raise FirewallaControlError(
                    f"Disturb works on {', '.join(DISTURB_MATCHES)}"
                )
            value["action"] = action
            if rule.target_type == "app":
                prefix = (
                    DISTURB_TARGET_PREFIX
                    if action == "disturb"
                    else APP_RULE_TARGET_PREFIX
                )
                value["target"] = f"{prefix}{rule.target}"
            if action != "disturb":
                value["disturbLevel"] = ""
                value["disturbMethod"] = {}
        if new_action == "disturb" and (
            disturb_level is not None or action == "disturb"
        ):
            try:
                value.update(
                    disturb_fields(disturb_level or rule.disturb_level, disturb_method)
                )
            except RuleError as err:
                raise FirewallaControlError(str(err)) from err
        if notes is not None:
            value["notes"] = notes.strip()
        if name is not None:
            value["_name"] = name.strip()
        await self._client.async_update_rule_raw(value)
        await self._coordinator.async_request_refresh()

    async def async_pause_rule(
        self, rule_id: str, *, minutes: int | None = None
    ) -> None:
        """Pause a rule, for a while or until resumed."""
        rule = self.require_rule(rule_id)
        idle_ts = int(time.time() + minutes * 60) if minutes else None
        await self._client.async_update_rule_control_only(
            rule.rule_id, enabled=False, idle_ts=idle_ts
        )
        await self._coordinator.async_request_refresh()

    async def async_resume_rule(self, rule_id: str) -> None:
        """Turn a paused rule back on."""
        rule = self.require_rule(rule_id)
        await self._client.async_update_rule_control_only(rule.rule_id, enabled=True)
        await self._coordinator.async_request_refresh()

    async def async_delete_rule(self, rule_id: str) -> None:
        """Delete a rule."""
        rule = self.require_rule(rule_id)
        await self._client.async_delete_rule(rule.rule_id)
        await self._coordinator.async_request_refresh()

    # --- Ad Block mode -------------------------------------------------------------

    def _adblock_ext(self) -> dict[str, Any]:
        box = self.snapshot.find(TargetKind.BOX, "box")
        ext: Any = box.policy.get("adblock_ext") if box else None
        if isinstance(ext, str) and ext.strip():
            try:
                ext = json.loads(ext)
            except ValueError:
                ext = None
        return dict(ext) if isinstance(ext, dict) else {}

    @property
    def content_filtering(self) -> dict[str, Any] | None:
        """Return Content Filtering as the app's Controls page shows it.

        `{"mode", "on", "blocks"}` from `policy.app.family`, or None when the
        app has not set it up. `blocks` lists the categories that are on.
        """
        app = self._box_policy().get("app")
        family = app.get("family") if isinstance(app, dict) else None
        if not isinstance(family, dict):
            return None
        setting = family.get("setting")
        setting = setting if isinstance(setting, dict) else {}
        return {
            "mode": family.get("mode"),
            "on": family.get("state") is True,
            "blocks": sorted(
                key for key in CONTENT_FILTER_CATEGORIES if setting.get(key) is True
            ),
        }

    @property
    def adblock_mode(self) -> str | None:
        """Return the Ad Block mode, "default" or "strict"; None if unknown."""
        config = self._adblock_ext().get("userconfig")
        if not isinstance(config, dict) or not config:
            return None
        return "strict" if config.get("ads-adv") == "on" else "default"

    async def async_set_adblock_mode(self, mode: str) -> None:
        """Switch Ad Block between Default and Strict, as on the app's page."""
        if mode not in ("default", "strict"):
            raise FirewallaControlError("Ad Block mode is default or strict")
        ext = self._adblock_ext()
        config = ext.get("userconfig")
        if not isinstance(config, dict) or not config:
            # The filter lists come from the box's cloud config; without the
            # app's first choice the right list names are not known here.
            raise FirewallaControlError(
                "Pick an Ad Block mode once in the Firewalla app first"
            )
        ext["userconfig"] = {**config, "ads-adv": "on" if mode == "strict" else "off"}
        await self._client.async_set_target_policy("0.0.0.0", {"adblock_ext": ext})
        await self._coordinator.async_request_refresh()

    # --- Scan ------------------------------------------------------------------------

    def _device_names(self) -> dict[str, str]:
        return {
            t.mac.lower(): t.name
            for t in self.snapshot.targets.values()
            if t.kind is TargetKind.DEVICE and t.mac
        }

    @property
    def port_forwards(self) -> list[dict[str, Any]]:
        """Return the box's port forwards."""
        return parse_port_forwards(
            self._coordinator.last_init_payload, self._device_names()
        )

    @property
    def scan_results(self) -> dict[str, Any]:
        """Return the last fetched scan results (None before the first fetch)."""
        return {
            "external": self._external_scan,
            "vulnerabilities": self._vulnerability_scan,
            "port_forwards": self.port_forwards,
            "auto_scan": self._box_policy().get("weak_password_scan") or None,
        }

    async def async_refresh_scans(self) -> dict[str, Any]:
        """Fetch both scan results from the box."""
        wan_names = dict(self._wans())
        external = await self._client.async_get_item("externalScanResults")
        self._external_scan = parse_external_scan(external, wan_names)
        weak = await self._client.async_get_item("weakPasswordScanTasks")
        self._vulnerability_scan = parse_vulnerability_scan(weak, self._device_names())
        self._notify()
        return self.scan_results

    async def async_scan_open_ports(self) -> dict[str, Any]:
        """Run the app's Scan Open Ports (from the Internet, every WAN)."""
        result = await self._client.async_run_command(
            "startExternalScan", {"target": "0.0.0.0"}
        )
        self._external_scan = parse_external_scan(result, dict(self._wans()))
        self._notify()
        return self._external_scan

    async def async_scan_vulnerabilities(self) -> dict[str, Any]:
        """Start the app's Scan System Vulnerabilities on the Scan Scope."""
        result = await self._client.async_run_command(
            "scheduleWeakPasswordScanTask", {"type": "host", "target": "0.0.0.0"}
        )
        self._vulnerability_scan = parse_vulnerability_scan(
            result, self._device_names()
        )
        self._notify()
        return self._vulnerability_scan

    async def async_stop_vulnerability_scan(self) -> None:
        """Stop a running vulnerability scan."""
        result = await self._client.async_run_command("stopWeakPasswordScanTask")
        self._vulnerability_scan = parse_vulnerability_scan(
            result, self._device_names()
        )
        self._notify()

    # --- Services: Custom DNS Rules ---------------------------------------------------

    async def async_add_dns_override(
        self, domain: str, address: str, scope: str | None = None
    ) -> str | None:
        """Answer DNS for `domain` with `address`, like a Custom DNS Rule."""
        domain = domain.strip().lower().rstrip(".")
        if not _DOMAIN_RE.match(domain):
            raise FirewallaControlError(f"'{domain}' is not a domain like nas.home")
        try:
            ip = str(ipaddress.ip_address(address.strip()))
        except ValueError as err:
            raise FirewallaControlError(f"'{address}' is not an IP address") from err
        target = self.require_target(scope) if scope else None
        payload: dict[str, Any] = {
            "action": "address",
            "type": "dns",
            "target": domain,
            "resolver": ip,
            "direction": "outbound",
            "dnsmasq_only": True,
            "scope": [],
            "updatedTime": time.time(),
        }
        if target is not None and target.kind is TargetKind.DEVICE:
            payload["scope"] = [target.mac]
        elif target is not None and target.kind is not TargetKind.BOX:
            payload["tag"] = list(target.rule_tags[:1])
        rule_id = await self._client.async_create_rule_raw(payload)
        await self._coordinator.async_request_refresh()
        return rule_id

    # --- Device Active Protect -------------------------------------------------------

    async def async_dap_restart_learning(self, unique_key: str) -> None:
        """Restart Device Active Protect's learning for one device."""
        target = self.require_target(unique_key)
        if target.kind is not TargetKind.DEVICE or not target.mac:
            raise FirewallaControlError("Restart Learning works on a device")
        await self._client.async_run_command(
            "dap",
            {
                "method": "POST",
                "path": f"/devices/{target.mac.upper()}/state",
                "body": {"state": "learning"},
            },
        )

    # --- Users ---------------------------------------------------------------------

    def _user(self, unique_key: str) -> ControlTarget:
        target = self.require_target(unique_key)
        if target.kind is not TargetKind.USER:
            raise FirewallaControlError(f"{target.name} is not a user")
        return target

    def _affiliated_group(self, user_id: str) -> str | None:
        users = self._coordinator.last_init_payload or {}
        section = users.get("userTags") if isinstance(users, Mapping) else None
        tag = section.get(user_id) if isinstance(section, Mapping) else None
        group = tag.get("affiliatedTag") if isinstance(tag, Mapping) else None
        return str(group) if group else None

    def user_devices(self, unique_key: str) -> list[ControlTarget]:
        """Return the devices that belong to a user, as the app lists them."""
        user = self._user(unique_key)
        refs = set(user.rule_tags)
        return [
            t
            for t in self.snapshot.targets.values()
            if t.kind is TargetKind.DEVICE and refs & set(t.parent_tags)
        ]

    async def async_create_user(self, name: str) -> str | None:
        """Create a user like the app's Create User (with its device group)."""
        name = name.strip()
        if not name:
            raise FirewallaControlError("A user needs a name")
        if any(
            t.kind is TargetKind.USER and t.name.lower() == name.lower()
            for t in self.snapshot.targets.values()
        ):
            raise FirewallaControlError(f"There is already a user called {name}")
        # The app names the user's hidden device group with a random code.
        code = "".join(secrets.choice(_USER_GROUP_CHARS) for _ in range(8))
        result = await self._client.async_run_command(
            "tag:create",
            {
                "name": name,
                "obj": {"type": "user"},
                "affiliated": {"name": code, "obj": {}},
            },
        )
        await self._coordinator.async_request_refresh()
        uid = result.get("uid") if isinstance(result, Mapping) else None
        return str(uid) if uid is not None else None

    async def async_rename_user(self, unique_key: str, name: str) -> None:
        """Rename a user."""
        user = self._user(unique_key)
        if not name.strip():
            raise FirewallaControlError("A user needs a name")
        await self._client.async_set_item(
            "tag", {"name": name.strip()}, target=user.target_id
        )
        await self._coordinator.async_request_refresh()

    async def async_delete_user(self, unique_key: str) -> None:
        """Delete a user and its hidden device group; its devices stay."""
        user = self._user(unique_key)
        for device in self.user_devices(unique_key):
            await self._set_device_user(device, None)
        await self._client.async_run_command(
            "tag:remove", {"uid": user.target_id, "name": user.name}
        )
        group = self._affiliated_group(user.target_id)
        if group:
            await self._client.async_run_command(
                "tag:remove", {"uid": group, "forceDetach": True}
            )
        await self._coordinator.async_request_refresh()

    async def _set_device_user(
        self, device: ControlTarget, user: ControlTarget | None
    ) -> None:
        """Put a device in one user (or none), like the app's Manage Devices.

        The app puts the device in the user's hidden group, where the user's
        settings are; the device's own `userTags` stays empty.
        """
        groups = [str(g) for g in _as_list(device.policy.get("tags"))]
        # Leave every user's hidden device group; keep ordinary groups.
        hidden = {
            str(g)
            for t in self.snapshot.targets.values()
            if t.kind is TargetKind.USER
            for g in [self._affiliated_group(t.target_id)]
            if g
        }
        wanted = [g for g in groups if g not in hidden]
        group = self._affiliated_group(user.target_id) if user is not None else None
        value: dict[str, Any] = {"userTags": []}
        if group:
            wanted.append(group)
        elif user is not None:
            value["userTags"] = [user.target_id]
        if wanted != groups:
            value["tags"] = wanted
        await self._client.async_set_target_policy(device.policy_target, value)

    async def async_set_user_devices(
        self, unique_key: str, device_keys: list[str]
    ) -> None:
        """Make exactly these devices belong to the user."""
        user = self._user(unique_key)
        wanted = []
        for key in device_keys:
            device = self.require_target(key)
            if device.kind is not TargetKind.DEVICE:
                raise FirewallaControlError(f"{device.name} is not a device")
            wanted.append(device)
        current = {t.unique_key for t in self.user_devices(unique_key)}
        wanted_keys = {t.unique_key for t in wanted}
        group = self._affiliated_group(user.target_id)
        for device in wanted:
            # Earlier versions left devices outside the user's hidden group.
            outside = group and group not in map(
                str, _as_list(device.policy.get("tags"))
            )
            if device.unique_key not in current or outside:
                await self._set_device_user(device, user)
        for key in current - wanted_keys:
            await self._set_device_user(self.require_target(key), None)
        await self._coordinator.async_request_refresh()

    # --- New Device Quarantine and Data Usage ----------------------------------------

    @property
    def quarantine(self) -> dict[str, Any]:
        """Return the New Device Quarantine setting."""
        rule = self._box_policy().get("newDeviceTag")
        rule = rule if isinstance(rule, Mapping) else {}
        group = str(rule.get("tag") or "") or None
        target = self.snapshot.find(TargetKind.GROUP, group) if group else None
        return {
            "group": group,
            "group_name": target.name if target else None,
        }

    async def async_set_quarantine_group(self, group_key: str) -> None:
        """Pick the group new devices are put in."""
        group = self.require_target(group_key)
        if group.kind is not TargetKind.GROUP:
            raise FirewallaControlError(f"{group.name} is not a group")
        rule = self._box_policy().get("newDeviceTag")
        rule = dict(rule) if isinstance(rule, Mapping) else {}
        rule["tag"] = group.target_id
        rule.setdefault("state", True)
        await self._client.async_set_target_policy(
            BOX_POLICY_TARGET, {"newDeviceTag": rule}
        )
        await self._coordinator.async_request_refresh()

    @property
    def data_plan(self) -> dict[str, Any]:
        """Return the monthly data plan and this cycle's use (bytes)."""
        payload = self._coordinator.last_init_payload or {}
        plan = payload.get("dataUsagePlan")
        plan = plan if isinstance(plan, Mapping) else {}
        usage = payload.get("monthlyDataUsage")
        usage = usage if isinstance(usage, Mapping) else {}
        used = None
        if "totalDownload" in usage or "totalUpload" in usage:
            used = int(
                (_as_float(usage.get("totalDownload")) or 0)
                + (_as_float(usage.get("totalUpload")) or 0)
            )
        total = _plan_value(plan, "total")
        day = _plan_value(plan, "date")
        return {
            "total": int(total) if total else None,
            "reset_day": int(day or 1) if plan else None,
            "used": used,
            "cycle_start": _as_float(usage.get("monthlyBeginTs")),
            "cycle_end": _as_float(usage.get("monthlyEndTs")),
        }

    async def async_cycle_usage(self) -> dict[str, Any]:
        """Return this data-plan cycle's Internet use per day (app's Days view)."""
        raw = await self._client.async_get_item("monthlyDataUsage")
        return build_cycle_usage(raw)

    async def async_reset_rule_hits(self, rule_id: str | None = None) -> None:
        """Reset the hit count of one rule, or of every rule (Reset Hit Count)."""
        value: dict[str, Any] = {}
        if rule_id:
            value["policyIDs"] = [self.require_rule(rule_id).rule_id]
        await self._client.async_run_command("policy:resetStats", value)
        await self._coordinator.async_request_refresh()

    def device_names(self) -> dict[str, str]:
        """Return device names by lower-case MAC, for activity lists."""
        return self._device_names()

    def wan_names(self) -> dict[str, str]:
        """Return WAN names by uuid."""
        return dict(self._wans())

    async def async_set_data_plan(
        self, *, total_gb: float | None = None, reset_day: int | None = None
    ) -> None:
        """Set the monthly data plan (size in GB, 1000-based like the app).

        The box keeps a plan per WAN in `wanConfs` that wins over the top-level
        one, for the app's display and for the usage alarms. A value set there
        is overwritten too, as the app's single Data Plan field does; keys the
        WAN does not set (it falls back to the top level) and others such as
        its alarm switch are left as they are.
        """
        payload = self._coordinator.last_init_payload or {}
        plan = payload.get("dataUsagePlan")
        plan = dict(plan) if isinstance(plan, Mapping) else {}
        total = _as_float(plan.get("total")) or _plan_value(plan, "total")
        day = _as_float(plan.get("date")) or _plan_value(plan, "date")
        if total_gb is not None:
            if total_gb <= 0:
                raise FirewallaControlError("The data plan must be above 0 GB")
            total = int(total_gb * 1000**3)
        if reset_day is not None:
            if not 1 <= reset_day <= 31:
                raise FirewallaControlError("The reset day is 1 to 31")
            day = reset_day
        if not total:
            raise FirewallaControlError("Give the data plan size in GB")
        wan_confs = plan.get("wanConfs")
        wan_confs = wan_confs if isinstance(wan_confs, Mapping) else {}
        new_confs: dict[str, Any] = {}
        for wan, conf in wan_confs.items():
            if not isinstance(conf, Mapping):
                new_confs[wan] = conf
                continue
            conf = dict(conf)
            if total_gb is not None and "total" in conf:
                conf["total"] = int(total)
            if reset_day is not None and "date" in conf:
                conf["date"] = day
            new_confs[wan] = conf
        await self._client.async_set_item(
            "dataPlan",
            {"total": int(total), "date": int(day or 1), "wanConfs": new_confs},
        )
        if "data_plan" in self.snapshot.features and not self.snapshot.features.get(
            "data_plan"
        ):
            await self._client.async_set_feature("data_plan", True)
        await self._coordinator.async_request_refresh()
