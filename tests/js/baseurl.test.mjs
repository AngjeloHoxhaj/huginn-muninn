import assert from "node:assert/strict";
import test from "node:test";

const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
globalThis.window = {};
globalThis.location = { protocol: "https:", host: "pc.local:8000" };
const { apiUrl, getToken, isNative, serverBase, setServer, wsUrl } = await import("../../muninn/common.js");

test("web mode (page served by Huginn): same-origin URLs", () => {
  store.clear();
  assert.equal(apiUrl("/api/status"), "/api/status");
  localStorage.setItem("muninn.token", "tok en");
  assert.equal(wsUrl("/ws"), "wss://pc.local:8000/ws?token=tok%20en");
});

test("app mode: every request goes to the stored PC address", () => {
  store.clear();
  assert.equal(setServer("https://192.168.1.5:8000/x"), "https://192.168.1.5:8000");
  localStorage.setItem("muninn.token", "t");
  assert.equal(apiUrl("/api/files?path=A"), "https://192.168.1.5:8000/api/files?path=A");
  assert.equal(wsUrl("/ws/media"), "wss://192.168.1.5:8000/ws/media?token=t");
  setServer("http://10.0.0.2:8000");
  assert.equal(wsUrl("/ws"), "ws://10.0.0.2:8000/ws?token=t");
  assert.equal(serverBase(), "http://10.0.0.2:8000");
  setServer("");
  assert.equal(serverBase(), "");
  assert.equal(setServer("javascript:alert(1)"), "");
});

test("isNative follows Capacitor", () => {
  assert.equal(isNative(), false);
  globalThis.window = { Capacitor: { isNativePlatform: () => true } };
  assert.equal(isNative(), true);
});
