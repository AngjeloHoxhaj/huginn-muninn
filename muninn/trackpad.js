// Touchpad, buttons, scroll and optional gyro air-mouse. Talks to Huginn's /ws/input.
import { $, haptic, ManagedSocket, onTabActive } from "./common.js";

const DEFAULTS = { sens: 1.4, natural: true, deadzone: 1.0, gain: 14, mode: "flat",
                   invertX: false, invertY: false, clutch: true };
const settings = { ...DEFAULTS, ...JSON.parse(localStorage.getItem("muninn.trackpad") || "{}") };
const saveSettings = () => localStorage.setItem("muninn.trackpad", JSON.stringify(settings));

const TAP_MS = 250, TAP_SLOP_PX = 10, DOUBLE_TAP_MS = 300, TWO_TAP_MS = 300;
let caps = null;
let rateHz = 60;

// ---------- outgoing stream: coalesced, rate-capped, bounded ----------
const out = { dx: 0, dy: 0, sx: 0, sy: 0 };
const sock = new ManagedSocket("/ws/input", {
  onmessage(m) {
    if (m.t === "caps") { caps = m; rateHz = m.max_rate_hz || 60; renderBanner(); restartFlushLoop(); }
    if (m.t === "error") showBanner(`Input error: ${m.message}`);
  },
  onclose(final) { if (!final) showBanner("Reconnecting to PC…"); gyroStop(false); },
});

let flushTimer = null;
function restartFlushLoop() {
  clearInterval(flushTimer);
  flushTimer = setInterval(flush, Math.max(4, Math.round(1000 / rateHz)));
}
function flush() {
  const hasMove = out.dx || out.dy, hasScroll = out.sx || out.sy;
  if (!hasMove && !hasScroll) return;
  if (!sock.isOpen || sock.buffered > 65536) { out.dx = out.dy = out.sx = out.sy = 0; return; }  // drop, never queue up
  if (hasMove) sock.send({ t: "m", dx: +out.dx.toFixed(2), dy: +out.dy.toFixed(2) });
  if (hasScroll) sock.send({ t: "s", dx: +out.sx.toFixed(2), dy: +out.sy.toFixed(2) });
  out.dx = out.dy = out.sx = out.sy = 0;
}
const button = (b, a) => { flush(); sock.send({ t: "b", b, a }); };

// ---------- banner ----------
function showBanner(text) { const b = $("#tp-banner"); b.textContent = text; b.hidden = !text; }
function renderBanner() {
  if (!caps) return showBanner("Connecting…");
  if (!caps.available) {
    showBanner(`${caps.reason}${caps.hint ? "  —  " + caps.hint : ""}`);
    $("#pad").classList.add("disabled");
  } else {
    showBanner(caps.backend === "mock" ? "Dry-run mode: Huginn records input but does not move the pointer." : "");
    $("#pad").classList.remove("disabled");
  }
}

// ---------- touch gestures ----------
const pad = $("#pad");
const touches = new Map();           // identifier -> {x, y}
let t0 = 0, moved = 0, lastTapEnd = 0, dragging = false;
let twoStart = 0, twoMoved = 0, wasTwo = false;
let padTouched = false;

const center = () => {
  let x = 0, y = 0;
  for (const t of touches.values()) { x += t.x; y += t.y; }
  return { x: x / touches.size, y: y / touches.size };
};

pad.addEventListener("touchstart", (e) => {
  e.preventDefault();
  padTouched = true;
  for (const t of e.changedTouches) touches.set(t.identifier, { x: t.clientX, y: t.clientY });
  if (touches.size === 1) {
    t0 = performance.now(); moved = 0; wasTwo = false;
    if (t0 - lastTapEnd < DOUBLE_TAP_MS) { dragging = true; button("left", "down"); haptic(12); }
  } else if (touches.size === 2) {
    twoStart = performance.now(); twoMoved = 0; wasTwo = true;
  }
}, { passive: false });

pad.addEventListener("touchmove", (e) => {
  e.preventDefault();
  const before = touches.size ? center() : null;
  for (const t of e.changedTouches) if (touches.has(t.identifier)) touches.set(t.identifier, { x: t.clientX, y: t.clientY });
  if (!before) return;
  const now = center();
  const dx = now.x - before.x, dy = now.y - before.y;
  if (touches.size === 1) {
    moved += Math.abs(dx) + Math.abs(dy);
    out.dx += dx * settings.sens; out.dy += dy * settings.sens;
  } else if (touches.size === 2) {
    twoMoved += Math.abs(dx) + Math.abs(dy);
    const dir = settings.natural ? -1 : 1;   // natural: content follows the fingers
    out.sx += dir * dx * settings.sens; out.sy += dir * dy * settings.sens;
  }
}, { passive: false });

function endTouch(e) {
  e.preventDefault();
  const wasCount = touches.size;
  for (const t of e.changedTouches) touches.delete(t.identifier);
  const now = performance.now();
  if (wasCount === 2 && touches.size < 2 && wasTwo && twoMoved < TAP_SLOP_PX && now - twoStart < TWO_TAP_MS) {
    button("right", "click"); haptic(15); wasTwo = false; lastTapEnd = 0;
  }
  if (touches.size === 0) {
    padTouched = false;
    if (dragging) { button("left", "up"); dragging = false; lastTapEnd = 0; }
    else if (!wasTwo && moved < TAP_SLOP_PX && now - t0 < TAP_MS) {
      button("left", "click"); haptic(10); lastTapEnd = now;
    }
    wasTwo = false;
  }
}
pad.addEventListener("touchend", endTouch, { passive: false });
pad.addEventListener("touchcancel", (e) => {
  endTouch(e);
  if (dragging) { button("left", "up"); dragging = false; }
}, { passive: false });

// ---------- explicit hold buttons (for thumb drag-and-drop) ----------
for (const [id, name] of [["tp-left", "left"], ["tp-middle", "middle"], ["tp-right", "right"]]) {
  const b = $(`#${id}`);
  b.addEventListener("pointerdown", (e) => { e.preventDefault(); b.setPointerCapture(e.pointerId); button(name, "down"); haptic(10); });
  const up = () => button(name, "up");
  b.addEventListener("pointerup", up);
  b.addEventListener("pointercancel", up);
}

// ---------- settings UI ----------
function bindSettings() {
  const map = [["tp-sens", "sens", Number], ["tp-natural", "natural", Boolean], ["tp-deadzone", "deadzone", Number],
               ["tp-gain", "gain", Number], ["tp-mode", "mode", String], ["tp-invx", "invertX", Boolean],
               ["tp-invy", "invertY", Boolean], ["tp-clutch", "clutch", Boolean]];
  for (const [id, key, cast] of map) {
    const input = $(`#${id}`);
    if (input.type === "checkbox") input.checked = settings[key]; else input.value = settings[key];
    input.addEventListener("input", () => {
      settings[key] = input.type === "checkbox" ? input.checked : cast(input.value);
      saveSettings();
    });
  }
}
bindSettings();

// ---------- gyro air-mouse (needs a secure context: HTTPS or localhost) ----------
let gyroOn = false, lastT = 0, bias = { alpha: 0, beta: 0, gamma: 0 }, calibrating = null;

async function gyroStart() {
  if (!window.isSecureContext) {
    $("#tp-gyro-msg").textContent = "Gyro needs HTTPS: Chrome blocks motion sensors on plain HTTP. Run scripts/make-cert.sh.";
    return;
  }
  if (typeof DeviceMotionEvent !== "undefined" && typeof DeviceMotionEvent.requestPermission === "function") {
    try { if ((await DeviceMotionEvent.requestPermission()) !== "granted") return; } catch { return; }
  }
  window.addEventListener("devicemotion", onMotion);
  gyroOn = true; lastT = performance.now();
  $("#tp-gyro").textContent = "Gyro: ON";
  $("#tp-stop").hidden = false;
  $("#tp-gyro-msg").textContent = settings.clutch ? "Hold a finger on the pad to move the pointer." : "Pointer follows the phone.";
}
function gyroStop(notifyServer = true) {
  if (!gyroOn && !notifyServer) return;
  window.removeEventListener("devicemotion", onMotion);
  const was = gyroOn;
  gyroOn = false; calibrating = null;
  $("#tp-gyro").textContent = "Gyro: OFF";
  $("#tp-stop").hidden = true;
  if (was && notifyServer) { out.dx = out.dy = 0; sock.send({ t: "kill" }); }
}
$("#tp-gyro").addEventListener("click", () => (gyroOn ? gyroStop() : gyroStart()));
$("#tp-stop").addEventListener("click", () => { gyroStop(); haptic(30); });   // instant kill-switch
$("#tp-calibrate").addEventListener("click", () => {
  if (!gyroOn) { $("#tp-gyro-msg").textContent = "Turn gyro on first, then keep the phone still."; return; }
  calibrating = { until: performance.now() + 1000, n: 0, a: 0, b: 0, g: 0 };
  $("#tp-gyro-msg").textContent = "Calibrating… keep the phone still for 1 s.";
});

function deadzone(v) {
  const d = settings.deadzone;
  return Math.abs(v) < d ? 0 : v - Math.sign(v) * d;
}
function onMotion(e) {
  const r = e.rotationRate;
  if (!r) return;
  const now = performance.now(), dt = (now - lastT) / 1000;
  lastT = now;
  if (dt <= 0 || dt > 0.2) return;
  if (calibrating) {
    calibrating.n++; calibrating.a += r.alpha || 0; calibrating.b += r.beta || 0; calibrating.g += r.gamma || 0;
    if (now >= calibrating.until && calibrating.n) {
      bias = { alpha: calibrating.a / calibrating.n, beta: calibrating.b / calibrating.n, gamma: calibrating.g / calibrating.n };
      calibrating = null;
      $("#tp-gyro-msg").textContent = "Calibrated.";
    }
    return;
  }
  if (settings.clutch && !padTouched) return;
  const a = (r.alpha || 0) - bias.alpha, b = (r.beta || 0) - bias.beta, g = (r.gamma || 0) - bias.gamma;
  // deg/s -> px. "flat": phone held like a remote (screen up). "upright": screen facing you.
  // The axis mapping is a best guess; use the Invert toggles if a direction feels backwards.
  let yaw, pitch;
  if (settings.mode === "flat") { yaw = -a; pitch = -b; } else { yaw = g; pitch = b; }
  let dx = deadzone(yaw) * dt * settings.gain, dy = deadzone(pitch) * dt * settings.gain;
  if (settings.invertX) dx = -dx;
  if (settings.invertY) dy = -dy;
  out.dx += dx; out.dy += dy;
}

// ---------- lifecycle ----------
onTabActive("trackpad", (active) => {
  if (active) { caps = null; renderBanner(); sock.start(); }
  else { gyroStop(); if (sock.isOpen) sock.send({ t: "kill" }); sock.stop(); touches.clear(); dragging = false; }
});
window.addEventListener("pagehide", () => gyroStop());
