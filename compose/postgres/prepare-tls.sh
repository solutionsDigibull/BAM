#!/bin/sh
# Postgres TLS material for the deploy overlay. Run as part of the postgres container's entrypoint, as ROOT, before the
# image's docker-entrypoint.sh drops to the `postgres` user:
#   /bin/sh /sbam/prepare-tls.sh docker-entrypoint.sh postgres ...
#
# Why: the secret files are root:<secrets group> 0440 and the service gets that group through `group_add`, but the official
# image's entrypoint drops privileges with gosu, which resets the supplementary groups to the target user's own: the server
# (uid 70) would then be unable to read the certificate or key ("could not load server certificate file: Permission denied").
# Root reads the files here and hands the server its own 0600 copies on a tmpfs (nothing is written to the container layer).
set -eu
src=/run/secrets
dst=/run/postgres-tls
for f in postgres_tls_cert postgres_tls_key; do
  [ -r "$src/$f" ] || { echo "prepare-tls: $src/$f is missing or not readable by uid $(id -u)" >&2; exit 78; }
done
install -d -m 0700 -o postgres -g postgres "$dst"
install -m 0600 -o postgres -g postgres "$src/postgres_tls_cert" "$dst/server.crt"
install -m 0600 -o postgres -g postgres "$src/postgres_tls_key" "$dst/server.key"
exec "$@"
