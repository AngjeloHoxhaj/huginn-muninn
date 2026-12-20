"""File browsing, search, download links, rename, delete (to trash)."""
from __future__ import annotations

import mimetypes
import os
import shutil
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .auth import sign_download, verify_download
from .sandbox import Forbidden, SandboxError, validate_name
from .services import Services, bearer_token, get_services, require_device

router = APIRouter(prefix="/api/files")

SEARCH_MAX_RESULTS = 200
SEARCH_MAX_VISITED = 50_000
LINK_TTL_SECONDS = 600


def is_internal(name: str) -> bool:
    return name.startswith(".huginn-")


def _entry(vpath: str, p: Path) -> dict | None:
    try:
        st = p.stat()
    except OSError:
        return None
    is_dir = p.is_dir()
    return {
        "name": p.name,
        "path": vpath,
        "is_dir": is_dir,
        "size": None if is_dir else st.st_size,
        "mtime": st.st_mtime,
        "mime": None if is_dir else (mimetypes.guess_type(p.name)[0] or "application/octet-stream"),
    }


@router.get("", dependencies=[Depends(require_device)])
def list_dir(path: str = "", show_hidden: bool = False, svc: Services = Depends(get_services)):
    if not path.strip("/"):
        return {"path": "", "entries": [
            {"name": n, "path": n, "is_dir": True, "size": None, "mtime": r.stat().st_mtime, "mime": None}
            for n, r in svc.sandbox.roots.items()]}
    real = svc.sandbox.resolve(path)
    if not real.is_dir():
        raise SandboxError("not a directory")
    vpath = svc.sandbox.normalize(path)
    root_name = vpath.split("/", 1)[0]
    entries = []
    try:
        children = list(real.iterdir())
    except PermissionError:
        raise Forbidden("permission denied")
    for child in children:
        if is_internal(child.name) or (not show_hidden and child.name.startswith(".")):
            continue
        try:
            if not svc.sandbox.contains(root_name, child.resolve()):
                continue  # symlink pointing outside the root: hide it
        except OSError:
            continue
        e = _entry(f"{vpath}/{child.name}", child)
        if e:
            entries.append(e)
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return {"path": vpath, "entries": entries}


@router.get("/search", dependencies=[Depends(require_device)])
def search(path: str, q: str = Query(min_length=1, max_length=100), svc: Services = Depends(get_services)):
    base = svc.sandbox.resolve(path)
    vbase = svc.sandbox.normalize(path)
    if not base.is_dir():
        raise SandboxError("not a directory")
    needle = q.lower()
    results, visited, truncated = [], 0, False
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in dirnames + filenames:
            visited += 1
            if visited > SEARCH_MAX_VISITED:
                truncated = True
                break
            if needle in name.lower() and not name.startswith("."):
                full = Path(dirpath) / name
                rel = full.relative_to(base).as_posix()
                e = _entry(f"{vbase}/{rel}", full)
                if e:
                    results.append(e)
                    if len(results) >= SEARCH_MAX_RESULTS:
                        truncated = True
                        break
        if truncated:
            break
    return {"path": vbase, "query": q, "entries": results, "truncated": truncated}


class LinkRequest(BaseModel):
    path: str


@router.post("/link", dependencies=[Depends(require_device)])
def make_link(body: LinkRequest, svc: Services = Depends(get_services)):
    real = svc.sandbox.resolve(body.path)
    if not real.is_file():
        raise SandboxError("not a file")
    vpath = svc.sandbox.normalize(body.path)
    exp = int(time.time()) + LINK_TTL_SECONDS
    sig = sign_download(svc.secret, vpath, exp)
    from urllib.parse import quote
    return {"url": f"/api/files/download?path={quote(vpath)}&exp={exp}&sig={sig}", "expires": exp}


@router.get("/download")
def download(request: Request, path: str, exp: int | None = None, sig: str | None = None,
             svc: Services = Depends(get_services)):
    vpath = svc.sandbox.normalize(path)
    signed_ok = exp is not None and sig is not None and verify_download(svc.secret, vpath, exp, sig)
    if not signed_ok and svc.devices.verify(bearer_token(request)) is None:
        raise HTTPException(401, "unauthorized", headers={"WWW-Authenticate": "Bearer"})
    real = svc.sandbox.resolve(path)
    if not real.is_file():
        raise SandboxError("not a file")
    return FileResponse(real, filename=real.name,
                        media_type=mimetypes.guess_type(real.name)[0] or "application/octet-stream")


class RenameRequest(BaseModel):
    path: str
    new_name: str


@router.post("/rename", dependencies=[Depends(require_device)])
def rename(body: RenameRequest, svc: Services = Depends(get_services)):
    src = svc.sandbox.resolve(body.path)
    if svc.sandbox.is_root(src):
        raise Forbidden("cannot rename a root")
    new_name = validate_name(body.new_name)
    # resolve parent via the virtual path so the new location is re-checked
    vparent = svc.sandbox.normalize(body.path).rsplit("/", 1)[0]
    dst = svc.sandbox.resolve(f"{vparent}/{new_name}", must_exist=False)
    if dst.exists():
        raise HTTPException(409, "a file with that name already exists")
    src.rename(dst)
    return {"path": f"{vparent}/{new_name}"}


class MkdirRequest(BaseModel):
    path: str
    name: str


@router.post("/mkdir", dependencies=[Depends(require_device)])
def mkdir(body: MkdirRequest, svc: Services = Depends(get_services)):
    parent = svc.sandbox.resolve(body.path)
    if not parent.is_dir():
        raise SandboxError("not a directory")
    name = validate_name(body.name)
    vparent = svc.sandbox.normalize(body.path)
    target = svc.sandbox.resolve(f"{vparent}/{name}", must_exist=False)
    if target.exists():
        raise HTTPException(409, "already exists")
    target.mkdir()
    return {"path": f"{vparent}/{name}"}


@router.delete("", dependencies=[Depends(require_device)])
def delete(path: str, svc: Services = Depends(get_services)):
    """Moves to Huginn's trash (no permanent delete over the API)."""
    real = svc.sandbox.resolve(path)
    if svc.sandbox.is_root(real):
        raise Forbidden("cannot delete a root")
    svc.trash_dir.mkdir(parents=True, exist_ok=True)
    dest = svc.trash_dir / f"{int(time.time())}-{uuid.uuid4().hex[:6]}-{real.name}"
    shutil.move(str(real), str(dest))
    return {"trashed": svc.sandbox.normalize(path)}
