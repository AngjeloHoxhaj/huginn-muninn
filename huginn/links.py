"""Deep links for the Muninn Android app."""
from __future__ import annotations

from urllib.parse import quote


def app_link(base_url: str, code: str) -> str:
    """muninn://pair?s=<server url>&c=<pairing code>  (the app extracts both and pairs)."""
    return f"muninn://pair?s={quote(base_url, safe='')}&c={code}"
