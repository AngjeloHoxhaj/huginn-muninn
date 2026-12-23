// Laptop-style touchpad (Touch mode) and TV-remote air-mouse (Tilt mode). Talks to Huginn's /ws/input.
import { $, haptic, ManagedSocket, onTabActive } from "./common.js";
import { Calibrator, FLAT, TILT, tiltDelta, upFromAccel } from "./tilt.js";

const SENS = 1.4;                              // touch sensitivity (server adds acceleration on top)
const TAP_MS = 250, TAP_SLOP_PX = 10, DOUBLE_TAP_MS = 300, TWO_TAP_MS = 300;

let caps = null, rateHz = 60, mode = "touch";

// ---------- outgoing stream: coalesced, rate-capped, bounded ----------
const out = { dx: 0, dy: 0, gx: 0, gy: 0, sx: 0, sy: 0 };   // gx/gy: gyro motion, sent as raw
const sock = new ManagedSocket("/ws/input", {
  onmessage(m) {
    if (m.t === "caps") { caps = m; rateHz = m.max_rate_hz || 60; renderBanner(); restartFlushLoop(); }
    if (m.t === "error") showBanner(`Input error: ${m.message}`);
  },
  onclose(final) { if (!final) showBanner("Reconnecting to PC…"); setMode("touch", false); },
});

let flushTimer = null;
function restartFlushLoop() {
  clearInterval(flushTimer);
  flushTimer = setInterval(flush, Math.max(4, Math.round(1000 / rateHz)));
}
function clearOut() { out.dx = out.dy = out.gx = out.gy = out.sx = out.sy = 0; }
function flush() {
  const hasMove = out.dx || out.dy, hasGyro = out.gx || out.gy, hasScroll = out.sx || out.sy;
  if (!hasMove && !hasGyro && !hasScroll) return;
  if (!sock.isOpen || sock.buffered > 65536) { clearOut(); return; }       // drop, never queue up
  if (hasMove) sock.send({ t: "m", dx: +out.dx.toFixed(2), dy: +out.dy.toFixed(2) });
  if (hasGyro) sock.send({ t: "m", dx: +out.gx.toFixed(3), dy: +out.gy.toFixed(3), raw: true });
  if (hasScroll) sock.send({ t: "s", dx: +out.sx.toFixed(2), dy: +out.sy.toFixed(2) });
  clearOut();
}
const button = (b, a) => { flush(); sock.send({ t: "b", b, a }); };

// ---------- banner / pad label ----------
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
const setLabel = (t) => { $("#pad-hint").textContent = t; };

// ---------- touch gestures ----------
const pad = $("#pad");
const touches = new Map();
let t0 = 0, moved = 0, lastTapEnd = 0, dragging = false;
let twoStart = 0, twoMoved = 0, wasTwo = false, padTouched = false;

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
    if (mode === "touch" && t0 - lastTapEnd < DOUBLE_TAP_MS) { dragging = true; button("left", "down"); haptic(12); }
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
    if (mode === "touch") { out.dx += dx * SENS; out.dy += dy * SENS; }   // in Tilt mode the finger only "holds" the clutch
  } else if (touches.size === 2 && mode === "touch") {
    twoMoved += Math.abs(dx) + Math.abs(dy);
    out.sx -= dx * SENS; out.sy -= dy * SENS;                             // natural scrolling: content follows the fingers
  }
}, { passive: false });

function endTouch(e) {
  e.preventDefault();
  const wasCount = touches.size;
  for (const t of e.changedTouches) touches.delete(t.identifier);
  const now = performance.now();
  if (mode === "touch" && wasCount === 2 && touches.size < 2 && wasTwo && twoMoved < TAP_SLOP_PX && now - twoStart < TWO_TAP_MS) {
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

// ---------- left / right buttons (hold = drag) ----------
for (const [id, name] of [["tp-left", "left"], ["tp-right", "right"]]) {
  const b = $(`#${id}`);
  b.addEventListener("pointerdown", (e) => { e.preventDefault(); b.setPointerCapture(e.pointerId); button(name, "down"); haptic(10); });
  const up = () => button(name, "up");
  b.addEventListener("pointerup", up);
  b.addEventListener("pointercancel", up);
}

// ---------- Tilt mode: hold the phone flat like a TV remote ----------
let calib = null, bias = { alpha: 0, beta: 0, gamma: 0 }, up = FLAT, lastT = 0, motionSeen = false, motionTimer = null;

async function tiltStart() {
  if (!window.isSecureContext) {
    showBanner("Tilt needs HTTPS (Chrome blocks motion sensors on plain HTTP). See README: scripts/make-cert.sh");
    return false;
  }
  if (typeof DeviceMotionEvent !== "undefined" && typeof DeviceMotionEvent.requestPermission === "function") {
    try { if ((await DeviceMotionEvent.requestPermission()) !== "granted") return false; } catch { return false; }
  }
  motionSeen = false; up = FLAT; lastT = performance.now();
  calib = new Calibrator(TILT.calibrateMs, lastT);
  window.addEventListener("devicemotion", onMotion);
  setLabel("Hold still…");
  clearTimeout(motionTimer);
  motionTimer = setTimeout(() => {          // no sensor data at all: give up instead of looking broken
    if (mode === "tilt" && !motionSeen) { showBanner("No motion-sensor data from this browser."); setMode("touch"); }
  }, 2000);
  return true;
}
function tiltStop() {
  window.removeEventListener("devicemotion", onMotion);
  clearTimeout(motionTimer);
  calib = null;
  out.gx = out.gy = 0;
}
function onMotion(e) {
  const r = e.rotationRate;
  if (!r) return;
  const now = performance.now(), dt = (now - lastT) / 1000;
  lastT = now;
  if (dt <= 0 || dt > 0.2) return;
  motionSeen = true;
  up = upFromAccel(e.accelerationIncludingGravity, up);
  if (calib) {
    if (calib.add(r, now)) { bias = calib.result(); calib = null; setLabel("Hold to aim · tap to click"); }
    return;
  }
  if (!padTouched) return;                  // clutch: only aim while a finger rests on the pad
  const d = tiltDelta({ alpha: (r.alpha || 0) - bias.alpha, beta: (r.beta || 0) - bias.beta, gamma: (r.gamma || 0) - bias.gamma }, up, dt);
  out.gx += d.dx; out.gy += d.dy;
}

async function setMode(next, notify = true) {
  if (next === mode) return;
  if (next === "tilt") { if (!(await tiltStart())) return; } else tiltStop();
  mode = next;
  $("#tp-mode-touch").classList.toggle("on", mode === "touch");
  $("#tp-mode-tilt").classList.toggle("on", mode === "tilt");
  if (mode === "touch") setLabel("");
  if (notify && mode === "touch" && sock.isOpen) sock.send({ t: "kill" });   // instant stop: release anything held
  touches.clear(); dragging = false; padTouched = false;
}
$("#tp-mode-touch").addEventListener("click", () => { haptic(8); setMode("touch"); });
$("#tp-mode-tilt").addEventListener("click", () => { haptic(8); setMode("tilt"); });

// ---------- lifecycle ----------
onTabActive("trackpad", (active) => {
  if (active) { caps = null; renderBanner(); sock.start(); }
  else { setMode("touch"); if (sock.isOpen) sock.send({ t: "kill" }); sock.stop(); touches.clear(); dragging = false; }
});
window.addEventListener("pagehide", () => setMode("touch"));
