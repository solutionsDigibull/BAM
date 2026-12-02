#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python_bin=${1:-python3}
image=${BAM_KEYCLOAK_TEST_IMAGE:-bam-keycloak-email-otp:issue1328}
temp='' net='' pg='' kc='' mail='' tag=''
cleanup() {
  result=$?
  trap - EXIT
  set +e
  for id in "$kc" "$pg" "$mail"; do
    if [ -n "$id" ]; then
      owner=$(docker inspect --type container --format '{{ index .Config.Labels "sbam.rehearsal" }}' "$id" 2>/dev/null) || result=1
      if [ "$owner" = "$tag" ]; then
        docker rm -f "$id" >/dev/null 2>&1 || result=1
      elif [ -n "$owner" ]; then result=1; fi
    fi
  done
  if [ -n "$net" ]; then
    owner=$(docker network inspect --format '{{ index .Labels "sbam.rehearsal" }}' "$net" 2>/dev/null) || result=1
    if [ "$owner" = "$tag" ]; then
      docker network rm "$net" >/dev/null 2>&1 || result=1
    elif [ -n "$owner" ]; then result=1; fi
  fi
  if [ -n "$temp" ]; then rm -rf "$temp" || result=1; fi
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# Reject optimized Python before creating any disposable resources.
"$python_bin" -c 'import sys; sys.exit("Assertions must be enabled" if not __debug__ else 0)'
temp=$(mktemp -d /dev/shm/bam-otp.XXXXXX)
tag="bam-otp-${temp##*/}-$$"
net="$tag"; pg="$tag-pg"; kc="$tag-kc"; mail="$tag-mail"
docker network create --internal --label "sbam.rehearsal=$tag" "$net" >/dev/null
"$python_bin" login-rehearsal.py realm "$temp/otp-drill-realm.json"
printf '%064d' 1 > "$temp/login_otp_hmac_key"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=127.0.0.1' \
  -addext 'subjectAltName=IP:127.0.0.1' -keyout "$temp/key.pem" -out "$temp/cert.pem" 2>/dev/null
chmod 0444 "$temp/key.pem" "$temp/login_otp_hmac_key"  # synthetic fixture only
docker run -d --pull=never --rm --name "$pg" --label "sbam.rehearsal=$tag" --memory 256m --memory-swap 256m --network "$net" \
  --network-alias fixture-db -p 127.0.0.1::5432 --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_PASSWORD=synthetic-test-only postgres:16.15-alpine >/dev/null
docker run -d --pull=never --rm --name "$mail" --label "sbam.rehearsal=$tag" --memory 128m --memory-swap 128m --network "$net" \
  --network-alias fixture-mail -p 127.0.0.1::8025 axllent/mailpit:v1.30 >/dev/null
for i in $(seq 1 30); do
  if docker exec "$pg" pg_isready -U postgres >/dev/null 2>&1; then break; fi
  if [ "$i" -eq 30 ]; then echo 'Fixture database did not become ready' >&2; exit 1; fi
  sleep 1
done
docker run -d --pull=never --name "$kc" --label "sbam.rehearsal=$tag" --memory 1024m --memory-swap 1024m \
  -e JAVA_OPTS_KC_HEAP="-Xms128m -Xmx512m" --network "$net" -p 127.0.0.1::8443 \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=fixture-operator -e KC_BOOTSTRAP_ADMIN_PASSWORD=synthetic-test-only \
  -e KC_DB_URL=jdbc:postgresql://fixture-db:5432/postgres \
  -e KC_DB_USERNAME=postgres -e KC_DB_PASSWORD=synthetic-test-only \
  -v "$temp/otp-drill-realm.json:/opt/keycloak/data/import/otp-drill-realm.json:ro" \
  -v "$temp/login_otp_hmac_key:/run/secrets/login_otp_hmac_key:ro" \
  -v "$temp/cert.pem:/run/fixture-cert.pem:ro" -v "$temp/key.pem:/run/fixture-key.pem:ro" \
  "$image" start --optimized --hostname-strict=false --import-realm \
  --https-certificate-file=/run/fixture-cert.pem --https-certificate-key-file=/run/fixture-key.pem >/dev/null
export BAM_TEST_PORT=$(docker port "$pg" 5432/tcp | head -1 | cut -d: -f2)
export BAM_KC_PORT=$(docker port "$kc" 8443/tcp | head -1 | cut -d: -f2)
export BAM_KC_CERT="$temp/cert.pem"
export BAM_MAIL_PORT=$(docker port "$mail" 8025/tcp | head -1 | cut -d: -f2)
"$python_bin" login-rehearsal.py verify || { docker logs --tail 35 "$kc" >&2; exit 1; }
