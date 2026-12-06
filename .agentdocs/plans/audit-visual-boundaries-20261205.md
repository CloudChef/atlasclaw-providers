# Visual interruption and preparation diagnostics repair

Approved: user requests Luna implementation, root review and independent validation, then deployment to 192.168.12.153. No new model calls/limits or model configuration changes are required to verify these local failure boundaries.

## Design and tasks

1. Luna implements both related repairs in the provider. Preserve current RBAC, per-document snapshot paths, prompt/image/model identity checks and response hash checks.
2. Use a per-attempt OS advisory lock held by the visual writer for its entire lifetime. It must release automatically on abrupt process exit, support Windows and Linux, and use standard libraries. Recovery may finalize a prior `running` manifest only when its writer lock protocol exists and the lock is successfully acquired nonblockingly. A live locked attempt remains untouched. Do not infer death from elapsed time. Preserve validated complete groups; mark unfinished groups/pages interrupted with explicit diagnostics. Keep historical files for traceability. Legacy manifests without writer-liveness evidence remain conservative.
3. Initialize visual/material-image diagnostics before file opening, image reads, prompt construction and page-marker checks. Persist safe preparation codes, source identifiers and expected/missing/duplicate/invalid page details. Never store arbitrary exception bodies, secret paths, keys or model text in diagnostic fields. Existing private response artifacts remain available. The report formatter must explain local preparation failures instead of attributing them to the model.
4. Root reviews diffs and invokes independent real-process interruption: complete one group, kill the fixture worker, retry with unchanged identities, and require the successful group to be reused. Also verify a live writer cannot be recovered, malformed/tampered responses cannot be reused, cancellation and normal retry remain correct, and missing-image/invalid-PDF/page-marker failures produce manifests and specific report reasons before model calls.
5. Run focused and broader provider regression. Compare exact production baseline, package only reviewed files, deploy with no active audits and atomic backup/restart, verify hashes and HTTP endpoints. Recheck behavior against deployed source in isolated temporary directories; do not interrupt production jobs.

## Scope and authority

The user assigned root review and authorized deployment; no additional approval is needed. Existing dirty worktrees must be preserved. User-facing report language belongs in resources. Do not commit, merge, alter models, modify customer files or re-run entire customer audits merely to test these local recovery boundaries.

## Status

- Implementation: completed by Luna; root review corrections incorporated.
- Root review and independent reproduction: passed on Windows and Linux, including real process termination, live-writer exclusion, pre-model preparation failures, and complete 300-page diagnostics. Final provider regression: 1028 passed, 2 known baseline cases deselected.
- Deployment and deployed-source verification: completed on 192.168.12.153 at 2026-12-05 11:58 Asia/Shanghai. Exact three-file provider delta; 216 source/configuration hashes verified, seven HTTP checks passed, and deployed-code interruption probe passed.
- Acceptance record: [root review](../reviews/audit-visual-boundaries-20261205-review.md).
