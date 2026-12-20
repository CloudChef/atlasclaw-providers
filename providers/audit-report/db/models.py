# -*- coding: utf-8 -*-
"""SQLAlchemy table declarations; engines and sessions belong to AtlasClaw core."""
from __future__ import annotations

from sqlalchemy import Boolean, Column, ForeignKey, Index, Integer, MetaData, String, Table, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import LONGTEXT

LONG_TEXT = Text().with_variant(LONGTEXT(), "mysql")
metadata = MetaData()


def _table(name: str, *columns: Column) -> Table:
    return Table(name, metadata, *columns)


documents = _table(
    "documents", Column("id", String(128), primary_key=True), Column("owner_id", String(128), nullable=False),
    Column("tenant_id", String(128), nullable=False, default="default"), Column("file_name", LONG_TEXT, nullable=False),
    Column("file_path", LONG_TEXT, nullable=False), Column("extension", String(32), nullable=False), Column("size", Integer, nullable=False),
    Column("sha256", String(128), nullable=False), Column("pages", Integer), Column("report_no", String(256)),
    Column("status", String(32), nullable=False), Column("run_id", String(256)), Column("progress", Integer, nullable=False, default=0),
    Column("progress_text", LONG_TEXT, nullable=False, default=""), Column("findings_total", Integer, nullable=False, default=0),
    Column("findings_review", Integer, nullable=False, default=0), Column("grade_summary", LONG_TEXT), Column("report_path", LONG_TEXT),
    Column("report_name", LONG_TEXT), Column("report_format", String(32), nullable=False, default=""), Column("report_generated_at", LONG_TEXT),
    Column("desensitized_path", LONG_TEXT), Column("desensitized_name", LONG_TEXT), Column("material_configured", Boolean, nullable=False, default=False),
    Column("standard_ids", LONG_TEXT, nullable=False, default="[]"), Column("attachment_ids", LONG_TEXT, nullable=False, default="[]"),
    Column("snapshot_attempt_id", String(256), nullable=False, default=""), Column("error_code", String(128)), Column("error_message", LONG_TEXT),
    Column("created_at", String(64), nullable=False), Column("updated_at", String(64), nullable=False),
)
attachments = _table("attachments", Column("id", String(128), primary_key=True), Column("document_id", String(128), ForeignKey("documents.id"), nullable=False), Column("owner_id", String(128), nullable=False), Column("file_name", String(512), nullable=False), Column("file_path", LONG_TEXT, nullable=False), Column("extension", String(32), nullable=False), Column("size", Integer, nullable=False), Column("sha256", String(128), nullable=False), Column("created_at", String(64), nullable=False))
material_drafts = _table("material_drafts", Column("id", String(128), primary_key=True), Column("document_id", String(128), ForeignKey("documents.id"), nullable=False), Column("owner_id", String(128), nullable=False), Column("revision", Integer, nullable=False), Column("created_at", String(64), nullable=False), Column("updated_at", String(64), nullable=False), UniqueConstraint("document_id", "owner_id", name="uq_material_drafts_document_owner"))
material_draft_items = _table("material_draft_items", Column("draft_id", String(128), ForeignKey("material_drafts.id"), primary_key=True), Column("standard_id", String(128), primary_key=True))
library_documents = _table("library_documents", Column("id", String(128), primary_key=True), Column("file_name", String(512), nullable=False), Column("file_path", LONG_TEXT, nullable=False), Column("extension", String(32), nullable=False), Column("size", Integer, nullable=False), Column("sha256", String(128), nullable=False), Column("uploaded_by", String(128), nullable=False), Column("created_at", String(64), nullable=False), Column("updated_at", String(64), nullable=False), Column("read_status", String(32), nullable=False), Column("read_error", LONG_TEXT, nullable=False), Column("pack", LONG_TEXT, nullable=False), Column("payload", LONG_TEXT, nullable=False), Column("deleted_at", String(64)))
library_tags = _table("library_tags", Column("id", String(128), primary_key=True), Column("name", String(512), nullable=False), Column("normalized_name", String(512), nullable=False), Column("created_by", String(128), nullable=False), Column("created_at", String(64), nullable=False), Column("updated_at", String(64), nullable=False), UniqueConstraint("normalized_name", name="uq_library_tags_normalized_name"))
library_document_tags = _table("library_document_tags", Column("document_id", String(128), ForeignKey("library_documents.id"), primary_key=True), Column("tag_id", String(128), ForeignKey("library_tags.id"), primary_key=True))
library_document_roles = _table("library_document_roles", Column("document_id", String(128), ForeignKey("library_documents.id"), primary_key=True), Column("role_scope", String(128), primary_key=True), Column("role_id", String(128), primary_key=True), Column("granted_by", String(128), nullable=False), Column("granted_at", String(64), nullable=False))
library_changes = _table("library_changes", Column("id", String(128), primary_key=True), Column("actor_id", String(128), nullable=False), Column("action", String(128), nullable=False), Column("affected_ids", LONG_TEXT, nullable=False), Column("created_at", String(64), nullable=False))
report_audit = _table(
    "report_audit",
    Column("id", String(128), primary_key=True),
    Column("tenant_id", String(128), nullable=False, default="default"),
    Column("record_type", String(32), nullable=False, default="event"),
    Column("actor_id", String(128), nullable=False, default=""),
    Column("actor_name", String(256), nullable=False, default=""),
    Column("client_ip", String(64), nullable=False, default=""),
    Column("category", String(64), nullable=False, default=""),
    Column("action", String(128), nullable=False, default=""),
    Column("target_type", String(64), nullable=False, default=""),
    Column("target_id", String(128), nullable=False, default=""),
    Column("target_name", String(512), nullable=False, default=""),
    Column("document_id", String(128), nullable=False, default=""),
    Column("status", String(32), nullable=False, default="success"),
    Column("summary", LONG_TEXT, nullable=False, default=""),
    Column("payload", LONG_TEXT, nullable=False, default="{}"),
    Column("created_at", String(64), nullable=False),
)

TABLES = {name: table for name, table in (("documents", documents), ("attachments", attachments), ("material_drafts", material_drafts), ("material_draft_items", material_draft_items), ("library_documents", library_documents), ("library_tags", library_tags), ("library_document_tags", library_document_tags), ("library_document_roles", library_document_roles), ("library_changes", library_changes), ("report_audit", report_audit))}

Index("ix_documents_owner_created", documents.c.owner_id, documents.c.created_at, documents.c.id)
Index("ix_documents_owner_status", documents.c.owner_id, documents.c.status)
Index("ix_attachments_document_owner", attachments.c.document_id, attachments.c.owner_id, attachments.c.created_at)
Index("ix_library_documents_order", library_documents.c.deleted_at, library_documents.c.created_at, library_documents.c.id)
Index("ix_library_document_tags_tag", library_document_tags.c.tag_id, library_document_tags.c.document_id)
Index("ix_library_document_roles_role", library_document_roles.c.role_scope, library_document_roles.c.role_id, library_document_roles.c.document_id)
Index("ix_report_audit_type_created", report_audit.c.record_type, report_audit.c.created_at, report_audit.c.id)
Index("ix_report_audit_doc_created", report_audit.c.document_id, report_audit.c.created_at)
Index("ix_report_audit_cat_created", report_audit.c.category, report_audit.c.created_at)
