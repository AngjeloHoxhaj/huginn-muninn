import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from huginn.app import create_app
from huginn.config import Config, MediaConfig
from huginn.dashboard.ports import DeviceView, HostInfo, PairingOffer
from huginn.dashboard.service import DashboardService

H = {"X-Huginn-Admin": "1"}


# ---- the core, with fake ports only (no FastAPI, no D-Bus, no files)
def test_core_service_with_fake_ports():
    removed = []

    class Devices:
        def list_devices(self):
            return [DeviceView("b", "Tablet", 20.0, None, False, 0), DeviceView("a", "Phone", 10.0, 5.0, True, 2)]

        async def remove_device(self, device_id):
            removed.append(device_id)
            return device_id == "a"

    class Pairing:
        def new_offer(self):
            return PairingOffer("ABCDEFGHJK", 300, ["http://192.168.1.5:8000/#pair=ABCDEFGHJK", "http://pc.local:8000/#pair=ABCDEFGHJK"])

    class Qr:
        def svg(self, text):
            return f"<svg>{text}</svg>"

    class Host:
        def info(self):
            return HostInfo("pc", "9.9", "http", 8000, ["192.168.1.5"])

    svc = DashboardService(Devices(), Pairing(), Qr(), Host(), media=None)
    o = svc.overview()
    assert [d["id"] for d in o["devices"]] == ["a", "b"] and o["devices"][0]["online"] and o["host"]["version"] == "9.9"
    p = svc.start_pairing()
    assert p["code"] == "ABCDEFGHJK" and p["qr_svg"] == "<svg>http://192.168.1.5:8000/#pair=ABCDEFGHJK</svg>"
    assert asyncio.run(svc.unpair("a")) is True and asyncio.run(svc.unpair("zzz")) is False and removed == ["a", "zzz"]


# ---- the HTTP adapter
@pytest.fixture
def world(tmp_path):
    cfg = Config(roots={"R": tmp_path}, state_dir=tmp_path / "state", muninn_dir=tmp_path / "ui",
                 media=MediaConfig(backend="mock", poll_interval=0.1))
    app = create_app(cfg)
    local = TestClient(app, client=("127.0.0.1", 1), base_url="http://127.0.0.1:8000")
    return app, local


def test_admin_api_is_local_only_and_csrf_safe(world, monkeypatch):
    app, local = world
    url = "/api/admin/overview"
    remote = TestClient(app, base_url="http://127.0.0.1:8000")                # peer is not loopback
    assert remote.get(url, headers=H).status_code == 403
    assert local.get(url).status_code == 403                                  # no custom header
    assert local.get(url, headers={**H, "Origin": "http://evil.example"}).status_code == 403
    assert local.get(url, headers={**H, "Host": "evil.example"}).status_code == 403   # DNS rebinding
    assert local.get(url, headers=H).status_code == 200
    with pytest.raises(WebSocketDisconnect):                                  # TestClient websockets always report peer "testclient"
        with remote.websocket_connect("/ws/admin/media"):
            pass
    monkeypatch.setattr("huginn.dashboard.http.LOCAL_CLIENTS", {"127.0.0.1", "::1", "testclient"})
    with pytest.raises(WebSocketDisconnect):                                  # loopback peer, but another website's Origin
        with local.websocket_connect("/ws/admin/media", headers={"host": "127.0.0.1:8000", "origin": "http://evil.example"}):
            pass


def test_pairing_offer_has_code_links_and_qr(world):
    _, local = world
    offer = local.post("/api/admin/pairing", headers=H).json()
    assert len(offer["code"]) == 10 and offer["expires_in"] == 300
    assert all(u.endswith(f"#pair={offer['code']}") for u in offer["urls"]) and "<svg" in offer["qr_svg"]
    phone = TestClient(local.app)                                             # the code really pairs a phone
    assert phone.post("/api/pair", json={"code": offer["code"], "device_name": "Pixel"}).status_code == 200
    assert [d["name"] for d in local.get("/api/admin/overview", headers=H).json()["devices"]] == ["Pixel"]


def test_unpair_revokes_and_cuts_live_connections(world, watchdog):
    app, local = world
    code = local.post("/api/admin/pairing", headers=H).json()["code"]
    phone = TestClient(app)
    token = phone.post("/api/pair", json={"code": code, "device_name": "Pixel"}).json()["token"]
    dev_id = local.get("/api/admin/overview", headers=H).json()["devices"][0]["id"]
    with phone.websocket_connect(f"/ws/media?token={token}") as ws:
        json.loads(ws.receive_text())
        dev = local.get("/api/admin/overview", headers=H).json()["devices"][0]
        assert dev["online"] and dev["connections"] == 1
        assert local.delete(f"/api/admin/devices/{dev_id}", headers=H).status_code == 200
        with pytest.raises(WebSocketDisconnect):                              # the open socket is closed by the server
            while True:
                ws.receive_text()
    assert phone.get("/api/status", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert local.get("/api/admin/overview", headers=H).json()["devices"] == []
    assert local.delete(f"/api/admin/devices/{dev_id}", headers=H).status_code == 404


def test_admin_media_state_and_stream(world, watchdog, monkeypatch):
    _, local = world
    monkeypatch.setattr("huginn.dashboard.http.LOCAL_CLIENTS", {"127.0.0.1", "::1", "testclient"})
    assert local.get("/api/admin/media/state", headers=H).json()["now"]["title"] == "Midnight City"
    assert local.post("/api/admin/media/action", headers=H, json={"action": "pause"}).json()["now"]["status"] == "paused"
    assert local.post("/api/admin/media/player", headers=H, json={"player": "ghost"}).status_code == 404
    with local.websocket_connect("/ws/admin/media", headers={"host": "127.0.0.1:8000"}) as ws:
        assert json.loads(ws.receive_text())["now"]["status"] == "paused"
