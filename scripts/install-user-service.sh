#!/usr/bin/env bash
# Installs Huginn as a systemd *user* service (no root needed).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/huginn"

command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }
python3 -c 'import venv, ensurepip' 2>/dev/null || {
  echo "Missing venv support. Run: sudo apt install python3-venv" >&2; exit 1; }

echo "==> Creating virtualenv in $REPO/.venv"
python3 -m venv "$REPO/.venv"
"$REPO/.venv/bin/pip" install --quiet --upgrade pip
"$REPO/.venv/bin/pip" install --quiet -r "$REPO/requirements.txt"

echo "==> Generating PWA icons"
"$REPO/.venv/bin/python" "$REPO/scripts/gen_icons.py"

mkdir -p "$UNIT_DIR" "$CONF_DIR"
if [ ! -f "$CONF_DIR/config.yaml" ]; then
  cp "$REPO/config/config.example.yaml" "$CONF_DIR/config.yaml"
  echo "==> Wrote $CONF_DIR/config.yaml (edit it to choose your folders)"
fi

cat > "$UNIT_DIR/huginn.service" <<UNIT
[Unit]
Description=Huginn companion daemon
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$REPO
ExecStart="$REPO/.venv/bin/python" -m huginn run
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes

[Install]
WantedBy=default.target
UNIT

systemctl --user daemon-reload
systemctl --user enable --now huginn.service
sleep 1
systemctl --user --no-pager --lines=5 status huginn.service || true

cat <<MSG

Huginn is running. Next:
  1) cd $REPO && .venv/bin/python -m huginn pair     # prints a QR + code
  2) Scan it with your phone camera (same Wi-Fi) and open the link.
Logs:   journalctl --user -u huginn -f
Stop:   systemctl --user disable --now huginn
Tip:    keep it running when logged out:  loginctl enable-linger \$USER
MSG
