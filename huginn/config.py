"""Configuration loading for Huginn."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger("huginn.config")

REPO_ROOT = Path(__file__).resolve().parent.parent


def _xdg(env: str, fallback: str) -> Path:
    return Path(os.environ.get(env) or Path.home() / fallback)


def default_config_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "huginn" / "config.yaml"


@dataclass
class InputConfig:
    enabled: bool = True
    backend: str = "auto"          # auto | x11 | mock
    display: str | None = None     # falls back to $DISPLAY, then ":0"
    max_rate_hz: int = 120
    sensitivity: float = 1.0
    acceleration: float = 0.6
    scroll_step_px: int = 40


@dataclass
class UiConfig:
    enabled: bool = True           # desktop dashboard at http(s)://127.0.0.1:<port>/ui/ (local access only)


@dataclass
class MediaConfig:
    enabled: bool = True
    backend: str = "auto"                  # auto | mpris | mock
    default_player: str | None = None      # substring of the player's name, e.g. "spotify"
    preferred_players: list[str] = field(default_factory=list)   # tie-break order, same matching
    poll_interval: float = 1.0             # seconds between state checks pushed to the phone


@dataclass
class TerminalConfig:
    actions: list[dict[str, Any]] = field(default_factory=list)  # merged over built-ins
    raw_enabled: bool = False
    raw_shell: str | None = None
    default_timeout: int = 30
    max_output_bytes: int = 512 * 1024


DEFAULT_CORS = ["https://localhost", "http://localhost", "capacitor://localhost"]   # origins of the Muninn Android app


@dataclass
class Config:
    host: str = "0.0.0.0"
    port: int = 8000
    tls_cert: Path | None = None
    tls_key: Path | None = None
    roots: dict[str, Path] = field(default_factory=dict)
    state_dir: Path = field(default_factory=lambda: _xdg("XDG_DATA_HOME", ".local/share") / "huginn")
    muninn_dir: Path = REPO_ROOT / "muninn"
    max_upload_bytes: int = 64 * 1024**3
    pairing_ttl_seconds: int = 300
    cors_origins: list[str] = field(default_factory=lambda: list(DEFAULT_CORS))
    input: InputConfig = field(default_factory=InputConfig)
    terminal: TerminalConfig = field(default_factory=TerminalConfig)
    media: MediaConfig = field(default_factory=MediaConfig)
    ui: UiConfig = field(default_factory=UiConfig)

    @property
    def tls_enabled(self) -> bool:
        return self.tls_cert is not None and self.tls_key is not None


def _default_roots() -> dict[str, Path]:
    home = Path.home()
    return {
        "Downloads": home / "Downloads",
        "Documents": home / "Documents",
        "Inbox": home / "Huginn-Inbox",
    }


def load_config(path: Path | None = None) -> Config:
    path = path or Path(os.environ.get("HUGINN_CONFIG") or default_config_path())
    raw: dict[str, Any] = {}
    if path.exists():
        raw = yaml.safe_load(path.read_text()) or {}
        log.info("loaded config from %s", path)
    else:
        log.info("no config at %s, using defaults", path)

    server = raw.get("server") or {}
    uploads = raw.get("uploads") or {}
    pairing = raw.get("pairing") or {}
    inp = raw.get("input") or {}
    term = raw.get("terminal") or {}
    media = raw.get("media") or {}
    roots_raw = raw.get("roots") or _default_roots()

    roots: dict[str, Path] = {}
    for name, p in roots_raw.items():
        p = Path(str(p)).expanduser()
        if name == "Inbox" and not p.exists():
            p.mkdir(parents=True, exist_ok=True)
        if not p.is_dir():
            log.warning("root %r (%s) is not a directory, skipping", name, p)
            continue
        roots[str(name)] = p

    cfg = Config(
        host=str(server.get("host", "0.0.0.0")),
        port=int(server.get("port", 8000)),
        cors_origins=[str(o) for o in (server.get("cors_origins") or DEFAULT_CORS)],
        tls_cert=Path(server["tls_cert"]).expanduser() if server.get("tls_cert") else None,
        tls_key=Path(server["tls_key"]).expanduser() if server.get("tls_key") else None,
        roots=roots,
        max_upload_bytes=int(uploads.get("max_bytes", 64 * 1024**3)),
        pairing_ttl_seconds=int(pairing.get("ttl_seconds", 300)),
        input=InputConfig(
            enabled=bool(inp.get("enabled", True)),
            backend=str(inp.get("backend", "auto")),
            display=inp.get("display"),
            max_rate_hz=max(10, min(240, int(inp.get("max_rate_hz", 120)))),
            sensitivity=float(inp.get("sensitivity", 1.0)),
            acceleration=float(inp.get("acceleration", 0.6)),
            scroll_step_px=max(1, int(inp.get("scroll_step_px", 40))),
        ),
        ui=UiConfig(enabled=bool((raw.get("ui") or {}).get("enabled", True))),
        media=MediaConfig(
            enabled=bool(media.get("enabled", True)),
            backend=str(media.get("backend", "auto")),
            default_player=str(media["default_player"]) if media.get("default_player") else None,
            preferred_players=[str(p) for p in (media.get("preferred_players") or [])],
            poll_interval=max(0.05, min(10.0, float(media.get("poll_interval", 1.0)))),
        ),
        terminal=TerminalConfig(
            actions=list(term.get("actions") or []),
            raw_enabled=bool(term.get("raw_enabled", False)),
            raw_shell=term.get("raw_shell"),
            default_timeout=int(term.get("default_timeout", 30)),
            max_output_bytes=int(term.get("max_output_bytes", 512 * 1024)),
        ),
    )
    if raw.get("state_dir"):
        cfg.state_dir = Path(str(raw["state_dir"])).expanduser()
    return cfg
