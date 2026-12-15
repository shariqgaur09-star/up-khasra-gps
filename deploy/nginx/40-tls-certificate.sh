#!/bin/sh
# Generates a self-signed certificate if none is mounted at /etc/nginx/certs.
# For local/LAN testing only; production must mount a CA-issued certificate.
set -eu
CERT_DIR=/etc/nginx/certs
if [ -s "$CERT_DIR/tls.crt" ] && [ -s "$CERT_DIR/tls.key" ]; then
    exit 0
fi
mkdir -p "$CERT_DIR"
SAN=""
for host in $(echo "${TLS_HOSTNAMES:-localhost,127.0.0.1}" | tr ',' ' '); do
    case "$host" in
        *[!0-9.]*) SAN="${SAN:+$SAN,}DNS:$host" ;;
        *) SAN="${SAN:+$SAN,}IP:$host" ;;
    esac
done
echo "Generating self-signed TLS certificate for: $SAN" >&2
openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
    -subj "/CN=UP Khasra GPS (self-signed, development)" \
    -addext "subjectAltName=$SAN" \
    -keyout "$CERT_DIR/tls.key" -out "$CERT_DIR/tls.crt" 2>/dev/null
chmod 600 "$CERT_DIR/tls.key"
