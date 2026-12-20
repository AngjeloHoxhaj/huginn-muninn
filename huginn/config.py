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
        tls_cert=Path(server["tls_cert"]).expanduser() if server.get("tls_cert") else None,
        tls_key=Path(server["tls_key"]).expanduser() if server.get("tls_key") else None,
        roots=roots,
        max_upload_bytes=int(uploads.get("max_bytes", 64 * 1024**3)),
        pairing_ttl_seconds=int(pairing.get("ttl_seconds", 300)),
    )
    if raw.get("state_dir"):
        cfg.state_dir = Path(str(raw["state_dir"])).expanduser()
    return cfg
