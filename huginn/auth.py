"""Device pairing, bearer-token storage and signed download links."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L
CODE_LENGTH = 10
MAX_PAIR_FAILURES = 5


def _sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


@dataclass
class Device:
    id: str
    name: str
    created: float
    last_seen: float | None = None

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "created": self.created, "last_seen": self.last_seen}


class DeviceStore:
    """Persists paired devices. Only SHA-256 hashes of tokens touch the disk."""

    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()
        self._records: dict[str, dict] = {}
        if path.exists():
            for rec in json.loads(path.read_text()).get("devices", []):
                self._records[rec["id"]] = rec

    def _save(self) -> None:
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"devices": list(self._records.values())}, indent=2))
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._path)

    @staticmethod
    def _to_device(rec: dict) -> Device:
        return Device(rec["id"], rec["name"], rec["created"], rec.get("last_seen"))

    def add(self, name: str) -> tuple[Device, str]:
        name = (name or "").strip()[:64] or "Unnamed device"
        token = secrets.token_urlsafe(32)
        rec = {"id": secrets.token_hex(4), "name": name, "created": time.time(),
               "last_seen": None, "token_hash": _sha256_hex(token)}
        with self._lock:
            self._records[rec["id"]] = rec
            self._save()
        return self._to_device(rec), token

    def verify(self, token: str | None) -> Device | None:
        if not token:
            return None
        digest = _sha256_hex(token)
        found: dict | None = None
        with self._lock:
            for rec in self._records.values():  # no early exit: constant-ish time
                if hmac.compare_digest(rec["token_hash"], digest):
                    found = rec
            if found:
                found["last_seen"] = time.time()  # in memory only
                return self._to_device(found)
        return None

    def list(self) -> list[Device]:
        with self._lock:
            return [self._to_device(r) for r in self._records.values()]

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            if device_id not in self._records:
                return False
            del self._records[device_id]
            self._save()
            return True


class PairingManager:
    """Short-lived, single-use pairing codes with a failure lockout."""

    def __init__(self, ttl_seconds: int = 300, clock: Callable[[], float] = time.monotonic):
        self._ttl = ttl_seconds
        self._clock = clock
        self._codes: dict[str, float] = {}
        self._failures = 0
        self._lock = threading.Lock()

    def _purge(self) -> None:
        now = self._clock()
        for c in [c for c, exp in self._codes.items() if exp <= now]:
            del self._codes[c]

    def new_code(self) -> str:
        with self._lock:
            self._purge()
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            self._codes[code] = self._clock() + self._ttl
            self._failures = 0
            return code

    @staticmethod
    def _normalize(code: str) -> str:
        return "".join(ch for ch in (code or "").upper() if ch.isalnum())

    def redeem(self, code: str) -> bool:
        code = self._normalize(code)
        with self._lock:
            self._purge()
            match = None
            for c in self._codes:
                if hmac.compare_digest(c, code):
                    match = c
            if match is not None:
                del self._codes[match]
                return True
            self._failures += 1
            if self._failures >= MAX_PAIR_FAILURES:
                self._codes.clear()  # lockout: every outstanding code dies
            return False

    @property
    def ttl(self) -> int:
        return self._ttl


def load_or_create_secret(path: Path) -> bytes:
    if path.exists():
        return path.read_bytes()
    key = secrets.token_bytes(32)
    path.write_bytes(key)
    os.chmod(path, 0o600)
    return key


def sign_download(secret: bytes, vpath: str, expires: int) -> str:
    return hmac.new(secret, f"{vpath}\n{expires}".encode(), hashlib.sha256).hexdigest()


def verify_download(secret: bytes, vpath: str, expires: int, sig: str, now: float | None = None) -> bool:
    if (now if now is not None else time.time()) > expires:
        return False
    return hmac.compare_digest(sign_download(secret, vpath, expires), sig or "")
