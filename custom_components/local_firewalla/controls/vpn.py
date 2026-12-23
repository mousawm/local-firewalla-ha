"""VPN clients, as on the app's VPN Client page.

The box lists its client profiles in init under one key per protocol
(`ovpnClientProfiles`, `wgvpnClientProfiles`, ...). Each has a `profileId`,
`settings.displayName`, `status` (the link is up) and `internet`.

The commands `startVpnClient` and `stopVpnClient` (`{"type": ..., "profileId":
...}`) bring one up or down and report whether that worked. Which clients the box
keeps up is its policy `vpnClient`:
`{"multiClients": [{"type": "wireguard", "state": true,
"wireguard": {"profileId": "..."}}, ...]}`. Older boxes store a single
client the same way without the list. The app lists only clients that are on:
it adds one once `startVpnClient` worked and removes it once `stopVpnClient` did.

A device, group, user or network is sent through a client with its own
`vpnClient: {"state": true, "profileId": "..."}`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .model import _truthy
from .rules import VPN_WAN_PREFIX

_PROFILE_KEY_SUFFIX = "ClientProfiles"
_TYPE_LABELS = {
    "openvpn": "OpenVPN",
    "wireguard": "WireGuard",
    "amneziawg": "AmneziaWG",
    "ssl": "OpenConnect",
    "zerotier": "ZeroTier",
    "nebula": "Nebula",
    "trojan": "Trojan",
    "clash": "Clash",
    "hysteria": "Hysteria",
    "gost": "GOST",
    "ipsec": "IPsec",
    "ts": "Tailscale",
}


@dataclass(slots=True)
class VpnClient:
    """One VPN client profile on the box."""

    profile_id: str
    vpn_type: str
    name: str
    enabled: bool  # turned on in the box's vpnClient policy
    connected: bool  # the link is up
    internet: bool | None

    @property
    def exit_id(self) -> str:
        """Return the id routes use for this client (`VC:<profile id>`)."""
        return f"{VPN_WAN_PREFIX}{self.profile_id}"

    def as_dict(self) -> dict[str, Any]:
        """Return the client for the panel and services."""
        return {
            "id": self.profile_id,
            "type": self.vpn_type,
            "type_label": _TYPE_LABELS.get(self.vpn_type, self.vpn_type),
            "name": self.name,
            "enabled": self.enabled,
            "connected": self.connected,
            "internet": self.internet,
            "exit": self.exit_id,
        }


def _box_clients(policy: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the box's vpnClient entries as a list (multiClients form)."""
    raw = policy.get("vpnClient")
    if not isinstance(raw, Mapping):
        return []
    if isinstance(raw.get("multiClients"), list):
        return [dict(c) for c in raw["multiClients"] if isinstance(c, Mapping)]
    return [dict(raw)] if raw.get("type") else []


def _entry_profile(entry: Mapping[str, Any]) -> str:
    inner = entry.get(str(entry.get("type") or ""))
    return str(inner.get("profileId") or "") if isinstance(inner, Mapping) else ""


def build_vpn_clients(
    payload: Mapping[str, Any] | None, box_policy: Mapping[str, Any]
) -> list[VpnClient]:
    """Return every VPN client profile, by name."""
    if not payload:
        return []
    states = {
        _entry_profile(e): _truthy(e.get("state")) for e in _box_clients(box_policy)
    }
    clients: list[VpnClient] = []
    for key, profiles in payload.items():
        if not key.endswith(_PROFILE_KEY_SUFFIX) or not isinstance(profiles, list):
            continue
        for profile in profiles:
            if not isinstance(profile, Mapping) or not profile.get("profileId"):
                continue
            profile_id = str(profile["profileId"])
            settings = profile.get("settings")
            settings = settings if isinstance(settings, Mapping) else {}
            internet = profile.get("internet")
            clients.append(
                VpnClient(
                    profile_id=profile_id,
                    vpn_type=str(profile.get("type") or _type_from_key(key)),
                    name=str(
                        settings.get("displayName")
                        or settings.get("serverBoxName")
                        or profile_id
                    ),
                    enabled=states.get(profile_id, False),
                    connected=_truthy(profile.get("status")),
                    internet=bool(internet) if internet is not None else None,
                )
            )
    clients.sort(key=lambda c: (c.name.casefold(), c.profile_id))
    return clients


def _type_from_key(key: str) -> str:
    prefix = key[: -len(_PROFILE_KEY_SUFFIX)]
    return {"ovpn": "openvpn", "wgvpn": "wireguard"}.get(prefix, prefix)


def build_box_vpn_policy(
    box_policy: Mapping[str, Any],
    client: VpnClient,
    enabled: bool,
    *,
    stopped: bool = False,
) -> dict[str, Any]:
    """Return the box's vpnClient policy with one client turned on or off.

    A client that has `stopped` is taken off the list, like the app does. One
    that has not is listed as off, which tells the box to stop it.
    """
    entries = _box_clients(box_policy)
    raw = box_policy.get("vpnClient")
    if stopped and isinstance(raw, Mapping) and "multiClients" in raw:
        return {
            "multiClients": [
                e for e in entries if _entry_profile(e) != client.profile_id
            ]
        }
    for entry in entries:
        if _entry_profile(entry) == client.profile_id:
            entry["state"] = enabled
            break
    else:
        entries.append(
            {
                "type": client.vpn_type,
                "state": enabled,
                client.vpn_type: {"profileId": client.profile_id},
            }
        )
    return {"multiClients": entries}


def target_vpn(policy: Mapping[str, Any]) -> str | None:
    """Return the VPN profile a device, group or network goes through."""
    raw = policy.get("vpnClient")
    if isinstance(raw, Mapping) and _truthy(raw.get("state")) and raw.get("profileId"):
        return str(raw["profileId"])
    return None
