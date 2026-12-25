"""MediaService + REST/WebSocket endpoints for the Media tab."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel

from .auth import sign_download, verify_download
from .media_backends import MediaError
from .media_service import MediaService  # noqa: F401  (re-exported for callers)
from .services import Services, get_services, require_device, ws_device

log = logging.getLogger("huginn.media")
router = APIRouter()

IDLE_TIMEOUT = 60.0
HEARTBEAT_SECONDS = 5.0
DRIFT_SECONDS = 1.5
ART_LINK_TTL = 600
ART_MAX_BYTES = 5 * 1024 * 1024


# ---------------------------------------------------------------- public shape
def art_key(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:12]


def public_state(svc: Services, snap: dict[str, Any]) -> dict[str, Any]:
    """JSON for the phone: raw art URLs (maybe file paths) become short-lived signed links."""
    out = dict(snap)
    now = snap.get("now")
    if now:
        now = dict(now)
        url = now.pop("art_url", None)
        if url:
            exp = int(time.time()) + ART_LINK_TTL
            key = art_key(url)
            now["art"] = f"/api/media/art?key={key}&exp={exp}&sig={sign_download(svc.secret, f'media-art:{key}', exp)}"
        else:
            now["art"] = None
        now["queue"] = [{k: v for k, v in q.items() if k != "art_url"} for q in now["queue"]]
        out["now"] = now
    return out


def _http(e: MediaError) -> HTTPException:
    return HTTPException(e.status, e.message)


class PlayerIn(BaseModel):
    player: str | None = None


class ActionIn(BaseModel):
    action: str
    value: float | None = None


@router.get("/api/media/state", dependencies=[Depends(require_device)])
async def media_state(svc: Services = Depends(get_services)):
    return public_state(svc, await svc.media.snapshot())


@router.post("/api/media/player", dependencies=[Depends(require_device)])
async def media_select(body: PlayerIn, svc: Services = Depends(get_services)):
    try:
        await svc.media.select(body.player)
    except MediaError as e:
        raise _http(e)
    return public_state(svc, await svc.media.snapshot())


@router.post("/api/media/action", dependencies=[Depends(require_device)])
async def media_action(body: ActionIn, svc: Services = Depends(get_services)):
    try:
        await svc.media.act(body.action, body.value)
    except MediaError as e:
        raise _http(e)
    return public_state(svc, await svc.media.snapshot())


_MAGIC = ((b"\x89PNG", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))


def _read_image(url: str) -> tuple[bytes, str] | None:
    path = Path(unquote(urlparse(url).path))
    try:
        if path.stat().st_size > ART_MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    for magic, mime in _MAGIC:
        if data.startswith(magic):
            return data, mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return data, "image/webp"
    return None                                        # not an image: never serve arbitrary local files


@router.get("/api/media/art")
async def media_art(key: str, exp: int, sig: str, svc: Services = Depends(get_services)):
    if not verify_download(svc.secret, f"media-art:{key}", exp, sig):
        raise HTTPException(403, "invalid or expired link")
    url = svc.media.last_art
    if not url or art_key(url) != key:
        raise HTTPException(404, "no such artwork")     # the track changed since the link was made
    if url.startswith(("http://", "https://")):
        return RedirectResponse(url, status_code=302)
    if url.startswith("file://"):
        img = await run_in_threadpool(_read_image, url)
        if img:
            return Response(img[0], media_type=img[1], headers={"Cache-Control": "private, max-age=600"})
    raise HTTPException(404, "artwork unavailable")


# ---------------------------------------------------------------- websocket
def _change_key(snap: dict[str, Any]) -> str:
    s = json.loads(json.dumps(snap))
    if s.get("now"):
        s["now"].pop("position", None)
    return json.dumps(s, sort_keys=True)


@router.websocket("/ws/media")
async def media_socket(ws: WebSocket):
    if ws_device(ws) is None:
        await ws.close(code=1008)
        return
    await ws.accept()
    await run_media_stream(ws, ws.app.state.services)


async def run_media_stream(ws: WebSocket, svc: Services) -> None:
    """Push media state to an accepted socket and run its commands (Muninn and the desktop dashboard share this)."""
    send_lock = asyncio.Lock()
    last = {"key": None, "t": 0.0, "pos": 0.0, "playing": False}

    async def send(obj: dict) -> None:
        async with send_lock:
            await ws.send_text(json.dumps(obj))

    async def push(force: bool = False) -> None:
        snap = await svc.media.snapshot()
        now, t = snap.get("now"), time.monotonic()
        expected = last["pos"] + (t - last["t"] if last["playing"] else 0.0)
        drifted = bool(now) and abs(now["position"] - expected) > DRIFT_SECONDS
        key = _change_key(snap)
        if force or key != last["key"] or drifted or t - last["t"] >= HEARTBEAT_SECONDS:
            last.update(key=key, t=t, pos=now["position"] if now else 0.0, playing=bool(now) and now["status"] == "playing")
            await send({"t": "state", **public_state(svc, snap)})

    async def pusher() -> None:
        while True:
            try:
                await push()
            except Exception:  # noqa: BLE001 - a bad poll must not end the stream
                log.exception("media push failed")
            await asyncio.sleep(svc.config.media.poll_interval)

    task = asyncio.create_task(pusher())
    try:
        while True:
            raw = await asyncio.wait_for(ws.receive_text(), timeout=IDLE_TIMEOUT)
            if len(raw) > 1024:
                await ws.close(code=1009)
                return
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            kind = msg.get("t") if isinstance(msg, dict) else None
            try:
                if kind == "ping":
                    await send({"t": "pong", "ts": msg.get("ts")})
                    continue
                if kind == "action":
                    await svc.media.act(str(msg.get("action")), msg.get("value"))
                elif kind == "select":
                    player = msg.get("player")
                    await svc.media.select(player if isinstance(player, str) else None)
                else:
                    continue
                await push(force=True)
            except MediaError as e:
                await send({"t": "error", "code": e.code, "message": e.message})
    except (asyncio.TimeoutError, Exception):  # includes WebSocketDisconnect
        pass
    finally:
        task.cancel()
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass
