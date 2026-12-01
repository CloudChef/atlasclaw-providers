# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""SQLite index for provider-owned audit documents."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_documents (
  id              TEXT PRIMARY KEY,
  user_id         TEXT NOT NULL,
  tenant_id       TEXT NOT NULL DEFAULT '',
  file_name       TEXT NOT NULL,
  file_path       TEXT NOT NULL,
  extension       TEXT NOT NULL,
  size            INTEGER NOT NULL,
  sha256          TEXT NOT NULL,
  pages           INTEGER,
  report_no       TEXT,
  status          TEXT NOT NULL,
  run_id          TEXT,
  progress        INTEGER NOT NULL DEFAULT 0,
  progress_text   TEXT NOT NULL DEFAULT '',
  findings_total  INTEGER NOT NULL DEFAULT 0,
  findings_review INTEGER NOT NULL DEFAULT 0,
  grade_summary   TEXT,
  report_path     TEXT,
  report_name     TEXT,
  report_format   TEXT NOT NULL DEFAULT '',
  report_generated_at TEXT,
  desensitized_path TEXT,
  desensitized_name TEXT,
  material_configured INTEGER NOT NULL DEFAULT 0,
  standard_ids TEXT NOT NULL DEFAULT '[]',
  attachment_ids TEXT NOT NULL DEFAULT '[]',
  snapshot_attempt_id TEXT NOT NULL DEFAULT '',
  error_code      TEXT,
  error_message   TEXT,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_audit_documents_owner
  ON audit_documents(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_audit_documents_status
  ON audit_documents(user_id, status);
"""


def _now() -> str:
    """Return a UTC ISO timestamp."""
    return datetime.now(timezone.utc).isoformat()


def _row_to_document(row: sqlite3.Row) -> dict[str, Any]:
    """Convert one SQLite row into a JSON-safe document record."""
    document = dict(row)
    raw_summary = document.get("grade_summary")
    if raw_summary:
        try:
            document["grade_summary"] = json.loads(raw_summary)
        except (TypeError, ValueError):
            document["grade_summary"] = {}
    else:
        document["grade_summary"] = {}
    for key in ("standard_ids", "attachment_ids"):
        try:
            value = json.loads(document.get(key) or "[]")
        except (TypeError, ValueError):
            value = []
        document[key] = value if isinstance(value, list) else []
    document["material_configured"] = bool(document.get("material_configured"))
    return document


class DocumentStore:
    """Provider-private document index stored next to the provider data files."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "audit.db"
        self._init()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def _init(self) -> None:
        with self._connect() as connection:
            connection.executescript(_SCHEMA)
            # Serialize schema inspection and ALTER together so concurrent provider
            # workers cannot both observe a missing migration column.
            connection.execute("BEGIN IMMEDIATE")
            try:
                columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(audit_documents)")
                }
                for name in (
                    "desensitized_path", "desensitized_name", "material_configured",
                    "standard_ids", "attachment_ids", "snapshot_attempt_id",
                    "report_format", "report_generated_at",
                ):
                    if name not in columns:
                        declaration = "INTEGER NOT NULL DEFAULT 0" if name == "material_configured" else (
                            "TEXT NOT NULL DEFAULT '[]'" if name in {"standard_ids", "attachment_ids"}
                            else "TEXT NOT NULL DEFAULT ''" if name in {"desensitized_path", "desensitized_name", "snapshot_attempt_id", "report_format"}
                            else "TEXT"
                        )
                        connection.execute(f"ALTER TABLE audit_documents ADD COLUMN {name} {declaration}")
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS audit_attachments ("
                    "id TEXT PRIMARY KEY, document_id TEXT NOT NULL, user_id TEXT NOT NULL, "
                    "file_name TEXT NOT NULL, file_path TEXT NOT NULL, extension TEXT NOT NULL, "
                    "size INTEGER NOT NULL, sha256 TEXT NOT NULL, created_at TEXT NOT NULL, "
                    "FOREIGN KEY(document_id) REFERENCES audit_documents(id) ON DELETE CASCADE)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS ix_audit_attachments_owner "
                    "ON audit_attachments(document_id, user_id, created_at)"
                )
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS audit_material_drafts ("
                    "id TEXT PRIMARY KEY, document_id TEXT NOT NULL, user_id TEXT NOT NULL, "
                    "revision INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
                    "UNIQUE(document_id,user_id))"
                )
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS audit_material_draft_items ("
                    "draft_id TEXT NOT NULL, standard_id TEXT NOT NULL, "
                    "PRIMARY KEY(draft_id,standard_id), FOREIGN KEY(draft_id) "
                    "REFERENCES audit_material_drafts(id) ON DELETE CASCADE)"
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def create(self, document: dict[str, Any]) -> dict[str, Any]:
        """Insert one document record and return it."""
        now = _now()
        record = {
            "id": document.get("id") or uuid.uuid4().hex,
            "user_id": document["user_id"],
            "tenant_id": document.get("tenant_id", ""),
            "file_name": document["file_name"],
            "file_path": document["file_path"],
            "extension": document["extension"],
            "size": int(document.get("size") or 0),
            "sha256": document["sha256"],
            "pages": document.get("pages"),
            "report_no": document.get("report_no") or "",
            "status": document.get("status") or "pending",
            "run_id": document.get("run_id") or "",
            "progress": int(document.get("progress") or 0),
            "progress_text": document.get("progress_text") or "",
            "findings_total": int(document.get("findings_total") or 0),
            "findings_review": int(document.get("findings_review") or 0),
            "grade_summary": json.dumps(document.get("grade_summary") or {}, ensure_ascii=False),
            "report_path": document.get("report_path") or "",
            "report_name": document.get("report_name") or "",
            "report_format": document.get("report_format") or Path(str(document.get("report_path") or "")).suffix.lstrip("."),
            "report_generated_at": document.get("report_generated_at"),
            "desensitized_path": document.get("desensitized_path") or "",
            "desensitized_name": document.get("desensitized_name") or "",
            "material_configured": int(bool(document.get("material_configured", False))),
            "standard_ids": json.dumps(document.get("standard_ids") or [], ensure_ascii=False),
            "attachment_ids": json.dumps(document.get("attachment_ids") or [], ensure_ascii=False),
            "snapshot_attempt_id": document.get("snapshot_attempt_id") or "",
            "error_code": document.get("error_code") or "",
            "error_message": document.get("error_message") or "",
            "created_at": now,
            "updated_at": now,
        }
        columns = ", ".join(record.keys())
        placeholders = ", ".join("?" for _ in record)
        with self._connect() as connection:
            connection.execute(
                f"INSERT INTO audit_documents ({columns}) VALUES ({placeholders})",
                tuple(record.values()),
            )
        return self.get(record["id"], record["user_id"]) or record

    def get(self, document_id: str, user_id: str) -> Optional[dict[str, Any]]:
        """Return one document owned by the user."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM audit_documents WHERE id = ? AND user_id = ?",
                (document_id, user_id),
            ).fetchone()
        return _row_to_document(row) if row is not None else None

    def list(
        self,
        user_id: str,
        *,
        query: str = "",
        status: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Return a filtered, paginated document list."""
        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size or 20), 100))
        where = ["user_id = ?"]
        params: list[Any] = [user_id]
        if status:
            where.append("status = ?")
            params.append(status)
        normalized_query = str(query or "").strip()
        if normalized_query:
            where.append("(file_name LIKE ? OR report_no LIKE ?)")
            like = f"%{normalized_query}%"
            params.extend([like, like])
        where_sql = " AND ".join(where)
        with self._connect() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) FROM audit_documents WHERE {where_sql}",
                tuple(params),
            ).fetchone()[0]
            rows = connection.execute(
                f"SELECT * FROM audit_documents WHERE {where_sql} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                tuple(params + [page_size, (page - 1) * page_size]),
            ).fetchall()
        return {
            "items": [_row_to_document(row) for row in rows],
            "total": int(total),
            "page": page,
            "page_size": page_size,
        }

    def update(self, document_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        """Update mutable document fields."""
        if not fields:
            return None
        if "grade_summary" in fields and not isinstance(fields["grade_summary"], str):
            fields["grade_summary"] = json.dumps(fields["grade_summary"] or {}, ensure_ascii=False)
        for key in ("standard_ids", "attachment_ids"):
            if key in fields and not isinstance(fields[key], str):
                fields[key] = json.dumps(fields[key] or [], ensure_ascii=False)
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        with self._connect() as connection:
            connection.execute(
                f"UPDATE audit_documents SET {assignments} WHERE id = ?",
                tuple(list(fields.values()) + [document_id]),
            )
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM audit_documents WHERE id = ?", (document_id,),
            ).fetchone()
        return _row_to_document(row) if row is not None else None

    def set_material_selection(
        self, document_id: str, user_id: str, standard_ids: list[str], attachment_ids: list[str],
    ) -> Optional[dict[str, Any]]:
        """Persist explicit per-document shared and attachment selections."""
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE audit_documents SET material_configured = 1, standard_ids = ?, "
                "attachment_ids = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (json.dumps(standard_ids, ensure_ascii=False), json.dumps(attachment_ids, ensure_ascii=False),
                 _now(), document_id, user_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get(document_id, user_id)

    def reserve_audit(self, document_id: str, user_id: str) -> bool:
        """Atomically reserve a non-running owned report before snapshot I/O."""
        with self._connect() as connection:
            cursor = connection.execute("UPDATE audit_documents SET status='running',progress=1,"
                "progress_text='正在准备审核',updated_at=? WHERE id=? AND user_id=? AND status!='running'",
                (_now(), document_id, user_id))
            return cursor.rowcount == 1

    def get_or_create_material_draft(self, document_id: str, user_id: str,
                                     default_ids: list[str]) -> dict[str, Any] | None:
        """Load or create one persistent material draft, preserving explicit empty selection."""
        now = _now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM audit_material_drafts WHERE document_id=? AND user_id=?",
                                     (document_id, user_id)).fetchone()
            if row is None:
                draft_id = uuid.uuid4().hex
                connection.execute("INSERT INTO audit_material_drafts VALUES(?,?,?,?,?,?)",
                                   (draft_id, document_id, user_id, 1, now, now))
                connection.executemany("INSERT INTO audit_material_draft_items(draft_id,standard_id) VALUES(?,?)",
                                       [(draft_id, ident) for ident in dict.fromkeys(default_ids)])
                row = connection.execute("SELECT * FROM audit_material_drafts WHERE id=?", (draft_id,)).fetchone()
            items = connection.execute("SELECT standard_id FROM audit_material_draft_items WHERE draft_id=? ORDER BY standard_id",
                                       (row["id"],)).fetchall()
        return {**dict(row), "standard_ids": [item[0] for item in items]}

    def update_material_draft(self, draft_id: str, document_id: str, user_id: str, revision: int,
                              *, add_ids: list[str] = (), remove_ids: list[str] = (),
                              replace_ids: list[str] | None = None) -> dict[str, Any]:
        """Update a draft only at its current revision, returning 409 on stale writers."""
        from errors import ProviderError
        now = _now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT revision FROM audit_material_drafts WHERE id=? AND document_id=? AND user_id=?",
                                     (draft_id, document_id, user_id)).fetchone()
            if row is None:
                raise ProviderError("Material draft not found.", status_code=404, code="draft_not_found")
            parent = connection.execute("SELECT status FROM audit_documents WHERE id=? AND user_id=?",
                                        (document_id, user_id)).fetchone()
            if parent is None:
                raise ProviderError("Document not found.", status_code=404, code="document_not_found")
            if parent["status"] == "running":
                raise ProviderError("Material selection is frozen while the audit is running.",
                                    status_code=409, code="document_running")
            if int(row[0]) != int(revision):
                raise ProviderError("Material draft changed in another window; reload it.", status_code=409, code="draft_revision_conflict")
            if replace_ids is not None:
                connection.execute("DELETE FROM audit_material_draft_items WHERE draft_id=?", (draft_id,))
                connection.executemany("INSERT INTO audit_material_draft_items(draft_id,standard_id) VALUES(?,?)",
                                       [(draft_id, ident) for ident in dict.fromkeys(replace_ids)])
            else:
                connection.executemany("INSERT OR IGNORE INTO audit_material_draft_items(draft_id,standard_id) VALUES(?,?)",
                                       [(draft_id, ident) for ident in dict.fromkeys(add_ids)])
                connection.executemany("DELETE FROM audit_material_draft_items WHERE draft_id=? AND standard_id=?",
                                       [(draft_id, ident) for ident in dict.fromkeys(remove_ids)])
            connection.execute("UPDATE audit_material_drafts SET revision=revision+1,updated_at=? WHERE id=?", (now, draft_id))
            row = connection.execute("SELECT * FROM audit_material_drafts WHERE id=?", (draft_id,)).fetchone()
            items = connection.execute("SELECT standard_id FROM audit_material_draft_items WHERE draft_id=? ORDER BY standard_id",
                                       (draft_id,)).fetchall()
        return {**dict(row), "standard_ids": [item[0] for item in items]}

    def material_draft(self, document_id: str, user_id: str, draft_id: str) -> dict[str, Any] | None:
        """Return a draft owned by the requesting report owner."""
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM audit_material_drafts WHERE id=? AND document_id=? AND user_id=?",
                                     (draft_id, document_id, user_id)).fetchone()
            if row is None:
                return None
            items = connection.execute("SELECT standard_id FROM audit_material_draft_items WHERE draft_id=? ORDER BY standard_id",
                                       (draft_id,)).fetchall()
        return {**dict(row), "standard_ids": [item[0] for item in items]}

    def current_material_draft(self, document_id: str, user_id: str) -> dict[str, Any] | None:
        """Return the single active draft for an owned report, if one exists."""
        with self._connect() as connection:
            row = connection.execute("SELECT id FROM audit_material_drafts WHERE document_id=? AND user_id=?",
                                     (document_id, user_id)).fetchone()
        return self.material_draft(document_id, user_id, row[0]) if row else None

    def create_attachment(self, record: dict[str, Any]) -> dict[str, Any]:
        """Register one file owned by a report and its owner."""
        value = {**record, "created_at": record.get("created_at") or _now()}
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO audit_attachments "
                "(id, document_id, user_id, file_name, file_path, extension, size, sha256, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                tuple(value[key] for key in (
                    "id", "document_id", "user_id", "file_name", "file_path", "extension",
                    "size", "sha256", "created_at",
                )),
            )
        return value

    def list_attachments(self, document_id: str, user_id: str) -> list[dict[str, Any]]:
        """List attachments owned by one document and user."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_attachments WHERE document_id = ? AND user_id = ? "
                "ORDER BY created_at, id", (document_id, user_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_attachments_page(self, document_id: str, user_id: str, *, page: int = 1,
                              page_size: int = 20) -> dict[str, Any]:
        """Return one owner-scoped attachment page and total."""
        page = max(1, int(page))
        page_size = max(1, min(int(page_size), 100))
        with self._connect() as connection:
            total = connection.execute("SELECT COUNT(*) FROM audit_attachments WHERE document_id=? AND user_id=?",
                                       (document_id, user_id)).fetchone()[0]
            rows = connection.execute("SELECT * FROM audit_attachments WHERE document_id=? AND user_id=? "
                "ORDER BY created_at,id LIMIT ? OFFSET ?",
                (document_id, user_id, page_size, (page - 1) * page_size)).fetchall()
        return {"items": [dict(row) for row in rows], "total": total, "page": page, "page_size": page_size}

    def get_attachment(self, document_id: str, attachment_id: str, user_id: str) -> Optional[dict[str, Any]]:
        """Return one owned attachment, or None when it belongs elsewhere."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM audit_attachments WHERE id = ? AND document_id = ? AND user_id = ?",
                (attachment_id, document_id, user_id),
            ).fetchone()
        return dict(row) if row is not None else None

    def delete_attachment(self, document_id: str, attachment_id: str, user_id: str) -> Optional[dict[str, Any]]:
        """Remove an attachment row and return its record for current-file cleanup."""
        from errors import ProviderError
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            parent = connection.execute("SELECT status FROM audit_documents WHERE id=? AND user_id=?",
                                        (document_id, user_id)).fetchone()
            if parent is None:
                return None
            if parent["status"] == "running":
                raise ProviderError("Cannot change attachments while the audit is running.",
                                    status_code=409, code="document_running")
            row = connection.execute("SELECT * FROM audit_attachments WHERE id=? AND document_id=? AND user_id=?",
                                     (attachment_id, document_id, user_id)).fetchone()
            if row is None:
                return None
            record = dict(row)
            connection.execute(
                "DELETE FROM audit_attachments WHERE id = ? AND document_id = ? AND user_id = ?",
                (attachment_id, document_id, user_id),
            )
            row = connection.execute(
                "SELECT attachment_ids FROM audit_documents WHERE id = ? AND user_id = ?",
                (document_id, user_id),
            ).fetchone()
            if row is not None:
                try:
                    selected = json.loads(row["attachment_ids"] or "[]")
                except ValueError:
                    selected = []
                if attachment_id in selected:
                    selected.remove(attachment_id)
                    connection.execute(
                        "UPDATE audit_documents SET attachment_ids = ?, updated_at = ? "
                        "WHERE id = ? AND user_id = ?",
                        (json.dumps(selected, ensure_ascii=False), _now(), document_id, user_id),
                    )
        return record

    def has_running(self, user_id: str) -> bool:
        """Return whether the user already has a running audit."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM audit_documents WHERE user_id = ? AND status = 'running' LIMIT 1",
                (user_id,),
            ).fetchone()
        return row is not None

    def fail_interrupted(self, user_id: str, document: dict[str, Any] | None = None) -> None:
        """Fail orphaned audits, optionally matching a previously observed row."""
        where = "user_id = ? AND status = 'running'"
        params = [_now(), user_id]
        if document is not None:
            where += " AND id = ? AND updated_at = ?"
            params.extend((document["id"], document["updated_at"]))
        with self._connect() as connection:
            connection.execute(
                "UPDATE audit_documents SET status = 'failed', progress = 100, "
                "progress_text = '审核中断', error_code = 'host_restarted', "
                f"error_message = '服务已重启，请重新审核。', updated_at = ? WHERE {where}",
                params,
            )

    def delete(self, document_id: str, user_id: str) -> bool:
        """Delete one owned document row."""
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM audit_attachments WHERE document_id = ? AND user_id = ? "
                "AND EXISTS (SELECT 1 FROM audit_documents WHERE id = ? AND user_id = ? AND status != 'running')",
                (document_id, user_id, document_id, user_id),
            )
            cursor = connection.execute(
                "DELETE FROM audit_documents WHERE id = ? AND user_id = ? AND status != 'running'",
                (document_id, user_id),
            )
            if cursor.rowcount:
                draft_rows = connection.execute("SELECT id FROM audit_material_drafts WHERE document_id=? AND user_id=?",
                                                (document_id, user_id)).fetchall()
                draft_ids = [row[0] for row in draft_rows]
                if draft_ids:
                    marks = ",".join("?" for _ in draft_ids)
                    connection.execute(f"DELETE FROM audit_material_draft_items WHERE draft_id IN ({marks})", draft_ids)
                    connection.execute(f"DELETE FROM audit_material_drafts WHERE id IN ({marks})", draft_ids)
            return cursor.rowcount > 0
