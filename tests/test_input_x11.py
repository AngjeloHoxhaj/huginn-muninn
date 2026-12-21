"""Real X11 test against a throw-away Xvfb server (skipped when Xvfb is missing)."""
import shutil
import subprocess
import time

import pytest

from huginn.config import InputConfig
from huginn.input_backends import X11XTestBackend, probe
from huginn.input_ws import InputSession

pytestmark = pytest.mark.skipif(shutil.which("Xvfb") is None, reason="Xvfb not installed")

DISPLAY = ":97"


@pytest.fixture(scope="module")
def xvfb():
    p = subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    yield DISPLAY
    p.terminate()
    p.wait(timeout=5)


def test_probe_picks_x11(xvfb):
    be, caps = probe(InputConfig(backend="auto", display=xvfb), {"XDG_SESSION_TYPE": "x11"})
    assert isinstance(be, X11XTestBackend) and caps.available and caps.backend == "x11"
    be.close()


def test_relative_move_and_buttons_on_a_real_display(xvfb):
    be = X11XTestBackend(xvfb)
    be.move_rel(-5000, -5000)       # slam into the top-left corner
    be.flush()
    time.sleep(0.1)
    assert be.pointer_position() == (0, 0)
    s = InputSession(be, InputConfig(backend="x11", acceleration=0.0, sensitivity=1.0))
    s.feed({"t": "m", "dx": 100, "dy": 40})
    s.feed({"t": "b", "b": "left", "a": "down"})
    s.feed({"t": "m", "dx": 20, "dy": 10})
    s.flush()
    time.sleep(0.1)
    assert be.pointer_position() == (120, 50)
    s.feed({"t": "s", "dx": 0, "dy": 80})
    s.release_all()
    s.flush()
    assert s.failure is None
    be.close()
