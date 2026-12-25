"""Huginn FastAPI application factory."""
from __future__ import annotations

import asyncio
import json
import logging
import socket

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, clipboard, files, input_ws, media_ws, terminal, uploads
from .auth import Device
from .config import Config
from .links import app_link
from .sandbox import SandboxError
from .services import Services, build_services, get_services, require_device, require_loopback, ws_device

log = logging.getLogger("huginn")

WS_IDLE_TIMEOUT = 45.0
WS_MAX_MESSAGE = 4096


def lan_addresses() -> list[str]:
    """Best-effort primary LAN IPv4 (no packets are actually sent)."""
    addrs: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            addrs.append(s.getsockname()[0])
    except OSError:
        pass
    return addrs or ["127.0.0.1"]


class PairRequest(BaseModel):
    code: str
    device_name: str = ""


def build_api() -> APIRouter:
    api = APIRouter(prefix="/api")

    @api.get("/status")
    def status(dev: Device = Depends(require_device)):
        return {"name": "huginn", "version": __version__, "hostname": socket.gethostname(),
                "device": dev.public()}

    @api.post("/pair/new", dependencies=[Depends(require_loopback)])
    def pair_new(request: Request, svc: Services = Depends(get_services)):
        code = svc.pairing.new_code()
        scheme = "https" if svc.config.tls_enabled else "http"
        hosts = lan_addresses() + [f"{socket.gethostname()}.local"]
        return {"code": code, "expires_in": svc.pairing.ttl,
                "urls": [f"{scheme}://{h}:{svc.config.port}/#pair={code}" for h in hosts],
                "app_urls": [app_link(f"{scheme}://{h}:{svc.config.port}", code) for h in hosts]}

    @api.post("/pair")
    def pair(body: PairRequest, svc: Services = Depends(get_services)):
        if not svc.pairing.redeem(body.code):
            raise HTTPException(403, "invalid or expired pairing code")
        device, token = svc.devices.add(body.device_name)
        log.info("paired device %s (%s)", device.name, device.id)
        return {"token": token, "device": device.public()}

    @api.get("/devices")
    def list_devices(_: Device = Depends(require_device), svc: Services = Depends(get_services)):
        return {"devices": [d.public() for d in svc.devices.list()]}

    @api.delete("/devices/{device_id}")
    def revoke_device(device_id: str, _: Device = Depends(require_device),
                      svc: Services = Depends(get_services)):
        if not svc.devices.revoke(device_id):
            raise HTTPException(404, "unknown device")
        return {"revoked": device_id}

    return api


def create_app(config: Config) -> FastAPI:
    services = build_services(config)
    app = FastAPI(title="Huginn", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.services = services
    # The Muninn Android app serves its UI from https://localhost, so API calls to Huginn are cross-origin.
    app.add_middleware(CORSMiddleware, allow_origins=config.cors_origins, allow_methods=["*"],
                       allow_headers=["Authorization", "Content-Type"], max_age=600)
    # Fail fast (with a clear message) if config.yaml contains an invalid terminal action.
    app.state.terminal_registry = terminal.build_registry(config.terminal)

    @app.exception_handler(SandboxError)
    async def sandbox_error(_: Request, exc: SandboxError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)

    app.include_router(build_api())
    app.include_router(files.router)
    app.include_router(uploads.router)
    app.include_router(input_ws.router)
    app.include_router(terminal.router)
    app.include_router(clipboard.router)
    app.include_router(media_ws.router)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        # Authenticate BEFORE accepting: a rejected handshake never opens a socket.
        device = ws_device(ws)
        if device is None:
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            while True:
                raw = await asyncio.wait_for(ws.receive_text(), timeout=WS_IDLE_TIMEOUT)
                if len(raw) > WS_MAX_MESSAGE:
                    await ws.close(code=1009)
                    return
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("t") == "ping":
                    await ws.send_text(json.dumps({"t": "pong", "ts": msg.get("ts")}))
        except (asyncio.TimeoutError, Exception):  # includes WebSocketDisconnect
            try:
                await ws.close()
            except RuntimeError:
                pass

    if config.ui.enabled:                       # desktop dashboard: local-only API + static UI at /ui/
        from .dashboard import UI_DIR, build_dashboard, http as dashboard_http
        app.state.dashboard = build_dashboard(services, lan_addresses)
        app.include_router(dashboard_http.router)
        if UI_DIR.is_dir():
            app.mount("/ui", StaticFiles(directory=UI_DIR, html=True), name="ui")   # before "/" so Muninn does not shadow it

    if config.muninn_dir.is_dir():
        app.mount("/", StaticFiles(directory=config.muninn_dir, html=True), name="muninn")
    return app
