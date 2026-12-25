#!/usr/bin/env bash
# Adds "Huginn" to the application menu: opens the dashboard in its own window (huginn ui).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$DIR"
cat > "$DIR/huginn.desktop" <<ENTRY
[Desktop Entry]
Type=Application
Name=Huginn
Comment=Phone companion dashboard
Exec="$REPO/.venv/bin/python" -m huginn ui
Path=$REPO
Icon=$REPO/muninn/icon-192.png
Terminal=false
Categories=Utility;
ENTRY
chmod +x "$DIR/huginn.desktop"
echo "Installed $DIR/huginn.desktop (search for 'Huginn' in the menu)."
