from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from huginn.app import create_app
from huginn.config import Config, MediaConfig
from huginn.desktop import dashboard_url

H = {"X-Huginn-Admin": "1"}


@pytest.fixture
def app(tmp_path):
    cfg = Config(roots={"R": tmp_path}, state_dir=tmp_path / "state", muninn_dir=tmp_path / "ui",
                 media=MediaConfig(backend="mock"))
    return create_app(cfg)


def preflight(client, origin, path="/api/status"):
    return client.options(path, headers={"Origin": origin, "Access-Control-Request-Method": "GET",
                                         "Access-Control-Request-Headers": "authorization"})


def test_cors_allows_the_android_app_origin_only(app):
    c = TestClient(app)
    ok = preflight(c, "https://localhost")
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == "https://localhost"
    assert "authorization" in ok.headers["access-control-allow-headers"].lower()
    bad = preflight(c, "https://evil.example")
    assert bad.status_code == 400 and "access-control-allow-origin" not in bad.headers


def test_cors_does_not_open_the_admin_api(app):
    local = TestClient(app, client=("127.0.0.1", 1), base_url="http://127.0.0.1:8000")
    r = local.get("/api/admin/overview", headers={**H, "Origin": "https://localhost"})
    assert r.status_code == 403                                      # still same-origin only
    assert "x-huginn-admin" not in preflight(local, "https://localhost", "/api/admin/overview").headers.get(
        "access-control-allow-headers", "").lower()


def test_pairing_offer_carries_an_app_link_the_app_can_parse(app):
    local = TestClient(app, client=("127.0.0.1", 1), base_url="http://127.0.0.1:8000")
    offer = local.post("/api/admin/pairing", headers=H).json()
    assert offer["app_urls"] and "<svg" in offer["qr_app_svg"]
    link = urlparse(offer["app_urls"][0])
    q = parse_qs(link.query)
    assert link.scheme == "muninn" and link.netloc == "pair" and q["c"] == [offer["code"]]
    assert offer["urls"][0].startswith(q["s"][0] + "/#pair=")        # same server as the browser link
    cli = local.post("/api/pair/new").json()                         # `huginn pair` prints these too
    assert cli["app_urls"][0].startswith("muninn://pair?s=")


def test_dashboard_url_for_the_desktop_window():
    cfg = Config(port=8123)
    assert dashboard_url(cfg) == "http://127.0.0.1:8123/ui/"
    assert dashboard_url(cfg, pair=True).endswith("/ui/#home?pair=1")
