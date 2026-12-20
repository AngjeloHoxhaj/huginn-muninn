import json
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from huginn.auth import (MAX_PAIR_FAILURES, DeviceStore, PairingManager, sign_download,
                         verify_download)


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_pairing_code_single_use():
    pm = PairingManager(300)
    code = pm.new_code()
    assert pm.redeem(code.lower()) is True  # case-insensitive
    assert pm.redeem(code) is False


def test_pairing_code_expires():
    clock = FakeClock()
    pm = PairingManager(60, clock=clock)
    code = pm.new_code()
    clock.t = 61
    assert pm.redeem(code) is False


def test_pairing_lockout_kills_valid_code():
    pm = PairingManager(300)
    code = pm.new_code()
    for _ in range(MAX_PAIR_FAILURES):
        assert pm.redeem("WRONGWRONG") is False
    assert pm.redeem(code) is False


def test_device_store_hashes_tokens_and_persists(tmp_path):
    path = tmp_path / "devices.json"
    store = DeviceStore(path)
    dev, token = store.add("Nothing Phone")
    assert token not in path.read_text()
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    reloaded = DeviceStore(path)
    assert reloaded.verify(token).id == dev.id
    assert reloaded.verify(token + "x") is None
    assert reloaded.verify(None) is None
    assert reloaded.revoke(dev.id) and reloaded.verify(token) is None


def test_signed_links():
    secret = b"k" * 32
    exp = int(time.time()) + 60
    sig = sign_download(secret, "R/a.txt", exp)
    assert verify_download(secret, "R/a.txt", exp, sig)
    assert not verify_download(secret, "R/b.txt", exp, sig)
    assert not verify_download(secret, "R/a.txt", exp + 1, sig)
    assert not verify_download(secret, "R/a.txt", exp, sig, now=exp + 1)


def test_api_requires_token(client, env):
    for method, url in [("get", "/api/status"), ("get", "/api/files"), ("get", "/api/devices"),
                        ("post", "/api/uploads"), ("post", "/api/files/rename"),
                        ("delete", "/api/files?path=Docs/hello.txt")]:
        assert getattr(client, method)(url).status_code == 401, url
    assert client.get("/api/files", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/files/download?path=Docs/hello.txt").status_code == 401


def test_pair_new_is_loopback_only(client, loopback):
    assert client.post("/api/pair/new").status_code == 403
    assert loopback.post("/api/pair/new").status_code == 200


def test_pair_flow(client, loopback):
    code = loopback.post("/api/pair/new").json()["code"]
    assert client.post("/api/pair", json={"code": "BADCODE123"}).status_code == 403
    r = client.post("/api/pair", json={"code": code, "device_name": "Pixel"})
    assert r.status_code == 200
    token = r.json()["token"]
    assert client.get("/api/status", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.post("/api/pair", json={"code": code}).status_code == 403  # single use


def test_revoke_device(authed):
    devs = authed.get("/api/devices").json()["devices"]
    assert authed.delete(f"/api/devices/{devs[0]['id']}").status_code == 200
    assert authed.get("/api/status").status_code == 401


def test_websocket_rejects_without_token(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws"):
            pass
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws?token=bad"):
            pass


def test_websocket_ping_pong(env, loopback):
    code = loopback.post("/api/pair/new").json()["code"]
    c = TestClient(env["app"])
    token = c.post("/api/pair", json={"code": code}).json()["token"]
    with c.websocket_connect(f"/ws?token={token}") as ws:
        ws.send_text(json.dumps({"t": "ping", "ts": 123}))
        assert json.loads(ws.receive_text()) == {"t": "pong", "ts": 123}
