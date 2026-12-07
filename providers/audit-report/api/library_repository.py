# -*- coding: utf-8 -*-
"""Async shared-library adapter using the Core provider database contract."""
from __future__ import annotations

import json
import uuid
from typing import Any


class LibraryRepository:
    """Typed CRUD facade for standards, tags, and role grants.

    Authorization is deliberately delegated to Core's scoped database service;
    this class never accepts a filesystem scope and never opens a database.
    """

    def __init__(self, host: Any) -> None:
        self.host = host
        self.db = getattr(host, "db", None)
        if self.db is None:
            raise RuntimeError("Core host database service is required")

    @staticmethod
    def _decode(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        payload = result.get("payload", {})
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (TypeError, ValueError):
                payload = {}
        payload = payload if isinstance(payload, dict) else {}
        result["uploaded_by_id"] = result.get("uploaded_by_id", result.get("uploaded_by", ""))
        display_name = payload.get("uploaded_by_display", payload.get("uploaded_by"))
        if display_name:
            result["uploaded_by"] = display_name
        return {**payload, **result, "payload": payload}

    async def get(self, standard_id: str) -> dict[str, Any] | None:
        row = await self.db.get("library_documents", standard_id)
        if row is None or row.get("deleted_at"):
            return None
        result = self._decode(row) or {}
        result["id"] = standard_id
        return result

    async def get_raw(self, standard_id: str, db: Any = None) -> dict[str, Any] | None:
        """Return one physical Core row for conditional provider updates."""
        return await (db or self.db).get("library_documents", standard_id)

    async def compare_and_update(self, standard_id: str, expected: dict[str, Any],
                                 values: dict[str, Any], db: Any = None) -> bool:
        """Update selected physical fields only while the row still matches."""
        return await (db or self.db).compare_and_update(
            "library_documents", standard_id, expected, values,
        )

    async def list(self, *, page: int = 1, page_size: int = 20, query: str = "",
                   filters: dict[str, Any] | None = None,
                   order_by: list[tuple[str, str]] | None = None) -> dict[str, Any]:
        filters = dict(filters or {"deleted_at": {"is_null": True}})
        if query:
            filters["file_name"] = {"contains": query.strip()}
        result = await self.db.query("library_documents", filters=filters,
                                     order_by=order_by or [("created_at", "desc"), ("id", "desc")], page=max(1, page),
                                     page_size=max(1, min(page_size, 500)))
        items = []
        for row in result.get("items", []):
            items.append(self._decode(row) or {})
        return {**result, "items": items}

    async def create(self, values: dict[str, Any]) -> dict[str, Any]:
        values = dict(values)
        payload = values.pop("payload", {})
        values["payload"] = json.dumps(payload, ensure_ascii=False) if isinstance(payload, dict) else payload
        values.setdefault("id", uuid.uuid4().hex)
        return self._decode(await self.db.create("library_documents", values)) or values

    async def update(self, standard_id: str, values: dict[str, Any]) -> dict[str, Any] | None:
        values = dict(values)
        if isinstance(values.get("payload"), dict):
            values["payload"] = json.dumps(values["payload"], ensure_ascii=False)
        return self._decode(await self.db.update("library_documents", standard_id, values))

    async def tags(self, *, document_id: str | None = None) -> list[dict[str, Any]]:
        filters = {"document_id": document_id} if document_id else {}
        filters = {key: {"eq": value} for key, value in filters.items()}
        return await self._all("library_document_tags", filters)

    async def _all(self, resource: str, filters: dict[str, Any], db: Any = None) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            result = await (db or self.db).query(resource, filters=filters, page=page, page_size=100)
            batch = result.get("items", [])
            rows.extend(batch)
            if not batch or page * 100 >= int(result.get("total", 0)):
                return rows
            page += 1

    async def _all_management(self, resource: str, operation: str,
                             filters: dict[str, Any] | None = None, db: Any = None) -> list[dict[str, Any]]:
        """Page through a Core-declared metadata projection under one operation."""
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            result = await (db or self.db).management_query(
                resource, operation, filters=filters, page=page, page_size=100,
            )
            batch = result.get("items", [])
            rows.extend(batch)
            if not batch or page * 100 >= int(result.get("total", 0)):
                return rows
            page += 1

    async def tag_records(self, document_id: str) -> list[dict[str, Any]]:
        links = await self.tags(document_id=document_id)
        tag_ids = list(dict.fromkeys(link["tag_id"] for link in links))
        if not tag_ids:
            return []
        rows = await self._all("library_tags", {"id": {"in": tag_ids}})
        by_id = {str(row["id"]): row for row in rows}
        return [by_id[str(tag_id)] for tag_id in tag_ids if str(tag_id) in by_id]

    async def grants(self, document_id: str) -> list[dict[str, Any]]:
        return await self._all("library_document_roles", {"document_id": {"eq": document_id}})

    async def create_tag(self, values: dict[str, Any]) -> dict[str, Any]:
        values = dict(values)
        values.setdefault("id", uuid.uuid4().hex)
        return await self.db.create("library_tags", values)

    async def update_tag(self, tag_id: str, values: dict[str, Any]) -> dict[str, Any] | None:
        return await self.db.update("library_tags", tag_id, values)

    async def delete_tag(self, tag_id: str) -> bool:
        async with self.db.transaction() as tx:
            rows = await self._all_management(
                "library_document_tags", "library.tags.manage", {"tag_id": {"eq": tag_id}}, tx,
            )
            for link in rows:
                await tx.management_delete(
                    "library_document_tags", {"document_id": link["document_id"], "tag_id": tag_id},
                    "library.tags.manage",
                )
            return await tx.management_delete("library_tags", tag_id, "library.tags.manage")
