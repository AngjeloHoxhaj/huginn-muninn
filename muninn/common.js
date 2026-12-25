import { normalizeServer } from "./pairlink.js";

// Shared helpers for the Phase 2 modules (trackpad.js, terminal.js).
export const $ = (s, r = document) => r.querySelector(s);

export const el = (tag, props = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  n.append(...kids);
  return n;
};

export const getToken = () => localStorage.getItem("muninn.token");
export const haptic = (ms = 10) => navigator.vibrate?.(ms);

// Where Huginn lives. "" = the page itself was served by Huginn (browser / PWA). The Android app, whose UI is
// bundled in the APK, stores the PC's address here when it pairs.
const SERVER_KEY = "muninn.server";
export const isNative = () => !!window.Capacitor?.isNativePlatform?.();
export const serverBase = () => localStorage.getItem(SERVER_KEY) || "";
export function setServer(url) {
  const n = normalizeServer(url);
  if (n) localStorage.setItem(SERVER_KEY, n); else localStorage.removeItem(SERVER_KEY);
  return n;
}
export const apiUrl = (path) => serverBase() + path;

export function wsUrl(path) {
  const base = serverBase();
  const origin = base ? base.replace(/^http/, "ws") : `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}`;
  return `${origin}${path}?token=${encodeURIComponent(getToken())}`;
}

export async function apiGet(path) {
  const r = await fetch(apiUrl(path), { headers: { Authorization: `Bearer ${getToken()}` } });
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
  return r.json();
}

/**
 * WebSocket with heartbeat and automatic reconnect (exponential backoff + jitter).
 * Call start()/stop() as the owning tab becomes visible/hidden.
 */
export class ManagedSocket {
  constructor(path, { onopen, onmessage, onclose } = {}) {
    Object.assign(this, { path, onopen, onmessage, onclose });
    this.ws = null; this.timer = null; this.pingTimer = null; this.attempt = 0; this.stopped = true;
  }
  get isOpen() { return this.ws?.readyState === WebSocket.OPEN; }
  get buffered() { return this.ws?.bufferedAmount ?? 0; }

  start() {
    if (!this.stopped || !getToken()) return;
    this.stopped = false; this.attempt = 0; this._open();
  }
  stop() {
    this.stopped = true;
    clearTimeout(this.timer); clearInterval(this.pingTimer);
    const ws = this.ws; this.ws = null;
    if (ws) { ws.onclose = null; ws.close(); this.onclose?.(true); }
  }
  send(obj) {
    if (!this.isOpen) return false;
    this.ws.send(JSON.stringify(obj));
    return true;
  }
  _open() {
    if (this.stopped || !getToken()) return;
    const ws = new WebSocket(wsUrl(this.path));
    this.ws = ws;
    ws.onopen = () => {
      this.attempt = 0;
      clearInterval(this.pingTimer);
      this.pingTimer = setInterval(() => this.send({ t: "ping", ts: performance.now() }), 10000);
      this.onopen?.();
    };
    ws.onmessage = (ev) => {
      let m; try { m = JSON.parse(ev.data); } catch { return; }
      if (m.t !== "pong") this.onmessage?.(m);
    };
    ws.onclose = () => {
      clearInterval(this.pingTimer);
      this.onclose?.(false);
      if (this.stopped) return;
      const delay = Math.min(15000, 500 * 2 ** this.attempt++) * (0.75 + Math.random() * 0.5);
      this.timer = setTimeout(() => this._open(), delay);
    };
  }
}

/** Calls fn(active) whenever `tabName` becomes (in)active or the page is hidden/shown. */
export function onTabActive(tabName, fn) {
  let current = null, visible = !document.hidden;
  const apply = () => fn(current === tabName && visible);
  document.addEventListener("muninn:tab", (e) => { current = e.detail; apply(); });
  document.addEventListener("visibilitychange", () => { visible = !document.hidden; apply(); });
}
