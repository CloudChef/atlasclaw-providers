# Audit report per-document materials implementation plan

Goal: implement the approved minimal per-report materials UI, preserve prior PDF typography/evidence improvements, review, submit together and deploy to the designated validation environment.

Spec: approved per-report setup design from the user conversation. The prototype is a visual reference, not production code to copy wholesale.

## Global constraints

- Base AI报告审核规则_final.xlsx rules always execute (46 currently); do not display base file/count/control on setup UI.
- Shared standards first, inline checkboxes default all selected on first configuration, can uncheck all. Exact Chinese copy: 共享检测标准库; 您可以按需使用本次审核报告所需要的共享检测标准库，用于交叉验证。 Attachments second, copy 您可以上传额外试验大纲、测试计划、原始记录、委托单等文件用于交叉验证. Attachments only current document, not shared library.
- Upload report then configure materials. Each report independently configured. Empty explicit lists mean base-only, never silently all shared files. No extra page/token/file caps.
- Local code reads Excel and documents, handles storage/redaction/rendering; LLM makes all audit decisions. R46 compares report to per-report attachments; absent attachments => not applicable, unreadable/insufficient => pending, never fabricate PASS. A report must publish even with pending findings.
- Retain user/tenant ownership isolation, existing role capabilities, source files and old reports. Freeze actual input files and rule version per attempt before model invocation; historical runs survive reconfiguration/library updates. Retry same frozen inputs; new audit can select new materials.
- Preserve runtime API route conventions. No frontend tokens/secrets exposure. All prompts/templates in references files.
- Python: use the AtlasClaw virtual environment with UTF-8 enabled. No credentials in repository. Do not touch original dirty workspaces.

## Interface contract (backend/front end)

- GET documents/{document_id}/materials -> {configured:boolean, standard_ids:string[], attachment_ids:string[], attachments:[{id,file_name,size,kind?,status?,...}], snapshot?:object}. First unconfigured GET defaults standard_ids to available shared entries; attachment_ids to report attachments. Already configured empty selection stays empty.
- POST documents/{document_id}/attachments multipart file -> attachment record with id,file_name,size. GET/DELETE documents/{document_id}/attachments/{attachment_id} for owned download/removal. API routes require existing documents capability. Deleting current attachment must not delete archived snapshot copies.
- POST documents/{document_id}/audit JSON {standard_ids:[], attachment_ids:[]} saves/fixes explicit selection and starts NEW attempt. JSON {retry:true} reuses latest frozen inputs. Omitted selection cannot discover all library files implicitly: saved selection or base-only fallback for legacy callers.
- GET materials includes safe manifest for current/latest attempt so result view can show actual sources (no absolute filesystem paths).
- UI uses GET /standards to render available shared docs and GET per-document materials for checked state; no drawer/type chooser/base-rule controls. Start sends explicit lists. Main result/download locations remain.

## Task 1: Backend (Luna)

- [x] Add document-owned attachment storage/metadata and persisted selection, additive migration if needed.
- [x] Add material/attachment routes and handlers; validate ownership, path containment, lists and file readiness; stable IDs, duplicate filenames distinct.
- [x] Filter snapshot_audit_library by selected IDs; include only selected rule packs when relevant, always base rules, no unchecked/legacy global pack leakage into base-only runs.
- [x] Combine current attachments and selected shared files with stable provenance; freeze before model; immutable retry/history semantics.
- [x] Meaningful tests for cross-document access, empty selection, mutation/retry snapshots, missing selected files, duplicate names and old DB compatibility.

Own api/, runtime-api.json, backend tests. Coordinate interfaces before changing approved contract.

## Task 2: Frontend (Luna)

- [x] Implement production setup page in current UI, using approved simplified prototype composition and exact Chinese copy plus English translations.
- [x] Upload -> setup queue per report; inline shared checkboxes; attachments upload/remove; cancel/start; no display of base config.
- [x] Bind handlers using contract; preserve failed selection draft/error, stop unavailable selected material being silently ignored; no disabled start just for empty lists.
- [x] Show actual materials in results; retry uses frozen inputs, new audit opens setup; retain download links in Result.
- [x] Verify DOM structure, selection persistence, per-document state isolation, language coverage and event flow with focused tests.

Own ui/ and test/test_ui_* only.

## Task 3: Skill / PDF (Luna)

- [x] Update R46 references/templates where absent attachments incorrectly imply failure; enforce both sources and locations in cross-file evidence; preserve all rules and existing capabilities.
- [x] Review carried-over PDF CSS/capture changes: remove customer-specific DTS identifier regex, avoid incorrect generic fragment highlighting/cropping, preserve complete multi-line and table evidence; fix --search combined with --rect undefined hits and any other concrete regression.
- [x] Use focused delivery/capture tests and existing artifact rerender to establish typography/evidence behavior. No changes to redaction logic.

Own skills/audit-report/ references/scripts/capture_evidence.py/audit_delivery.py, related PDF/skill tests. Coordinate backend material provenance needs.

## Task 4: Root review / integration / release

- [x] Review each task against spec and code quality, correct Luna implementations, run integration and existing relevant suites.
- [x] Inspect actual generated PDF/evidence and setup UI as tools allow, clearly state any visual verification limitation.
- [x] Inspect current target runtime/revision and running jobs; package only reviewed changed files, back up originals, deploy without replacing config/secrets/data, restart when safe.
- [x] Verify health, new routes/UI assets, persisted choices/attachments, base-only and explicit input selection on server; execute audit through AtlasClaw if needed, inspect generated/downloadable PDF. Do not run alternate audit logic.
- Delivery: one combined feature-branch commit and pull request; no branch-protection bypass.

## Contract review

Task 1/2 share runtime API only: the contract above fixes empty selection and retry semantics. Task 1/3 share material provenance: workflow already consumes file list; keep compatible and only enrich manifest where needed. Task 2/3 share no source files. Task 4 owns deploy only. Three task scopes are mutually exclusive and preserve previous unsaved edits outside this tree.
