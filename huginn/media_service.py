"""MediaService: backend lifecycle, player state snapshots, optional queue provider."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Mapping, Protocol

from .config import MediaConfig
from .media_backends import (ACTIONS, MediaBackend, MediaCapability, MediaError, NowPlaying, QueueItem,
                             probe_media)

log = logging.getLogger("huginn.media")
RETRY_SECONDS = 5.0


class QueueProvider(Protocol):
    """Optional source of "Up Next" for players whose queue MPRIS cannot show (see media_backends.py)."""
    async def upcoming(self, now: NowPlaying) -> list[QueueItem]: ...


class MediaService:
    def __init__(self, cfg: MediaConfig, env: Mapping[str, str] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.cfg, self._env, self._clock = cfg, env, clock
        self._backend: MediaBackend | None = None
        self._caps: MediaCapability | None = None
        self._next_probe = 0.0
        self._lock = asyncio.Lock()
        self.queue_provider: QueueProvider | None = None
        self.last_art: str | None = None

    async def acquire(self) -> tuple[MediaBackend | None, MediaCapability]:
        async with self._lock:
            if self._backend is None and self._clock() >= self._next_probe:
                self._backend, self._caps = await probe_media(self.cfg, self._env)
                if self._backend is None:
                    self._next_probe = self._clock() + RETRY_SECONDS
                    log.warning("media unavailable: %s", self._caps.reason)
                else:
                    log.info("media backend ready: %s", self._caps.backend)
            return self._backend, self._caps or MediaCapability(False, "none", "media backend not ready yet")

    async def reset(self) -> None:
        async with self._lock:
            if self._backend:
                await self._backend.close()
            self._backend = self._caps = None
            self._next_probe = self._clock() + RETRY_SECONDS

    async def snapshot(self) -> dict[str, Any]:
        backend, caps = await self.acquire()
        out: dict[str, Any] = {**caps.public(), "players": [], "now": None, "poll_interval": self.cfg.poll_interval}
        if backend is None:
            return out
        try:
            infos, now = await backend.snapshot()
            if now is not None and not now.queue_supported and self.queue_provider is not None:
                now.queue, now.queue_supported = await self.queue_provider.upcoming(now), True
        except Exception as e:  # noqa: BLE001 - bus went away, player crashed mid-call, ...
            log.warning("media backend failed: %s", e)
            await self.reset()
            return {**out, "available": False, "reason": f"lost the connection to the media backend: {e}"}
        active = now.player_id if now else None
        out["players"] = [{"id": i.id, "name": i.name, "status": i.status, "active": i.id == active,
                           "pinned": i.id == backend.pinned} for i in infos]
        out["now"] = now.to_dict() if now else None
        self.last_art = now.art_url if now else None
        return out

    async def _backend_or_raise(self) -> MediaBackend:
        backend, caps = await self.acquire()
        if backend is None:
            raise MediaError("unavailable", caps.reason or "media control is unavailable", 503)
        return backend

    async def select(self, player_id: str | None) -> None:
        await (await self._backend_or_raise()).select(player_id)

    async def act(self, action: str, value: float | None = None) -> None:
        if action not in ACTIONS:
            raise MediaError("unknown_action", f"unknown action {action!r}")
        backend = await self._backend_or_raise()
        try:
            await backend.act(action, value)
        except MediaError:
            raise
        except Exception as e:  # noqa: BLE001
            await self.reset()
            raise MediaError("backend_error", str(e), 502)
