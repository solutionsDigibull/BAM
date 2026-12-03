# Live reader verification

`consumer_runtime.check_reader` is a read-only Linux Docker-host check for a
**running** selected reader. The activation controller must hold its lock, obtain
trusted `ConsumerPlan` and final secret-target bindings, establish an absolute
monotonic deadline, and provide the exact container ID/project/activation identity.
It never discovers arbitrary containers, starts/stops/executes an application, or
reads secret files. The formatted inspect request selects only required metadata and excludes process
environment, commands and health log bodies. Raw output/errors
are not diagnostics. The local CLI has a 3-second-or-remaining-time deadline and a
post-capture 1MiB response-size check; this is not an untrusted-stream memory bound.

The controller must add `org.sbam.activation` (32 hex activation ID) and
`org.sbam.generation` (immutable generation path) labels before recreation. The
checker also requires Compose project/service labels and refuses one-off CLI
containers, stopped/restarting readers, image-reference/ID mismatch, unsafe secret
mounts, missing reader group and inconsistent configured/kernel memory limits.
Individual secret targets must be files directly below `/run/secrets`; a full
generation/settings mount is refused. The controller must validate the complete
resolved model and provenance separately, including all nonsecret mounts.

Verification uses the regular root-owned local daemon socket explicitly, then its
host PID and unified cgroup-v2 files. Actual `memory.max` must equal the approved
positive byte ceiling; `memory.swap.max` and `memory.swap.current` must both be 0.
The live process must be non-root with the reader group. Image/PID/critical metadata
and process start identity are checked again before success. Rootless/remote
Docker, Docker Desktop PID namespaces, missing kernel controls or permission
failures cannot be treated as equivalent host proof and fail closed.

This does not establish whole-project readiness, health, network isolation, actual
non-root file access, safe one-shot-job execution, rotation, retention or cleanup.
Finished migration/init jobs need their own lifecycle evidence; they must not be
silently skipped and counted as verified live readers. Complete boot acceptance
remains issue 1346. Unit tests are synthetic and start no service; an owned bounded
container probe is separately coordinated before a real-runtime claim.
