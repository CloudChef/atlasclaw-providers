# Audit material selection review

## Review corrections

- Setup is a sibling of the document list, so hiding the list cannot hide setup. Attachment rows use two flexible columns after removing unnecessary checkboxes.
- Setup requests carry generation IDs; attachment upload/removal captures the owning report. Upload/start controls stay unavailable until material loading finishes, and while a conflicting mutation runs.
- Report views render frozen manifests only. Current selections are never labeled as historical inputs, and duplicate filenames are retained.
- Empty shared selections freeze no shared files or global rule packs. Unselected corrupt records and packs cannot block base-only review.
- The task reservation is established before snapshot I/O. Deletion rejects active reservations; canceled file-copy workers complete before cleanup.
- The HTTP request freezes immutable uploads and rule files without parsing document bodies. The skill handles parsing once, preserving unreadable files as unavailable inputs so a pending PDF can publish.
- Retries read original snapshot IDs and bytes; removing current attachments cannot remove historical copies. Legacy failed reports without snapshots open a new configuration.
- Frozen provenance and reference IDs reach the LLM and saved workflow manifests. Shared-library origin is distinct from parsed standard/ledger kind and from report-attachment applicability.
- Optional manifests preserve CLI compatibility. Integrity mismatches withhold altered content and mark inputs unavailable.
- Evidence uses full quotes or explicit sentence context, not customer-specific IDs or arbitrary words. Matching text is highlighted in red; unverifiable locations retain full-page fallback without false highlights.

## Verification

- Root frontend run: 21 tests passed, JavaScript syntax check passed.
- Root backend run: 76 tests passed; implementer broader backend validation: 118 tests passed.
- Final combined Python run: 406 passed. Generated rule documentation remains workbook-derived; R46 workflow guidance is in authored references. Built-in workbook consistency check passed.
- Remote preflight: 167 provider files match origin/main baseline; service active, no running audits. Baseline captured 7 documents, 3 shared materials and hashes of 21 downloads.
- Browser visual verification unavailable: Computer Use could not determine the current Windows browser URL with sufficient confidence and stopped. No alternate browser automation was used.
- PDF inspection: actual saved 226-page report rerendered. Finding titles are included in the first field row; nonduplicate first-row text is preserved. Evidence crops retain cited equipment rows and mark exact matches in red. Unmatched locations still use honest full-page fallback.
- Deployment: 23 runtime files updated with source/database backups, health check passed and configuration hashes unchanged. Original 7 reports, 3 shared materials and 21 downloads preserved byte-for-byte.
- Authenticated server checks: current UI assets served; defaults select 3 shared documents; empty selection retained; attachment upload/download passed; cross-report access/selection rejected; frozen attachment manifest contains all 46 base rules and no unselected packs.
- AtlasClaw end-to-end verification completed through provider HTTP APIs: all 46 base-rule results present; R46 identified both the deliberately conflicting sample model and equipment ID in the report-specific test plan. One-page desensitized PDF and 27-page audit PDF downloaded successfully. Pending results and a model-table-format warning remained visible instead of suppressing delivery.
- Final downloaded PDF review exposed overly narrow short-quote crops. Corrected multi-line source parsing, preserved exact cited lines, and expanded horizontal bounds to complete matching text lines. The text-only extraction omits embedded image payloads. Regenerated the same saved model output through AtlasClaw; inspected the downloaded PDF to confirm both cited fields and surrounding text remain readable.
- After the final evidence correction: 78 delivery/workflow tests passed; an additional targeted short-excerpt assertion passed. Earlier complete regression: 406 Python tests; frontend: 21 tests. No business audit decisions were added to local code.
- Verification fixtures were removed after artifact download. Existing customer reports and shared files were preserved. Runtime source hashes match the reviewed release package; configuration hashes remain unchanged.
