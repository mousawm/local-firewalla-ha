"""Read the app-style control state out of one raw init payload.

The box sends everything the app shows in its `init` reply: hosts with their
policy, tags (groups and users) with theirs, network profiles, the box policy,
and every policy rule. This module turns that into one `ControlTarget` per page
of the app, with the state of each block tile, app block and toggle.

Nothing here talks to the box; it is a pure function of the payload, so the
entities, services and panel all agree on what is on.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final

from .catalog import (
    APP_RULE_TARGET_PREFIX,
    BLOCK_TILES,
    DEFAULT_APPS,
    POLICY_TOGGLES,
    TIME_LIMIT_ACTION,
    TIME_LIMIT_INTERNET,
    TIME_LIMIT_KINDS,
    BlockTile,
    PolicyShape,
    PolicyToggle,
    TargetKind,
)

BOX_TARGET_ID = "box"
BOX_POLICY_TARGET = "0.0.0.0"


# Where a block or limit is set. A device's groups and users are both "group",
# like the app's "Group On".
SOURCE_OWN: Final = "own"
SOURCE_GROUP: Final = "group"
SOURCE_USER: Final = "user"
SOURCE_NETWORK: Final = "network"


@dataclass(slots=True)
class BlockState:
    """The state of one tile or app block on one target."""

    blocked: bool = False
    # Epoch seconds when a timed block ends; None for "always".
    ends_at: float | None = None
    # Where the block comes from: "own", or the wider scope it is set on
    # ("group", "user" or "network").
    source: str = SOURCE_OWN
    # An own or wider block has active hours; it does not count as blocked.
    scheduled: bool = False
    rule_ids: list[str] = field(default_factory=list)
    # Direct rules that exist but are disabled or expired.
    paused_rule_ids: list[str] = field(default_factory=list)

    @property
    def inherited(self) -> bool:
        """Return whether the block comes from a wider scope."""
        return self.source != SOURCE_OWN

    @property
    def label(self) -> str:
        """Return the app's caption under the tile."""
        if not self.blocked:
            return "Scheduled" if self.scheduled else "Block Off"
        if self.ends_at is not None:
            return "Timed Block"
        return f"{self.source.title()} On" if self.inherited else "Block On"

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly view."""
        return {
            "blocked": self.blocked,
            "ends_at": self.ends_at,
            "inherited": self.inherited,
            "source": self.source,
            "scheduled": self.scheduled,
            "rule_ids": list(self.rule_ids),
            "label": self.label,
        }


@dataclass(slots=True)
class TimeLimitState:
    """One daily time limit (Internet or an app) on one target."""

    rule_id: str
    # Minutes allowed per day.
    quota: int
    # Minutes used so far today, as the box last counted them.
    used: int = 0
    # Extra minutes granted for today, and until when they count.
    extra: int = 0
    extra_until: float | None = None
    paused: bool = False
    # Where the limit is set, like `BlockState.source`.
    source: str = SOURCE_OWN
    period: str = ""

    @property
    def inherited(self) -> bool:
        """Return whether the limit comes from a wider scope."""
        return self.source != SOURCE_OWN

    def extra_active(self, now: float) -> int:
        """Return the extra minutes that still count now."""
        if self.extra and self.extra_until is not None and now < self.extra_until:
            return self.extra
        return 0

    def allowed(self, now: float) -> int:
        """Return today's allowance: the quota plus any extra time."""
        return self.quota + self.extra_active(now)

    def remaining(self, now: float) -> int:
        """Return the minutes left today."""
        return max(0, self.allowed(now) - self.used)

    def reached(self, now: float) -> bool:
        """Return whether the limit is used up and blocking now."""
        return not self.paused and self.used >= self.allowed(now)

    def as_dict(self, now: float) -> dict[str, Any]:
        """Return a JSON-friendly view."""
        return {
            "rule_id": self.rule_id,
            "quota": self.quota,
            "used": self.used,
            "extra": self.extra_active(now),
            "extra_until": self.extra_until if self.extra_active(now) else None,
            "remaining": self.remaining(now),
            "reached": self.reached(now),
            "paused": self.paused,
            "inherited": self.inherited,
            "source": self.source,
        }


@dataclass(slots=True)
class ControlTarget:
    """One device, group, user, network or the box, as the app shows it."""

    kind: TargetKind
    target_id: str
    name: str
    # Where `set policy` writes: a MAC, `tag:<uid>`, `network:<uuid>` or 0.0.0.0.
    # For a user the uid is its affiliated group's.
    policy_target: str
    policy: dict[str, Any] = field(default_factory=dict)
    # A user's settings on its own id, where earlier versions wrote them.
    misplaced_policy: dict[str, Any] = field(default_factory=dict)
    # How rules name this target: scope MACs or tag refs.
    rule_scope: list[str] = field(default_factory=list)
    rule_tags: list[str] = field(default_factory=list)
    # Wider targets whose rules also apply: a device's groups, users and
    # network, or the user a group belongs to.
    parent_tags: list[str] = field(default_factory=list)
    tiles: dict[str, BlockState] = field(default_factory=dict)
    apps: dict[str, BlockState] = field(default_factory=dict)
    toggles: dict[str, bool] = field(default_factory=dict)
    # Where each toggle's state comes from: "own", "group", "network", "box",
    # "default", or "feature" (the box's main switch for the feature; off
    # means off everywhere). Only inheriting toggles vary.
    toggle_sources: dict[str, str] = field(default_factory=dict)
    # Box only: inheriting toggles applied to all devices by the box policy
    # (the app's "Apply To: All Devices").
    all_devices: dict[str, bool] = field(default_factory=dict)
    # Box only: how many devices each inheriting toggle is on for, counting
    # only devices the box has not marked stale, as the app's "Apply To" does.
    applied_devices: dict[str, int] = field(default_factory=dict)
    # Daily time limits keyed by "internet" or an app id.
    time_limits: dict[str, TimeLimitState] = field(default_factory=dict)
    # Device-only details shown on the app's device page.
    ip: str | None = None
    mac: str | None = None
    online: bool | None = None
    last_active: float | None = None
    device_type: str | None = None
    group_names: list[str] = field(default_factory=list)
    # The device's network profile uuid.
    network_id: str | None = None
    member_count: int | None = None
    emergency_until: float | None = None
    # Device only: the box's flag for a device it has not seen for a long time.
    stale: bool = False

    @property
    def unique_key(self) -> str:
        """Return a stable id for entity unique ids and the panel."""
        return f"{self.kind.value}_{self.target_id}".lower().replace(":", "")

    def as_dict(self, now: float | None = None) -> dict[str, Any]:
        """Return a JSON-friendly view for the panel."""
        now = time.time() if now is None else now
        return {
            "kind": self.kind.value,
            "target_id": self.target_id,
            "key": self.unique_key,
            "name": self.name,
            "policy_target": self.policy_target,
            "tiles": {key: state.as_dict() for key, state in self.tiles.items()},
            "apps": {key: state.as_dict() for key, state in self.apps.items()},
            "toggles": dict(self.toggles),
            "toggle_sources": dict(self.toggle_sources),
            "all_devices": dict(self.all_devices),
            "applied_devices": dict(self.applied_devices),
            "time_limits": (
                {key: limit.as_dict(now) for key, limit in self.time_limits.items()}
                if self.kind in TIME_LIMIT_KINDS
                else None
            ),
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
    # The box's feature switches (`runtimeFeatures`), e.g. {"adblock": True}.
    features: dict[str, bool] = field(default_factory=dict)
    # Toggles the app applies with its own block rules on this box (Content
    # Filtering in Native mode, Bypass Prevention), not with a policy setting.
    rule_toggles: set[str] = field(default_factory=set)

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


def read_own_setting(policy: Mapping[str, Any], toggle: PolicyToggle) -> bool | None:
    """Return an inheriting toggle's own setting below the box.

    True is on, False is explicitly off (`null` on the box), None is "no
    setting of its own" (`false` or nothing), which follows the wider scope.
    """
    if toggle.policy_key not in policy:
        return None
    value = policy[toggle.policy_key]
    if toggle.shape is PolicyShape.STATE:
        if not isinstance(value, Mapping) or "state" not in value:
            return None
        value = value["state"]
    if value is None:
        return False
    return True if _truthy(value) else None


def build_toggle_value(
    policy: Mapping[str, Any],
    toggle: PolicyToggle,
    turn_on: bool,
    *,
    below_box: bool = False,
) -> Any:
    """Return the policy value that turns a toggle on or off.

    The current value's shape is kept, so whatever else the box stored next to
    the flag (a DoH server list, a Safe Search platform list) survives. Below
    the box an inheriting toggle is turned off with `null` ("explicitly off"):
    `false` would only mean "inherit", and a group or the box could keep it on.
    """
    raw_on: bool | None = (not turn_on) if toggle.inverted else turn_on
    if toggle.inherits and below_box and not raw_on:
        raw_on = None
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


def _rule_action(rule: Mapping[str, Any]) -> str:
    return str(rule.get("action") or "block")


def _time_usage(rule: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Return a rule's `appTimeUsage`, which the box may send as a JSON string."""
    usage = rule.get("appTimeUsage")
    if isinstance(usage, str) and usage.strip():
        try:
            usage = json.loads(usage)
        except ValueError:
            return None
    return usage if isinstance(usage, Mapping) and usage else None


def _time_limit_key(usage: Mapping[str, Any]) -> str | None:
    apps = _as_list(usage.get("apps"))
    if not apps:
        apps = _as_list(usage.get("app") or usage.get("category"))
    if not apps:
        return None
    return "+".join(apps)


def _as_int(value: Any) -> int:
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0


def _rule_is_active(rule: Mapping[str, Any], now: float) -> bool:
    if _truthy(rule.get("disabled")):
        return False
    end = _rule_end(rule)
    return not (end is not None and end <= now)


def _rule_is_scheduled(rule: Mapping[str, Any]) -> bool:
    """Return whether a rule has active hours."""
    return bool(rule.get("cronTime") or rule.get("duration"))


def rule_waits_for_start(rule: Mapping[str, Any], now: float) -> bool:
    """Return whether a one-time rule is held disabled until it starts."""
    return bool(rule.get("expireTs")) and (_as_float(rule.get("idleTs")) or 0) > now


@dataclass(slots=True)
class _RuleView:
    rule_id: str
    kind: str  # tile key or "app:<id>"
    scope: list[str]
    tags: list[str]
    target: str
    ends_at: float | None
    active: bool
    limit: TimeLimitState | None = None
    # The rule has active hours: always on is not what it does.
    scheduled: bool = False
    # The rule names VPN clients, which are not targets here.
    vpn_clients: bool = False


def _classify_rule(rule: Mapping[str, Any], now: float) -> _RuleView | None:
    rule_id = str(rule.get("pid") or "")
    if not rule_id:
        return None
    purpose = str(rule.get("purpose") or "")
    if purpose in ("dap", "family", "bypass_prevention"):
        return None
    rule_type = str(rule.get("type") or "")
    target = str(rule.get("target") or "")
    scope = [s.lower() for s in _as_list(rule.get("scope"))]
    tags = _as_list(rule.get("tag"))
    action = _rule_action(rule)
    usage = _time_usage(rule)
    # A time limit may also carry active hours (`cronTime`); it is still a
    # limit, and edits here only touch its quota, so the schedule is kept.
    if action == TIME_LIMIT_ACTION or usage is not None:
        return _classify_time_limit(rule, rule_id, usage, scope, tags, target)
    # Only plain blocks are tiles. Allow, slow-down ("qos"/"disturb") and other
    # actions are rules the app shows elsewhere; never touch them from a tile.
    if action != "block":
        return None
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
    waiting = rule_waits_for_start(rule, now)
    return _RuleView(
        rule_id=rule_id,
        kind=key,
        scope=scope,
        tags=tags,
        target=target.lower(),
        ends_at=_rule_end(rule),
        active=_rule_is_active(rule, now) or waiting,
        scheduled=waiting or _rule_is_scheduled(rule),
        vpn_clients=bool(_as_list(rule.get("guids"))),
    )


def _classify_time_limit(
    rule: Mapping[str, Any],
    rule_id: str,
    usage: Mapping[str, Any] | None,
    scope: list[str],
    tags: list[str],
    target: str,
) -> _RuleView | None:
    """Read one time-limit rule (an `app_block` rule with a quota)."""
    if usage is None:
        return None
    key = _time_limit_key(usage)
    if key is None:
        return None
    return _RuleView(
        rule_id=rule_id,
        kind=f"limit:{key}",
        scope=scope,
        tags=tags,
        target=target.lower(),
        ends_at=None,
        active=not _truthy(rule.get("disabled")),
        limit=TimeLimitState(
            rule_id=rule_id,
            quota=_as_int(usage.get("quota")),
            used=_as_int(rule.get("appTimeUsed")),
            extra=_as_int(usage.get("extraQuota")),
            extra_until=_as_float(usage.get("extraQuotaUntilTs")),
            paused=_truthy(rule.get("disabled")),
            period=str(usage.get("period") or ""),
        ),
    )


def _is_internet(view: _RuleView) -> bool:
    return view.kind in ("internet", f"limit:{TIME_LIMIT_INTERNET}")


def _rule_source(view: _RuleView, target: ControlTarget) -> str | None:
    """Return where one rule on a target comes from, None if it is not on it."""
    if target.kind is TargetKind.BOX:
        if _is_internet(view) or view.limit is not None:
            return None
        everyone = not (view.scope or view.tags or view.vpn_clients)
        return SOURCE_OWN if everyone else None
    if target.kind is TargetKind.DEVICE:
        mac = (target.mac or "").lower()
        if _is_internet(view) and view.target == mac and not view.tags:
            return SOURCE_OWN
        if mac and mac in view.scope:
            return SOURCE_OWN
    elif any(tag in target.rule_tags for tag in view.tags):
        return SOURCE_OWN
    covering = [tag for tag in view.tags if tag in target.parent_tags]
    if not covering:
        return None
    if target.kind is TargetKind.GROUP:
        return SOURCE_USER
    if all(tag.startswith("intf:") for tag in covering):
        return SOURCE_NETWORK
    return SOURCE_GROUP


def scope_without(
    rule: Mapping[str, Any], target: ControlTarget
) -> dict[str, list[str]] | None:
    """Return the changes that take a target off a rule.

    None when nothing else is on the rule, so it has to be deleted: the box
    applies a rule that names nobody to every device. Empty when the rule does
    not name the target.
    """
    scope, tags = _as_list(rule.get("scope")), _as_list(rule.get("tag"))
    mac = (target.mac or "").lower()
    other_scope = [item for item in scope if item.lower() != mac]
    other_tags = [tag for tag in tags if tag not in target.rule_tags]
    if not (other_scope or other_tags or _as_list(rule.get("guids"))):
        return None
    changes: dict[str, list[str]] = {}
    if other_scope != scope:
        changes["scope"] = other_scope
    if other_tags != tags:
        changes["tag"] = other_tags
    return changes


def _merge(state: BlockState, view: _RuleView, source: str) -> None:
    inherited = source != SOURCE_OWN
    if view.scheduled:
        # It blocks only in its active hours, and a tile never replaces it.
        state.scheduled = state.scheduled or view.active
        return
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
        state.source = source
        state.ends_at = view.ends_at
        return
    if state.source == SOURCE_NETWORK:
        state.source = source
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
        if view.kind.startswith("limit:") and view.kind != "limit:internet":
            for app_id in view.kind[6:].split("+"):
                apps.setdefault(app_id, app_id.replace("_", " ").title())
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


# How the box names each kind of tag in a policy (`tags: [...]`) and in a
# rule (`tag: ["userTag:3"]`): groups, users, device-type tags, Wi-Fi tags.
TAG_RULE_PREFIXES: dict[str, str] = {
    "tags": "tag:",
    "userTags": "userTag:",
    "deviceTags": "deviceTag:",
    "ssidTags": "ssidTag:",
}


def _host_tags(policy: Mapping[str, Any]) -> list[str]:
    """Return a policy's tag memberships as rule refs (`tag:5`, `userTag:7`)."""
    return [
        f"{prefix}{uid}"
        for key, prefix in TAG_RULE_PREFIXES.items()
        for uid in _as_list(policy.get(key))
    ]


# The app keeps two Controls features as its own block rules with
# `purpose: "family"`, one rule per category and per device, group or user in
# the feature's "Apply To": Content Filtering (in Native mode) and Bypass
# Prevention. Each feature owns these rule targets.
CONTENT_FILTER_CATEGORIES: Final = frozenset({"porn", "gamble", "violence", "drugs"})
BYPASS_PREVENTION_CATEGORIES: Final = frozenset({"vpn", "doh", "apple_privacy_relay"})


@dataclass(slots=True)
class _RuleFeature:
    """A feature the app applies with its own rules: whom it applies to."""

    toggle_key: str
    # The box switch, or None to keep the one already read (the feature flag).
    on: bool | None
    tags: set[str] = field(default_factory=set)
    macs: set[str] = field(default_factory=set)


def _rule_features(box_policy: Mapping[str, Any], raw_rules: Any) -> list[_RuleFeature]:
    """Read the features the app applies with rules, as this box has them.

    Content Filtering counts only in Native mode
    (`policy.app.family = {state, mode: "native", setting}`); otherwise it is
    the older DNS-based `family` policy. Bypass Prevention counts when the app
    has written `policy.app.bypass_prevention`.
    """
    app = box_policy.get("app")
    app = app if isinstance(app, Mapping) else {}
    features: list[tuple[_RuleFeature, frozenset[str]]] = []
    family = app.get("family")
    if isinstance(family, Mapping) and family.get("mode") == "native":
        features.append(
            (
                _RuleFeature("family_protect", family.get("state") is True),
                CONTENT_FILTER_CATEGORIES,
            )
        )
    if isinstance(app.get("bypass_prevention"), Mapping):
        features.append(
            (_RuleFeature("bypass_prevention", None), BYPASS_PREVENTION_CATEGORIES)
        )
    for rule in raw_rules if isinstance(raw_rules, list) else []:
        if (
            not isinstance(rule, Mapping)
            or rule.get("purpose") != "family"
            or _truthy(rule.get("disabled"))
        ):
            continue
        category = str(rule.get("target") or "")
        for feature, categories in features:
            if category in categories:
                feature.tags.update(_as_list(rule.get("tag")))
                feature.macs.update(s.upper() for s in _as_list(rule.get("scope")))
    return [feature for feature, _ in features]


def _apply_rule_feature(target: ControlTarget, feature: _RuleFeature) -> None:
    """Set a toggle from the app's rules for it."""
    key = feature.toggle_key
    if key not in target.toggles:
        return
    if target.kind is TargetKind.BOX:
        if feature.on is not None:
            target.toggles[key] = feature.on
            target.toggle_sources[key] = "feature"
        return
    # The feature itself is off: off everywhere, as in the app. Content
    # Filtering's own switch decides; Bypass Prevention's is the feature flag.
    feature_off = (
        feature.on is False
        if feature.on is not None
        else target.toggle_sources.get(key) == "feature"
    )
    if feature_off:
        target.toggles[key] = False
        target.toggle_sources[key] = "feature"
        return
    if target.kind is TargetKind.DEVICE:
        covering = feature.tags & set(target.parent_tags)
        if (target.mac or "") in feature.macs:
            on, source = True, "own"
        elif any(not ref.startswith("intf:") for ref in covering):
            on, source = True, "group"
        elif covering:
            on, source = True, "network"
        else:
            on, source = False, "own"
    else:
        on, source = bool(feature.tags & set(target.rule_tags)), "own"
    target.toggles[key] = on
    target.toggle_sources[key] = source


# The interface the app creates for each VPN server.
_VPN_SERVER_INTERFACES: Final = {"wireguard": "wg0", "amneziawg": "awg0"}
# Marks on interfaces the box or an MSP runs for itself: the links to
# Firewalla access points and VPN meshes.
_MANAGED_INTERFACE_KEYS: Final = ("assetsController", "fwapc", "mspId", "autonomous")


def find_vpn_server(network_config: Any, category: str) -> dict[str, Any] | None:
    """Return the WireGuard or AmneziaWG server's entry in a network config.

    Both live in `networkConfig.interface.<category>.<interface>` with an
    `enabled` flag. None when the box has no such server, or has several and
    none is the app's own.
    """
    interfaces = (
        network_config.get("interface") if isinstance(network_config, Mapping) else None
    )
    entries = interfaces.get(category) if isinstance(interfaces, Mapping) else None
    if not isinstance(entries, Mapping):
        return None
    servers = {
        name: entry
        for name, entry in entries.items()
        if isinstance(entry, dict)
        and not any(entry.get(key) for key in _MANAGED_INTERFACE_KEYS)
    }
    if len(servers) == 1:
        return next(iter(servers.values()))
    return servers.get(_VPN_SERVER_INTERFACES[category])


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

    # A user may have an affiliated device group; older rules for the user
    # were written on that group (`tag:<group>`), the box's own form is
    # `userTag:<user>`. Both count as the user's.
    user_backing: dict[str, str] = {}
    for uid, tag in users.items():
        if tag.get("affiliatedTag"):
            user_backing[uid] = str(tag["affiliatedTag"])
    backing_owner = {group: user for user, group in user_backing.items()}

    # Every tag's own policy, by rule ref, for inherited toggles and nesting.
    tag_policies: dict[str, Mapping[str, Any]] = {}

    def with_parents(refs: list[str]) -> set[str]:
        """Return tag refs plus every tag they sit in.

        Groups can sit inside users, and a user's affiliated group stands for
        the user: both bring the user's rules and settings along.
        """
        found: set[str] = set()
        pending = list(refs)
        while pending:
            ref = pending.pop()
            if ref in found:
                continue
            found.add(ref)
            pending.extend(_host_tags(tag_policies.get(ref, {})))
            if ref.startswith("tag:") and ref[4:] in backing_owner:
                pending.append(f"userTag:{backing_owner[ref[4:]]}")
            if ref.startswith("userTag:") and ref[8:] in user_backing:
                pending.append(f"tag:{user_backing[ref[8:]]}")
        return found

    for key, prefix in TAG_RULE_PREFIXES.items():
        for uid, tag in _tags_section(payload, key).items():
            policy = tag.get("policy")
            tag_policies[f"{prefix}{uid}"] = (
                policy if isinstance(policy, Mapping) else {}
            )
    # The app keeps a user's settings on the affiliated group, which is what the
    # user's devices are in, not on the user's own id.
    own_policies: dict[str, Mapping[str, Any]] = {}
    for uid, group in user_backing.items():
        if f"tag:{group}" in tag_policies:
            own_policies[uid] = tag_policies[f"userTag:{uid}"]
            tag_policies[f"userTag:{uid}"] = tag_policies[f"tag:{group}"]

    group_names: dict[str, str] = {}
    for uid, tag in groups.items():
        if uid in backing_owner:
            continue  # shown as the user, not as a group
        name = str(tag.get("name") or f"Group {uid}")
        group_names[f"tag:{uid}"] = name
        policy = tag.get("policy")
        targets.append(
            ControlTarget(
                kind=TargetKind.GROUP,
                target_id=uid,
                name=name,
                policy_target=f"tag:{uid}",
                policy=dict(policy) if isinstance(policy, Mapping) else {},
                rule_tags=[f"tag:{uid}"],
                parent_tags=sorted(with_parents([f"tag:{uid}"]) - {f"tag:{uid}"}),
            )
        )

    for uid, tag in users.items():
        name = str(tag.get("name") or f"User {uid}")
        group_names[f"userTag:{uid}"] = name
        backing = user_backing.get(uid)
        targets.append(
            ControlTarget(
                kind=TargetKind.USER,
                target_id=uid,
                name=name,
                policy_target=f"tag:{backing or uid}",
                policy=dict(tag_policies[f"userTag:{uid}"]),
                misplaced_policy=dict(own_policies.get(uid, {})),
                # New rules use the box's own form, listed first.
                rule_tags=[f"userTag:{uid}"] + ([f"tag:{backing}"] if backing else []),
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
    for host in hosts if isinstance(hosts, list) else []:
        if not isinstance(host, Mapping):
            continue
        mac = str(host.get("mac") or "").upper()
        if not mac or ":" not in mac:
            continue
        policy = host.get("policy")
        policy = dict(policy) if isinstance(policy, Mapping) else {}
        parents = with_parents(_host_tags(policy))
        intf = host.get("intf")
        network_id = intf if isinstance(intf, str) and intf else None
        if network_id:
            parents.add(f"intf:{network_id}")
        parent_tags = sorted(parents)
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
                parent_tags=parent_tags,
                network_id=network_id,
                ip=str(host.get("ip")) if host.get("ip") else None,
                mac=mac,
                last_active=last_active,
                online=(last_active is not None and now - last_active <= online_window),
                device_type=device_type,
                group_names=sorted(
                    {group_names[ref] for ref in parent_tags if ref in group_names}
                ),
                emergency_until=emergency_until,
                stale=_truthy(host.get("stale")),
            )
        )

    devices = [t for t in targets if t.kind is TargetKind.DEVICE]
    network_policies = {
        t.target_id: t.policy for t in targets if t.kind is TargetKind.NETWORK
    }
    box = targets[0]
    raw_features = payload.get("runtimeFeatures")
    if isinstance(raw_features, Mapping):
        snapshot.features = {str(name): bool(on) for name, on in raw_features.items()}
    rule_features = _rule_features(box.policy, raw_rules)
    snapshot.rule_toggles = {feature.toggle_key for feature in rule_features}
    for target in targets:
        if target.rule_tags:
            refs = set(target.rule_tags)
            target.member_count = sum(1 for d in devices if refs & set(d.parent_tags))
        _fill_states(target, rules, snapshot.apps)
        _inherit_toggles(
            target, box.policy, network_policies, tag_policies, snapshot.features
        )
        for feature in rule_features:
            _apply_rule_feature(target, feature)
        snapshot.targets[target.unique_key] = target
    for toggle in POLICY_TOGGLES:
        if toggle.vpn_server is None:
            continue
        server = find_vpn_server(payload.get("networkConfig"), toggle.vpn_server)
        if server is None:
            del box.toggles[toggle.key]
            del box.toggle_sources[toggle.key]
        else:
            box.toggles[toggle.key] = _truthy(server.get("enabled"))
    box.applied_devices = {
        toggle.key: sum(1 for d in devices if not d.stale and d.toggles.get(toggle.key))
        for toggle in POLICY_TOGGLES
        if toggle.inherits and toggle.key in box.toggles
    }
    return snapshot


def _inherit_toggles(
    target: ControlTarget,
    box_policy: Mapping[str, Any],
    network_policies: Mapping[str, Mapping[str, Any]],
    tag_policies: Mapping[str, Mapping[str, Any]],
    features: Mapping[str, bool],
) -> None:
    """Resolve inheriting toggles the way the box applies them.

    The box's switch is the feature itself, as on the app's feature page.
    Below it, nothing is on while the feature is off; otherwise a device
    follows its own setting, then its groups and users, then its network,
    then the box policy ("all devices"); groups, users and networks follow
    the box policy.
    """
    for toggle in POLICY_TOGGLES:
        if toggle.key not in target.toggles:
            continue
        feature_on = features.get(toggle.feature) if toggle.feature else None
        if target.kind is TargetKind.BOX:
            if toggle.inherits:
                target.all_devices[toggle.key] = target.toggles[toggle.key]
            if feature_on is not None or (toggle.feature and not toggle.policy_key):
                target.toggles[toggle.key] = bool(feature_on)
                target.toggle_sources[toggle.key] = "feature"
            continue
        if not toggle.inherits:
            continue
        if feature_on is False:
            target.toggles[toggle.key] = False
            target.toggle_sources[toggle.key] = "feature"
            continue
        chain: list[tuple[str, list[Mapping[str, Any]]]] = [("own", [target.policy])]
        if target.kind is TargetKind.DEVICE:
            chain.append(
                (
                    "group",
                    [
                        tag_policies[ref]
                        for ref in target.parent_tags
                        if ref in tag_policies
                    ],
                )
            )
            network_id = target.network_id
            if network_id is not None and network_id in network_policies:
                chain.append(("network", [network_policies[network_id]]))
        on, source = False, "default"
        for level, policies in chain:
            settings = [read_own_setting(p, toggle) for p in policies]
            if True in settings:
                on, source = True, level
                break
            if False in settings:
                on, source = False, level
                break
        else:
            on, source = read_toggle(box_policy, toggle), "box"
        target.toggles[toggle.key] = on
        target.toggle_sources[toggle.key] = source


def _fill_states(
    target: ControlTarget, rules: list[_RuleView], apps: Mapping[str, str]
) -> None:
    target.tiles = {tile.key: BlockState() for tile in _tiles_for(target)}
    target.apps = {app_id: BlockState() for app_id in apps}
    target.time_limits = {}
    for view in rules:
        source = _rule_source(view, target)
        if source is None:
            continue
        if view.limit is not None:
            _merge_limit(target, view, source)
            continue
        if view.kind.startswith("app:"):
            state = target.apps.setdefault(view.kind[4:], BlockState())
        elif view.kind in target.tiles:
            state = target.tiles[view.kind]
        else:
            continue
        _merge(state, view, source)
    target.toggles = {
        toggle.key: read_toggle(target.policy, toggle)
        for toggle in POLICY_TOGGLES
        if target.kind in toggle.kinds
    }
    target.toggle_sources = dict.fromkeys(target.toggles, "own")


def _merge_limit(target: ControlTarget, view: _RuleView, source: str) -> None:
    """Keep one limit per key: the target's own one wins over a group's."""
    if view.limit is None or target.kind not in TIME_LIMIT_KINDS:
        return
    key = view.kind[6:]
    current = target.time_limits.get(key)
    if current is not None and (source != SOURCE_OWN or not current.inherited):
        return
    target.time_limits[key] = replace(view.limit, source=source)


def _tiles_for(target: ControlTarget) -> list[BlockTile]:
    if target.kind is TargetKind.BOX:
        return [tile for tile in BLOCK_TILES if tile.key != "internet"]
    return [tile for tile in BLOCK_TILES if not tile.box_only]
