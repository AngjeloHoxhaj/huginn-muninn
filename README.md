# Huginn & Muninn

Self-hosted phone <-> Linux Mint companion. **Huginn** = FastAPI daemon on the PC. **Muninn** = dark PWA on the phone.

**Status: Phase 2 of 3** — Phase 1 (auth/pairing, files, uploads, PWA shell, systemd service) plus
touchpad / gyro air-mouse and a sandboxed terminal. Apps/media/clipboard/desktop dashboard = Phase 3.

## Architecture
```mermaid
flowchart LR
  subgraph Phone[Nothing Phone - Chrome PWA]
    M[Muninn UI] --- SW[Service worker: app-shell cache]
  end
  subgraph PC[Linux Mint - systemd --user]
    H[Huginn FastAPI/Uvicorn] --- S[Sandbox: root allowlist]
    H --- D[(devices.json: hashed tokens)]
  end
  M -- "HTTP(S) + Bearer token" --> H
  M -- "WebSocket /ws?token= (auth before accept)" --> H
  S --> FS[(~/Downloads, ~/Documents, ~/Huginn-Inbox)]
```

## Layout
```
huginn/        app.py auth.py sandbox.py files.py uploads.py config.py services.py __main__.py
               input_backends.py (port + X11/mock adapters) input_ws.py terminal.py
muninn/        index.html app.js common.js trackpad.js tilt.js terminal.js termkeys.js sha256.js style.css sw.js
               manifest.webmanifest vendor/ (xterm.js + fit addon, MIT, loaded only when you open Terminal)
config/        config.example.yaml
scripts/       install-user-service.sh  make-cert.sh  gen_icons.py
tests/         sandbox, auth, files/uploads API, input (mock + real Xvfb), terminal + PTY; tests/js (tilt maths, Shift/Ctrl keys)
```

## Install (Linux Mint Cinnamon)
```bash
sudo apt install python3-venv
./scripts/install-user-service.sh          # venv + deps + systemd --user service, starts it
.venv/bin/python -m huginn pair            # prints pairing code + QR (valid 5 min, single use)
```
Edit `~/.config/huginn/config.yaml` to choose folders, then `systemctl --user restart huginn`.
If `ufw` is on: `sudo ufw allow from 192.168.0.0/16 to any port 8000 proto tcp`.

## Phone
1. Phone on the same Wi-Fi (or Tailscale). Scan the QR / open the printed URL in Chrome.
2. Muninn pairs automatically and opens **Files**. Upload into `Inbox` (or any folder).
3. **Tilt, PWA install and the service worker need HTTPS.** See *HTTPS without the "not private" warning* below.
   Over plain HTTP everything else works in the browser tab.

## HTTPS without the "not private" warning
Chrome warns because it does not trust the certificate's CA. Fix it once:
```bash
sudo apt install mkcert libnss3-tools
./scripts/make-cert.sh        # makes the cert, copies the PUBLIC rootCA.pem into ~/Huginn-Inbox, prints the config lines
```
Add the `tls_cert` / `tls_key` lines it prints under `server:` in `~/.config/huginn/config.yaml`, then
`systemctl --user restart huginn`. On the phone: open `https://<pc-ip>:8000` and choose *Advanced -> Proceed*
(this one time), download `rootCA.pem` from Files -> Inbox, then
*Settings -> Security & privacy -> More security & privacy -> Encryption & credentials -> Install a certificate -> CA certificate*.
Reload the page: no warning. The certificate names the PC's IP, so give the PC a fixed IP in your router
(or rerun the script when it changes). Never share `rootCA-key.pem` (in `mkcert -CAROOT`); delete `rootCA.pem`
from the Inbox afterwards if you like. `./scripts/make-cert.sh --self-signed` skips mkcert but Chrome keeps warning.

## Phase 2: touchpad, gyro, terminal

### Touchpad (Trackpad tab)
A laptop touchpad and nothing else: a pad, **Left** and **Right** buttons, and a small **Touch | Tilt** switch.
Touch mode: one finger = move, tap = click, two-finger tap = right click, two-finger drag = scroll
(natural direction), tap-then-hold-and-drag = drag & drop; hold Left/Right for thumb drag & drop.
Motion is coalesced on the phone and again on the PC (one OS event per flush, `input.max_rate_hz`),
buttons are never reordered relative to motion, queues are bounded, and every held button is released
when the socket closes or the tab is left.

Backend: X11 **XTEST** through `python-xlib` (no subprocess per event). Wayland or a missing display
is reported in the Trackpad tab with the reason and the fix, never silently ignored.
`input.backend: mock` is a dry-run mode (events recorded, nothing moves), used by the tests.
If Huginn runs as a systemd user service and cannot see your display:
`systemctl --user import-environment DISPLAY XAUTHORITY && systemctl --user restart huginn`.

### Tilt mode (phone as a TV remote)
Needs **HTTPS** (Chrome blocks motion sensors on plain HTTP). Hold the phone **flat, screen up, top edge
pointing at the monitor**, switch to *Tilt* and keep it still for a second (automatic calibration).
Then rest your thumb on the pad and aim: top edge up = pointer up, down = down, turn left = left, turn right =
right. The thumb is the clutch: lift it to reposition your hand without moving the pointer. A quick tap on the pad
clicks. Switching back to *Touch* (or leaving the tab / locking the phone) is the kill-switch.
The horizontal axis follows the world's vertical (from gravity), so it stays correct if the phone is slightly tilted.
Speed and dead zone are the `TILT` constants at the top of `muninn/tilt.js`.

### Terminal
A plain interactive shell on the PC (xterm.js over a PTY) with three extra keys for the phone keyboard:
**Shift** and **Ctrl** (tap to arm for the next key, e.g. Ctrl then `c` = Ctrl-C) and **Clear**.
It is **off by default** because it gives the phone your full user permissions. Turn it on in
`~/.config/huginn/config.yaml`:
```yaml
terminal:
  raw_enabled: true     # optional: raw_shell: /bin/bash
```
then `systemctl --user restart huginn`. Enable it only over HTTPS/Tailscale. Leaving the tab keeps the shell;
closing the page ends it. The earlier quick-action allowlist is still available server-side
(`terminal.actions`, `/api/terminal/config`) but has no UI now.

## Desktop dashboard (Huginn UI)
A desktop window for the PC with **Home** and **Media**: pair a phone (popup with QR code, pairing code and links),
see which phones are online, **Unpair** them (token revoked and live connections cut at once), and control playback.
```bash
.venv/bin/python -m huginn ui              # opens http(s)://127.0.0.1:8000/ui/ as an app window (Chromium/Chrome/Brave), else your browser
./scripts/install-desktop-entry.sh         # adds "Huginn" to the application menu
```
It is only reachable from this PC: the admin API (`/api/admin/*`, `/ws/admin/media`) requires a loopback peer, a local
`Host` (blocks DNS rebinding), a same-origin request and an `X-Huginn-Admin` header (other websites cannot send it).
Do not put Huginn behind a reverse proxy on this PC without turning the dashboard off (`ui.enabled: false`).
Architecture: `huginn/dashboard/service.py` is the core and only knows the ports in `ports.py`; `adapters.py` implements them
on the device store, pairing manager, QR renderer and media service; `http.py` is the FastAPI adapter; `huginn/ui/` is the front end
(`api.js` and `socket.js` are its adapters, `media-view.js` takes any transport, so Muninn can reuse it later).

## Apps: Huginn (PC) and Muninn (Android)
**Huginn desktop app** = tray icon + app window around the dashboard. The window is a separate process (pywebview), the tray
keeps the daemon reachable (it starts the server itself if the systemd service is not running).
```bash
sudo apt install python3-gi gir1.2-webkit2-4.1 gir1.2-ayatanaappindicator3-0.1
python3 -m venv --system-site-packages .venv && .venv/bin/pip install -r requirements.txt -r requirements-desktop.txt
.venv/bin/python -m huginn app                 # tray + window   (--background: tray only)
./scripts/install-desktop-entry.sh --autostart # menu entry, and start in the tray at login
```
Use either the tray app or the systemd service as the daemon, not two at once. If the window shows a TLS error, run `mkcert -install`.

**Muninn Android app** = the `muninn/` UI packed into an APK with Capacitor, same HTTP(S) API. Build steps and limits:
[mobile/README.md](mobile/README.md). Huginn answers cross-origin calls from the app (`server.cors_origins`, default
`https://localhost`) and the pairing popup shows a `muninn://pair?...` link and QR code for it.

### Media tab (Phase 3a)
Controls whatever is playing on the PC through **MPRIS2 over D-Bus**: browsers (YouTube, YT Music), Spotify, VLC, mpv...
The newest player that starts playing is controlled automatically; pick another in *Source* (Auto returns to the default).
Play/pause, previous, next, seek, volume, title/artist/art and a live position. *Up next* shows the queue when the
backend knows it (mock backend) and an honest "not shared" note for browsers/Spotify. Config: `media:` in `config.yaml`
(`backend: mock` = dry run). Under a systemd user service, if the tab says no D-Bus session bus was found:
`systemctl --user import-environment DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR && systemctl --user restart huginn`.
Phase 3b plugs queues in without touching the backends: a `QueueProvider` (local `.m3u`/JSON, a `yt-dlp --flat-playlist -J`
snapshot of Liked/Watch Later, Spotify's `/me/player/queue`) assigned to `MediaService.queue_provider`.

## Development workflow
Work on a feature branch, run `.venv/bin/python -m pytest -q`, test on the phone, then merge into `main`:
```bash
git checkout -b feature/<name>      # ... commit ...
git checkout main && git merge --no-ff feature/<name> && git push
```

## Tailscale / WireGuard
Use the PC's Tailscale IP or MagicDNS name instead of the LAN IP (`tailscale ip -4`). Pairing URLs printed by
`huginn pair` list LAN addresses; replace the host part. For HTTPS without mkcert: `tailscale serve --bg 8000`
(then bind Huginn to `127.0.0.1`).

## Security model
- Pairing codes: 10 chars, single use, 5 min TTL, all codes die after 5 wrong guesses. `POST /api/pair/new` is loopback-only.
- Tokens: 256-bit random; only SHA-256 hashes stored (`devices.json`, mode 600). Revoke from the Connect tab.
- Every HTTP route requires `Authorization: Bearer`; the WebSocket is rejected *before accept* without a valid token.
- Downloads use short-lived HMAC-signed links (10 min), so the bearer token never appears in a URL.
- All paths go through `Sandbox.resolve()` (virtual `Root/sub/file`, `..` rejected, symlinks resolved and containment-checked).
- API delete = move to `~/.local/share/huginn/trash` (no permanent delete over the network).
- The Terminal tab is a real shell and therefore OFF by default (`terminal.raw_enabled`). The server-side quick-actions never use a shell.

## Tests
```bash
.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q
node --test tests/js/*.test.mjs      # optional: needs Node.js
```

## Known limitations (Phases 1-2)
- [ ] WebSocket token travels in the query string (browsers can't set WS headers) — use HTTPS/Tailscale on untrusted networks.
- [ ] Without HTTPS: no PWA install, no service worker, no `crypto.subtle` (Muninn ships its own SHA-256, ~2x slower upload prep on huge files).
- [ ] Chrome cannot serve the phone's storage; phone -> PC goes through uploads. Browsing the phone from Nemo needs Termux `sshd`/WebDAV (Phase 3 docs).
- [ ] Uploading needs the tab/PWA open; Android may suspend it in the background. Uploads resume from the last good chunk.
- [ ] Hashing happens before upload (two reads of the file) so resume works after a page reload.
- [ ] Trash restore is manual; stale `.part` files from abandoned uploads are not auto-cleaned yet.
- [ ] Not tested on real hardware by the author of this scaffold: systemd unit, mkcert flow, Android Chrome behaviour.
- [ ] Wayland: no pointer injection yet (needs a uinput/evdev adapter); Huginn reports it instead of failing silently.
- [ ] Tilt directions are verified with synthetic sensor events and unit tests, not on a real phone: if a direction feels reversed, tell me and it is a one-line sign change in `tilt.js`.
- [ ] Phase 2 UI gestures were exercised with an emulated DOM (jsdom) against a real X server, not on Android Chrome.
- [ ] Terminal keys: Android keyboards have no Tab/Esc/arrow keys, so tab-completion and history (up arrow) are not reachable yet; the soft keyboard behaviour with xterm.js is untested on a real phone.
- [ ] A terminal session ends when the page closes or the phone drops the connection (no re-attach yet).

## Roadmap
- **Phase 3:** generic, config-driven app-control adapters (ports & adapters), clipboard sync, ping phone, lock/suspend, desktop dashboard
  (drag-and-drop PC -> phone, QR, devices), mDNS advertisement, Termux/WebDAV docs.
