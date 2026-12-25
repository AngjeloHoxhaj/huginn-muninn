// Media tab: now playing, transport, seek, volume, player switch, Up Next. Talks to Huginn's /ws/media.
import { $, apiUrl, el, haptic, ManagedSocket, onTabActive } from "./common.js";

const fmt = (s) => {
  if (s == null || !Number.isFinite(s)) return "–:––";
  s = Math.max(0, Math.floor(s));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

let st = null, recvAt = 0, scrubbing = false, volHoldUntil = 0, volTimer = null, playerSig = "", artShown = "";

const sock = new ManagedSocket("/ws/media", {
  onmessage(m) {
    if (m.t === "state") { st = m; recvAt = performance.now(); render(); }
    else if (m.t === "error") banner(m.message);
  },
  onclose(final) { if (!final) banner("Reconnecting to PC…"); },
});
const act = (action, value) => sock.send({ t: "action", action, value });

function banner(text) { const b = $("#md-banner"); b.textContent = text; b.hidden = !text; }

function renderPlayers() {
  const sig = JSON.stringify(st.players.map((p) => [p.id, p.name, p.status, p.pinned]));
  if (sig === playerSig) return;                                  // do not rebuild an open dropdown
  playerSig = sig;
  const pinned = st.players.find((p) => p.pinned);
  $("#md-player").replaceChildren(
    el("option", { value: "" }, "Auto (most recent)"),
    ...st.players.map((p) => el("option", { value: p.id }, `${p.name} · ${p.status}`)));
  $("#md-player").value = pinned ? pinned.id : "";
}

function renderArt(now) {
  const art = $("#md-art"), url = now?.art || "";
  const key = url.split("&exp=")[0];                             // the link is re-signed every push, the key is not
  if (key === artShown) return;
  artShown = key;
  if (!url) { art.className = "md-art none"; art.replaceChildren(); return; }
  const img = el("img", { src: apiUrl(url), alt: "album art" });
  img.addEventListener("error", () => { art.className = "md-art none"; art.replaceChildren(); });
  art.className = "md-art"; art.replaceChildren(img);
}

function render() {
  const live = st.available;
  banner(live ? "" : `${st.reason || "Media control is unavailable."}${st.hint ? "  —  " + st.hint : ""}`);
  document.querySelector("#tab-media").classList.toggle("off", !live);
  renderPlayers();
  const now = st.now;
  $("#md-title").textContent = now ? (now.title || "Unknown title") : "Nothing playing";
  $("#md-artist").textContent = now ? [now.artist, now.album].filter(Boolean).join(" · ") : (live ? "Start something on the PC" : "");
  $("#md-source").textContent = now ? `${now.player_name} · ${now.status}` : "";
  renderArt(now);
  $("#md-play").classList.toggle("playing", !!now && now.status === "playing");
  $("#md-play").disabled = !now;
  $("#md-prev").disabled = !now || !now.can_prev;
  $("#md-next").disabled = !now || !now.can_next;
  const seek = $("#md-seek");
  seek.disabled = !now || !now.can_seek || !now.duration;
  seek.max = now?.duration || 0;
  const vol = $("#md-vol");
  vol.disabled = !now || now.volume == null;
  if (now && now.volume != null && performance.now() > volHoldUntil) vol.value = now.volume;
  $("#md-dur").textContent = fmt(now?.duration);
  renderQueue(now);
  tick();
}

function renderQueue(now) {
  const ul = $("#md-queue"), empty = $("#md-queue-empty");
  const items = now?.queue || [];
  ul.replaceChildren(...items.map((q) => el("li", {},
    el("span", { class: "name" }, el("b", {}, q.title), el("small", {}, q.artist || "")),
    el("span", { class: "hint" }, q.duration ? fmt(q.duration) : ""))));
  empty.textContent = !now ? "" : !now.queue_supported ? "This player does not share its queue with Muninn."
    : items.length ? "" : "Nothing queued.";
}

function tick() {                                                // smooth local clock between pushes
  const now = st?.now;
  if (!now) { $("#md-seek").value = 0; $("#md-pos").textContent = fmt(null); return; }
  let pos = now.position + (now.status === "playing" ? (performance.now() - recvAt) / 1000 : 0);
  if (now.duration) pos = Math.min(pos, now.duration);
  if (!scrubbing) { $("#md-seek").value = pos; $("#md-pos").textContent = fmt(pos); }
}
setInterval(tick, 250);

$("#md-play").addEventListener("click", () => { haptic(); act("play_pause"); });
$("#md-prev").addEventListener("click", () => { haptic(); act("prev"); });
$("#md-next").addEventListener("click", () => { haptic(); act("next"); });
$("#md-player").addEventListener("change", (e) => sock.send({ t: "select", player: e.target.value || null }));

const seek = $("#md-seek");
seek.addEventListener("input", () => { scrubbing = true; $("#md-pos").textContent = fmt(+seek.value); });
seek.addEventListener("change", () => { act("seek", +seek.value); setTimeout(() => { scrubbing = false; }, 600); });

$("#md-vol").addEventListener("input", (e) => {
  volHoldUntil = performance.now() + 1500;                       // do not let a stale push move the slider
  clearTimeout(volTimer);
  volTimer = setTimeout(() => act("volume", +e.target.value), 100);
});

onTabActive("media", (active) => { if (active) { st = null; playerSig = ""; artShown = ""; banner("Connecting…"); sock.start(); } else sock.stop(); });
