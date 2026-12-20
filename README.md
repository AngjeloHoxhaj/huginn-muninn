# Huginn & Muninn

Self-hosted phone <-> Linux Mint companion. **Huginn** = FastAPI daemon on the PC. **Muninn** = dark PWA on the phone.

**Status: Phase 1 of 3** — auth/pairing, file browser + resumable uploads + downloads, PWA shell, systemd service.
Trackpad/terminal = Phase 2. Apps/media/clipboard/desktop dashboard = Phase 3.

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
muninn/        index.html app.js sha256.js style.css sw.js manifest.webmanifest (+ icons)
config/        config.example.yaml
scripts/       install-user-service.sh  make-cert.sh  gen_icons.py
tests/         sandbox, auth, files/uploads API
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
- No shell is ever invoked in Phase 1. (Phase 2 terminal uses an allowlist, per spec.)

## Tests
```bash
.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q
```

## Known limitations (Phase 1)
- [ ] WebSocket token travels in the query string (browsers can't set WS headers) — use HTTPS/Tailscale on untrusted networks.
- [ ] Without HTTPS: no PWA install, no service worker, no `crypto.subtle` (Muninn ships its own SHA-256, ~2x slower upload prep on huge files).
- [ ] Chrome cannot serve the phone's storage; phone -> PC goes through uploads. Browsing the phone from Nemo needs Termux `sshd`/WebDAV (Phase 3 docs).
- [ ] Uploading needs the tab/PWA open; Android may suspend it in the background. Uploads resume from the last good chunk.
- [ ] Hashing happens before upload (two reads of the file) so resume works after a page reload.
- [ ] Trash restore is manual; stale `.part` files from abandoned uploads are not auto-cleaned yet.
- [ ] Not tested on real hardware by the author of this scaffold: systemd unit, mkcert flow, Android Chrome behaviour.

## Roadmap
- **Phase 2:** trackpad + gyro (X11: xdotool/evdev, dry-run mock), sandboxed WebSocket terminal with allowlisted quick-actions.
- **Phase 3:** Strawberry (MPRIS) + Steam + YAML adapters, clipboard sync, ping phone, lock/suspend, desktop dashboard
  (drag-and-drop PC -> phone, QR, devices), mDNS advertisement, Termux/WebDAV docs.
