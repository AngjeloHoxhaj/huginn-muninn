"""Live WebSocket connections per paired device: who is online, and cutting a device off when it is unpaired."""
from __future__ import annotations

from collections import defaultdict

from fastapi import WebSocket
from starlette.websockets import WebSocketState


class ConnectionRegistry:
    def __init__(self) -> None:
        self._conns: dict[str, set[WebSocket]] = defaultdict(set)

    def register(self, device_id: str, ws: WebSocket) -> None:
        self._conns[device_id].add(ws)

    def _live(self, device_id: str) -> set[WebSocket]:
        live = {ws for ws in self._conns.get(device_id, ())
                if WebSocketState.DISCONNECTED not in (ws.client_state, ws.application_state)}
        if live:
            self._conns[device_id] = live
        else:
            self._conns.pop(device_id, None)
        return live

    def count(self, device_id: str) -> int:
        return len(self._live(device_id))

    async def kick(self, device_id: str) -> int:
        """Close every live socket of a device (used when it is unpaired). Returns how many were open."""
        live = list(self._live(device_id))
        self._conns.pop(device_id, None)
        for ws in live:
            try:
                await ws.close(code=1008)
            except Exception:  # noqa: BLE001 - already gone
                pass
        return len(live)
