#!/usr/bin/env bash
# Consistent backup of the encrypted secrets volume (LUKS2 container holding OpenBao), without stopping OpenBao and without
# ever writing plaintext: the ENCRYPTED block device is copied, so a restore still needs the passphrase (which this script
# never sees) and a stolen backup is as safe as the live disk.
#
#   sudo ops/backup/vault-backup.sh
#
# 1. fsfreeze the mounted filesystem (writers wait; milliseconds)  2. LVM snapshot of the logical volume under the LUKS layer
# 3. thaw  4. stream the snapshot into the restic repository of backup.env (tag vault-lv), hashing on the way  5. read it back and
# compare the hash  6. drop the snapshot. The snapshot is crash-consistent (what a power cut would leave), which OpenBao's storage
# is built to recover from. Needs free extents in the volume group for the copy-on-write area (SNAP_SIZE, default 1G).
# Restore: restic dump <snapshot> sbam_secure.img | dd of=<new LV> ; cryptsetup open ; mount ; start OpenBao (needs the passphrase).
set -euo pipefail
. /etc/sbam/backup.env
S=/etc/sbam/secrets
RESTIC="restic/restic:0.19.1@sha256:136600b6ff6843d61d355f7f71f460a166429f35de6fd11b568fece3c9a4d510"
MNT="${VAULT_MOUNT:-/srv/sbam-secure}"; VG="${VAULT_VG:-DigiBullServer1-vg}"; LV="${VAULT_LV:-sbam_secure}"
SNAP="${LV}_backup"; SNAP_SIZE="${SNAP_SIZE:-1G}"
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
findmnt -rn "$MNT" >/dev/null || { echo "vault-backup: $MNT is not mounted (locked): nothing to back up" >&2; exit 1; }
lvs "$VG/$SNAP" >/dev/null 2>&1 && { echo "vault-backup: stale snapshot $VG/$SNAP exists: remove it (lvremove) after checking no copy is running" >&2; exit 1; }
thawed=0; cleanup() { [ "$thawed" = 1 ] || fsfreeze -u "$MNT" 2>/dev/null || true; lvs "$VG/$SNAP" >/dev/null 2>&1 && lvremove -f "$VG/$SNAP" >/dev/null; }
trap cleanup EXIT
sync
fsfreeze -f "$MNT"
lvcreate -s -n "$SNAP" -L "$SNAP_SIZE" "$VG/$LV" >/dev/null
fsfreeze -u "$MNT"; thawed=1
echo "snapshot taken; filesystem thawed"
restic() { docker run --rm -i -v "$S/backup_repo_password:/run/p:ro" -v "$BACKUP_CACERT:/run/ca:ro" \
  -e RESTIC_REPOSITORY="rest:https://$BACKUP_HOST/$BACKUP_USER/" -e RESTIC_PASSWORD_FILE=/run/p -e RESTIC_REST_USERNAME="$BACKUP_USER" \
  -e RESTIC_REST_PASSWORD="$(cat "$S/backup_rest_password")" -e RESTIC_HOST="sbam-dev" "$RESTIC" --cacert /run/ca "$@"; }
want="$(dd if="/dev/$VG/$SNAP" bs=4M status=none | sha256sum | cut -d' ' -f1)"
dd if="/dev/$VG/$SNAP" bs=4M status=none | restic backup --quiet --stdin --stdin-filename sbam_secure.img --tag vault-lv
got="$(restic dump --tag vault-lv latest sbam_secure.img | sha256sum | cut -d' ' -f1)"
[ "$want" = "$got" ] || { echo "vault-backup: HASH MISMATCH read back from the repository" >&2; exit 1; }
echo "vault-backup: encrypted volume image stored and verified (sha256 ${want:0:16}...)"
