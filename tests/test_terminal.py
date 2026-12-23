import json
import os
import sys
import time

import pytest
from starlette.websockets import WebSocketDisconnect

from conftest import make_paired_app
from huginn.config import TerminalConfig
from huginn.terminal import ActionError, Param, build_registry, parse_action

PY = sys.executable
ACTIONS = [
    {"name": "hello", "argv": [PY, "-c", "print('hello')"]},
    {"name": "fail", "argv": [PY, "-c", "import sys; print('boom', file=sys.stderr); sys.exit(3)"]},
    {"name": "slow", "argv": [PY, "-c", "import time; print('go', flush=True); time.sleep(30)"], "timeout": 1},
    {"name": "slow-long", "argv": [PY, "-c", "import time; print('go', flush=True); time.sleep(30)"], "timeout": 20},
    {"name": "flood", "argv": [PY, "-c", "print('x' * 1_000_000)"]},
    {"name": "echo-arg", "argv": [PY, "-c", "import sys; print(sys.argv[1])", "{word}"],
     "params": {"word": {"pattern": ".+", "max_length": 400}}},
    {"name": "pick", "argv": [PY, "-c", "import sys; print(sys.argv[1])", "{which}"],
     "params": {"which": {"choices": ["alpha", "beta"]}}},
]


def tcfg(**kw):
    return TerminalConfig(actions=ACTIONS, max_output_bytes=kw.pop("max_output_bytes", 512 * 1024), **kw)


def collect(ws, stop=("exit", "error")):
    msgs = []
    while True:
        m = json.loads(ws.receive_text())
        msgs.append(m)
        if m["t"] in stop:
            return msgs


def out_text(msgs, stream="stdout"):
    return "".join(m["data"] for m in msgs if m["t"] == "out" and m["stream"] == stream)


@pytest.fixture
def term(tmp_path, watchdog):
    c, token, svc = make_paired_app(tmp_path, terminal_cfg=tcfg())
    with c.websocket_connect(f"/ws/terminal?token={token}") as ws:
        yield ws, c


def run(ws, action, params=None):
    ws.send_text(json.dumps({"t": "run", "action": action, "params": params}))
    return collect(ws)


# ---------- registry / validation ----------
def test_default_registry_builds_and_config_overrides():
    reg = build_registry(TerminalConfig(actions=[{"name": "uptime", "label": "Mine", "argv": ["uptime", "-p"]}]))
    assert {"uptime", "memory", "disk", "top-cpu", "git-status"} <= set(reg)
    assert reg["uptime"].label == "Mine" and reg["uptime"].argv == ("uptime", "-p")


@pytest.mark.parametrize("bad", [
    {"name": "Bad Name", "argv": ["ls"]},
    {"name": "x", "argv": []},
    {"name": "x", "argv": "ls -l"},
    {"name": "x", "argv": ["ls", "{p}"]},                                   # placeholder without param
    {"name": "x", "argv": ["ls"], "params": {"p": {"pattern": ".+"}}},       # param never used
    {"name": "x", "argv": ["ls", "{p}"], "params": {"p": {}}},               # no choices/pattern
])
def test_parse_action_rejects_invalid(bad):
    with pytest.raises(ActionError):
        parse_action(bad)


def test_param_validation_rules():
    a = parse_action({"name": "svc", "argv": ["systemctl", "--user", "restart", "{unit}"],
                      "params": {"unit": {"pattern": r"[a-z0-9@._-]+"}}})
    assert a.build_argv({"unit": "huginn"}) == ["systemctl", "--user", "restart", "huginn"]
    for bad in [{"unit": "--now"}, {"unit": "a b"}, {"unit": "x\ny"}, {"unit": ""}, {"unit": 5},
                {}, {"unit": "ok", "extra": "1"}, None, "huginn"]:
        with pytest.raises(ActionError):
            a.build_argv(bad)
    assert Param("p", choices=("a",)).validate("a") == "a"


# ---------- websocket ----------
def test_terminal_requires_token(tmp_path):
    c, token, _ = make_paired_app(tmp_path, terminal_cfg=tcfg())
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws/terminal"):
            pass
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws/terminal?token=bad"):
            pass


def test_config_endpoint(tmp_path):
    c, token, _ = make_paired_app(tmp_path, terminal_cfg=tcfg())
    r = c.get("/api/terminal/config").json()
    names = {a["name"] for a in r["actions"]}
    assert {"hello", "pick", "uptime"} <= names and r["raw_enabled"] is False
    pick = next(a for a in r["actions"] if a["name"] == "pick")
    assert pick["params"][0]["choices"] == ["alpha", "beta"]
    c.headers.pop("Authorization")
    assert c.get("/api/terminal/config").status_code == 401


def test_stdout_exit_code_and_cwd(term):
    ws, _ = term
    msgs = run(ws, "hello")
    assert msgs[0]["t"] == "start" and msgs[0]["cwd"] == os.getcwd() and msgs[0]["action"] == "hello"
    assert out_text(msgs).strip() == "hello"
    assert msgs[-1] == {"t": "exit", "code": 0, "signal": None, "reason": "ok"}


def test_stderr_and_nonzero_exit(term):
    ws, _ = term
    msgs = run(ws, "fail")
    assert out_text(msgs, "stderr").strip() == "boom"
    assert msgs[-1]["code"] == 3 and msgs[-1]["reason"] == "ok"


def test_unknown_action_and_bad_params_are_rejected(term):
    ws, _ = term
    assert run(ws, "rm-rf")[-1]["t"] == "error"
    assert run(ws, "pick", {"which": "gamma"})[-1]["t"] == "error"
    assert run(ws, "echo-arg", {"word": "-rf"})[-1]["t"] == "error"
    assert run(ws, "echo-arg")[-1]["t"] == "error"


def test_no_shell_interpretation_of_parameters(term, tmp_path):
    ws, _ = term
    marker = tmp_path / "pwned"
    evil = f"$(touch {marker}); `touch {marker}` | tee {marker} && echo hi"
    msgs = run(ws, "echo-arg", {"word": evil})
    assert out_text(msgs).strip() == evil           # printed literally
    assert not marker.exists()


def test_choices_param_works(term):
    ws, _ = term
    assert out_text(run(ws, "pick", {"which": "beta"})).strip() == "beta"


def test_timeout_kills_process(term):
    ws, _ = term
    t0 = time.time()
    msgs = run(ws, "slow")
    assert msgs[-1]["reason"] == "timeout" and time.time() - t0 < 10


def test_cancel_sends_sigint(term):
    ws, _ = term
    ws.send_text(json.dumps({"t": "run", "action": "slow-long"}))
    seen = []
    while not any(m["t"] == "out" and "go" in m["data"] for m in seen):
        seen.append(json.loads(ws.receive_text()))
    ws.send_text(json.dumps({"t": "cancel"}))
    final = collect(ws)[-1]
    assert final["reason"] == "cancelled" and final["code"] != 0
    assert run(ws, "hello")[-1]["code"] == 0          # session is usable again


def test_busy_rejects_second_command(term):
    ws, _ = term
    ws.send_text(json.dumps({"t": "run", "action": "slow-long"}))
    while json.loads(ws.receive_text()).get("t") != "start":
        pass
    ws.send_text(json.dumps({"t": "run", "action": "hello"}))
    m = json.loads(ws.receive_text())
    while m["t"] == "out":
        m = json.loads(ws.receive_text())
    assert m == {"t": "error", "message": "a command is already running"}
    ws.send_text(json.dumps({"t": "cancel"}))
    assert collect(ws)[-1]["reason"] == "cancelled"


def test_output_limit(tmp_path, watchdog):
    c, token, _ = make_paired_app(tmp_path, terminal_cfg=tcfg(max_output_bytes=20_000))
    with c.websocket_connect(f"/ws/terminal?token={token}") as ws:
        msgs = run(ws, "flood")
        assert msgs[-1]["reason"] == "output_limit"
        assert len(out_text(msgs)) <= 20_000


def test_disconnect_kills_running_job(tmp_path, watchdog):
    c, token, _ = make_paired_app(tmp_path, terminal_cfg=tcfg())
    with c.websocket_connect(f"/ws/terminal?token={token}") as ws:
        ws.send_text(json.dumps({"t": "run", "action": "slow-long"}))
        pid = None
        while pid is None:
            m = json.loads(ws.receive_text())
            pid = m.get("pid")
    time.sleep(1.5)
    assert _is_dead(pid)


def _is_dead(pid: int) -> bool:
    """Gone, or a zombie (killed but not yet reaped: the TestClient closes its loop early)."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        return True


# ---------- raw mode ----------
def test_raw_mode_disabled_by_default(term):
    ws, _ = term
    ws.send_text(json.dumps({"t": "raw_start"}))
    m = json.loads(ws.receive_text())
    assert m["t"] == "error" and "disabled" in m["message"]
    ws.send_text(json.dumps({"t": "raw_input", "data": "touch /tmp/should-not-exist\n"}))   # ignored
    assert run(ws, "hello")[-1]["code"] == 0


def test_raw_mode_pty_roundtrip_when_enabled(tmp_path, watchdog):
    c, token, _ = make_paired_app(tmp_path, terminal_cfg=tcfg(raw_enabled=True, raw_shell="/bin/sh"))
    with c.websocket_connect(f"/ws/terminal?token={token}") as ws:
        ws.send_text(json.dumps({"t": "raw_start", "cols": 100, "rows": 30}))
        assert json.loads(ws.receive_text())["t"] == "raw_started"
        ws.send_text(json.dumps({"t": "raw_input", "data": "echo $((6*7))\n"}))
        buf = ""
        while "42" not in buf.replace("$((6*7))", ""):
            m = json.loads(ws.receive_text())
            assert m["t"] == "raw_out"
            buf += m["data"]
        ws.send_text(json.dumps({"t": "run", "action": "hello"}))                 # busy while raw is open
        while True:
            m = json.loads(ws.receive_text())
            if m["t"] == "error":
                break
        ws.send_text(json.dumps({"t": "raw_input", "data": "exit\n"}))
        while True:
            m = json.loads(ws.receive_text())
            if m["t"] == "raw_exit":
                assert m["code"] == 0
                break


def _read_until(ws, needle, limit=200):
    buf = ""
    for _ in range(limit):
        m = json.loads(ws.receive_text())
        if m["t"] == "raw_out":
            buf += m["data"]
            if needle in buf:
                return buf
    raise AssertionError(f"{needle!r} not seen in {buf!r}")


def test_raw_mode_window_size_follows_resize(tmp_path, watchdog):
    c, token, _ = make_paired_app(tmp_path, terminal_cfg=tcfg(raw_enabled=True, raw_shell="/bin/sh"))
    with c.websocket_connect(f"/ws/terminal?token={token}") as ws:
        ws.send_text(json.dumps({"t": "raw_start", "cols": 100, "rows": 30}))
        assert json.loads(ws.receive_text())["t"] == "raw_started"
        ws.send_text(json.dumps({"t": "raw_input", "data": "stty size\n"}))
        _read_until(ws, "30 100")
        ws.send_text(json.dumps({"t": "raw_resize", "cols": 120, "rows": 40}))
        ws.send_text(json.dumps({"t": "raw_input", "data": "stty size\n"}))
        _read_until(ws, "40 120")
        ws.send_text(json.dumps({"t": "raw_input", "data": "echo $TERM\n"}))
        _read_until(ws, "xterm-256color")
        ws.send_text(json.dumps({"t": "raw_input", "data": "exit\n"}))


def test_raw_mode_ctrl_c_reaches_the_foreground_program(tmp_path, watchdog):
    c, token, _ = make_paired_app(tmp_path, terminal_cfg=tcfg(raw_enabled=True, raw_shell="/bin/sh"))
    with c.websocket_connect(f"/ws/terminal?token={token}") as ws:
        ws.send_text(json.dumps({"t": "raw_start"}))
        assert json.loads(ws.receive_text())["t"] == "raw_started"
        ws.send_text(json.dumps({"t": "raw_input", "data": "sleep 60\n"}))
        time.sleep(0.3)
        ws.send_text(json.dumps({"t": "raw_input", "data": "\x03"}))       # what the Ctrl button + "c" sends
        ws.send_text(json.dumps({"t": "raw_input", "data": "echo alive-$((1+1))\n"}))
        _read_until(ws, "alive-2")                                           # the shell got its prompt back
        ws.send_text(json.dumps({"t": "raw_input", "data": "exit\n"}))
