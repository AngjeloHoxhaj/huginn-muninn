"""Pointer-input port and its adapters (X11 XTest, in-memory mock).

The rest of Huginn only knows the `InputBackend` protocol. Adding another
display-server adapter (e.g. uinput for Wayland) means implementing it and
teaching `probe()` about it; no other module changes.
"""
from __future__ import annotations

import logging
import os
from dataclasses import asdict, dataclass
from typing import Mapping, Protocol

from .config import InputConfig

log = logging.getLogger("huginn.input")

BUTTONS = ("left", "middle", "right")
X_BUTTON = {"left": 1, "middle": 2, "right": 3}
X_WHEEL = {"up": 4, "down": 5, "left": 6, "right": 7}


class InputBackend(Protocol):
    name: str

    def move_rel(self, dx: int, dy: int) -> None: ...
    def button(self, name: str, down: bool) -> None: ...
    def scroll(self, vertical: int, horizontal: int) -> None:
        """Wheel notches. vertical > 0 = down, horizontal > 0 = right."""
    def flush(self) -> None: ...
    def close(self) -> None: ...


@dataclass
class Capability:
    available: bool
    backend: str
    session_type: str
    reason: str | None = None
    hint: str | None = None

    def public(self) -> dict:
        return asdict(self)


class MockBackend:
    """Records events instead of touching a display (CI, headless, dry-run)."""

    name = "mock"

    def __init__(self) -> None:
        self.events: list[tuple] = []
        self.flushes = 0
        self.closed = False

    def move_rel(self, dx: int, dy: int) -> None:
        self.events.append(("move", dx, dy))

    def button(self, name: str, down: bool) -> None:
        self.events.append(("button", name, down))

    def scroll(self, vertical: int, horizontal: int) -> None:
        self.events.append(("scroll", vertical, horizontal))

    def flush(self) -> None:
        self.flushes += 1

    def close(self) -> None:
        self.closed = True


class X11XTestBackend:
    """Low-latency X11 input via the XTEST extension (no subprocess per event)."""

    name = "x11"

    def __init__(self, display_name: str) -> None:
        from Xlib import X, display  # imported lazily: optional at import time
        from Xlib.ext import xtest

        self._X, self._xtest = X, xtest
        self._d = display.Display(display_name)
        if not self._d.has_extension("XTEST"):
            self._d.close()
            raise RuntimeError("the X server does not provide the XTEST extension")

    def move_rel(self, dx: int, dy: int) -> None:
        self._xtest.fake_input(self._d, self._X.MotionNotify, detail=True, x=dx, y=dy)

    def button(self, name: str, down: bool) -> None:
        kind = self._X.ButtonPress if down else self._X.ButtonRelease
        self._xtest.fake_input(self._d, kind, X_BUTTON[name])

    def _wheel(self, number: int, notches: int) -> None:
        for _ in range(notches):
            self._xtest.fake_input(self._d, self._X.ButtonPress, number)
            self._xtest.fake_input(self._d, self._X.ButtonRelease, number)

    def scroll(self, vertical: int, horizontal: int) -> None:
        if vertical:
            self._wheel(X_WHEEL["down" if vertical > 0 else "up"], abs(vertical))
        if horizontal:
            self._wheel(X_WHEEL["right" if horizontal > 0 else "left"], abs(horizontal))

    def flush(self) -> None:
        self._d.flush()

    def close(self) -> None:
        try:
            self._d.close()
        except Exception:  # noqa: BLE001 - best effort
            pass

    # test helper
    def pointer_position(self) -> tuple[int, int]:
        p = self._d.screen().root.query_pointer()
        return p.root_x, p.root_y


def probe(cfg: InputConfig, env: Mapping[str, str] | None = None) -> tuple[InputBackend | None, Capability]:
    """Pick a backend. Never raises: failures become actionable diagnostics."""
    env = os.environ if env is None else env
    session = (env.get("XDG_SESSION_TYPE") or "unknown").lower()

    if not cfg.enabled:
        return None, Capability(False, "none", session, "Input control is disabled in config.yaml",
                                "Set input.enabled: true and restart Huginn.")
    if cfg.backend == "mock":
        return MockBackend(), Capability(True, "mock", session, "dry-run: events are recorded, not sent")
    if cfg.backend not in ("auto", "x11"):
        return None, Capability(False, cfg.backend, session, f"unknown input backend {cfg.backend!r}",
                                "Use input.backend: auto | x11 | mock.")

    if session == "wayland":
        return None, Capability(
            False, "x11", session,
            "This is a Wayland session; X11 XTEST cannot move the pointer for native Wayland windows.",
            "Log out and pick the 'Cinnamon' (X11) session on the login screen, then restart Huginn.")

    display_name = cfg.display or env.get("DISPLAY") or ":0"
    try:
        return X11XTestBackend(display_name), Capability(True, "x11", session)
    except ImportError:
        return None, Capability(False, "x11", session, "python-xlib is not installed",
                                "Run: .venv/bin/pip install -r requirements.txt")
    except Exception as e:  # noqa: BLE001 - DisplayConnectionError & friends
        return None, Capability(
            False, "x11", session, f"cannot connect to X display {display_name!r}: {e}",
            "If Huginn runs as a systemd user service, run: "
            "systemctl --user import-environment DISPLAY XAUTHORITY && systemctl --user restart huginn "
            "(or set input.display in config.yaml).")


class InputService:
    """Lazily creates the backend on first use and keeps it for all sessions."""

    def __init__(self, cfg: InputConfig, env: Mapping[str, str] | None = None) -> None:
        self.cfg = cfg
        self._env = env
        self._backend: InputBackend | None = None
        self._caps: Capability | None = None

    def acquire(self, *, retry: bool = False) -> tuple[InputBackend | None, Capability]:
        if self._caps is None or (retry and self._backend is None):
            self._backend, self._caps = probe(self.cfg, self._env)
            if self._caps.available:
                log.info("input backend ready: %s", self._caps.backend)
            else:
                log.warning("input unavailable: %s", self._caps.reason)
        return self._backend, self._caps

    def reset(self) -> None:
        if self._backend:
            self._backend.close()
        self._backend = self._caps = None
