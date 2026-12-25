// Media page view. Transport-agnostic: it only needs send(obj) and is fed state through update().
// (Same behaviour as muninn/media.js, rebuilt for a desktop layout.)
import { el, fmtTime, svgIcon } from "./dom.js";

const ICON = { prev: "M6 6h2v12H6zM20 6v12L9.5 12z", next: "M16 6h2v12h-2zM4 6l10.5 6L4 18z",
               play: "M8 5v14l11-7z", pause: "M6 5h4v14H6zM14 5h4v14h-4z" };

export function mountMedia(root, { send }) {
  let st = null, recvAt = 0, scrubbing = false, volHold = 0, volTimer = 0, playerSig = "", artKey = "";
  const act = (action, value) => send({ t: "action", action, value });

  const banner = el("div", { class: "banner", hidden: "" });
  const art = el("div", { class: "dm-art none" });
  const title = el("div", { class: "dm-title" }), artist = el("div", { class: "dm-artist" }), source = el("div", { class: "dm-source" });
  const seek = el("input", { type: "range", min: "0", max: "0", step: "1", value: "0", disabled: "", "aria-label": "Seek" });
  const pos = el("span", {}, "–:––"), dur = el("span", {}, "–:––");
  const btn = (id, cls, onclick) => el("button", { class: cls, "aria-label": id, onclick });
  const prev = btn("Previous", "", () => act("prev")), next = btn("Next", "", () => act("next"));
  const play = btn("Play or pause", "dm-play", () => act("play_pause"));
  prev.append(svgIcon(ICON.prev)); next.append(svgIcon(ICON.next));
  const playIcon = svgIcon(ICON.play), pauseIcon = svgIcon(ICON.pause);
  play.append(playIcon, pauseIcon); pauseIcon.style.display = "none";
  const vol = el("input", { type: "range", min: "0", max: "1", step: "0.01", value: "0", disabled: "" });
  const picker = el("select", { onchange: (e) => send({ t: "select", player: e.target.value || null }) });
  const queue = el("ul", { class: "list" }), queueNote = el("p", { class: "hint" });

  seek.addEventListener("input", () => { scrubbing = true; pos.textContent = fmtTime(+seek.value); });
  seek.addEventListener("change", () => { act("seek", +seek.value); setTimeout(() => { scrubbing = false; }, 600); });
  vol.addEventListener("input", () => {
    volHold = performance.now() + 1500; clearTimeout(volTimer);
    volTimer = setTimeout(() => act("volume", +vol.value), 100);
  });

  root.replaceChildren(banner, el("div", { class: "dm-grid" },
    el("article", { class: "card dm-now" }, art,
      el("div", { class: "dm-meta" }, title, artist, source), seek,
      el("div", { class: "dm-times" }, pos, dur),
      el("div", { class: "dm-controls" }, prev, play, next),
      el("label", { class: "dm-vol" }, "Volume", vol)),
    el("div", { class: "dm-side" },
      el("article", { class: "card" }, el("header", { class: "card-h" }, el("h3", {}, "Source")), picker),
      el("article", { class: "card" }, el("header", { class: "card-h" }, el("h3", {}, "Up next")), queue, queueNote))));

  const setBanner = (t) => { banner.textContent = t; banner.hidden = !t; };

  function renderArt(now) {
    const url = now?.art || "", key = url.split("&exp=")[0];     // link is re-signed every push, the key is not
    if (key === artKey) return;
    artKey = key;
    const none = () => { art.className = "dm-art none"; art.replaceChildren(); };
    if (!url) return none();
    const img = el("img", { src: url, alt: "album art" });
    img.addEventListener("error", none);
    art.className = "dm-art"; art.replaceChildren(img);
  }

  function tick() {
    const now = st?.now;
    if (!now) { seek.value = 0; pos.textContent = fmtTime(null); return; }
    let p = now.position + (now.status === "playing" ? (performance.now() - recvAt) / 1000 : 0);
    if (now.duration) p = Math.min(p, now.duration);
    if (!scrubbing) { seek.value = p; pos.textContent = fmtTime(p); }
  }
  setInterval(tick, 250);

  function render() {
    const live = st.available;
    setBanner(live ? "" : `${st.reason || "Media control is unavailable."}${st.hint ? "  —  " + st.hint : ""}`);
    root.classList.toggle("off", !live);
    const sig = JSON.stringify(st.players.map((p) => [p.id, p.name, p.status, p.pinned]));
    if (sig !== playerSig) {                                      // never rebuild an open dropdown needlessly
      playerSig = sig;
      const pinned = st.players.find((p) => p.pinned);
      picker.replaceChildren(el("option", { value: "" }, "Auto (most recent)"),
        ...st.players.map((p) => el("option", { value: p.id }, `${p.name} · ${p.status}`)));
      picker.value = pinned ? pinned.id : "";
    }
    const now = st.now;
    title.textContent = now ? (now.title || "Unknown title") : "Nothing playing";
    artist.textContent = now ? [now.artist, now.album].filter(Boolean).join(" · ") : (live ? "Start something on this PC" : "");
    source.textContent = now ? `${now.player_name} · ${now.status}` : "";
    renderArt(now);
    const playing = !!now && now.status === "playing";
    playIcon.style.display = playing ? "none" : ""; pauseIcon.style.display = playing ? "" : "none";
    play.disabled = !now; prev.disabled = !now || !now.can_prev; next.disabled = !now || !now.can_next;
    seek.disabled = !now || !now.can_seek || !now.duration; seek.max = now?.duration || 0;
    vol.disabled = !now || now.volume == null;
    if (now && now.volume != null && performance.now() > volHold) vol.value = now.volume;
    dur.textContent = fmtTime(now?.duration);
    const items = now?.queue || [];
    queue.replaceChildren(...items.map((q) => el("li", {}, el("span", { class: "grow" }, el("b", {}, q.title), el("small", {}, q.artist || "")),
      el("span", { class: "hint" }, q.duration ? fmtTime(q.duration) : ""))));
    queueNote.textContent = !now ? "" : !now.queue_supported ? "This player does not share its queue." : items.length ? "" : "Nothing queued.";
    tick();
  }

  return {
    update(state) { st = state; recvAt = performance.now(); render(); },
    connection(ok) { if (!ok) setBanner("Reconnecting to Huginn…"); else if (!st) setBanner("Connecting…"); },
    reset() { st = null; playerSig = ""; artKey = ""; setBanner("Connecting…"); },
    error(message) { setBanner(message); },
  };
}
