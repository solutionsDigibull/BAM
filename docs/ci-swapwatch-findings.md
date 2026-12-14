# swapwatch: findings

Read-only instrumentation (`ops/capacity/swapwatch.sh`; transient unit `swapwatch`, 24 h cap from 2026-12-05 10:57 IST, log `/srv/data/ci/logs/swapwatch.log`, root-owned and not published). It logs only when swap-out grows by 8 MiB or swap-in by 64 MiB within an interval; it changes nothing. Harvest: copy the log (`sudo cat`) and run `python3 -I ops/capacity/swapwatch-report.py <copy>`.

## Interim (2026-12-05 14:35 IST, about 3.6 h into the window)
* 3 events, all within 11 seconds (05:54 UTC), total swap-out 346 MiB (largest 290 MiB), swap-in 0 MiB.
* **No CI VM was running at any event** (0 of 3). CI was idle for the whole interval.
* Memory pressure at the events was negligible (PSI some avg10 0.8 %); the page cache was 32 GiB.
* Pages swapped belong to idle processes: a developer-VM QEMU process (about 1.4 GiB in swap), a Node server (1.3 GiB) and a JVM. Swap in use stayed about 6.7 GiB of 49 GiB; free memory about 32 GiB.
* Reading: the host swaps cold anonymous pages of long-lived, idle guests/servers when the page cache grows; this is normal kernel behaviour at the current swappiness and is not caused by CI. The earlier concern (swap growth during job bursts) is **not reproduced**; a CI-triggered case would show as an event with `ci_vms > 0`.
* Not concluded: behaviour during real CI bursts (no job ran in the window). The final result needs the full window and ideally a window with the controller active.

## Final
Pending until 2026-12-06 11:00 IST. A one-shot task in the working session is scheduled for 11:07 IST; if it does not run, execute the harvest command above and replace this section. Decision rule: if any event shows `ci_vms > 0` together with a swap-out of more than 100 MiB, treat swap as a CI-burst risk and review `MemoryHigh` and the per-VM caps before raising concurrency above 2; otherwise no change.
