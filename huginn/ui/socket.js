// WebSocket with heartbeat and exponential-backoff reconnect (same behaviour as Muninn's ManagedSocket).
export class LiveSocket {
  constructor(path, { onmessage, onstatus } = {}) {
    Object.assign(this, { path, onmessage, onstatus });
    this.ws = null; this.timer = null; this.ping = null; this.attempt = 0; this.stopped = true;
  }
  get isOpen() { return this.ws?.readyState === WebSocket.OPEN; }
  start() { if (!this.stopped) return; this.stopped = false; this.attempt = 0; this.#open(); }
  stop() {
    this.stopped = true; clearTimeout(this.timer); clearInterval(this.ping);
    const ws = this.ws; this.ws = null;
    if (ws) { ws.onclose = null; ws.close(); this.onstatus?.(false); }
  }
  send(obj) { if (!this.isOpen) return false; this.ws.send(JSON.stringify(obj)); return true; }
  #open() {
    if (this.stopped) return;
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${this.path}`);
    this.ws = ws;
    ws.onopen = () => {
      this.attempt = 0; clearInterval(this.ping);
      this.ping = setInterval(() => this.send({ t: "ping", ts: performance.now() }), 10000);
      this.onstatus?.(true);
    };
    ws.onmessage = (ev) => { let m; try { m = JSON.parse(ev.data); } catch { return; } if (m.t !== "pong") this.onmessage?.(m); };
    ws.onclose = () => {
      clearInterval(this.ping); this.onstatus?.(false);
      if (this.stopped) return;
      this.timer = setTimeout(() => this.#open(), Math.min(15000, 500 * 2 ** this.attempt++) * (0.75 + Math.random() * 0.5));
    };
  }
}
