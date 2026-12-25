"""CLI:  python -m huginn [run]   |   python -m huginn pair"""
from __future__ import annotations

import argparse
import json
import logging
import ssl
import sys
import urllib.request

from .config import load_config


def cmd_run(args) -> int:
    import uvicorn
    from .app import create_app

    cfg = load_config(args.config)
    app = create_app(cfg)
    kwargs = {}
    if cfg.tls_enabled:
        kwargs = {"ssl_certfile": str(cfg.tls_cert), "ssl_keyfile": str(cfg.tls_key)}
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info", **kwargs)
    return 0


def cmd_pair(args) -> int:
    cfg = load_config(args.config)
    scheme = "https" if cfg.tls_enabled else "http"
    url = f"{scheme}://127.0.0.1:{cfg.port}/api/pair/new"
    ctx = ssl._create_unverified_context() if cfg.tls_enabled else None  # loopback only
    try:
        req = urllib.request.Request(url, method="POST")
        with urllib.request.urlopen(req, context=ctx, timeout=5) as r:
            data = json.load(r)
    except OSError as e:
        print(f"Could not reach Huginn on 127.0.0.1:{cfg.port} ({e}). Is the service running?", file=sys.stderr)
        return 1
    print(f"\nPairing code: {data['code']}   (valid {data['expires_in']}s, single use)\n")
    for u in data["urls"]:
        print("  ", u)
    for u in data.get("app_urls", []):
        print("  ", u)
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(data["urls"][0])
        qr.make(fit=True)
        print()
        qr.print_ascii(invert=True)
    except ImportError:
        print("\n(install 'qrcode' to print a QR code here)")
    return 0


def cmd_ui(args) -> int:
    """Open the desktop dashboard in an app-style window (Chromium-based browsers) or the default browser."""
    import shutil
    import subprocess
    import webbrowser

    cfg = load_config(args.config)
    url = f"{'https' if cfg.tls_enabled else 'http'}://127.0.0.1:{cfg.port}/ui/"
    ctx = ssl._create_unverified_context() if cfg.tls_enabled else None   # loopback only
    try:
        urllib.request.urlopen(url, context=ctx, timeout=3).close()
    except OSError as e:
        print(f"Huginn is not reachable at {url} ({e}). Start it: systemctl --user start huginn", file=sys.stderr)
        return 1
    for browser in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser", "microsoft-edge"):
        exe = shutil.which(browser)
        if exe:
            subprocess.Popen([exe, f"--app={url}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return 0
    webbrowser.open(url)
    return 0


def cmd_app(args) -> int:
    from .desktop import run_tray
    return run_tray(load_config(args.config), background=args.background, config_path=args.config)


def cmd_window(args) -> int:
    from .desktop import run_window
    return run_window(load_config(args.config), pair=args.pair)


def main() -> int:
    p = argparse.ArgumentParser(prog="huginn")
    p.add_argument("--config", type=lambda s: __import__("pathlib").Path(s), default=None)
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("run")
    sub.add_parser("pair")
    sub.add_parser("ui")
    app_p = sub.add_parser("app")
    app_p.add_argument("--background", action="store_true", help="tray only, do not open the window")
    win_p = sub.add_parser("window")
    win_p.add_argument("--pair", action="store_true", help="open the pairing popup")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    return {"pair": cmd_pair, "ui": cmd_ui, "app": cmd_app, "window": cmd_window}.get(args.cmd, cmd_run)(args)


if __name__ == "__main__":
    raise SystemExit(main())
