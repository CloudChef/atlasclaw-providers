---
provider_type: audit-report
display_name: 文件审核
version: "1.0.0"

keywords:
  - audit
  - report
  - pdf
  - docx
  - compliance
  - 审核
  - 检测报告
  - 报告复核

capabilities:
  - Upload supported inspection reports and references (PDF, Word, Markdown/text, Excel, JSON/XML, and image formats)
  - Run compliance audits strictly against explicitly selected, role-authorized shared `audit_rules` documents frozen into each run's rule snapshot through the audit-report skill
  - Track audit progress and review findings
  - Share tagged reference documents with role-based read access and paginated selection
  - Preview the desensitized PDF inline, preview the audit HTML inline, and download the editable Word report

use_when:
  - User wants to upload or review third-party test/inspection reports
  - User asks for a document workspace with audit status and results
  - User references 文件审核, 报告审核, 报告复核

avoid_when:
  - User only wants to chat about a file that is not an inspection report
  - User wants to edit or convert Word/PDF documents
---

# 文件审核 Provider

Provider-owned document workspace for third-party inspection reports.

It contributes:

- a left-navigation entry **文件审核** (`/ext/audit-report/file-audit`);
- a self-contained UI under `ui/`, served by AtlasClaw as a provider extension;
- a backend HTTP API declared in `runtime-api.json`;
- the `audit-report` skill under `skills/audit-report/`. The provider prepares
  a desensitized PDF, snapshots the report's selected references and rules, and
  calls the skill's `audit_prepared()` workflow. Directory, project, and summary
  requests use `context.run_text`; page-image requests use `context.run_visual`
  with the canonical `audit-report:audit-report` Skill ID. Both bridges use the
  configured Core binding for this Provider Skill, and the visual bridge enforces
  image capability only for page-image requests. Both text stages and the
  separate visual page-image stage use the prepared, desensitized PDF so raw
  un-desensitized report content is never sent to an external model. The
  Provider neither reads nor forwards model credentials.

Core owns the provider database, including engine, schema, transactions, and
authorization. Runtime metadata is accessed through `context.host.db`; the
provider keeps report, upload, and shared-source files in configured artifact
roots. By default, the report artifact root is `context.host.data_dir`. An
instance can set absolute `reports_dir` and `standards_dir` roots to place
per-user reports and shared library files outside the workspace. Core's
provider database is authoritative for standards metadata and ACLs. Legacy
`standard.json` metadata is migrated once, then retained only as a migration
source if its original file remains.

Batch replacement by tag name uses Core's atomic create-or-reuse operation on
the declared normalized-name unique key. Concurrent edits can therefore attach
the same shared tag to different documents while preserving the original tag
creator metadata.

Shared-document updates patch only requested metadata fields inside Core
transactions. Tag-only edits preserve the document payload, and reader results
are applied only while the document remains live with the same category and
selected workbook sheets; a conflicting edit is retried from a fresh
transaction.

## Audit pipeline

1. Reuse local desensitization, convert Word to PDF, and make the prepared PDF
   available for inline preview before any model submission.
2. Select only shared-library documents authorized by the current user's stable
   Core role IDs. Tags organize and filter documents but never grant access.
   Selection lists and role assignment catalogs are server-paginated; persistent,
   revisioned drafts select across the complete filtered result, not just the open
   page. Optionally add attachments belonging only to this report. Each new audit
   requires at least one explicitly selected, role-authorized shared document
   classified as `audit_rules`; the provider parses its numbered requirements and
   freezes a per-run rule snapshot (`selection_mode: authorized_documents`,
   `builtin: null`) without appending implicit builtin rules. Retries recheck
   current role grants and `material_type` classifications before reusing valid
   frozen inputs. Parse Excel locally with physical cell positions. Shared
   documents are categorized via explicit `material_type` (`audit_rules`,
   `test_standard`, `equipment_ledger`, or `reference`); filenames alone never
   activate rules.
3. Read extracted report text and ask the LLM to identify projects; long reports
   are scanned in text chunks of at most 32 formal pages and merged under
   page-coverage checks. This is a per-request directory batch size, not a total
   report-page limit; actual requests remain subject to the selected model/API's
   native context, output, and service limits and fail closed when exceeded.
4. For each project, submit its complete native text, preceding text, all parsed
   reference materials, and enabled rules for a complete LLM audit.
5. Ask the LLM for the global report and append every final project original.
   Business decisions, including dates, measurements, standards, and ledger
   comparisons, are made by the LLM. Local code validates structure and fixed
   rule metadata.
6. Capture the model-cited pages from the prepared, desensitized PDF locally,
   insert screenshots, render the inline HTML preview, and deliver an editable
   DOCX report. Word regeneration uses the saved model output and does not invoke
   the LLM.
   Markdown originals, provenance, and intermediate HTML stay available locally
   for traceability. Legacy HTML reports remain readable.

The standards library uses the provider-wide `context.host.shared_data_dir` by
default, or `standards_dir` when configured. Document reads require an explicit
role grant; library maintainers can manage documents, tags, and access through
separate Core-granted operations. Tag management does not provide content access.
Role and tag associations use Core's scoped insert-if-absent operation, so
concurrent additions retain each unique grant and keep the actor attribution on
an association that already existed.
Ordinary reference uploads are read locally and do not automatically create
rule packs. Readability is separate from rule compilation and audit verdicts.

Rule packs are data, not code: add the rule document to
`skills/audit-report/rules/_inbox/`, run `rules_sync.py`, then
`rules_validate.py <pack.json> --activate`. Draft packs are not loaded by the
provider until activated.

Text-model requests contain extracted text and parsed materials, without page
pixels. The separate visual stage receives page images rendered from the
prepared, desensitized PDF and its failure prevents the report from completing.
For matters that cannot be verified from available evidence, the report states
the limitation; desensitization or extraction gaps do not prove that the original
document is missing content. Missing, incomplete, or truncated model responses
fail the task; they are never published as a pass.

## Contract

- Extension manifest version: 1
- Host API: `>=1.0 <2.0`
- Backend API prefix: `/api/providers/audit-report/default`
- Optional instance settings `reports_dir` and `standards_dir` must be absolute
  paths when nonblank. Blank values retain Host Services defaults.
- `requires_config_entry` requires an explicit instance under
  `service_providers.audit-report` in `atlasclaw.json`. Installing this package
  or saving a database configuration does not activate it. The default Core
  configuration does not enable audit-report. Restart AtlasClaw after editing
  the configuration file. Existing database records and role grants are retained
  when the provider is disabled.
- `extension_only` identifies a provider without external service credentials;
  it does not create an implicit instance for this opt-in provider.

Example `atlasclaw.json` configuration:

```json
{
  "service_providers": {
    "audit-report": {
      "default": {
        "reports_dir": "/opt/atlasclaw/documents/provider/audit-report/reports",
        "standards_dir": "/opt/atlasclaw/documents/provider/audit-report/standards"
      }
    }
  }
}
```

The service account needs read/write access to both configured roots. The
report artifact root is `reports/<tenant>/<user>/` and contains
`documents/<id>/`. Core stores document and standards metadata in its unified
provider database. The shared artifact root contains
`standards/<id>/` and `rules/`. Legacy bundled rule files (such as
`rules/builtin/rules.json`) are preserved only for standalone legacy CLI
compatibility and are not activated for Provider audits.
Changing either setting does not move existing files or rewrite persisted
paths; migrate Core metadata and associated artifacts before enabling new roots.

## Runtime dependencies

Python dependencies are supplied by the AtlasClaw runtime: `pymupdf`,
`python-docx`, `openpyxl`, `httpx`, and `python-dotenv`. `python-docx` is provided
by Core; Word conversion uses LibreOffice. PDF rendering uses an installed CJK
font or MuPDF's CJK fallback.
# Unified provider database

`dbschema.json` and `db/models.py` are the provider's complete database
declaration. AtlasClaw owns the engine, sessions, schema initialization,
migrations, transactions, and authorization. The provider does not create
`audit.db`/`library.db`, open SQLite connections, or define users and roles.
Runtime handlers receive the scoped asynchronous service as `context.host.db`.

The public operations are `query`, `get`, `count`, `create`, `update`, and
`delete`, plus `transaction()`. Filters and ordering are schema-validated by
Core. `api/store.py:HostDocumentRepository` and
`api/library_repository.py:LibraryRepository` are the provider adapters; file
paths remain artifacts and are never used as a metadata database.

Legacy SQLite files are migration inputs only. Runtime must be quiesced during
the Core migration, and activation is blocked for unknown identities, grants,
broken references, or failed hash/relationship validation. Keep source files
read-only and retain the migration report for restart and rollback analysis.
