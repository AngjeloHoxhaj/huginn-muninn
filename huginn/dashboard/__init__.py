"""Desktop dashboard: composition root that wires adapters into the application core."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from ..services import Services
from .adapters import PairingManagerAdapter, QrSvgAdapter, StoreDevicesAdapter, SystemHostAdapter
from .service import DashboardService

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def build_dashboard(svc: Services, lan_addresses: Callable[[], list[str]]) -> DashboardService:
    import socket
    scheme = lambda: "https" if svc.config.tls_enabled else "http"          # noqa: E731
    hosts = lambda: lan_addresses() + [f"{socket.gethostname()}.local"]     # noqa: E731
    return DashboardService(
        devices=StoreDevicesAdapter(svc.devices, svc.connections),
        pairing=PairingManagerAdapter(svc.pairing, scheme, svc.config.port, hosts),
        qr=QrSvgAdapter(),
        host=SystemHostAdapter(scheme, svc.config.port, lan_addresses),
        media=svc.media,
    )
