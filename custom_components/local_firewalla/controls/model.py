"""Read the app-style control state out of one raw init payload.

The box sends everything the app shows in its `init` reply: hosts with their
policy, tags (groups and users) with theirs, network profiles, the box policy,
and every policy rule. This module turns that into one `ControlTarget` per page
of the app, with the state of each block tile, app block and toggle.

Nothing here talks to the box; it is a pure function of the payload, so the
entities, services and panel all agree on what is on.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .catalog import (
    APP_RULE_TARGET_PREFIX,
    BLOCK_TILES,
    DEFAULT_APPS,
    POLICY_TOGGLES,
    BlockTile,
    PolicyShape,
    PolicyToggle,
    TargetKind,
)

BOX_TARGET_ID = "box"
BOX_POLICY_TARGET = "0.0.0.0"


@dataclass(slots=True)
class BlockState:
    """The state of one tile or app block on one target."""

    blocked: bool = False
    # Epoch seconds when a timed block ends; None for "always".
    ends_at: float | None = None
    # True when the block comes from a wider scope (e.g. the device's group).
    inherited: bool = False
    rule_ids: list[str] = field(default_factory=list)
    # Direct rules that exist but are disabled or expired.
    paused_rule_ids: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        """Return the app's caption under the tile."""
        if not self.blocked:
            return "Block Off"
        if self.ends_at is not None:
            return "Timed Block"
        return "Group On" if self.inherited else "Block On"

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view."""
        return {
            "blocked": self.blocked,
            "ends_at": self.ends_at,
            "inherited": self.inherited,
            "rule_ids": list(self.rule_ids),
            "label": self.label,
        }


@dataclass(slots=True)
class ControlTarget:
    """One device, group, user, network or the box, as the app shows it."""

    kind: TargetKind
    target_id: str
    name: str
    # Where `set policy` writes: a MAC, `tag:<uid>`, `network:<uuid>` or 0.0.0.0.
    policy_target: str
    policy: dict[str, Any] = field(default_factory=dict)
    # How rules name this target: scope MACs or tag refs.
    rule_scope: list[str] = field(default_factory=list)
    rule_tags: list[str] = field(default_factory=list)
    # Wider targets whose rules also apply (a device's groups and users).
    parent_tags: list[str] = field(default_factory=list)
    tiles: dict[str, BlockState] = field(default_factory=dict)
    apps: dict[str, BlockState] = field(default_factory=dict)
    toggles: dict[str, bool] = field(default_factory=dict)
    # Device-only details shown on the app's device page.
    ip: str | None = None
    mac: str | None = None
    online: bool | None = None
    last_active: float | None = None
    device_type: str | None = None
    group_names: list[str] = field(default_factory=list)
    member_count: int | None = None
    emergency_until: float | None = None

    @property
    def unique_key(self) -> str:
        """Return a stable id for entity unique ids and the panel."""
        return f"{self.kind.value}_{self.target_id}".lower().replace(":", "")

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view for the panel."""
        return {
            "kind": self.kind.value,
            "target_id": self.target_id,
            "key": self.unique_key,
            "name": self.name,
            "policy_target": self.policy_target,
            "tiles": {key: state.as_dict() for key, state in self.tiles.items()},
            "apps": {key: state.as_dict() for key, state in self.apps.items()},
            "toggles": dict(self.toggles),
            "ip": self.ip,
            "mac": self.mac,
            "online": self.online,
            "last_active_at": self.last_active,
            "device_type": self.device_type,
            "groups": list(self.group_names),
            "member_count": self.member_count,
            "emergency_until": self.emergency_until,
        }


@dataclass(slots=True)
class ControlSnapshot:
    """Every control target the box reported, keyed by `unique_key`."""

    targets: dict[str, ControlTarget] = field(default_factory=dict)
    apps: dict[str, str] = field(default_factory=dict)
    rule_count: int = 0

    def by_kind(self, kind: TargetKind) -> list[ControlTarget]:
        """Return targets of one kind sorted by name."""
        return sorted(
            (t for t in self.targets.values() if t.kind is kind),
            key=lambda t: t.name.lower(),
        )

    def find(self, kind: TargetKind | str, target_id: str) -> ControlTarget | None:
        """Return one target by kind and id."""
        kind = TargetKind(kind)
        for target in self.targets.values():
            if target.kind is kind and target.target_id.lower() == target_id.lower():
                return target
        return None


# --- raw helpers -----------------------------------------------------------


def _as_list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, Iterable):
        return [str(item) for item in value if item not in (None, "")]
    return []


def _as_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "on", "yes")
    return False


def read_toggle(policy: Mapping[str, Any], toggle: PolicyToggle) -> bool:
    """Return whether a toggle is on in one policy dict."""
    if toggle.policy_key not in policy:
        raw_on = (not toggle.default) if toggle.inverted else toggle.default
    else:
        value = policy[toggle.policy_key]
        if toggle.shape is PolicyShape.STATE:
            raw_on = (
                _truthy(value.get("state"))
                if isinstance(value, Mapping)
                else _truthy(value)
            )
        elif toggle.shape is PolicyShape.FIELD:
            raw_on = (
                _truthy(value.get(toggle.field or ""))
                if isinstance(value, Mapping)
                else False
            )
        else:
            raw_on = _truthy(value)
    return (not raw_on) if toggle.inverted else raw_on


def build_toggle_value(
    policy: Mapping[str, Any], toggle: PolicyToggle, turn_on: bool
) -> Any:
    """Return the policy value that turns a toggle on or off.

    The current value's shape is kept, so whatever else the box stored next to
    the flag (a DoH server list, a Safe Search platform list) survives.
    """
    raw_on = (not turn_on) if toggle.inverted else turn_on
    current = policy.get(toggle.policy_key)
    if toggle.shape is PolicyShape.STATE:
        value = dict(current) if isinstance(current, Mapping) else {}
        value["state"] = raw_on
        return value
    if toggle.shape is PolicyShape.FIELD:
        value = dict(current) if isinstance(current, Mapping) else {}
        value[toggle.field or ""] = raw_on
        return value
    return raw_on


def _rule_end(rule: Mapping[str, Any]) -> float | None:
    """Return when a timed rule ends, or None for a permanent one."""
    expire = _as_float(rule.get("expire"))
    if expire is None:
        return None
    start = (
        _as_float(rule.get("activatedTime"))
        or _as_float(rule.get("timestamp"))
        or _as_float(rule.get("updatedTime"))
    )
    if start is None:
        return None
    # Some boxes send milliseconds.
    if start > 1e12:
        start /= 1000
    return start + expire


def _rule_is_active(rule: Mapping[str, Any], now: float) -> bool:
    if str(rule.get("action", "block")) != "block":
        return False
    if _truthy(rule.get("disabled")):
        return False
    end = _rule_end(rule)
    return not (end is not None and end <= now)


def _rule_is_scheduled(rule: Mapping[str, Any]) -> bool:
    """Rules with an active-time schedule are not tiles: they are rules."""
    return bool(rule.get("cronTime")) or bool(rule.get("duration"))


@dataclass(slots=True)
class _RuleView:
    rule_id: str
    kind: str  # tile key or "app:<id>"
    scope: list[str]
    tags: list[str]
    target: str
    ends_at: float | None
    active: bool


def _classify_rule(rule: Mapping[str, Any], now: float) -> _RuleView | None:
    rule_id = str(rule.get("pid") or "")
    if not rule_id or _rule_is_scheduled(rule):
        return None
    purpose = str(rule.get("purpose") or "")
    if purpose in ("dap", "family", "bypass_prevention"):
        return None
    rule_type = str(rule.get("type") or "")
    target = str(rule.get("target") or "")
    scope = [s.lower() for s in _as_list(rule.get("scope"))]
    tags = _as_list(rule.get("tag"))
    key: str | None = None
    if rule_type == "mac":
        key = "internet"
    elif rule_type == "category":
        if target.startswith(APP_RULE_TARGET_PREFIX):
            key = "app:" + (
                str(rule.get("app_name") or "") or target[len(APP_RULE_TARGET_PREFIX) :]
            )
        else:
            for tile in BLOCK_TILES:
                if tile.rule_type == "category" and tile.rule_target == target:
                    key = tile.key
                    break
    if key is None:
        return None
    return _RuleView(
        rule_id=rule_id,
        kind=key,
        scope=scope,
        tags=tags,
        target=target.lower(),
        ends_at=_rule_end(rule),
        active=_rule_is_active(rule, now),
    )


def _rule_applies(view: _RuleView, target: ControlTarget) -> tuple[bool, bool]:
    """Return (applies, inherited) for one rule on one target."""
    if target.kind is TargetKind.BOX:
        if view.kind == "internet":
            return (False, False)
        return (not view.scope and not view.tags, False)
    if target.kind is TargetKind.DEVICE:
        mac = (target.mac or "").lower()
        if view.kind == "internet" and view.target == mac and not view.tags:
            return (True, False)
        if mac and mac in view.scope:
            return (True, False)
        if any(tag in target.parent_tags for tag in view.tags):
            return (True, True)
        return (False, False)
    if any(tag in target.rule_tags for tag in view.tags):
        return (True, False)
    return (False, False)


def _merge(state: BlockState, view: _RuleView, inherited: bool) -> None:
    if not view.active:
        if not inherited:
            state.paused_rule_ids.append(view.rule_id)
        return
    if not inherited:
        state.rule_ids.append(view.rule_id)
    if inherited and state.blocked and not state.inherited:
        return
    if not state.blocked or (state.inherited and not inherited):
        state.blocked = True
        state.inherited = inherited
        state.ends_at = view.ends_at
        return
    # Two rules: the block lasts as long as the longest one.
    if state.ends_at is not None and (
        view.ends_at is None or view.ends_at > state.ends_at
    ):
        state.ends_at = view.ends_at


def _collect_apps(payload: Mapping[str, Any], rules: list[_RuleView]) -> dict[str, str]:
    apps = dict(DEFAULT_APPS)
    app_confs = payload.get("appConfs")
    if isinstance(app_confs, Mapping):
        for app_id in app_confs:
            apps.setdefault(str(app_id), str(app_id).replace("_", " ").title())
    for view in rules:
        if view.kind.startswith("app:"):
            app_id = view.kind[4:]
            apps.setdefault(app_id, app_id.replace("_", " ").title())
    return dict(sorted(apps.items(), key=lambda item: item[1].lower()))


def _tags_section(payload: Mapping[str, Any], key: str) -> dict[str, Mapping[str, Any]]:
    section = payload.get(key)
    if isinstance(section, Mapping):
        return {
            str(uid): tag for uid, tag in section.items() if isinstance(tag, Mapping)
        }
    if isinstance(section, list):
        return {
            str(tag.get("uid")): tag
            for tag in section
            if isinstance(tag, Mapping) and tag.get("uid") is not None
        }
    return {}


def _host_name(host: Mapping[str, Any]) -> str:
    for key in ("name", "bname", "localDomain", "dhcpName", "bonjourName", "ip", "mac"):
        value = host.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "Unknown device"


def _host_tags(policy: Mapping[str, Any]) -> list[str]:
    refs: list[str] = []
    for key in ("tags", "userTags"):
        for uid in _as_list(policy.get(key)):
            refs.append(f"tag:{uid}")
    return refs


def build_control_snapshot(
    payload: Mapping[str, Any] | None,
    *,
    now: float | None = None,
    online_window: float = 600,
) -> ControlSnapshot:
    """Build every control target from one raw init payload."""
    snapshot = ControlSnapshot()
    if not payload:
        return snapshot
    now = time.time() if now is None else now

    raw_rules = payload.get("policyRules")
    rules = [
        view
        for rule in (raw_rules if isinstance(raw_rules, list) else [])
        if isinstance(rule, Mapping) and (view := _classify_rule(rule, now))
    ]
    snapshot.rule_count = len(raw_rules) if isinstance(raw_rules, list) else 0
    snapshot.apps = _collect_apps(payload, rules)

    targets: list[ControlTarget] = []

    box_policy = payload.get("policy")
    targets.append(
        ControlTarget(
            kind=TargetKind.BOX,
            target_id=BOX_TARGET_ID,
            name=str(payload.get("groupName") or payload.get("boxName") or "Firewalla"),
            policy_target=BOX_POLICY_TARGET,
            policy=dict(box_policy) if isinstance(box_policy, Mapping) else {},
        )
    )

    groups = _tags_section(payload, "tags")
    users = _tags_section(payload, "userTags")
    networks = payload.get("networkProfiles")

    # A user's rules are written against the user's backing group tag.
    user_backing: dict[str, str] = {}
    for uid, tag in users.items():
        backing = tag.get("affiliatedTag") or uid
        user_backing[uid] = str(backing)
    backing_ids = set(user_backing.values())

    group_names: dict[str, str] = {}
    for uid, tag in groups.items():
        name = str(tag.get("name") or f"Group {uid}")
        group_names[f"tag:{uid}"] = name
        if uid in backing_ids:
            continue  # shown as the user, not as a group
        policy = tag.get("policy")
        targets.append(
            ControlTarget(
                kind=TargetKind.GROUP,
                target_id=uid,
                name=name,
                policy_target=f"tag:{uid}",
                policy=dict(policy) if isinstance(policy, Mapping) else {},
                rule_tags=[f"tag:{uid}"],
            )
        )

    for uid, tag in users.items():
        name = str(tag.get("name") or f"User {uid}")
        group_names[f"tag:{uid}"] = name
        policy = tag.get("policy")
        backing = user_backing[uid]
        targets.append(
            ControlTarget(
                kind=TargetKind.USER,
                target_id=uid,
                name=name,
                policy_target=f"tag:{uid}",
                policy=dict(policy) if isinstance(policy, Mapping) else {},
                # The backing tag first: that is what the app writes rules on.
                rule_tags=[f"tag:{backing}"]
                + ([f"tag:{uid}"] if backing != uid else []),
            )
        )

    if isinstance(networks, Mapping):
        for uuid, profile in networks.items():
            if not isinstance(profile, Mapping):
                continue
            name = str(profile.get("name") or profile.get("intf") or uuid)
            policy = profile.get("policy")
            targets.append(
                ControlTarget(
                    kind=TargetKind.NETWORK,
                    target_id=str(uuid),
                    name=name,
                    policy_target=f"network:{uuid}",
                    policy=dict(policy) if isinstance(policy, Mapping) else {},
                    rule_tags=[f"intf:{uuid}"],
                )
            )

    hosts = payload.get("hosts")
    member_counts: dict[str, int] = {}
    for host in hosts if isinstance(hosts, list) else []:
        if not isinstance(host, Mapping):
            continue
        mac = str(host.get("mac") or "").upper()
        if not mac or ":" not in mac:
            continue
        policy = host.get("policy")
        policy = dict(policy) if isinstance(policy, Mapping) else {}
        parent_tags = _host_tags(policy)
        # A device in a user also gets the user's backing-tag rules.
        for uid in _as_list(policy.get("userTags")):
            if uid in user_backing:
                parent_tags.append(f"tag:{user_backing[uid]}")
        intf = host.get("intf")
        if isinstance(intf, str) and intf:
            parent_tags.append(f"intf:{intf}")
        for ref in parent_tags:
            member_counts[ref] = member_counts.get(ref, 0) + 1
        last_active = _as_float(
            host.get("lastActiveTimestamp") or host.get("lastActive")
        )
        detect = host.get("detect")
        device_type = None
        if isinstance(detect, Mapping):
            device_type = (
                detect.get("type") if isinstance(detect.get("type"), str) else None
            )
        acl_timer = policy.get("aclTimer")
        emergency_until = (
            _as_float(acl_timer.get("time")) if isinstance(acl_timer, Mapping) else None
        )
        targets.append(
            ControlTarget(
                kind=TargetKind.DEVICE,
                target_id=mac,
                name=_host_name(host),
                policy_target=mac,
                policy=policy,
                rule_scope=[mac],
                parent_tags=sorted(set(parent_tags)),
                ip=str(host.get("ip")) if host.get("ip") else None,
                mac=mac,
                last_active=last_active,
                online=(last_active is not None and now - last_active <= online_window),
                device_type=device_type,
                group_names=[
                    group_names[ref] for ref in _host_tags(policy) if ref in group_names
                ],
                emergency_until=emergency_until,
            )
        )

    for target in targets:
        for ref in target.rule_tags:
            if ref in member_counts:
                target.member_count = (target.member_count or 0) + member_counts[ref]
        _fill_states(target, rules, snapshot.apps)
        snapshot.targets[target.unique_key] = target
    return snapshot


def _fill_states(
    target: ControlTarget, rules: list[_RuleView], apps: Mapping[str, str]
) -> None:
    target.tiles = {tile.key: BlockState() for tile in _tiles_for(target)}
    target.apps = {app_id: BlockState() for app_id in apps}
    for view in rules:
        applies, inherited = _rule_applies(view, target)
        if not applies:
            continue
        if view.kind.startswith("app:"):
            state = target.apps.setdefault(view.kind[4:], BlockState())
        elif view.kind in target.tiles:
            state = target.tiles[view.kind]
        else:
            continue
        _merge(state, view, inherited)
    target.toggles = {
        toggle.key: read_toggle(target.policy, toggle)
        for toggle in POLICY_TOGGLES
        if target.kind in toggle.kinds
    }


def _tiles_for(target: ControlTarget) -> list[BlockTile]:
    if target.kind is TargetKind.BOX:
        return [tile for tile in BLOCK_TILES if tile.key != "internet"]
    return list(BLOCK_TILES)
