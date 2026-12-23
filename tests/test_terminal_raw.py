"""The interactive (PTY) terminal that the Muninn Terminal tab uses."""
import json
import os
import re
import time

import pytest

from conftest import make_paired_app
from huginn.config import TerminalConfig
from huginn.terminal import login_shell


def _open(tmp_path, **kw):
    c, token, _ = make_paired_app(tmp_path, terminal_cfg=TerminalConfig(raw_enabled=True, raw_shell="/bin/sh", **kw))
    return c.websocket_connect(f"/ws/terminal?token={token}")


def _read_until(ws, needle, limit=200):
    buf = ""
    for _ in range(limit):
        m = json.loads(ws.receive_text())
        if m["t"] == "raw_out":
            buf += m["data"]
            if re.search(needle, buf):
                return buf
    raise AssertionError(f"never saw {needle!r}; got {buf!r}")


def test_shell_environment_is_terminal_friendly(tmp_path, watchdog):
    with _open(tmp_path) as ws:
        ws.send_text(json.dumps({"t": "raw_start", "cols": 90, "rows": 30}))
        assert json.loads(ws.receive_text())["t"] == "raw_started"
        ws.send_text(json.dumps({"t": "raw_input", "data": "echo T=$TERM C=$COLORTERM L=$LANG\n"}))
        out = _read_until(ws, r"T=xterm-256color C=truecolor L=\S+")
        assert "T=xterm-256color" in out


def test_window_size_reaches_the_pty_and_follows_resize(tmp_path, watchdog):
    with _open(tmp_path) as ws:
        ws.send_text(json.dumps({"t": "raw_start", "cols": 90, "rows": 30}))
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "raw_input", "data": "stty size\n"}))
        _read_until(ws, r"\b30 90\r\n")
        ws.send_text(json.dumps({"t": "raw_resize", "cols": 120, "rows": 40}))
        ws.send_text(json.dumps({"t": "raw_input", "data": "stty size\n"}))
        _read_until(ws, r"\b40 120\r\n")


def test_ctrl_c_and_utf8_roundtrip(tmp_path, watchdog):
    with _open(tmp_path) as ws:
        ws.send_text(json.dumps({"t": "raw_start"}))
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"t": "raw_input", "data": "echo ready; sleep 30\n"}))
        _read_until(ws, r"\bready\r\n")                                                    # sleep is about to run
        time.sleep(0.3)
        ws.send_text(json.dumps({"t": "raw_input", "data": "\x03"}))                      # what the Ctrl key sends
        ws.send_text(json.dumps({"t": "raw_input", "data": "echo καλημέρα-ok\n"}))
        _read_until(ws, r"(?<!echo )καλημέρα-ok")                                      # the output, not the typed command


def test_shell_exit_is_reported_and_a_new_shell_can_start(tmp_path, watchdog):
    with _open(tmp_path) as ws:
        for _ in range(2):
            ws.send_text(json.dumps({"t": "raw_start"}))
            assert json.loads(ws.receive_text())["t"] == "raw_started"
            ws.send_text(json.dumps({"t": "raw_input", "data": "exit 3\n"}))
            while True:
                m = json.loads(ws.receive_text())
                if m["t"] == "raw_exit":
                    assert m["code"] == 3
                    break


def test_login_shell_fallback_exists():
    sh = login_shell()
    assert sh is None or os.path.isabs(sh)
