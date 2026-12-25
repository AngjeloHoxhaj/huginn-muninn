#!/usr/bin/env bash
# Creates a TLS certificate for Huginn that the phone can TRUST (no "connection is not private").
#
#   ./scripts/make-cert.sh                # mkcert (recommended)
#   ./scripts/make-cert.sh --self-signed  # plain self-signed cert: Chrome will keep warning
set -euo pipefail

OUT="${XDG_CONFIG_HOME:-$HOME/.config}/huginn/tls"
INBOX="${HUGINN_INBOX:-$HOME/Huginn-Inbox}"
mkdir -p "$OUT" "$INBOX"

IP="$(python3 - <<'PY'
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    s.connect(("10.255.255.255", 1)); print(s.getsockname()[0])
except OSError:
    print("127.0.0.1")
PY
)"
HOST="$(hostname)"
NAMES=("$IP" "$HOST.local" "$HOST" localhost 127.0.0.1 ::1)
if command -v tailscale >/dev/null 2>&1; then
  while read -r tsip; do [ -n "$tsip" ] && NAMES+=("$tsip"); done < <(tailscale ip 2>/dev/null || true)
fi

if [ "${1:-}" = "--self-signed" ]; then
  echo "Creating a plain self-signed certificate. Chrome on the phone WILL warn about it."
  SAN="subjectAltName=IP:$IP,DNS:$HOST.local,DNS:$HOST,DNS:localhost,IP:127.0.0.1"
  openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$HOST" -addext "$SAN" \
    -keyout "$OUT/huginn-key.pem" -out "$OUT/huginn.pem"
else
  if ! command -v mkcert >/dev/null 2>&1; then
    cat >&2 <<MSG
mkcert is not installed, and without it Chrome will always show "Your connection is not private".

  sudo apt install mkcert libnss3-tools
  ./scripts/make-cert.sh

(or run with --self-signed to accept the warning)
MSG
    exit 1
  fi
  mkcert -install || echo "(mkcert -install failed: only matters for browsers on this PC)"
  mkcert -cert-file "$OUT/huginn.pem" -key-file "$OUT/huginn-key.pem" "${NAMES[@]}"
  cp "$(mkcert -CAROOT)/rootCA.pem" "$INBOX/rootCA.pem"      # the PUBLIC CA certificate only
fi
chmod 600 "$OUT/huginn-key.pem"

cat <<MSG

Certificate for: ${NAMES[*]}
  cert: $OUT/huginn.pem
  key:  $OUT/huginn-key.pem

1) Turn on HTTPS: add to ~/.config/huginn/config.yaml
     server:
       tls_cert: $OUT/huginn.pem
       tls_key:  $OUT/huginn-key.pem
   then:  systemctl --user restart huginn
MSG

if [ "${1:-}" != "--self-signed" ]; then
cat <<MSG

2) Make the phone trust it (one time). The CA file was copied to:
     $INBOX/rootCA.pem
   On the phone:
     a. Open  https://$IP:8000  -> Advanced -> "Proceed to $IP (unsafe)"  (only this once)
     b. Muninn -> Files -> Inbox -> download rootCA.pem
     c. Settings -> search "CA certificate" (Security & privacy -> More security & privacy ->
        Encryption & credentials -> Install a certificate -> CA certificate) -> Install anyway -> pick rootCA.pem
        (Android asks for a screen lock if you have none.)
     d. Close the Chrome tab and open https://$IP:8000 again: no warning.
   Then delete rootCA.pem from the Inbox if you like. NEVER share the rootCA-key.pem in $(mkcert -CAROOT).

If your PC's IP changes (DHCP), rerun this script, or give the PC a fixed IP in your router.
MSG
fi
