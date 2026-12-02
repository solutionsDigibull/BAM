# 0051 — Coherent Vault runtime delivery

- Status: Proposed
- Date: 2026-12-02
- Related: #1345, #1348, #1346; TD §20.

## Context
Independent secrets/settings reads can mix generations. The lab HTTP client forwarded its token on redirects, and publication cleanup could delete an already published generation. Complete boot and rotation need a reviewable delivery boundary.

## Decision
Read one KV-v2 `secret/data/bam/<environment>/runtime` document with schema_version 1, matching environment, secrets and settings. Validate exact approved inventories, bounded values, distinct approval/login keys and immutable snapshots. Keep release pins and deployment controls outside this document. Bind transport to a literal loopback origin, ignore proxies, reject redirects and require token revocation before returning a bundle. Use verified HTTPS when configured; plain loopback HTTP assumes a trusted host and is not remote transport security.

Separate the stdlib client (#1345), protected host publication (#1348), and complete stack/rotation wiring (#1346). The publisher loads protected credential files and pins a generation under an activation lock. The controller requires a host-visible noswap mount, recreates consumers and marks readiness only after verification. Process/consumer swap policy and upstream credential rotation remain explicit requirements of that wiring.

## Consequences
One KV version provides configuration coherence without a multi-document commit protocol. The old split-document lab data needs explicit migration; no fallback mixes layouts. The client library alone enables no service, writes no runtime generation and establishes no hosting GO decision. Invalid data, remote failures or failed revocation produce no successful bundle. Root/boot permissions and recovery tests follow before activation is enabled.
