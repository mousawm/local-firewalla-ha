<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.png">
    <img src="docs/assets/logo.png" alt="Local Firewalla HA" width="460">
  </picture>
</p>

[![License](https://img.shields.io/static/v1?label=License&message=GPL-3.0&color=1E88E5&labelColor=555)](https://github.com/mousawm/local-firewalla-ha/blob/main/LICENSE)
[![HACS Custom](https://img.shields.io/static/v1?label=HACS&message=custom&color=1E88E5&labelColor=555)](https://github.com/custom-components/hacs)

# Local Firewalla HA

> **Everything you tap in the Firewalla app, as Home Assistant entities, plus a sidebar panel that looks like the app. Local only.**

Local Firewalla HA talks straight to your Firewalla box on your LAN (port 8833, the same encrypted local API the app uses). There is no
cloud service in the middle and no subscription: after a one-time pairing, every read and every change goes from Home Assistant to the box.

It is a modified version of [Firewalla Local](https://github.com/ccpk1/firewalla-local-ha) by **@ccpk1**, which did the hard work of QR
pairing, the encrypted transport, rules, alarms, flows, WAN, Wi-Fi and the AI tools. This version keeps all of that and adds **app-style
controls**: the buttons, switches and time limits you use in the Firewalla app. See [Credits](#credits) and [License](#license).

This project is not affiliated with, endorsed by, or supported by Firewalla Inc.

## Contents

- [Install](#install)
- [Choose what appears in Home Assistant](#choose-what-appears-in-home-assistant)
- [App-style controls](#app-style-controls)
- [Monitoring, rules, alarms and AI tools](#monitoring-rules-alarms-and-ai-tools)
- [Supported hardware](#supported-hardware)
- [Security and privacy](#security-and-privacy)
- [Documentation](#documentation)
- [Contributing and support](#contributing-and-support)
- [Credits](#credits)
- [Disclaimer](#disclaimer)
- [License](#license)

## Install

You need Home Assistant Core 2025.10 or newer, and Home Assistant must be able to reach the box's LAN IP.

Home Assistant 2026.11 or newer, where HACS is built in as the Marketplace:

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=mousawm&repository=local-firewalla-ha&category=integration)

Older versions, with HACS installed:

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=mousawm&repository=local-firewalla-ha&category=integration)

Either button opens the repository and offers to add it if your Home Assistant doesn't know it yet.

Or add it by hand:

1. Make sure [HACS](https://hacs.xyz) is installed. From Home Assistant 2026.11 it is built in, under **Settings → Marketplace**.
2. In Home Assistant, open **HACS → ⋮ → Custom repositories**.
3. Add `https://github.com/mousawm/local-firewalla-ha` with the type **Integration**.
4. Search for **Local Firewalla HA**, download it, and restart Home Assistant.
5. Open **Settings → Devices & services → Add integration** and pick **Local Firewalla HA**.
6. Pair it: in the Firewalla app, turn on **Settings → Advanced → Allow Additional Pairing**, copy the text of the QR code it shows,
   and paste it into Home Assistant.

The [User Guide](docs/USER_GUIDE.md#add-the-integration-and-pair-your-device) walks through pairing step by step, including how to copy
the QR code's text on your phone.

## Choose what appears in Home Assistant

Nothing is created for a device, group or user until you pick it, so a box with 100 devices does not flood Home Assistant. Open
**Settings → Devices & services → Local Firewalla HA → Configure**:

- **App controls**: pick the devices, groups, users and networks you care about, then which block tiles, app blocks, toggles and time
  limits they get (Internet by default). Each pick becomes its own Home Assistant device holding its controls, and:
  - a **picked device** also gets an online (connectivity) sensor and a home/away device tracker. Two checkboxes, *Online sensor for each
    picked device* and *Device tracker for each picked device*, turn them off for every device at once. A VPN peer can be picked too; it
    gets the online sensor only.
  - a **picked user** also gets a sensor with today's Internet time, per-app usage and the user's devices.
  - with **Add apps automatically** on (off by default), each picked device and user also gets the apps it really uses: a *Block (app)*
    switch and a *(app) used today* sensor in minutes. App time limits set in the Firewalla app get their time limit entities too.
    See [Apps added automatically](docs/USER_GUIDE.md#apps-added-automatically).
- **Manage rule selection**: pick which of the box's own rules appear as switches.
- **General options → System settings**: the update interval, how long a device may be quiet before it counts as offline or away,
  per-network and per-Wi-Fi status entities, and how much the AI assistant may see and do.

Upgrading from an older version keeps everything you had: devices you watched or tracked and users you watched are added to your App
controls picks the first time Home Assistant starts, and their entity IDs do not change.

## App-style controls

The Firewalla app puts round buttons on every device, group and user page. This integration turns each of them into something you can use
from Home Assistant:

| In the app | In Home Assistant |
| --- | --- |
| **Internet / Gaming / Social / Video / Porn / Gambling / Violence / Drug & Alcohol** tiles (and P2P, Shopping, VPN sites under *More*) | `switch.<target>_block_<tile>` |
| **App blocks** (YouTube, TikTok, Roblox, Discord, Disney+ ...) | `switch.<target>_block_<app>` |
| **Block For 30 Minutes / 1 Hour / Block For... / Block Until... / Always Block** | `select.<target>_block_timer` decides how long a switch-on lasts, or call `local_firewalla.block` with `minutes` / `until` / `always` |
| **Ad Block, Safe Search, Content Filtering (formerly Family Protect), DNS over HTTPS, Unbound** | toggle switches on the box, networks, groups, users and devices. The box switch is the app's main switch on the feature's page; the others are its "Apply To" choices and show inherited states ("Group On") |
| **VqLAN, Device Isolation** | toggle switches on groups and networks |
| **Emergency Access** (device) | switch; turns itself off when the block timer runs out |
| **Monitoring** (device), **pause all rules** (box) | switches |
| **Rules page** (allow / block a domain, IP, network, country, category, app or the Internet, on any device, group, user, network or all devices) | panel Rules page, `add_rule`, `list_rules`, the existing `pause_rule` / `resume_rule` / `delete_rule` |
| **Schedules** ("Active Time": Always, Every Day, Every Week, One Time) | on new rules, on any rule (`set_rule_schedule`), and on blocks (`block` with `schedule`) |
| **Smart Queue** (main switch, per-device opt-out, rules with High / Medium / Low priority and a speed cap per direction) | panel Network page, `smart_queue` / `smart_queue_device` switches, `add_rule` / `update_rule` with `action: qos` |
| **Routes** (send a device's traffic, or traffic to a domain, IP, network or category, out a chosen WAN or VPN client; strict or with fallback) | panel Network page, `add_rule` / `update_rule` with `action: route` and `via` |
| **VPN Client** (connect / disconnect each profile; pick which device, group, user or network uses it, which connects it if it is off) | panel Network page and a VPN Client row on each target page, a `VPN client` switch per profile, a `VPN client` select per picked target, `set_vpn_client`, `set_target_vpn`, `list_vpn` |
| **VPN Server** (OpenVPN, WireGuard and AmneziaWG on/off) | panel Network page, `vpn_server` / `wireguard_server` / `amneziawg_server` switches |
| **Scan** (External Open Ports, System Vulnerabilities with Automatic Scan, Port Forwarding list) | panel Scan page, `Scan open ports` / `Scan system vulnerabilities` buttons, `Open ports from Internet` / `Vulnerabilities found` sensors, `auto_scan` switch, `scan`, `get_scan_results` |
| **Services** (DNS over HTTPS, Unbound, Custom DNS Rules, NTP Intercept) | panel Services page, `dns_over_https` / `unbound` / `ntp_intercept` switches, `add_dns_override` |
| **Users** (create, rename, delete, Manage Devices) | panel Users page and a Devices / User card on each user's page, `create_user`, `rename_user`, `delete_user`, `set_user_devices` |
| **New Device Quarantine** (on/off, quarantine group) | panel All Features page, `new_device_quarantine` switch, `set_quarantine_group` |
| **DDNS** (on/off) | panel All Features page, `ddns` switch |
| **Data Usage** (monthly data plan, reset day, use this cycle) | panel All Features page, `data_plan` switch, `Data plan` / `Data plan reset day` numbers, `Data plan used` sensor, `set_data_plan`. When the app has a plan per WAN, these change every WAN's plan, so the app shows the new value |
| **Device Active Protect** (main switch, Restart Learning per device) | panel Protect page and a row on each device page, `device_active_protect` switch, `dap_restart_learning` |
| **Disturb** (Annoying, Super Annoying or Custom speed / packet loss / delay, on an app, domain, IP, network or the Internet) | panel Rules page, `add_rule` / `update_rule` with `action: disturb` |
| **Rule names** | the Name field on new rules and "Name & Notes" on any rule, `name` in `add_rule` / `update_rule` |
| **Controls page**: Advanced Threat Filtering (Lookalike/Punycode, Newly Registered Domains), Region Blocking with Block Regional TLDs, Bypass Prevention, Ad Block mode (Default / Strict) | panel Controls page; box switches for the threat filters and Regional TLDs, a Bypass Prevention switch on every target, `set_adblock_mode` |
| **Time Limits** (a daily allowance for the Internet or an app, then blocked until midnight) | `number.<target>_<limit>_daily_limit` (minutes, 0 = no limit), `sensor.<target>_<limit>_time_used_today`, `switch.<target>_<limit>_time_limit` (off = paused), `button.<target>_<limit>_extra_15_minutes` / `_extra_30_minutes` / `_extra_1_hour` |
| Device, group and user pages | a **Firewalla** sidebar panel styled like the app |

### The sidebar panel

After setup a **Firewalla** item appears in the Home Assistant sidebar (admins only). It mirrors the app:

- **Home**: devices, online count, alarms, rules, then the app's cards: Data Usage, Flows, Local Flows, Monthly Data
  Usage, Rules with hit counts, System Events and Network Health. Below them: network-wide protection buttons, what is
  blocked right now, latest alarms.
- **Activity** pages, each opened from its Home card or the sidebar:
  - **Data Usage**: Months / Days bars with the average and total, the data plan bar with days left, and use per day or month.
  - **Network Flows** (last 24 hours): upload, download, all and blocked flows; top destinations by upload or download;
    a History list with category filters, where blocked flows are struck through; *View Blocked* shows blocked flows only.
  - **Local Flows**: traffic between your own devices, per device, by data or by flow count.
  - **Events**: the box's event list by day (Active Protect blocks and auto-blocks, blocked categories and regions,
    inbound connections blocked by region, link and Active Protect state changes, latency and packet loss). Tap an
    event to see the sites, devices or regions behind it.
  - **Network Health**: total outage, highest latency and packet loss in the last 24 hours with an outage bar, Internet
    Speed history with a *Test Internet Speed* button (per WAN when there are several), Internet Quality, and the
    latency and loss alerts.
- **Rules**: total hits since the last reset, split by Allow / Block / Disturb, *Reset Hit Count* (for every rule, or
  one rule from its sheet), sorting By Scope / A-Z / Recent Hit / Most Hits, hits per scope, and the site and device
  each rule last hit.
- **Devices**: Networks / Groups / Users / All tabs with search, just like the app.
- **A device, group or user page**: the app tiles, app blocks and toggles. Tapping a tile opens the same sheet as the app:
  *Block For 30 Minutes*, *Block For 1 Hour*, *Block For...*, *Block Until...*, *Always Block*, or *Unblock*.
- **Time Limits** on each device, group, user or network page: a usage bar per limit (used today, time left, *Limit reached*,
  *Paused*), and a sheet to add a limit, change it, give 15 / 30 / 60 more minutes today, pause, resume or remove it.
- **Alarms** and **Protect** (box-wide controls, pause all rules for a while).

The panel works for every target on the box, picked in the options or not.

### Services

| Service | What it does |
| --- | --- |
| `local_firewalla.block` | `target` (MAC, IP, name, `group:5`, `box`), `block` (`gaming`, `internet`, `youtube` ...), and `minutes`, `until` or `always` |
| `local_firewalla.unblock` | turns that block off |
| `local_firewalla.set_toggle` | `toggle` (`ad_block`, `safe_search`, `emergency_access`, `rules_active` ...), `on`, optional `minutes` |
| `local_firewalla.set_time_limit` | `target`, `limit` (`internet` or an app such as `youtube`), `minutes` per day (0 removes it) and/or `paused` |
| `local_firewalla.add_extra_time` | `target`, `limit`, `minutes` more for today (ends at midnight) |
| `local_firewalla.list_control_targets` | returns every target with what is blocked, its time limits and the app ids you can use |

```yaml
# Kids' bedtime: block gaming and TikTok for the "Kids" group until 7 am
- action: local_firewalla.block
  data: { target: Kids, block: gaming, until: "{{ today_at('07:00') + timedelta(days=1) }}" }
- action: local_firewalla.block
  data: { target: Kids, block: tiktok, until: "{{ today_at('07:00') + timedelta(days=1) }}" }

# Two hours of YouTube a day for the "Kids" group, and 30 minutes more after chores
- action: local_firewalla.set_time_limit
  data: { target: Kids, limit: youtube, minutes: 120 }
- action: local_firewalla.add_extra_time
  data: { target: Kids, limit: youtube, minutes: 30 }
```

### How it maps to the box

Blocks are ordinary Firewalla rules, created the same way the app creates them, so the app shows them too:
category rules (`games`, `social`, `av`, `porn`, `gamble`, `violence`, `drugs`, `p2p`, `shopping`, `vpn`), app rules (`TLX-fw-<app>`), and
`mac` rules for Internet. Timed blocks carry `expire` and remove themselves. Toggles write the box's policy keys (`adblock`, `safeSearch`,
`family`, `doh`, `unbound`, `monitor`, `isolation`, `acl` + `aclTimer`). Turning a block off deletes the target's own rule. If the rule also
covers other groups or devices, only this one is taken off it and the others stay blocked. A block that comes from a wider scope shows as
*Group On*, *User On* (a group inside a user) or *Network On*, and is turned off there. A block with active hours shows as *Scheduled*; its
switch stays off, because the switch is for always-on and timed blocks.

Disturb rules use the box's own levels: `moderate` is the app's Annoying and `high` is Super Annoying (the box reads the limits from its cloud config). `custom` takes `rate_limit` (Mbps), `packet_loss` (%) and `delay` (ms). Example:

```yaml
action: local_firewalla.add_rule
data:
  action: disturb
  match: app
  value: tiktok
  scope: user_7
  name: Slow TikTok after 9
  disturb_level: high
  schedule: daily
  start: "21:00"
  end: "07:00"
```

Smart Queue and routes use the same `add_rule` service. Speed caps are in Mbps:

```yaml
action: local_firewalla.add_rule
data:
  action: qos
  match: category
  value: games
  priority: high
  traffic_direction: download
---
action: local_firewalla.add_rule
data:
  action: route
  match: internet
  target: Living room TV
  via: Office          # a VPN client or WAN, by name
  strict: true         # block while the VPN is down instead of falling back
```

Scan, Services and Device Active Protect:

```yaml
action: local_firewalla.scan
data:
  kind: vulnerabilities   # or open_ports, stop
---
action: local_firewalla.add_dns_override
data:
  domain: nas.home
  address: 192.168.1.20
```

Users and the data plan:

```yaml
action: local_firewalla.create_user
data:
  name: Kids
---
action: local_firewalla.set_user_devices
data:
  user: Kids
  devices: [Pixel-7-Pro, 192.168.1.40]
---
action: local_firewalla.set_data_plan
data:
  total_gb: 1000      # 1 TB
  reset_day: 1
```

Router/bridge Mode, Social Hour, Incognito Mode, Firewalla Web, the setup wizard and Wi-Fi Test stay in the Firewalla app: changing Mode from Home Assistant could cut the network off, and the others are either not settings or their format on the box is not confirmed yet.

The vulnerability scan reports the device, service, port and user name of each weak login. The password the box found is never stored in Home Assistant. Device Active Protect's Mode and Apply To, DNS over VPN and the RADIUS server stay in the Firewalla app for now.

The WireGuard and AmneziaWG server switches appear once the server is set up in the Firewalla app, on boxes that keep it in their network settings (Gold, Purple and newer models, not the Red and Blue series). The box only accepts its whole network settings back, so each switch reads them right before writing and changes nothing but that server's on/off flag. If the server's private key is missing from what the box sent, the switch stops with an error instead of writing, so existing client profiles keep working. Tick *WireGuard Server* and *AmneziaWG Server* under the toggles in the App controls options to get switch entities. The switch for OpenVPN is still named `vpn_server`.

Ad Block mode can only be switched after it has been set once in the Firewalla app, because the app writes the filter list names the first time.

Schedules are stored the way the app stores them: Every Day and Every Week are a `cronTime` (`M H * * days`, in the box's time zone)
plus a `duration` in seconds; One Time is `idleTs` (start; the rule waits paused until then) and `expireTs` (end), and the rule removes
itself afterwards. A scheduled block is its own rule, so it sits next to an always-on block instead of replacing it.

Example, a bedtime Internet block for a user on school nights:

```yaml
action: local_firewalla.add_rule
data:
  action: block
  match: internet
  target: areen
  schedule: weekly
  days: [sun, mon, tue, wed, thu]
  start: "22:00"
  end: "06:30"
```

Time limits are `app_block` rules with an `appTimeUsage` quota (`quota` minutes per `period` `0 0 * * *`, i.e. per day), exactly as the app
writes them. The box counts the minutes (`appTimeUsed`) and only blocks once the quota is used. Changing a limit, pausing it or giving extra
time (`extraQuota` until `extraQuotaUntilTs`, the next midnight in Home Assistant's time zone) updates that rule in place. A limit set on a
group shows on its devices as inherited; set the device's own limit to override it.

## Monitoring, rules, alarms and AI tools

All of this comes from Firewalla Local and works as before.

### Your data, native to Home Assistant

Everything is a standard Home Assistant entity, so it works with dashboards, automations, history and statistics, Assist, and the REST and
WebSocket APIs. That also makes Home Assistant the place your other tools read from: a Grafana chart, a wall display, a Node-RED flow or a
script on another machine can pull Firewalla data out of Home Assistant instead of each learning Firewalla's API. Most entities carry much
more than their state in their **attributes**; the [User Guide](docs/USER_GUIDE.md#rich-data-lives-in-entity-attributes) lists them.

### Rules and hosts

- **Rule switches and timed pauses:** turn your most-used box rules on and off, pause them for a while ("30 more minutes of gaming"), or
  delete them.
- **Host actions:** wake a host over the network, rename it, set or clear its DHCP reservation, and turn its online/offline notifications on
  and off.

### Alarms

- **Alarm entities:** a binary sensor and a count of active alarms, each with a per-category summary, plus a flag when the box's 50-alarm
  limit means the summary is partial.
- **Alarm triage:** read recent and archived alarms, archive or delete them, and add or remove silences. Anything that cannot be undone asks
  for confirmation and needs an administrator.
- **Blocks are rules:** blocking from an alarm creates an ordinary rule, so it shows up and is removed like any other rule.

### Presence and usage

- **Device trackers:** home/away `device_tracker` entities for the devices you pick in App controls.
- **Online sensors:** a connectivity sensor for each picked device, with its IP, network, group, usage, last activity and Wi-Fi details.
- **User usage:** a sensor for each picked user with today's Internet time, unique time, per-app usage and the user's devices.
- **App usage:** with *Add apps automatically* on, a sensor per app that a picked device or user uses, with today's minutes.

### The box, networks and Wi-Fi

- **The box:** system status, WAN IP details, uptime, memory and disk, each port's link and speed, the box's time zone and the latest speed
  test, plus a `Sync runtime` button that refreshes everything now.
- **Internet quality:** ping latency and packet loss per WAN from the box's own 15-minute samples.
- **Networks:** each LAN, VLAN, VPN and WAN as a binary sensor with its VLAN, ports, IPv4/IPv6, DHCP, host count and usage, including this
  month's WAN usage.
- **Wi-Fi (AP7):** each SSID as a binary sensor and a switch that pauses it; each access point as its own device with channel, power, mesh
  and client count.
- **Reports:** dozens of services return host records, network settings and usage, time usage, WAN data and events, and alarms, straight
  from the box.

### AI assistant and MCP

> Needs Home Assistant Core 2026.10 or newer. On older versions the integration works normally without the AI tools.

- **Ask your network questions** such as "how many hosts are online?" or "did my internet drop this week?". The integration registers its
  own MCP tools, which Home Assistant's [Model Context Protocol Server](https://www.home-assistant.io/integrations/mcp_server/) serves to
  any MCP client (Claude Desktop, ChatGPT, VS Code and others). Each box gets its own set of tools.
- **Five access levels.** *Off* registers nothing. The default, *Summary only*, answers with counts, network names and performance numbers,
  with no addresses, hardware IDs, user names or public IP. *Read only*, *Read and control* and *Full* add more, step by step.
- **Think before raising it.** Anything above *Summary only* sends real network details to whichever AI provider the assistant uses. Every
  control action needs an administrator, and pairing keys never appear in tool output.
- **A model of Firewalla comes with the tools**, so the assistant knows how rules, groups and time windows behave instead of guessing.
  See the [User Guide](docs/USER_GUIDE.md#the-domain-model-the-assistant-receives) and the [MCP tool reference](docs/MCP_TOOL_REFERENCE.md).

## Supported hardware

Developed on a Firewalla Gold and confirmed on Gold, Gold Plus, Gold SE and Purple, with Firewalla box software that has the local API.

## Security and privacy

Connecting anything to your firewall's management layer needs a lot of trust.

- **No account password is stored.** Pairing uses the same encrypted key exchange as the Firewalla app.
- **Removing the pairing in the Firewalla app may not cut access.** The box may hand out the same local credentials again, so do not count
  on that to revoke a copy that was already made.
- **Home Assistant becomes part of your firewall's attack surface.** If it is exposed or taken over, your rules and routing can be changed.
  Use two-factor sign-in, secure your remote access, and give admin rights only to people who need them.
- Report a security problem as described in [SECURITY.md](SECURITY.md).

This is for one home and its own network. It is not a tool for managing many sites; Firewalla's MSP service is for that.

## Documentation

- [User Guide](docs/USER_GUIDE.md): pairing, the options, every entity and service, troubleshooting
- [MCP tool reference](docs/MCP_TOOL_REFERENCE.md): the AI tools, one by one
- [Architecture](docs/ARCHITECTURE.md), [development standards](docs/DEVELOPMENT_STANDARDS.md),
  [quality scale](docs/QUALITY_REFERENCE.md), [rule model](docs/RULE_MODEL.md) and the
  [release checklist](docs/RELEASE_CHECKLIST.md), for contributors

## Contributing and support

- Bugs and ideas: [issues](https://github.com/mousawm/local-firewalla-ha/issues)
- Questions: [discussions](https://github.com/mousawm/local-firewalla-ha/discussions)
- Changes: [pull requests](https://github.com/mousawm/local-firewalla-ha/pulls); see [CONTRIBUTING.md](CONTRIBUTING.md)

This is not an official Firewalla integration or a Firewalla support channel.

## Credits

- **Firewalla Local**, the integration this one is built on, is by [@ccpk1](https://github.com/ccpk1) and its contributors:
  [ccpk1/firewalla-local-ha](https://github.com/ccpk1/firewalla-local-ha). If it helps you, consider supporting its author:

  [![Sponsor](https://img.shields.io/badge/Sponsor-%E2%9D%A4-pink?style=for-the-badge&logo=github)](https://github.com/sponsors/ccpk1)
  [![Buy Me A Coffee](https://img.shields.io/badge/Buy_Me_A_Coffee-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/ccpk1)

- **This version** was changed from Firewalla Local by [@mousawm](https://github.com/mousawm), starting in December 2026. It renames the
  integration to `local_firewalla` (Local Firewalla HA) and adds the app-style controls, time limits, schedules, the sidebar panel, the
  services listed above, and a new icon. The git history records every change and its date.
- **The icon and logo** are original artwork drawn by [`tools/brand/make_brand_images.py`](tools/brand/make_brand_images.py); they do not
  use Firewalla's logo. The logo text is set in DejaVu Sans.
- Firewalla is a trademark of Firewalla Inc. and Home Assistant is a trademark of its owner; both names are used here only to say what this
  works with.

## Disclaimer

This is an unofficial, community-made, open-source project. **It is provided "as is", without warranty of any kind**, as the GPL-3.0
license says. You use it at your own risk. Nobody who made it is liable for network lockouts, security breaches, Internet outages, data loss
or any other damage. Keep a backup of your Home Assistant configuration, and check your box's rules now and then.

## License

Local Firewalla HA is free software, licensed under the [GNU General Public License v3.0](LICENSE), the same license as Firewalla Local.

- Original work: Copyright (C) 2026 ccpk1 and the Firewalla Local contributors.
- Changes in this version: Copyright (C) 2026 mousawm.

You may use, study, share and change it. If you share it, changed or not, you must keep it under GPL-3.0, include the [LICENSE](LICENSE)
file and these notices, say what you changed, and make the source code available. See the [LICENSE](LICENSE) for the full terms.
