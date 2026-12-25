"""Driven adapters: the dashboard's ports on top of Huginn's existing infrastructure."""
from __future__ import annotations

import socket
from typing import Callable

from .. import __version__
from ..auth import DeviceStore, PairingManager
from ..links import app_link
from ..presence import ConnectionRegistry
from .ports import DeviceView, HostInfo, PairingOffer


class StoreDevicesAdapter:
    def __init__(self, store: DeviceStore, connections: ConnectionRegistry):
        self._store, self._connections = store, connections

    def list_devices(self) -> list[DeviceView]:
        out = []
        for d in self._store.list():
            n = self._connections.count(d.id)
            out.append(DeviceView(d.id, d.name, d.created, d.last_seen, n > 0, n))
        return out

    async def remove_device(self, device_id: str) -> bool:
        removed = self._store.revoke(device_id)
        await self._connections.kick(device_id)
        return removed


class PairingManagerAdapter:
    def __init__(self, manager: PairingManager, scheme: Callable[[], str], port: int, hosts: Callable[[], list[str]]):
        self._manager, self._scheme, self._port, self._hosts = manager, scheme, port, hosts

    def new_offer(self) -> PairingOffer:
        code = self._manager.new_code()
        bases = [f"{self._scheme()}://{h}:{self._port}" for h in self._hosts()]
        return PairingOffer(code, self._manager.ttl, [f"{b}/#pair={code}" for b in bases], [app_link(b, code) for b in bases])


class QrSvgAdapter:
    def svg(self, text: str) -> str:
        import qrcode
        from qrcode.image.svg import SvgPathImage
        img = qrcode.make(text, image_factory=SvgPathImage, box_size=10, border=0)
        return img.to_string(encoding="unicode")


class SystemHostAdapter:
    def __init__(self, scheme: Callable[[], str], port: int, addresses: Callable[[], list[str]]):
        self._scheme, self._port, self._addresses = scheme, port, addresses

    def info(self) -> HostInfo:
        return HostInfo(socket.gethostname(), __version__, self._scheme(), self._port, self._addresses())
