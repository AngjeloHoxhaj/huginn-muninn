"""WebSocket pointer stream: coalescing, acceleration, bounded queue, safe release."""
from __future__ import annotations

import asyncio
import collections
import json
import logging
import math
from typing import Any

from fastapi import APIRouter, Depends, WebSocket

from .config import InputConfig
from .input_backends import BUTTONS, InputBackend
from .services import Services, get_services, require_device, ws_device

log = logging.getLogger("huginn.input")
router = APIRouter()

MAX_MESSAGE_CHARS = 512
MAX_DELTA = 1000.0          # per message, after which values are clamped
MAX_QUEUE = 1024            # bounded ordered-event queue
IDLE_TIMEOUT = 45.0
ACCEL_REF = 10.0
ACCEL_CAP = 60.0


def accelerate(dx: float, dy: float, sensitivity: float, acceleration: float,
               remainder: list[float]) -> tuple[int, int]:
    """Speed-dependent gain. Sub-pixel remainders are carried over so slow moves aren't lost."""
    mag = math.hypot(dx, dy)
    factor = sensitivity * (1.0 + acceleration * min(mag, ACCEL_CAP) / ACCEL_REF)
    fx, fy = dx * factor + remainder[0], dy * factor + remainder[1]
    ix, iy = math.trunc(fx), math.trunc(fy)
    remainder[0], remainder[1] = fx - ix, fy - iy
    return ix, iy


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return max(-MAX_DELTA, min(MAX_DELTA, float(v)))


class InputSession:
    """Receives validated messages; `flush()` applies them to the backend.

    Motion is accumulated (so a burst of touch events becomes one OS event) but
    button events keep their order relative to motion.
    """

    def __init__(self, backend: InputBackend, cfg: InputConfig) -> None:
        self.backend, self.cfg = backend, cfg
        self.events: collections.deque[tuple] = collections.deque(maxlen=MAX_QUEUE)
        self.pend_dx = self.pend_dy = 0.0
        self.pend_raw = False       # pending motion bypasses acceleration (gyro)
        self.pend_sx = self.pend_sy = 0.0
        self.held: set[str] = set()
        self._rem = [0.0, 0.0]
        self._rem_raw = [0.0, 0.0]
        self.failure: str | None = None

    # ---- input side -------------------------------------------------
    def _commit_motion(self) -> None:
        if self.pend_dx or self.pend_dy:
            self.events.append(("move", self.pend_dx, self.pend_dy, self.pend_raw))
            self.pend_dx = self.pend_dy = 0.0

    def feed(self, msg: dict) -> bool:
        """Returns False if the message was invalid (it is then ignored)."""
        kind = msg.get("t")
        if kind == "m":
            dx, dy = _num(msg.get("dx")), _num(msg.get("dy"))
            if dx is None or dy is None:
                return False
            raw = msg.get("raw") is True
            if raw != self.pend_raw:
                self._commit_motion()    # never mix touch and gyro motion in one event
                self.pend_raw = raw
            self.pend_dx += dx
            self.pend_dy += dy
            return True
        if kind == "s":
            dx, dy = _num(msg.get("dx")), _num(msg.get("dy"))
            if dx is None or dy is None:
                return False
            self.pend_sx += dx
            self.pend_sy += dy
            return True
        if kind == "b":
            name, act = msg.get("b"), msg.get("a")
            if name not in BUTTONS or act not in ("down", "up", "click"):
                return False
            self._commit_motion()
            if act == "click":
                self.events.append(("button", name, True))
                self.events.append(("button", name, False))
            else:
                self.events.append(("button", name, act == "down"))
            return True
        if kind == "kill":
            self.release_all()
            return True
        return False

    # ---- output side ------------------------------------------------
    def _apply(self, ev: tuple) -> None:
        if ev[0] == "move":
            if ev[3]:   # gyro: linear, 1 unit = 1 px, sub-pixel remainder carried over
                fx, fy = ev[1] + self._rem_raw[0], ev[2] + self._rem_raw[1]
                ix, iy = math.trunc(fx), math.trunc(fy)
                self._rem_raw[0], self._rem_raw[1] = fx - ix, fy - iy
            else:
                ix, iy = accelerate(ev[1], ev[2], self.cfg.sensitivity, self.cfg.acceleration, self._rem)
            if ix or iy:
                self.backend.move_rel(ix, iy)
        else:
            _, name, down = ev
            self.backend.button(name, down)
            (self.held.add if down else self.held.discard)(name)

    def _flush_scroll(self) -> None:
        step = float(self.cfg.scroll_step_px)
        v, h = math.trunc(self.pend_sy / step), math.trunc(self.pend_sx / step)
        if v or h:
            self.pend_sy -= v * step
            self.pend_sx -= h * step
            self.backend.scroll(v, h)

    def flush(self) -> None:
        try:
            self._commit_motion()
            while self.events:
                self._apply(self.events.popleft())
            self._flush_scroll()
            self.backend.flush()
        except Exception as e:  # noqa: BLE001 - backend/display errors
            log.exception("input backend failed")
            self.failure = f"{type(e).__name__}: {e}"

    def release_all(self) -> None:
        """Drop everything queued and release any held button (kill-switch / disconnect)."""
        self.events.clear()
        self.pend_dx = self.pend_dy = self.pend_sx = self.pend_sy = 0.0
        try:
            for name in list(self.held):
                self.backend.button(name, False)
            self.backend.flush()
        except Exception:  # noqa: BLE001
            log.exception("failed to release buttons")
        self.held.clear()


async def _run_flush_loop(session: InputSession, hz: int) -> None:
    interval = 1.0 / max(1, hz)
    while True:
        await asyncio.sleep(interval)
        session.flush()


@router.get("/api/input/capabilities", dependencies=[Depends(require_device)])
def capabilities(svc: Services = Depends(get_services)):
    _, caps = svc.input.acquire(retry=True)
    return {**caps.public(), "max_rate_hz": svc.config.input.max_rate_hz}


@router.websocket("/ws/input")
async def input_socket(ws: WebSocket):
    if ws_device(ws) is None:
        await ws.close(code=1008)
        return
    svc: Services = ws.app.state.services
    await ws.accept()
    backend, caps = svc.input.acquire(retry=True)
    hz = svc.config.input.max_rate_hz
    await ws.send_text(json.dumps({"t": "caps", **caps.public(), "max_rate_hz": hz}))

    session = InputSession(backend, svc.config.input) if backend else None
    worker = asyncio.create_task(_run_flush_loop(session, hz)) if session else None
    try:
        while True:
            raw = await asyncio.wait_for(ws.receive_text(), timeout=IDLE_TIMEOUT)
            if len(raw) > MAX_MESSAGE_CHARS:
                await ws.close(code=1009)
                return
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("t") == "ping":
                await ws.send_text(json.dumps({"t": "pong", "ts": msg.get("ts")}))
                continue
            if session:
                session.feed(msg)
                if session.failure:
                    await ws.send_text(json.dumps({"t": "error", "message": session.failure}))
                    svc.input.reset()  # next connection re-probes the display
                    return
    except (asyncio.TimeoutError, Exception):  # includes WebSocketDisconnect
        pass
    finally:
        if worker:
            worker.cancel()
        if session:
            session.release_all()
        try:
            await ws.close()
        except Exception:  # noqa: BLE001 - already closed / client gone (uvicorn ClientDisconnected)
            pass
