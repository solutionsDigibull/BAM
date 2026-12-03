#!/usr/bin/env bash
# Builds the CubeSandbox template for one skill-runtime digest and registers it under the alias
# `sbam-rt-<first 56 hex of the digest>` (WG-1, ADR 0023 decisions 4, 5 and 7, docs/runbooks/sandbox-host.md).
#
# Run it ON the CubeSandbox host (it needs `docker` with the runtime image, and `cubemastercli`), from a checkout:
#   scripts/sandbox-template.sh                       # the local skill-runtime:local image
#   scripts/sandbox-template.sh --runtime-image skill-runtime@sha256:<digest>
#   scripts/sandbox-template.sh --force               # rebuild and re-register
#
# Idempotent: it does nothing when a READY template carries the alias AND was built from this checkout's template
# build hash (scripts/sandbox_template_hash.py: the Dockerfile, the pinned base and the staged harness, #122).
# A template built from another hash, or before #122 (no hash recorded), is rebuilt and the alias moves.
# It reads no secrets and prints none. Needs docker, cubemastercli and python3.
set -euo pipefail

RUNTIME_IMAGE="${SKILL_RUNTIME_IMAGE:-skill-runtime:local}"
REGISTRY="${TEMPLATE_REGISTRY:-127.0.0.1:5000}"   # plain-HTTP registry the host's CubeMaster can pull from
CUBE_BASE_IMAGE="${CUBE_BASE_IMAGE:-}"            # empty keeps the digest pinned in the Dockerfile
CPU_MILLI="${TEMPLATE_CPU_MILLI:-1000}"           # the template, not the call, sets a VM's size (ADR 0023)
MEMORY_MB="${TEMPLATE_MEMORY_MB:-1024}"
WRITABLE_LAYER="${TEMPLATE_WRITABLE_LAYER:-1G}"
FORCE=0

while [ $# -gt 0 ]; do
  case "$1" in
    --runtime-image) RUNTIME_IMAGE="$2"; shift 2 ;;
    --registry) REGISTRY="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

need() { command -v "$1" >/dev/null 2>&1 || { echo "sandbox-template: $1 is required on this host" >&2; exit 1; }; }
PYTHON="${PYTHON:-python3}"
need docker; need cubemastercli; need "$PYTHON"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# The digest the manifests record: the registry digest of a pinned image, else the image id (a laptop build).
if [[ "$RUNTIME_IMAGE" == *@sha256:* ]]; then
  DIGEST="sha256:${RUNTIME_IMAGE##*@sha256:}"
else
  DIGEST="$(docker image inspect --format '{{.Id}}' "$RUNTIME_IMAGE")" \
    || { echo "sandbox-template: $RUNTIME_IMAGE is not on this host (docker load it, or build it with 'make runtime-registry')" >&2; exit 1; }
fi
HEX="${DIGEST#sha256:}"
[[ "$HEX" =~ ^[0-9a-f]{64}$ ]] || { echo "sandbox-template: not a sha256 digest: $DIGEST" >&2; exit 1; }
ALIAS="sbam-rt-${HEX:0:56}"   # 8 + 56 = 64, the host's alias limit; the in-VM check compares all 64 hex
# A channel (SBAM_TEMPLATE_CHANNEL, 1-12 lowercase letters/digits) keeps a build of this digest from other harness or
# worker code off hosted BAM's alias: sbam-rt-<channel>-<hex>. Same rule as sbam_contracts.sandbox.channel_alias.
CHANNEL="${SBAM_TEMPLATE_CHANNEL:-}"
if [ -n "$CHANNEL" ]; then
  [[ "$CHANNEL" =~ ^[a-z0-9]{1,12}$ ]] || { echo "sandbox-template: SBAM_TEMPLATE_CHANNEL must be 1-12 lowercase letters/digits" >&2; exit 1; }
  ALIAS="sbam-rt-${CHANNEL}-${HEX:0:$((56 - ${#CHANNEL} - 1))}"
fi

# The template build hash this checkout produces; the worker refuses a VM whose /etc/sbam-template differs.
HASH_ARGS=(hash)
[ -n "$CUBE_BASE_IMAGE" ] && HASH_ARGS+=(--base-image "$CUBE_BASE_IMAGE")
WANT="$("$PYTHON" -I "$ROOT/scripts/sandbox_template_hash.py" "${HASH_ARGS[@]}")"
WANT_HEX="${WANT#sha256:}"
[[ "$WANT_HEX" =~ ^[0-9a-f]{64}$ ]] || { echo "sandbox-template: bad template build hash: $WANT" >&2; exit 1; }
# Each build gets its own tag; REGISTERED is moved to the image the alias points at only after registration
# succeeded, so its label is the build hash of the alias's current template.
IMAGE="$REGISTRY/sbam/skill-runtime-vm:${CHANNEL:+$CHANNEL-}${HEX:0:56}-${WANT_HEX:0:56}"
REGISTERED="$REGISTRY/sbam/skill-runtime-vm:${CHANNEL:+$CHANNEL-}$HEX"

READY=0
if cubemastercli tpl list 2>/dev/null | awk -v a="$ALIAS" '$2==a && $3=="READY" {f=1} END {exit !f}'; then
  READY=1
fi
# Empty or "<no value>" for a template built before #122: the helper treats that as stale.
RECORDED="$(docker image inspect --format '{{ index .Config.Labels "org.sbam.template-hash" }}' "$REGISTERED" 2>/dev/null || true)"
DECISION="$("$PYTHON" -I "$ROOT/scripts/sandbox_template_hash.py" decide   --want "$WANT" --recorded "$RECORDED" --ready "$READY" --force "$FORCE")"
if [ "$DECISION" = "keep" ]; then
  echo "sandbox-template: $ALIAS is already READY with build hash $WANT (use --force to rebuild)"
  exit 0
fi

echo "sandbox-template: runtime digest $DIGEST"
echo "sandbox-template: build hash    $WANT"
echo "sandbox-template: alias         $ALIAS"
echo "sandbox-template: ${DECISION#build: } -> building"

# A small build context: only what the Dockerfile copies, not the whole checkout.
BUILD_ARGS=(--build-arg "RUNTIME_IMAGE=$RUNTIME_IMAGE" --build-arg "RUNTIME_DIGEST=$DIGEST"
            --build-arg "TEMPLATE_HASH=$WANT")
[ -n "$CUBE_BASE_IMAGE" ] && BUILD_ARGS+=(--build-arg "CUBE_BASE_IMAGE=$CUBE_BASE_IMAGE")
# The context is extracted to a directory first: a tar piped to `docker build -` fails when an entry's parent
# directory is not in the stream (compose/sandbox-runner is not listed, so harness/ cannot be created).
CTX="$(mktemp -d)"
trap 'rm -rf "$CTX"' EXIT
tar -C "$ROOT" --exclude='__pycache__' --exclude='*.pyc' -cf - \
    compose/docker/sandbox-template.Dockerfile \
    compose/sandbox-runner/harness \
    server/contracts/sbam_contracts \
    server/workers/sbam_workers \
  | tar -C "$CTX" -xf -
docker build -q -f "$CTX/compose/docker/sandbox-template.Dockerfile" "${BUILD_ARGS[@]}" -t "$IMAGE" "$CTX" >/dev/null
docker push -q "$IMAGE" >/dev/null

# `http://` makes CubeMaster pull from a plain-HTTP registry (the host's own, on loopback).
cubemastercli tpl create-from-image \
  --image "http://$IMAGE" \
  --alias "$ALIAS" \
  --writable-layer-size "$WRITABLE_LAYER" \
  --expose-port 49983 --probe 49983 --probe-path /health \
  --cpu "$CPU_MILLI" --memory "$MEMORY_MB"

# Only now: the alias points at this build, so the next run reads this build's hash back.
docker tag "$IMAGE" "$REGISTERED"
echo "sandbox-template: $ALIAS is registered (build hash $WANT)"
