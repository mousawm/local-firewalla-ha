"""What the Firewalla app lets you control, as data.

Every tile, toggle and timer the app shows on a device, group, user, network or
box page is described here once. The control model, the Home Assistant entities
and the panel all read this catalog, so adding a control is one entry.

Wire values were taken from the Firewalla app's own rule-target enum
(``games``, ``social``, ``av``, ``porn``, ``p2p``, ``violence``, ``drugs``,
``gamble``, ``shopping``, ``vpn``, ``internet``) and from the box's policy keys
(``adblock``, ``safeSearch``, ``family``, ``monitor``, ``isolation``, ``doh``,
``unbound``, ``acl``, ``aclTimer``, ``vpnClient``).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class TargetKind(StrEnum):
    """What a control applies to, matching the app's pages."""

    BOX = "box"
    NETWORK = "network"
    GROUP = "group"
    USER = "user"
    DEVICE = "device"


@dataclass(frozen=True, slots=True)
class BlockTile:
    """One round block tile (Internet, Gaming, Social ...)."""

    key: str
    label: str
    icon: str
    rule_type: str
    rule_target: str
    # The app puts the first four on the device page and the rest under "More".
    primary: bool = True
    # Controls page items that apply to every device (threat filtering).
    box_only: bool = False


# Order follows the app: the Internet row, then the content rows.
BLOCK_TILES: Final[tuple[BlockTile, ...]] = (
    BlockTile("internet", "Internet", "mdi:web-off", "mac", "", True),
    BlockTile("gaming", "Gaming", "mdi:controller-off", "category", "games", True),
    BlockTile(
        "social", "Social", "mdi:account-group-outline", "category", "social", True
    ),
    BlockTile("video", "Video", "mdi:video-off-outline", "category", "av", True),
    BlockTile("porn", "Porn", "mdi:eye-off-outline", "category", "porn", True),
    BlockTile(
        "gambling", "Gambling", "mdi:dice-multiple-outline", "category", "gamble", True
    ),
    BlockTile("violence", "Violence", "mdi:sword-cross", "category", "violence", True),
    BlockTile(
        "drugs", "Drug & Alcohol", "mdi:glass-cocktail-off", "category", "drugs", True
    ),
    BlockTile("p2p", "P2P", "mdi:swap-horizontal-bold", "category", "p2p", False),
    BlockTile("shopping", "Shopping", "mdi:cart-off", "category", "shopping", False),
    BlockTile("vpn_sites", "VPN Sites", "mdi:vpn", "category", "vpn", False),
    # Controls > Advanced Threat Filtering: box-wide category blocks.
    BlockTile(
        "lookalike_domains",
        "Lookalike/Punycode Domains",
        "mdi:spellcheck",
        "category",
        "lookalike_domain",
        False,
        box_only=True,
    ),
    BlockTile(
        "new_domains",
        "Newly Registered Domains",
        "mdi:new-box",
        "category",
        "nrd",
        False,
        box_only=True,
    ),
)
BLOCK_TILES_BY_KEY: Final = {tile.key: tile for tile in BLOCK_TILES}

# App blocks are category rules whose target is the firewall app list for that
# app. The app writes `TLX-fw-<app id>` and stores the app id in `app_name`.
APP_RULE_TARGET_PREFIX: Final = "TLX-fw-"

# Apps the app offers on a fresh box. The live list from the box (`appConfs` and
# any existing app rule) is merged on top, so new apps appear on their own.
DEFAULT_APPS: Final[dict[str, str]] = {
    "amazon_prime": "Amazon Prime",
    "discord": "Discord",
    "disney": "Disney+",
    "facebook": "Facebook",
    "fortnite": "Fortnite",
    "instagram": "Instagram",
    "minecraft": "Minecraft",
    "netflix": "Netflix",
    "pinterest": "Pinterest",
    "reddit": "Reddit",
    "roblox": "Roblox",
    "snapchat": "Snapchat",
    "spotify": "Spotify",
    "steam": "Steam",
    "telegram": "Telegram",
    "tiktok": "TikTok",
    "twitch": "Twitch",
    "twitter": "X (Twitter)",
    "whatsapp": "WhatsApp",
    "youtube": "YouTube",
}

APP_ICONS: Final[dict[str, str]] = {
    "amazon_prime": "mdi:filmstrip-box",
    "discord": "mdi:forum",
    "disney": "mdi:movie-star-outline",
    "facebook": "mdi:facebook",
    "fortnite": "mdi:gamepad-variant",
    "instagram": "mdi:instagram",
    "minecraft": "mdi:minecraft",
    "netflix": "mdi:netflix",
    "pinterest": "mdi:pinterest",
    "reddit": "mdi:reddit",
    "roblox": "mdi:gamepad-square",
    "snapchat": "mdi:snapchat",
    "spotify": "mdi:spotify",
    "steam": "mdi:steam",
    "telegram": "mdi:send",
    "tiktok": "mdi:music-note",
    "twitch": "mdi:twitch",
    "twitter": "mdi:twitter",
    "whatsapp": "mdi:whatsapp",
    "youtube": "mdi:youtube",
}


class PolicyShape(StrEnum):
    """How a policy value is stored on the box."""

    # A plain boolean: `adblock: true`.
    BOOL = "bool"
    # An object with a `state` flag: `safeSearch: {state: true}`.
    STATE = "state"
    # A boolean inside an object: `isolation: {internal: true}`.
    FIELD = "field"


@dataclass(frozen=True, slots=True)
class PolicyToggle:
    """One on/off policy, like the Threat Filter or Ad Block buttons."""

    key: str
    label: str
    icon: str
    policy_key: str
    shape: PolicyShape
    kinds: tuple[TargetKind, ...]
    field: str | None = None
    # When on means "the protection is off", e.g. Emergency Access is `acl: false`.
    inverted: bool = False
    default: bool = False
    # Below the box these are three-state, and a target without its own value
    # follows its group, network and finally the box, as the app shows it
    # ("Group On"). The box's DNS plugins read `true` as on, `null` as
    # explicitly off and `false` (or nothing) as "inherit".
    inherits: bool = False
    # The box feature behind the app's main switch on the feature's own page
    # (Ad Block, Safe Search, ...). It is turned on and off with the
    # `enableFeature` / `disableFeature` commands, not with a policy; when it
    # is off the setting does nothing anywhere.
    feature: str | None = None
    # A VPN server the box keeps in its network config, not in a policy: its
    # `networkConfig.interface` category. Boxes without that server lack it.
    vpn_server: str | None = None


_ALL: Final = (
    TargetKind.BOX,
    TargetKind.NETWORK,
    TargetKind.GROUP,
    TargetKind.USER,
    TargetKind.DEVICE,
)
_SCOPED: Final = (
    TargetKind.NETWORK,
    TargetKind.GROUP,
    TargetKind.USER,
    TargetKind.DEVICE,
)

POLICY_TOGGLES: Final[tuple[PolicyToggle, ...]] = (
    PolicyToggle(
        "ad_block",
        "Ad Block",
        "mdi:advertisements-off",
        "adblock",
        PolicyShape.BOOL,
        _ALL,
        inherits=True,
        feature="adblock",
    ),
    PolicyToggle(
        "safe_search",
        "Safe Search",
        "mdi:filter-outline",
        "safeSearch",
        PolicyShape.STATE,
        _ALL,
        inherits=True,
        feature="safe_search",
    ),
    PolicyToggle(
        "family_protect",
        "Content Filtering",
        "mdi:human-male-child",
        "family",
        PolicyShape.BOOL,
        _ALL,
        inherits=True,
        feature="family_protect",
    ),
    PolicyToggle(
        "dns_over_https",
        "DNS over HTTPS",
        "mdi:dns-outline",
        "doh",
        PolicyShape.STATE,
        _ALL,
        inherits=True,
        feature="doh",
    ),
    PolicyToggle(
        "unbound",
        "Unbound DNS",
        "mdi:dns",
        "unbound",
        PolicyShape.STATE,
        _ALL,
        inherits=True,
        feature="unbound",
    ),
    PolicyToggle(
        "monitoring",
        "Monitoring",
        "mdi:monitor-eye",
        "monitor",
        PolicyShape.BOOL,
        (TargetKind.DEVICE, TargetKind.BOX),
        default=True,
    ),
    PolicyToggle(
        "vqlan",
        "VqLAN",
        "mdi:lan-disconnect",
        "isolation",
        PolicyShape.FIELD,
        (TargetKind.GROUP, TargetKind.NETWORK),
        field="external",
    ),
    PolicyToggle(
        "device_isolation",
        "Device Isolation",
        "mdi:shield-lock-outline",
        "isolation",
        PolicyShape.FIELD,
        (TargetKind.GROUP, TargetKind.NETWORK),
        field="internal",
    ),
    PolicyToggle(
        "emergency_access",
        "Emergency Access",
        "mdi:lifebuoy",
        "acl",
        PolicyShape.BOOL,
        (TargetKind.DEVICE,),
        inverted=True,
        default=False,
    ),
    PolicyToggle(
        "rules_active",
        "Rules Active",
        "mdi:shield-check",
        "acl",
        PolicyShape.BOOL,
        (TargetKind.BOX,),
        default=True,
    ),
    PolicyToggle(
        "bypass_prevention",
        "Bypass Prevention",
        "mdi:shield-lock",
        "bypass_prevention",
        PolicyShape.BOOL,
        _ALL,
        inherits=True,
        feature="bypass_prevention",
    ),
    # Controls > Region Blocking > Block Regional TLDs: a box feature only.
    PolicyToggle(
        "regional_tlds",
        "Block Regional TLDs",
        "mdi:earth-off",
        "",
        PolicyShape.BOOL,
        (TargetKind.BOX,),
        feature="region_blocking_tld",
    ),
    # Smart Queue: the box's main switch is `qos: {state, qdisc, ...}`; each
    # device can opt out with `qos: false` (on when unset).
    PolicyToggle(
        "smart_queue",
        "Smart Queue",
        "mdi:speedometer",
        "qos",
        PolicyShape.STATE,
        (TargetKind.BOX,),
    ),
    PolicyToggle(
        "smart_queue_device",
        "Smart Queue",
        "mdi:speedometer",
        "qos",
        PolicyShape.BOOL,
        (TargetKind.DEVICE,),
        default=True,
    ),
    # The box's OpenVPN server (`vpn: {state, externalPort, ...}`).
    PolicyToggle(
        "vpn_server",
        "VPN Server",
        "mdi:vpn",
        "vpn",
        PolicyShape.STATE,
        (TargetKind.BOX,),
    ),
    PolicyToggle(
        "wireguard_server",
        "WireGuard Server",
        "mdi:vpn",
        "",
        PolicyShape.BOOL,
        (TargetKind.BOX,),
        vpn_server="wireguard",
    ),
    PolicyToggle(
        "amneziawg_server",
        "AmneziaWG Server",
        "mdi:vpn",
        "",
        PolicyShape.BOOL,
        (TargetKind.BOX,),
        vpn_server="amneziawg",
    ),
    # Protect > Device Active Protect: the main switch is the `dap` feature.
    # Its mode and Apply To stay in the app (their format is not confirmed).
    PolicyToggle(
        "device_active_protect",
        "Device Active Protect",
        "mdi:shield-sync",
        "",
        PolicyShape.BOOL,
        (TargetKind.BOX,),
        feature="dap",
    ),
    # Services > NTP Intercept: the `ntp_redirect` feature (and box policy).
    PolicyToggle(
        "ntp_intercept",
        "NTP Intercept",
        "mdi:clock-check-outline",
        "ntp_redirect",
        PolicyShape.STATE,
        (TargetKind.BOX,),
        feature="ntp_redirect",
    ),
    # Scan > Automatic Scan: `weak_password_scan: {state, cron, ts}`.
    PolicyToggle(
        "auto_scan",
        "Automatic Vulnerability Scan",
        "mdi:radar",
        "weak_password_scan",
        PolicyShape.STATE,
        (TargetKind.BOX,),
    ),
    # All Features > New Device Quarantine: the `new_device_tag` feature;
    # the box policy `newDeviceTag: {state, tag}` names the quarantine group.
    PolicyToggle(
        "new_device_quarantine",
        "New Device Quarantine",
        "mdi:shield-account-outline",
        "newDeviceTag",
        PolicyShape.STATE,
        (TargetKind.BOX,),
        feature="new_device_tag",
    ),
    # All Features > DDNS.
    PolicyToggle(
        "ddns",
        "DDNS",
        "mdi:web",
        "",
        PolicyShape.BOOL,
        (TargetKind.BOX,),
        feature="ddns",
    ),
    # All Features > Data Usage > Monthly Data Plan.
    PolicyToggle(
        "data_plan",
        "Monthly Data Plan",
        "mdi:chart-donut",
        "",
        PolicyShape.BOOL,
        (TargetKind.BOX,),
        feature="data_plan",
    ),
)
POLICY_TOGGLES_BY_KEY: Final = {toggle.key: toggle for toggle in POLICY_TOGGLES}


@dataclass(frozen=True, slots=True)
class TimerPreset:
    """One entry of the app's block sheet."""

    key: str
    label: str
    minutes: int | None


# "Block For 30 Minutes", "Block For 1 Hour", "Block For ...", "Always Block".
TIMER_PRESETS: Final[tuple[TimerPreset, ...]] = (
    TimerPreset("always", "Always", None),
    TimerPreset("15m", "15 minutes", 15),
    TimerPreset("30m", "30 minutes", 30),
    TimerPreset("1h", "1 hour", 60),
    TimerPreset("2h", "2 hours", 120),
    TimerPreset("4h", "4 hours", 240),
    TimerPreset("8h", "8 hours", 480),
    TimerPreset("24h", "24 hours", 1440),
)
TIMER_PRESETS_BY_KEY: Final = {preset.key: preset for preset in TIMER_PRESETS}
TIMER_PRESETS_BY_LABEL: Final = {preset.label: preset for preset in TIMER_PRESETS}
DEFAULT_TIMER_PRESET: Final = "always"

# --- time limits -----------------------------------------------------------
# A time limit is an `app_block` rule with an `appTimeUsage` quota: the box
# counts the minutes the app (or the whole internet) is used in each period and
# only starts blocking once the quota is used up. The app always uses a daily
# period that resets at midnight on the box.
TIME_LIMIT_INTERNET: Final = "internet"
TIME_LIMIT_ACTION: Final = "app_block"
TIME_LIMIT_PERIOD_DAILY: Final = "0 0 * * *"
TIME_LIMIT_MAX_MINUTES: Final = 24 * 60
TIME_LIMIT_DEFAULT_MINUTES: Final = 60
# The app's "Give 15 Minutes / 30 Minutes / 1 Hour More Today" choices.
TIME_LIMIT_EXTRA_BUTTON_MINUTES: Final[tuple[int, ...]] = (15, 30, 60)
# Daily limits offered by the app's "Time Limit" picker, in minutes.
TIME_LIMIT_PRESETS: Final[tuple[int, ...]] = (15, 30, 60, 90, 120, 180, 240)
# Target kinds the app offers time limits on.
TIME_LIMIT_KINDS: Final = frozenset(
    {TargetKind.DEVICE, TargetKind.GROUP, TargetKind.USER, TargetKind.NETWORK}
)

# An app gets entities on a device or user that used it this long in one day.
AUTO_APP_KINDS: Final = frozenset({TargetKind.DEVICE, TargetKind.USER})
AUTO_APP_MINUTES: Final = 5

# Options keys for which targets get entities.
CONF_CONTROL_DEVICES: Final = "control_devices"
CONF_CONTROL_GROUPS: Final = "control_groups"
CONF_CONTROL_USERS: Final = "control_users"
CONF_CONTROL_NETWORKS: Final = "control_networks"
CONF_CONTROL_BOX: Final = "control_box"
CONF_CONTROL_TILES: Final = "control_tiles"
CONF_CONTROL_APPS: Final = "control_apps"
# Apps found on the picked devices and users get entities by themselves.
CONF_CONTROL_AUTO_APPS: Final = "control_auto_apps"
CONF_CONTROL_AUTO_APPS_EXCLUDED: Final = "control_auto_apps_excluded"
CONF_CONTROL_TOGGLES: Final = "control_toggles"
CONF_CONTROL_TIME_LIMITS: Final = "control_time_limits"
# Picked devices also get a watched connectivity sensor / a device tracker.
CONF_CONTROL_WATCH_DEVICES: Final = "control_watch_devices"
CONF_CONTROL_TRACK_DEVICES: Final = "control_track_devices"
# Set once the separate watched/tracker picks were folded into these options.
CONF_CONTROL_WATCH_MERGED: Final = "control_watch_merged"
CONF_ENABLE_PANEL: Final = "enable_panel"

DEFAULT_CONTROL_TILES: Final[tuple[str, ...]] = tuple(
    tile.key for tile in BLOCK_TILES if tile.primary
)
DEFAULT_CONTROL_TOGGLES: Final[tuple[str, ...]] = (
    "ad_block",
    "safe_search",
    "monitoring",
    "emergency_access",
    "rules_active",
    "vqlan",
)
DEFAULT_CONTROL_TIME_LIMITS: Final[tuple[str, ...]] = (TIME_LIMIT_INTERNET,)
