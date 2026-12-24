import asyncio
import json
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from huginn.app import create_app
from huginn.config import Config, MediaConfig
from huginn.media_backends import (MediaError, MockMediaBackend, PlayerInfo, PlayerSelector, QueueItem,
                                   probe_media)
from huginn.media_service import MediaService

run = asyncio.run


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def P(pid, status, name=None):
    return PlayerInfo(pid, name or pid, status)


# ---------------------------------------------------------------- mock backend
def test_mock_snapshot_queue_and_time():
    clock = Clock()
    b = MockMediaBackend(clock=clock)
    infos, now = run(b.snapshot())
    assert [i.id for i in infos] == ["mock.spotify", "mock.firefox"]
    assert (now.player_id, now.status, now.title, now.artist) == ("mock.spotify", "playing", "Midnight City", "M83")
    assert now.queue_supported and [q.title for q in now.queue] == ["Intro", "Teardrop"]
    assert now.position == 0 and now.duration == 244 and now.can_next and now.volume == 0.8
    clock.t += 10
    assert run(b.snapshot())[1].position == pytest.approx(10)


def test_mock_transport_actions():
    clock = Clock()
    b = MockMediaBackend(clock=clock)
    snap = lambda: run(b.snapshot())[1]
    run(b.act("play_pause"))
    clock.t += 50
    assert snap().status == "paused" and snap().position == 0          # frozen while paused
    run(b.act("play"))
    clock.t += 20
    assert snap().position == pytest.approx(20)
    run(b.act("pause"))
    run(b.act("next"))
    assert snap().title == "Intro" and snap().position == 0
    run(b.act("seek", 60))
    run(b.act("prev"))                                                  # >3 s in: restarts the track
    assert snap().title == "Intro" and snap().position == 0
    run(b.act("prev"))                                                  # at the start: previous track
    assert snap().title == "Midnight City"
    run(b.act("seek", 99999))
    assert snap().position == 244                                       # clamped to the duration
    run(b.act("volume", 7))
    assert snap().volume == 1.0
    run(b.act("volume", -1))
    assert snap().volume == 0.0
    run(b.act("next")); run(b.act("next"))
    with pytest.raises(MediaError) as e:
        run(b.act("next"))
    assert e.value.status == 409


@pytest.mark.parametrize("action,value", [("seek", None), ("seek", "10"), ("volume", float("nan")),
                                          ("volume", True), ("explode", None)])
def test_mock_rejects_bad_actions(action, value):
    with pytest.raises(MediaError) as e:
        run(MockMediaBackend().act(action, value))
    assert e.value.status == 400


def test_mock_without_players():
    b = MockMediaBackend(with_defaults=False)
    assert run(b.snapshot()) == ([], None)
    with pytest.raises(MediaError) as e:
        run(b.act("play"))
    assert e.value.code == "no_player"


# ---------------------------------------------------------------- selection policy
def test_selector_follows_what_is_playing():
    s = PlayerSelector()
    a, f = "spotify", "firefox"
    assert s.choose([P(a, "paused"), P(f, "playing")]).id == f
    assert s.choose([P(a, "paused"), P(f, "paused")]).id == f           # nothing playing: stay on the last one
    assert s.choose([P(a, "playing"), P(f, "paused")]).id == a          # a started: switch to it
    assert s.choose([P(a, "playing"), P(f, "playing")]).id == f         # f newly started while a keeps playing
    assert s.choose([P(a, "playing"), P(f, "playing")]).id == f         # ...and it sticks
    assert s.choose([P(a, "playing")]).id == a                          # f closed
    assert s.choose([]) is None


def test_selector_pinning_preferred_and_default():
    s = PlayerSelector()
    s.pinned = "firefox"
    assert s.choose([P("spotify", "playing"), P("firefox", "paused")]).id == "firefox"
    assert s.choose([P("spotify", "playing")]).id == "spotify"          # pinned player closed: automatic again
    s.pinned = None
    s = PlayerSelector(preferred=["firefox", "vlc"])
    assert s.choose([P("org.mpris.vlc", "paused", "VLC"), P("org.mpris.firefox.i1", "paused", "Firefox")]).id.endswith("i1")
    s = PlayerSelector(default="vlc")
    assert s.choose([P("a.spotify", "stopped", "Spotify"), P("a.vlc", "stopped", "VLC media player")]).id == "a.vlc"


def test_backend_pin_and_unpin():
    b = MockMediaBackend()
    run(b.select("mock.firefox"))
    assert run(b.snapshot())[1].player_id == "mock.firefox" and b.pinned == "mock.firefox"
    run(b.select(None))
    assert run(b.snapshot())[1].player_id == "mock.spotify"
    with pytest.raises(MediaError) as e:
        run(b.select("nope"))
    assert e.value.status == 404


# ---------------------------------------------------------------- probing and service
def test_probe_variants(tmp_path):
    be, caps = run(probe_media(MediaConfig(enabled=False)))
    assert be is None and "disabled" in caps.reason
    assert "unknown" in run(probe_media(MediaConfig(backend="bogus")))[1].reason
    be, caps = run(probe_media(MediaConfig(backend="mock")))
    assert isinstance(be, MockMediaBackend) and caps.available
    be, caps = run(probe_media(MediaConfig(backend="auto"), {"XDG_RUNTIME_DIR": str(tmp_path)}))   # no bus socket there
    assert be is None and not caps.available and "import-environment" in caps.hint
    be, caps = run(probe_media(MediaConfig(backend="mpris"), {"DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp_path}/none"}))
    assert be is None and "cannot connect" in caps.reason


def test_service_queue_provider_fills_unsupported_queues():
    class NoQueue(MockMediaBackend):
        async def snapshot(self):
            infos, now = await super().snapshot()
            now.queue, now.queue_supported = [], False
            return infos, now

    class Provider:
        async def upcoming(self, now):
            return [QueueItem("From provider", "Someone")]

    async def go():
        svc = MediaService(MediaConfig(backend="mock"))
        svc._backend, svc._caps = NoQueue(), (await probe_media(MediaConfig(backend="mock")))[1]
        plain = await svc.snapshot()
        svc.queue_provider = Provider()
        return plain, await svc.snapshot()

    plain, filled = run(go())
    assert plain["now"]["queue_supported"] is False and plain["now"]["queue"] == []
    assert filled["now"]["queue_supported"] is True and filled["now"]["queue"][0]["title"] == "From provider"


def test_service_recovers_after_a_backend_failure():
    clock = Clock()

    async def go():
        svc = MediaService(MediaConfig(backend="mock"), clock=clock)
        assert (await svc.snapshot())["available"]
        async def boom():
            raise RuntimeError("bus went away")
        svc._backend.snapshot = boom
        down = await svc.snapshot()
        still = await svc.snapshot()                  # within the retry window: stays unavailable
        clock.t += 6
        return down, still, await svc.snapshot()

    down, still, back = run(go())
    assert not down["available"] and "bus went away" in down["reason"] and not still["available"]
    assert back["available"] and back["now"]["title"] == "Midnight City"


# ---------------------------------------------------------------- REST + WebSocket
@pytest.fixture
def api(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    cfg = Config(roots={"R": root}, state_dir=tmp_path / "state", muninn_dir=tmp_path / "ui",
                 media=MediaConfig(backend="mock", poll_interval=0.1))
    app = create_app(cfg)
    code = TestClient(app, client=("127.0.0.1", 1)).post("/api/pair/new").json()["code"]
    c = TestClient(app)
    token = c.post("/api/pair", json={"code": code, "device_name": "t"}).json()["token"]
    c.headers["Authorization"] = f"Bearer {token}"
    return c, token, app.state.services


def test_endpoints_require_auth(api):
    c, token, _ = api
    anon = TestClient(c.app)
    assert anon.get("/api/media/state").status_code == 401
    assert anon.post("/api/media/action", json={"action": "pause"}).status_code == 401
    assert anon.post("/api/media/player", json={"player": None}).status_code == 401
    for url in ("/ws/media", "/ws/media?token=bad"):
        with pytest.raises(WebSocketDisconnect):
            with anon.websocket_connect(url):
                pass


def test_state_players_and_actions(api):
    c, _, _ = api
    s = c.get("/api/media/state").json()
    assert s["available"] and s["backend"] == "mock" and s["poll_interval"] == 0.1
    assert [p["id"] for p in s["players"]] == ["mock.spotify", "mock.firefox"]
    assert s["players"][0]["active"] and not s["players"][0]["pinned"]
    assert s["now"]["title"] == "Midnight City" and s["now"]["art"] is None and "art_url" not in s["now"]
    assert [q["title"] for q in s["now"]["queue"]] == ["Intro", "Teardrop"]
    assert c.post("/api/media/action", json={"action": "pause"}).json()["now"]["status"] == "paused"
    assert c.post("/api/media/action", json={"action": "seek", "value": 100}).json()["now"]["position"] == 100
    assert c.post("/api/media/action", json={"action": "volume", "value": 0.3}).json()["now"]["volume"] == 0.3
    assert c.post("/api/media/action", json={"action": "next"}).json()["now"]["title"] == "Intro"
    assert c.post("/api/media/action", json={"action": "explode"}).status_code == 400
    assert c.post("/api/media/action", json={"action": "seek"}).status_code == 400
    assert c.post("/api/media/action", json={"action": "seek", "value": "x"}).status_code == 422
    c.post("/api/media/action", json={"action": "next"})
    assert c.post("/api/media/action", json={"action": "next"}).status_code == 409


def test_switching_players(api):
    c, _, _ = api
    s = c.post("/api/media/player", json={"player": "mock.firefox"}).json()
    assert s["now"]["player_id"] == "mock.firefox" and [p["pinned"] for p in s["players"]] == [False, True]
    assert c.post("/api/media/action", json={"action": "play"}).json()["now"]["status"] == "playing"
    assert c.post("/api/media/player", json={"player": "ghost"}).status_code == 404
    assert c.post("/api/media/player", json={"player": None}).json()["players"][1]["pinned"] is False


def test_album_art_links(api, tmp_path):
    c, _, svc = api
    anon = TestClient(c.app)
    c.post("/api/media/player", json={"player": "mock.firefox"})
    link = c.get("/api/media/state").json()["now"]["art"]
    assert link.startswith("/api/media/art?key=")
    r = anon.get(link, follow_redirects=False)                          # signed link: no bearer token needed
    assert r.status_code == 302 and r.headers["location"] == "https://example.invalid/lofi.jpg"
    assert anon.get(link[:-3] + "000").status_code == 403               # tampered signature
    c.post("/api/media/player", json={"player": "mock.spotify"})
    c.get("/api/media/state")
    assert anon.get(link).status_code == 404                            # track changed: old link is dead
    # a local file: served only if it really is an image
    png = tmp_path / "cover.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 20)
    txt = tmp_path / "secret.txt"
    txt.write_text("not an image")
    from huginn.media_backends import _MockTrack
    svc.media._backend.add_player("mock.local", "Local", [_MockTrack("a", "b", art_url=f"file://{png}")], "playing")
    svc.media._backend.add_player("mock.evil", "Evil", [_MockTrack("a", "b", art_url=f"file://{txt}")], "paused")
    c.post("/api/media/player", json={"player": "mock.local"})
    ok = anon.get(c.get("/api/media/state").json()["now"]["art"])
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/png" and ok.content.startswith(b"\x89PNG")
    c.post("/api/media/player", json={"player": "mock.evil"})
    assert anon.get(c.get("/api/media/state").json()["now"]["art"]).status_code == 404


def _next_state(ws, pred=lambda s: True):
    while True:
        m = json.loads(ws.receive_text())
        if m["t"] == "state" and pred(m):
            return m


def test_websocket_stream_and_commands(api, watchdog):
    c, token, svc = api
    with c.websocket_connect(f"/ws/media?token={token}") as ws:
        first = json.loads(ws.receive_text())
        assert first["t"] == "state" and first["now"]["title"] == "Midnight City"
        ws.send_text(json.dumps({"t": "ping", "ts": 3}))
        assert _pong(ws) == 3
        ws.send_text(json.dumps({"t": "action", "action": "pause"}))
        assert _next_state(ws, lambda s: s["now"]["status"] == "paused")
        ws.send_text(json.dumps({"t": "select", "player": "mock.firefox"}))
        assert _next_state(ws, lambda s: s["now"]["player_id"] == "mock.firefox")
        ws.send_text(json.dumps({"t": "action", "action": "explode"}))
        err = _next_until(ws, "error")
        assert err["code"] == "unknown_action"
        ws.send_text(json.dumps({"t": "select", "player": "ghost"}))
        assert _next_until(ws, "error")["code"] == "unknown_player"
        # a change made on the PC itself is pushed without any request from the phone
        svc.media._backend.players["mock.firefox"].set_status("playing")
        assert _next_state(ws, lambda s: s["now"]["status"] == "playing")


def _pong(ws):
    while True:
        m = json.loads(ws.receive_text())
        if m["t"] == "pong":
            return m["ts"]


def _next_until(ws, kind):
    while True:
        m = json.loads(ws.receive_text())
        if m["t"] == kind:
            return m


def test_websocket_when_media_is_unavailable(tmp_path, watchdog):
    cfg = Config(roots={"R": tmp_path}, state_dir=tmp_path / "s", muninn_dir=tmp_path / "ui",
                 media=MediaConfig(enabled=False))
    app = create_app(cfg)
    code = TestClient(app, client=("127.0.0.1", 1)).post("/api/pair/new").json()["code"]
    c = TestClient(app)
    token = c.post("/api/pair", json={"code": code}).json()["token"]
    with c.websocket_connect(f"/ws/media?token={token}") as ws:
        s = json.loads(ws.receive_text())
        assert s["available"] is False and "disabled" in s["reason"] and s["now"] is None
        ws.send_text(json.dumps({"t": "action", "action": "pause"}))
        assert _next_until(ws, "error")["code"] == "unavailable"


# ---------------------------------------------------------------- real D-Bus (skipped without dbus-daemon)
pytestmark_dbus = pytest.mark.skipif(shutil.which("dbus-daemon") is None, reason="dbus-daemon not installed")


@pytest.fixture(scope="module")
def session_bus():
    proc = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address=1"],
                            stdout=subprocess.PIPE, text=True)
    yield proc.stdout.readline().strip()
    proc.terminate()
    proc.wait(timeout=5)


@pytestmark_dbus
def test_mpris_backend_against_a_real_session_bus(session_bus):
    pytest.importorskip("dbus_fast")
    from dbus_fast import Variant
    from dbus_fast.aio import MessageBus
    from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_property, method

    from huginn.media_backends import MprisBackend

    class Root(ServiceInterface):
        def __init__(self, ident):
            super().__init__("org.mpris.MediaPlayer2")
            self.ident = ident

        @dbus_property(access=PropertyAccess.READ)
        def Identity(self) -> "s":
            return self.ident

    class Player(ServiceInterface):
        def __init__(self, status, title, artists):
            super().__init__("org.mpris.MediaPlayer2.Player")
            self.status, self.title, self.artists = status, title, artists
            self.pos, self.vol, self.calls = 30_000_000, 0.5, []

        @dbus_property(access=PropertyAccess.READ)
        def PlaybackStatus(self) -> "s":
            return self.status

        @dbus_property(access=PropertyAccess.READ)
        def Metadata(self) -> "a{sv}":
            return {"mpris:trackid": Variant("o", "/fake/track/1"), "mpris:length": Variant("x", 240_000_000),
                    "xesam:title": Variant("s", self.title), "xesam:artist": Variant("as", self.artists),
                    "xesam:album": Variant("s", "Album"), "mpris:artUrl": Variant("s", "https://example.invalid/a.png")}

        @dbus_property(access=PropertyAccess.READ)
        def Position(self) -> "x":
            return self.pos

        @dbus_property()
        def Volume(self) -> "d":
            return self.vol

        @Volume.setter
        def Volume(self, v: "d"):
            self.vol = v

        @dbus_property(access=PropertyAccess.READ)
        def CanGoNext(self) -> "b":
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanGoPrevious(self) -> "b":
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanSeek(self) -> "b":
            return True

        @method()
        def Play(self):
            self.calls.append("Play")

        @method()
        def Pause(self):
            self.calls.append("Pause")

        @method()
        def PlayPause(self):
            self.calls.append("PlayPause")

        @method()
        def Next(self):
            self.calls.append("Next")

        @method()
        def Previous(self):
            self.calls.append("Previous")

        @method()
        def SetPosition(self, track_id: "o", position: "x"):
            self.calls.append(("SetPosition", track_id, position))

    async def scenario():
        spotify, firefox = Player("Playing", "Song A", ["Artist 1", "Artist 2"]), Player("Paused", "Video B", ["Channel"])
        buses = []
        for suffix, ident, p in (("spotify", "Spotify", spotify), ("firefox.instance_1_2", "Mozilla Firefox", firefox)):
            bus = await MessageBus(bus_address=session_bus).connect()
            bus.export("/org/mpris/MediaPlayer2", Root(ident))
            bus.export("/org/mpris/MediaPlayer2", p)
            await bus.request_name(f"org.mpris.MediaPlayer2.{suffix}")
            buses.append(bus)
        be, caps = await probe_media(MediaConfig(backend="mpris"), {"DBUS_SESSION_BUS_ADDRESS": session_bus})
        assert caps.available and caps.backend == "mpris"
        infos, now = await be.snapshot()
        assert {i.name for i in infos} == {"Spotify", "Mozilla Firefox"}
        assert (now.player_name, now.status, now.title, now.artist, now.album) == ("Spotify", "playing", "Song A", "Artist 1, Artist 2", "Album")
        assert (now.position, now.duration, now.volume) == (30.0, 240.0, 0.5)
        assert now.can_next and now.can_prev and now.can_seek and now.art_url.endswith("a.png")
        assert now.queue == [] and now.queue_supported is False            # honest: MPRIS has no queue
        await be.act("pause"); await be.act("next"); await be.act("prev"); await be.act("play_pause"); await be.act("play")
        assert spotify.calls == ["Pause", "Next", "Previous", "PlayPause", "Play"]
        await be.act("seek", 100)
        assert spotify.calls[-1] == ("SetPosition", "/fake/track/1", 100_000_000)
        await be.act("volume", 0.25)
        assert spotify.vol == 0.25
        await be.select("org.mpris.MediaPlayer2.firefox.instance_1_2")
        await be.act("play_pause")
        assert firefox.calls == ["PlayPause"]
        with pytest.raises(MediaError) as e:
            await be.select("org.mpris.MediaPlayer2.ghost")
        assert e.value.status == 404
        await be.select(None)
        firefox.status = "Playing"; spotify.status = "Paused"            # the browser starts a video
        assert (await be.snapshot())[1].player_name == "Mozilla Firefox"
        spotify_bus = buses.pop(0)
        spotify_bus.disconnect()                                          # a player quits
        await asyncio.sleep(0.2)
        assert [i.name for i in (await be.snapshot())[0]] == ["Mozilla Firefox"]
        await be.close()
        for b in buses:
            b.disconnect()

    run(scenario())
