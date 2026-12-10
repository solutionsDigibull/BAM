#!/usr/bin/env bash
# Isolated, disposable PostgreSQL for the security-critical suites that CI used to skip (audit
# 2026-12-07, 221 tests). The suites refuse any database that is not an OWNED Unix-socket fixture
# carrying the marker settings below, so a shared or real database can never be used by accident.
#
#   scripts/ci/pg_security_fixture.sh up [DIR]     start the container, create databases and markers,
#                                                  write DIR/env (default /tmp/bam-pg-security)
#   scripts/ci/pg_security_fixture.sh down [DIR]   remove the container and DIR
#   . DIR/env                                      export the DSNs the suites read
#
# The suites pin the exact socket paths below (their guard refuses any other), so the fixture
# creates them: /tmp/bam-q-9adc59-socket and the links /tmp/bam-inbox-9adc59-socket and
# /tmp/bam-terminal-9adc59-socket.
#
# Resource-aware: one container, 1 GiB, 3 CPUs, `fsync=off` (disposable). Never touches another
# container. Requires only docker.
set -euo pipefail
cmd="${1:-}"; dir="${2:-/tmp/bam-pg-security}"
sock="${PG_SOCKET_DIR:-/tmp/bam-q-9adc59-socket}"; inbox="${PG_INBOX_SOCKET:-/tmp/bam-inbox-9adc59-socket}"; terminal="${PG_TERMINAL_SOCKET:-/tmp/bam-terminal-9adc59-socket}"
name="${PG_FIXTURE_NAME:-bam-pg-security-fixture}"
image="postgres:16.15-alpine@sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea"
marker="owned-9adc59"   # the literal the suites check; it is a guard, not a secret
# Stop gracefully (Postgres removes its own socket), then clean leftovers with the same image: the
# socket files belong to the container's postgres user in a sticky directory.
teardown() {
  docker stop -t 15 "$name" >/dev/null 2>&1 || true
  docker rm -fv "$name" >/dev/null 2>&1 || true
  if [ -d "$sock" ] && [ -n "$(ls -A "$sock" 2>/dev/null)" ]; then
    docker run --rm --entrypoint sh -v "$sock:/s" "$image" -c 'rm -rf /s/.s.PGSQL.* /s/* 2>/dev/null' || true
  fi
  rm -rf "$dir" "$inbox" "$terminal"  # the socket directory itself may belong to the container user: keep it
}
# Concurrency: the container, DIR, the pinned sockets and the cluster-wide roles the suites create
# (bam_guard_owner ...) are SHARED by name, so two runs at once corrupt each other (a teardown kills the
# other's database; the suites' own role guards then fail). `up`/`down` therefore refuse while a gate
# holds the lock (the gate exports PG_FIXTURE_LOCK_HELD after taking it itself).
lock="${PG_FIXTURE_LOCK:-/tmp/bam-pg-security.lock}"
if [ "${PG_FIXTURE_LOCK_HELD:-}" != "1" ] && [ "$cmd" != "" ]; then
  exec 8>"$lock"
  flock -n 8 || { echo "another PG gate holds $lock; wait for it or run it yourself" >&2; exit 75; }
fi
case "$cmd" in
up)
  command -v docker >/dev/null || { echo "docker is required" >&2; exit 1; }
  teardown; mkdir -p "$dir" "$sock"; chmod 0777 "$sock" 2>/dev/null || true
  # --network none: the fixture is reached only through the mounted Unix socket (never TCP), so it needs
  # no container networking. Isolating it also avoids host bridge/veth setup (unsupported on some kernels).
  docker run -d --name "$name" --network none --memory 1g --cpus 3 \
    -e POSTGRES_USER=harness_owner -e POSTGRES_DB=labcontrol -e POSTGRES_HOST_AUTH_METHOD=trust \
    -v "$sock:/var/run/postgresql" "$image" \
    -c fsync=off -c synchronous_commit=off -c full_page_writes=off -c max_connections=200 >/dev/null
  for _ in $(seq 1 60); do
    [ -S "$sock/.s.PGSQL.5432" ] && docker exec "$name" pg_isready -q -U harness_owner -d labcontrol && break
    sleep 1
  done
  docker exec "$name" pg_isready -q -U harness_owner -d labcontrol || { echo "fixture did not start" >&2; exit 1; }
  psql_() { docker exec "$name" psql -v ON_ERROR_STOP=1 -q -U harness_owner "$@"; }
  psql_ -d labcontrol -c "ALTER DATABASE labcontrol SET bam.fixed_login_fixture='$marker'" \
    -c "CREATE ROLE sbam_app NOLOGIN NOSUPERUSER NOBYPASSRLS" \
    -c "CREATE DATABASE central_auth_bootstrap" -c "CREATE DATABASE inbox_control" \
    -c "CREATE DATABASE terminal_control"
  psql_ -d postgres -c "ALTER DATABASE inbox_control SET bam.inbox_fixture='$marker'" \
    -c "ALTER DATABASE terminal_control SET bam.terminal_fixture='$marker'"
  ln -sfn "$sock" "$inbox"; ln -sfn "$sock" "$terminal"
  s="$sock"
  cat >"$dir/env" <<ENV
export BAM_FIXED_LOGIN_TEST_DSN="postgresql://harness_owner@/labcontrol?host=$s"
export SCHEMA_CHECK_TEST_DSN="\$BAM_FIXED_LOGIN_TEST_DSN" A30_TEST_PG_DSN="\$BAM_FIXED_LOGIN_TEST_DSN"
export CENTRAL_AUTH_TEST_URL="postgresql+psycopg://harness_owner@/central_auth_bootstrap?host=$s"
export CENTRAL_AUTH_DISPOSABLE_ACK=owned-synthetic
export IDENTITY_PERSISTENCE_TEST_URL="\$CENTRAL_AUTH_TEST_URL"
export BAM_INBOX_TEST_DSN="postgresql://harness_owner@/inbox_control?host=$inbox"
export BAM_TERMINAL_TEST_DSN="postgresql://harness_owner@/terminal_control?host=$terminal"
ENV
  echo "fixture up: . $dir/env" ;;
down)
  teardown; echo "fixture removed" ;;
*) echo "usage: $0 up|down [DIR]" >&2; exit 2 ;;
esac
