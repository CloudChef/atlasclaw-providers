# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Async repository for provider-owned audit documents."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any


class HostDocumentRepository:
    """Async document repository backed exclusively by Core's scoped DB service."""

    resource = "documents"

    def __init__(self, host: Any) -> None:
        self.host = host
        self.db = getattr(host, "db", None)
        if self.db is None:
            raise RuntimeError("Core host database service is required")

    @property
    def task_scope(self) -> str:
        """Return a stable in-process identity for this Core owner namespace."""
        namespace = getattr(self.db, "namespace_for", None)
        instance_scope = namespace(self.resource) if callable(namespace) else str(getattr(self.db, "instance", "default"))
        return ":".join((str(getattr(self.db, "provider_type", "audit-report")),
                         instance_scope, str(getattr(self.db, "user_id", ""))))

    def _decode(self, record: dict[str, Any] | None) -> dict[str, Any] | None:
        if record is None:
            return None
        value = dict(record)
        current_user = getattr(getattr(self.host, "user", None), "user_id", None)
        value["user_id"] = str(current_user or value.get("owner_id", ""))
        for key, default in (("grade_summary", {}), ("standard_ids", []), ("attachment_ids", [])):
            raw = value.get(key, default)
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except (TypeError, ValueError):
                    raw = default
            value[key] = raw if isinstance(raw, (dict, list)) else default
        value["material_configured"] = bool(value.get("material_configured", False))
        return value

    async def _all(self, resource: str, filters: dict[str, Any], db: Any = None,
                   order_by: list[tuple[str, str]] | None = None) -> list[dict[str, Any]]:
        """Read every matching row by exhausting bounded service pages."""
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            result = await (db or self.db).query(resource, filters=filters, order_by=order_by or (),
                                                 page=page, page_size=100)
            batch = result.get("items", [])
            rows.extend(batch)
            if len(rows) >= int(result.get("total", 0)) or not batch:
                return rows
            page += 1

    async def get(self, document_id: str, user_id: str) -> dict[str, Any] | None:
        if not self._matches_user(user_id):
            return None
        row = await self.db.get(self.resource, document_id)
        if row is None:
            return None
        return self._decode(row)

    def _matches_user(self, user_id: str) -> bool:
        owner = str(getattr(getattr(self.host, "user", None), "user_id", "") or "")
        return bool(owner) and str(user_id or "") == owner

    async def delete(self, document_id: str, user_id: str) -> bool:
        document = await self.get(document_id, user_id)
        if document is None or document.get("status") in {"running", "preparing"}:
            return False
        async with self.db.transaction() as tx:
            claimed = await tx.compare_and_update(self.resource, document_id,
                {"status": document.get("status"), "updated_at": document.get("updated_at")},
                {"status": document.get("status"), "updated_at": document.get("updated_at")})
            if not claimed:
                return False
            attachments = await self._all("attachments", {"document_id": {"eq": document_id}}, tx)
            for row in attachments:
                await tx.delete("attachments", row["id"])
            drafts = await self._all("material_drafts", {"document_id": {"eq": document_id}}, tx)
            for draft in drafts:
                items = await self._all("material_draft_items", {"draft_id": {"eq": draft["id"]}}, tx)
                for item in items:
                    await tx.delete("material_draft_items", {"draft_id": draft["id"], "standard_id": item["standard_id"]})
                await tx.delete("material_drafts", draft["id"])
            return await tx.delete(self.resource, document_id)

    async def create_attachment(self, record: dict[str, Any]) -> dict[str, Any]:
        values = dict(record)
        values.pop("owner_id", None)
        values.pop("user_id", None)
        values.setdefault("id", uuid.uuid4().hex)
        values.setdefault("created_at", datetime.now(timezone.utc).isoformat())
        return await self.db.create("attachments", values)

    async def list_attachments(self, document_id: str, user_id: str) -> list[dict[str, Any]]:
        if not self._matches_user(user_id):
            return []
        return await self._all("attachments", {"document_id": {"eq": document_id}},
                               order_by=[("created_at", "asc"), ("id", "asc")])

    async def list_attachments_for_documents(
        self, document_ids: list[str], user_id: str,
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch-load attachments for a page of documents in a single SQL IN query."""
        if not self._matches_user(user_id) or not document_ids:
            return {}
        unique_ids = list(dict.fromkeys(str(x) for x in document_ids if str(x).strip()))
        if not unique_ids:
            return {}
        rows = await self._all(
            "attachments",
            {"document_id": {"in": unique_ids}},
            order_by=[("created_at", "asc"), ("id", "asc")],
        )
        grouped: dict[str, list[dict[str, Any]]] = {did: [] for did in unique_ids}
        for row in rows:
            did = str(row.get("document_id") or "")
            if did in grouped:
                grouped[did].append(row)
        return grouped

    async def get_attachment(self, document_id: str, attachment_id: str, user_id: str) -> dict[str, Any] | None:
        if not self._matches_user(user_id):
            return None
        row = await self.db.get("attachments", attachment_id)
        if row is None or row.get("document_id") != document_id:
            return None
        return row

    async def delete_attachment(self, document_id: str, attachment_id: str, user_id: str) -> bool:
        return await self.delete_attachment_record(document_id, attachment_id, user_id) is not None

    async def delete_attachment_record(self, document_id: str, attachment_id: str, user_id: str) -> dict[str, Any] | None:
        record = await self.get_attachment(document_id, attachment_id, user_id)
        if record is None:
            return None
        parent = await self.get(document_id, user_id)
        if parent and parent.get("status") in {"running", "preparing"}:
            from errors import ProviderError
            raise ProviderError("Cannot change attachments while the audit is running.", status_code=409, code="document_running")
        selected = list(parent.get("attachment_ids") or [])
        if attachment_id in selected:
            selected.remove(attachment_id)
        next_status = "pending" if parent.get("status") == "awaiting_confirmation" else parent.get("status")
        async with self.db.transaction() as tx:
            claimed = await tx.compare_and_update(self.resource, document_id,
                {"status": parent.get("status"), "updated_at": parent.get("updated_at")},
                {"status": next_status, "updated_at": parent.get("updated_at")})
            if not claimed or parent.get("status") in {"running", "preparing"}:
                from errors import ProviderError
                raise ProviderError("Cannot change attachments while the audit is running.", status_code=409, code="document_running")
            await tx.delete("attachments", attachment_id)
            updates: dict[str, Any] = {}
            if selected != parent.get("attachment_ids"):
                updates["attachment_ids"] = json.dumps(selected, ensure_ascii=False)
            if next_status != parent.get("status"):
                updates["status"] = next_status
                updates["progress"] = 0
                updates["progress_text"] = "附件已变更，请重新执行文档脱敏"
            if updates:
                updates["updated_at"] = datetime.now(timezone.utc).isoformat()
                await tx.update(self.resource, document_id, updates)
        return record

    async def get_or_create_material_draft(self, document_id: str, user_id: str,
                                           default_ids: list[str]) -> dict[str, Any] | None:
        if not self._matches_user(user_id):
            return None
        found = await self.db.query("material_drafts", filters={"document_id": {"eq": document_id}},
                                    page=1, page_size=1)
        rows = found.get("items", [])
        if rows:
            draft = rows[0]
        else:
            try:
                async with self.db.transaction() as tx:
                    draft = await tx.create("material_drafts", {"id": uuid.uuid4().hex, "document_id": document_id, "revision": 1,
                        "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()})
                    for standard_id in dict.fromkeys(default_ids):
                        await tx.create("material_draft_items", {"draft_id": draft["id"], "standard_id": standard_id})
            except Exception:
                # The document_id uniqueness constraint arbitrates concurrent first loads.
                found = await self.db.query("material_drafts", filters={"document_id": {"eq": document_id}},
                                            page=1, page_size=1)
                rows = found.get("items", [])
                if not rows:
                    raise
                draft = rows[0]
        items = await self._all("material_draft_items", {"draft_id": {"eq": draft["id"]}},
                                order_by=[("standard_id", "asc")])
        return {**draft, "standard_ids": [item["standard_id"] for item in items]}

    async def material_draft(self, document_id: str, user_id: str, draft_id: str) -> dict[str, Any] | None:
        if not self._matches_user(user_id):
            return None
        row = await self.db.get("material_drafts", draft_id)
        if row is None or row.get("document_id") != document_id:
            return None
        items = await self._all("material_draft_items", {"draft_id": {"eq": draft_id}},
                                order_by=[("standard_id", "asc")])
        return {**row, "standard_ids": [item["standard_id"] for item in items]}

    async def current_material_draft(self, document_id: str, user_id: str) -> dict[str, Any] | None:
        if not self._matches_user(user_id):
            return None
        result = await self.db.query("material_drafts", filters={"document_id": {"eq": document_id}}, page=1, page_size=1)
        return await self.material_draft(document_id, user_id, result["items"][0]["id"]) if result.get("items") else None

    async def update_material_draft(self, draft_id: str, document_id: str, user_id: str, revision: int, *, add_ids: list[str] = (), remove_ids: list[str] = (), replace_ids: list[str] | None = None) -> dict[str, Any]:
        draft = await self.material_draft(document_id, user_id, draft_id)
        if draft is None:
            from errors import ProviderError
            raise ProviderError("Material draft not found.", status_code=404, code="draft_not_found")
        parent = await self.get(document_id, user_id)
        if parent is None:
            from errors import ProviderError
            raise ProviderError("Document not found.", status_code=404, code="document_not_found")
        if parent.get("status") in {"running", "preparing"}:
            from errors import ProviderError
            raise ProviderError("Material selection is frozen while the audit is running.", status_code=409, code="document_running")
        if int(draft.get("revision", 0)) != int(revision):
            from errors import ProviderError
            raise ProviderError("Material draft changed in another window; reload it.", status_code=409, code="draft_revision_conflict")
        selected = set(replace_ids if replace_ids is not None else draft["standard_ids"])
        if replace_ids is None:
            selected.update(add_ids); selected.difference_update(remove_ids)
        next_status = "pending" if parent.get("status") == "awaiting_confirmation" else parent.get("status")
        parent_updates: dict[str, Any] = {"status": next_status, "updated_at": datetime.now(timezone.utc).isoformat() if next_status != parent.get("status") else parent.get("updated_at")}
        if next_status != parent.get("status"):
            parent_updates["progress"] = 0
            parent_updates["progress_text"] = "所选资料已变更，请重新执行文档脱敏"
        async with self.db.transaction() as tx:
            parent_claimed = await tx.compare_and_update(self.resource, document_id,
                {"status": parent.get("status"), "updated_at": parent.get("updated_at")},
                parent_updates)
            if not parent_claimed or parent.get("status") in {"running", "preparing"}:
                from errors import ProviderError
                raise ProviderError("Material selection is frozen while the audit is running.", status_code=409, code="document_running")
            changed = await tx.compare_and_update("material_drafts", draft_id,
                {"revision": int(revision)}, {"revision": int(revision) + 1,
                    "updated_at": datetime.now(timezone.utc).isoformat()})
            if not changed:
                from errors import ProviderError
                raise ProviderError("Material draft changed in another window; reload it.", status_code=409, code="draft_revision_conflict")
            for ident in draft["standard_ids"]:
                await tx.delete("material_draft_items", {"draft_id": draft_id, "standard_id": ident})
            for ident in sorted(selected):
                await tx.create("material_draft_items", {"draft_id": draft_id, "standard_id": ident})
        return await self.material_draft(document_id, user_id, draft_id) or draft

    async def list_attachments_page(self, document_id: str, user_id: str, *, page: int = 1, page_size: int = 20) -> dict[str, Any]:
        if not self._matches_user(user_id):
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        result = await self.db.query("attachments", filters={"document_id": {"eq": document_id}}, order_by=[("created_at", "asc"), ("id", "asc")], page=page, page_size=min(page_size, 500))
        return result

    async def fail_interrupted(self, user_id: str, document: dict[str, Any]) -> dict[str, Any] | None:
        current_status = str(document.get("status") or "")
        if current_status not in {"running", "preparing"}:
            return await self.get(document["id"], user_id)
        is_preparing = current_status == "preparing"
        await self.db.compare_and_update(
            self.resource, document["id"],
            {"status": current_status, "updated_at": document.get("updated_at")},
            {"status": "failed", "error_code": "host_restarted",
             "error_message": "The audit host restarted before completion.", "progress": 100,
             "progress_text": "脱敏准备中断" if is_preparing else "审核中断",
             "updated_at": datetime.now(timezone.utc).isoformat()},
        )
        return await self.get(document["id"], user_id)

    async def create(self, document: dict[str, Any]) -> dict[str, Any]:
        values = dict(document)
        values.pop("owner_id", None)
        values.pop("user_id", None)
        values.pop("tenant_id", None)
        values.setdefault("id", uuid.uuid4().hex)
        now = datetime.now(timezone.utc).isoformat()
        values.setdefault("created_at", now)
        values.setdefault("updated_at", now)
        values.setdefault("status", "pending")
        values.setdefault("progress", 0)
        values.setdefault("progress_text", "")
        values.setdefault("findings_total", 0)
        values.setdefault("findings_review", 0)
        values.setdefault("size", 0)
        values.setdefault("sha256", "")
        values.setdefault("extension", "")
        values.setdefault("grade_summary", {})
        values.setdefault("standard_ids", [])
        values.setdefault("attachment_ids", [])
        values.setdefault("material_configured", False)
        values.setdefault("report_format", "")
        values.setdefault("snapshot_attempt_id", "")
        for key in ("grade_summary", "standard_ids", "attachment_ids"):
            if isinstance(values.get(key), (dict, list)):
                values[key] = json.dumps(values[key], ensure_ascii=False)
        row = await self.db.create(self.resource, values)
        return self._decode(row) or row

    async def update(self, document_id: str, **fields: Any) -> dict[str, Any] | None:
        values = dict(fields)
        values.pop("owner_id", None)
        values.pop("user_id", None)
        values.pop("tenant_id", None)
        values["updated_at"] = datetime.now(timezone.utc).isoformat()
        for key in ("grade_summary", "standard_ids", "attachment_ids"):
            if isinstance(values.get(key), (dict, list)):
                values[key] = json.dumps(values[key], ensure_ascii=False)
        return self._decode(await self.db.update(self.resource, document_id, values))

    async def set_material_selection(self, document_id: str, user_id: str, standard_ids: list[str],
                                     attachment_ids: list[str], *, reserved: bool = False) -> dict[str, Any] | None:
        document = await self.get(document_id, user_id)
        if document is None or (document.get("status") in {"running", "preparing"}) != reserved:
            return None
        values = {"standard_ids": json.dumps(standard_ids, ensure_ascii=False),
            "attachment_ids": json.dumps(attachment_ids, ensure_ascii=False), "material_configured": True,
            "updated_at": datetime.now(timezone.utc).isoformat()}
        changed = await self.db.compare_and_update(self.resource, document_id,
            {"status": document.get("status"), "updated_at": document.get("updated_at")}, values)
        return await self.get(document_id, user_id) if changed else None

    async def reserve_desensitization(self, document_id: str, user_id: str) -> bool:
        document = await self.get(document_id, user_id)
        if document is None or document.get("status") in {"running", "preparing"}:
            return False
        return await self.db.compare_and_update(self.resource, document_id,
            {"status": document.get("status")}, {"status": "preparing", "progress": 5,
                "progress_text": "正在本地脱敏并生成确认清单", "error_code": "", "error_message": "",
                "updated_at": datetime.now(timezone.utc).isoformat()})

    async def reserve_confirmed_audit(self, document_id: str, user_id: str) -> bool:
        document = await self.get(document_id, user_id)
        if document is None or document.get("status") != "awaiting_confirmation":
            return False
        return await self.db.compare_and_update(self.resource, document_id,
            {"status": "awaiting_confirmation"}, {"status": "running", "progress": 1,
                "progress_text": "脱敏已确认，正在启动 AI 审核", "updated_at": datetime.now(timezone.utc).isoformat()})

    async def reserve_audit(self, document_id: str, user_id: str) -> bool:
        document = await self.get(document_id, user_id)
        if document is None or document.get("status") in {"running", "preparing"}:
            return False
        return await self.db.compare_and_update(self.resource, document_id,
            {"status": document.get("status")}, {"status": "running", "progress": 1,
                "progress_text": "正在准备审核", "updated_at": datetime.now(timezone.utc).isoformat()})

    async def has_running(self, user_id: str) -> bool:
        if not self._matches_user(user_id):
            return False
        return bool((await self.db.query(self.resource, {"status": {"eq": "running"}}, page=1, page_size=1)).get("items"))

    async def list(self, user_id: str, *, query: str = "", status: str = "", page: int = 1, page_size: int = 20) -> dict[str, Any]:
        if not self._matches_user(user_id):
            return {"items": [], "total": 0, "page": max(page, 1), "page_size": min(max(page_size, 1), 100)}
        filters: dict[str, Any] = {}
        if status:
            filters["status"] = {"eq": status}
        if query.strip():
            needle = query.strip()
            filters["$search"] = {"any_of": [
                {"file_name": {"contains": needle}},
                {"report_no": {"contains": needle}},
            ]}
        result = await self.db.query(self.resource, filters=filters, order_by=[("created_at", "desc"), ("id", "desc")], page=max(page, 1), page_size=min(max(page_size, 1), 100))
        return {**result, "items": [self._decode(row) for row in result.get("items", [])]}
