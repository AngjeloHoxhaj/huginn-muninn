"""Resumable, streaming uploads with SHA-256 verification.

Flow:  POST /api/uploads -> PATCH /api/uploads/{id}?offset=N (repeat) -> POST .../finish
The partial file lives next to its destination (same filesystem, atomic publish).
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.requests import ClientDisconnect

from .auth import Device
from .sandbox import NotFound, SandboxError, validate_name
from .services import Services, get_services, require_device

router = APIRouter(prefix="/api/uploads")
UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class CreateUpload(BaseModel):
    path: str
    name: str
    size: int = Field(ge=0)


class FinishUpload(BaseModel):
    sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")


def _meta_file(svc: Services, upload_id: str) -> Path:
    if not UPLOAD_ID_RE.match(upload_id):
        raise NotFound("unknown upload")
    return svc.upload_dir / f"{upload_id}.json"


def _load_meta(svc: Services, upload_id: str) -> dict:
    f = _meta_file(svc, upload_id)
    try:
        return json.loads(f.read_text())
    except FileNotFoundError:
        raise NotFound("unknown upload")


def _part_path(svc: Services, meta: dict) -> Path:
    dest = svc.sandbox.resolve(meta["path"])  # re-validated on every request
    if not dest.is_dir():
        raise SandboxError("destination is not a directory")
    return dest / f".huginn-{meta['id']}.part"


def _forget(svc: Services, meta: dict, remove_part: bool = True) -> None:
    if remove_part:
        try:
            _part_path(svc, meta).unlink(missing_ok=True)
        except SandboxError:
            pass
    _meta_file(svc, meta["id"]).unlink(missing_ok=True)
    svc.upload_locks.pop(meta["id"], None)


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _publish(part: Path, dest: Path, name: str) -> Path:
    """Move part -> dest/name without overwriting; adds ' (n)' on collision."""
    stem, suffix = os.path.splitext(name)
    n = 0
    while True:
        candidate = dest / (name if n == 0 else f"{stem} ({n}){suffix}")
        try:
            os.link(part, candidate)  # atomic, fails if candidate exists
            part.unlink()
            return candidate
        except FileExistsError:
            n += 1
        except OSError as e:  # filesystems without hardlinks (FAT/exFAT)
            if e.errno not in (errno.EPERM, errno.ENOTSUP, errno.EXDEV, errno.EOPNOTSUPP):
                raise
            if candidate.exists():
                n += 1
                continue
            os.rename(part, candidate)
            return candidate


@router.post("")
def create_upload(body: CreateUpload, dev: Device = Depends(require_device),
                  svc: Services = Depends(get_services)):
    dest = svc.sandbox.resolve(body.path)
    if not dest.is_dir():
        raise SandboxError("destination is not a directory")
    name = validate_name(body.name)
    vpath = svc.sandbox.normalize(body.path)
    if body.size > svc.config.max_upload_bytes:
        raise HTTPException(413, "file too large")

    # Resume: same device + destination + name + size
    for mf in svc.upload_dir.glob("*.json"):
        try:
            m = json.loads(mf.read_text())
        except (OSError, ValueError):
            continue
        if (m.get("device_id"), m.get("path"), m.get("name"), m.get("size")) == (dev.id, vpath, name, body.size):
            try:
                part = _part_path(svc, m)
                return {"id": m["id"], "offset": part.stat().st_size, "resumed": True}
            except (OSError, SandboxError):
                continue

    if shutil.disk_usage(dest).free < body.size:
        raise HTTPException(507, "not enough free space on the PC")
    meta = {"id": uuid.uuid4().hex, "device_id": dev.id, "path": vpath, "name": name,
            "size": body.size, "created": time.time()}
    _part_path(svc, meta).touch()
    _meta_file(svc, meta["id"]).write_text(json.dumps(meta))
    return {"id": meta["id"], "offset": 0, "resumed": False}


@router.get("/{upload_id}", dependencies=[Depends(require_device)])
def upload_status(upload_id: str, svc: Services = Depends(get_services)):
    meta = _load_meta(svc, upload_id)
    part = _part_path(svc, meta)
    try:
        offset = part.stat().st_size
    except FileNotFoundError:
        raise NotFound("partial file is gone")
    return {"id": upload_id, "offset": offset, "size": meta["size"], "name": meta["name"]}


@router.patch("/{upload_id}", dependencies=[Depends(require_device)])
async def upload_chunk(upload_id: str, request: Request, offset: int = Query(ge=0),
                       svc: Services = Depends(get_services)):
    meta = _load_meta(svc, upload_id)
    part = _part_path(svc, meta)
    async with svc.upload_lock(upload_id):
        try:
            current = part.stat().st_size
        except FileNotFoundError:
            raise NotFound("partial file is gone")
        if offset != current:
            return JSONResponse({"detail": "offset mismatch", "offset": current}, status_code=409)
        written = 0
        try:
            with part.open("ab") as f:
                async for chunk in request.stream():
                    if current + written + len(chunk) > meta["size"]:
                        f.close()
                        os.truncate(part, current)
                        return JSONResponse({"detail": "chunk exceeds declared size", "offset": current},
                                            status_code=413)
                    await run_in_threadpool(f.write, chunk)
                    written += len(chunk)
        except ClientDisconnect:
            return JSONResponse({"detail": "client disconnected"}, status_code=400)
    return {"offset": current + written}


@router.post("/{upload_id}/finish")
async def finish_upload(upload_id: str, body: FinishUpload, dev: Device = Depends(require_device),
                        svc: Services = Depends(get_services)):
    meta = _load_meta(svc, upload_id)
    part = _part_path(svc, meta)
    async with svc.upload_lock(upload_id):
        size = part.stat().st_size
        if size != meta["size"]:
            return JSONResponse({"detail": "upload incomplete", "offset": size}, status_code=409)
        digest = await run_in_threadpool(_sha256_file, part)
        if digest != body.sha256.lower():
            _forget(svc, meta)
            raise HTTPException(422, "checksum mismatch; partial upload discarded")
        final = await run_in_threadpool(_publish, part, part.parent, meta["name"])
    _forget(svc, meta, remove_part=False)
    vparent = meta["path"]
    return {"path": f"{vparent}/{final.name}", "size": size, "sha256": digest}


@router.delete("/{upload_id}", dependencies=[Depends(require_device)])
def cancel_upload(upload_id: str, svc: Services = Depends(get_services)):
    _forget(svc, _load_meta(svc, upload_id))
    return {"cancelled": upload_id}
