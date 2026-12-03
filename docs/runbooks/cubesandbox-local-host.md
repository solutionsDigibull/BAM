# CubeSandbox on this server (local KVM guest)

One local host runs CubeSandbox inside a KVM guest and builds the sandbox template for the pinned
`skill-runtime` image inside that guest. The entry point is `scripts/cubesandbox-host.sh`; a systemd
timer runs its `ensure` command every 15 minutes. Settings are in `ops/cubesandbox/cubesandbox.env.example`.
This is the dev-env design proven by [docs/spikes/cubesandbox.md](../spikes/cubesandbox.md). It is
**not** a production deployment (the upstream dev-env says so too). Certifying runs stay on
`SANDBOX_MODE=CUBESANDBOX`; see [sandbox-host.md](sandbox-host.md) for the worker side.

## What `ensure` does, in order

| Step | Runs when | Idempotent check |
|---|---|---|
| start | guest not running | QEMU pidfile alive and its command line names the guest disk |
| wait ssh, CubeAPI | after start | `GET /health` on the loopback port answers `"status":"ok"` |
| install | `cubemastercli` absent in guest | `command -v cubemastercli` in guest |
| template | runtime image id or build hash changed | `$CUBE_HOST_ROOT/state/template.env` matches, and the alias is READY in guest |

`ensure` never kills QEMU and never force-removes a template. A template rebuild moves the alias only after
`sandbox-template.sh` succeeds (the existing WG-1 behaviour).

## One-time setup

1. **Upstream checkout and guest disk.** Clone `TencentCloud/CubeSandbox` to
   `~/cubesandbox-host/src/CubeSandbox` and record its commit. Then, from `dev-env/`, run
   `WORK_DIR=/srv/data/cubesandbox/.workdir ./create_vm.sh` once (about 10 min, downloads the OpenCloudOS 9.6 image).
2. **Runtime image.** `make runtime-registry` in the BAM checkout builds `skill-runtime:local`.
   The template step needs only the image. Registering it in the API database (the `--activate` step of that
   target) is a separate step for real runs.
3. **Config.** `sudo install -m 0640 ops/cubesandbox/cubesandbox.env.example /etc/digibull/cubesandbox.env`,
   then edit it. Set `CUBE_GUEST_PASSWORD` for the bootstrap login only.
4. **Bootstrap, then first ensure.** `scripts/cubesandbox-host.sh start`, then `scripts/cubesandbox-host.sh bootstrap`
   (installs the host's dedicated key, `~/.ssh/cubesandbox_guest_ed25519`, into the guest; the password is used once),
   then `scripts/cubesandbox-host.sh ensure`. The first install downloads the CubeSandbox release and takes a long time.
5. **Timer.** `sudo cp ops/cubesandbox/cubesandbox-host.{service,timer} /etc/systemd/system/`,
   `sudo systemctl daemon-reload`, `sudo systemctl enable --now cubesandbox-host.timer`.
6. **Hardening after bootstrap.** Disable password auth in the guest's sshd, and change the dev-env password.

## Daily use

- `scripts/cubesandbox-host.sh status`: read-only. Exit 0 means guest, ssh, CubeAPI and template are all good.
- `journalctl -u cubesandbox-host.service -n 100`: what the last ensure did.
- `scripts/cubesandbox-host.sh stop`: clean `poweroff` of the guest. Wait for it; do not kill QEMU.

## Decisions the owner still has to make

1. **Bind address.** The default is `127.0.0.1`, so only this server can reach CubeAPI. The BAM worker runs in
   a container and reaches the host through the docker bridge gateway. To let it reach CubeAPI, set
   `CUBE_BIND_ADDR` to that gateway address. This exposes CubeAPI to other containers on that bridge, so it needs
   a firewall rule (nftables default-deny is in place on this host) and a sign-off.
2. **Pinned install.** `online-install.sh` in the checkout resolves the latest CubeSandbox release at install
   time. For a reproducible host, pin the release, which the installer does not currently accept as an argument.
3. **Egress evidence.** Certifying runs need the host collector `compose/sandbox-host/egress_collector.py` (WG-14, #762)
   writing `SANDBOX_EGRESS_LOG_PATH`. Its access-log field names are a documented guess until checked against a real
   CubeEgress line on this host (its own `ponytail` note). It is not yet started by `ensure`; this host is not
   certification-ready until it is (see the WG-14 test cases).

## Failure table

| Symptom | Look at |
|---|---|
| `guest DOWN` | `$CUBE_HOST_ROOT/.workdir/qemu.pid`, `$CUBE_HOST_ROOT/.workdir/qemu-serial.log`; `/dev/kvm` access |
| `ssh no key` | `bootstrap` again, or the guest was recreated (its host key changed: delete `state/known_hosts`) |
| `cubeapi not answering` after start | guest `systemctl --failed` and `cube-sandbox*` units (the spike saw about 40 s to healthy) |
| `template not current` | `ensure` (or `template`) builds it; check the `sandbox-template.sh` output in the journal |
| `/etc/digibull` env not read | the unit sets `CUBESANDBOX_ENV`; the script falls back to defaults silently when the file is unreadable, so check `status` |
