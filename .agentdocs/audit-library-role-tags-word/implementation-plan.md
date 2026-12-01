# Shared library and Word implementation plan

Approved spec: [spec.md](spec.md). Approved design: [design.md](design.md). User authorized implementation, review, GitHub integration and deployment to 192.168.12.153 on 2026-12-01.

## Global constraints

- Provider baseline 064a13a; Core baseline f2fb491. Preserve unrelated Core working changes by using C:/Projects/atlas/.worktrees/audit-library-role-tags-word-core.
- Luna implements; root reviews and verifies. No changes to redaction logic, local business audit decisions or new arbitrary input caps.
- Core supplies dependencies. New delivery is editable DOCX plus HTML; desensitized PDF remains preview-only in product actions.
- Each new request resolves current active stable role IDs. Tags never authorize documents. Existing input snapshots remain immutable.
- GitHub integration through normal PRs after checks; deploy both repositories with backups and rollback. Do not overwrite server configuration or credentials.

## Interface preflight

| Producer / consumer | Contract | Review focus |
|---|---|---|
| Core / Provider backend | context.effective_role_ids and context.allowed_operations; host.user.effective_role_ids and host.allowed_operations | Stable active DB IDs; deny absent operation grants; trusted admin flag |
| Core / Provider role assignment | await host.list_roles(), id/name/scope entries; runtime.role_resource_scope descriptor | No direct Core ORM imports in provider; role scope validity |
| Backend / UI | Design section 6 endpoints; paginated items,total,page,page_size; draft_id/revision | Cross-page selection retained; explicit empty; stale ACL conflicts |
| Skill / Backend | report_file, report_format=docx, report_docx, report_generated_at; report_html and published_markdown preserved | Never put DOCX in report_pdf; regenerate/fallback use same contract |
| Backend / Skill | Frozen selected shared files and current report attachments | All selected pages included; R46 attachment provenance unchanged |

## Tasks and ownership

1. Core permission contract and Role Management: Luna core agent owns clean Core checkout. Add declared operations, effective role IDs, route enforcement and role directory. Add generic role resource scope integration. Verify normalization, merge, current roles and old-provider compatibility.
2. Provider shared library backend: Luna backend agent owns api/, manifests/schema and backend tests. Implement SQLite migration, ACL/tags, paginated queries, bulk operations, material drafts, Word API integration. Verify A01-A17/A25 plus direct API access and concurrent revisions.
3. Word skill delivery: Luna Word agent owns skill scripts/resources and related tests. Implement native editable DOCX, paired images, gated fallback and saved-report generation. Verify A19-A24 and no extra model calls.
4. Provider UI: fresh Luna agent owns ui/ and UI tests after endpoint contract available. Add role-aware library controls, tags, true pagination, batch operations, draft selection, preview and Word actions. Verify A08-A16/A18 using executable UI tests and browser.
5. Root integration review: inspect all field consumers and security boundaries; run combined suites and actual saved-report rendering. Review DOCX XML and rendered pages, paired evidence, filenames and publication status.
6. Release: fetch/rebase if necessary, push PRs, inspect checks, merge normally; build deployment package from merged sources. Back up server state, stop only after no active audit, deploy Core then Provider as one compatible release, verify health/migration/role isolation/current-page requests and platform Word regeneration/download. Record actual evidence and any unavailable client verification honestly.

## Acceptance record

Use spec A01-A25 as checklist. Automated fixtures validate role isolation and R46 contract; there are no actual customer report attachments, so do not claim a real customer R46 cross-check. Verify editable native Word structure and available document viewer; distinguish a desktop Word/WPS edit test if not available.
