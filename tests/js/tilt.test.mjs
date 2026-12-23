import test from "node:test";
import assert from "node:assert/strict";
import { Calibrator, FLAT, deadzone, tiltDelta, upFromAccel, TILT } from "../../muninn/tilt.js";

const flatUp = { x: 0, y: 0, z: 1 };
const dt = 1 / 60;
const sum = (rate, up = flatUp, n = 60) => {   // one second of constant rotation
  let x = 0, y = 0;
  for (let i = 0; i < n; i++) { const d = tiltDelta(rate, up, dt); x += d.dx; y += d.dy; }
  return { x, y };
};

test("flat, top edge raised (beta>0): pointer goes UP, not sideways", () => {
  const r = sum({ alpha: 0, beta: 30, gamma: 0 });
  assert.ok(r.y < -100 && Math.abs(r.x) < 1e-9, JSON.stringify(r));
});
test("flat, top edge lowered: pointer goes DOWN", () => {
  assert.ok(sum({ alpha: 0, beta: -30, gamma: 0 }).y > 100);
});
test("flat, turn left (alpha>0): pointer goes LEFT", () => {
  const r = sum({ alpha: 30, beta: 0, gamma: 0 });
  assert.ok(r.x < -100 && Math.abs(r.y) < 1e-9, JSON.stringify(r));
});
test("flat, turn right (alpha<0): pointer goes RIGHT", () => {
  assert.ok(sum({ alpha: -30, beta: 0, gamma: 0 }).x > 100);
});
test("pointer travel is symmetric for opposite motions", () => {
  const a = sum({ alpha: 25, beta: 0, gamma: 0 }), b = sum({ alpha: -25, beta: 0, gamma: 0 });
  assert.ok(Math.abs(a.x + b.x) < 1e-9);
});
test("dead zone: hand tremor below the threshold does nothing", () => {
  const r = sum({ alpha: 1.2, beta: -1.4, gamma: 0.5 });
  assert.equal(r.x, 0); assert.equal(r.y, 0);
  assert.equal(deadzone(1.5 + 4), 4);              // continuous just above the threshold
  assert.equal(deadzone(-1.5 - 4), -4);
});
test("roll (gamma) alone does not move a flat phone's pointer", () => {
  const r = sum({ alpha: 0, beta: 0, gamma: 40 });
  assert.equal(r.x, 0); assert.equal(r.y, 0);
});
test("yaw stays correct when the phone is pitched up 40 degrees", () => {
  // Turning about the WORLD vertical while the phone is pitched: in device axes the rotation
  // splits between y and z. Gravity (up) in device axes for a phone pitched up by 40 deg:
  const th = 40 * Math.PI / 180;
  const up = { x: 0, y: -Math.sin(th), z: Math.cos(th) };
  const w = 30;                                     // deg/s about the world vertical, turning left
  const rate = { alpha: w * up.z, beta: 0, gamma: w * up.y };
  const r = sum(rate, up);
  const reference = sum({ alpha: w, beta: 0, gamma: 0 });   // same turn with the phone perfectly flat
  assert.ok(Math.abs(r.x - reference.x) < 1e-6 && r.x < 0, `${r.x} vs ${reference.x}`);
  assert.ok(Math.abs(r.y) < 1e-6);
  // ...whereas using alpha alone would under-report by cos(40deg):
  const naive = sum({ alpha: rate.alpha, beta: 0, gamma: 0 });
  assert.ok(Math.abs(naive.x) < Math.abs(reference.x) * 0.9);
});
test("upright phone (screen toward you): turning left still moves the pointer left", () => {
  const up = { x: 0, y: 1, z: 0 };
  const r = sum({ alpha: 0, beta: 0, gamma: 30 }, up);
  assert.ok(r.x < -100);
});
test("gravity: flat reading keeps 'up' = +z; implausible readings are ignored", () => {
  const u = upFromAccel({ x: 0, y: 0, z: 9.81 }, FLAT);
  assert.ok(Math.abs(u.z - 1) < 1e-9);
  assert.deepEqual(upFromAccel({ x: 0, y: 0, z: 60 }, FLAT), FLAT);     // shaking
  assert.deepEqual(upFromAccel(null, FLAT), FLAT);
  assert.deepEqual(upFromAccel({ x: NaN, y: 0, z: 9.8 }, FLAT), FLAT);
  let g = FLAT;                                                         // converges toward a tilted reading
  for (let i = 0; i < 60; i++) g = upFromAccel({ x: 0, y: -6.3, z: 7.5 }, g);
  assert.ok(Math.abs(Math.hypot(g.x, g.y, g.z) - 1) < 1e-9 && g.y < -0.5);
});
test("calibration averages the resting bias", () => {
  const c = new Calibrator(700, 0);
  let done = false;
  for (let t = 0; t <= 800; t += 16) done = c.add({ alpha: 0.4, beta: -0.2, gamma: 0.1 }, t);
  assert.ok(done);
  const b = c.result();
  assert.ok(Math.abs(b.alpha - 0.4) < 1e-9 && Math.abs(b.beta + 0.2) < 1e-9);
});
test("gain scales travel linearly", () => {
  const a = tiltDelta({ alpha: 20 }, flatUp, dt, { ...TILT, gain: 10 }).dx;
  const b = tiltDelta({ alpha: 20 }, flatUp, dt, { ...TILT, gain: 20 }).dx;
  assert.ok(Math.abs(b / a - 2) < 1e-9);
});
