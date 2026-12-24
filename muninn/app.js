import { Sha256 } from "./sha256.js";
import "./trackpad.js";   // Phase 2: self-initialising tab modules
import "./terminal.js";
import "./device.js";
import "./media.js";

// ---------- helpers (no innerHTML anywhere: file names are untrusted) ----------
const $ = (s, r = document) => r.querySelector(s);
const el = (tag, props = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  n.append(...kids);
  return n;
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const fmtSize = (n) => {
  if (n == null) return "";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i ? 1 : 0)} ${u[i]}`;
};
const haptic = (ms = 10) => navigator.vibrate?.(ms);

class ApiError extends Error {
  constructor(status, message, extra = {}) { super(message); this.status = status; this.extra = extra; }
}

// ---------- auth + api ----------
const auth = {
  get token() { return localStorage.getItem("muninn.token"); },
  set(token) { localStorage.setItem("muninn.token", token); },
  clear() { localStorage.removeItem("muninn.token"); },
};

async function api(path, { method = "GET", json, body, headers = {} } = {}) {
  const h = { ...headers };
  if (auth.token) h.Authorization = `Bearer ${auth.token}`;
  if (json !== undefined) { h["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  const r = await fetch(path, { method, headers: h, body });
  if (r.status === 401 && auth.token) {
    auth.clear(); socket.stop(); renderConnect(); showTab("connect");
    throw new ApiError(401, "Not paired");
  }
  if (!r.ok) {
    let extra = {};
    try { extra = await r.json(); } catch { /* not json */ }
    throw new ApiError(r.status, extra.detail || r.statusText, extra);
  }
  return r.json();
}

// ---------- tabs ----------
function showTab(name) {
  document.querySelectorAll(".tab").forEach((s) => (s.hidden = s.id !== `tab-${name}`));
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  location.replace(`#${name}`.replace("#pair", "#connect"));
  document.dispatchEvent(new CustomEvent("muninn:tab", { detail: name }));
  if (name === "files" && auth.token) loadDir(state.cwd);
  if (name === "connect") renderConnect();
}
document.querySelectorAll("#tabs button").forEach((b) =>
  b.addEventListener("click", () => { haptic(); showTab(b.dataset.tab); }));

// ---------- websocket: heartbeat, RTT, reconnect with exponential backoff ----------
const socket = {
  ws: null, timer: null, attempt: 0, stopped: true, pingTimer: null,
  start() { this.stopped = false; this.attempt = 0; this.open(); },
  stop() { this.stopped = true; clearTimeout(this.timer); clearInterval(this.pingTimer); this.ws?.close(); setRtt(null); },
  open() {
    if (this.stopped || !auth.token) return;
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${scheme}://${location.host}/ws?token=${encodeURIComponent(auth.token)}`);
    this.ws = ws;
    ws.onopen = () => {
      this.attempt = 0;
      clearInterval(this.pingTimer);
      const ping = () => ws.readyState === 1 && ws.send(JSON.stringify({ t: "ping", ts: performance.now() }));
      ping();
      this.pingTimer = setInterval(ping, 5000);
    };
    ws.onmessage = (ev) => {
      try {
        const m = JSON.parse(ev.data);
        if (m.t === "pong") setRtt(Math.round(performance.now() - m.ts));
      } catch { /* ignore */ }
    };
    ws.onclose = () => {
      clearInterval(this.pingTimer);
      setRtt(null);
      if (this.stopped) return;
      const delay = Math.min(15000, 500 * 2 ** this.attempt++) * (0.75 + Math.random() * 0.5);
      this.timer = setTimeout(() => this.open(), delay);
    };
  },
};
function setRtt(ms) {
  const n = $("#rtt");
  document.dispatchEvent(new CustomEvent("muninn:rtt", { detail: ms }));
  if (ms == null) { n.textContent = "offline"; n.className = "rtt off"; return; }
  n.textContent = `${ms} ms`;
  n.className = "rtt " + (ms < 60 ? "good" : ms < 200 ? "mid" : "bad");
}

// ---------- connect tab ----------
async function pair(code, deviceName) {
  const msg = $("#connect-msg");
  msg.className = "msg"; msg.textContent = "Pairing…";
  try {
    const r = await api("/api/pair", { method: "POST", json: { code, device_name: deviceName } });
    auth.set(r.token);
    msg.textContent = "";
    socket.start(); renderConnect(); showTab("files");
  } catch (e) {
    msg.className = "msg err"; msg.textContent = e.message;
  }
}

async function renderConnect() {
  const paired = !!auth.token;
  $("#connect-unpaired").hidden = paired;
  $("#connect-paired").hidden = !paired;
  if (!paired) return;
  try {
    const [st, devs] = await Promise.all([api("/api/status"), api("/api/devices")]);
    const dl = $("#connect-info");
    dl.replaceChildren(
      el("dt", {}, "PC"), el("dd", {}, st.hostname),
      el("dt", {}, "This device"), el("dd", {}, st.device.name),
      el("dt", {}, "Huginn"), el("dd", {}, `v${st.version}`),
      el("dt", {}, "Secure context"), el("dd", {}, window.isSecureContext ? "yes (HTTPS)" : "no (plain HTTP: PWA install/sensors limited)"),
    );
    $("#device-list").replaceChildren(...devs.devices.map((d) =>
      el("li", {},
        el("span", { class: "name" }, el("b", {}, d.name), el("small", {}, d.id === st.device.id ? "this device" : d.id)),
        el("span", { class: "acts" }, el("button", { onclick: async () => {
          if (!confirm(`Revoke "${d.name}"?`)) return;
          await api(`/api/devices/${d.id}`, { method: "DELETE" }).catch(() => {});
          if (d.id === st.device.id) { auth.clear(); socket.stop(); }
          renderConnect();
        } }, "Revoke")))));
  } catch { /* 401 handled in api() */ }
}
$("#btn-pair").addEventListener("click", () => pair($("#pair-code").value, $("#device-name").value));
$("#btn-unpair").addEventListener("click", () => { auth.clear(); socket.stop(); renderConnect(); });

// ---------- files tab ----------
const state = { cwd: "" };
const ICONS = [[/^image\//, "🖼"], [/^audio\//, "🎵"], [/^video\//, "🎬"], [/^text\//, "📄"],
  [/pdf/, "📕"], [/zip|tar|compressed|7z|rar/, "📦"]];
const iconFor = (e) => (e.is_dir ? "📁" : (ICONS.find(([re]) => re.test(e.mime || ""))?.[1] ?? "📄"));

function renderCrumbs() {
  const parts = state.cwd ? state.cwd.split("/") : [];
  const box = $("#crumbs");
  box.replaceChildren(el("button", { onclick: () => loadDir("") }, "PC"));
  parts.forEach((p, i) => box.append(el("button", { onclick: () => loadDir(parts.slice(0, i + 1).join("/")) }, p)));
}

async function loadDir(path, search = "") {
  state.cwd = path;
  renderCrumbs();
  const msg = $("#files-msg");
  msg.className = "msg"; msg.textContent = "Loading…";
  try {
    const q = search
      ? `/api/files/search?path=${encodeURIComponent(path)}&q=${encodeURIComponent(search)}`
      : `/api/files?path=${encodeURIComponent(path)}`;
    const data = await api(q);
    msg.textContent = data.entries.length ? (data.truncated ? "Showing first results only." : "") : "Empty.";
    $("#filelist").replaceChildren(...data.entries.map(renderEntry));
  } catch (e) {
    msg.className = "msg err"; msg.textContent = e.message;
  }
}

function renderEntry(e) {
  const open = () => { haptic(); e.is_dir ? loadDir(e.path) : download(e); };
  const acts = el("span", { class: "acts" });
  if (state.cwd) {  // roots themselves cannot be renamed/deleted
    if (!e.is_dir) acts.append(el("button", { title: "Download", onclick: () => download(e) }, "⬇"));
    acts.append(
      el("button", { title: "Rename", onclick: () => renameEntry(e) }, "✎"),
      el("button", { title: "Delete", onclick: () => deleteEntry(e) }, "🗑"));
  }
  return el("li", {},
    el("span", { class: "icon" }, iconFor(e)),
    el("span", { class: "name", onclick: open }, el("b", {}, e.name),
      el("small", {}, e.is_dir ? "" : `${fmtSize(e.size)} · ${new Date(e.mtime * 1000).toLocaleDateString()}`)),
    acts);
}

async function download(e) {
  try {
    const { url } = await api("/api/files/link", { method: "POST", json: { path: e.path } });
    const a = el("a", { href: url, download: e.name });
    document.body.append(a); a.click(); a.remove();
  } catch (err) { flash(err.message); }
}
async function renameEntry(e) {
  const name = prompt("New name", e.name);
  if (!name || name === e.name) return;
  try { await api("/api/files/rename", { method: "POST", json: { path: e.path, new_name: name } }); loadDir(state.cwd); }
  catch (err) { flash(err.message); }
}
async function deleteEntry(e) {
  if (!confirm(`Move "${e.name}" to Huginn's trash?`)) return;
  try { await api(`/api/files?path=${encodeURIComponent(e.path)}`, { method: "DELETE" }); loadDir(state.cwd); }
  catch (err) { flash(err.message); }
}
function flash(text) { const m = $("#files-msg"); m.className = "msg err"; m.textContent = text; }

$("#search").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && state.cwd) loadDir(state.cwd, ev.target.value.trim());
  else if (ev.key === "Enter") flash("Open a folder first, then search inside it.");
});
$("#search").addEventListener("search", (ev) => { if (!ev.target.value && state.cwd) loadDir(state.cwd); });
$("#btn-mkdir").addEventListener("click", async () => {
  if (!state.cwd) return flash("Open a folder first.");
  const name = prompt("Folder name");
  if (!name) return;
  try { await api("/api/files/mkdir", { method: "POST", json: { path: state.cwd, name } }); loadDir(state.cwd); }
  catch (err) { flash(err.message); }
});

// ---------- uploads: SHA-256, chunked, resumable ----------
const CHUNK = 4 * 1024 * 1024;

async function hashFile(file, onProgress) {
  const h = new Sha256();
  for (let o = 0; o < file.size; o += CHUNK) {
    h.update(new Uint8Array(await file.slice(o, o + CHUNK).arrayBuffer()));
    onProgress(Math.min(o + CHUNK, file.size) / file.size);
  }
  return h.hex();
}

async function uploadFile(file, destPath, setStatus) {
  setStatus("hashing", 0);
  const sha = await hashFile(file, (p) => setStatus("hashing", p));
  const up = await api("/api/uploads", { method: "POST", json: { path: destPath, name: file.name, size: file.size } });
  let offset = up.offset, retries = 0;
  while (offset < file.size) {
    const end = Math.min(offset + CHUNK, file.size);
    try {
      const r = await api(`/api/uploads/${up.id}?offset=${offset}`, {
        method: "PATCH", body: file.slice(offset, end), headers: { "Content-Type": "application/octet-stream" } });
      offset = r.offset; retries = 0;
      setStatus("uploading", offset / file.size);
    } catch (e) {
      if (e.status === 409 && e.extra.offset !== undefined) { offset = e.extra.offset; continue; }
      if (e.status && e.status < 500) throw e;           // real HTTP error: give up
      if (++retries > 6) throw e;                        // network error: back off and resume
      await sleep(Math.min(1000 * 2 ** retries, 15000));
      try { offset = (await api(`/api/uploads/${up.id}`)).offset; } catch { /* retry loop continues */ }
    }
  }
  return api(`/api/uploads/${up.id}/finish`, { method: "POST", json: { sha256: sha } });
}

$("#btn-upload").addEventListener("click", () => {
  if (!state.cwd) return flash("Open a folder (e.g. Inbox) to upload into.");
  $("#file-input").click();
});
$("#file-input").addEventListener("change", async (ev) => {
  const files = [...ev.target.files];
  ev.target.value = "";
  const dest = state.cwd;
  for (const file of files) {
    const bar = el("i");
    const label = el("span", {}, file.name);
    const row = el("div", { class: "upload-row" }, label, el("div", { class: "bar" }, bar));
    $("#uploads").append(row);
    try {
      await uploadFile(file, dest, (phase, p) => { label.textContent = `${file.name} — ${phase} ${Math.round(p * 100)}%`; bar.style.width = `${p * 100}%`; });
      label.textContent = `${file.name} — done ✓`;
    } catch (e) {
      label.textContent = `${file.name} — failed: ${e.message}`;
    }
    setTimeout(() => row.remove(), 6000);
  }
  if (state.cwd === dest) loadDir(dest);
});

// ---------- boot ----------
async function boot() {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
  const m = location.hash.match(/^#pair=([A-Za-z0-9-]+)/);
  if (m) {
    history.replaceState(null, "", location.pathname);   // keep the code out of history
    await pair(m[1], $("#device-name").value);
    return;
  }
  const initial = (location.hash || "#connect").slice(1);
  if (auth.token) { socket.start(); showTab(document.getElementById(`tab-${initial}`) ? initial : "files"); }
  else showTab("connect");
}
boot();
