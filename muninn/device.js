// Home tab: "This phone" card (photo, battery, specs, user, online/offline) and Send clipboard.
import { $, apiGet, apiUrl, el, getToken, haptic } from "./common.js";

const KEY = "muninn.profile";
const PRESET = {
  title: "Nothing Phone (3a)",
  specs: [["Processor", "Snapdragon 7s Gen 3"], ["RAM", "12 GB"], ["Storage", "256 GB"],
          ["OS", "Nothing OS 5.0"], ["Camera", "50MP OIS + 50MP + 8MP"], ["Front camera", "32MP"]],
};
const DEFAULT_PHOTO = `<svg viewBox="0 0 120 240" xmlns="http://www.w3.org/2000/svg" aria-label="phone">
  <rect x="8" y="6" width="104" height="228" rx="20" fill="#101010" stroke="#3a3a3a" stroke-width="2"/>
  <circle cx="60" cy="64" r="32" fill="none" stroke="#5a5a5a" stroke-width="2"/>
  <circle cx="60" cy="64" r="24" fill="none" stroke="#2c2c2c" stroke-width="2"/>
  <rect x="38" y="52" width="44" height="24" rx="12" fill="#050505" stroke="#6a6a6a" stroke-width="2"/>
  <circle cx="48" cy="64" r="5" fill="#222" stroke="#777"/><circle cx="60" cy="64" r="3" fill="#222" stroke="#777"/><circle cx="72" cy="64" r="5" fill="#222" stroke="#777"/>
  <path d="M30 120h42a18 18 0 0 1 18 18v24a14 14 0 0 1-14 14H44" fill="none" stroke="#2e2e2e" stroke-width="10" stroke-linecap="round"/>
  <circle cx="94" cy="108" r="4" fill="#e8202a"/>
</svg>`;

function load() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch { /* ignore */ }
  return { ...PRESET, user: "", photo: null, ...saved };
}
let profile = load();
const live = { battery: null, model: null, online: false, rtt: null, host: "" };

const parseSpecs = (text) => text.split("\n").map((l) => l.split(/:(.*)/s).slice(0, 2).map((x) => x.trim()))
  .filter(([k, v]) => k && v).slice(0, 12);

function render() {
  const photo = $("#dev-photo");
  if (profile.photo) photo.replaceChildren(el("img", { src: profile.photo, alt: "device photo" }));
  else photo.innerHTML = DEFAULT_PHOTO;                       // constant, authored here
  $("#dev-title").textContent = profile.title || "My phone";

  const b = live.battery;
  const rows = [["Battery", b ? `${Math.round(b.level * 100)}%${b.charging ? " · charging" : ""}` : "n/a"],
                ["User", profile.user || "—"], ...profile.specs];
  if (live.model) rows.push(["Model code", live.model]);
  $("#dev-info").replaceChildren(...rows.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));

  const pill = $("#dev-pill");
  pill.textContent = live.online ? "ONLINE" : "OFFLINE";
  pill.className = live.online ? "pill on" : "pill off";
  $("#conn-dot").className = live.online ? "dot live" : "dot";
  $("#conn-line").textContent = live.online
    ? `Connected${live.host ? " to " + live.host : ""} · ${live.rtt} ms` : "Offline";
}

// ---- live data ----
navigator.getBattery?.().then((b) => {
  live.battery = b;
  for (const ev of ["levelchange", "chargingchange"]) b.addEventListener(ev, render);
  render();
}).catch(() => {});
navigator.userAgentData?.getHighEntropyValues?.(["model"]).then((v) => { live.model = v.model || null; render(); }).catch(() => {});
document.addEventListener("muninn:rtt", (e) => { live.online = e.detail != null; live.rtt = e.detail; render(); });
document.addEventListener("muninn:tab", async (e) => {
  if (e.detail !== "connect" || live.host || !getToken()) return;
  try { live.host = (await apiGet("/api/status")).hostname; render(); } catch { /* offline */ }
});

// ---- edit dialog ----
let pendingPhoto;                                              // undefined = unchanged, null = default
async function resizePhoto(file) {
  const bmp = await createImageBitmap(file);
  const s = Math.min(1, 480 / Math.max(bmp.width, bmp.height));
  const c = document.createElement("canvas");
  c.width = Math.round(bmp.width * s); c.height = Math.round(bmp.height * s);
  c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
  return c.toDataURL("image/jpeg", 0.82);
}
$("#dev-edit").addEventListener("click", () => {
  pendingPhoto = undefined;
  $("#df-title").value = profile.title; $("#df-user").value = profile.user;
  $("#df-specs").value = profile.specs.map(([k, v]) => `${k}: ${v}`).join("\n");
  $("#df-photo").value = "";
  $("#dev-dialog").showModal();
});
$("#df-preset").addEventListener("click", () => {
  $("#df-title").value = PRESET.title;
  $("#df-specs").value = PRESET.specs.map(([k, v]) => `${k}: ${v}`).join("\n");
});
$("#df-nophoto").addEventListener("click", () => { pendingPhoto = null; });
$("#df-photo").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  if (f) try { pendingPhoto = await resizePhoto(f); } catch { /* unreadable image */ }
});
$("#dev-dialog").addEventListener("close", () => {
  if ($("#dev-dialog").returnValue !== "ok") return;
  profile = { ...profile, title: $("#df-title").value.trim(), user: $("#df-user").value.trim(),
              specs: parseSpecs($("#df-specs").value) };
  if (pendingPhoto !== undefined) profile.photo = pendingPhoto;
  try { localStorage.setItem(KEY, JSON.stringify(profile)); } catch { /* storage full */ }
  render();
});

// ---- send clipboard (phone -> PC) ----
const clipMsg = (t, err = false) => { const m = $("#clip-msg"); m.textContent = t; m.className = err ? "msg err" : "msg"; };
async function sendText(text) {
  const r = await fetch(apiUrl("/api/clipboard"), { method: "POST",
    headers: { Authorization: `Bearer ${getToken()}`, "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || r.statusText);
  clipMsg(`Sent ${j.chars} characters to the PC clipboard.`);
}
$("#clip-send").addEventListener("click", async () => {
  haptic(); clipMsg("");
  let text = null, why = "";
  try { text = await navigator.clipboard.readText(); }
  catch { why = "Chrome did not allow reading the clipboard (needs HTTPS and permission). Paste it here instead."; }
  if (text) { try { await sendText(text); } catch (e) { clipMsg(e.message, true); } return; }
  if (!why) { clipMsg("The phone clipboard is empty.", true); return; }
  $("#clip-why").textContent = why; $("#clip-text").value = "";
  $("#clip-dialog").showModal();
});
$("#clip-dialog").addEventListener("close", async () => {
  if ($("#clip-dialog").returnValue !== "ok") return;
  const t = $("#clip-text").value;
  if (!t) return;
  try { await sendText(t); } catch (e) { clipMsg(e.message, true); }
});

render();
