#!/usr/bin/env bash
# Creates a TLS cert for Huginn. Preferred: mkcert (trusted CA you install on the phone once).
set -euo pipefail
OUT="${XDG_CONFIG_HOME:-$HOME/.config}/huginn/tls"
mkdir -p "$OUT"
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
NAMES=("$IP" "$HOST.local" "$HOST" localhost 127.0.0.1)

if command -v mkcert >/dev/null; then
  mkcert -install
  mkcert -cert-file "$OUT/huginn.pem" -key-file "$OUT/huginn-key.pem" "${NAMES[@]}"
  echo
  echo "Install this CA on the phone (Settings > Security > Encryption & credentials > Install a certificate > CA):"
  echo "  $(mkcert -CAROOT)/rootCA.pem"
else
  echo "mkcert not found (sudo apt install mkcert libnss3-tools). Falling back to a plain self-signed cert:"
  echo "Chrome will warn, and service workers / PWA install will NOT work until the cert is trusted."
  SAN="subjectAltName=IP:$IP,DNS:$HOST.local,DNS:$HOST,DNS:localhost,IP:127.0.0.1"
  openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$HOST" -addext "$SAN" \
    -keyout "$OUT/huginn-key.pem" -out "$OUT/huginn.pem"
fi
chmod 600 "$OUT/huginn-key.pem"
cat <<MSG

Add to ~/.config/huginn/config.yaml:
  server:
    tls_cert: $OUT/huginn.pem
    tls_key:  $OUT/huginn-key.pem
Then: systemctl --user restart huginn
MSG
