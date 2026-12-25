// Huginn desktop dashboard shell: sidebar navigation + pages. Pages only talk to adapters (api.js, socket.js).
import { $, el } from "./dom.js";
import { AdminApi } from "./api.js";
import { LiveSocket } from "./socket.js";
import { mountHome } from "./home.js";
import { mountMedia } from "./media-view.js";

const api = new AdminApi();

let toastTimer = 0;
function toast(text, isError = false) {
  const t = $("#toast");
  t.textContent = text; t.className = isError ? "toast err" : "toast"; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 3500);
}

function setServer(host, ok) {
  $("#srv-dot").className = ok ? "dot live" : "dot";
  $("#srv-text").textContent = ok ? `${host.hostname} · v${host.version}` : "Huginn not reachable";
}

// Media page: a live socket feeds the view; the view sends commands back through it.
const mediaSock = new LiveSocket("/ws/admin/media", {
  onmessage: (m) => { if (m.t === "state") mediaView.update(m); else if (m.t === "error") toast(m.message, true); },
  onstatus: (ok) => mediaView.connection(ok),
});
const mediaView = mountMedia($("#page-media"), { send: (o) => mediaSock.send(o) });
const home = mountHome($("#page-home"), { api, toast, onHost: setServer });

const pages = {
  home: { el: $("#page-home"), on: () => home.activate(), off: () => home.deactivate() },
  media: { el: $("#page-media"), on: () => { mediaView.reset(); mediaSock.start(); }, off: () => mediaSock.stop() },
};

let current = null;
function show(name) {
  if (!pages[name] || name === current) return;
  if (current) pages[current].off();
  current = name;
  for (const [key, p] of Object.entries(pages)) p.el.hidden = key !== name;
  document.querySelectorAll("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.page === name));
  location.replace(`#${name}`);
  pages[name].on();
}
document.querySelectorAll("#nav button").forEach((b) => b.addEventListener("click", () => show(b.dataset.page)));
const [startPage, startQuery] = location.hash.slice(1).split("?");
show(pages[startPage] ? startPage : "home");
if (new URLSearchParams(startQuery || "").get("pair")) home.openPairing();          // "Pair a phone" from the tray menu
