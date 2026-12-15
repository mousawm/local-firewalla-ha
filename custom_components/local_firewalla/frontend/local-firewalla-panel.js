/*
 * Local Firewalla HA - sidebar panel.
 *
 * A Home Assistant panel laid out like the Firewalla app: a left menu, device /
 * group / user lists, and target pages with the app's round block tiles, the
 * "Block For ..." sheet and the protection toggles. It talks to Home Assistant
 * only through the integration's websocket commands.
 *
 * No build step: plain custom elements, so the file is served as is.
 */

const DOMAIN = "local_firewalla";
const POLL_MS = 15000;

const KIND_LABEL = {
  box: "Box",
  network: "Network",
  group: "Group",
  user: "User",
  device: "Device",
};

const APP_ICONS = {
  amazon_prime: "mdi:filmstrip-box",
  discord: "mdi:forum",
  disney: "mdi:movie-star-outline",
  facebook: "mdi:facebook",
  fortnite: "mdi:gamepad-variant",
  instagram: "mdi:instagram",
  minecraft: "mdi:minecraft",
  netflix: "mdi:netflix",
  pinterest: "mdi:pinterest",
  reddit: "mdi:reddit",
  roblox: "mdi:gamepad-square",
  snapchat: "mdi:snapchat",
  spotify: "mdi:spotify",
  steam: "mdi:steam",
  telegram: "mdi:send",
  tiktok: "mdi:music-note",
  twitch: "mdi:twitch",
  twitter: "mdi:twitter",
  whatsapp: "mdi:whatsapp",
  youtube: "mdi:youtube",
};

const DEVICE_ICONS = {
  phone: "mdi:cellphone",
  tablet: "mdi:tablet",
  computer: "mdi:laptop",
  desktop: "mdi:desktop-tower-monitor",
  tv: "mdi:television",
  camera: "mdi:cctv",
  printer: "mdi:printer",
  speaker: "mdi:speaker",
  server: "mdi:server",
  nas: "mdi:nas",
  router: "mdi:router-wireless",
  game: "mdi:controller",
  watch: "mdi:watch",
};

const STYLE = `
  :host {
    --fw-bg: #000;
    --fw-panel: #0c0c0e;
    --fw-card: #1c1c1e;
    --fw-card-2: #26262a;
    --fw-line: #2c2c30;
    --fw-text: #f5f5f7;
    --fw-dim: #9a9aa0;
    --fw-blue: #1f7cf6;
    --fw-blue-soft: rgba(31, 124, 246, 0.16);
    --fw-red: #e5484d;
    --fw-green: #30c463;
    --fw-orange: #ff9f0a;
    --fw-circle: #3a3a3e;
    --fw-radius: 16px;
    display: block;
    height: 100%;
    background: var(--fw-bg);
    color: var(--fw-text);
    font-family: Roboto, "Segoe UI", system-ui, -apple-system, sans-serif;
    -webkit-font-smoothing: antialiased;
  }
  * { box-sizing: border-box; }
  button { font: inherit; color: inherit; }
  .shell { display: flex; height: 100%; }

  /* ---- left menu (the app's drawer) ---- */
  nav {
    width: 260px; flex: none; background: var(--fw-bg);
    padding: 12px 8px 24px; overflow-y: auto;
  }
  .brand { display: flex; align-items: center; gap: 14px; padding: 10px 16px 18px; }
  .brand ha-icon { color: var(--fw-text); --mdc-icon-size: 28px; }
  .brand .name { font-weight: 600; font-size: 18px; }
  .nav-section { color: var(--fw-dim); font-size: 14px; padding: 18px 26px 8px; }
  .nav-item {
    display: flex; align-items: center; gap: 22px; width: 100%;
    border: 0; background: none; padding: 13px 22px; border-radius: 26px;
    cursor: pointer; text-align: left; font-size: 16px;
  }
  .nav-item ha-icon { --mdc-icon-size: 24px; color: var(--fw-text); }
  .nav-item:hover { background: #121216; }
  .nav-item.active { background: #0e1a30; color: var(--fw-blue); font-weight: 600; }
  .nav-item.active ha-icon { color: var(--fw-blue); }

  /* ---- main column ---- */
  main { flex: 1; min-width: 0; overflow-y: auto; background: var(--fw-bg); }
  .topbar {
    position: sticky; top: 0; z-index: 3; display: grid;
    grid-template-columns: 56px 1fr 56px; align-items: center;
    height: 64px; padding: 0 8px; background: rgba(0,0,0,0.92);
    backdrop-filter: blur(8px);
  }
  .topbar h1 { margin: 0; text-align: center; font-size: 20px; font-weight: 600; }
  .topbar .badge {
    display: inline-block; margin-left: 6px; padding: 1px 7px; border-radius: 8px;
    background: var(--fw-red); font-size: 12px; font-weight: 600; vertical-align: 3px;
  }
  .icon-btn {
    width: 44px; height: 44px; border-radius: 22px; border: 0; background: none;
    display: grid; place-items: center; cursor: pointer;
  }
  .icon-btn:hover { background: #17171b; }
  .content { max-width: 720px; margin: 0 auto; padding: 4px 16px 48px; }

  .card {
    background: var(--fw-card); border-radius: var(--fw-radius);
    margin: 0 0 16px; overflow: hidden;
  }
  .card-title {
    display: flex; justify-content: space-between; align-items: center;
    padding: 18px 20px 6px; color: var(--fw-dim); font-size: 15px;
  }
  .stats { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; padding: 18px 8px; }
  .stat { padding: 0 16px; border-left: 1px solid var(--fw-line); }
  .stat:first-child { border-left: 0; }
  .stat .label { color: var(--fw-dim); font-size: 15px; }
  .stat .value { font-size: 26px; font-weight: 500; margin-top: 6px; }
  .stat .value.green { color: var(--fw-green); }
  .stat .value.red { color: var(--fw-red); }

  /* ---- segmented tabs (Networks | Groups | Users | All) ---- */
  .segments {
    display: grid; grid-auto-flow: column; grid-auto-columns: 1fr;
    background: var(--fw-card); border-radius: 12px; padding: 4px; margin: 0 0 16px;
  }
  .segments button {
    border: 0; background: none; padding: 9px 6px; border-radius: 9px; cursor: pointer;
    color: var(--fw-dim); font-size: 15px;
  }
  .segments button.on { background: var(--fw-card-2); color: var(--fw-text); font-weight: 600; }

  .search {
    display: flex; align-items: center; gap: 10px; background: var(--fw-card);
    border-radius: 12px; padding: 10px 14px; margin: 0 0 16px;
  }
  .search input {
    flex: 1; background: none; border: 0; outline: 0; color: var(--fw-text); font-size: 16px;
  }

  /* ---- list rows ---- */
  .row {
    display: flex; align-items: center; gap: 16px; width: 100%; border: 0;
    background: none; padding: 14px 20px; cursor: pointer; text-align: left;
    border-top: 1px solid var(--fw-line);
  }
  .card > .row:first-child, .card > .card-title + .row { border-top: 0; }
  .row:hover { background: #222226; }
  .row.static { cursor: default; }
  .row.static:hover { background: none; }
  .more-btn[disabled] { opacity: .5; cursor: default; }
  .more-btn.red { color: var(--fw-red); }
  .row .ico {
    width: 40px; height: 40px; border-radius: 20px; background: var(--fw-card-2);
    display: grid; place-items: center; flex: none;
  }
  .row .ico ha-icon { --mdc-icon-size: 22px; }
  .row .main { flex: 1; min-width: 0; }
  .row .title { font-size: 17px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .row .sub { color: var(--fw-dim); font-size: 14px; margin-top: 3px; }
  .row .sub .on { color: var(--fw-green); }
  .row .side { color: var(--fw-dim); font-size: 14px; text-align: right; }
  .row .chev { color: var(--fw-dim); --mdc-icon-size: 22px; }
  .pill {
    display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 12px;
    background: var(--fw-blue-soft); color: var(--fw-blue); margin-left: 6px;
  }
  .pill.red { background: rgba(229,72,77,0.16); color: var(--fw-red); }

  /* ---- the round tiles ---- */
  .tiles {
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 18px 6px;
    padding: 20px 8px 22px;
  }
  .tile {
    display: flex; flex-direction: column; align-items: center; gap: 8px;
    border: 0; background: none; cursor: pointer; padding: 0; position: relative;
  }
  .circle {
    width: 64px; height: 64px; border-radius: 50%; background: var(--fw-circle);
    display: grid; place-items: center; transition: background 0.15s, transform 0.1s;
  }
  .circle ha-icon { --mdc-icon-size: 30px; color: #fff; }
  .tile:active .circle { transform: scale(0.94); }
  .tile.on .circle { background: var(--fw-blue); }
  .tile.timed .circle { background: var(--fw-orange); }
  .tile.inherited .circle { background: #23407a; }
  .tile .t-label { font-size: 14px; font-weight: 600; text-align: center; line-height: 1.15; }
  .tile .t-state { font-size: 13px; color: #d6d6da; margin-top: -4px; }
  .tile .beta {
    position: absolute; top: -6px; left: 50%; margin-left: 6px; background: var(--fw-red);
    color: #fff; font-size: 11px; font-weight: 600; padding: 1px 6px; border-radius: 8px;
  }
  .more-btn {
    width: 100%; border: 0; background: none; padding: 12px; color: var(--fw-blue);
    cursor: pointer; border-top: 1px solid var(--fw-line); font-size: 15px;
  }

  /* ---- switch rows ---- */
  .switch-row {
    display: flex; align-items: center; gap: 14px; padding: 14px 20px;
    border-top: 1px solid var(--fw-line);
  }
  .switch-row:first-child { border-top: 0; }
  .switch-row ha-icon { color: var(--fw-blue); --mdc-icon-size: 26px; }
  .switch-row .main { flex: 1; }
  .switch-row .title { font-size: 17px; }
  .switch-row .sub { color: var(--fw-dim); font-size: 13px; margin-top: 3px; line-height: 1.35; }
  .toggle {
    width: 52px; height: 32px; border-radius: 16px; background: #3a3a3e; border: 0;
    position: relative; cursor: pointer; flex: none; transition: background 0.15s;
  }
  .toggle::after {
    content: ""; position: absolute; top: 3px; left: 3px; width: 26px; height: 26px;
    border-radius: 50%; background: #e9e9ec; transition: left 0.15s;
  }
  .toggle.on { background: var(--fw-blue); }
  .toggle.on::after { left: 23px; }
  .kv { display: flex; justify-content: space-between; gap: 12px; padding: 14px 20px;
        border-top: 1px solid var(--fw-line); font-size: 16px; }
  .kv:first-child { border-top: 0; }
  .kv .k { color: var(--fw-text); }
  .kv .v { color: var(--fw-dim); text-align: right; word-break: break-all; }

  /* ---- time limits ---- */
  .limit-row {
    display: flex; align-items: center; gap: 14px; padding: 14px 20px; width: 100%;
    border: 0; border-top: 1px solid var(--fw-line); background: none; color: inherit;
    cursor: pointer; text-align: left; font: inherit;
  }
  .limit-row:first-of-type { border-top: 0; }
  .limit-row:hover { background: #26262a; }
  .limit-row > ha-icon { color: var(--fw-blue); --mdc-icon-size: 26px; }
  .limit-row .main { flex: 1; min-width: 0; }
  .limit-row .title { font-size: 17px; }
  .limit-row .sub { color: var(--fw-dim); font-size: 13px; margin-top: 3px; }
  .limit-row .sub.red { color: var(--fw-red); }
  .bar { height: 6px; border-radius: 3px; background: #3a3a3e; margin-top: 8px; overflow: hidden; }
  .bar > i { display: block; height: 100%; background: var(--fw-blue); border-radius: 3px; }
  .bar.red > i { background: var(--fw-red); }
  .bar.paused > i { background: #6b6b70; }
  .pick-list { max-height: 50vh; overflow-y: auto; }

  .note { color: var(--fw-dim); font-size: 13px; padding: 0 6px 16px; line-height: 1.4; }
  .empty { color: var(--fw-dim); text-align: center; padding: 28px 16px; }

  /* ---- events ---- */
  .event { display: flex; gap: 14px; padding: 14px 20px; border-top: 1px solid var(--fw-line); }
  .event:first-child { border-top: 0; }
  .event ha-icon { color: var(--fw-orange); --mdc-icon-size: 22px; margin-top: 2px; }
  .event .title { font-size: 16px; font-weight: 600; }
  .event .sub { color: var(--fw-dim); font-size: 14px; margin-top: 3px; }

  /* ---- bottom sheet (the "Block For ..." dialog) ---- */
  .scrim {
    position: fixed; inset: 0; background: rgba(0,0,0,0.6); z-index: 10;
    display: flex; align-items: center; justify-content: center; padding: 16px;
  }
  .sheet {
    width: min(560px, 100%); background: var(--fw-card); border-radius: 18px;
    overflow: hidden; box-shadow: 0 12px 40px rgba(0,0,0,0.6);
  }
  .sheet-head {
    display: flex; align-items: flex-start; gap: 16px; padding: 22px 22px 20px;
    background: var(--fw-card-2);
  }
  .sheet-head ha-icon.lead { color: var(--fw-blue); --mdc-icon-size: 30px; }
  .sheet-head .main { flex: 1; }
  .sheet-head .title { font-size: 19px; font-weight: 600; }
  .sheet-head .sub { margin-top: 6px; font-size: 15px; color: #d6d6da; }
  .sheet-body { padding: 18px 14px 22px; display: flex; flex-direction: column; gap: 14px; }
  .group-btns { background: var(--fw-card-2); border-radius: 12px; overflow: hidden; }
  .sheet-btn {
    display: block; width: 100%; border: 0; background: none; cursor: pointer;
    padding: 17px; color: var(--fw-blue); font-size: 18px; font-weight: 600;
    border-top: 1px solid var(--fw-line);
  }
  .group-btns .sheet-btn:first-child { border-top: 0; }
  .sheet-btn.solo { background: var(--fw-card-2); border-radius: 12px; border-top: 0; }
  .sheet-btn.red { color: var(--fw-red); }
  .sheet-btn:hover { background: #303036; }
  .picker { display: flex; flex-direction: column; gap: 12px; padding: 4px 6px; }
  .picker label { color: var(--fw-dim); font-size: 14px; }
  .picker input, .picker select {
    background: var(--fw-card-2); color: var(--fw-text); border: 1px solid var(--fw-line);
    border-radius: 10px; padding: 12px; font-size: 16px; color-scheme: dark;
  }
  .chips { display: flex; flex-wrap: wrap; gap: 8px; }
  .chip {
    border: 1px solid var(--fw-line); background: var(--fw-card-2); border-radius: 18px;
    padding: 8px 14px; cursor: pointer; font-size: 14px;
  }
  .chip.on { border-color: var(--fw-blue); color: var(--fw-blue); }
  .row .ico.allow { color: var(--fw-green); }
  .row .ico.block { color: var(--fw-red); }
  .row.paused .title, .row.paused .ico { opacity: 0.55; }
  .pill.green { background: rgba(48,164,108,0.16); color: var(--fw-green); }
  .pill.yellow { background: rgba(245,183,0,0.16); color: #f5b700; }
  .row .ico.disturb { color: #f5b700; }
  .row .ico.qos, .row .ico.route { color: var(--fw-blue); }
  .knob-row { display: flex; align-items: center; gap: 14px; padding: 14px 20px; border-top: 1px solid var(--fw-line); width: 100%;
    background: none; border-left: 0; border-right: 0; border-bottom: 0; color: inherit; font: inherit; text-align: left; cursor: pointer; }
  .knob-row .main { flex: 1; min-width: 0; }
  .knob-row .title { font-size: 17px; }
  .knob-row .sub { color: var(--fw-dim); font-size: 14px; margin-top: 3px; }
  .knob { width: 46px; height: 28px; border-radius: 14px; background: #3a3a40; position: relative; flex: none; transition: background .15s; }
  .knob::after { content: ""; position: absolute; top: 3px; left: 3px; width: 22px; height: 22px; border-radius: 50%; background: #fff; transition: left .15s; }
  .knob.on { background: var(--fw-blue); }
  .knob.on::after { left: 21px; }
  label.check { display: flex; gap: 10px; align-items: flex-start; color: var(--fw-dim); font-size: 14px; margin-top: 12px; }
  label.check input { width: 18px; height: 18px; margin: 1px 0 0; flex: none; }
  .card-desc { color: var(--fw-dim); font-size: 14px; padding: 0 20px 10px; }
  .picker textarea {
    background: var(--fw-card-2); color: var(--fw-text); border: 1px solid var(--fw-line);
    border-radius: 10px; padding: 10px 12px; font: inherit; min-height: 64px; resize: vertical;
  }
  .two { display: flex; gap: 10px; }
  .two > * { flex: 1; min-width: 0; }
  .two input { width: 100%; box-sizing: border-box; }
  .scope-title { color: var(--fw-dim); font-size: 14px; padding: 14px 20px 4px; text-transform: uppercase; letter-spacing: 0.04em; }

  .toast {
    position: fixed; left: 50%; bottom: 24px; transform: translateX(-50%);
    background: #2c2c30; color: var(--fw-text); padding: 12px 18px; border-radius: 12px;
    z-index: 20; box-shadow: 0 6px 20px rgba(0,0,0,0.5); font-size: 15px;
    max-width: calc(100% - 32px);
  }
  .toast.err { background: #4a1416; }
  .busy { opacity: 0.55; pointer-events: none; }

  @media (max-width: 860px) {
    nav { display: none; }
    .tiles { gap: 16px 2px; }
    .circle { width: 58px; height: 58px; }
  }
`;

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

function timeLeft(ts) {
  if (!ts) return "";
  const secs = Math.max(0, Math.round(ts - Date.now() / 1000));
  if (secs < 60) return "<1m";
  const m = Math.floor(secs / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h ${m % 60}m`;
  return `${Math.floor(h / 24)}d`;
}

function clock(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const today = new Date();
  const sameDay = d.toDateString() === today.toDateString();
  const t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return sameDay ? t : `${d.toLocaleDateString([], { month: "short", day: "numeric" })} ${t}`;
}

function mins(m) {
  const n = Math.max(0, Math.round(Number(m) || 0));
  if (n < 60) return `${n} min`;
  const h = Math.floor(n / 60);
  return n % 60 ? `${h} h ${n % 60} min` : `${h} h`;
}

function ago(ts) {
  if (!ts) return "";
  const secs = Math.round(Date.now() / 1000 - ts);
  if (secs < 90) return "just now";
  const m = Math.round(secs / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h}h ago`;
  return `${Math.round(h / 24)}d ago`;
}

function deviceIcon(type) {
  const t = String(type || "").toLowerCase();
  for (const [key, icon] of Object.entries(DEVICE_ICONS)) {
    if (t.includes(key)) return icon;
  }
  return "mdi:devices";
}

class LocalFirewallaPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._state = null;
    this._boxIndex = 0;
    this._view = { page: "home" };
    this._history = [];
    this._segment = "groups";
    this._query = "";
    this._sheet = null;
    this._toast = null;
    this._busy = false;
    this._showMore = false;
    this._timer = null;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._load();
  }

  get hass() {
    return this._hass;
  }

  set narrow(value) {
    this._narrow = value;
    if (this._state) this._render();
  }

  connectedCallback() {
    this._timer = setInterval(() => {
      if (!document.hidden && !this._sheet && !this.shadowRoot.activeElement) this._load(true);
    }, POLL_MS);
    if (this._hass) this._load();
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  // ---- data -------------------------------------------------------------

  async _load(quiet = false) {
    if (!this._hass) return;
    try {
      this._state = await this._hass.callWS({ type: `${DOMAIN}/controls/state` });
      this._error = null;
    } catch (err) {
      this._error = err?.message || String(err);
    }
    if (!quiet || !this._sheet) this._render();
  }

  get _box() {
    const boxes = this._state?.boxes || [];
    return boxes[Math.min(this._boxIndex, boxes.length - 1)] || null;
  }

  _target(key) {
    return this._box?.targets.find((t) => t.key === key) || null;
  }

  async _call(payload, okText) {
    this._busy = true;
    this._render();
    try {
      await this._hass.callWS({ entry_id: this._box.entry_id, ...payload });
      this._flash(okText);
      await this._load(true);
    } catch (err) {
      this._flash(err?.message || String(err), true);
    } finally {
      this._busy = false;
      this._render();
    }
  }

  _flash(text, isError = false) {
    this._toast = { text, isError };
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => {
      this._toast = null;
      this._render();
    }, 3200);
  }

  // ---- navigation ---------------------------------------------------------

  _go(view) {
    this._history.push(this._view);
    this._view = view;
    this._showMore = false;
    this._render();
    this.shadowRoot.querySelector("main")?.scrollTo(0, 0);
  }

  _back() {
    this._view = this._history.pop() || { page: "home" };
    this._render();
  }

  _home(page) {
    this._history = [];
    this._view = { page };
    this._render();
  }

  // ---- rendering ----------------------------------------------------------

  _render() {
    const root = this.shadowRoot;
    const box = this._box;
    let body;
    let title = "Firewalla";
    let back = false;

    if (this._error && !box) {
      body = `<div class="card"><div class="empty">Could not load Firewalla data: ${esc(this._error)}</div></div>`;
    } else if (!this._state) {
      body = `<div class="empty">Loading…</div>`;
    } else if (!box) {
      body = `<div class="card"><div class="empty">No Firewalla box is set up. Add the Local Firewalla HA integration first.</div></div>`;
    } else {
      const v = this._view;
      if (v.page === "target") {
        const t = this._target(v.key);
        title = t ? t.name : "Not found";
        back = true;
        body = t ? this._targetPage(t) : `<div class="empty">This item is not on the box any more.</div>`;
      } else if (v.page === "devices") {
        title = "Devices";
        body = this._devicesPage();
      } else if (v.page === "alarms") {
        title = "Alarms";
        body = this._alarmsPage();
      } else if (v.page === "rules") {
        title = `Rules (${(box.rules || []).length})`;
        body = this._rulesPage();
      } else if (v.page === "controls") {
        title = "Controls";
        body = this._controlsPage();
      } else if (v.page === "network") {
        title = "Network";
        body = this._networkPage();
      } else if (v.page === "users") {
        title = "Users";
        body = this._usersPage();
      } else if (v.page === "features") {
        title = "All Features";
        body = this._featuresPage();
      } else if (v.page === "scan") {
        title = "Scan";
        body = this._scanPage();
      } else if (v.page === "services") {
        title = "Services";
        body = this._servicesPage();
      } else if (v.page === "box") {
        title = "Protect";
        const boxT = box.targets.find((t) => t.kind === "box");
        body = this._dapCard(boxT) + this._targetPage(boxT);
      } else {
        body = this._homePage();
      }
    }

    const nav = (page, icon, label) => `
      <button class="nav-item ${this._view.page === page || (page === "devices" && this._view.page === "target") ? "active" : ""}" data-nav="${page}">
        <ha-icon icon="${icon}"></ha-icon><span>${label}</span>
      </button>`;

    root.innerHTML = `
      <style>${STYLE}</style>
      <div class="shell">
        <nav>
          <div class="brand"><ha-icon icon="mdi:wall-fire"></ha-icon><span class="name">${esc(box?.title || "Firewalla")}</span></div>
          ${nav("home", "mdi:home", "Home")}
          ${nav("devices", "mdi:devices", "Devices")}
          ${nav("alarms", "mdi:bell", "Alarms")}
          ${nav("rules", "mdi:shield-check-outline", "Rules")}
          <div class="nav-section">Features</div>
          ${nav("box", "mdi:shield-half-full", "Protect")}
          ${nav("controls", "mdi:tune-variant", "Controls")}
          ${nav("network", "mdi:router-network", "Network")}
          ${nav("scan", "mdi:radar", "Scan")}
          ${nav("services", "mdi:server-network", "Services")}
          ${nav("users", "mdi:account-multiple", "Users")}
          ${nav("features", "mdi:plus-circle-outline", "All Features")}
        </nav>
        <main class="${this._busy ? "busy" : ""}">
          <div class="topbar">
            ${back
              ? `<button class="icon-btn" data-act="back" title="Back"><ha-icon icon="mdi:chevron-left"></ha-icon></button>`
              : `<button class="icon-btn" data-act="menu" title="Menu"><ha-icon icon="mdi:menu"></ha-icon></button>`}
            <h1>${esc(title)}${this._view.page === "home" ? '<span class="badge">Local</span>' : ""}</h1>
            <button class="icon-btn" data-act="refresh" title="Refresh"><ha-icon icon="mdi:refresh"></ha-icon></button>
          </div>
          ${this._narrow ? this._mobileTabs() : ""}
          <div class="content">${body}</div>
        </main>
      </div>
      ${this._sheet ? this._sheetHtml() : ""}
      ${this._toast ? `<div class="toast ${this._toast.isError ? "err" : ""}">${esc(this._toast.text)}</div>` : ""}
    `;
    this._bind();
  }

  _mobileTabs() {
    const tab = (page, label) =>
      `<button class="${this._view.page === page ? "on" : ""}" data-nav="${page}">${label}</button>`;
    return `<div class="content" style="padding-bottom:0"><div class="segments">
      ${tab("home", "Home")}${tab("devices", "Devices")}${tab("alarms", "Alarms")}${tab("rules", "Rules")}${tab("box", "Protect")}${tab("controls", "Controls")}${tab("network", "Network")}${tab("scan", "Scan")}${tab("services", "Services")}${tab("users", "Users")}${tab("features", "More")}
    </div></div>`;
  }

  _homePage() {
    const box = this._box;
    const s = box.summary;
    const boxTarget = box.targets.find((t) => t.kind === "box");
    const blockedNow = box.targets.filter(
      (t) => t.kind !== "box" && (Object.values(t.tiles).some((x) => x.blocked && !x.inherited) ||
        Object.values(t.apps).some((x) => x.blocked && !x.inherited)),
    );
    const alarms = (box.alarms || []).slice(0, 4);
    return `
      <div class="card">
        <div class="stats">
          <div class="stat"><div class="label">Devices</div><div class="value">${s.devices}</div></div>
          <div class="stat"><div class="label">Online</div><div class="value green">${s.online}</div></div>
          <div class="stat"><div class="label">Alarms</div><div class="value ${s.active_alarms ? "red" : ""}">${s.active_alarms}</div></div>
          <div class="stat"><div class="label">Rules</div><div class="value">${s.rules}</div></div>
        </div>
      </div>

      ${boxTarget ? `
      <div class="card">
        <div class="card-title"><span>Network-wide protection</span></div>
        ${this._toggleCircles(boxTarget)}
      </div>` : ""}

      <div class="card">
        <div class="card-title"><span>Blocked right now</span></div>
        ${blockedNow.length ? blockedNow.map((t) => this._blockedRow(t)).join("") :
          `<div class="empty">Nothing is blocked. Open a device, group or user to block something.</div>`}
      </div>

      <div class="card">
        <div class="card-title"><span>Latest alarms</span>
          <button class="icon-btn" data-nav="alarms" title="All alarms"><ha-icon icon="mdi:chevron-right"></ha-icon></button>
        </div>
        ${alarms.length ? alarms.map((a) => this._alarmRow(a)).join("") : `<div class="empty">No alarms.</div>`}
      </div>
      <div class="note">Updated ${esc(ago(box.updated_at))}. Changes go straight to your box over the local network.</div>
    `;
  }

  _blockedRow(t) {
    const cat = this._state.catalog;
    const tileLabel = Object.fromEntries(cat.tiles.map((x) => [x.key, x.label]));
    const parts = [];
    for (const [k, st] of Object.entries(t.tiles)) {
      if (st.blocked && !st.inherited) parts.push(`${tileLabel[k] || k}${st.ends_at ? ` (${timeLeft(st.ends_at)})` : ""}`);
    }
    for (const [k, st] of Object.entries(t.apps)) {
      if (st.blocked && !st.inherited) parts.push(`${this._box.apps[k] || k}${st.ends_at ? ` (${timeLeft(st.ends_at)})` : ""}`);
    }
    return `
      <button class="row" data-open="${esc(t.key)}">
        <div class="ico"><ha-icon icon="${this._kindIcon(t)}"></ha-icon></div>
        <div class="main"><div class="title">${esc(t.name)}</div>
          <div class="sub">${esc(parts.join(" · "))}</div></div>
        <ha-icon class="chev" icon="mdi:chevron-right"></ha-icon>
      </button>`;
  }

  _kindIcon(t) {
    if (t.kind === "device") return deviceIcon(t.device_type);
    if (t.kind === "group") return "mdi:folder-account-outline";
    if (t.kind === "user") return "mdi:account";
    if (t.kind === "network") return "mdi:lan";
    return "mdi:wall-fire";
  }

  _devicesPage() {
    const box = this._box;
    const s = box.summary;
    const seg = (key, label) =>
      `<button class="${this._segment === key ? "on" : ""}" data-seg="${key}">${label}</button>`;
    const kindMap = { networks: "network", groups: "group", users: "user", all: "device" };
    const q = this._query.trim().toLowerCase();
    const list = box.targets
      .filter((t) => t.kind === kindMap[this._segment])
      .filter((t) => !q || t.name.toLowerCase().includes(q) || (t.ip || "").includes(q) || (t.mac || "").toLowerCase().includes(q))
      .sort((a, b) => (this._segment === "all" ? (b.online - a.online) : 0) || a.name.localeCompare(b.name));
    return `
      <div class="card"><div class="stats">
        <div class="stat"><div class="label">Local Devices</div><div class="value">${s.devices}</div></div>
        <div class="stat"><div class="label">Online</div><div class="value">${s.online}</div></div>
        <div class="stat"><div class="label">Offline</div><div class="value">${s.offline}</div></div>
      </div></div>
      <div class="segments">${seg("networks", "Networks")}${seg("groups", "Groups")}${seg("users", "Users")}${seg("all", "All")}</div>
      <div class="search"><ha-icon icon="mdi:magnify"></ha-icon>
        <input id="q" placeholder="Search name, IP or MAC" value="${esc(this._query)}"></div>
      <div class="card">
        ${list.length ? list.map((t) => this._listRow(t)).join("") : `<div class="empty">Nothing here.</div>`}
      </div>`;
  }

  _listRow(t) {
    const blocked = Object.values(t.tiles).filter((x) => x.blocked).length +
      Object.values(t.apps).filter((x) => x.blocked).length;
    let sub;
    if (t.kind === "device") {
      const status = t.online ? `<span class="on">Online</span>` : `Offline${t.last_active_at ? ` · ${esc(ago(t.last_active_at))}` : ""}`;
      sub = `${esc(t.ip || t.mac || "")} · ${status}`;
    } else {
      const n = t.member_count || 0;
      sub = `${n} Device${n === 1 ? "" : "s"}`;
    }
    const side = t.kind === "device" && t.groups.length ? esc(t.groups[0]) : "";
    return `
      <button class="row" data-open="${esc(t.key)}">
        <div class="ico"><ha-icon icon="${this._kindIcon(t)}"></ha-icon></div>
        <div class="main"><div class="title">${esc(t.name)}${blocked ? `<span class="pill red">${blocked} blocked</span>` : ""}${t.toggles.emergency_access ? '<span class="pill">Emergency</span>' : ""}</div>
          <div class="sub">${sub}</div></div>
        <div class="side">${side}</div>
        <ha-icon class="chev" icon="mdi:chevron-right"></ha-icon>
      </button>`;
  }

  _targetPage(t) {
    if (!t) return `<div class="empty">Not available.</div>`;
    const cat = this._state.catalog;
    const tiles = cat.tiles.filter((x) => x.key in t.tiles);
    const primary = tiles.filter((x) => x.primary);
    const extra = tiles.filter((x) => !x.primary);
    const shown = this._showMore ? tiles : primary;
    const appIds = Object.keys(t.apps);
    const blockedApps = appIds.filter((a) => t.apps[a].blocked);
    const appOrder = [...blockedApps, ...appIds.filter((a) => !t.apps[a].blocked)];
    const appsShown = this._showMore ? appOrder : appOrder.slice(0, 8);

    const header = t.kind === "box" ? "" : `
      <div class="card"><div class="stats">
        ${t.kind === "device"
          ? `<div class="stat"><div class="label">Status</div><div class="value ${t.online ? "green" : ""}">${t.online ? "Online" : "Offline"}</div></div>
             <div class="stat"><div class="label">Last seen</div><div class="value" style="font-size:20px">${esc(t.online ? "Now" : ago(t.last_active_at) || "—")}</div></div>`
          : `<div class="stat"><div class="label">${KIND_LABEL[t.kind]}</div><div class="value">${t.member_count || 0}</div><div class="label">Devices</div></div>`}
        <div class="stat"><div class="label">Blocked</div><div class="value ${blockedApps.length || Object.values(t.tiles).some((x) => x.blocked) ? "red" : ""}">${Object.values(t.tiles).filter((x) => x.blocked).length + blockedApps.length}</div></div>
      </div></div>`;

    const timerKey = t.timer || "always";
    const timerLabel = (cat.timers.find((x) => x.key === timerKey) || {}).label || "Always";

    return `
      ${header}
      <div class="card">
        <div class="card-title"><span>Apps</span></div>
        <div class="tiles">${appsShown.map((id) => this._appTile(t, id)).join("")}</div>
        ${appOrder.length > 8 ? `<button class="more-btn" data-act="more">${this._showMore ? "Show less" : `More apps (${appOrder.length - 8})`}</button>` : ""}
      </div>

      <div class="card">
        <div class="tiles">${shown.map((x) => this._blockTile(t, x)).join("")}</div>
        ${extra.length ? `<button class="more-btn" data-act="more">${this._showMore ? "Show less" : "More"}</button>` : ""}
      </div>

      ${this._limitsCard(t)}

      ${this._rulesCard(t)}

      ${this._vpnRow(t)}
      ${this._dapRow(t)}
      ${this._userManage(t)}

      <div class="card">
        ${this._toggleCircles(t)}
        ${this._switchRows(t)}
      </div>

      ${t.kind === "device" ? `
      <div class="card">
        <div class="kv"><span class="k">IP Address</span><span class="v">${esc(t.ip || "—")}</span></div>
        <div class="kv"><span class="k">MAC Address</span><span class="v">${esc(t.mac || "—")}</span></div>
        <div class="kv"><span class="k">Device Type</span><span class="v">${esc(t.device_type || "—")}</span></div>
        <div class="kv"><span class="k">Groups</span><span class="v">${esc(t.groups.join(", ") || "—")}</span></div>
      </div>` : ""}
      <div class="note">Home Assistant's "Block timer" for ${esc(t.name)} is <b>${esc(timerLabel)}</b>; it decides how long a block switched on from an automation lasts. Tiles on this page ask each time.</div>
    `;
  }

  // ---- time limits ----------------------------------------------------------

  _limitLabel(key) {
    if (key === "internet") return "Internet";
    return key.split("+").map((id) => this._box.apps[id] || id).join(" + ");
  }

  _limitIcon(key) {
    return key === "internet" ? "mdi:web-clock" : (APP_ICONS[key] || "mdi:timer-sand");
  }

  _limitsCard(t) {
    if (!t.time_limits) return "";
    const keys = Object.keys(t.time_limits).sort((a, b) =>
      a === "internet" ? -1 : b === "internet" ? 1 : this._limitLabel(a).localeCompare(this._limitLabel(b)));
    const rows = keys.map((key) => this._limitRow(t, key, t.time_limits[key])).join("");
    return `
      <div class="card">
        <div class="card-title"><span>Time Limits</span></div>
        ${rows || `<div class="note" style="padding:0 20px 6px">No daily limits. A limit lets ${esc(t.name)} use the Internet or an app for a set time each day, then blocks it until midnight.</div>`}
        <button class="more-btn" data-limit-add="1" data-target="${esc(t.key)}">Add Time Limit</button>
      </div>`;
  }

  _limitRow(t, key, lim) {
    const allowed = lim.quota + (lim.extra || 0);
    const pct = allowed ? Math.min(100, Math.round((lim.used / allowed) * 100)) : 100;
    let sub = `${mins(lim.used)} of ${mins(allowed)} used today · ${mins(lim.remaining)} left`;
    let cls = "";
    if (lim.paused) { sub = `Paused · ${mins(lim.quota)} per day`; cls = "paused"; }
    else if (lim.reached) { sub = `Limit reached · ${mins(lim.used)} used today`; cls = "red"; }
    if (lim.extra && !lim.paused) sub += ` · +${mins(lim.extra)} extra`;
    if (lim.inherited) sub += " · from a group";
    return `
      <button class="limit-row" data-limit="${esc(key)}" data-target="${esc(t.key)}">
        <ha-icon icon="${this._limitIcon(key)}"></ha-icon>
        <div class="main">
          <div class="title">${esc(this._limitLabel(key))}${lim.reached && !lim.paused ? `<span class="pill red">Blocked</span>` : ""}</div>
          <div class="sub ${cls === "red" ? "red" : ""}">${esc(sub)}</div>
          <div class="bar ${cls}"><i style="width:${pct}%"></i></div>
        </div>
        <ha-icon class="chev" icon="mdi:chevron-right"></ha-icon>
      </button>`;
  }

  _openLimitSheet(targetKey, key) {
    const t = this._target(targetKey);
    if (!t) return;
    const lim = key ? t.time_limits?.[key] : null;
    this._sheet = {
      kind: "limit", targetKey, limit: key || null, lim,
      title: key ? this._limitLabel(key) : "Add Time Limit",
      icon: key ? this._limitIcon(key) : "mdi:timer-plus-outline",
      sub: t.name,
      mode: !key ? "pick" : (!lim || lim.inherited) ? "quota" : "menu",
    };
    this._render();
  }

  _limitSheetBody(s) {
    if (s.mode === "pick") {
      const t = this._target(s.targetKey);
      const own = (k) => t?.time_limits?.[k] && !t.time_limits[k].inherited;
      const keys = ["internet", ...Object.keys(this._box.apps)].filter((k) => !own(k));
      return `
        <div class="group-btns pick-list">${keys.map((k) => `
          <button class="sheet-btn" data-limit-pick="${esc(k)}">${esc(this._limitLabel(k))}</button>`).join("")}
        </div>`;
    }
    if (s.mode === "quota") {
      const presets = this._state.catalog.time_limit_presets || [15, 30, 60, 90, 120, 180, 240];
      const current = s.lim && !s.lim.inherited ? s.lim.quota : 60;
      return `
        <div class="picker">
          <label>Daily limit</label>
          <div class="chips">${presets.map((m) => `<button class="chip ${m === current ? "on" : ""}" data-chip="${m}">${mins(m)}</button>`).join("")}</div>
          <label for="mins">Or minutes per day</label>
          <input id="mins" type="number" min="1" max="1440" value="${current}">
          <button class="sheet-btn solo" data-limit-set="1">Set Daily Limit</button>
        </div>`;
    }
    const lim = s.lim;
    return `
      <div class="group-btns">
        <button class="sheet-btn" data-limit-act="extra" data-min="15">Give 15 Minutes More Today</button>
        <button class="sheet-btn" data-limit-act="extra" data-min="30">Give 30 Minutes More Today</button>
        <button class="sheet-btn" data-limit-act="extra" data-min="60">Give 1 Hour More Today</button>
      </div>
      <button class="sheet-btn solo" data-sheet-mode="quota">Change Daily Limit</button>
      <button class="sheet-btn solo" data-limit-act="${lim.paused ? "resume" : "pause"}">${lim.paused ? "Resume Limit" : "Pause Limit"}</button>
      <button class="sheet-btn solo red" data-limit-act="remove">Remove Limit</button>`;
  }

  _limitSheetSub(s) {
    const lim = s.lim;
    if (s.mode === "pick") return `Pick what to limit for ${esc(s.sub)}`;
    if (!lim) return `New daily limit for ${esc(s.sub)}`;
    if (lim.inherited) return `${esc(mins(lim.quota))} per day, set on a group. Set ${esc(s.sub)}'s own limit:`;
    if (lim.paused) return `Paused · ${esc(mins(lim.quota))} per day`;
    return `${esc(mins(lim.used))} of ${esc(mins(lim.quota + (lim.extra || 0)))} used today`;
  }

  _limitAction(action, minutes) {
    const s = this._sheet;
    this._sheet = null;
    const label = this._limitLabel(s.limit);
    const text = {
      set: `${label} limited to ${mins(minutes)} a day`,
      extra: `${label}: ${mins(minutes)} more today`,
      pause: `${label} limit paused`,
      resume: `${label} limit resumed`,
      remove: `${label} limit removed`,
    }[action];
    this._call(
      { type: `${DOMAIN}/controls/time_limit`, target: s.targetKey, limit: s.limit, action, minutes: minutes || null },
      text,
    );
  }

  _appTile(t, id) {
    const st = t.apps[id];
    const label = this._box.apps[id] || id;
    return this._tileHtml({
      cls: this._tileClass(st),
      icon: APP_ICONS[id] || "mdi:application-outline",
      label,
      state: this._stateText(st),
      data: `data-block="app:${esc(id)}" data-target="${esc(t.key)}"`,
    });
  }

  _blockTile(t, tile) {
    const st = t.tiles[tile.key];
    return this._tileHtml({
      cls: this._tileClass(st),
      icon: tile.icon,
      label: tile.label,
      state: this._stateText(st),
      data: `data-block="${esc(tile.key)}" data-target="${esc(t.key)}"`,
    });
  }

  _tileClass(st) {
    if (!st?.blocked) return "";
    if (st.inherited) return "on inherited";
    return st.ends_at ? "on timed" : "on";
  }

  _stateText(st) {
    if (!st?.blocked) return "Block Off";
    if (st.inherited) return "Group On";
    if (st.ends_at) return `${timeLeft(st.ends_at)} left`;
    return "Block On";
  }

  _tileHtml({ cls, icon, label, state, data }) {
    return `
      <button class="tile ${cls}" ${data}>
        <div class="circle"><ha-icon icon="${icon}"></ha-icon></div>
        <div class="t-label">${esc(label)}</div>
        <div class="t-state">${esc(state)}</div>
      </button>`;
  }

  _toggleCircles(t) {
    const circleKeys = ["ad_block", "safe_search", "family_protect", "dns_over_https", "unbound"];
    const toggles = this._state.catalog.toggles.filter(
      (x) => circleKeys.includes(x.key) && x.key in t.toggles,
    );
    if (!toggles.length) return "";
    return `<div class="tiles">${toggles.map((x) => `
      <button class="tile ${t.toggles[x.key] ? "on" : ""}" data-toggle="${x.key}" data-target="${esc(t.key)}" data-on="${t.toggles[x.key] ? 1 : 0}">
        <div class="circle"><ha-icon icon="${x.icon}"></ha-icon></div>
        <div class="t-label">${esc(x.label)}</div>
        <div class="t-state">${this._toggleState(t, x.key)}</div>
      </button>`).join("")}</div>`;
  }

  _toggleState(t, key) {
    if (!t.toggles[key]) return "Off";
    const src = (t.toggle_sources || {})[key];
    return src === "group" ? "Group On" : src === "network" ? "Network On" : "On";
  }

  _switchRows(t) {
    const notes = {
      emergency_access: "Suspends every rule and feature that blocks this device. You can pick how long.",
      monitoring: "When off, Firewalla stops monitoring and protecting this device.",
      vqlan: "Blocks all traffic from and to devices outside of this group.",
      device_isolation: "Stops devices here from talking to each other.",
      rules_active: "Turn off to pause every rule on the network for a while.",
      bypass_prevention: "Stops VPNs, encrypted DNS and relays from getting around your filters.",
      smart_queue_device: "When off, Smart Queue leaves this device's traffic alone.",
    };
    const rowKeys = ["emergency_access", "monitoring", "vqlan", "device_isolation", "rules_active", "bypass_prevention", "smart_queue_device"];
    return this._state.catalog.toggles
      .filter((x) => rowKeys.includes(x.key) && x.key in t.toggles)
      .map((x) => {
        const on = t.toggles[x.key];
        let sub = notes[x.key] || "";
        if (x.key === "emergency_access" && on && t.emergency_until) sub = `On until ${clock(t.emergency_until)} (${timeLeft(t.emergency_until)} left)`;
        return `
        <div class="switch-row">
          <ha-icon icon="${x.icon}"></ha-icon>
          <div class="main"><div class="title">${esc(x.label)}</div><div class="sub">${esc(sub)}</div></div>
          <button class="toggle ${on ? "on" : ""}" data-toggle="${x.key}" data-target="${esc(t.key)}" data-on="${on ? 1 : 0}" title="${esc(x.label)}"></button>
        </div>`;
      }).join("");
  }

  // ---- rules ----------------------------------------------------------------

  _ruleIcon(r) {
    if (r.target_type === "app") return APP_ICONS[r.target] || "mdi:application";
    return {
      domain: "mdi:web", ip: "mdi:ip-network", network: "mdi:lan", country: "mdi:flag",
      category: "mdi:shape", internet: "mdi:earth",
    }[r.target_type] || "mdi:shield";
  }

  _actionLabel(r) {
    if (r.action === "disturb") return (this._state.catalog.disturb_levels || {})[r.disturb_level] || "Disturb";
    if (r.action === "qos") return "Smart Queue";
    if (r.action === "route") return "Route";
    if (r.action === "address") return "DNS";
    return r.action === "allow" ? "Allow" : r.action === "block" ? "Block" : r.action;
  }

  _ruleSub(r, withScope) {
    const bits = [];
    if (r.name) bits.push(r.target_label || r.target);
    if (withScope) bits.push(r.scope_label);
    if (r.qos) {
      const p = r.qos.priority;
      bits.push(`${p[0].toUpperCase()}${p.slice(1)} priority`, r.qos.direction === "upload" ? "Upload" : "Download");
      if (r.qos.rate_limit) bits.push(`${r.qos.rate_limit} Mbps`);
    }
    if (r.route) bits.push(`Via ${r.route.via_label}${r.route.strict ? "" : " (fallback)"}`);
    if (r.resolver) bits.push(`Resolves to ${r.resolver}`);
    if (r.schedule.mode !== "always") bits.push(r.schedule.mode === "once" && r.schedule.end_at
      ? `Until ${clock(r.schedule.end_at)}` : r.schedule.label);
    if (r.ends_at && r.schedule.mode === "always") bits.push(`Until ${clock(r.ends_at)}`);
    if (r.paused) bits.push("Paused");
    if (r.hits || !["qos", "route", "address"].includes(r.action)) bits.push(r.hits ? `${r.hits.toLocaleString()} hits` : "Never hit");
    if (r.last_hit) bits.push(ago(r.last_hit));
    return bits.join(" · ");
  }

  _ruleRow(r, withScope) {
    const verb = r.action === "disturb" ? "Disturb" : this._actionLabel(r);
    const look = {
      allow: ["allow", "mdi:check-circle-outline", "green"],
      disturb: ["disturb", "mdi:emoticon-angry-outline", "yellow"],
      qos: ["qos", "mdi:speedometer", ""],
      route: ["route", "mdi:directions-fork", ""],
      address: ["route", "mdi:dns-outline", ""],
    }[r.action] || ["block", "mdi:cancel", "red"];
    const [cls, icon, pill] = look;
    return `
      <button class="row ${r.paused ? "paused" : ""}" data-rule="${esc(r.id)}">
        <div class="ico ${cls}"><ha-icon icon="${icon}"></ha-icon></div>
        <div class="main">
          <div class="title">${esc(r.name || r.target_label || r.target)}<span class="pill ${pill}">${esc(verb)}</span></div>
          <div class="sub">${esc(this._ruleSub(r, withScope))}</div>
        </div>
        <ha-icon class="chev" icon="mdi:chevron-right"></ha-icon>
      </button>`;
  }

  _rulesPage() {
    const rules = this._box.rules || [];
    const q = (this._ruleQuery || "").trim().toLowerCase();
    const shown = rules.filter((r) => !q ||
      [r.name, r.target_label, r.target, r.scope_label, r.notes].some((x) => (x || "").toLowerCase().includes(q)));
    const groups = new Map();
    for (const r of shown) {
      if (!groups.has(r.scope_label)) groups.set(r.scope_label, []);
      groups.get(r.scope_label).push(r);
    }
    const names = [...groups.keys()].sort((a, b) =>
      a === "All Devices" ? -1 : b === "All Devices" ? 1 : a.localeCompare(b));
    const allows = rules.filter((r) => r.action === "allow").length;
    return `
      <div class="card"><div class="stats">
        <div class="stat"><div class="label">Rules</div><div class="value">${rules.length}</div></div>
        <div class="stat"><div class="label">Allow</div><div class="value green">${allows}</div></div>
        <div class="stat"><div class="label">Block</div><div class="value red">${rules.filter((r) => r.action === "block").length}</div></div>
        <div class="stat"><div class="label">Disturb</div><div class="value">${rules.filter((r) => r.action === "disturb").length}</div></div>
        <div class="stat"><div class="label">Paused</div><div class="value">${rules.filter((r) => r.paused).length}</div></div>
      </div></div>
      <div class="card"><button class="more-btn" data-rule-new="">Add Rule</button></div>
      <div class="search"><ha-icon icon="mdi:magnify"></ha-icon>
        <input id="rq" placeholder="Search rules" value="${esc(this._ruleQuery || "")}"></div>
      ${names.length ? names.map((name) => `
        <div class="card">
          <div class="scope-title">${esc(name)}</div>
          ${groups.get(name).map((r) => this._ruleRow(r, false)).join("")}
        </div>`).join("") : `<div class="card"><div class="empty">No rules${q ? " match" : ""}.</div></div>`}`;
  }

  _rulesCard(t) {
    if (t.kind === "box") return "";
    const rules = (this._box.rules || []).filter((r) => r.scope === t.key);
    return `
      <div class="card">
        <div class="card-title"><span>Rules</span></div>
        ${rules.length ? rules.map((r) => this._ruleRow(r, false)).join("")
          : `<div class="note" style="padding:0 20px 6px">No rules of its own. Rules can allow or block a site, an app, a country or the Internet, always or on a schedule.</div>`}
        <button class="more-btn" data-rule-new="${esc(t.key)}">Add Rule</button>
      </div>`;
  }

  _rule(id) {
    return (this._box.rules || []).find((r) => r.id === id) || null;
  }

  _newSchedule(sched) {
    const sc = sched || { mode: "always" };
    const hour = (h) => { const d = new Date(Date.now() + h * 3600000); d.setMinutes(0, 0, 0); return d.getTime() / 1000; };
    return {
      mode: sc.mode || "always",
      start: sc.start || "21:00",
      end: sc.end || "07:00",
      days: [...(sc.days || [])],
      start_at: sc.start_at || hour(1),
      end_at: sc.end_at || hour(2),
    };
  }

  _openRuleSheet(id) {
    const r = this._rule(id);
    if (!r) return;
    this._sheet = {
      kind: "rule", ruleId: id, mode: "menu", icon: this._ruleIcon(r),
      title: r.name || `${this._actionLabel(r)} ${r.target_label || r.target}`,
      sub: this._ruleSub(r, true), sched: this._newSchedule(r.schedule),
      dist: { level: r.disturb_level || "moderate", ...(r.disturb_method || {}) },
      qos: { direction: "download", priority: "medium", rate_limit: "", ...(r.qos || {}) },
      route: { via: "", strict: true, ...(r.route || {}) },
    };
    if (this._sheet.qos.rate_limit == null) this._sheet.qos.rate_limit = "";
    this._render();
  }

  _openNewRule(scope, action) {
    const exits = this._box.exits || [];
    const act = action || "block";
    this._sheet = {
      kind: "newrule", icon: "mdi:shield-plus-outline",
      title: act === "qos" ? "New Smart Queue Rule" : act === "route" ? "New Route" : "New Rule",
      sub: act === "qos" ? "Give traffic a priority or a speed cap"
        : act === "route" ? "Send traffic out a WAN or a VPN"
        : "Allow or block, always, for a while or on a schedule",
      form: { action: act, match: act === "block" ? "domain" : "internet", value: "", scope: scope || "", notes: "", minutes: "", name: "" },
      sched: this._newSchedule(null),
      dist: { level: "moderate" },
      qos: { direction: "download", priority: "high", rate_limit: "" },
      route: { via: (exits.find((e) => e.network_kind === "vpn") || exits[0] || {}).id || "", strict: true },
    };
    this._render();
  }

  _qosEditor(q) {
    const seg = (field, key, label) => `<button class="${q[field] === key ? "on" : ""}" data-qf="${field}" data-qv="${key}">${label}</button>`;
    return `
      <label>Priority</label>
      <div class="segments" style="margin:0">${seg("priority", "high", "High")}${seg("priority", "medium", "Medium")}${seg("priority", "low", "Low")}</div>
      <label>Direction</label>
      <div class="segments" style="margin:0">${seg("direction", "download", "Download")}${seg("direction", "upload", "Upload")}</div>
      <label for="q-rate">Speed limit (Mbps, optional)</label>
      <input id="q-rate" type="number" min="1" max="10240" data-qrate="1" value="${esc(q.rate_limit ?? "")}" placeholder="No limit">`;
  }

  _qosPayload(q) {
    return { direction: q.direction, priority: q.priority, rate_limit: Number(q.rate_limit) > 0 ? Number(q.rate_limit) : null };
  }

  _routeEditor(rt) {
    const exits = this._box.exits || [];
    if (!exits.length) return `<div class="note" style="padding:0">No WAN or VPN client found on the box.</div>`;
    const group = (kind, label) => {
      const list = exits.filter((e) => e.network_kind === kind);
      return list.length ? `<optgroup label="${label}">${list.map((e) =>
        `<option value="${esc(e.id)}" ${rt.via === e.id ? "selected" : ""}>${esc(e.name)}</option>`).join("")}</optgroup>` : "";
    };
    return `
      <label>Send through</label>
      <select data-rvia="1">${group("vpn", "VPN Clients")}${group("wan", "WAN")}</select>
      <label class="check"><input type="checkbox" data-rstrict="1" ${rt.strict ? "checked" : ""}>
        Block the traffic while it is down (otherwise it falls back to the normal route)</label>`;
  }

  _scheduleEditor(sc) {
    const seg = (mode, label) => `<button class="${sc.mode === mode ? "on" : ""}" data-smode="${mode}">${label}</button>`;
    const local = (ts) => new Date(ts * 1000 - new Date(ts * 1000).getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    const days = this._state.catalog.weekdays || ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
    let body = `<div class="note" style="padding:0">Active all the time.</div>`;
    if (sc.mode === "daily" || sc.mode === "weekly") {
      body = `
        ${sc.mode === "weekly" ? `<div class="chips">${days.map((d) => `<button class="chip ${sc.days.includes(d) ? "on" : ""}" data-day="${d}">${d[0].toUpperCase()}${d.slice(1)}</button>`).join("")}</div>` : ""}
        <div class="two">
          <div><label for="s-start">From</label><input id="s-start" type="time" value="${esc(sc.start)}" data-sf="start"></div>
          <div><label for="s-end">To</label><input id="s-end" type="time" value="${esc(sc.end)}" data-sf="end"></div>
        </div>
        <div class="note" style="padding:0">In the box's time zone. A "To" before "From" runs past midnight.</div>`;
    } else if (sc.mode === "once") {
      body = `
        <label for="s-sa">Starts</label><input id="s-sa" type="datetime-local" value="${local(sc.start_at)}" data-sts="start_at">
        <label for="s-ea">Ends</label><input id="s-ea" type="datetime-local" value="${local(sc.end_at)}" data-sts="end_at">`;
    }
    return `
      <label>Active Time</label>
      <div class="segments" style="margin:0">${seg("always", "Always")}${seg("daily", "Every Day")}${seg("weekly", "Every Week")}${seg("once", "One Time")}</div>
      ${body}`;
  }

  _ruleSheetBody(s) {
    const r = this._rule(s.ruleId);
    if (!r) return `<div class="empty">This rule is not on the box any more.</div>`;
    if (s.mode === "schedule") {
      return `<div class="picker">${this._scheduleEditor(s.sched)}
        <button class="sheet-btn solo" data-rule-act="schedule">Save Schedule</button></div>`;
    }
    if (s.mode === "name") {
      return `<div class="picker">
        <label for="r-name">Name</label><input id="r-name" value="${esc(r.name)}" placeholder="Optional">
        <label for="r-notes">Notes</label><textarea id="r-notes">${esc(r.notes)}</textarea>
        <button class="sheet-btn solo" data-rule-act="rename">Save</button></div>`;
    }
    if (s.mode === "disturb") {
      return `<div class="picker">${this._disturbEditor(s.dist)}
        <button class="sheet-btn solo" data-rule-act="disturb">Disturb</button></div>`;
    }
    if (s.mode === "qos") {
      return `<div class="picker">${this._qosEditor(s.qos)}
        <button class="sheet-btn solo" data-rule-act="qos">Save</button></div>`;
    }
    if (s.mode === "route") {
      return `<div class="picker">${this._routeEditor(s.route)}
        <button class="sheet-btn solo" data-rule-act="route">Save</button></div>`;
    }
    const info = `
      ${r.name ? `<div class="kv"><span class="k">Name</span><span class="v">${esc(r.name)}</span></div>` : ""}
      <div class="kv"><span class="k">Action</span><span class="v">${esc(this._actionLabel(r))}</span></div>
      <div class="kv"><span class="k">Applies to</span><span class="v">${esc(r.scope_label)}</span></div>
      <div class="kv"><span class="k">Matches</span><span class="v">${esc(r.target_type)} · ${esc(r.target || "—")}</span></div>
      <div class="kv"><span class="k">Active time</span><span class="v">${esc(r.schedule.label)}</span></div>
      ${r.qos ? `<div class="kv"><span class="k">Smart Queue</span><span class="v">${esc(this._ruleSub({ ...r, name: "", hits: 0, last_hit: null, paused: false, ends_at: null, schedule: { mode: "always" } }, false))}</span></div>` : ""}
      ${r.route ? `<div class="kv"><span class="k">Goes out</span><span class="v">${esc(r.route.via_label)} · ${r.route.strict ? "Strict" : "Fallback allowed"}</span></div>` : ""}
      <div class="kv"><span class="k">Direction</span><span class="v">${esc(r.direction)}</span></div>
      ${r.notes ? `<div class="kv"><span class="k">Notes</span><span class="v">${esc(r.notes)}</span></div>` : ""}`;
    const pause = r.paused
      ? `<button class="sheet-btn solo" data-rule-act="resume">Resume Rule</button>`
      : `<div class="group-btns">
          <button class="sheet-btn" data-rule-act="pause" data-min="60">Pause for 1 Hour</button>
          <button class="sheet-btn" data-rule-act="pause" data-min="1440">Pause for 1 Day</button>
          <button class="sheet-btn" data-rule-act="pause" data-min="0">Pause Until Resumed</button>
        </div>`;
    return `
      ${info}
      ${pause}
      ${r.editable && r.action === "qos" ? `<button class="sheet-btn solo" data-sheet-mode="qos">Change Priority &amp; Speed</button>` : ""}
      ${r.editable && r.action === "route" ? `<button class="sheet-btn solo" data-sheet-mode="route">Change Where It Goes</button>` : ""}
      ${r.editable ? `<button class="sheet-btn solo" data-sheet-mode="schedule">Change Active Time</button>` : ""}
      ${r.editable && !["qos", "route"].includes(r.action) ? `
        <div class="group-btns">
          ${r.action !== "block" ? `<button class="sheet-btn" data-rule-act="to-block">Change to Block</button>` : ""}
          ${r.action !== "allow" ? `<button class="sheet-btn" data-rule-act="to-allow">Change to Allow</button>` : ""}
          ${["app", "domain", "ip", "network", "internet"].includes(r.target_type)
            ? `<button class="sheet-btn" data-rule-act="disturb-mode">${r.action === "disturb" ? "Change Disturb Level" : "Change to Disturb"}</button>` : ""}
        </div>` : ""}
      <button class="sheet-btn solo" data-sheet-mode="name">Name &amp; Notes</button>
      <button class="sheet-btn solo red" data-rule-act="delete">Delete Rule</button>`;
  }

  _disturbEditor(d) {
    const levels = this._state.catalog.disturb_levels || { moderate: "Annoying", high: "Super Annoying", custom: "Custom" };
    return `
      <label>Disturb level</label>
      <div class="segments" style="margin:0">${Object.entries(levels).map(([k, v]) =>
        `<button class="${d.level === k ? "on" : ""}" data-dlevel="${k}">${esc(v)}</button>`).join("")}</div>
      ${d.level === "custom" ? `
        <label for="d-rate">Speed limit (Mbps)</label><input id="d-rate" type="number" min="0" data-dm="rateLimit" value="${esc(d.rateLimit ?? "")}">
        <div class="two">
          <div><label for="d-drop">Packet loss (%)</label><input id="d-drop" type="number" min="0" max="100" data-dm="dropPacketRate" value="${esc(d.dropPacketRate ?? "")}"></div>
          <div><label for="d-lat">Added delay (ms)</label><input id="d-lat" type="number" min="0" data-dm="increaseLatency" value="${esc(d.increaseLatency ?? "")}"></div>
        </div>` : `<div class="note" style="padding:0">Slows the traffic down instead of blocking it, so it becomes annoying to use.</div>`}`;
  }

  _disturbPayload(d) {
    if (d.level !== "custom") return { disturb_level: d.level, disturb_method: null };
    const m = {};
    for (const k of ["rateLimit", "dropPacketRate", "increaseLatency"]) if (Number(d[k]) > 0) m[k] = Number(d[k]);
    return { disturb_level: "custom", disturb_method: m };
  }

  _newRuleBody(s) {
    const f = s.form;
    const matches = { domain: "Domain", ip: "IP Address", network: "Network (CIDR)", country: "Country",
      category: "Category", app: "App", internet: "Internet" };
    const targets = this._box.targets.filter((t) => t.kind !== "box")
      .sort((a, b) => a.kind.localeCompare(b.kind) || a.name.localeCompare(b.name));
    const placeholder = { domain: "example.com", ip: "203.0.113.7", network: "203.0.113.0/24", country: "US",
      category: "games, social, av, porn ...", app: "youtube, tiktok ...", internet: "" }[f.match];
    const valueField = f.match === "app"
      ? `<select data-f="value">${Object.entries(this._box.apps).sort((a, b) => a[1].localeCompare(b[1]))
          .map(([id, name]) => `<option value="${esc(id)}" ${f.value === id ? "selected" : ""}>${esc(name)}</option>`).join("")}</select>`
      : f.match === "category"
      ? `<select data-f="value">${this._state.catalog.tiles.filter((x) => x.rule_type === "category")
          .map((x) => `<option value="${esc(x.key)}" ${f.value === x.key ? "selected" : ""}>${esc(x.label)}</option>`).join("")}</select>`
      : f.match === "internet" ? "" : `<input data-f="value" value="${esc(f.value)}" placeholder="${esc(placeholder)}">`;
    return `
      <div class="picker">
        <label>Action</label>
        <div class="segments" style="margin:0">
          <button class="${f.action === "block" ? "on" : ""}" data-faction="block">Block</button>
          <button class="${f.action === "allow" ? "on" : ""}" data-faction="allow">Allow</button>
          <button class="${f.action === "disturb" ? "on" : ""}" data-faction="disturb">Disturb</button>
        </div>
        <div class="segments" style="margin:0">
          <button class="${f.action === "qos" ? "on" : ""}" data-faction="qos">Smart Queue</button>
          <button class="${f.action === "route" ? "on" : ""}" data-faction="route">Route</button>
        </div>
        ${f.action === "disturb" ? this._disturbEditor(s.dist) : ""}
        ${f.action === "qos" ? this._qosEditor(s.qos) : ""}
        ${f.action === "route" ? this._routeEditor(s.route) : ""}
        <label>Matching</label>
        <select data-fmatch="1">${Object.entries(matches).filter(([k]) => this._matchAllowed(f.action, k)).map(([k, v]) => `<option value="${k}" ${f.match === k ? "selected" : ""}>${v}</option>`).join("")}</select>
        ${valueField}
        <label>On</label>
        <select data-f="scope">
          <option value="" ${!f.scope ? "selected" : ""}>All Devices</option>
          ${targets.map((t) => `<option value="${esc(t.key)}" ${f.scope === t.key ? "selected" : ""}>${esc(KIND_LABEL[t.kind])}: ${esc(t.name)}</option>`).join("")}
        </select>
        ${this._scheduleEditor(s.sched)}
        ${s.sched.mode === "always" ? `<label for="f-min">Only for (minutes, optional)</label>
          <input id="f-min" type="number" min="1" max="43200" data-f="minutes" value="${esc(f.minutes)}">` : ""}
        <label>Name</label>
        <input data-f="name" value="${esc(f.name || "")}" placeholder="Optional; shown as the rule's title">
        <label>Notes</label>
        <textarea data-f="notes">${esc(f.notes)}</textarea>
        <button class="sheet-btn solo" data-rule-save="1">Save Rule</button>
      </div>`;
  }

  _matchAllowed(action, match) {
    if (action === "disturb") return ["app", "domain", "ip", "network", "internet"].includes(match);
    if (action === "qos" || action === "route") return ["domain", "ip", "network", "category", "internet"].includes(match);
    return true;
  }

  _schedulePayload(sc) {
    if (sc.mode === "always") return { mode: "always" };
    if (sc.mode === "once") return { mode: "once", start_at: sc.start_at, end_at: sc.end_at };
    return { mode: sc.mode, start: sc.start, end: sc.end, days: sc.days };
  }

  _ruleAction(act, minutes) {
    const s = this._sheet;
    const r = this._rule(s.ruleId);
    if (!r) return;
    const base = { type: `${DOMAIN}/controls/rule`, rule_id: r.id };
    if (act === "disturb-mode") { s.mode = "disturb"; return this._render(); }
    if (act === "rename") {
      s.newName = this.shadowRoot.getElementById("r-name").value;
      s.newNotes = this.shadowRoot.getElementById("r-notes").value;
    }
    if (act === "disturb" && s.dist.level === "custom" && !Object.keys(this._disturbPayload(s.dist).disturb_method).length) {
      return this._flash("Set a speed limit, packet loss or delay", true);
    }
    if (act === "route" && !s.route.via) return this._flash("Pick a WAN or VPN", true);
    if (act === "schedule") {
      if (s.sched.mode === "weekly" && !s.sched.days.length) return this._flash("Pick at least one day", true);
      this._sheet = null;
      return this._call({ ...base, action: "schedule", schedule: this._schedulePayload(s.sched) }, "Schedule saved");
    }
    this._sheet = null;
    if (act === "pause") return this._call({ ...base, action: "pause", minutes: minutes || null }, minutes ? `Rule paused for ${mins(minutes)}` : "Rule paused");
    if (act === "resume") return this._call({ ...base, action: "resume" }, "Rule resumed");
    if (act === "delete") return this._call({ ...base, action: "delete" }, "Rule deleted");
    if (act === "to-block" || act === "to-allow") {
      const action = act.slice(3);
      return this._call({ ...base, action: "update", rule: { action } }, `Rule changed to ${action}`);
    }
    if (act === "disturb") {
      return this._call({ ...base, action: "update", rule: { action: "disturb", ...this._disturbPayload(s.dist) } }, "Disturb saved");
    }
    if (act === "rename") {
      return this._call({ ...base, action: "update", rule: { name: s.newName, notes: s.newNotes } }, "Rule saved");
    }
    if (act === "qos") {
      return this._call({ ...base, action: "update", rule: { qos: this._qosPayload(s.qos) } }, "Smart Queue saved");
    }
    if (act === "route") {
      return this._call({ ...base, action: "update", rule: { route: { via: s.route.via, strict: s.route.strict } } }, "Route saved");
    }
  }

  _saveNewRule() {
    const s = this._sheet;
    const f = s.form;
    if (f.match === "app" && !f.value) f.value = Object.keys(this._box.apps)[0] || "";
    if (f.match === "category" && !f.value) f.value = "games";
    if (f.match !== "internet" && !String(f.value).trim()) return this._flash("Say what the rule matches", true);
    if (f.match === "internet" && !f.scope) return this._flash("An Internet rule needs a device, group, user or network", true);
    if (s.sched.mode === "weekly" && !s.sched.days.length) return this._flash("Pick at least one day", true);
    if (f.action === "disturb" && s.dist.level === "custom" && !Object.keys(this._disturbPayload(s.dist).disturb_method).length) {
      return this._flash("Set a speed limit, packet loss or delay", true);
    }
    if (f.action === "route" && !s.route.via) return this._flash("Pick a WAN or VPN", true);
    let value = f.value;
    if (f.match === "category") {
      const tile = this._state.catalog.tiles.find((x) => x.key === f.value);
      value = (tile && tile.rule_target) || f.value;
    }
    this._sheet = null;
    this._call({
      type: `${DOMAIN}/controls/rule`, action: "add",
      rule: {
        action: f.action, match: f.match, value, scope: f.scope || null, notes: f.notes || null, name: f.name || null,
        ...(f.action === "disturb" ? this._disturbPayload(s.dist) : {}),
        ...(f.action === "qos" ? { qos: this._qosPayload(s.qos) } : {}),
        ...(f.action === "route" ? { route: { via: s.route.via, strict: s.route.strict } } : {}),
      },
      schedule: this._schedulePayload(s.sched),
      minutes: s.sched.mode === "always" && Number(f.minutes) > 0 ? Number(f.minutes) : null,
    }, f.action === "qos" ? "Smart Queue rule added" : f.action === "route" ? "Route added" : "Rule added");
  }

  _usersPage() {
    const users = this._box.targets.filter((t) => t.kind === "user").sort((a, b) => a.name.localeCompare(b.name));
    return `
      <div class="card">
        <div class="card-desc">Users let you control all the devices of one person together.</div>
        <div class="picker" style="padding:4px 20px 12px">
          <div style="display:flex;gap:10px;align-items:center"><input id="new-user" placeholder="Name" style="flex:1;min-width:0">
          <button class="sheet-btn" data-user-create="1" style="flex:none;width:auto;padding:0 18px">Create User</button></div>
        </div>
      </div>
      <div class="card">
        ${users.length ? users.map((t) => this._listRow(t)).join("") : `<div class="empty">No users yet.</div>`}
      </div>`;
  }

  _userManage(t) {
    if (t.kind !== "user") return "";
    const keys = (this._box.user_devices || {})[t.key] || [];
    const devices = keys.map((k) => this._target(k)).filter(Boolean);
    return `
      <div class="card">
        <div class="card-title"><span>Devices (${devices.length})</span></div>
        ${devices.map((d) => this._listRow(d)).join("")}
        <button class="more-btn" data-user-devs="${esc(t.key)}">Manage Devices</button>
      </div>
      <div class="card">
        <div class="card-title"><span>User</span></div>
        <div class="picker" style="padding:4px 20px 12px">
          <div style="display:flex;gap:10px;align-items:center"><input id="user-name" value="${esc(t.name)}" style="flex:1;min-width:0">
          <button class="sheet-btn" data-user-rename="${esc(t.key)}" style="flex:none;width:auto;padding:0 18px">Rename</button></div>
        </div>
        <button class="more-btn red" data-user-delete="${esc(t.key)}">Delete User</button>
      </div>`;
  }

  _userDevicesBody(s) {
    const devices = this._box.targets.filter((t) => t.kind === "device")
      .sort((a, b) => (s.picked.includes(b.key) - s.picked.includes(a.key)) || a.name.localeCompare(b.name));
    return `<div class="picker">
      ${devices.map((d) => `<label class="check"><input type="checkbox" data-udev="${esc(d.key)}" ${s.picked.includes(d.key) ? "checked" : ""}>
        <span>${esc(d.name)}${d.ip ? ` · ${esc(d.ip)}` : ""}</span></label>`).join("")}
      <button class="sheet-btn solo" data-udev-save="1" style="margin-top:16px">Save</button></div>`;
  }

  _featuresPage() {
    const box = this._box.targets.find((t) => t.kind === "box");
    if (!box) return `<div class="empty">Not available.</div>`;
    const has = (key) => key in box.toggles;
    const q = this._box.quarantine || {};
    const groups = this._box.targets.filter((t) => t.kind === "group");
    const plan = this._box.data_plan || {};
    const gb = (v) => (v == null ? "" : v >= 1e12 ? `${(v / 1e12).toFixed(2)} TB` : `${(v / 1e9).toFixed(1)} GB`);
    const pct = plan.total && plan.used != null ? Math.round((plan.used / plan.total) * 100) : null;
    return `
      ${has("new_device_quarantine") ? `
      <div class="card">
        <div class="card-title"><span>New Device Quarantine</span></div>
        <div class="card-desc">New devices are put in the quarantine group automatically, so its rules apply until you move them.</div>
        ${this._knob("New Device Quarantine", q.group_name ? `Group: ${q.group_name}` : "Pick a group first", box.toggles.new_device_quarantine, `data-ctl-toggle="new_device_quarantine"`)}
        <div class="picker" style="padding:12px 20px"><label>Quarantine group</label>
          <select data-quarantine="1">
            <option value="">Pick a group…</option>
            ${groups.map((g) => `<option value="${esc(g.key)}" ${g.target_id === q.group ? "selected" : ""}>${esc(g.name)}</option>`).join("")}
          </select></div>
      </div>` : ""}

      ${has("ddns") ? `
      <div class="card">
        <div class="card-title"><span>DDNS</span></div>
        <div class="card-desc">Keeps a domain name pointed at your changing public IP address, for the VPN Server and remote access.</div>
        ${this._knob("DDNS", "", box.toggles.ddns, `data-ctl-toggle="ddns"`)}
      </div>` : ""}

      <div class="card">
        <div class="card-title"><span>Data Usage</span></div>
        <div class="card-desc">Track this month's Internet use against your plan.</div>
        ${has("data_plan") ? this._knob("Monthly Data Plan", "", box.toggles.data_plan, `data-ctl-toggle="data_plan"`) : ""}
        ${plan.used != null ? `<div class="note" style="padding:6px 20px">${gb(plan.used)} used${plan.total ? ` of ${gb(plan.total)} (${pct}%)` : ""} this cycle</div>
          ${plan.total ? `<div style="margin:4px 20px 8px;height:8px;border-radius:4px;background:var(--fw-line)"><div style="height:8px;border-radius:4px;width:${Math.min(100, pct)}%;background:${pct >= 100 ? "var(--fw-red)" : "var(--fw-blue)"}"></div></div>` : ""}` : ""}
        <div class="picker" style="padding:12px 20px">
          <div style="display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap">
            <div style="flex:1;min-width:110px"><label>Data plan (GB)</label><input id="plan-gb" type="number" min="1" value="${plan.total ? Math.round(plan.total / 1e9) : ""}"></div>
            <div style="flex:1;min-width:110px"><label>Reset day</label><input id="plan-day" type="number" min="1" max="31" value="${plan.reset_day || 1}"></div>
            <button class="sheet-btn" data-plan-save="1" style="flex:none;width:auto;padding:0 18px">Save</button>
          </div>
        </div>
      </div>`;
  }

  _dapRow(t) {
    const box = this._box.targets.find((x) => x.kind === "box");
    if (t.kind !== "device" || !box?.toggles.device_active_protect) return "";
    return `
      <div class="card">
        <button class="row" data-dap-learn="${esc(t.key)}">
          <div class="ico"><ha-icon icon="mdi:shield-sync"></ha-icon></div>
          <div class="main"><div class="title">Restart Active Protect Learning</div>
            <div class="sub">Device Active Protect learns this device's normal traffic again.</div></div>
        </button>
      </div>`;
  }

  _knob(title, sub, on, data) {
    return `
      <button class="knob-row" ${data} data-on="${on ? "1" : "0"}">
        <div class="main"><div class="title">${esc(title)}</div>${sub ? `<div class="sub">${esc(sub)}</div>` : ""}</div>
        <div class="knob ${on ? "on" : ""}"></div>
      </button>`;
  }

  _dapCard(box) {
    if (!box || !("device_active_protect" in box.toggles)) return "";
    return `
      <div class="card">
        <div class="card-title"><span>Device Active Protect</span></div>
        <div class="card-desc">Restrict device access to only what's needed. Mode and Apply To are set in the Firewalla app.</div>
        ${this._knob("Device Active Protect", "", box.toggles.device_active_protect, `data-ctl-toggle="device_active_protect"`)}
      </div>`;
  }

  _scanPage() {
    const box = this._box.targets.find((t) => t.kind === "box");
    if (!box) return `<div class="empty">Not available.</div>`;
    const scan = this._box.scan || {};
    const ext = scan.external;
    const vul = scan.vulnerabilities;
    if ((!ext || !vul) && !this._scanFetched) {
      this._scanFetched = true;
      setTimeout(() => this._call({ type: `${DOMAIN}/controls/scan`, action: "refresh" }, "Scan results loaded"), 0);
    }
    const ports = ext ? ext.wans.flatMap((w) => w.ports.map((p) => ({ ...p, wan: w.name }))) : [];
    const extBusy = ext && ext.wans.some((w) => w.scanning);
    const extWhen = ext && Math.max(0, ...ext.wans.map((w) => w.scanned_at || 0));
    const forwards = scan.port_forwards || [];
    const opened = { vpn: "VPN Server", upnp: "UPnP", portforward: "Port Forward", wireguard: "WireGuard" };
    return `
      <div class="card">
        <div class="card-title"><span>External Open Ports</span></div>
        <div class="card-desc">Ports reachable from the Internet to your home network.</div>
        ${!ext ? `<div class="note" style="padding:0 20px 6px">Loading…</div>` : ports.length ? ports.map((p) => `
          <div class="row static">
            <div class="ico block"><ha-icon icon="mdi:lan-connect"></ha-icon></div>
            <div class="main"><div class="title">${esc(p.protocol)} ${esc(p.port)}${p.service ? ` (${esc(p.service)})` : ""}</div>
              <div class="sub">${esc([p.wan, p.ip, p.opened_by ? `Opened by ${opened[p.opened_by] || p.opened_by}` : ""].filter(Boolean).join(" · "))}</div></div>
          </div>`).join("") : `<div class="note" style="padding:0 20px 6px">No ports found${extWhen ? ` · Scanned ${ago(extWhen)}` : ""}</div>`}
        ${(ext?.errors || []).map((e) => `<div class="note" style="padding:0 20px 6px">${esc(e)}</div>`).join("")}
        <button class="more-btn" data-scan="open_ports" ${extBusy ? "disabled" : ""}>${extBusy ? "Scanning…" : "Scan Open Ports"}</button>
      </div>

      <div class="card">
        <div class="card-title"><span>System Vulnerabilities</span></div>
        <div class="card-desc">Find weak usernames and passwords on local services. Passwords found are never shown here.</div>
        ${!vul ? `<div class="note" style="padding:0 20px 6px">Loading…</div>` : vul.findings.length ? vul.findings.map((f) => `
          <div class="row static">
            <div class="ico block"><ha-icon icon="mdi:shield-alert"></ha-icon></div>
            <div class="main"><div class="title">${esc(f.device)}</div>
              <div class="sub">${esc([`${f.service} ${f.port}`.trim(), f.username ? `User "${f.username}"` : "", f.ip].filter(Boolean).join(" · "))}</div></div>
          </div>`).join("") : `<div class="note" style="padding:0 20px 6px">No vulnerabilities found</div>`}
        ${"auto_scan" in box.toggles ? this._knob("Automatic Scan", "Scans every night when the app has no schedule.", box.toggles.auto_scan, `data-ctl-toggle="auto_scan"`) : ""}
        ${vul?.last_scan ? `<div class="note" style="padding:6px 20px">Last scanned ${esc(ago(vul.last_scan))}</div>` : ""}
        ${vul?.scanning
          ? `<button class="more-btn" data-scan="stop">Stop Scan</button>`
          : `<button class="more-btn" data-scan="vulnerabilities">Scan System Vulnerabilities</button>`}
      </div>

      <div class="card">
        <div class="card-title"><span>Port Forwarding</span></div>
        <div class="card-desc">Lets servers and devices outside reach devices on your network. Managed in the Firewalla app.</div>
        ${forwards.length ? forwards.map((f) => `
          <div class="row static ${f.enabled ? "" : "paused"}">
            <div class="ico"><ha-icon icon="mdi:arrow-right-bold-box-outline"></ha-icon></div>
            <div class="main"><div class="title">${esc(f.description || f.device)}</div>
              <div class="sub">${esc(`${f.protocol} ${f.external_port}${f.internal_port !== f.external_port ? ` → ${f.internal_port}` : ""} · ${f.device}${f.enabled ? "" : " · Off"}`)}</div></div>
          </div>`).join("") : `<div class="note" style="padding:0 20px 6px">No port forwards.</div>`}
      </div>`;
  }

  _servicesPage() {
    const box = this._box.targets.find((t) => t.kind === "box");
    if (!box) return `<div class="empty">Not available.</div>`;
    const has = (key) => key in box.toggles;
    const dns = (this._box.rules || []).filter((r) => r.action === "address");
    const knob = (key, title, desc) => has(key) ? `
      <div class="card">
        <div class="card-title"><span>${esc(title)}</span></div>
        <div class="card-desc">${esc(desc)}</div>
        ${this._knob(title, "", box.toggles[key], `data-ctl-toggle="${key}"`)}
      </div>` : "";
    return `
      ${knob("dns_over_https", "DNS over HTTPS", "Send DNS requests over HTTPS instead of plain text.")}
      ${knob("unbound", "Unbound", "Use a validating, recursive, caching DNS resolver.")}

      <div class="card">
        <div class="card-title"><span>Custom DNS Rules</span></div>
        <div class="card-desc">Answer a domain with your own IP address, e.g. nas.home → 192.168.1.20.</div>
        ${dns.map((r) => this._ruleRow(r, true)).join("")}
        <div class="picker" style="padding:12px 20px">
          <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
            <input id="dns-domain" placeholder="Domain, e.g. nas.home" style="flex:2;min-width:140px">
            <input id="dns-ip" placeholder="IP address" style="flex:1;min-width:110px">
            <button class="sheet-btn" data-dns-add="1" style="flex:none;width:auto;padding:0 18px">Add</button>
          </div>
        </div>
      </div>

      ${knob("ntp_intercept", "NTP Intercept", "Have Firewalla answer all NTP (time) requests locally.")}`;
  }

  _vpnRow(t) {
    const clients = this._box.vpn_clients || [];
    if (t.kind === "box" || !clients.length) return "";
    const c = clients.find((x) => x.id === t.vpn);
    return `
      <div class="card">
        <button class="row" data-vpn-pick="${esc(t.key)}">
          <div class="ico"><ha-icon icon="mdi:vpn"></ha-icon></div>
          <div class="main"><div class="title">VPN Client</div>
            <div class="sub">${c ? `${esc(c.name)} · ${c.connected ? "Connected" : "Not connected"}` : "Not used"}</div></div>
          <ha-icon class="chev" icon="mdi:chevron-right"></ha-icon>
        </button>
      </div>`;
  }

  _networkPage() {
    const box = this._box.targets.find((t) => t.kind === "box");
    if (!box) return `<div class="empty">Not available.</div>`;
    const rules = this._box.rules || [];
    const qos = rules.filter((r) => r.action === "qos");
    const routes = rules.filter((r) => r.action === "route");
    const clients = this._box.vpn_clients || [];
    const knob = (title, sub, on, data) => `
      <button class="knob-row" ${data} data-on="${on ? "1" : "0"}">
        <div class="main"><div class="title">${esc(title)}</div>${sub ? `<div class="sub">${esc(sub)}</div>` : ""}</div>
        <div class="knob ${on ? "on" : ""}"></div>
      </button>`;
    const users = (id) => this._box.targets.filter((t) => t.vpn === id).map((t) => t.name);
    return `
      <div class="card">
        <div class="card-title"><span>Smart Queue</span></div>
        <div class="card-desc">Keeps calls and games smooth when the Internet is busy. Rules give traffic a priority or a speed cap.</div>
        ${"smart_queue" in box.toggles ? knob("Smart Queue", "", box.toggles.smart_queue, `data-ctl-toggle="smart_queue"`) : ""}
        ${qos.map((r) => this._ruleRow(r, true)).join("")}
        <button class="more-btn" data-rule-new-act="qos">Add Smart Queue Rule</button>
      </div>

      <div class="card">
        <div class="card-title"><span>Routes</span></div>
        <div class="card-desc">Send a device's traffic, or traffic to a site, out a chosen WAN or VPN.</div>
        ${routes.length ? routes.map((r) => this._ruleRow(r, true)).join("") : `<div class="note" style="padding:0 20px 6px">No routes.</div>`}
        <button class="more-btn" data-rule-new-act="route">Add Route</button>
      </div>

      <div class="card">
        <div class="card-title"><span>VPN Client</span></div>
        ${clients.length ? clients.map((c) => {
          const who = users(c.id);
          const state = c.connected ? (c.internet === false ? "Connected, no Internet" : "Connected") : c.enabled ? "Connecting…" : "Off";
          return knob(c.name, `${c.type_label} · ${state}${who.length ? ` · Used by ${who.slice(0, 3).join(", ")}${who.length > 3 ? ` +${who.length - 3}` : ""}` : ""}`,
            c.enabled, `data-vpn-switch="${esc(c.id)}"`);
        }).join("") : `<div class="note" style="padding:0 20px 6px">No VPN client profiles. Add one in the Firewalla app.</div>`}
        <div class="card-desc" style="padding-top:10px">Pick which devices, groups or networks use a VPN on their own page.</div>
      </div>

      ${"vpn_server" in box.toggles ? `
      <div class="card">
        <div class="card-title"><span>VPN Server</span></div>
        <div class="card-desc">Reach your home network from anywhere (OpenVPN). Profiles are managed in the Firewalla app.</div>
        ${knob("VPN Server", "", box.toggles.vpn_server, `data-ctl-toggle="vpn_server"`)}
      </div>` : ""}`;
  }

  _controlsPage() {
    const box = this._box.targets.find((t) => t.kind === "box");
    if (!box) return `<div class="empty">Not available.</div>`;
    const cat = this._state.catalog;
    const row = (title, sub, on, data) => `
      <button class="knob-row" ${data} data-on="${on ? "1" : "0"}">
        <div class="main"><div class="title">${esc(title)}</div>${sub ? `<div class="sub">${esc(sub)}</div>` : ""}</div>
        <div class="knob ${on ? "on" : ""}"></div>
      </button>`;
    const threat = cat.tiles.filter((x) => x.key in box.tiles && ["lookalike_domains", "new_domains"].includes(x.key));
    const regions = (this._box.rules || []).filter((r) => r.target_type === "country" && !r.scope && r.action === "block");
    const toggle = (key) => key in box.toggles;
    const devicesWith = (key) => this._box.targets.filter((t) => t.kind !== "box" && t.toggles[key] && (t.toggle_sources || {})[key] === "own").length;
    const mode = this._box.adblock_mode;
    return `
      <div class="card">
        <div class="card-title"><span>Advanced Threat Filtering</span></div>
        <div class="card-desc">Block traffic to and from dangerous sites. Applies to all devices.</div>
        ${threat.map((x) => row(x.label, "", box.tiles[x.key].blocked, `data-ctl-block="${x.key}"`)).join("")}
      </div>

      <div class="card">
        <div class="card-title"><span>Region Blocking</span></div>
        <div class="card-desc">Block traffic to and from specific countries. Applies to all devices.</div>
        ${toggle("regional_tlds") ? row("Block Regional TLDs", "Extends region blocks to domain endings.", box.toggles.regional_tlds, `data-ctl-toggle="regional_tlds"`) : ""}
        ${regions.map((r) => `
          <button class="row" data-rule="${esc(r.id)}">
            <div class="ico block"><ha-icon icon="mdi:flag-off-outline"></ha-icon></div>
            <div class="main"><div class="title">${esc(r.target_label)}</div><div class="sub">${esc(this._ruleSub(r, false))}</div></div>
            <ha-icon class="chev" icon="mdi:chevron-right"></ha-icon>
          </button>`).join("")}
        <div class="picker" style="padding:12px 20px">
          <div style="display:flex;gap:10px;align-items:center"><input id="region" maxlength="2" placeholder="Country code, e.g. RU" style="flex:1;min-width:0">
          <button class="sheet-btn" data-region-add="1" style="flex:none;width:auto;padding:0 18px">Add Region</button></div>
        </div>
      </div>

      ${toggle("bypass_prevention") ? `
      <div class="card">
        <div class="card-title"><span>Bypass Prevention</span></div>
        <div class="card-desc">Stop devices from using VPNs, encrypted DNS or relays to get around your filters. Applies to the devices that have it on (${devicesWith("bypass_prevention")} set on their own page).</div>
        ${row("Bypass Prevention", "", box.toggles.bypass_prevention, `data-ctl-toggle="bypass_prevention"`)}
      </div>` : ""}

      ${toggle("ad_block") ? `
      <div class="card">
        <div class="card-title"><span>Ad Block</span></div>
        <div class="card-desc">Block pop-up and embedded ads in browsers and apps.</div>
        ${row("Ad Block", "", box.toggles.ad_block, `data-ctl-toggle="ad_block"`)}
        ${mode ? `<div class="picker" style="padding:12px 20px"><label>Mode</label>
          <div class="segments" style="margin:0">
            <button class="${mode === "default" ? "on" : ""}" data-adblock-mode="default">Default</button>
            <button class="${mode === "strict" ? "on" : ""}" data-adblock-mode="strict">Strict</button>
          </div></div>` : ""}
      </div>` : ""}

      <div class="card">
        <div class="card-title"><span>Network-wide protection</span></div>
        ${this._toggleCircles(box)}
      </div>`;
  }

  _alarmsPage() {
    const alarms = this._box.alarms || [];
    return `<div class="card">${alarms.length ? alarms.map((a) => this._alarmRow(a)).join("") : `<div class="empty">No alarms.</div>`}</div>`;
  }

  _alarmRow(a) {
    const msg = a.message || `${a.type || "Alarm"}`;
    const who = [a.device, a.remote].filter(Boolean).join(" → ");
    return `
      <div class="event">
        <ha-icon icon="mdi:alert-circle-outline"></ha-icon>
        <div class="main"><div class="title">${esc(msg)}</div>
          <div class="sub">${esc(who)}${a.fired_at ? ` · ${esc(clock(a.fired_at))}` : ""}</div></div>
      </div>`;
  }

  // ---- the block sheet -------------------------------------------------------

  _openBlockSheet(targetKey, block) {
    const t = this._target(targetKey);
    if (!t) return;
    const isApp = block.startsWith("app:");
    const st = isApp ? t.apps[block.slice(4)] : t.tiles[block];
    const tile = this._state.catalog.tiles.find((x) => x.key === block);
    const label = isApp ? (this._box.apps[block.slice(4)] || block.slice(4)) : tile?.label;
    const title = isApp ? label : block === "internet" ? "Internet" : `All ${label} Sites`;
    this._sheet = { kind: "block", targetKey, block, st, title, icon: isApp ? (APP_ICONS[block.slice(4)] || "mdi:application-outline") : tile?.icon, mode: "menu" };
    this._render();
  }

  _openToggleSheet(targetKey, toggle, on) {
    const t = this._target(targetKey);
    const x = this._state.catalog.toggles.find((y) => y.key === toggle);
    const timed = (toggle === "emergency_access" && !on) || (toggle === "rules_active" && on);
    if (!timed) {
      this._call({ type: `${DOMAIN}/controls/toggle`, target: targetKey, toggle, on: !on }, `${x.label} ${on ? "off" : "on"}`);
      return;
    }
    this._sheet = { kind: "toggle", targetKey, toggle, title: x.label, icon: x.icon, sub: t?.name, mode: "menu", turnOn: !on };
    this._render();
  }

  _sheetHtml() {
    const s = this._sheet;
    let body;
    if (s.kind === "limit") {
      body = this._limitSheetBody(s);
    } else if (s.kind === "rule") {
      body = this._ruleSheetBody(s);
    } else if (s.kind === "newrule") {
      body = this._newRuleBody(s);
    } else if (s.kind === "userdevs") {
      body = this._userDevicesBody(s);
    } else if (s.kind === "userdel") {
      body = `<div class="picker"><div class="card-desc" style="padding:0 0 12px">Delete ${esc(s.sub)}? Its devices stay on the network and keep their own settings. This can't be undone.</div>
        <button class="sheet-btn solo red" data-user-delete-yes="1">Delete User</button></div>`;
    } else if (s.kind === "vpnpick") {
      const cur = (this._target(s.targetKey) || {}).vpn || "";
      const opt = (id, name, sub) => `
        <button class="row" data-vpn-use="${esc(id)}">
          <div class="ico"><ha-icon icon="${id ? "mdi:vpn" : "mdi:close-network-outline"}"></ha-icon></div>
          <div class="main"><div class="title">${esc(name)}</div>${sub ? `<div class="sub">${esc(sub)}</div>` : ""}</div>
          ${cur === id ? `<ha-icon class="chev" icon="mdi:check"></ha-icon>` : ""}
        </button>`;
      body = opt("", "Don't use a VPN", "") + (this._box.vpn_clients || []).map((c) =>
        opt(c.id, c.name, `${c.type_label} · ${c.connected ? "Connected" : c.enabled ? "Connecting" : "Off"}`)).join("");
    } else if (s.kind === "block" && s.mode === "schedule") {
      if (!s.sched || s.sched.mode === "always") s.sched = this._newSchedule({ mode: "daily" });
      body = `<div class="picker">${this._scheduleEditor(s.sched)}
        <button class="sheet-btn solo" data-block-sched="1">Block on This Schedule</button></div>`;
    } else if (s.kind === "toggle") {
      const verb = s.toggle === "rules_active" ? "Pause rules" : "Turn on";
      body = s.mode === "custom" ? this._customPicker(false) : `
        <div class="group-btns">
          <button class="sheet-btn" data-sheet-min="15">${verb} for 15 Minutes</button>
          <button class="sheet-btn" data-sheet-min="60">${verb} for 1 Hour</button>
          <button class="sheet-btn" data-sheet-mode="custom">${verb} for…</button>
        </div>
        <button class="sheet-btn solo red" data-sheet-min="0">${s.toggle === "rules_active" ? "Pause Until Turned Back On" : "Turn On Until Turned Off"}</button>`;
    } else if (s.mode === "custom") {
      body = this._customPicker(false);
    } else if (s.mode === "until") {
      body = this._customPicker(true);
    } else if (s.st?.blocked && !s.st.inherited) {
      body = `
        <button class="sheet-btn solo" data-sheet-unblock="1">Unblock</button>
        <div class="group-btns">
          <button class="sheet-btn" data-sheet-min="30">Block For 30 Minutes Instead</button>
          <button class="sheet-btn" data-sheet-min="60">Block For 1 Hour Instead</button>
          <button class="sheet-btn" data-sheet-mode="custom">Block For…</button>
        </div>
        <button class="sheet-btn solo" data-sheet-mode="schedule">Also Block on a Schedule…</button>
        ${s.st.ends_at ? `<button class="sheet-btn solo red" data-sheet-min="0">Always Block</button>` : ""}`;
    } else {
      body = `
        <div class="group-btns">
          <button class="sheet-btn" data-sheet-min="30">Block For 30 Minutes</button>
          <button class="sheet-btn" data-sheet-min="60">Block For 1 Hour</button>
          <button class="sheet-btn" data-sheet-mode="custom">Block For…</button>
        </div>
        <button class="sheet-btn solo" data-sheet-mode="until">Block Until…</button>
        <button class="sheet-btn solo" data-sheet-mode="schedule">Block on a Schedule…</button>
        <button class="sheet-btn solo red" data-sheet-min="0">Always Block</button>`;
    }
    const sub = s.kind === "limit"
      ? this._limitSheetSub(s)
      : ["rule", "newrule", "vpnpick", "userdevs", "userdel"].includes(s.kind)
      ? esc(s.sub || "")
      : s.kind === "toggle"
      ? esc(s.sub || "")
      : s.st?.blocked
        ? (s.st.inherited ? "Blocked by a group" : s.st.ends_at ? `Blocked until ${esc(clock(s.st.ends_at))}` : "Block On")
        : "Block Off";
    return `
      <div class="scrim" data-sheet-close="1">
        <div class="sheet" data-sheet-stop="1">
          <div class="sheet-head">
            <ha-icon class="lead" icon="${s.icon || "mdi:shield"}"></ha-icon>
            <div class="main"><div class="title">${esc(s.title)}</div><div class="sub">${sub}</div></div>
            <button class="icon-btn" data-sheet-close="1" title="Close"><ha-icon icon="mdi:close"></ha-icon></button>
          </div>
          <div class="sheet-body">${body}</div>
        </div>
      </div>`;
  }

  _customPicker(until) {
    if (until) {
      const d = new Date(Date.now() + 3600 * 1000);
      d.setSeconds(0, 0);
      const local = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
      return `
        <div class="picker">
          <label for="until">Block until</label>
          <input id="until" type="datetime-local" value="${local}">
          <button class="sheet-btn solo" data-sheet-until="1">Block</button>
        </div>`;
    }
    const chips = [15, 45, 90, 120, 180, 240, 480, 720, 1440];
    return `
      <div class="picker">
        <label>Pick a time</label>
        <div class="chips">${chips.map((m) => `<button class="chip" data-chip="${m}">${m < 60 ? `${m} min` : `${m / 60} h`}</button>`).join("")}</div>
        <label for="mins">Or minutes</label>
        <input id="mins" type="number" min="1" max="43200" value="90">
        <button class="sheet-btn solo" data-sheet-custom="1">Apply</button>
      </div>`;
  }

  _applySheet(minutes, until) {
    const s = this._sheet;
    this._sheet = null;
    if (s.kind === "toggle") {
      const x = this._state.catalog.toggles.find((y) => y.key === s.toggle);
      const text = minutes ? `${x.label} ${s.turnOn ? "on" : "off"} for ${minutes} min` : `${x.label} ${s.turnOn ? "on" : "off"}`;
      this._call({ type: `${DOMAIN}/controls/toggle`, target: s.targetKey, toggle: s.toggle, on: s.turnOn, minutes: minutes || null }, text);
      return;
    }
    const what = s.title;
    let text = `${what} blocked`;
    if (minutes) text = `${what} blocked for ${minutes < 60 ? `${minutes} min` : `${Math.round(minutes / 6) / 10} h`}`;
    if (until) text = `${what} blocked until ${clock(until)}`;
    this._call(
      { type: `${DOMAIN}/controls/block`, target: s.targetKey, block: s.block, minutes: minutes || null, until: until || null },
      text,
    );
  }

  // ---- events ---------------------------------------------------------------

  _bind() {
    const root = this.shadowRoot;
    root.querySelectorAll("[data-nav]").forEach((el) =>
      el.addEventListener("click", () => this._home(el.dataset.nav)));
    root.querySelectorAll("[data-open]").forEach((el) =>
      el.addEventListener("click", () => this._go({ page: "target", key: el.dataset.open })));
    root.querySelectorAll("[data-seg]").forEach((el) =>
      el.addEventListener("click", () => { this._segment = el.dataset.seg; this._render(); }));
    root.querySelectorAll("[data-block]").forEach((el) =>
      el.addEventListener("click", () => this._openBlockSheet(el.dataset.target, el.dataset.block)));
    root.querySelectorAll("[data-toggle]").forEach((el) =>
      el.addEventListener("click", () => this._openToggleSheet(el.dataset.target, el.dataset.toggle, el.dataset.on === "1")));

    const q = root.getElementById("q");
    if (q) {
      q.addEventListener("input", () => {
        this._query = q.value;
        const pos = q.selectionStart;
        this._render();
        const again = this.shadowRoot.getElementById("q");
        again.focus();
        again.setSelectionRange(pos, pos);
      });
    }

    root.querySelector('[data-act="back"]')?.addEventListener("click", () => this._back());
    root.querySelector('[data-act="refresh"]')?.addEventListener("click", async () => {
      if (!this._box) return this._load();
      await this._call({ type: `${DOMAIN}/controls/refresh` }, "Refreshed");
    });
    root.querySelector('[data-act="menu"]')?.addEventListener("click", () => {
      this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }));
    });
    root.querySelectorAll('[data-act="more"]').forEach((el) =>
      el.addEventListener("click", () => { this._showMore = !this._showMore; this._render(); }));

    // sheet
    root.querySelectorAll("[data-sheet-close]").forEach((el) =>
      el.addEventListener("click", (ev) => {
        if (ev.target.closest("[data-sheet-stop]") && !ev.currentTarget.classList.contains("icon-btn")) return;
        this._sheet = null;
        this._render();
      }));
    root.querySelectorAll("[data-sheet-min]").forEach((el) =>
      el.addEventListener("click", () => this._applySheet(Number(el.dataset.sheetMin) || null, null)));
    root.querySelectorAll("[data-sheet-mode]").forEach((el) =>
      el.addEventListener("click", () => { this._sheet.mode = el.dataset.sheetMode; this._render(); }));
    root.querySelectorAll("[data-chip]").forEach((el) =>
      el.addEventListener("click", () => {
        root.getElementById("mins").value = el.dataset.chip;
        root.querySelectorAll("[data-chip]").forEach((c) => c.classList.toggle("on", c === el));
      }));
    root.querySelector("[data-sheet-custom]")?.addEventListener("click", () => {
      const m = Number(root.getElementById("mins").value);
      if (!m || m < 1) return this._flash("Enter a number of minutes", true);
      this._applySheet(m, null);
    });
    root.querySelector("[data-sheet-until]")?.addEventListener("click", () => {
      const v = root.getElementById("until").value;
      const ts = v ? new Date(v).getTime() / 1000 : 0;
      if (!ts || ts <= Date.now() / 1000 + 30) return this._flash("Pick a time in the future", true);
      this._applySheet(null, ts);
    });
    root.querySelectorAll("[data-limit]").forEach((el) =>
      el.addEventListener("click", () => this._openLimitSheet(el.dataset.target, el.dataset.limit)));
    root.querySelectorAll("[data-limit-add]").forEach((el) =>
      el.addEventListener("click", () => this._openLimitSheet(el.dataset.target, null)));
    root.querySelectorAll("[data-limit-pick]").forEach((el) =>
      el.addEventListener("click", () => {
        const key = el.dataset.limitPick;
        const t = this._target(this._sheet.targetKey);
        Object.assign(this._sheet, {
          limit: key, lim: t?.time_limits?.[key] || null, mode: "quota",
          title: this._limitLabel(key), icon: this._limitIcon(key),
        });
        this._render();
      }));
    root.querySelector("[data-limit-set]")?.addEventListener("click", () => {
      const m = Number(root.getElementById("mins").value);
      if (!m || m < 1 || m > 1440) return this._flash("Pick between 1 and 1440 minutes", true);
      this._limitAction("set", m);
    });
    root.querySelectorAll("[data-limit-act]").forEach((el) =>
      el.addEventListener("click", () => this._limitAction(el.dataset.limitAct, Number(el.dataset.min) || null)));
    // rules
    const rq = root.getElementById("rq");
    if (rq) {
      rq.addEventListener("input", () => {
        this._ruleQuery = rq.value;
        const pos = rq.selectionStart;
        this._render();
        const again = this.shadowRoot.getElementById("rq");
        again.focus();
        again.setSelectionRange(pos, pos);
      });
    }
    root.querySelectorAll("[data-rule]").forEach((el) =>
      el.addEventListener("click", () => this._openRuleSheet(el.dataset.rule)));
    root.querySelectorAll("[data-rule-new]").forEach((el) =>
      el.addEventListener("click", () => this._openNewRule(el.dataset.ruleNew)));
    root.querySelectorAll("[data-rule-act]").forEach((el) =>
      el.addEventListener("click", () => this._ruleAction(el.dataset.ruleAct, Number(el.dataset.min) || null)));
    root.querySelector("[data-rule-save]")?.addEventListener("click", () => this._saveNewRule());
    root.querySelectorAll("[data-f]").forEach((el) => {
      const update = () => { this._sheet.form[el.dataset.f] = el.value; };
      el.addEventListener("input", update);
      el.addEventListener("change", update);
    });
    root.querySelectorAll("[data-faction]").forEach((el) =>
      el.addEventListener("click", () => {
        const f = this._sheet.form;
        f.action = el.dataset.faction;
        if (!this._matchAllowed(f.action, f.match)) {
          Object.assign(f, { match: f.action === "disturb" ? "app" : "internet", value: "" });
        }
        this._render();
      }));
    root.querySelectorAll("[data-qf]").forEach((el) =>
      el.addEventListener("click", () => { this._sheet.qos[el.dataset.qf] = el.dataset.qv; this._render(); }));
    root.querySelector("[data-qrate]")?.addEventListener("input", (e) => { this._sheet.qos.rate_limit = e.target.value; });
    root.querySelector("[data-rvia]")?.addEventListener("change", (e) => { this._sheet.route.via = e.target.value; });
    root.querySelector("[data-rstrict]")?.addEventListener("change", (e) => { this._sheet.route.strict = e.target.checked; });
    root.querySelectorAll("[data-rule-new-act]").forEach((el) =>
      el.addEventListener("click", () => this._openNewRule("", el.dataset.ruleNewAct)));
    root.querySelectorAll("[data-vpn-switch]").forEach((el) =>
      el.addEventListener("click", () => {
        const on = el.dataset.on === "1";
        const c = (this._box.vpn_clients || []).find((x) => x.id === el.dataset.vpnSwitch);
        this._call({ type: `${DOMAIN}/controls/vpn`, action: on ? "disconnect" : "connect", vpn: el.dataset.vpnSwitch },
          `${c ? c.name : "VPN"} ${on ? "disconnecting" : "connecting"}`);
      }));
    root.querySelectorAll("[data-vpn-use]").forEach((el) =>
      el.addEventListener("click", () => {
        const s = this._sheet;
        this._sheet = null;
        const vpn = el.dataset.vpnUse || null;
        const c = (this._box.vpn_clients || []).find((x) => x.id === vpn);
        this._call({ type: `${DOMAIN}/controls/vpn`, action: "use", target: s.targetKey, vpn },
          vpn ? `Now using ${c ? c.name : "the VPN"}` : "VPN off");
      }));
    root.querySelectorAll("[data-vpn-pick]").forEach((el) =>
      el.addEventListener("click", () => {
        const t = this._target(el.dataset.vpnPick);
        this._sheet = { kind: "vpnpick", targetKey: el.dataset.vpnPick, title: "VPN Client", icon: "mdi:vpn", sub: t?.name };
        this._render();
      }));
    root.querySelectorAll("[data-dlevel]").forEach((el) =>
      el.addEventListener("click", () => { this._sheet.dist.level = el.dataset.dlevel; this._render(); }));
    root.querySelectorAll("[data-dm]").forEach((el) =>
      el.addEventListener("input", () => { this._sheet.dist[el.dataset.dm] = el.value; }));
    root.querySelectorAll("[data-ctl-block]").forEach((el) =>
      el.addEventListener("click", () => {
        const box = this._box.targets.find((t) => t.kind === "box");
        const key = el.dataset.ctlBlock;
        const tile = this._state.catalog.tiles.find((x) => x.key === key);
        const on = el.dataset.on === "1";
        this._call(on
          ? { type: `${DOMAIN}/controls/unblock`, target: box.key, block: key }
          : { type: `${DOMAIN}/controls/block`, target: box.key, block: key, minutes: null, until: null },
          `${tile?.label || key} ${on ? "off" : "on"}`);
      }));
    root.querySelectorAll("[data-ctl-toggle]").forEach((el) =>
      el.addEventListener("click", () => {
        const box = this._box.targets.find((t) => t.kind === "box");
        const key = el.dataset.ctlToggle;
        const on = el.dataset.on !== "1";
        const label = (this._state.catalog.toggles.find((x) => x.key === key) || {}).label || key;
        this._call({ type: `${DOMAIN}/controls/toggle`, target: box.key, toggle: key, on, minutes: null }, `${label} ${on ? "on" : "off"}`);
      }));
    root.querySelector("[data-user-create]")?.addEventListener("click", () => {
      const name = (this.shadowRoot.getElementById("new-user").value || "").trim();
      if (!name) return this._flash("Enter a name", true);
      this._call({ type: `${DOMAIN}/controls/users`, action: "create", name }, `${name} created`);
    });
    root.querySelector("[data-user-rename]")?.addEventListener("click", (ev) => {
      const name = (this.shadowRoot.getElementById("user-name").value || "").trim();
      if (!name) return this._flash("Enter a name", true);
      this._call({ type: `${DOMAIN}/controls/users`, action: "rename", target: ev.currentTarget.dataset.userRename, name }, `Renamed to ${name}`);
    });
    root.querySelector("[data-user-delete]")?.addEventListener("click", (ev) => {
      const t = this._target(ev.currentTarget.dataset.userDelete);
      this._sheet = { kind: "userdel", targetKey: t.key, title: "Delete User", icon: "mdi:account-remove", sub: t.name };
      this._render();
    });
    root.querySelector("[data-user-delete-yes]")?.addEventListener("click", async () => {
      const s = this._sheet;
      this._sheet = null;
      await this._call({ type: `${DOMAIN}/controls/users`, action: "delete", target: s.targetKey }, `${s.sub} deleted`);
      this._home("users");
    });
    root.querySelector("[data-user-devs]")?.addEventListener("click", (ev) => {
      const key = ev.currentTarget.dataset.userDevs;
      const t = this._target(key);
      this._sheet = { kind: "userdevs", targetKey: key, title: "Manage Devices", icon: "mdi:devices", sub: t?.name,
        picked: [...((this._box.user_devices || {})[key] || [])] };
      this._render();
    });
    root.querySelectorAll("[data-udev]").forEach((el) =>
      el.addEventListener("change", () => {
        const s = this._sheet;
        const k = el.dataset.udev;
        s.picked = el.checked ? [...new Set([...s.picked, k])] : s.picked.filter((x) => x !== k);
      }));
    root.querySelector("[data-udev-save]")?.addEventListener("click", () => {
      const s = this._sheet;
      this._sheet = null;
      this._call({ type: `${DOMAIN}/controls/users`, action: "devices", target: s.targetKey, devices: s.picked },
        `${s.sub}: ${s.picked.length} device${s.picked.length === 1 ? "" : "s"}`);
    });
    root.querySelector("[data-quarantine]")?.addEventListener("change", (ev) => {
      if (!ev.target.value) return;
      this._call({ type: `${DOMAIN}/controls/users`, action: "quarantine", target: ev.target.value }, "Quarantine group set");
    });
    root.querySelector("[data-plan-save]")?.addEventListener("click", () => {
      const totalGb = Number(this.shadowRoot.getElementById("plan-gb").value);
      const day = Number(this.shadowRoot.getElementById("plan-day").value);
      if (!(totalGb > 0)) return this._flash("Enter the plan size in GB", true);
      if (!(day >= 1 && day <= 31)) return this._flash("The reset day is 1 to 31", true);
      this._call({ type: `${DOMAIN}/controls/users`, action: "data_plan", total_gb: totalGb, reset_day: day }, "Data plan saved");
    });
    root.querySelectorAll("[data-scan]").forEach((el) =>
      el.addEventListener("click", () => {
        const kind = el.dataset.scan;
        const text = { open_ports: "Open port scan finished", vulnerabilities: "Vulnerability scan started", stop: "Scan stopped" }[kind];
        this._call({ type: `${DOMAIN}/controls/scan`, action: kind }, text);
      }));
    root.querySelector("[data-dns-add]")?.addEventListener("click", () => {
      const domain = (this.shadowRoot.getElementById("dns-domain").value || "").trim();
      const address = (this.shadowRoot.getElementById("dns-ip").value || "").trim();
      if (!domain || !address) return this._flash("Enter a domain and an IP address", true);
      this._call({ type: `${DOMAIN}/controls/scan`, action: "dns", domain, address }, `${domain} → ${address} added`);
    });
    root.querySelectorAll("[data-dap-learn]").forEach((el) =>
      el.addEventListener("click", () => this._call(
        { type: `${DOMAIN}/controls/scan`, action: "dap_learn", target: el.dataset.dapLearn },
        "Active Protect learning restarted")));
    root.querySelectorAll("[data-adblock-mode]").forEach((el) =>
      el.addEventListener("click", () => this._call(
        { type: `${DOMAIN}/controls/rule`, action: "adblock_mode", rule: { mode: el.dataset.adblockMode } },
        `Ad Block mode: ${el.dataset.adblockMode}`)));
    root.querySelector("[data-region-add]")?.addEventListener("click", () => {
      const code = (this.shadowRoot.getElementById("region").value || "").trim().toUpperCase();
      if (!/^[A-Z]{2}$/.test(code)) return this._flash("Use a two-letter country code like RU", true);
      this._call({ type: `${DOMAIN}/controls/rule`, action: "add", rule: { action: "block", match: "country", value: code, scope: null } },
        `${code} blocked`);
    });
    root.querySelector("[data-fmatch]")?.addEventListener("change", (ev) => {
      Object.assign(this._sheet.form, { match: ev.target.value, value: "" });
      this._render();
    });
    root.querySelectorAll("[data-smode]").forEach((el) =>
      el.addEventListener("click", () => { this._sheet.sched.mode = el.dataset.smode; this._render(); }));
    root.querySelectorAll("[data-day]").forEach((el) =>
      el.addEventListener("click", () => {
        const days = this._sheet.sched.days;
        const d = el.dataset.day;
        this._sheet.sched.days = days.includes(d) ? days.filter((x) => x !== d) : [...days, d];
        this._render();
      }));
    root.querySelectorAll("[data-sf]").forEach((el) =>
      el.addEventListener("change", () => { this._sheet.sched[el.dataset.sf] = el.value; }));
    root.querySelectorAll("[data-sts]").forEach((el) =>
      el.addEventListener("change", () => {
        const ts = el.value ? new Date(el.value).getTime() / 1000 : 0;
        if (ts) this._sheet.sched[el.dataset.sts] = ts;
      }));
    root.querySelector("[data-block-sched]")?.addEventListener("click", () => {
      const s = this._sheet;
      if (s.sched.mode === "weekly" && !s.sched.days.length) return this._flash("Pick at least one day", true);
      this._sheet = null;
      this._call(
        { type: `${DOMAIN}/controls/block`, target: s.targetKey, block: s.block, schedule: this._schedulePayload(s.sched) },
        `${s.title} blocked on a schedule`,
      );
    });
    root.querySelector("[data-sheet-unblock]")?.addEventListener("click", () => {
      const s = this._sheet;
      this._sheet = null;
      this._call({ type: `${DOMAIN}/controls/unblock`, target: s.targetKey, block: s.block }, `${s.title} unblocked`);
    });
  }
}

customElements.define("local-firewalla-panel", LocalFirewallaPanel);
