// Quick-action terminal (+ optional raw PTY mode). Talks to Huginn's /ws/terminal.
import { $, apiGet, el, ManagedSocket, onTabActive } from "./common.js";

const MAX_LINES = 5000;
const ANSI_RE = /\x1b\[[0-9;?]*[ -\/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-9A-B]|\x1b[=>]/g;

// ---------- scrollback console (bounded DOM, rAF-batched) ----------
class Console {
  constructor(pre, maxLines) {
    this.pre = pre; this.max = maxLines; this.queue = []; this.scheduled = false; this.cur = null;
    this._newLine(false);
  }
  _newLine(err) {
    this.cur = el("div", { class: err ? "line err" : "line" });
    this.pre.append(this.cur);
  }
  write(text, err = false) {
    this.queue.push([text, err]);
    if (!this.scheduled) { this.scheduled = true; requestAnimationFrame(() => this._drain()); }
  }
  clear() { this.pre.replaceChildren(); this.queue = []; this._newLine(false); }
  _drain() {
    this.scheduled = false;
    const nearBottom = this.pre.scrollHeight - this.pre.scrollTop - this.pre.clientHeight < 40;
    for (const [raw, err] of this.queue.splice(0)) {
      const text = raw.replace(ANSI_RE, "").replace(/\r\n/g, "\n");
      text.split("\n").forEach((seg, i) => {
        if (i > 0) this._newLine(err);
        const parts = seg.split("\r");
        this.cur.textContent += parts[0];
        for (const p of parts.slice(1)) this.cur.textContent = p;   // carriage return: overwrite the line
        if (err) this.cur.classList.add("err");
      });
    }
    while (this.pre.childElementCount > this.max) this.pre.firstChild.remove();
    if (nearBottom) this.pre.scrollTop = this.pre.scrollHeight;
  }
}

const con = new Console($("#term-out"), MAX_LINES);
const statusEl = $("#term-status");
const setStatus = (t, err = false) => { statusEl.textContent = t; statusEl.className = err ? "msg err" : "msg"; };

let running = false, rawActive = false, config = null;
function setRunning(v) {
  running = v;
  document.querySelectorAll("#term-actions button").forEach((b) => (b.disabled = v || rawActive));
  $("#term-cancel").disabled = !(v || rawActive);
  $("#term-raw").disabled = v;
}

// ---------- socket ----------
const sock = new ManagedSocket("/ws/terminal", {
  onopen() { setStatus("Connected."); },
  onclose(final) {
    if (final) return;
    setStatus("Disconnected, reconnecting…", true);
    running = false; rawActive = false;
    $("#term-raw").checked = false; $("#term-raw-bar").hidden = true;
    setRunning(false);
  },
  onmessage(m) {
    switch (m.t) {
      case "start":
        con.write(`\n$ ${m.command}\n`);
        setStatus(`Running ${m.action} in ${m.cwd}`);
        break;
      case "out": con.write(m.data, m.stream === "stderr"); break;
      case "exit": {
        const how = m.reason === "ok" ? `exit code ${m.code}` : `${m.reason}${m.signal ? ` (${m.signal})` : ""}`;
        con.write(`\n[${how}]\n`);
        setStatus(`Finished: ${how}`, m.reason !== "ok" || m.code !== 0);
        setRunning(false);
        break;
      }
      case "error": con.write(`\n[error] ${m.message}\n`, true); setStatus(m.message, true); setRunning(false); break;
      case "raw_started":
        rawActive = true; setRunning(false); $("#term-raw-bar").hidden = false;
        con.write(`\n[raw shell ${m.shell} in ${m.cwd}]\n`); setStatus("Raw mode: commands run with your user's full permissions.", true);
        $("#term-raw-input").focus();
        break;
      case "raw_out": con.write(m.data); break;
      case "raw_exit":
        rawActive = false; $("#term-raw").checked = false; $("#term-raw-bar").hidden = true;
        con.write(`\n[raw shell ended${m.code != null ? `: exit ${m.code}` : ""}]\n`);
        setStatus("Raw mode off."); setRunning(false);
        break;
    }
  },
});

// ---------- quick actions ----------
function runAction(a, params) {
  if (!sock.send({ t: "run", action: a.name, params: a.params.length ? params : undefined })) {
    setStatus("Not connected.", true); return;
  }
  setRunning(true);
  $("#term-form").hidden = true;
}

function showForm(a) {
  const form = $("#term-form");
  const fields = a.params.map((p) => {
    const input = p.choices
      ? el("select", { "data-p": p.name }, ...p.choices.map((c) => el("option", { value: c }, c)))
      : el("input", { "data-p": p.name, placeholder: p.pattern ? `pattern: ${p.pattern}` : "", autocapitalize: "off", spellcheck: "false" });
    return el("label", {}, p.name, input);
  });
  form.replaceChildren(
    el("div", { class: "hint" }, a.preview),
    ...fields,
    el("button", { class: "primary", onclick: () => {
      const params = {};
      form.querySelectorAll("[data-p]").forEach((i) => (params[i.dataset.p] = i.value));
      runAction(a, params);
    } }, `Run ${a.label}`));
  form.hidden = false;
}

function renderActions() {
  $("#term-actions").replaceChildren(...config.actions.map((a) =>
    el("button", { title: a.preview, onclick: () => (a.params.length ? showForm(a) : runAction(a)) }, a.label)));
  $("#term-raw-toggle").hidden = !config.raw_enabled;
  setRunning(running);
}

$("#term-cancel").addEventListener("click", () => sock.send({ t: "cancel" }));
$("#term-clear").addEventListener("click", () => con.clear());

// ---------- raw mode ----------
function charGrid() {
  const probe = el("span", { class: "line" }, "M".repeat(10));
  probe.style.cssText = "position:absolute;visibility:hidden;white-space:pre";
  $("#term-out").append(probe);
  const w = probe.getBoundingClientRect().width / 10 || 8;
  probe.remove();
  return { cols: Math.max(20, Math.floor($("#term-out").clientWidth / w)), rows: 24 };
}
$("#term-raw").addEventListener("change", (e) => {
  if (e.target.checked) sock.send({ t: "raw_start", ...charGrid() });
  else sock.send({ t: "raw_stop" });
});
const sendRaw = () => {
  const i = $("#term-raw-input");
  sock.send({ t: "raw_input", data: i.value + "\n" });
  i.value = "";
};
$("#term-raw-send").addEventListener("click", sendRaw);
$("#term-raw-input").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); sendRaw(); } });
$("#term-raw-ctrlc").addEventListener("click", () => sock.send({ t: "raw_input", data: "\x03" }));
$("#term-raw-ctrld").addEventListener("click", () => sock.send({ t: "raw_input", data: "\x04" }));

// ---------- lifecycle ----------
onTabActive("terminal", async (active) => {
  if (!active) { sock.stop(); return; }
  setStatus("Connecting…");
  try { config = await apiGet("/api/terminal/config"); renderActions(); }
  catch (e) { setStatus(`Cannot load actions: ${e.message}`, true); }
  sock.start();
});
