# Audit material selection table refinement

User-approved correction, 2026-12-01: the report setup shared-library chooser must match the library table visually while remaining read-only, role-scoped and selectable.

- Table columns: checkbox, filename, tags, uploader, status, upload time. Use the same filename and three-tag/ellipsis presentation as the shared library. No document deletion, tag update or authorization controls in the chooser.
- Filename search and compact tag dropdown filter the current user's accessible library. Keep backend ACL checks for listing, selection and audit startup; no role or document bypass in the frontend.
- A single selection count. “全选” adds all current filtered, accessible documents across pages. Unchecking removes only that filtered set, retaining choices outside the filter. Resolve IDs on the server into the revision-protected draft; do not collect only the visible page or persist a changing filter as the final audit input.
- Shared-library pagination appears below the table and is hidden when the filtered total is zero. Empty states retain useful search/filter controls.
- Supplementary attachments have no visible pagination. Load all server pages with request-version protection, preserving the complete attachment ID set for audit startup. Keep upload, removal and failed-upload retry behavior; hide empty selection controls.
- Keep legacy explicit draft mutations and filtered replacement API behavior for existing clients. Add mutually exclusive `add_with_filter` and `remove_with_filter` mutations.

Implementation: Luna backend owns draft mutation handlers/tests; Luna frontend owns setup HTML/CSS/JavaScript and UI tests; root reviews contracts and exercises ACL filtering, more-than-one-page select-all, full attachments, empty states and responsive layouts. No model audit is needed to validate these UI changes.

## Verification and deployment

- Root review caught missing DOM bindings after removing old controls; restored the clear-selection control, bound attachment toolbar, and added a regression checking literal DOM lookups against the shipped HTML. Select-all is disabled while filter results load; attachment fetching discards outdated responses.
- Relevant Python suites: 130 passed. All provider UI tests: 62 passed. JavaScript syntax and whitespace checks passed.
- Actual local browser, real provider/SQLite with simulated Core identities: 22 accessible filtered materials across pages were selected and deselected while preserving two outside-filter selections; an unauthorized matching file was excluded. All 105 attachments rendered without paging controls. Zero-result and no-permission views hid shared pagination and empty attachment management. Table widths 375/768/1024/1280/1440/1920 showed no document-level horizontal overflow. Compact filter and three-tag overflow reviewed visually.
- Deployed asset v18 and five digest-pinned runtime files to 192.168.12.153 on 2026-12-01. Backup: `/opt/atlasclaw-backups/library-toolbar-20261201-183923`; local manifest `C:/Projects/atlas/outputs/library-table-toolbar/release-v18/manifest.json`.
- Live API checks passed for role isolation, shared-library management permissions, tag updates, filtered draft select-all/deselection and served v18 assets. Service active, health 200, five runtime hashes verified, three existing shared files retained. Temporary verification documents/users/roles/tags removed; no model calls or customer document changes. Worktree changes remain uncommitted.
