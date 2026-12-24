"""Media-control port and adapters (MPRIS2 over D-Bus, in-memory mock).

The rest of Huginn only knows the `MediaBackend` protocol. A new source (say a native
Spotify Web API adapter) means implementing it and teaching `probe_media()` about it.

Up Next / queue (Phase 3b): every `NowPlaying` carries `queue` + `queue_supported`.
MPRIS cannot reveal a browser's or Spotify's queue, so those players report
`queue_supported=False` (an honest empty state in the UI). A `QueueProvider` can fill the gap
from outside the backend, see `MediaService.queue_provider` in media_ws.py:
  * local audio:      LocalPlaylistProvider reads an .m3u / JSON file and returns the entries after the
                      current track (match on title/file name), no player coupling needed;
  * YouTube:          a provider serving a cached snapshot of Liked / Watch Later produced by
                      `yt-dlp --flat-playlist -J <url>` (cookies or OAuth stay inside that provider);
  * Spotify:          a provider calling GET /v1/me/player/queue with an OAuth token.
Providers only return `list[QueueItem]`; nothing in Phase 3a depends on them.
"""
from __future__ import annotations

import logging
import math
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from .config import MediaConfig

log = logging.getLogger("huginn.media")

ACTIONS = ("play", "pause", "play_pause", "next", "prev", "seek", "volume")
MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_PATH = "/org/mpris/MediaPlayer2"
ROOT_IF = "org.mpris.MediaPlayer2"
PLAYER_IF = "org.mpris.MediaPlayer2.Player"
PROPS_IF = "org.freedesktop.DBus.Properties"
BUS_HINT = ("systemctl --user import-environment DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR "
            "&& systemctl --user restart huginn")


class MediaError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass
class QueueItem:
    title: str
    artist: str | None = None
    id: str | None = None
    duration: float | None = None
    art_url: str | None = None


@dataclass
class PlayerInfo:
    id: str
    name: str
    status: str            # playing | paused | stopped


@dataclass
class NowPlaying:
    player_id: str
    player_name: str
    status: str
    title: str = ""
    artist: str = ""
    album: str = ""
    art_url: str | None = None
    position: float = 0.0          # seconds
    duration: float | None = None  # seconds
    volume: float | None = None    # 0..1, None if the player has no volume control
    can_next: bool = False
    can_prev: bool = False
    can_seek: bool = False
    queue: list[QueueItem] = field(default_factory=list)
    queue_supported: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MediaCapability:
    available: bool
    backend: str
    reason: str | None = None
    hint: str | None = None

    def public(self) -> dict:
        return asdict(self)


class MediaBackend(Protocol):
    name: str

    async def snapshot(self) -> tuple[list[PlayerInfo], NowPlaying | None]:
        """One scan: every player plus the state of the one being controlled."""
    async def select(self, player_id: str | None) -> None:
        """Pin a player, or None for automatic (most recently playing)."""
    async def act(self, action: str, value: float | None = None) -> None: ...
    async def close(self) -> None: ...

    @property
    def pinned(self) -> str | None: ...


class PlayerSelector:
    """Which player is controlled: pinned > newly started > still playing > last playing > preferred."""

    def __init__(self, preferred: list[str] | tuple[str, ...] = (), default: str | None = None):
        self.preferred = [p.lower() for p in preferred]
        self.default = default.lower() if default else None
        self.pinned: str | None = None
        self.last_playing: str | None = None
        self._was_playing: set[str] = set()

    def _rank(self, players: list[PlayerInfo]) -> list[PlayerInfo]:
        def key(p: PlayerInfo) -> tuple[int, int]:
            hay = f"{p.id} {p.name}".lower()
            for i, pref in enumerate(self.preferred):
                if pref in hay:
                    return (0, i)
            return (1, 0) if self.default and self.default in hay else (2, 0)
        return sorted(players, key=key)           # stable: ties keep discovery order

    def choose(self, players: list[PlayerInfo]) -> PlayerInfo | None:
        if not players:
            self._was_playing = set()
            return None
        by_id = {p.id: p for p in players}
        playing = [p for p in players if p.status == "playing"]
        started = [p for p in playing if p.id not in self._was_playing]
        self._was_playing = {p.id for p in playing}
        if self.pinned in by_id:
            return by_id[self.pinned]
        if started:
            self.last_playing = self._rank(started)[0].id
        elif playing and self.last_playing not in {p.id for p in playing}:
            self.last_playing = self._rank(playing)[0].id
        if playing or self.last_playing in by_id:
            return by_id.get(self.last_playing) or self._rank(playing)[0]
        return self._rank(players)[0]


def _clean_value(action: str, value: Any) -> float | None:
    if action not in ("seek", "volume"):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise MediaError("bad_value", f"{action} needs a numeric value")
    return float(value)


# ------------------------------------------------------------------ mock
@dataclass
class _MockTrack:
    title: str
    artist: str
    album: str = ""
    duration: float = 200.0
    art_url: str | None = None


class _MockPlayer:
    def __init__(self, pid: str, name: str, tracks: list[_MockTrack], status: str, clock: Callable[[], float]):
        self.id, self.name, self.tracks, self.status = pid, name, tracks, status
        self.idx, self.volume, self._pos, self._t0, self._clock = 0, 0.8, 0.0, clock(), clock

    @property
    def track(self) -> _MockTrack:
        return self.tracks[self.idx]

    @property
    def position(self) -> float:
        pos = self._pos + (self._clock() - self._t0 if self.status == "playing" else 0.0)
        return min(pos, self.track.duration)

    def set_position(self, pos: float) -> None:
        self._pos, self._t0 = max(0.0, min(pos, self.track.duration)), self._clock()

    def set_status(self, status: str) -> None:
        self.set_position(self.position)
        self.status = status


class MockMediaBackend:
    """Fake players for dry runs and tests. Time comes from an injectable clock."""

    name = "mock"

    def __init__(self, selector: PlayerSelector | None = None, clock: Callable[[], float] = time.monotonic,
                 with_defaults: bool = True):
        self.selector = selector or PlayerSelector()
        self.clock = clock
        self.players: dict[str, _MockPlayer] = {}
        self.closed = False
        if with_defaults:
            self.add_player("mock.spotify", "Spotify", [
                _MockTrack("Midnight City", "M83", "Hurry Up, We're Dreaming", 244),
                _MockTrack("Intro", "The xx", "xx", 127),
                _MockTrack("Teardrop", "Massive Attack", "Mezzanine", 330)], "playing")
            self.add_player("mock.firefox", "Firefox", [
                _MockTrack("lofi hip hop radio - beats to relax/study to", "Lofi Girl", "", 3600,
                           "https://example.invalid/lofi.jpg")], "paused")

    def add_player(self, pid: str, name: str, tracks: list[_MockTrack], status: str = "paused") -> _MockPlayer:
        self.players[pid] = _MockPlayer(pid, name, tracks, status, self.clock)
        return self.players[pid]

    def remove_player(self, pid: str) -> None:
        self.players.pop(pid, None)

    @property
    def pinned(self) -> str | None:
        return self.selector.pinned

    def _infos(self) -> list[PlayerInfo]:
        return [PlayerInfo(p.id, p.name, p.status) for p in self.players.values()]

    def _now(self, p: _MockPlayer) -> NowPlaying:
        t = p.track
        return NowPlaying(
            player_id=p.id, player_name=p.name, status=p.status, title=t.title, artist=t.artist, album=t.album,
            art_url=t.art_url, position=p.position, duration=t.duration, volume=p.volume,
            can_next=p.idx < len(p.tracks) - 1, can_prev=True, can_seek=True,
            queue=[QueueItem(x.title, x.artist, id=f"{p.id}:{i}", duration=x.duration)
                   for i, x in enumerate(p.tracks) if i > p.idx],
            queue_supported=True)

    async def snapshot(self) -> tuple[list[PlayerInfo], NowPlaying | None]:
        infos = self._infos()
        chosen = self.selector.choose(infos)
        return infos, (self._now(self.players[chosen.id]) if chosen else None)

    async def select(self, player_id: str | None) -> None:
        if player_id is not None and player_id not in self.players:
            raise MediaError("unknown_player", "that player is no longer running", 404)
        self.selector.pinned = player_id

    async def act(self, action: str, value: float | None = None) -> None:
        if action not in ACTIONS:
            raise MediaError("unknown_action", f"unknown action {action!r}")
        value = _clean_value(action, value)
        chosen = self.selector.choose(self._infos())
        if chosen is None:
            raise MediaError("no_player", "no media player is running", 409)
        p = self.players[chosen.id]
        if action == "play":
            p.set_status("playing")
        elif action == "pause":
            p.set_status("paused")
        elif action == "play_pause":
            p.set_status("paused" if p.status == "playing" else "playing")
        elif action == "next":
            if p.idx >= len(p.tracks) - 1:
                raise MediaError("unsupported", "there is no next track", 409)
            p.idx += 1
            p.set_position(0)
        elif action == "prev":
            if p.position > 3 or p.idx == 0:
                p.set_position(0)
            else:
                p.idx -= 1
                p.set_position(0)
        elif action == "seek":
            p.set_position(value)
        elif action == "volume":
            p.volume = max(0.0, min(1.0, value))

    async def close(self) -> None:
        self.closed = True


# ------------------------------------------------------------------ MPRIS2
class MprisBackend:
    """Talks to every `org.mpris.MediaPlayer2.*` service on the D-Bus session bus (dbus-fast)."""

    name = "mpris"

    def __init__(self, bus: Any, selector: PlayerSelector):
        self._bus, self.selector = bus, selector
        self._identity: dict[str, str] = {}

    @classmethod
    async def connect(cls, address: str | None, selector: PlayerSelector) -> "MprisBackend":
        from dbus_fast.aio import MessageBus
        return cls(await MessageBus(bus_address=address).connect(), selector)

    @property
    def pinned(self) -> str | None:
        return self.selector.pinned

    async def _call(self, dest: str, iface: str, member: str, sig: str = "", body: list | None = None,
                    path: str = MPRIS_PATH) -> list:
        from dbus_fast import Message, MessageType
        reply = await self._bus.call(Message(destination=dest, path=path, interface=iface, member=member,
                                             signature=sig, body=body or []))
        if reply.message_type == MessageType.ERROR:
            raise MediaError("backend_error", str(reply.body[0]) if reply.body else reply.error_name, 502)
        return reply.body

    async def _names(self) -> list[str]:
        body = await self._call("org.freedesktop.DBus", "org.freedesktop.DBus", "ListNames",
                                path="/org/freedesktop/DBus")
        return sorted(n for n in body[0] if n.startswith(MPRIS_PREFIX))

    async def _identity_of(self, name: str) -> str:
        if name not in self._identity:
            try:
                body = await self._call(name, PROPS_IF, "Get", "ss", [ROOT_IF, "Identity"])
                self._identity[name] = str(body[0].value)
            except Exception:  # noqa: BLE001 - Identity is optional in practice
                self._identity[name] = name[len(MPRIS_PREFIX):].split(".")[0].title()
        return self._identity[name]

    async def _props(self, name: str) -> dict[str, Any]:
        body = await self._call(name, PROPS_IF, "GetAll", "s", [PLAYER_IF])
        return {k: v.value for k, v in body[0].items()}

    async def _scan(self) -> list[tuple[PlayerInfo, dict[str, Any]]]:
        found = []
        live = set()
        for name in await self._names():
            live.add(name)
            try:
                props = await self._props(name)
                status = str(props.get("PlaybackStatus", "Stopped")).lower()
                found.append((PlayerInfo(name, await self._identity_of(name), status), props))
            except MediaError:
                continue                                   # the player quit between ListNames and GetAll
        for gone in set(self._identity) - live:
            del self._identity[gone]
        return found

    @staticmethod
    def _to_now(info: PlayerInfo, props: dict[str, Any]) -> NowPlaying:
        md = {k: v.value for k, v in (props.get("Metadata") or {}).items()}
        artist = md.get("xesam:artist", "")
        length = md.get("mpris:length")
        vol = props.get("Volume")
        return NowPlaying(
            player_id=info.id, player_name=info.name, status=info.status,
            title=str(md.get("xesam:title", "")),
            artist=", ".join(artist) if isinstance(artist, list) else str(artist),
            album=str(md.get("xesam:album", "")),
            art_url=md.get("mpris:artUrl") or None,
            position=max(0.0, float(props.get("Position", 0)) / 1e6),
            duration=float(length) / 1e6 if isinstance(length, int) and length > 0 else None,
            volume=float(vol) if isinstance(vol, (int, float)) else None,
            can_next=bool(props.get("CanGoNext")), can_prev=bool(props.get("CanGoPrevious")),
            can_seek=bool(props.get("CanSeek")),
            queue=[], queue_supported=False)              # MPRIS gives no queue (see module docstring)

    async def snapshot(self) -> tuple[list[PlayerInfo], NowPlaying | None]:
        scan = await self._scan()
        infos = [i for i, _ in scan]
        chosen = self.selector.choose(infos)
        if chosen is None:
            return infos, None
        props = next(p for i, p in scan if i.id == chosen.id)
        return infos, self._to_now(chosen, props)

    async def select(self, player_id: str | None) -> None:
        if player_id is not None and player_id not in await self._names():
            raise MediaError("unknown_player", "that player is no longer running", 404)
        self.selector.pinned = player_id

    async def act(self, action: str, value: float | None = None) -> None:
        if action not in ACTIONS:
            raise MediaError("unknown_action", f"unknown action {action!r}")
        value = _clean_value(action, value)
        scan = await self._scan()
        chosen = self.selector.choose([i for i, _ in scan])
        if chosen is None:
            raise MediaError("no_player", "no media player is running", 409)
        props = next(p for i, p in scan if i.id == chosen.id)
        dest = chosen.id
        simple = {"play": "Play", "pause": "Pause", "play_pause": "PlayPause", "next": "Next", "prev": "Previous"}
        if action in simple:
            await self._call(dest, PLAYER_IF, simple[action])
        elif action == "seek":
            if not props.get("CanSeek"):
                raise MediaError("unsupported", "this player cannot seek", 409)
            target = int(max(0.0, value) * 1e6)
            md = props.get("Metadata") or {}
            track = md["mpris:trackid"].value if "mpris:trackid" in md else None
            if track:
                await self._call(dest, PLAYER_IF, "SetPosition", "ox", [str(track), target])
            else:
                await self._call(dest, PLAYER_IF, "Seek", "x", [target - int(props.get("Position", 0))])
        else:  # volume
            if not isinstance(props.get("Volume"), (int, float)):
                raise MediaError("unsupported", "this player has no volume control", 409)
            from dbus_fast import Variant
            await self._call(dest, PROPS_IF, "Set", "ssv", [PLAYER_IF, "Volume", Variant("d", max(0.0, min(1.0, value)))])

    async def close(self) -> None:
        try:
            self._bus.disconnect()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ probing
def session_bus_address(env: Mapping[str, str]) -> str | None:
    """$DBUS_SESSION_BUS_ADDRESS, else the standard per-user socket (systemd user services may lack the variable)."""
    if env.get("DBUS_SESSION_BUS_ADDRESS"):
        return env["DBUS_SESSION_BUS_ADDRESS"]
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    sock = Path(runtime) / "bus"
    return f"unix:path={sock}" if sock.exists() else None


async def probe_media(cfg: MediaConfig, env: Mapping[str, str] | None = None,
                      clock: Callable[[], float] = time.monotonic) -> tuple[MediaBackend | None, MediaCapability]:
    """Pick a backend. Never raises: failures become actionable diagnostics."""
    env = os.environ if env is None else env
    if not cfg.enabled:
        return None, MediaCapability(False, "none", "Media control is disabled in config.yaml",
                                     "Set media.enabled: true and restart Huginn.")
    selector = PlayerSelector(cfg.preferred_players, cfg.default_player)
    if cfg.backend == "mock":
        return (MockMediaBackend(selector, clock),
                MediaCapability(True, "mock", "dry-run: fake players, nothing on the PC is controlled"))
    if cfg.backend not in ("auto", "mpris"):
        return None, MediaCapability(False, cfg.backend, f"unknown media backend {cfg.backend!r}",
                                     "Use media.backend: auto | mpris | mock.")
    address = session_bus_address(env)
    if address is None:
        return None, MediaCapability(False, "mpris",
                                     "No D-Bus session bus found (DBUS_SESSION_BUS_ADDRESS and XDG_RUNTIME_DIR are unset)",
                                     f"Run: {BUS_HINT}")
    try:
        return await MprisBackend.connect(address, selector), MediaCapability(True, "mpris")
    except ImportError:
        return None, MediaCapability(False, "mpris", "dbus-fast is not installed",
                                     "Run: .venv/bin/pip install -r requirements.txt")
    except Exception as e:  # noqa: BLE001 - connection refused, auth failure, ...
        return None, MediaCapability(False, "mpris", f"cannot connect to the D-Bus session bus: {e}", f"Run: {BUS_HINT}")
