"""Application core of the desktop dashboard (no FastAPI, no D-Bus, no files: only ports)."""
from __future__ import annotations

from dataclasses import asdict

from .ports import DevicesPort, HostPort, MediaPort, PairingPort, QrPort


class DashboardService:
    def __init__(self, devices: DevicesPort, pairing: PairingPort, qr: QrPort, host: HostPort, media: MediaPort):
        self.devices, self.pairing, self.qr, self.host, self.media = devices, pairing, qr, host, media

    def overview(self) -> dict:
        devices = sorted(self.devices.list_devices(), key=lambda d: d.created)
        return {"host": asdict(self.host.info()), "devices": [asdict(d) for d in devices]}

    def start_pairing(self) -> dict:
        offer = self.pairing.new_offer()
        return {"code": offer.code, "expires_in": offer.expires_in, "urls": offer.urls, "app_urls": offer.app_urls,
                "qr_svg": self.qr.svg(offer.urls[0]) if offer.urls else "",
                "qr_app_svg": self.qr.svg(offer.app_urls[0]) if offer.app_urls else ""}

    async def unpair(self, device_id: str) -> bool:
        return await self.devices.remove_device(device_id)

    async def media_state(self) -> dict:
        return await self.media.snapshot()

    async def media_select(self, player_id: str | None) -> None:
        await self.media.select(player_id)

    async def media_act(self, action: str, value: float | None = None) -> None:
        await self.media.act(action, value)
