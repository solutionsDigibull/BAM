#!/bin/sh
# Create the PostgreSQL TLS material for a deployed stack (audit R3). Run once per environment, on
# the host, as the user that owns the secrets directory; rerun to rotate (leaf only, or --new-ca).
#   gen-tls.sh [secrets_dir]    default: $SBAM_SECRETS_DIR or /etc/sbam/secrets
# Writes: postgres_ca (public CA cert), postgres_tls_cert (server cert, SAN = postgres), and
# postgres_tls_key (server key, 0400). The CA key never leaves this script's temp dir.
set -eu
umask 077
dir="${1:-${SBAM_SECRETS_DIR:-/etc/sbam/secrets}}"
mkdir -p "$dir"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
if [ ! -s "$dir/postgres_ca" ] || [ "${2:-}" = "--new-ca" ]; then
  openssl req -x509 -newkey rsa:4096 -nodes -days 3650 -subj "/CN=sbam-postgres-ca" \
    -keyout "$work/ca.key" -out "$work/ca.crt" 2>/dev/null
  cp "$work/ca.crt" "$dir/postgres_ca"
  # Keep the CA key only if you need to re-issue leaves without a new CA: store it offline.
  echo "CA created. Back up $work/ca.key NOW if you want to re-sign later (it is deleted on exit)." >&2
else
  echo "an existing postgres_ca was found: leaf rotation needs its key; pass --new-ca to start over" >&2
  exit 2
fi
openssl req -newkey rsa:3072 -nodes -subj "/CN=postgres" \
  -keyout "$dir/postgres_tls_key" -out "$work/server.csr" 2>/dev/null
printf 'subjectAltName=DNS:postgres,DNS:localhost\nextendedKeyUsage=serverAuth\n' >"$work/ext"
openssl x509 -req -in "$work/server.csr" -CA "$work/ca.crt" -CAkey "$work/ca.key" -CAcreateserial \
  -days 825 -extfile "$work/ext" -out "$dir/postgres_tls_cert" 2>/dev/null
chmod 0400 "$dir/postgres_ca" "$dir/postgres_tls_cert" "$dir/postgres_tls_key"  # check-secrets.sh requires 0400
echo "wrote postgres_ca, postgres_tls_cert, postgres_tls_key in $dir" >&2
