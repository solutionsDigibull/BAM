# OpenBao host prerequisite

This component supplies a service/configuration and a read-only readiness gate. It
has not enabled a service on the shared laptop. Complete application boot/rotation
and a disposable Debian 13 cold-boot/restore rehearsal remain issue 1346 acceptance.
The authentication demo and the application Compose files are unaffected.

## What goes where

Use OpenBao 2.7.3 for this reviewed configuration. It contains the published
2.7.x security fixes; the readiness gate deliberately refuses 2.7.0. Review a new
patch release and its artifact identity before changing this exact pin. The executable is
`/usr/local/bin/bao`; its independently approved SHA256 is the only text in
`/etc/openbao/bao.sha256`. The readiness gate also verifies that the running
executable is this installed file. A version string alone is not artifact identity.

Download the matching architecture archive from the [official 2.7.3 release](https://github.com/openbao/openbao/releases/tag/v2.7.3).
For Debian amd64 its name is `openbao_2.7.3_linux_amd64.tar.gz`; the release includes
`checksums.txt`, its detached signature and the release signing public key. Verify
the signature against the independently trusted OpenBao signing identity, then the
archive against the signed checksums **before extracting or executing** it. Merely
downloading a public key next to an archive does not independently establish trust.
Retain the approved artifact, signing evidence, architecture and digest with the
release record. Public Linux amd64 2.7.3 verification evidence:

- Signed archive SHA256: `131df9a21cf3dd2dff47107110b369c9974cbdaa482bcbc723b81b3403c68ecd`.
- Extracted `bao` SHA256: `3bc86bbae4adaa1c79bb84670a09d4add3a4a4533d8f7eae95e23127a64a6ff8`.
- Official primary signing-key fingerprint: `66D1 5FDD 8728 7219 C8E1 5478 D200 CD70 2853 E6D0`.

The GPG signature and official website/release key equality were checked; the binary
was not executed or installed. Operator signing-identity approval remains required.
This slice does not claim a tested Debian package installation;
using the archive avoids a package post-install script starting an unconfigured unit.

On a disposable Debian 13 acceptance machine, use a dedicated system user/group
`openbao` without interactive login. Install the verified executable root:root 0755,
configuration root:openbao 0640, and the service root:root 0644. Every parent directory
must be root-owned and not writable by group/others. Install the two Python hosting
modules `openbao_host.py` and the merged `openbao_runtime.py` together in a root-owned
`/opt/sbam/hosting` directory. They need only the system Python3 standard library.
Do not copy the repository's development environment or any AppRole secrets here.

Install `compose/hosting/openbao.hcl` as `/etc/openbao/openbao.hcl`. The gate pins its
complete hash; changes require reviewed configuration and a gate update together.
The API and cluster listeners bind only127.0.0.1. Provide the server certificate at
`/etc/openbao/tls/server.crt` and key at `/etc/openbao/tls/server.key`, owned
root:openbao 0640 with protected parent directories. The certificate must have an IP
SAN for127.0.0.1; install its issuing CA in the host's approved trust store. Never
use an insecure TLS flag. The private key is created and delivered by the authorized
operator, never printed or passed in command arguments.

The service creates persistent `/var/lib/openbao` with 0700 permissions for encrypted
Raft data. It caps this daemon at1 GiB (`MemoryHigh=768M`, `MemoryMax=1G`), uses
`MemorySwapMax=0` and disables core dumps for this daemon only;
it does not disable host swap. There is deliberately no service health post-start
command: a newly started sealed daemon must stay available for operator unseal.
`systemctl is-active` alone therefore does not mean it is ready for the application.
No application container is started by this service.

## Ordered operator steps

These are acceptance steps, not evidence that installation or boot already passed.
Use a disposable Debian 13 VM first; do not run them on the shared Arch laptop.

1. Verify the OS/architecture, signed archive, TLS identity, dedicated user, file
   ownership and persistent storage described above. Record the verified binary
   digest in `/etc/openbao/bao.sha256` as 64 lowercase hex characters plus a newline.
2. Inspect the installed unit before enabling it:
   `systemd-analyze verify /etc/systemd/system/openbao.service`.
   After authorized installation, reload systemd and start only `openbao.service`.
   Enabling it for subsequent boots is a separate recorded operator action.
3. On a new empty store, initialize once with the official interactive operator
   procedure. Deliver recovery/unseal shares to their separate authorized custodians.
   Keep them away from the daemon, application stack and logs. Do not repeat init on
   a recovered store; do not place an initial root token in any application unit.
4. Unseal with the authorized quorum using interactive input. After restart the
   daemon is sealed again; AppRole does not unseal it. Automatic unseal is outside
   this single-host operator-assisted design.
5. Run `sudo python3 /opt/sbam/hosting/openbao_host.py`. It returns only a fixed error
   or `OPENBAO_HOST_READY`. It verifies active daemon ownership, exact command and
   process identity, executable/configuration pins, actual cgroup-v2 swap maximum
   and current usage both zero, then normal HTTPS health with no redirects/proxy.
   Only initialized/unsealed/active 2.7.3 passes. Missing controls fail closed.
6. Separately provision the reviewed scoped AppRole/runtime bundle from
   [openbao-boot.md](openbao-boot.md). Revoke the bootstrap administrative token via
   the approved operator procedure once setup is complete. The recurring reader
   does not receive root/unseal credentials. Do not enable an incomplete stack unit.

A sealed/uninitialized/standby daemon fails the gate. A checksum mismatch requires
an artifact/configuration review; do not rewrite the expected digest just to pass.
Missing swap controls require cgroup/systemd support, not host-wide swap changes.
Keep raw server responses and private logs out of tickets and terminal recordings.

Before go-live, parent 1346 must still exercise Debian cold boot, TLS failures, sealed
restart/outage/unseal recovery, verified Raft snapshot/restore, actual reader access,
consumer heap swap protection, secret rotation and downstream authentication. A
single Raft node is one failure domain and is not a high-availability deployment.

Sources: [official installation](https://openbao.org/docs/install/),
[health status semantics](https://openbao.org/docs/api/system/health/),
[pinned upstream service](https://github.com/openbao/openbao/blob/v2.7.3/.release/linux/package/usr/lib/systemd/system/openbao.service).
