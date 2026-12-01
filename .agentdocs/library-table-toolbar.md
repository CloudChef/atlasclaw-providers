# Shared library table and authorization refinement

Approved reference: the user's 2026-12-01 table screenshot and follow-up requirements. Supersedes the shared-library page layout in `audit-library-role-tags-word/design.md`; other audit and Word workflows remain unchanged.

## Required behavior

- One toolbar: filename search, compact tag filter, permission-gated “授权”, “更新”, “删除” and upload. All management actions support one or multiple selected documents.
- Table: selection, filename, read-only tag badges, assigned roles, uploader, business-facing status, uploaded time. No file-type icon or actions column; filename opens the existing authorized file download. Show at most three tags, followed by an ellipsis when more exist; hovering the ellipsis shows every tag.
- The user's post-deployment correction supersedes inline editing: “更新” opens one tag-name editor and one update action. Names reuse existing tags or create missing tags; an empty value clears only selected documents' associations. Creating tags additionally requires `library.tags.manage`. Existing catalog tags and unselected documents remain unchanged.
- Bulk updates capture selected IDs when the dialog opens, including selections from other pages. The dialog explains that the submitted names replace tags on every selected document. Preserve old incremental API callers; new `tag_names` replacement cannot be mixed with incremental ID operations.
- Fetch active roles through the existing Core host role directory each time authorization opens. Select all current roles or individual stable role IDs. Saving explicitly replaces selected documents' grants; the dialog explains this, and empty grants require confirmation.
- Preserve legacy incremental role-grant API behavior for Role Management. Reject mixed replace and incremental payloads; validate all role IDs before changing grants, and replace atomically per document.
- Users without management operations see only documents authorized by their effective Core roles. Hide mutation controls and selection checkboxes; do not enumerate the role directory or document grants to read-only users. Their role-assignment column is omitted.
- Filter and paginate on the server after ACL checks. Retain per-report material selection, upload retries, shared-library paging and all existing backend permission checks.

## Implementation and verification

- Luna UI: `ui/` and focused JavaScript regressions.
- Luna backend: `api/handlers.py`, `api/standards_service.py`, focused authorization regressions.
- Root: contract review, authorization review, combined tests and browser checks for admin/read-only, inline tags, role replacement and responsive layout. Local browser fixtures are UI verification, not deployed acceptance.
- Deployment was authorized by the user's subsequent request; remote Git publication is not part of this refinement.

## Verification results (2026-12-01)

- Backend: 120 tests passed across library ACL, handlers, standards and material selection.
- Frontend: all 54 `test_ui_*.js` tests passed; JavaScript syntax and Git whitespace checks passed.
- Actual local browser with real provider handlers and SQLite, simulated trusted Core identities: all-current-role and individual replacement, canceling grant revocation, role-directory failure/retry, inline tag removal/re-add, tag filtering, filename download, and read-only role visibility passed.
- Layout checked at 1920, 1440, 1280, 1024, 768 and 375 CSS pixels. Toolbar controls do not overlap and the page does not overflow horizontally; narrow tables scroll within their container. Authorization checkbox rows verified at desktop and mobile widths.
- Static asset version advanced to 15 so final layout and translations refresh together. This verification does not claim deployment to 12.153.

## Deployment (2026-12-01)

- Deployed the five reviewed runtime files to 192.168.12.153, without changing Core, server configuration or uploaded documents. Source base: `14a4e0b059456fb90b56ce10e17439e1088849a9` plus the reviewed worktree delta; each deployed file is SHA-256 pinned in the release manifest, not represented as a new Git commit.
- Backup: `/opt/atlasclaw-backups/library-toolbar-20261201-162633`. Local manifest and verification artifacts: `C:/Projects/atlas/outputs/library-table-toolbar/release/manifest.json`.
- Running audit/material checks passed before restart. Service readiness and all five installed file hashes passed after deployment.
- Live API verification passed: current Core role catalog, explicit grant replacement/revocation, ordinary-user document and direct-download isolation, and denied management requests. Browser confirmed the version-15 UI and “授权 / 删除 / 上传资料” toolbar, with all three existing shared documents retained.
- Temporary test document, roles, user and browser verification account were removed. No model calls or customer-document mutations were made. Existing shared documents have no role grants; administrators can grant access through the new toolbar.

## Bulk tag correction and version 16 deployment

- Implemented the user's replacement of inline editing with toolbar “更新”: single dialog and update action, automatic new-name creation, existing-name reuse, empty input clearing only selected associations. Table shows three tags and an ellipsis whose hover title contains all tags.
- Root review added per-document transaction rollback, current tag-catalog write locking, immutable selected IDs for the dialog, and pending/late-dialog response protection. Existing API callers and role behavior remain supported.
- Verification: 128 relevant Python tests, 57 frontend tests, syntax/diff checks passed. Real local browser exercised multi-document creation/replacement/empty clearing, preserved unselected document tags and catalog entries, and verified three-tag overflow. Layout passed at 375/768/1024/1280/1440/1920 CSS pixels.
- Deployed five digest-pinned files to 12.153; backup `/opt/atlasclaw-backups/library-toolbar-20261201-182221`; manifest `C:/Projects/atlas/outputs/library-table-toolbar/release-v16/manifest.json`. Live role isolation, tag creation/reuse/replacement/empty clearing and version-16 served assets passed. Temporary verification data removed; no model calls or customer data changes.
