"""Path sandboxing. All file access goes through Sandbox.resolve()."""
from __future__ import annotations

from pathlib import Path

MAX_NAME_BYTES = 255


class SandboxError(Exception):
    status_code = 400


class NotFound(SandboxError):
    status_code = 404


class Forbidden(SandboxError):
    status_code = 403


def validate_name(name: object) -> str:
    """A single path component: no separators, NUL, '.' or '..'."""
    if not isinstance(name, str) or not name or name in (".", ".."):
        raise SandboxError("invalid name")
    if "/" in name or "\x00" in name or len(name.encode()) > MAX_NAME_BYTES:
        raise SandboxError("invalid name")
    return name


class Sandbox:
    """Maps virtual paths ('Root/sub/file') onto an allowlist of real roots."""

    def __init__(self, roots: dict[str, Path]):
        if not roots:
            raise ValueError("at least one root is required")
        self.roots: dict[str, Path] = {}
        for name, p in roots.items():
            validate_name(name)
            self.roots[name] = Path(p).expanduser().resolve()

    def parse(self, vpath: object) -> tuple[str, list[str]]:
        if not isinstance(vpath, str) or "\x00" in vpath:
            raise SandboxError("invalid path")
        parts = [p for p in vpath.split("/") if p not in ("", ".")]
        if not parts:
            raise SandboxError("path required")
        if ".." in parts:
            raise Forbidden("parent references are not allowed")
        return parts[0], parts[1:]

    def normalize(self, vpath: str) -> str:
        root, rest = self.parse(vpath)
        return "/".join([root, *rest])

    def contains(self, root_name: str, resolved: Path) -> bool:
        root = self.roots[root_name]
        return resolved == root or root in resolved.parents

    def resolve(self, vpath: str, *, must_exist: bool = True) -> Path:
        root_name, rest = self.parse(vpath)
        root = self.roots.get(root_name)
        if root is None:
            raise NotFound("unknown root")
        resolved = root.joinpath(*rest).resolve()  # follows symlinks
        if not self.contains(root_name, resolved):
            raise Forbidden("path escapes root")
        if must_exist and not resolved.exists():
            raise NotFound("no such file or directory")
        return resolved

    def is_root(self, resolved: Path) -> bool:
        return resolved in self.roots.values()
