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
muninn/        index.html app.js common.js trackpad.js terminal.js sha256.js style.css sw.js manifest.webmanifest
config/        config.example.yaml
scripts/       install-user-service.sh  make-cert.sh  gen_icons.py
tests/         sandbox, auth, files/uploads API, input (mock + real Xvfb), terminal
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
3. **PWA install needs HTTPS** (Chrome only installs + runs service workers on secure origins):
   `sudo apt install mkcert libnss3-tools && ./scripts/make-cert.sh`, add the two `tls_*` lines it prints,
   restart, install `rootCA.pem` on the phone, re-pair via the `https://` URL, then Chrome menu -> *Install app*.
   Over plain HTTP everything works in the browser tab, but there is no installable PWA/offline shell.

## Phase 2: touchpad, gyro, terminal

### Touchpad (Trackpad tab)
One finger = move, tap = click, two-finger tap = right click, two-finger drag = scroll,
tap-then-hold-and-drag = drag & drop. The Left/Middle/Right buttons are hold buttons (thumb drag & drop).
Motion is coalesced on the phone and again on the PC (one OS event per flush, `input.max_rate_hz`),
buttons are never reordered relative to motion, queues are bounded, and every held button is released
when the socket closes, the tab is left, or you press **STOP**.

Backend: X11 **XTEST** through `python-xlib` (no subprocess per event). Wayland or a missing display
is reported in the Trackpad tab with the reason and the fix, never silently ignored.
`input.backend: mock` is a dry-run mode (events recorded, nothing moves), used by the tests.
If Huginn runs as a systemd user service and cannot see your display:
`systemctl --user import-environment DISPLAY XAUTHORITY && systemctl --user restart huginn`.

### Gyro air-mouse
Needs **HTTPS** (Chrome blocks motion sensors on plain HTTP): run `scripts/make-cert.sh`, see Phase 1 notes.
Turn **Gyro** on, press **Calibrate** with the phone still, and (default) hold a finger on the pad to
"clutch" the pointer. Dead zone, speed, orientation (flat/upright) and Invert X/Y are in *Settings*.
The red **STOP** button is the kill-switch; gyro also switches off when the tab is hidden or the link drops.

### Terminal
Quick-actions are an allowlist from `config.yaml` (`terminal.actions`, merged over the built-ins).
They run **without a shell**: `argv` is a list, parameters must match `choices`/`pattern` and become one
argv element each, and values starting with `-` are rejected. Output streams live (stdout/stderr),
shows the working directory and exit code, **Cancel** sends SIGINT (then SIGTERM/SIGKILL after 3 s),
commands have a timeout and an output cap, and a running command is stopped if the phone disconnects.
Scrollback (5000 lines) lives in the browser.

**Raw mode** (an interactive PTY shell) is off by default. It only appears when
`terminal.raw_enabled: true`, and then gives the phone your full user permissions: enable it only on
HTTPS/Tailscale. It is a line-based console: ANSI colours are stripped and full-screen programs
(vim, htop) will not render.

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
- Terminal quick-actions never use a shell (argv lists, validated parameters). Raw mode, the only shell, is off by default.

## Tests
```bash
.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q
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
- [ ] Gyro axis mapping is untested on a real phone; use *Invert X/Y* and the orientation selector to adjust.
- [ ] Phase 2 UI gestures were exercised with an emulated DOM (jsdom) against a real X server, not on Android Chrome.
- [ ] Raw terminal is a plain line console (no ANSI rendering, no full-screen apps).
- [ ] No keyboard/text input from the phone yet.

## Roadmap
- **Phase 3:** generic, config-driven app-control adapters (ports & adapters), clipboard sync, ping phone, lock/suspend, desktop dashboard
  (drag-and-drop PC -> phone, QR, devices), mDNS advertisement, Termux/WebDAV docs.
