#!/usr/bin/env python3
"""CI metrics for the node_exporter textfile collector (the same collector the CubeSandbox and backup metrics use)."""

import json
import os
import time

DATA = os.environ.get("CI_DATA_ROOT", "/srv/data/ci")
OUT = os.path.join(os.environ.get("CI_METRICS_DIR", "/srv/data/monitoring/textfile"), "sbam_ci.prom")


def main() -> None:
    lines = []

    def g(name: str, help_: str, value: float, kind: str = "gauge") -> None:
        lines.extend([f"# HELP {name} {help_}", f"# TYPE {name} {kind}", f"{name} {value}"])

    try:
        with open(os.path.join(DATA, "status", "status.json"), encoding="utf-8") as fh:
            st = json.load(fh)
        g("sbam_ci_controller_last_tick_timestamp_seconds", "Last controller loop", st["time"])
        g("sbam_ci_job_vms_running", "Job VMs running", st["running"])
        g("sbam_ci_admission_held", "1 when queued jobs are held by admission control", 1 if st.get("held") else 0)
        for name, value in sorted(st.get("counters", {}).items()):
            g(f"sbam_ci_{name}_total", f"CI counter {name}", value, "counter")
    except (OSError, ValueError, KeyError):
        g("sbam_ci_controller_last_tick_timestamp_seconds", "Last controller loop", 0)
    images = os.path.join(DATA, "images")
    try:
        cur = os.path.realpath(os.path.join(images, "current.qcow2"))
        g("sbam_ci_golden_image_age_seconds", "Age of the current golden image", time.time() - os.path.getmtime(cur))
    except OSError:
        g("sbam_ci_golden_image_age_seconds", "Age of the current golden image", -1)
    st = os.statvfs(DATA)
    g("sbam_ci_data_free_bytes", "Free bytes under CI_DATA_ROOT", st.f_bavail * st.f_frsize)
    jobs = os.path.join(DATA, "jobs")
    g("sbam_ci_job_dirs", "Job directories present (orphans if > running VMs)", len(os.listdir(jobs)) if os.path.isdir(jobs) else 0)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.replace(tmp, OUT)


if __name__ == "__main__":
    main()
