# Role-selected audit rules

## Approved scope and design

2026-12-02: User approved explicit administrator-assigned material categories and role-scoped rules. Architectural/full lane: this changes rule execution and authorization, not only library visibility. The user approved implementation; no additional product approval is pending.

- Categories: audit_rules, test_standard, equipment_ledger, reference. Missing legacy metadata defaults to reference; never infer audit_rules from a filename, tag, or model output.
- Existing Core effective-role and provider-operation contracts remain authoritative. Library document ACLs apply to every category. Only library managers change categories. Existing tag permissions remain unchanged.
- Upload and toolbar Update expose category. Normal users see category but cannot edit it. Default selection and cross-page selection remain.
- A run requires at least one selected, authorized audit_rules document. No hidden built-in fallback. Empty, unavailable, or unparseable rule sources fail explicitly before model calls.
- Freeze document identities, categories, hashes, rule source identifiers and parsed checks. Multi-role access is the union of current grants. Retry revalidates current grants and audit-rule classification; old implicit-builtin snapshots require a fresh selection.
- Local parsing extracts numbered checks and source data, never decides audit verdicts. Internal sequential rule IDs remain compatible with existing finding syntax, while source document ID plus source sheet (for Excel) and original rule ID provide collision-free provenance.
- Dynamic prompts and output coverage use only the selected rules. Their numeric identifiers cannot carry semantics from the historic 46-rule workbook.
- Existing saved reports remain readable; new audits do not silently classify/grant existing documents. Administrators classify and authorize the intended rule documents before starting.

## Implementation and verification plan

1. Add explicit category metadata and validated management APIs; test ordinary users cannot mutate it.
2. Parse selected rule files locally, retain source identity, reject empty/ambiguous rules and test duplicate source IDs across files.
3. Freeze only authorized selected rule sources; reject no-rule starts and incompatible retries; test two different roles produce different model rule sets.
4. Remove fixed-builtin semantics from dynamic prompt, coverage and evidence paths. Keep current standalone legacy tooling compatible only when explicitly used.
5. Update upload/edit/table UI and translations; verify permissions and submitted payloads.
6. Run backend and UI regressions, inspect diffs and test unknown/forged IDs, permission revocation, old records and same-name files.

## Review checkpoints

Do not claim completion until rule-source isolation, prompt isolation and report evidence paths are verified. No deployment or remote merge is part of this turn's explicit request.

## Parsing and compatibility details

- Structured rule sources: Excel (`.xlsx`, `.xlsm`), JSON rules arrays, Markdown tables/numbered text, TXT, and text extracted from PDF/DOCX. Source IDs, worksheet/row or paragraph positions, conditions, notes and original risk levels are retained. Unreadable or unidentifiable rule documents report an error; they never activate a fallback rule set.
- Excel worksheet selection is explicit administrator metadata. A workbook with one recognizable rule sheet may select it automatically; multi-sheet workbooks require explicit worksheet names, and unknown or unparseable selections fail. Unselected worksheet content is never included. Original positive numeric IDs are preserved (`26` becomes `R26`); exact duplicate checks merge with all source provenance, while same-ID differing checks fail explicitly.
- Existing A/B/C report machinery accepts explicit 低/中/高 as C/B/A, retaining the original level. Missing levels retain a compatibility default C with `severity_defaulted` and `severity_source` metadata; no local business verdict is computed.
- Category-only updates preserve existing tags. An explicitly edited tag value replaces tags as before; empty input clears them.

## Verification evidence (2026-12-02)

- Full Python provider and skill suites: 666 passed (Python 3.13; no external LLM calls).
- Frontend UI suites: 72 passed, including a boundary check against the registered upload route.
- Added source-position regression reproduced a Markdown group-row offset, then fixed it; parser plus role/API/workflow tests: 29 passed including that new case.
- Real role-filtered snapshot and real prompt builders run through index, project review and summary with a controlled model stub. Unauthorized content and implicit R46 are absent; valid responses complete without format retries.
- Local Word delivery verified both highlighted comparison images for an arbitrary selected rule ID, preserving old R32 compatibility for historical outputs.
- Reviewed/fixed: filename-based worksheet omission, multiline rule truncation, positive requirements mistaken for failure conditions, hardcoded project business sections, material kind aliases, comparison evidence tied to R32, category-only tag overwrites, and Markdown source-row drift.
- No remote commit, merge or deployment was performed by this change.

Final review also corrected the upload endpoint to the registered POST `/standards`, and reproduced/fixed an older category reader overwriting the latest reading status. Metadata changes now serialize with source read-state writes. API/permissions/concurrency/standards regressions: 144 passed after these fixes. Skill-layout/document contract checks after separating the legacy rule guide: 9 passed. Independent API/UI review found no remaining concrete blockers.
