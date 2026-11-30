# Upload entry and library UI scope

User clarified that this change is limited to upload entry points and library UI. The earlier conversion/vision expansion was withdrawn before deployment or commit.

- All three upload controls and API routes share the document/image suffix whitelist. EXE, BIN and unlisted types are rejected; executable signatures are rejected. Preserve existing PDF/DOCX container checks.
- Rename shared materials to shared test standards library; replace purpose/rule count with the existing uploaded_by field; remove the re-read UI action without deleting the backend route.
- Do not modify skill parsing, document conversion, model prompts, visual processing or audit logic. Acceptance for upload is separate from existing downstream parsing support.
- Verify upload acceptance/rejection and library UI behavior only. No new model runs.
