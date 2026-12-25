#!/usr/bin/env bash
# Adds "Huginn" to the application menu (tray app + window). With --autostart it also starts in the tray at login.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"

write_entry() {   # $1 = file, $2 = arguments after "-m huginn"
  cat > "$1" <<ENTRY
[Desktop Entry]
Type=Application
Name=Huginn
Comment=Phone companion
Exec="$REPO/.venv/bin/python" -m huginn $2
Path=$REPO
Icon=$REPO/muninn/icon-192.png
Terminal=false
Categories=Utility;
ENTRY
  chmod +x "$1"
}

mkdir -p "$APPS"
write_entry "$APPS/huginn.desktop" "app"
echo "Installed $APPS/huginn.desktop (search for 'Huginn' in the menu)."

if [ "${1:-}" = "--autostart" ]; then
  mkdir -p "$AUTOSTART"
  write_entry "$AUTOSTART/huginn.desktop" "app --background"
  echo "Huginn will start in the tray at login. Use either this or the systemd service, not both."
fi
