"""Shared service container and FastAPI dependencies."""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field

from fastapi import Depends, HTTPException, Request, WebSocket

from .auth import Device, DeviceStore, PairingManager, load_or_create_secret
from .config import Config
from .input_backends import InputService
from .media_service import MediaService
from .presence import ConnectionRegistry
from .sandbox import Sandbox


@dataclass
class Services:
    config: Config
    sandbox: Sandbox
    devices: DeviceStore
    pairing: PairingManager
    secret: bytes
    input: InputService
    media: MediaService
    connections: ConnectionRegistry
    upload_locks: dict[str, asyncio.Lock] = field(default_factory=dict)

    @property
    def upload_dir(self):
        return self.config.state_dir / "uploads"

    @property
    def trash_dir(self):
        return self.config.state_dir / "trash"

    def upload_lock(self, upload_id: str) -> asyncio.Lock:
        return self.upload_locks.setdefault(upload_id, asyncio.Lock())


def build_services(config: Config) -> Services:
    state = config.state_dir
    for d in (state, state / "uploads", state / "trash"):
        d.mkdir(parents=True, exist_ok=True)
    os.chmod(state, 0o700)
    return Services(
        config=config,
        sandbox=Sandbox(config.roots),
        devices=DeviceStore(state / "devices.json"),
        pairing=PairingManager(config.pairing_ttl_seconds),
        secret=load_or_create_secret(state / "secret.key"),
        input=InputService(config.input),
        media=MediaService(config.media),
        connections=ConnectionRegistry(),
    )


def get_services(request: Request) -> Services:
    return request.app.state.services


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value else None


def require_device(request: Request, svc: Services = Depends(get_services)) -> Device:
    device = svc.devices.verify(bearer_token(request))
    if device is None:
        raise HTTPException(401, "unauthorized", headers={"WWW-Authenticate": "Bearer"})
    return device


def require_loopback(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "this endpoint is only available from the host machine")


def ws_device(ws: WebSocket) -> Device | None:
    """Authenticate a WebSocket handshake (token in the query string)."""
    svc: Services = ws.app.state.services
    device = svc.devices.verify(ws.query_params.get("token"))
    if device is not None:
        svc.connections.register(device.id, ws)          # lets the dashboard see it and cut it off on unpair
    return device
