"""Huginn desktop app: a tray icon (pystray) that keeps the daemon reachable and opens the dashboard in an
app window (pywebview). The window is its own process so the two GUI main loops never fight."""
from __future__ import annotations

import fcntl
import logging
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from .config import REPO_ROOT, Config

log = logging.getLogger("huginn.desktop")
INSTALL_HINT = ("Install the desktop extras: sudo apt install python3-gi gir1.2-webkit2-4.1 gir1.2-ayatanaappindicator3-0.1 "
                "&& python3 -m venv --system-site-packages .venv && .venv/bin/pip install -r requirements-desktop.txt")


def base_url(cfg: Config) -> str:
    return f"{'https' if cfg.tls_enabled else 'http'}://127.0.0.1:{cfg.port}"


def dashboard_url(cfg: Config, pair: bool = False) -> str:
    return base_url(cfg) + "/ui/" + ("#home?pair=1" if pair else "")


def server_reachable(cfg: Config, timeout: float = 2.0) -> bool:
    ctx = ssl._create_unverified_context() if cfg.tls_enabled else None      # loopback only
    try:
        urllib.request.urlopen(base_url(cfg) + "/ui/", context=ctx, timeout=timeout).close()
        return True
    except OSError:
        return False


def wait_until_reachable(cfg: Config, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if server_reachable(cfg, 1.0):
            return True
        time.sleep(0.3)
    return False


class InProcessServer:
    """Runs the daemon inside the tray process when the systemd service is not running."""

    def __init__(self, cfg: Config):
        import uvicorn
        from .app import create_app
        tls = {"ssl_certfile": str(cfg.tls_cert), "ssl_keyfile": str(cfg.tls_key)} if cfg.tls_enabled else {}
        self.server = uvicorn.Server(uvicorn.Config(create_app(cfg), host=cfg.host, port=cfg.port, log_level="info", **tls))
        self.thread = threading.Thread(target=self.server.run, name="huginn-daemon", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)


def _require(module: str, package: str):
    try:
        return __import__(module)
    except ImportError:
        print(f"Missing Python package '{package}'. {INSTALL_HINT}", file=sys.stderr)
        raise SystemExit(1)


def _single_instance(cfg: Config):
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    handle = open(cfg.state_dir / "window.lock", "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return None
    return handle                                                              # keep it referenced for the window's lifetime


def run_window(cfg: Config, pair: bool = False) -> int:
    webview = _require("webview", "pywebview")
    lock = _single_instance(cfg)
    if lock is None:
        print("The Huginn window is already open.")
        return 0
    if not server_reachable(cfg):
        print(f"Huginn is not reachable at {base_url(cfg)}. Start the tray app (python -m huginn app) or the service.", file=sys.stderr)
        return 1
    icon = cfg.muninn_dir / "icon-192.png"
    webview.create_window("Huginn", dashboard_url(cfg, pair), width=1100, height=760, min_size=(900, 600),
                          background_color="#000000")
    webview.start(icon=str(icon) if icon.exists() else None)
    return 0


def run_tray(cfg: Config, background: bool = False, config_path: Path | None = None) -> int:
    pystray = _require("pystray", "pystray")
    from PIL import Image

    server: InProcessServer | None = None
    if not server_reachable(cfg):
        server = InProcessServer(cfg)
        server.start()
        if not wait_until_reachable(cfg, 10):
            print(f"Huginn could not start on port {cfg.port} (is something else using it?).", file=sys.stderr)
            return 1

    def open_window(pair: bool = False) -> None:
        cmd = [sys.executable, "-m", "huginn"] + (["--config", str(config_path)] if config_path else []) + ["window"]
        subprocess.Popen(cmd + (["--pair"] if pair else []), cwd=REPO_ROOT, start_new_session=True)

    icon_file = cfg.muninn_dir / "icon-192.png"
    image = Image.open(icon_file) if icon_file.exists() else Image.new("RGB", (64, 64), "black")
    menu = pystray.Menu(
        pystray.MenuItem("Open Huginn", lambda icon, item: open_window(), default=True),
        pystray.MenuItem("Pair a phone", lambda icon, item: open_window(pair=True)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", lambda icon, item: icon.stop()))
    icon = pystray.Icon("huginn", image, "Huginn", menu)
    if not background:
        open_window()
    try:
        icon.run()
    finally:
        if server:
            server.stop()
    return 0
