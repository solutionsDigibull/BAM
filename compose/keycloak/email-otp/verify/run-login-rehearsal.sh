#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python_bin=${1:-python3}
image=${BAM_KEYCLOAK_TEST_IMAGE:-bam-keycloak-email-otp:lab}
temp=$(mktemp -d /dev/shm/bam-otp.XXXXXX)
net=$(docker network create "bam-otp-$$")
pg='' kc='' mail=''
trap 'for id in "$kc" "$pg" "$mail"; do if [ -n "$id" ]; then docker stop -t 3 "$id" >/dev/null; docker rm "$id" >/dev/null 2>&1 || true; fi; done; docker network rm "$net" >/dev/null; rm -rf "$temp"' EXIT
"$python_bin" login-rehearsal.py realm "$temp/otp-drill-realm.json"
printf '%064d' 1 > "$temp/login_otp_hmac_key"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=127.0.0.1' \
  -addext 'subjectAltName=IP:127.0.0.1' -keyout "$temp/key.pem" -out "$temp/cert.pem" 2>/dev/null
chmod 0444 "$temp/key.pem"
chmod 0444 "$temp/login_otp_hmac_key"  # synthetic container fixture, never a real key
pg=$(docker run -d --rm --network "$net" --network-alias fixture-db -p 127.0.0.1::5432 --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD=synthetic-test-only postgres:16-alpine)
mail=$(docker run -d --rm --network "$net" --network-alias fixture-mail -p 127.0.0.1::8025 axllent/mailpit:v1.30)
for i in $(seq 1 30); do docker exec "$pg" pg_isready -U postgres >/dev/null 2>&1 && break; sleep 1; done
kc=$(docker run -d -e JAVA_OPTS_KC_HEAP="-Xms128m -Xmx512m" --network "$net" -p 127.0.0.1::8443 \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=fixture-operator -e KC_BOOTSTRAP_ADMIN_PASSWORD=synthetic-test-only \
  -e KC_DB_URL=jdbc:postgresql://fixture-db:5432/postgres -e KC_DB_USERNAME=postgres -e KC_DB_PASSWORD=synthetic-test-only \
  -v "$temp/otp-drill-realm.json:/opt/keycloak/data/import/otp-drill-realm.json:ro" \
  -v "$temp/login_otp_hmac_key:/run/secrets/login_otp_hmac_key:ro" \
  -v "$temp/cert.pem:/run/fixture-cert.pem:ro" -v "$temp/key.pem:/run/fixture-key.pem:ro" \
  "$image" start --optimized --hostname-strict=false --import-realm \
  --https-certificate-file=/run/fixture-cert.pem --https-certificate-key-file=/run/fixture-key.pem)
export BAM_TEST_PORT=$(docker port "$pg" 5432/tcp | head -1 | cut -d: -f2)
export BAM_KC_PORT=$(docker port "$kc" 8443/tcp | head -1 | cut -d: -f2)
export BAM_KC_CERT="$temp/cert.pem"
export BAM_MAIL_PORT=$(docker port "$mail" 8025/tcp | head -1 | cut -d: -f2)
"$python_bin" login-rehearsal.py verify || { docker logs --tail 35 "$kc" >&2; exit 1; }
