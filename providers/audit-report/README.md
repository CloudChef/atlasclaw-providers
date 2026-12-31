# 文件审核 Provider

Provider-owned document workspace for third-party inspection reports.

- Left navigation entry: **文件审核** (`/ext/audit-report/file-audit`)
- UI: `ui/` (iframe page served by AtlasClaw)
- Backend API: `runtime-api.json` → `api/handlers.py`
- Skill: `skills/audit-report/` (rule references + rule packs + extract/render scripts)
- Rules: explicitly selected, role-authorized shared documents classified as `audit_rules`; each run freezes its parsed rule set.
- Pipeline: `api/audit_service.py` → skill `scripts/run_document_audit.py`
- Legacy `api/batch_audit.py` utilities remain for existing rule-pack and
  historical-result compatibility; new audits use the skill workflow above.

## API

Prefix: `/api/providers/audit-report/default`

This provider is disabled by default. Explicitly configure
`service_providers.audit-report.default` in `atlasclaw.json` and restart AtlasClaw
to load its UI, API and skills. Installing the package or saving a database
provider configuration alone does not enable it. See `PROVIDER.md` for the
configuration example. Disabling it does not delete existing data or grants.

| Method | Path | Purpose |
|---|---|---|
| GET | `/documents` | List (`q`, `status`, `page`, `page_size`) |
| POST | `/documents` | Upload a supported report file (`multipart/form-data`, field `file`) |
| GET | `/documents/{id}` | Detail, progress, result summary |
| POST | `/documents/{id}/audit` | Start or retry the audit |
| POST | `/documents/{id}/material-draft` | Create or load a persistent, revisioned shared-material selection |
| GET | `/documents/{id}/material-draft/standards` | Get a paginated, filtered library page with selection state |
| PATCH | `/documents/{id}/material-draft` | Update the draft, including selecting all of a filter or clearing it |
| GET/POST | `/documents/{id}/attachments` | List paginated report attachments or upload one |
| POST | `/documents/{id}/attachments/batch-delete` | Delete selected report attachments |
| GET | `/documents/{id}/file` | Original file |
| GET | `/documents/{id}/results` | Per-rule verdicts for in-page result view |
| GET | `/documents/{id}/evidence/{name}` | Rendered evidence screenshot for one finding |
| GET | `/documents/{id}/desensitized` | Prepared PDF (inline preview) |
| GET | `/documents/{id}/desensitized/download` | Compatibility route for inline prepared-PDF preview |
| GET | `/documents/{id}/report` | Audit HTML preview (inline); historical HTML remains readable |
| GET | `/documents/{id}/report/download` | Editable DOCX report (attachment) |
| POST | `/documents/{id}/report/regenerate` | Regenerate DOCX from saved model output without another LLM call |
| POST | `/documents/batch-delete` | Delete selected report records and their document trees |
| DELETE | `/documents/{id}` | Delete a report record and its document tree |
| GET | `/standards` | Paginated list of documents the current user may read, with tag filters |
| POST | `/standards` | Upload supported shared reference formats for local reading |
| PATCH | `/standards/{id}` | Update shared-document metadata |
| POST | `/standards/{id}/refresh` | Read a shared reference again |
| POST | `/standards/{id}/recompile` | Recompile one standard into a rule pack |
| GET | `/standards/{id}/file` | Download a standard file |
| DELETE | `/standards/{id}` | Tombstone a shared document from new selections |
| GET | `/library/access` | Current user's library operations |
| GET | `/access/roles` | Core role directory for library access management |
| GET | `/access/roles/{role_id}/standards` | Paginated role assignment catalog with optional tag filters |
| POST | `/standards/batch-tags` | Add or remove tags on selected shared documents |
| POST | `/standards/batch-update` | Update explicit `material_type` and optional replacement `tag_names` on selected documents |
| POST | `/standards/batch-access` | Grant or revoke stable Core role IDs on selected documents |
| POST | `/standards/batch-delete` | Tombstone selected shared documents |
| GET/POST | `/tags` | List tags or create a tag |
| PATCH/DELETE | `/tags/{tag_id}` | Rename or delete a tag; tags do not grant document access |

## Storage

- Per-user report artifacts use `context.host.data_dir` by default, or
  `<reports_dir>/<tenant>/<user>/` when configured. This root contains
  `documents/<id>/`; document metadata lives in Core's provider database.
- Prepared PDF: `documents/<id>/prepared/desensitized.pdf`
- Each new attempt: `documents/<id>/runs/<attempt-id>/` containing the private
  library snapshot, model originals, workflow manifests, screenshots, DOCX report,
  and HTML preview.
- Historical `documents/<id>/report.html` and legacy results remain readable.
- Shared library artifacts use `context.host.shared_data_dir` by default, or the configured `standards_dir`.
  - Core's provider database is authoritative for standard metadata and ACLs; legacy `standard.json` metadata is migrated once.
  - `standards/<id>/original.*` keeps source bytes for shared records, including tombstoned records; each audit attempt has its own frozen snapshot.
  - Legacy compilation tools retain `rules/config.json`, `rules/packs/<pack>/` and bundled rule files; these do not activate rules for new Provider audits.
  - Each attempt stores its selected rule pack under `library/rules/selected/pack.json` with the frozen source files.
- Shared-library content is visible only to users whose stable Core role IDs are
  granted access to each document. Role management and library maintenance use
  separate Core-granted operations. Tags support organization and filtering only.

## Role-authorized audit requirements

Library managers assign `material_type` on upload or through the toolbar Update action:
`audit_rules` (audit requirements), `test_standard`, `equipment_ledger`, or `reference`.
Existing unclassified documents remain `reference`; their filename never activates rules.
All categories use the same Core-role document ACLs, including previews, selection and audit inputs.

New audits require at least one explicitly selected, authorized `audit_rules` file.
The provider locally parses actual numbered requirements, freezes their sources and builds a
private rule configuration with `selection_mode: authorized_documents` and `builtin: null`.
It does not append the historic 46 rules or other configured packs. The original rule identity
is the source document ID, worksheet (for Excel), and original rule number; internal run IDs provide unambiguous
coverage and finding references while retaining the source name, number and location.

Rule-result parsing uses the Markdown table schema, not chapter titles. Project and
cross-project results carry rule ID, result and evidence/reason columns. The main
report additionally carries module, check item and severity columns. Column order
may vary; required rows come from the attempt's authorized rule snapshot, without
a fixed rule count. Quoted examples, fenced code and the appended project originals
do not satisfy main-report coverage. Missing, malformed or duplicate result rows
remain explicitly pending; the original model response is retained. Publication
still requires verified evidence before a finding can be confirmed.

Before rollout, administrators must classify the existing intended requirement documents and
grant them to the appropriate roles. Empty/unreadable rule sources cannot start an audit.
Retries recheck current grants and rule categories. Old implicit-builtin snapshots require a
new material selection; already published reports remain readable. Legacy rule compilation
utilities and their stored files are retained for explicit standalone use only.

To store provider documents and standards outside the workspace, set these optional
absolute paths on the `default` instance in `/opt/atlasclaw/atlasclaw.json`:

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

Blank values preserve the Host Services storage locations. The service account must
have read/write access. Configured reports storage partitions per-user report
artifacts as `reports/<tenant>/<user>/...`. Configured shared storage keeps the
existing `standards/<id>/` plus `rules/` artifact layout. Changing these settings
does not move existing files or rewrite stored file paths; migrate Core metadata
and associated artifacts before enabling new roots.

## Dependencies

Python dependencies (`pymupdf`, `python-docx`, `openpyxl`, `httpx`, and
`python-dotenv`) come from AtlasClaw's runtime/build; Core provides `python-docx`.
LibreOffice converts Word; CJK fonts support Chinese PDF output. The Provider does
not install packages.

## Notes

- Single audit per user at a time; concurrent requests return `409`.
- In a deployment with one AtlasClaw worker per workspace, interrupted audits are
  marked `failed` with `host_restarted` when viewed or when the user starts another audit.
- Main report uploads accept PDF and Word/WPS formats (`.pdf`, `.docx`, `.doc`,
  `.wps`), while shared reference documents and attachments additionally support
  Markdown/text, Excel (`.xls`, `.xlsx`, `.xlsm`, `.et`), JSON/XML, and supported
  image files. After report upload, users select role-authorized shared documents
  (including at least one `audit_rules` document) and optional report-owned
  attachments. Each audit freezes those files and builds an isolated rule snapshot
  (`selection_mode: authorized_documents`, `builtin: null`) with no implicit base
  or builtin rules. Retries recheck current role grants and rule categories before
  reusing valid frozen inputs. Reports are desensitized and Excel is parsed locally.
  All business checking is done by the LLM, including measurements, dates, standards,
  and ledger comparisons.
- The skill identifies projects from complete extracted text, audits each project
  with its full native text, preceding text, parsed materials, and all enabled
  rules, then requests a global Markdown report. Every accepted project original
  is appended. Numeric and other business judgments remain with the LLM.
- LLM requests use the configured Core model. Text audit requests send text and
  parsed source positions; the separate visual stage sends page images rendered
  from the prepared, desensitized PDF. Findings that
  require visual evidence are marked as evidence-limited, without claiming the
  original lacks content merely because it was redacted or not extracted.
  If a model call or processing stage cannot finish, the provider preserves its
  available raw responses and publishes a clearly marked incomplete Word report. Missing
  conclusions and coverage remain pending review; no page or rule is silently
  treated as passed.
- Each uploaded standard owns its compiled pack. A failed recompile preserves the
  previously active pack. Recompile legacy same-name uploads to restore their
  individual rule sets if an earlier upload overwrote the original pack.
- Rule packs: drop a rule document into `skills/audit-report/rules/_inbox/`,
  run `rules_sync.py` then `rules_validate.py <pack.json> --activate`. Only
  packs listed in `rules/config.json` are loaded; draft packs stay inactive.
  Ordinary shared references do not need compilation. Missing selected files fail
  snapshot preparation explicitly. Unreadable selected references remain visible
  to the model as unavailable evidence and do not prevent a pending Word report.
- Evidence screenshots use model-cited physical PDF pages, including listed
  page ranges and continuation headers. Failed quote positioning falls back to
  the cited full page. Local code inserts screenshots and converts the report to
  editable DOCX without changing the model's business findings. HTML is served
  inline as the report preview; DOCX is the download format. Historical PDF or
  HTML reports remain readable when their stored preview files are available.
- The prepared PDF remains available for inline preview after a later audit
  failure. A re-audit clears the prior report reference and publishes its own
  DOCX report and HTML preview.
# Storage and migration

The audit-report provider uses the AtlasClaw unified provider database. Install
and initialize the provider through Core; no provider database path or SQLite
setting is supported. Documents, attachments, drafts, standards, tags, role
grants, and change records are declared in `dbschema.json` and accessed through
`context.host.db`.

Existing per-user `audit.db` and shared `library.db` files are read-only
migration sources. Do not enable the provider until Core reports complete
identity/ACL mapping, relationship checks, and content hashes. Existing report,
preview, upload, and standard files remain at their configured artifact paths.
