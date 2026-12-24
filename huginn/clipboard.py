"""Phone -> PC clipboard. Text only, sent explicitly by the user (no background sync)."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .services import Services, get_services, require_device

log = logging.getLogger("huginn.clipboard")
router = APIRouter(prefix="/api/clipboard")
MAX_CHARS = 1_000_000
TOOLS = (["xclip", "-selection", "clipboard", "-i"], ["xsel", "--clipboard", "--input"])


class ClipboardIn(BaseModel):
    text: str


@router.post("", dependencies=[Depends(require_device)])
def set_clipboard(body: ClipboardIn, svc: Services = Depends(get_services)):
    if not body.text:
        raise HTTPException(400, "nothing to send")
    if len(body.text) > MAX_CHARS:
        raise HTTPException(413, "clipboard text too large")
    argv = next((a for a in TOOLS if shutil.which(a[0])), None)
    if argv is None:
        raise HTTPException(501, "No clipboard tool on the PC. Run: sudo apt install xclip")
    env = {**os.environ, "DISPLAY": svc.config.input.display or os.environ.get("DISPLAY") or ":0"}
    try:
        subprocess.run(argv, input=body.text.encode(), env=env, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=5, check=True)
    except (subprocess.SubprocessError, OSError):
        raise HTTPException(502, "Could not reach the PC's display. Is Huginn running in your desktop session?")
    log.info("clipboard set from phone (%d chars)", len(body.text))  # never log the content
    return {"ok": True, "chars": len(body.text)}
