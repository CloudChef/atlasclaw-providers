# Audit flow exception fixes and performance — 2026-12-06

## Authorized scope

Close all three findings in `reviews/audit-flow-full-review-20261205.md`, implemented by Luna agents,
reviewed and verified by root, then deploy the reviewed delta to 192.168.12.153.
Preserve authorized rule/material snapshots, current 32 Core / 16 vision concurrency, evidence retention,
LLM-only business judgments and report publication on partial failure.

## Ownership and acceptance

1. Comparison delivery: recognize supported comparison declarations consistently with region parsing.
   Both issue and reference images must be present and annotated; incomplete comparison evidence cannot
   be confirmed. Test nonhistoric rule numbers, alternative field spelling and malformed/missing regions.
2. Planner: finalize failures without aborting summary; preserve successful project sources and explicit
   failed cross-review scopes. Cancellation still cancels. Test provider exceptions, timeout and empty
   replies, and verify incomplete scopes cannot silently become PASS.
3. Early index failure: persist a complete page/rule/material coverage ledger plus workflow stage status;
   distinguish successful vision from unsubmitted semantic audit. Do not add a second index call.
4. Performance: measure before/after, remove redundant end-of-request persistence while retaining durable
   pre-request and terminal checkpoints. Examine material loading and screenshot overhead; change only
   demonstrated safe work, without reducing coverage or imposing additional model limits.

## Root validation and rollout

- Review each delta against saved pre-edit bytes; correct implementation gaps before acceptance.
- Run targeted regressions and the three independent previous reproductions with updated expectations.
- Test real image capture/DOCX output, deterministic planner/coverage error paths, and visual crash recovery.
- Snapshot deployed source and config/model fingerprints read-only. Build only approved file changes.
- Validate staged code on Linux; reject stale deployment baselines or active audits before restart.
- Backup, atomically replace the reviewed delta, restart and verify deployed hashes, health, existing
  report preview/download, unchanged configuration and Linux acceptance on deployed code.
- Report measured local overhead separately from cloud model latency. Do not claim globally optimal
  runtime or a customer-document speedup from deterministic tests.
