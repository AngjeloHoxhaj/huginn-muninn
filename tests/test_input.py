import json
import time

import pytest
from starlette.websockets import WebSocketDisconnect

from conftest import make_paired_app
from huginn.config import InputConfig
from huginn.input_backends import MockBackend, probe
from huginn.input_ws import InputSession, accelerate


def sess(**kw):
    cfg = InputConfig(backend="mock", acceleration=kw.pop("acceleration", 0.0), **kw)
    b = MockBackend()
    return InputSession(b, cfg), b


# ---------- pure logic ----------
def test_accelerate_gain_grows_with_speed_and_keeps_remainder():
    rem = [0.0, 0.0]
    slow = accelerate(2, 0, 1.0, 0.6, rem)
    fast = accelerate(40, 0, 1.0, 0.6, [0.0, 0.0])
    assert slow[0] == 2 and fast[0] > 40 * 2
    rem = [0.0, 0.0]
    total = sum(accelerate(0.4, 0, 1.0, 0.0, rem)[0] for _ in range(10))
    assert total == 4  # fractional movement is not lost


def test_feed_validation():
    s, _ = sess()
    for bad in [{"t": "m", "dx": "1", "dy": 0}, {"t": "m", "dx": True, "dy": 0},
                {"t": "m", "dx": float("inf"), "dy": 0}, {"t": "m", "dx": float("nan"), "dy": 0},
                {"t": "b", "b": "side", "a": "down"}, {"t": "b", "b": "left", "a": "hold"},
                {"t": "zzz"}, {}]:
        assert s.feed(bad) is False, bad


def test_motion_is_coalesced_and_clamped():
    s, b = sess()
    for _ in range(100):
        s.feed({"t": "m", "dx": 1, "dy": 0})
    s.feed({"t": "m", "dx": 10**9, "dy": 0})  # clamped to MAX_DELTA
    s.flush()
    assert b.events == [("move", 1100, 0)]


def test_button_order_relative_to_motion_is_preserved():
    s, b = sess()
    s.feed({"t": "m", "dx": 5, "dy": 0})
    s.feed({"t": "b", "b": "left", "a": "down"})
    s.feed({"t": "m", "dx": 0, "dy": 7})
    s.feed({"t": "b", "b": "left", "a": "up"})
    s.feed({"t": "b", "b": "right", "a": "click"})
    s.flush()
    assert b.events == [("move", 5, 0), ("button", "left", True), ("move", 0, 7),
                        ("button", "left", False), ("button", "right", True), ("button", "right", False)]
    assert s.held == set()


def test_raw_motion_bypasses_acceleration_and_is_not_mixed_with_touch_motion():
    s, b = sess(acceleration=2.0, sensitivity=3.0)       # touch motion would be scaled heavily
    s.feed({"t": "m", "dx": 10, "dy": 0, "raw": True})
    s.feed({"t": "m", "dx": 0.5, "dy": 0.5, "raw": True})
    s.flush()
    assert b.events == [("move", 10, 0)]                  # linear; the 0.5 px remainder is carried over
    s.feed({"t": "m", "dx": 0.6, "dy": 0.6, "raw": True})
    s.flush()
    assert b.events[-1] == ("move", 1, 1)                 # 0.5 + 0.6 -> 1 px, not lost
    s.feed({"t": "m", "dx": 5, "dy": 0})                  # touch motion: sensitivity/acceleration applied
    s.feed({"t": "m", "dx": 5, "dy": 0, "raw": True})     # switching kinds commits the previous one first
    s.flush()
    assert b.events[-2][1] > 5 * 3 and b.events[-1] == ("move", 5, 0)


def test_non_boolean_raw_flag_is_treated_as_touch_motion():
    s, b = sess()
    s.feed({"t": "m", "dx": 4, "dy": 0, "raw": "yes"})
    s.flush()
    assert b.events == [("move", 4, 0)]


def test_scroll_accumulates_in_steps():
    s, b = sess(scroll_step_px=40)
    s.feed({"t": "s", "dx": 0, "dy": 30})
    s.flush()
    assert b.events == []
    s.feed({"t": "s", "dx": 0, "dy": 30})
    s.flush()
    assert b.events == [("scroll", 1, 0)]       # 60px -> 1 notch, 20px carried over
    s.feed({"t": "s", "dx": -100, "dy": -60})
    s.flush()
    assert b.events[-1] == ("scroll", -1, -2)   # carried 20 + (-80) => -1 notch; -100px => -2 notches


def test_kill_releases_held_buttons_and_drops_queue():
    s, b = sess()
    s.feed({"t": "b", "b": "left", "a": "down"})
    s.flush()
    s.feed({"t": "m", "dx": 50, "dy": 50})
    s.feed({"t": "kill"})
    s.flush()
    assert ("button", "left", False) in b.events
    assert ("move", 50, 50) not in b.events
    assert s.held == set()


def test_queue_is_bounded():
    s, _ = sess()
    for _ in range(5000):
        s.feed({"t": "b", "b": "left", "a": "click"})
    assert len(s.events) <= 1024


def test_backend_failure_is_captured():
    s, b = sess()
    b.move_rel = lambda *a: (_ for _ in ()).throw(RuntimeError("display gone"))
    s.feed({"t": "m", "dx": 3, "dy": 3})
    s.flush()
    assert "display gone" in s.failure


# ---------- probing / diagnostics ----------
def test_probe_wayland_fails_loudly():
    be, caps = probe(InputConfig(backend="auto"), {"XDG_SESSION_TYPE": "wayland"})
    assert be is None and not caps.available
    assert "Wayland" in caps.reason and "X11" in caps.hint


def test_probe_disabled_and_unknown():
    assert not probe(InputConfig(enabled=False))[1].available
    assert "unknown" in probe(InputConfig(backend="bogus"))[1].reason


def test_probe_bad_display_gives_actionable_hint():
    be, caps = probe(InputConfig(backend="x11", display=":65000"), {})
    assert be is None and not caps.available
    assert "import-environment" in caps.hint


def test_probe_mock():
    be, caps = probe(InputConfig(backend="mock"), {})
    assert isinstance(be, MockBackend) and caps.available


# ---------- websocket ----------
def test_input_ws_requires_token(tmp_path):
    c, token, _ = make_paired_app(tmp_path)
    for url in ("/ws/input", "/ws/input?token=nope"):
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(url):
                pass


def test_input_ws_end_to_end_with_mock(tmp_path, watchdog):
    c, token, svc = make_paired_app(tmp_path)
    with c.websocket_connect(f"/ws/input?token={token}") as ws:
        caps = json.loads(ws.receive_text())
        assert caps["t"] == "caps" and caps["available"] and caps["backend"] == "mock"
        ws.send_text(json.dumps({"t": "ping", "ts": 7}))
        assert json.loads(ws.receive_text()) == {"t": "pong", "ts": 7}
        for _ in range(50):
            ws.send_text(json.dumps({"t": "m", "dx": 2, "dy": 1}))
        ws.send_text("not json")
        ws.send_text(json.dumps({"t": "b", "b": "left", "a": "down"}))
        time.sleep(0.15)
        backend = svc.input._backend
        moves = [e for e in backend.events if e[0] == "move"]
        assert 1 <= len(moves) < 50                      # coalesced, not 50 separate events
        assert sum(e[1] for e in moves) == 100 and sum(e[2] for e in moves) == 50
        assert ("button", "left", True) in backend.events
    time.sleep(0.15)                                      # socket closed with the button held
    assert ("button", "left", False) in backend.events    # => released automatically


def test_input_ws_reports_unavailable_backend(tmp_path, watchdog):
    c, token, _ = make_paired_app(tmp_path, InputConfig(enabled=False))
    with c.websocket_connect(f"/ws/input?token={token}") as ws:
        caps = json.loads(ws.receive_text())
        assert caps["available"] is False and caps["reason"]
        ws.send_text(json.dumps({"t": "m", "dx": 1, "dy": 1}))  # ignored, no crash
        ws.send_text(json.dumps({"t": "ping", "ts": 1}))
        assert json.loads(ws.receive_text())["t"] == "pong"


def test_capabilities_endpoint(tmp_path):
    c, token, _ = make_paired_app(tmp_path)
    r = c.get("/api/input/capabilities")
    assert r.status_code == 200 and r.json()["backend"] == "mock" and r.json()["max_rate_hz"] == 120
    c.headers.pop("Authorization")
    assert c.get("/api/input/capabilities").status_code == 401
