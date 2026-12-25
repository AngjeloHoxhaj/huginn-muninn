// Home page: this PC, paired phones (online/offline, unpair) and the "Pair a phone" popup.
import { ago, el } from "./dom.js";

const POLL_MS = 3000;
const groups = (code) => (code.match(/.{1,5}/g) || [code]).join(" ");
const mmss = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

export function mountHome(root, { api, toast, onHost }) {
  let timer = null, countdown = null, knownIds = null, expiresAt = 0, offer = null, mode = "app";

  const hostInfo = el("dl"), count = el("span", { class: "pill" }, "0"), devices = el("div", { class: "list" });
  const pairBtn = el("button", { class: "primary", onclick: () => openPairing() }, "Pair a phone");
  root.replaceChildren(
    el("div", { class: "page-head" }, el("h1", { class: "dot-font" }, "HOME"), pairBtn),
    el("div", { class: "dm-grid home" },
      el("article", { class: "card" }, el("header", { class: "card-h" }, el("h3", {}, "This PC")), hostInfo),
      el("article", { class: "card" }, el("header", { class: "card-h" }, el("h3", {}, "Paired phones"), count), devices)));

  // ---- pairing popup ----
  const qrImg = el("img", { alt: "pairing QR code", width: "220", height: "220" });
  const codeBox = el("div", { class: "pair-code" }), expiry = el("p", { class: "hint" }), links = el("ul", { class: "list links" });
  const appBtn = el("button", { class: "on", onclick: () => setMode("app") }, "Muninn app");
  const webBtn = el("button", { onclick: () => setMode("web") }, "Browser");
  const pairDialog = el("dialog", {}, el("h3", {}, "Pair a phone"),
    el("p", { class: "hint" }, "Scan the QR code with the phone camera (same Wi-Fi). Choose “Muninn app” for the Android app or “Browser” for the web version. You can also type the code."),
    el("div", { class: "seg" }, appBtn, webBtn),
    el("div", { class: "pair-grid" }, el("div", { class: "qr" }, qrImg), el("div", {}, el("label", {}, "Pairing code"), codeBox, expiry)),
    links,
    el("div", { class: "row" }, el("button", { onclick: () => openPairing() }, "New code"), el("button", { class: "primary", onclick: () => pairDialog.close() }, "Close")));
  pairDialog.addEventListener("close", () => clearInterval(countdown));

  function setMode(m) {
    mode = m;
    appBtn.classList.toggle("on", m === "app"); webBtn.classList.toggle("on", m === "web");
    if (offer) renderOffer();
  }
  function renderOffer() {
    const useApp = mode === "app" && offer.app_urls.length;
    const svg = useApp ? offer.qr_app_svg : offer.qr_svg, urls = useApp ? offer.app_urls : offer.urls;
    qrImg.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
    links.replaceChildren(...urls.map((u) => el("li", {}, el("code", { class: "grow" }, u),
      el("button", { onclick: () => navigator.clipboard.writeText(u).then(() => toast("Link copied")) }, "Copy"))));
  }

  async function openPairing() {
    try {
      offer = await api.startPairing();
      codeBox.textContent = groups(offer.code);
      renderOffer();
      expiresAt = Date.now() + offer.expires_in * 1000;
      clearInterval(countdown);
      const tickCountdown = () => {
        const left = Math.round((expiresAt - Date.now()) / 1000);
        expiry.textContent = left > 0 ? `Expires in ${mmss(left)} · single use` : "Expired: press New code";
      };
      tickCountdown(); countdown = setInterval(tickCountdown, 1000);
      if (!pairDialog.open) pairDialog.showModal();
    } catch (e) { toast(e.message, true); }
  }

  // ---- unpair confirmation ----
  const confirmText = el("p", {});
  let pending = null;
  const confirmDialog = el("dialog", {}, el("h3", {}, "Unpair phone"), confirmText,
    el("div", { class: "row" }, el("button", { onclick: () => confirmDialog.close() }, "Cancel"),
      el("button", { class: "danger-solid", onclick: async () => {
        const d = pending; confirmDialog.close();
        try { await api.unpair(d.id); toast(`${d.name} unpaired`); refresh(); } catch (e) { toast(e.message, true); }
      } }, "Unpair")));
  document.body.append(pairDialog, confirmDialog);
  const askUnpair = (d) => {
    pending = d;
    confirmText.textContent = `${d.name} will be disconnected now and has to be paired again to reconnect.`;
    confirmDialog.showModal();
  };

  // ---- data ----
  function renderDevices(list) {
    count.textContent = String(list.length);
    devices.replaceChildren(...(list.length ? list.map((d) => el("div", { class: "dev-row" },
      el("div", { class: "grow" }, el("b", {}, d.name),
        el("small", {}, `ID ${d.id} · paired ${new Date(d.created * 1000).toLocaleDateString()} · last seen ${d.online ? "now" : ago(d.last_seen)}`)),
      el("span", { class: d.online ? "pill on" : "pill off" }, d.online ? "ONLINE" : "OFFLINE"),
      el("button", { class: "danger", onclick: () => askUnpair(d) }, "Unpair")))
      : [el("p", { class: "hint" }, "No phones paired yet. Press “Pair a phone”.")]));
  }

  async function refresh() {
    try {
      const o = await api.overview();
      const rows = [["Name", o.host.hostname], ["Huginn", `v${o.host.version}`], ["Port", String(o.host.port)],
                    ["Address", o.host.addresses.map((a) => `${o.host.scheme}://${a}:${o.host.port}`).join(", ")]];
      hostInfo.replaceChildren(...rows.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));
      renderDevices(o.devices);
      onHost?.(o.host, true);
      const ids = new Set(o.devices.map((d) => d.id));
      if (knownIds && pairDialog.open) {                           // a phone just paired: close the popup
        const fresh = o.devices.find((d) => !knownIds.has(d.id));
        if (fresh) { pairDialog.close(); toast(`${fresh.name} paired`); }
      }
      knownIds = ids;
    } catch (e) { onHost?.(null, false); }
  }

  return {
    activate() { refresh(); clearInterval(timer); timer = setInterval(refresh, POLL_MS); },
    deactivate() { clearInterval(timer); },
    openPairing,
  };
}
