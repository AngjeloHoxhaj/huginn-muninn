"""Sandboxed remote terminal.

* Quick-actions: allowlisted argv templates, executed WITHOUT a shell. User-supplied
  parameters must match a `choices` list or a `pattern` and become single argv elements.
* Raw mode: an interactive PTY shell. Disabled unless `terminal.raw_enabled: true`.
"""
from __future__ import annotations

import asyncio
import codecs
import fcntl
import json
import logging
import os
import pwd
import re
import shlex
import shutil
import signal
import struct
import subprocess
import termios
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import APIRouter, Depends, Request, WebSocket

from .config import REPO_ROOT, TerminalConfig
from .services import Services, get_services, require_device, ws_device

log = logging.getLogger("huginn.terminal")
router = APIRouter()

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")
IDLE_TIMEOUT = 60.0
MAX_MESSAGE_CHARS = 16384
KILL_GRACE_SECONDS = 3.0


class ActionError(ValueError):
    pass


@dataclass(frozen=True)
class Param:
    name: str
    choices: tuple[str, ...] | None = None
    pattern: re.Pattern | None = None
    max_length: int = 128
    allow_dash: bool = False

    def validate(self, value: object) -> str:
        if not isinstance(value, str) or not value or len(value) > self.max_length:
            raise ActionError(f"invalid value for parameter {self.name!r}")
        if "\x00" in value or "\n" in value or "\r" in value:
            raise ActionError(f"invalid characters in parameter {self.name!r}")
        if value.startswith("-") and not self.allow_dash:
            raise ActionError(f"parameter {self.name!r} must not start with '-'")
        if self.choices is not None and value not in self.choices:
            raise ActionError(f"parameter {self.name!r} must be one of: {', '.join(self.choices)}")
        if self.pattern is not None and not self.pattern.fullmatch(value):
            raise ActionError(f"parameter {self.name!r} does not match the allowed pattern")
        return value


@dataclass(frozen=True)
class Action:
    name: str
    label: str
    argv: tuple[str, ...]
    cwd: Path | None = None
    timeout: int = 30
    params: dict[str, Param] = field(default_factory=dict)

    def build_argv(self, values: object) -> list[str]:
        values = {} if values is None else values
        if not isinstance(values, dict) or set(values) != set(self.params):
            raise ActionError(f"expected parameters: {', '.join(self.params) or '(none)'}")
        checked = {n: self.params[n].validate(v) for n, v in values.items()}
        return [PLACEHOLDER_RE.sub(lambda m: checked[m.group(1)], part) for part in self.argv]

    def preview(self) -> str:
        return " ".join(shlex.quote(a) for a in self.argv)

    def public(self) -> dict:
        return {
            "name": self.name, "label": self.label, "preview": self.preview(),
            "params": [{"name": p.name, "choices": list(p.choices) if p.choices else None,
                        "pattern": p.pattern.pattern if p.pattern else None}
                       for p in self.params.values()],
        }


def parse_action(d: dict, default_timeout: int = 30) -> Action:
    if not isinstance(d, dict):
        raise ActionError("each action must be a mapping")
    name = str(d.get("name", ""))
    if not NAME_RE.match(name):
        raise ActionError(f"invalid action name {name!r} (use a-z, 0-9, '-', '_')")
    argv = d.get("argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise ActionError(f"action {name!r}: argv must be a non-empty list of strings")
    params: dict[str, Param] = {}
    for pname, spec in (d.get("params") or {}).items():
        spec = spec or {}
        choices = tuple(str(c) for c in spec["choices"]) if spec.get("choices") else None
        pattern = re.compile(str(spec["pattern"])) if spec.get("pattern") else None
        if choices is None and pattern is None:
            raise ActionError(f"action {name!r}: parameter {pname!r} needs 'choices' or 'pattern'")
        params[str(pname)] = Param(str(pname), choices, pattern,
                                   int(spec.get("max_length", 128)), bool(spec.get("allow_dash", False)))
    used = {m for part in argv for m in PLACEHOLDER_RE.findall(part)}
    if used != set(params):
        raise ActionError(f"action {name!r}: placeholders {sorted(used)} do not match params {sorted(params)}")
    cwd = Path(str(d["cwd"])).expanduser() if d.get("cwd") else None
    return Action(name, str(d.get("label") or name), tuple(argv), cwd,
                  int(d.get("timeout", default_timeout)), params)


def default_actions() -> list[dict]:
    return [
        {"name": "uptime", "label": "Uptime", "argv": ["uptime"]},
        {"name": "memory", "label": "Memory", "argv": ["free", "-h"]},
        {"name": "disk", "label": "Disk usage", "argv": ["df", "-h", "-x", "tmpfs", "-x", "devtmpfs"]},
        {"name": "top-cpu", "label": "Top processes (CPU)",
         "argv": ["ps", "-eo", "pid,pcpu,pmem,comm", "--sort=-pcpu"]},
        {"name": "git-status", "label": "Huginn git status",
         "argv": ["git", "-C", str(REPO_ROOT), "status", "-sb"]},
    ]


def build_registry(cfg: TerminalConfig) -> dict[str, Action]:
    """Built-ins first; entries from config.yaml add to or override them by name."""
    registry: dict[str, Action] = {}
    for d in default_actions() + list(cfg.actions):
        a = parse_action(d, cfg.default_timeout)
        registry[a.name] = a
    return registry


def _signal_group(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)  # children were started with start_new_session => pgid == pid
    except (ProcessLookupError, PermissionError):
        pass


def login_shell() -> str | None:
    """The user's login shell from the passwd database ($SHELL is often unset under systemd)."""
    try:
        return pwd.getpwuid(os.getuid()).pw_shell or None
    except KeyError:
        return None


def _kill_if_running(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        _signal_group(proc.pid, signal.SIGKILL)


class RawPty:
    """Interactive shell on a PTY, with a bounded output queue (reader pauses when full)."""

    def __init__(self, shell: str, cwd: str, cols: int, rows: int,
                 on_output: Callable[[str], Awaitable[None]], on_exit: Callable[[int | None], Awaitable[None]]):
        self.shell, self.cwd, self.cols, self.rows = shell, cwd, cols, rows
        self.on_output, self.on_exit = on_output, on_exit
        self.proc: subprocess.Popen | None = None
        self.master = -1
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=256)
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._reading = False
        self._pending: str | None = None
        self._tasks: list[asyncio.Task] = []
        self.closed = False

    def start(self) -> None:
        master, slave = os.openpty()
        self.master = master
        self._set_winsize(self.cols, self.rows)
        env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"}
        env.setdefault("LANG", "C.UTF-8")          # a systemd user service may not inherit a locale

        def child_setup() -> None:
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        # "-l": a login shell, so PATH and ~/.profile match a normal terminal even under systemd
        self.proc = subprocess.Popen([self.shell, "-l"], stdin=slave, stdout=slave, stderr=slave,
                                     cwd=self.cwd, env=env, start_new_session=True,
                                     preexec_fn=child_setup, close_fds=True)
        os.close(slave)
        os.set_blocking(master, False)
        self._start_reading()
        self._tasks = [asyncio.create_task(self._sender()), asyncio.create_task(self._wait())]

    def _set_winsize(self, cols: int, rows: int) -> None:
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def resize(self, cols: int, rows: int) -> None:
        if not self.closed:
            self._set_winsize(cols, rows)
            if self.proc:
                _signal_group(self.proc.pid, signal.SIGWINCH)

    def write(self, data: str) -> None:
        if self.closed:
            return
        try:
            os.write(self.master, data.encode())
        except (BlockingIOError, OSError):
            log.warning("raw terminal input dropped")

    def _start_reading(self) -> None:
        if not self._reading and not self.closed:
            self._loop.add_reader(self.master, self._on_readable)
            self._reading = True

    def _stop_reading(self) -> None:
        if self._reading:
            self._loop.remove_reader(self.master)
            self._reading = False

    def _on_readable(self) -> None:
        try:
            data = os.read(self.master, 4096)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._stop_reading()
            return
        text = self._decoder.decode(data)
        try:
            self._queue.put_nowait(("out", text))
        except asyncio.QueueFull:
            self._stop_reading()          # backpressure: resume after the sender drains
            self._pending = text

    async def _sender(self) -> None:
        while True:
            kind, payload = await self._queue.get()
            if kind == "out":
                await self.on_output(payload)
                if self._pending is not None:
                    pending, self._pending = self._pending, None
                    await self._queue.put(("out", pending))
                if self._queue.qsize() < 64:
                    self._start_reading()
            else:
                await self.on_exit(payload)
                return

    async def _wait(self) -> None:
        assert self.proc
        rc = await asyncio.to_thread(self.proc.wait)
        await asyncio.sleep(0.05)             # let the reader flush trailing output
        self._stop_reading()
        await self._queue.put(("exit", rc))

    async def stop(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._stop_reading()
        if self.proc and self.proc.poll() is None:
            _signal_group(self.proc.pid, signal.SIGHUP)
            try:
                await asyncio.wait_for(asyncio.to_thread(self.proc.wait), 1.5)
            except asyncio.TimeoutError:
                _signal_group(self.proc.pid, signal.SIGKILL)
        for t in self._tasks:
            t.cancel()
        try:
            os.close(self.master)
        except OSError:
            pass


class TerminalSession:
    def __init__(self, ws: WebSocket, registry: dict[str, Action], cfg: TerminalConfig, device_name: str):
        self.ws, self.registry, self.cfg, self.device_name = ws, registry, cfg, device_name
        self._send_lock = asyncio.Lock()
        self._cancel = asyncio.Event()
        self._job: asyncio.Task | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._raw: RawPty | None = None
        self.alive = True

    async def send(self, obj: dict) -> bool:
        if not self.alive:
            return False
        try:
            async with self._send_lock:
                await self.ws.send_text(json.dumps(obj))
            return True
        except Exception:  # noqa: BLE001 - socket gone
            self.alive = False
            return False

    @property
    def busy(self) -> bool:
        return (self._job is not None and not self._job.done()) or self._raw is not None

    async def handle(self, msg: dict) -> None:
        kind = msg.get("t")
        if kind == "run":
            await self._start_action(msg)
        elif kind == "cancel":
            self._cancel.set()
            if self._raw:
                self._raw.write("\x03")
        elif kind == "raw_start":
            await self._raw_start(msg)
        elif kind == "raw_input" and self._raw and isinstance(msg.get("data"), str):
            self._raw.write(msg["data"][:4096])
        elif kind == "raw_resize" and self._raw:
            cols, rows = self._dims(msg)
            self._raw.resize(cols, rows)
        elif kind == "raw_stop" and self._raw:
            await self._raw.stop()
            self._raw = None
            await self.send({"t": "raw_exit", "code": None})

    # ---- quick-actions ---------------------------------------------
    async def _start_action(self, msg: dict) -> None:
        if self.busy:
            await self.send({"t": "error", "message": "a command is already running"})
            return
        action = self.registry.get(str(msg.get("action")))
        if action is None:
            await self.send({"t": "error", "message": "unknown action"})
            return
        try:
            argv = action.build_argv(msg.get("params"))
        except ActionError as e:
            await self.send({"t": "error", "message": str(e)})
            return
        exe = shutil.which(argv[0])
        if exe is None:
            await self.send({"t": "error", "message": f"command not found: {argv[0]}"})
            return
        self._cancel.clear()
        self._job = asyncio.create_task(self._run_job(action, [exe, *argv[1:]], argv))

    async def _run_job(self, action: Action, argv: list[str], display_argv: list[str]) -> None:
        cwd = str(action.cwd) if action.cwd else os.getcwd()
        env = {**os.environ, "TERM": "dumb", "NO_COLOR": "1"}
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, cwd=cwd, env=env, start_new_session=True)
        except OSError as e:
            await self.send({"t": "error", "message": f"cannot start command: {e}"})
            return
        self._proc = proc
        await self.send({"t": "start", "action": action.name, "cwd": cwd, "pid": proc.pid,
                         "command": " ".join(shlex.quote(a) for a in display_argv)})

        total = 0
        limit_hit = asyncio.Event()

        async def pump(stream: asyncio.StreamReader, name: str) -> None:
            nonlocal total
            dec = codecs.getincrementaldecoder("utf-8")("replace")
            while True:
                chunk = await stream.read(4096)
                if not chunk:
                    tail = dec.decode(b"", final=True)
                    if tail:
                        await self.send({"t": "out", "stream": name, "data": tail})
                    return
                total += len(chunk)
                if total > self.cfg.max_output_bytes:
                    # Keep draining (and discarding): asyncio only completes proc.wait() once the
                    # pipes reach EOF, and a paused, unread pipe never does.
                    limit_hit.set()
                    continue
                text = dec.decode(chunk)
                if text:
                    await self.send({"t": "out", "stream": name, "data": text})

        pumps = [asyncio.create_task(pump(proc.stdout, "stdout")), asyncio.create_task(pump(proc.stderr, "stderr"))]
        waiter = asyncio.create_task(proc.wait())
        cancel_t = asyncio.create_task(self._cancel.wait())
        limit_t = asyncio.create_task(limit_hit.wait())
        reason = "ok"
        try:
            done, _ = await asyncio.wait({waiter, cancel_t, limit_t}, timeout=action.timeout,
                                         return_when=asyncio.FIRST_COMPLETED)
            if waiter not in done:
                if cancel_t in done:
                    reason, first = "cancelled", signal.SIGINT
                elif limit_t in done:
                    reason, first = "output_limit", signal.SIGTERM
                else:
                    reason, first = "timeout", signal.SIGTERM
                _signal_group(proc.pid, first)
                try:
                    await asyncio.wait_for(asyncio.shield(waiter), KILL_GRACE_SECONDS)
                except asyncio.TimeoutError:
                    _signal_group(proc.pid, signal.SIGKILL)
                    await waiter
        finally:
            if proc.returncode is None:
                _signal_group(proc.pid, signal.SIGKILL)
            for t in (cancel_t, limit_t):
                t.cancel()
            _, pending = await asyncio.wait(pumps, timeout=2.0)
            for t in pending:
                t.cancel()
        self._proc = None
        rc = proc.returncode
        sig = signal.Signals(-rc).name if rc is not None and rc < 0 else None
        await self.send({"t": "exit", "code": rc if rc is not None and rc >= 0 else None,
                         "signal": sig, "reason": reason})

    # ---- raw PTY ---------------------------------------------------
    @staticmethod
    def _dims(msg: dict) -> tuple[int, int]:
        def clamp(v: Any, lo: int, hi: int, d: int) -> int:
            return max(lo, min(hi, v)) if isinstance(v, int) and not isinstance(v, bool) else d
        return clamp(msg.get("cols"), 20, 300, 80), clamp(msg.get("rows"), 5, 100, 24)

    async def _raw_start(self, msg: dict) -> None:
        if not self.cfg.raw_enabled:
            await self.send({"t": "error", "message": "raw mode is disabled (terminal.raw_enabled: false)"})
            return
        if self.busy:
            await self.send({"t": "error", "message": "a command is already running"})
            return
        shell = self.cfg.raw_shell or os.environ.get("SHELL") or login_shell() or "/bin/bash"
        resolved = shutil.which(shell)
        if resolved is None:
            await self.send({"t": "error", "message": f"shell not found: {shell}"})
            return
        cols, rows = self._dims(msg)
        cwd = str(Path.home())

        async def on_out(text: str) -> None:
            await self.send({"t": "raw_out", "data": text})

        async def on_exit(code: int | None) -> None:
            self._raw = None
            await self.send({"t": "raw_exit", "code": code})

        log.warning("RAW terminal started by device %r (%s)", self.device_name, resolved)
        raw = RawPty(resolved, cwd, cols, rows, on_out, on_exit)
        try:
            raw.start()
        except OSError as e:
            await self.send({"t": "error", "message": f"cannot start shell: {e}"})
            return
        self._raw = raw
        await self.send({"t": "raw_started", "cwd": cwd, "shell": resolved})

    async def close(self) -> None:
        self.alive = False
        self._cancel.set()
        proc = self._proc
        if proc is not None and proc.returncode is None:
            # Signal first, before any await: this must survive task cancellation.
            _signal_group(proc.pid, signal.SIGINT)
            asyncio.get_running_loop().call_later(KILL_GRACE_SECONDS, _kill_if_running, proc)
        if self._raw:
            await self._raw.stop()
            self._raw = None
        if self._job and not self._job.done():
            try:
                await asyncio.wait_for(self._job, KILL_GRACE_SECONDS + 3)
            except (asyncio.TimeoutError, Exception):  # noqa: BLE001
                self._job.cancel()


@router.get("/api/terminal/config", dependencies=[Depends(require_device)])
def terminal_config(request: Request, svc: Services = Depends(get_services)):
    reg: dict[str, Action] = request.app.state.terminal_registry
    return {"actions": [a.public() for a in reg.values()], "raw_enabled": svc.config.terminal.raw_enabled}


@router.websocket("/ws/terminal")
async def terminal_socket(ws: WebSocket):
    device = ws_device(ws)
    if device is None:
        await ws.close(code=1008)
        return
    svc: Services = ws.app.state.services
    await ws.accept()
    session = TerminalSession(ws, ws.app.state.terminal_registry, svc.config.terminal, device.name)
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
                await session.send({"t": "pong", "ts": msg.get("ts")})
            else:
                await session.handle(msg)
    except (asyncio.TimeoutError, Exception):  # includes WebSocketDisconnect
        pass
    finally:
        await session.close()
        try:
            await ws.close()
        except Exception:  # noqa: BLE001 - already closed / client gone (uvicorn ClientDisconnected)
            pass
