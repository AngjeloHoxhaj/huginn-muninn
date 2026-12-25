// Laptop-style touchpad: one pad, left/right buttons. Talks to Huginn's /ws/input.
import { $, haptic, ManagedSocket, onTabActive } from "./common.js";

const SENSITIVITY = 1.4;      // px sent per px dragged
const NATURAL_SCROLL = true;  // two-finger drag: content follows the fingers
const TAP_MS = 250, TAP_SLOP_PX = 10, DOUBLE_TAP_MS = 300, TWO_TAP_MS = 300;

let caps = null, rateHz = 60, flushTimer = null;
const out = { dx: 0, dy: 0, sx: 0, sy: 0 };

const sock = new ManagedSocket("/ws/input", {
  onmessage(m) {
    if (m.t === "caps") { caps = m; rateHz = m.max_rate_hz || 60; renderBanner(); restartFlushLoop(); }
    if (m.t === "error") showBanner(`Input error: ${m.message}`);
  },
  onclose(final) { if (!final) showBanner("Reconnecting to PC…"); },
});

function restartFlushLoop() {
  clearInterval(flushTimer);
  flushTimer = setInterval(flush, Math.max(4, Math.round(1000 / rateHz)));
}
function flush() {
  const move = out.dx || out.dy, scroll = out.sx || out.sy;
  if (!move && !scroll) return;
  if (!sock.isOpen || sock.buffered > 65536) { out.dx = out.dy = out.sx = out.sy = 0; return; }  // drop, never queue up
  if (move) sock.send({ t: "m", dx: +out.dx.toFixed(2), dy: +out.dy.toFixed(2) });
  if (scroll) sock.send({ t: "s", dx: +out.sx.toFixed(2), dy: +out.sy.toFixed(2) });
  out.dx = out.dy = out.sx = out.sy = 0;
}
const button = (b, a) => { flush(); sock.send({ t: "b", b, a }); };

function showBanner(text) { const b = $("#tp-banner"); b.textContent = text; b.hidden = !text; }
function renderBanner() {
  if (!caps) return showBanner("Connecting…");
  if (!caps.available) { showBanner(`${caps.reason}${caps.hint ? "  —  " + caps.hint : ""}`); $("#pad").classList.add("disabled"); }
  else {
    showBanner(caps.backend === "mock" ? "Dry-run mode: Huginn records input but does not move the pointer." : "");
    $("#pad").classList.remove("disabled");
  }
}

// ---- touch gestures ----
const pad = $("#pad");
const touches = new Map();
let t0 = 0, moved = 0, lastTapEnd = 0, dragging = false, twoStart = 0, twoMoved = 0, wasTwo = false;

const center = () => {
  let x = 0, y = 0;
  for (const t of touches.values()) { x += t.x; y += t.y; }
  return { x: x / touches.size, y: y / touches.size };
};

pad.addEventListener("touchstart", (e) => {
  e.preventDefault();
  for (const t of e.changedTouches) touches.set(t.identifier, { x: t.clientX, y: t.clientY });
  if (touches.size === 1) {
    t0 = performance.now(); moved = 0; wasTwo = false;
    if (t0 - lastTapEnd < DOUBLE_TAP_MS) { dragging = true; button("left", "down"); haptic(12); }
  } else if (touches.size === 2) { twoStart = performance.now(); twoMoved = 0; wasTwo = true; }
}, { passive: false });

pad.addEventListener("touchmove", (e) => {
  e.preventDefault();
  const before = touches.size ? center() : null;
  for (const t of e.changedTouches) if (touches.has(t.identifier)) touches.set(t.identifier, { x: t.clientX, y: t.clientY });
  if (!before) return;
  const now = center(), dx = now.x - before.x, dy = now.y - before.y;
  if (touches.size === 1) { moved += Math.abs(dx) + Math.abs(dy); out.dx += dx * SENSITIVITY; out.dy += dy * SENSITIVITY; }
  else if (touches.size === 2) {
    twoMoved += Math.abs(dx) + Math.abs(dy);
    const dir = NATURAL_SCROLL ? -1 : 1;
    out.sx += dir * dx * SENSITIVITY; out.sy += dir * dy * SENSITIVITY;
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
    if (dragging) { button("left", "up"); dragging = false; lastTapEnd = 0; }
    else if (!wasTwo && moved < TAP_SLOP_PX && now - t0 < TAP_MS) { button("left", "click"); haptic(10); lastTapEnd = now; }
    wasTwo = false;
  }
}
pad.addEventListener("touchend", endTouch, { passive: false });
pad.addEventListener("touchcancel", (e) => { endTouch(e); if (dragging) { button("left", "up"); dragging = false; } }, { passive: false });

// ---- hold buttons (thumb drag & drop) ----
for (const [id, name] of [["tp-left", "left"], ["tp-right", "right"]]) {
  const b = $(`#${id}`);
  b.addEventListener("pointerdown", (e) => { e.preventDefault(); b.setPointerCapture(e.pointerId); button(name, "down"); haptic(10); });
  const up = () => button(name, "up");
  b.addEventListener("pointerup", up);
  b.addEventListener("pointercancel", up);
}

onTabActive("trackpad", (active) => {
  if (active) { caps = null; renderBanner(); sock.start(); }
  else { if (sock.isOpen) sock.send({ t: "kill" }); sock.stop(); touches.clear(); dragging = false; }
});
