# Visual recovery and retry plan

## Approved scope

Fix lost successful page-group evidence on sibling failure; persist actionable safe failure diagnostics; wire authenticated partial visual reuse into explicit same-document retry; report partial/failure progress accurately. Verify locally and in isolated AtlasClaw, deploy reviewed deltas to 192.168.12.153, then review the full execution path again. Business conclusions remain LLM-owned. No new model limits or configuration changes.

## Contracts and task ownership

1. Core runtime task owns `provider_http_runtime.py`, its tests, and runtime contract documentation. Add authenticated `visual_cache_identity(skill_id=...)` to the narrow context. Return an opaque digest based on actual selected token credential fingerprint, model/settings/runtime version and actor/provider/skill identity; never return secrets. A successful `run_visual` stays string-compatible and carries actual-call `cache_identity` metadata. Failure diagnostics retain safe code/status/cause chain/finish reason and response metadata, never response/prompt/reasoning bodies. No business logic in Core.
2. Visual skill task owns `audit_visual.py` and focused tests. Add `visual_cache_identity` async callback and `visual_cache_context` string parameters. Cache manifests bind wrapper/system context plus actual model identity and require group response hash, prompt/image identity, page membership and successful format validation. Allow complete groups within failed historical attempts. Reuse only with current authorized identity matching actual cached call identity. Expose `load_completed_visual_results(output_dir)` to safely load manifest-declared validated successes. Keep existing all-groups success return/partial-failure exception contract compatible. Persist structured safe diagnostics at attempt/group/aggregate levels.
3. Integration task owns `run_document_audit.py`, `api/audit_service.py`, report/progress templates and integration tests. On partial failure consume only manifest-validated complete groups, preserve exact page coverage/failure reasons, do not import unvalidated raws as trusted evidence. Wire prior visual directory only for explicit authenticated `retry_snapshot_id`, confined to same user/document directory, after existing material/RBAC checks. Carry Core string metadata through callbacks. Hash source-pagination wrapper and system prompt into visual_cache_context. Pass identity callback through to visual skill. Correct failure/partial/completed progress labels without suppressing report delivery.
4. Root reviews each diff, runs focused/combined tests and adversarial failure/retry checks, validates actual AtlasClaw entry path using isolated inputs, pins exact file hashes, deploys with backup/no active audits/config protection and smoke checks. Root performs end-to-end code/coverage/evidence review after deployment.

## Acceptance

- One of two groups fails: successful page text/locations reach downstream LLM material; failed pages remain explicit and cannot be silently marked checked.
- Attempt and group diagnostics distinguish timeout, incomplete output, upstream HTTP errors and Agent validation failures; no secrets or response bodies leak.
- Authenticated retry resubmits failed groups only if successful group inputs/model/context remain identical; changed rules, images, wrapper, system prompt, model/settings, tampered response/hash/path or revoked authorization invalidate or reject reuse appropriately.
- Cancellation preserves completed records and cancellation semantics. Empty/invalid/raw corrective answers are not promoted as evidence.
- Progress cannot claim complete visual review after partial/total failure. Reports still publish with clear unresolved limitations.

## Review boundaries

Existing worktrees contain earlier uncommitted work. Preserve it. Deployment uses only reviewed deltas; deployed Core is newer than local Core, so port Core changes onto exact deployed source instead of overwriting with an older whole file. Historical failed group did not reproduce in isolated replay; do not claim its original subtype has been determined.

## Interface conflict review

| Tasks | Producer / consumer | Ruling |
| --- | --- | --- |
| Core / integration | String-compatible actual-call cache identity / preserved callback return | Preserve subclass metadata, avoid unconditional str conversion. |
| Skill / integration | Async identity callback and wrapper hash / cache validity | Missing Core identity disables reuse, never weakens authorization. |
| Skill / integration | Manifest validated complete groups / partial evidence assembly | Read only validated completed response paths and require hashes. |
| Core | Diagnostics / confidentiality | Keep safe structured causes and categories, exclude arbitrary SDK bodies. |
| Skill | Partial failure / cancellation | Keep failed/cancelled status visible; successes remain available. |
| Integration | Retry / current authorization | Existing frozen-material checks precede any cache use. |
