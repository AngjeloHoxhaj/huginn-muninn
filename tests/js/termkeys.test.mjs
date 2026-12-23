import test from "node:test";
import assert from "node:assert/strict";
import { applyModifiers, chunk } from "../../muninn/termkeys.js";

const none = { shift: false, ctrl: false };
test("no modifiers: passthrough", () => {
  assert.deepEqual(applyModifiers("a", none), { data: "a", used: false });
  assert.deepEqual(applyModifiers("\r", none), { data: "\r", used: false });
});
test("Ctrl + letter gives the control code (Ctrl-C, Ctrl-D, Ctrl-L, Ctrl-Z)", () => {
  for (const [k, code] of [["c", 3], ["C", 3], ["d", 4], ["l", 12], ["z", 26], ["a", 1]])
    assert.deepEqual(applyModifiers(k, { ctrl: true, shift: false }), { data: String.fromCharCode(code), used: true });
});
test("Ctrl + punctuation gives Esc / FS / GS / DEL", () => {
  assert.equal(applyModifiers("[", { ctrl: true }).data, "\x1b");
  assert.equal(applyModifiers("\\", { ctrl: true }).data, "\x1c");
  assert.equal(applyModifiers("]", { ctrl: true }).data, "\x1d");
  assert.equal(applyModifiers("?", { ctrl: true }).data, "\x7f");
  assert.equal(applyModifiers(" ", { ctrl: true }).data, "\x00");
});
test("Shift uppercases letters and maps US symbols", () => {
  assert.deepEqual(applyModifiers("a", { shift: true }), { data: "A", used: true });
  assert.equal(applyModifiers("1", { shift: true }).data, "!");
  assert.equal(applyModifiers("/", { shift: true }).data, "?");
  assert.equal(applyModifiers("-", { shift: true }).data, "_");
});
test("Ctrl wins when both are armed", () => {
  assert.equal(applyModifiers("c", { ctrl: true, shift: true }).data, "\x03");
});
test("multi-character input (paste, escape sequences) is untouched and keeps the modifier armed", () => {
  for (const s of ["ls -la", "\x1b[A", "hello"]) assert.deepEqual(applyModifiers(s, { ctrl: true, shift: true }), { data: s, used: false });
});
test("modifier is consumed by Enter/digits without changing them wrongly", () => {
  assert.deepEqual(applyModifiers("\r", { ctrl: true }), { data: "\r", used: true });
  assert.equal(applyModifiers("5", { ctrl: true }).data, "5");
});
test("emoji counts as one character", () => {
  assert.deepEqual(applyModifiers("😀", { shift: true }), { data: "😀", used: true });
});
test("chunk() keeps every piece within the limit and loses nothing", () => {
  const text = "x".repeat(10_000);
  const parts = chunk(text, 3000);
  assert.equal(parts.length, 4);
  assert.ok(parts.every((p) => p.length <= 3000));
  assert.equal(parts.join(""), text);
  assert.deepEqual(chunk(""), []);
});
