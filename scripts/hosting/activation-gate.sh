#!/bin/sh
# Hold the original command until its owned host controller verifies runtime isolation.
set -eu
test "$#" -ge 3 || exit 78
control=$1
activation=$2
shift 2
case "$activation" in *[!0-9a-f]*|'') exit 78 ;; esac
test "${#activation}" -eq 32 || exit 78
umask 077
printf '%s\n' "$activation" > "$control/entered"
IFS= read -r decision < "$control/release" || exit 78
test "$decision" = "$activation" || exit 78
exec "$@"
