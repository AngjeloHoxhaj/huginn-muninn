"""Ports of the desktop dashboard: what the application core needs from the outside world.

The core (service.py) imports only this file. Adapters (adapters.py) implement the ports on top of
Huginn's existing infrastructure; http.py is the driving adapter (FastAPI) that calls the core.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class DeviceView:
    id: str
    name: str
    created: float
    last_seen: float | None
    online: bool
    connections: int


@dataclass(frozen=True)
class PairingOffer:
    code: str
    expires_in: int
    urls: list[str]
    app_urls: list[str] = field(default_factory=list)   # muninn:// deep links for the Android app


@dataclass(frozen=True)
class HostInfo:
    hostname: str
    version: str
    scheme: str
    port: int
    addresses: list[str]


class DevicesPort(Protocol):
    def list_devices(self) -> list[DeviceView]: ...
    async def remove_device(self, device_id: str) -> bool:
        """Revoke the device's token AND drop its live connections."""


class PairingPort(Protocol):
    def new_offer(self) -> PairingOffer: ...


class QrPort(Protocol):
    def svg(self, text: str) -> str: ...


class HostPort(Protocol):
    def info(self) -> HostInfo: ...


class MediaPort(Protocol):
    async def snapshot(self) -> dict: ...
    async def select(self, player_id: str | None) -> None: ...
    async def act(self, action: str, value: float | None = None) -> None: ...
