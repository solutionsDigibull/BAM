"""The CubeSandbox template build this worker expects (#122, ADR 0023, decision 4).

The alias `sbam-rt-<56 hex>` and `/etc/sbam-runtime` pin the skill-runtime image. They say nothing
about the rest of the template: the in-VM harness in /opt/sbam/harness, the pinned `envd`/`tini`
base and the template Dockerfile. `scripts/sandbox_template_hash.py` hashes those, and
`scripts/sandbox-template.sh` writes the hash to `/etc/sbam-template` in the template. The adapter
reads that file in every new VM and refuses one that differs from `TEMPLATE_BUILD_HASH`, or has no
file at all (a template built before #122): `TEMPLATE_DIGEST_MISMATCH`, an infrastructure error that
never spends a correction. The cure is always the same: run `scripts/sandbox-template.sh` on the
host.

The worker image does not carry the harness or the Dockerfile, so the value is a generated constant.
Regenerate it with `python scripts/sandbox_template_hash.py update` after changing any of them;
`tests/unit/test_122_template_build_hash.py` fails until it is.
"""

from typing import Final

TEMPLATE_HASH_PATH: Final = "/etc/sbam-template"
TEMPLATE_BUILD_HASH: Final = (
    "sha256:180a2057162dd2637c5cd096baab566253f0bd3cf5f37217b5aa4eb24b69da38"
)
