import hashlib
import pytest
from fastapi.testclient import TestClient

from huginn.app import create_app
from huginn.config import Config


@pytest.fixture
def env(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "hello.txt").write_text("hello world")
    (docs / "sub").mkdir()
    (docs / "sub" / "deep.md").write_text("# deep")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("top secret")
    (docs / "escape").symlink_to(outside)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    cfg = Config(roots={"Docs": docs, "Inbox": inbox}, state_dir=tmp_path / "state",
                 muninn_dir=tmp_path / "no-ui", max_upload_bytes=10_000)
    app = create_app(cfg)
    return {"app": app, "cfg": cfg, "docs": docs, "inbox": inbox, "outside": outside,
            "svc": app.state.services}


@pytest.fixture
def loopback(env):
    return TestClient(env["app"], client=("127.0.0.1", 5555))


@pytest.fixture
def client(env):
    return TestClient(env["app"])


@pytest.fixture
def authed(env, loopback, client):
    code = loopback.post("/api/pair/new").json()["code"]
    r = client.post("/api/pair", json={"code": code, "device_name": "test phone"})
    assert r.status_code == 200
    client.headers["Authorization"] = f"Bearer {r.json()['token']}"
    return client


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
