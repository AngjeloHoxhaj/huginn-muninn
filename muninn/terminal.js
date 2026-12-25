// Blank interactive terminal (xterm.js) with just Shift / Ctrl / Clear. Talks to Huginn's /ws/terminal in raw (PTY) mode.
import { $, apiGet, haptic, ManagedSocket, onTabActive } from "./common.js";
import { applyModifiers, chunk } from "./termkeys.js";

let term = null, fit = null, config = null, started = false, quickExits = 0, lastStart = 0;
const mods = { ctrl: false, shift: false };
const screen = $("#term-screen");

// xterm.js is only downloaded the first time the Terminal tab is opened.
const loadScript = (src) => new Promise((resolve, reject) => {
  const s = document.createElement("script");
  s.src = src; s.onload = resolve; s.onerror = () => reject(new Error(`cannot load ${src}`));
  document.head.append(s);
});
async function ensureLibs() {
  if (window.Terminal && window.FitAddon) return;
  await loadScript("vendor/xterm.js");
  await loadScript("vendor/addon-fit.js");
}

async function ensureTerminal() {
  if (term) return;
  await ensureLibs();
  term = new window.Terminal({
    fontFamily: 'ui-monospace, "DejaVu Sans Mono", Menlo, monospace', fontSize: 13, scrollback: 5000, cursorBlink: true,
    theme: { background: "#000000", foreground: "#e8e8ea", cursor: "#ff3b30", selectionBackground: "#ff3b3055" },
  });
  fit = new window.FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open(screen);
  term.onData(onData);
  term.onResize(({ cols, rows }) => sock.send({ t: "raw_resize", cols, rows }));
  new ResizeObserver(() => doFit()).observe(screen);
}
function doFit() { if (term && screen.offsetParent !== null) { try { fit.fit(); } catch { /* not laid out yet */ } } }

function send(data) { for (const piece of chunk(data)) sock.send({ t: "raw_input", data: piece }); }

// ---------- Shift / Ctrl: one-shot modifiers for the phone keyboard ----------
function showMods() {
  $("#term-ctrl").classList.toggle("on", mods.ctrl);
  $("#term-shift").classList.toggle("on", mods.shift);
}
function onData(d) {
  const { data, used } = applyModifiers(d, mods);
  if (used) { mods.ctrl = mods.shift = false; showMods(); }
  send(data);
}
// Pressing these must not take focus from the terminal (that would close the keyboard).
const keyButton = (id, fn) => $(id).addEventListener("pointerdown", (e) => { e.preventDefault(); haptic(8); fn(); });
keyButton("#term-ctrl", () => { mods.ctrl = !mods.ctrl; showMods(); });
keyButton("#term-shift", () => { mods.shift = !mods.shift; showMods(); });
keyButton("#term-clear", () => { if (!term) return; term.clear(); send("\x0c"); });   // clear scrollback + redraw the prompt

// ---------- socket ----------
function startShell() {
  lastStart = performance.now();
  sock.send({ t: "raw_start", cols: term.cols, rows: term.rows });
}
const sock = new ManagedSocket("/ws/terminal", {
  onopen() { doFit(); startShell(); },
  onmessage(m) {
    if (m.t === "raw_out") term.write(m.data);
    else if (m.t === "raw_exit") {
      term.write("\r\n\x1b[2m[shell exited]\x1b[0m\r\n");
      quickExits = performance.now() - lastStart < 2000 ? quickExits + 1 : 0;
      if (quickExits < 3) setTimeout(startShell, 300);        // `exit` opens a fresh shell, but never loops forever
      else term.write("\x1b[31m[the shell keeps exiting immediately; check terminal.raw_shell]\x1b[0m\r\n");
    } else if (m.t === "error") term.write(`\r\n\x1b[31m${m.message}\x1b[0m\r\n`);
  },
  onclose(final) { if (!final && term) term.write("\r\n\x1b[2m[disconnected, reconnecting…]\x1b[0m\r\n"); },
});

// ---------- lifecycle ----------
function showDisabled(text) {
  const msg = $("#term-msg");
  if (text) msg.textContent = text;
  msg.hidden = false;
  screen.hidden = true;
  $("#term-keys").hidden = true;
}
onTabActive("terminal", async (active) => {
  if (!active) return;                    // keep the shell alive while you visit other tabs
  if (!config) {
    try { config = await apiGet("/api/terminal/config"); }
    catch (e) { showDisabled(`Cannot reach Huginn: ${e.message}`); return; }
  }
  if (!config.raw_enabled) { showDisabled(); return; }
  $("#term-msg").hidden = true;
  screen.hidden = false;
  $("#term-keys").hidden = false;
  try { await ensureTerminal(); } catch (e) { showDisabled(e.message); return; }
  requestAnimationFrame(doFit);
  if (!started) { started = true; sock.start(); }
});
