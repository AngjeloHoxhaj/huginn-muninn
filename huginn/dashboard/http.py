"""Driving adapter: local-only admin API + WebSocket for the desktop dashboard (huginn/ui)."""
from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket

from ..media_backends import MediaError
from ..media_ws import ActionIn, PlayerIn, _http, public_state, run_media_stream
from ..services import Services, get_services
from .service import DashboardService

router = APIRouter()
LOCAL_CLIENTS = {"127.0.0.1", "::1"}
LOCAL_NAMES = {"127.0.0.1", "localhost", "::1"}


def _hostname(host_header: str) -> str:
    host = host_header.strip()
    if host.startswith("["):                       # [::1]:8000
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _local_ok(client: str, host: str, origin: str | None) -> bool:
    """Loopback peer + local Host (blocks DNS rebinding) + same-origin (blocks other websites)."""
    if client not in LOCAL_CLIENTS or _hostname(host) not in LOCAL_NAMES:
        return False
    return origin is None or urlparse(origin).netloc == host


def require_local_admin(request: Request) -> None:
    client = request.client.host if request.client else ""
    if not _local_ok(client, request.headers.get("host", ""), request.headers.get("origin")):
        raise HTTPException(403, "the dashboard API is only available from this PC")
    if request.headers.get("x-huginn-admin") != "1":      # custom header: cross-site pages cannot send it
        raise HTTPException(403, "missing X-Huginn-Admin header")


def dashboard(request: Request) -> DashboardService:
    return request.app.state.dashboard


@router.get("/api/admin/overview", dependencies=[Depends(require_local_admin)])
def overview(dash: DashboardService = Depends(dashboard)):
    return dash.overview()


@router.post("/api/admin/pairing", dependencies=[Depends(require_local_admin)])
def pairing(dash: DashboardService = Depends(dashboard)):
    return dash.start_pairing()


@router.delete("/api/admin/devices/{device_id}", dependencies=[Depends(require_local_admin)])
async def unpair(device_id: str, dash: DashboardService = Depends(dashboard)):
    if not await dash.unpair(device_id):
        raise HTTPException(404, "unknown device")
    return {"unpaired": device_id}


@router.get("/api/admin/media/state", dependencies=[Depends(require_local_admin)])
async def media_state(dash: DashboardService = Depends(dashboard), svc: Services = Depends(get_services)):
    return public_state(svc, await dash.media_state())


@router.post("/api/admin/media/player", dependencies=[Depends(require_local_admin)])
async def media_select(body: PlayerIn, dash: DashboardService = Depends(dashboard), svc: Services = Depends(get_services)):
    try:
        await dash.media_select(body.player)
    except MediaError as e:
        raise _http(e)
    return public_state(svc, await dash.media_state())


@router.post("/api/admin/media/action", dependencies=[Depends(require_local_admin)])
async def media_action(body: ActionIn, dash: DashboardService = Depends(dashboard), svc: Services = Depends(get_services)):
    try:
        await dash.media_act(body.action, body.value)
    except MediaError as e:
        raise _http(e)
    return public_state(svc, await dash.media_state())


@router.websocket("/ws/admin/media")
async def admin_media_socket(ws: WebSocket):
    client = ws.client.host if ws.client else ""
    if not _local_ok(client, ws.headers.get("host", ""), ws.headers.get("origin")):
        await ws.close(code=1008)
        return
    await ws.accept()
    await run_media_stream(ws, ws.app.state.services)
