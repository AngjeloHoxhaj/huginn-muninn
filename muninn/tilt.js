// Gyro "TV remote" maths. Pure functions so they can be unit-tested without a phone.
//
// Device axes (W3C DeviceMotion): x = right, y = towards the top edge, z = out of the screen.
// rotationRate: beta = rate about x, gamma = rate about y, alpha = rate about z (deg/s, right-hand rule).
// Held flat with the top edge pointing at the screen:
//   * turning left   -> alpha > 0 -> pointer must go left
//   * top edge up    -> beta  > 0 -> pointer must go up
// To stay correct when the phone is not perfectly flat, the horizontal ("yaw") rate is the
// component of the rotation about the world's vertical, found from the gravity direction.

export const TILT = { gain: 14, deadzone: 1.5, smooth: 0.15, calibrateMs: 700 };

export const FLAT = Object.freeze({ x: 0, y: 0, z: 1 });

/** Unit "up" vector in device axes from accelerationIncludingGravity (Android reports +g up). */
export function upFromAccel(a, prev = FLAT, smooth = TILT.smooth) {
  if (!a || ![a.x, a.y, a.z].every(Number.isFinite)) return prev;
  const mag = Math.hypot(a.x, a.y, a.z);
  if (mag < 5 || mag > 15) return prev;            // not a plausible gravity reading (shaking / bad data)
  const n = { x: a.x / mag, y: a.y / mag, z: a.z / mag };
  const m = {
    x: prev.x + smooth * (n.x - prev.x),
    y: prev.y + smooth * (n.y - prev.y),
    z: prev.z + smooth * (n.z - prev.z),
  };
  const len = Math.hypot(m.x, m.y, m.z) || 1;
  return { x: m.x / len, y: m.y / len, z: m.z / len };
}

/** Soft dead zone: nothing below d, then continuous from 0 above it. */
export function deadzone(v, d = TILT.deadzone) {
  return Math.abs(v) < d ? 0 : v - Math.sign(v) * d;
}

/** Pointer delta in px for one motion sample. rate is already bias-corrected (deg/s). */
export function tiltDelta(rate, up, dt, cfg = TILT) {
  const wx = rate.beta || 0, wy = rate.gamma || 0, wz = rate.alpha || 0;
  const yaw = wx * up.x + wy * up.y + wz * up.z;   // rotation about the world vertical
  const pitch = wx;                                // rotation about the phone's own x axis
  return {
    dx: -deadzone(yaw, cfg.deadzone) * dt * cfg.gain,
    dy: -deadzone(pitch, cfg.deadzone) * dt * cfg.gain,
  };
}

/** Accumulates rotation samples while the phone is held still and returns the average. */
export class Calibrator {
  constructor(durationMs, now) { this.until = now + durationMs; this.n = 0; this.sum = { alpha: 0, beta: 0, gamma: 0 }; }
  add(rate, now) {
    this.n++;
    this.sum.alpha += rate.alpha || 0; this.sum.beta += rate.beta || 0; this.sum.gamma += rate.gamma || 0;
    return now >= this.until && this.n > 0;
  }
  result() { const n = this.n || 1; return { alpha: this.sum.alpha / n, beta: this.sum.beta / n, gamma: this.sum.gamma / n }; }
}
