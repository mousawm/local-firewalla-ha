"""Carry out what the app's tiles, sheets and toggles do.

One manager per config entry. It reads state through `build_control_snapshot`
on the coordinator's latest init payload and writes through the API client:

- a block tile or app block creates a block rule for the target, timed with
  `expire` when the user picked "Block For ..." or "Block Until ...";
- turning a block off deletes the target's own rules for that tile;
- a toggle writes one policy key with `set policy`;
- Emergency Access and "pause all rules" write `acl` with an `aclTimer` that
  the box uses to switch protection back on by itself.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError

from ..const import LOGGER
from .catalog import (
    APP_RULE_TARGET_PREFIX,
    BLOCK_TILES_BY_KEY,
    DEFAULT_TIMER_PRESET,
    POLICY_TOGGLES_BY_KEY,
    TIMER_PRESETS_BY_KEY,
    TargetKind,
)
from .model import (
    BlockState,
    ControlSnapshot,
    ControlTarget,
    build_control_snapshot,
    build_toggle_value,
)

if TYPE_CHECKING:
    from ..api import FirewallaApiClient
    from ..coordinator import FirewallaDataUpdateCoordinator


class FirewallaControlError(HomeAssistantError):
    """A control could not be applied."""


class FirewallaControlManager:
    """App-style controls for one Firewalla box."""

    def __init__(
        self,
        coordinator: FirewallaDataUpdateCoordinator,
        client: FirewallaApiClient,
    ) -> None:
        """Initialize the manager."""
        self._coordinator = coordinator
        self._client = client
        self._cached_payload: object = None
        self._snapshot = ControlSnapshot()
        # Per-target timer choice for the next block ("Always", "1 hour" ...).
        self._timer_choice: dict[str, str] = {}
        self._listeners: list[Callable[[], None]] = []

    # --- reading -----------------------------------------------------------

    @property
    def snapshot(self) -> ControlSnapshot:
        """Return the control state for the latest init payload."""
        payload = self._coordinator.last_init_payload
        if payload is not self._cached_payload:
            self._snapshot = build_control_snapshot(payload)
            self._cached_payload = payload
        return self._snapshot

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

    async def async_block(
        self,
        unique_key: str,
        block_key: str,
        *,
        minutes: int | None = None,
        until: float | None = None,
        use_timer_choice: bool = True,
    ) -> None:
        """Turn one tile or app block on, for a while or always."""
        target = self.require_target(unique_key)
        duration = self._minutes_for(target, minutes, until, use_timer_choice)
        state = self._block_state(target, block_key)
        # Replace the target's own rules so a new timer wins over an old one.
        for rule_id in [*state.rule_ids, *state.paused_rule_ids]:
            await self._client.async_delete_rule(rule_id)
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
                f"{target.name} is blocked by one of its groups; "
                "turn the block off on the group"
            )
        for rule_id in rule_ids:
            await self._client.async_delete_rule(rule_id)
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
        value: dict[str, Any] = {
            toggle.policy_key: build_toggle_value(target.policy, toggle, turn_on)
        }
        if toggle.policy_key == "acl":
            acl_off = value["acl"] is False
            if acl_off and minutes:
                value["aclTimer"] = {
                    "state": True,
                    "time": int(time.time() + minutes * 60),
                }
            else:
                value["aclTimer"] = {}
        await self._client.async_set_target_policy(target.policy_target, value)
        await self._coordinator.async_request_refresh()

    async def async_set_policy(
        self, unique_key: str, policy_value: dict[str, Any]
    ) -> None:
        """Write raw policy keys (for anything the catalog does not name)."""
        target = self.require_target(unique_key)
        await self._client.async_set_target_policy(target.policy_target, policy_value)
        await self._coordinator.async_request_refresh()
