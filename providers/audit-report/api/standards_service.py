# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Provider-shared audit reference materials and legacy rule-pack operations.

Standards metadata and role grants live in the scoped Core provider database.
Original sources and local rule-pack artifacts live under the provider-shared
file root instead of the per-user report directory::

    _shared/
    |-- standards/<id>/original.<ext>   uploaded reference source
    `-- rules/
        |-- config.json                 active packs (absolute or relative paths)
        `-- packs/<slug>/{pack.json,rules.md,source/}

New uploads are read locally as audit reference materials. The explicit legacy
compile operation remains available for records intentionally converted into
rule packs; ordinary uploads never activate rules automatically.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any

from bg_executors import run_in_bg_audit, run_in_bg_desens
from storage import has_configured_shared_data_dir, shared_data_dir
from library_repository import LibraryRepository

import batch_audit

from upload_types import SUPPORTED_SUFFIXES, validate_upload

STATUS_COMPILING = "compiling"
STATUS_ACTIVE = "active"
STATUS_FAILED = "failed"
STATUS_UPLOADED = "uploaded"
READ_READING = "reading"
READ_READY = "ready"
READ_FAILED = "failed"
MATERIAL_TYPES = {"audit_rules": "audit_rules", "test_standard": "standard",
                  "equipment_ledger": "ledger", "reference": "supplement"}
_LIBRARY_LOCK = RLock()
_ASYNC_LIBRARY_LOCK = asyncio.Lock()


def validate_material_type(value: Any) -> str:
    """Validate an explicit administrator classification without filename inference."""
    if not isinstance(value, str) or value not in MATERIAL_TYPES:
        from errors import ProviderError
        raise ProviderError("Unknown material category.", status_code=422, code="invalid_material_type")
    return value


def material_type(record: dict[str, Any]) -> str:
    """Read explicit category; unclassified legacy documents remain references."""
    value = record.get("material_type", "reference")
    return value if isinstance(value, str) and value in MATERIAL_TYPES else "reference"


def _db(host: Any) -> Any:
    """Return the scoped Core database service or fail without a local fallback."""
    db = getattr(host, "db", None)
    if db is None:
        raise RuntimeError("Core host database service is required")
    return db


def _retryable_concurrency_error(exc: Exception) -> bool:
    """Recognize Core's narrowly classified transactional write conflicts."""
    from app.atlasclaw.core.provider_storage import ProviderStorageConflict
    return isinstance(exc, ProviderStorageConflict)


def access_values(context: Any) -> tuple[bool, set[str], set[str]]:
    """Return trusted admin, effective role IDs, and operation grants from Core context."""
    host = getattr(context, "host", context)
    admin = bool(getattr(context, "is_admin", False) or getattr(getattr(host, "user", None), "is_admin", False))
    user = getattr(host, "user", None)
    roles = getattr(context, "effective_role_ids", None)
    if roles is None:
        roles = getattr(host, "effective_role_ids", None)
    if roles is None:
        roles = getattr(user, "effective_role_ids", None)
    operations = getattr(context, "allowed_operations", None)
    if operations is None:
        operations = getattr(host, "allowed_operations", None)
    if operations is None:
        operations = getattr(user, "allowed_operations", None)
    return admin, {str(item) for item in (roles or ())}, {str(item) for item in (operations or ())}


def _storage_user_id(context: Any, fallback: str = "") -> str:
    """Return Core's stable identity key while keeping display names in payloads."""
    host = getattr(context, "host", context)
    user = getattr(host, "user", None)
    return str(getattr(user, "storage_user_id", None) or getattr(user, "user_id", None)
               or getattr(context, "user_id", None) or fallback)


def can_operation(context: Any, operation: str) -> bool:
    """Check the trusted admin flag or an explicitly granted provider operation."""
    admin, _, operations = access_values(context)
    return admin or operation in operations


def _require_operation(context: Any, operation: str) -> None:
    """Reject a provider operation that Core did not grant to this request."""
    if not can_operation(context, operation):
        from errors import ProviderError
        raise ProviderError("This operation is not allowed.", status_code=403, code="operation_forbidden")


async def standard_accessible(context: Any, standard_id: str) -> bool:
    """Return whether Core permits this request to read one live shared standard."""
    row = await LibraryRepository(getattr(context, "host", context)).get(standard_id)
    return row is not None


async def standard_authorized_for_retry(context: Any, standard_id: str) -> bool:
    """Check that a frozen source remains authorized under the current Core ACL."""
    if can_operation(context, "library.manage"):
        return True
    host = getattr(context, "host", context)
    checker = getattr(_db(host), "has_shared_role_access", None)
    return bool(await checker("library_documents", standard_id)) if callable(checker) else False


async def require_standard_access(context: Any, standard_id: str) -> dict[str, Any]:
    """Return a readable standard or hide unauthorized IDs as not found."""
    from errors import ProviderError
    record = await LibraryRepository(getattr(context, "host", context)).get(standard_id)
    if record is None:
        raise ProviderError("Standard not found", status_code=404, code="standard_not_found")
    return record


async def tag_list(context: Any, *, manageable: bool = False) -> list[dict[str, Any]]:
    """List Core-filtered tags and counts of linked documents visible to the request."""
    repo = LibraryRepository(getattr(context, "host", context))
    admin, _, _ = access_values(context)
    manage = manageable and (admin or can_operation(context, "library.tags.manage")
                             or can_operation(context, "library.manage")
                             or can_operation(context, "library.access.manage"))
    page, rows = 1, []
    management_operation = next((operation for operation in (
        "library.tags.manage", "library.access.manage"
    ) if can_operation(context, operation)), "") if manage else ""
    while True:
        result = (await repo.db.management_query(
            "library_tags", management_operation, page=page, page_size=100,
        ) if management_operation else await repo.db.query("library_tags", page=page, page_size=100))
        batch = result.get("items", [])
        rows.extend(batch)
        if not batch or page * 100 >= int(result.get("total", 0)):
            break
        page += 1
    if not rows:
        return []
    counts_by_tag: dict[str, int] | None = None
    if len(rows) > 1:
        try:
            doc_page, visible_doc_ids = 1, set()
            while True:
                doc_res = (await repo.db.management_query(
                    "library_documents", management_operation,
                    {"deleted_at": {"is_null": True}}, page=doc_page, page_size=200,
                ) if management_operation else await repo.db.query(
                    "library_documents", {"deleted_at": {"is_null": True}}, page=doc_page, page_size=200,
                ))
                doc_batch = doc_res.get("items", [])
                for drow in doc_batch:
                    if drow.get("id"):
                        visible_doc_ids.add(str(drow["id"]))
                if not doc_batch or doc_page * 200 >= int(doc_res.get("total", 0)):
                    break
                doc_page += 1
            counts_by_tag = {str(r["id"]): 0 for r in rows}
            if visible_doc_ids:
                links = (
                    await repo._all_management("library_document_tags", management_operation)
                    if management_operation
                    else await repo._all("library_document_tags", {})
                )
                seen_pairs: set[tuple[str, str]] = set()
                for link in links:
                    did = str(link.get("document_id") or "")
                    tid = str(link.get("tag_id") or "")
                    if did in visible_doc_ids and tid in counts_by_tag and (did, tid) not in seen_pairs:
                        seen_pairs.add((did, tid))
                        counts_by_tag[tid] += 1
        except Exception:
            counts_by_tag = None
    output = []
    for row in rows:
        tid = str(row["id"])
        if counts_by_tag is not None:
            count = counts_by_tag.get(tid, 0)
        else:
            count = (await repo.db.management_query(
                "library_documents", management_operation,
                {"deleted_at": {"is_null": True}, "tag_ids": {"in": [row["id"]]}},
                page=1, page_size=1,
            )).get("total", 0) if management_operation else await repo.db.count("library_documents", {
                "deleted_at": {"is_null": True}, "tag_ids": {"in": [row["id"]]},
            })
        if manage or count:
            output.append({"id": row["id"], "name": row["name"], "document_count": count})
    return sorted(output, key=lambda item: (item["name"].casefold(), item["id"]))


async def mutate_tags(context: Any, action: str, *, tag_id: str = "", name: str = "") -> dict[str, Any] | bool:
    """Create, rename, or delete one shared library tag through the Core DB service."""
    from errors import ProviderError
    _require_operation(context, "library.tags.manage")
    repo = LibraryRepository(getattr(context, "host", context))
    if action in {"create", "rename"}:
        clean = str(name or "").strip()
        if not clean:
            raise ProviderError("Tag name is required.", status_code=422, code="invalid_tag")
        ident = tag_id or uuid.uuid4().hex
        existing = await repo.db.management_query(
            "library_tags", "library.tags.manage", {"normalized_name": {"eq": clean.casefold()}},
            page=1, page_size=1,
        )
        if existing.get("items") and str(existing["items"][0]["id"]) != tag_id:
            raise ProviderError("A tag with this name already exists.", status_code=409, code="tag_duplicate")
        now = _now()
        if action == "create":
            await repo.create_tag({"id": ident, "name": clean, "normalized_name": clean.casefold(),
                "created_by": _storage_user_id(context), "created_at": now, "updated_at": now})
        else:
            current = await repo.db.management_get("library_tags", tag_id, "library.tags.manage")
            if current is None:
                raise ProviderError("Tag not found.", status_code=404, code="tag_not_found")
            try:
                await repo.update_tag(tag_id, {"name": clean, "normalized_name": clean.casefold(), "updated_at": now})
            except KeyError as exc:
                raise ProviderError("Tag not found.", status_code=404, code="tag_not_found") from exc
        return {"id": ident, "name": clean}
    if action == "delete":
        return await repo.delete_tag(tag_id)
    raise ProviderError("Unknown tag operation.", status_code=422, code="invalid_tag_action")


async def batch_update(context: Any, ids: list[str], *, action: str,
                 tag_ids: Any = None, role_ids: list[dict[str, str]] | None = None,
                 replace_role_ids: list[dict[str, str]] | None = None,
                 replace_tag_names: list[str] | None = None,
                 category: str | None = None,
                 rule_sheets: list[str] | None = None) -> dict[str, Any]:
    """Apply tag, role, and metadata changes through scoped CRUD transactions."""
    from errors import ProviderError
    operation = "library.manage" if action in {"tags", "metadata"} else "library.access.manage"
    _require_operation(context, operation)
    if category is not None:
        validate_material_type(category)
    repo = LibraryRepository(getattr(context, "host", context))
    tag_management_operation = next((operation for operation in (
        "library.tags.manage", "library.manage", "library.access.manage"
    ) if can_operation(context, operation)), "")
    update_tags = action == "tags" or (action == "metadata" and replace_tag_names is not None)
    add_tags, remove_tags = tag_ids or ([], [])
    wanted_tag_ids = set(add_tags) | set(remove_tags)
    if wanted_tag_ids:
        found = await repo.db.management_query(
            "library_tags", tag_management_operation,
            {"id": {"in": sorted(wanted_tag_ids)}}, page=1, page_size=len(wanted_tag_ids),
        ) if tag_management_operation else await repo.db.query(
            "library_tags", {"id": {"in": sorted(wanted_tag_ids)}}, page=1,
            page_size=len(wanted_tag_ids),
        )
        if {str(row["id"]) for row in found.get("items", [])} != {str(x) for x in wanted_tag_ids}:
            raise ProviderError("One or more tags are unavailable.", status_code=422, code="invalid_tags")
    if replace_tag_names is not None:
        replace_tag_names = list(dict.fromkeys(name.strip() for name in replace_tag_names if name.strip()))
    results = []
    actor = _storage_user_id(context)
    for ident in ids:
        document = (await repo.db.management_get(
            "library_documents", ident, "library.access.manage",
        ) if action == "access" else await repo.get(ident))
        if document is None:
            results.append({"id": ident, "success": False, "error_code": "not_found", "message": "Document not found."})
            continue
        now = _now()
        retry = False
        missing = False
        try:
            for _attempt in range(5):
                try:
                    async with repo.db.transaction() as tx:
                        if action in {"tags", "metadata"}:
                            raw_document = await tx.get("library_documents", ident)
                            if raw_document is None or raw_document.get("deleted_at") is not None:
                                missing = True
                                break
                            expected = {"payload": raw_document.get("payload", {}),
                                        "updated_at": raw_document.get("updated_at"), "deleted_at": None}
                            guarded_values: dict[str, Any] = {"updated_at": now}
                            if action == "metadata" and (category is not None or rule_sheets is not None):
                                current = repo._decode(raw_document) or {}
                                payload = current.get("payload", {})
                                payload = dict(payload) if isinstance(payload, dict) else {}
                                if category is not None:
                                    payload.update(material_type=category, kind=MATERIAL_TYPES[category])
                                if rule_sheets is not None:
                                    payload["rule_sheets"] = rule_sheets
                                guarded_values["payload"] = json.dumps(payload, ensure_ascii=False)
                            if not await tx.compare_and_update(
                                    "library_documents", ident, expected, guarded_values):
                                retry = True
                                continue
                        if update_tags:
                            if replace_tag_names is not None:
                                tag_by_name = {}
                                for name in replace_tag_names:
                                    normalized = name.casefold()
                                    found = await tx.management_query(
                                        "library_tags", tag_management_operation,
                                        {"normalized_name": {"eq": normalized}}, page=1, page_size=1,
                                    ) if tag_management_operation else await tx.query(
                                        "library_tags", {"normalized_name": {"eq": normalized}}, page=1, page_size=1,
                                    )
                                    if found.get("items"):
                                        tag_by_name[normalized] = found["items"][0]["id"]
                                    else:
                                        _require_operation(context, "library.tags.manage")
                                        tag = await tx.create_or_get_by_unique_key("library_tags", {
                                            "id": uuid.uuid4().hex, "name": name,
                                            "normalized_name": normalized, "created_by": actor,
                                            "created_at": now, "updated_at": now,
                                        }, ("normalized_name",))
                                        tag_by_name[normalized] = tag["id"]
                                links = await repo._all("library_document_tags", {"document_id": {"eq": ident}}, tx)
                                for link in links:
                                    await tx.delete("library_document_tags", {"document_id": ident, "tag_id": link["tag_id"]})
                                for tag_id in tag_by_name.values():
                                    await tx.create_if_absent(
                                        "library_document_tags", {"document_id": ident, "tag_id": tag_id}
                                    )
                            else:
                                links = await repo._all_management(
                                    "library_document_tags", "library.tags.manage",
                                    {"document_id": {"eq": ident}}, tx,
                                ) if can_operation(context, "library.tags.manage") else await repo._all(
                                    "library_document_tags", {"document_id": {"eq": ident}}, tx
                                )
                                existing_tag_ids = {str(link["tag_id"]) for link in links}
                                for tag_id in set(add_tags) - existing_tag_ids:
                                    await tx.create_if_absent(
                                        "library_document_tags", {"document_id": ident, "tag_id": tag_id}
                                    )
                                for tag_id in set(remove_tags):
                                    await tx.delete("library_document_tags", {"document_id": ident, "tag_id": tag_id})
                        if action == "access":
                            if replace_role_ids is not None:
                                links = await repo._all_management(
                                    "library_document_roles", "library.access.manage",
                                    {"document_id": {"eq": ident}}, tx,
                                )
                                for link in links:
                                    await tx.management_delete(
                                        "library_document_roles",
                                        {"document_id": ident, "role_scope": link["role_scope"], "role_id": link["role_id"]},
                                        "library.access.manage",
                                    )
                                entries = replace_role_ids
                            else:
                                entries = role_ids or []
                            current_links = await repo._all_management(
                                "library_document_roles", "library.access.manage",
                                {"document_id": {"eq": ident}}, tx,
                            )
                            existing_roles = {(str(item["role_scope"]), str(item["role_id"]))
                                               for item in current_links}
                            for entry in entries:
                                role_id, role_scope = str(entry["id"]), str(entry.get("scope") or "")
                                association = (role_scope, role_id)
                                if replace_role_ids is not None or entry.get("add"):
                                    if association not in existing_roles:
                                        await tx.create_if_absent("library_document_roles", {
                                            "document_id": ident, "role_scope": role_scope,
                                            "role_id": role_id, "granted_by": actor, "granted_at": now,
                                        })
                                        existing_roles.add(association)
                                else:
                                    await tx.delete("library_document_roles", {"document_id": ident, "role_scope": role_scope, "role_id": role_id})
                                    existing_roles.discard(association)
                        event = {"id": uuid.uuid4().hex, "actor_id": actor, "action": action,
                            "affected_ids": json.dumps([ident]), "created_at": now}
                        await tx.create("library_changes", event)
                        retry = False
                        break
                except Exception as exc:
                    if not _retryable_concurrency_error(exc):
                        raise
                    retry = True
            if missing:
                results.append({"id": ident, "success": False, "error_code": "not_found",
                                "message": "Document not found."})
                continue
            if retry:
                from errors import ProviderError
                raise ProviderError("Document changed repeatedly; retry the operation.",
                                    status_code=409, code="library_update_conflict")
        except ProviderError:
            raise
        except Exception as exc:
            results.append({"id": ident, "success": False, "error_code": "storage_error",
                "message": str(exc)[:300]})
            continue
        results.append({"id": ident, "success": True, "error_code": "", "message": ""})
    return {"items": results, "succeeded": sum(item["success"] for item in results),
            "failed": sum(not item["success"] for item in results)}


def shared_root(host: Any) -> Path:
    """Return the provider-wide shared directory (not under any user folder)."""
    return shared_data_dir(host)


def standards_root(host: Any) -> Path:
    """Return the shared standards directory."""
    return shared_root(host) / "standards"


def rules_root(host: Any) -> Path:
    """Return the shared rules directory used as ``--rules-dir``."""
    return shared_root(host) / "rules"


def skill_root() -> Path:
    """Return the bundled audit-report skill directory."""
    return Path(__file__).resolve().parents[1] / "skills" / "audit-report"


def _is_builtin_pack(payload: dict[str, Any]) -> bool:
    """Recognize a versioned package-owned built-in rules payload."""
    return payload.get("pack") == "builtin" and isinstance(payload.get("rules"), list) and bool(payload["rules"])


def _version_tuple(value: Any) -> tuple[int, int, int] | None:
    """Parse a numeric semantic version for built-in update comparisons."""
    match = re.fullmatch(r"\s*(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]+)?\s*", str(value or ""))
    return tuple(int(part) for part in match.groups()) if match else None


def _builtin_subtree_matches(source: Path, target: Path) -> bool:
    """Return whether every shipped file under builtin exists byte-for-byte at target."""
    return all(
        (target / path.relative_to(source)).is_file()
        and (target / path.relative_to(source)).read_bytes() == path.read_bytes()
        for path in source.rglob("*")
        if path.is_file()
    )


def _refresh_bundled_builtin(source: Path, target: Path) -> None:
    """Refresh only package-owned builtin files while leaving other shared data alone."""
    source_rules = read_json(source / "rules.json")
    if not _is_builtin_pack(source_rules):
        raise ValueError(f"bundled built-in rules are invalid: {source / 'rules.json'}")
    target_rules_path = target / "rules.json"
    if target_rules_path.is_file():
        target_rules = read_json(target_rules_path)
        if not _is_builtin_pack(target_rules):
            return
        target_version = _version_tuple(target_rules.get("version"))
        source_version = _version_tuple(source_rules.get("version"))
        if target_version and source_version and target_version > source_version:
            return
        if _builtin_subtree_matches(source, target):
            return
    shutil.copytree(source, target, dirs_exist_ok=True)


def ensure_rules_config(host: Any) -> Path:
    """Create the shared rules config and store its default builtin with the library."""
    root = rules_root(host)
    root.mkdir(parents=True, exist_ok=True)
    config_path = root / "config.json"
    bundled_builtin_dir = skill_root() / "rules" / "builtin"
    bundled_builtin = (bundled_builtin_dir / "rules.json").resolve()
    builtin = root / "builtin" / "rules.json"
    configured_root = has_configured_shared_data_dir(host)
    with _LIBRARY_LOCK:
        config = read_json(config_path) if config_path.is_file() else {}
        configured_builtin = Path(str(config.get("builtin") or "builtin/rules.json"))
        if not configured_builtin.is_absolute():
            configured_builtin = root / configured_builtin
        local_builtin_selected = config_path.is_file() and configured_builtin.resolve() == builtin.resolve()
        if configured_root or builtin.exists() or local_builtin_selected:
            _refresh_bundled_builtin(bundled_builtin_dir, builtin.parent)
        if not config_path.is_file():
            write_json(config_path, {
                "version": 1,
                "builtin": str(builtin.resolve()) if configured_root else str(bundled_builtin),
                "packs": [],
                "allow_overrides": False,
            })
        elif configured_root:
            configured = Path(str(config.get("builtin") or ""))
            if configured.resolve() == bundled_builtin and builtin.is_file():
                config["builtin"] = str(builtin.resolve())
                write_json(config_path, config)
    return config_path


def load_audit_rules(host: Any) -> tuple[list[batch_audit.Rule], list[str]]:
    """Read the active rules as one snapshot of the shared library."""
    with _LIBRARY_LOCK:
        config_path = ensure_rules_config(host)
        return batch_audit.load_rule_set(skill_root(), rules_dir=config_path.parent)


def safe_name(name: str) -> str:
    """Return a filesystem-safe file name that keeps the extension."""
    raw = Path(str(name or "")).name
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw).strip(" .") or "standard"
    return stem[:120]


def classify_material(file_name: str) -> str:
    """Classify a shared reference file using the skill's filename rules."""
    scripts = skill_root() / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from audit_materials import classify_material as classify
    return classify(file_name)


def read_json(path: Path) -> dict[str, Any]:
    """Read a JSON object, returning ``{}`` when missing or invalid."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write an indented UTF-8 JSON document atomically with Windows lock retry."""
    import time

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        last_exc: OSError | None = None
        for attempt in range(10):
            try:
                os.replace(tmp, path)
                last_exc = None
                break
            except OSError as exc:
                if isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32):
                    last_exc = exc
                    time.sleep(0.02 * (attempt + 1))
                else:
                    raise
        if last_exc is not None:
            path.write_bytes(tmp.read_bytes())
    finally:
        tmp.unlink(missing_ok=True)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def standard_dir(host: Any, standard_id: str) -> Path:
    """Return one standard's directory inside the shared library."""
    return standards_root(host) / str(standard_id)


async def _all_documents(repo: LibraryRepository, filters: dict[str, Any]) -> list[dict[str, Any]]:
    """Read all matching shared materials using bounded database pages."""
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        result = await repo.list(page=page, page_size=100, filters=filters)
        batch = result.get("items", [])
        rows.extend(batch)
        if not batch or page * 100 >= int(result.get("total", 0)):
            return rows
        page += 1


async def get_standard(host: Any, standard_id: str) -> dict[str, Any] | None:
    """Return one live shared material through Core's ACL-filtered service."""
    record = await LibraryRepository(host).get(str(standard_id))
    if record is None:
        return None
    record["material_type"] = material_type(record)
    record["kind"] = MATERIAL_TYPES[record["material_type"]]
    return record


async def get_standards_by_ids(host: Any, standard_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Batch-load live accessible standards by ID in bounded chunks instead of N+1 queries."""
    unique_ids = list(dict.fromkeys(str(i) for i in standard_ids if str(i).strip()))
    if not unique_ids:
        return {}
    repo = LibraryRepository(host)
    by_id: dict[str, dict[str, Any]] = {}
    try:
        for start in range(0, len(unique_ids), 200):
            chunk = unique_ids[start:start + 200]
            res = await repo.list(
                page=1,
                page_size=max(1, len(chunk)),
                filters={"deleted_at": {"is_null": True}, "id": {"in": chunk}},
            )
            for item in res.get("items", []):
                sid = str(item.get("id") or "")
                if sid:
                    item["material_type"] = material_type(item)
                    item["kind"] = MATERIAL_TYPES[item["material_type"]]
                    by_id[sid] = item
        return by_id
    except Exception:
        for sid in unique_ids:
            rec = await get_standard(host, sid)
            if rec is not None:
                by_id[sid] = rec
        return by_id


async def _tag_snapshot(host: Any, standard_id: str) -> dict[str, Any]:
    """Capture current tag IDs and names for an immutable audit manifest."""
    tags = await LibraryRepository(host).tag_records(standard_id)
    tags.sort(key=lambda tag: (str(tag.get("name", "")).casefold(), str(tag.get("id", ""))))
    return {"tag_ids": [tag["id"] for tag in tags], "tag_names_at_run": [tag["name"] for tag in tags]}


async def list_standards(host: Any, *, context: Any = None, page: int = 1, page_size: int = 20,
                   query: str = "", tag_ids: list[str] | None = None,
                   untagged: bool = False, include_total: bool = False,
                   assigned_role: str = "", assigned_only: bool = False) -> Any:
    """Return one Core-filtered page of shared materials and their visible associations."""
    from errors import ProviderError
    if untagged and tag_ids:
        raise ProviderError("untagged cannot be combined with tag_ids.", status_code=422, code="invalid_filter")
    page, page_size = max(1, int(page or 1)), max(1, min(int(page_size or 20), 100))
    filters: dict[str, Any] = {"deleted_at": {"is_null": True}}
    if query.strip():
        filters["file_name"] = {"contains": query.strip()}
    if tag_ids:
        filters["tag_ids"] = {"in": list(dict.fromkeys(str(value) for value in tag_ids))}
    if untagged:
        filters["untagged"] = {"eq": True}
    if assigned_role and assigned_only:
        filters["assigned_role"] = {"in": [assigned_role]}
    repo = LibraryRepository(host)
    result = await repo.list(page=page, page_size=page_size, filters=filters)
    admin = access_values(context)[0] if context is not None else False
    show_roles = context is not None and (admin or can_operation(context, "library.access.manage"))
    items = []
    for row in result.get("items", []):
        item = LibraryRepository._decode(row) or {}
        item["material_type"] = material_type(item)
        item["kind"] = MATERIAL_TYPES[item["material_type"]]
        tags = await repo.tag_records(str(item["id"]))
        tags.sort(key=lambda tag: (str(tag.get("name", "")).casefold(), str(tag.get("id", ""))))
        item["tag_ids"] = [tag["id"] for tag in tags]
        item["tags"] = [{"id": tag["id"], "name": tag["name"]} for tag in tags]
        if show_roles:
            grants = await repo.grants(str(item["id"]))
            item["role_ids"] = sorted({str(grant["role_id"]) for grant in grants})
        items.append(item)
    if include_total:
        return {**result, "items": items, "page": page, "page_size": page_size}
    return items


async def list_standard_ids(host: Any, *, context: Any, query: str = "", tag_ids: list[str] | None = None,
                     untagged: bool = False) -> list[str]:
    """Return every Core-filtered ID for explicit default/replacement selections."""
    from errors import ProviderError
    if untagged and tag_ids:
        raise ProviderError("untagged cannot be combined with tag_ids.", status_code=422, code="invalid_filter")
    filters: dict[str, Any] = {"deleted_at": {"is_null": True}}
    if query.strip():
        filters["file_name"] = {"contains": query.strip()}
    if tag_ids:
        filters["tag_ids"] = {"in": list(dict.fromkeys(str(value) for value in tag_ids))}
    if untagged:
        filters["untagged"] = {"eq": True}
    repo = LibraryRepository(host)
    return [str(row["id"]) for row in await _all_documents(repo, filters)]


async def list_role_catalog(host: Any, role_id: str, *, page: int = 1, page_size: int = 20,
                      query: str = "", tag_ids: list[str] | None = None, assigned: str = "all",
                      untagged: bool = False) -> dict[str, Any]:
    """Return assignment-only metadata for a Core role without exposing source paths."""
    from errors import ProviderError
    if untagged and tag_ids:
        raise ProviderError("untagged cannot be combined with tag_ids.", status_code=422, code="invalid_filter")
    if assigned not in {"all", "true", "false"}:
        raise ProviderError("assigned must be all, true, or false.", status_code=422, code="invalid_filter")
    page, page_size = max(1, int(page)), max(1, min(int(page_size), 100))
    filters: dict[str, Any] = {"deleted_at": {"is_null": True}}
    if query.strip():
        filters["file_name"] = {"contains": query.strip()}
    if tag_ids:
        filters["tag_ids"] = {"in": list(dict.fromkeys(tag_ids))}
    if untagged:
        filters["untagged"] = {"eq": True}
    if assigned == "true":
        filters["assigned_role"] = {"in": [role_id]}
    if assigned == "false":
        filters["unassigned_role"] = {"eq": role_id}
    repo = LibraryRepository(host)
    result = await repo.db.management_query(
        "library_documents", "library.access.manage", filters,
        order_by=[("created_at", "desc"), ("id", "desc")], page=page, page_size=page_size,
    )
    items = []
    for row in result.get("items", []):
        tag_links = await repo._all_management(
            "library_document_tags", "library.access.manage",
            {"document_id": {"eq": row["id"]}},
        )
        tag_ids_for_document = [item["tag_id"] for item in tag_links]
        tags = await repo._all_management(
            "library_tags", "library.access.manage", {"id": {"in": tag_ids_for_document}},
        ) if tag_ids_for_document else []
        grant_rows = await repo._all_management(
            "library_document_roles", "library.access.manage",
            {"document_id": {"eq": row["id"]}},
        )
        items.append({"id": row["id"], "file_name": row["file_name"], "created_at": row["created_at"],
                      "tags": [{"id": tag["id"], "name": tag["name"]} for tag in tags],
                      "assigned": any(str(grant["role_id"]) == str(role_id) for grant in grant_rows)})
    assigned_count = await repo.db.management_query("library_documents", "library.access.manage", {
        "deleted_at": {"is_null": True}, "assigned_role": {"in": [role_id]},
    }, page=1, page_size=1)
    return {"items": items, "total": result.get("total", 0),
            "assigned_count": assigned_count.get("total", 0),
            "page": page, "page_size": page_size}

async def create_standard(host: Any, *, standard_id: str, file_name: str, file_path: Path,
                          extension: str, size: int, sha256: str, pages: int | None,
                          uploader: str, material_type: str = "reference",
                          rule_sheets: list[str] | None = None) -> dict[str, Any]:
    """Persist a shared source record before local reading starts."""
    now = _now()
    record = {"id": standard_id, "file_name": file_name, "file_path": str(file_path),
        "extension": extension, "size": int(size), "sha256": sha256, "pages": pages,
        "status": STATUS_UPLOADED, "error_message": "",
        "material_type": validate_material_type(material_type), "kind": MATERIAL_TYPES[material_type],
        "rule_sheets": list(dict.fromkeys(rule_sheets)) if rule_sheets else None,
        "read_status": READ_READING, "read_error": "", "pack": "", "rules": 0,
        "shared": True, "uploaded_by": uploader, "created_at": now, "updated_at": now}
    physical = {"id", "file_name", "file_path", "extension", "size", "sha256", "uploaded_by",
                "created_at", "updated_at", "read_status", "read_error", "pack"}
    payload = {key: value for key, value in record.items() if key not in physical}
    payload["uploaded_by_display"] = uploader
    physical_values = {key: record[key] for key in physical}
    physical_values["uploaded_by"] = _storage_user_id(host, uploader)
    await LibraryRepository(host).create({**physical_values, "payload": payload, "deleted_at": None})
    return record


async def _update_read_state(host: Any, standard_id: str, expected_category: str,
                       expected_rule_sheets: list[str] | None = None, **fields: Any) -> dict[str, Any] | None:
    """Apply read results only while the live category and sheet selection still match."""
    repo = LibraryRepository(host)
    for _attempt in range(5):
        try:
            async with repo.db.transaction() as tx:
                raw = await repo.get_raw(standard_id, tx)
                record = repo._decode(raw)
                if record is None or raw.get("deleted_at") is not None:
                    return None
                if (material_type(record) != expected_category
                        or (record.get("rule_sheets") or None) != (expected_rule_sheets or None)):
                    return record
                payload_raw = raw.get("payload", {})
                payload = record.get("payload", {})
                if not isinstance(payload, dict):
                    payload = {}
                physical = {key: value for key, value in fields.items()
                            if key in {"read_status", "read_error", "pack", "sha256"}}
                payload_fields = {key: value for key, value in fields.items() if key not in physical}
                payload.update(payload_fields)
                values = {**physical, "updated_at": _now()}
                if payload_fields:
                    values["payload"] = json.dumps(payload, ensure_ascii=False)
                expected = {"payload": payload_raw, "updated_at": raw.get("updated_at"), "deleted_at": None}
                if await repo.compare_and_update(standard_id, expected, values, tx):
                    updated = await repo.get_raw(standard_id, tx)
                    return repo._decode(updated)
        except Exception as exc:
            if not _retryable_concurrency_error(exc):
                raise
    from errors import ProviderError
    raise ProviderError("Document changed repeatedly; retry the read.", status_code=409,
                        code="library_update_conflict")

def _preprocessed_dir(record_dir: Path) -> Path:
    return record_dir / "preprocessed"


def _write_preprocessed_artifact(
    record_dir: Path,
    category: str,
    sha256: str,
    *,
    rules: list[dict[str, Any]] | None = None,
    rule_sheets: list[str] | None = None,
    material: dict[str, Any] | None = None,
    existing_direct_ids: set[str] | None = None,
    plan_override: dict[str, Any] | None = None,
    desensitized_sha256: str = "",
) -> dict[str, Any]:
    """Persist preprocessed shared-library artifacts keyed by file SHA-256."""
    prep_dir = _preprocessed_dir(record_dir)
    prep_dir.mkdir(parents=True, exist_ok=True)
    scripts = skill_root() / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    if category == "audit_rules" and rules is not None:
        from rule_analyzer import analyze_rules_heuristic_baseline, validate_rule_execution_plan
        plan = (
            validate_rule_execution_plan(plan_override, rules, allow_direct_ids=existing_direct_ids)
            if plan_override is not None
            else validate_rule_execution_plan(
                analyze_rules_heuristic_baseline(rules), rules, allow_direct_ids=existing_direct_ids,
            )
        )
        plan["sha256"] = sha256
        if desensitized_sha256:
            plan["desensitized_sha256"] = desensitized_sha256
        plan["rule_sheets"] = rule_sheets
        write_json(prep_dir / "rule_execution_plan.json", plan)
        return {"execution_plan": plan}
    if material is not None:
        from audit_operators import build_ledger_index, build_standard_index
        extracted_payload: dict[str, Any] = {
            "sha256": sha256,
            "kind": MATERIAL_TYPES.get(category, material.get("kind") or "materials"),
            "content": material.get("content", ""),
            "source_position": material.get("source_position", []),
        }
        if desensitized_sha256:
            extracted_payload["desensitized_sha256"] = desensitized_sha256
        write_json(prep_dir / "extracted_material.json", extracted_payload)
        if MATERIAL_TYPES.get(category) == "standard":
            idx = build_standard_index(material)
            if desensitized_sha256:
                idx["desensitized_sha256"] = desensitized_sha256
            write_json(prep_dir / "standard_index.json", idx)
            return {"standard_index": idx}
        if MATERIAL_TYPES.get(category) == "ledger":
            idx = build_ledger_index(material)
            if desensitized_sha256:
                idx["desensitized_sha256"] = desensitized_sha256
            write_json(prep_dir / "ledger_index.json", idx)
            return {"ledger_index": idx}
    return {}


def _load_valid_preprocessed_material(record_dir: Path, expected_sha: str) -> dict[str, Any] | None:
    path = _preprocessed_dir(record_dir) / "extracted_material.json"
    if not path.is_file():
        return None
    try:
        data = read_json(path)
    except Exception:
        return None
    if str(data.get("sha256") or "").lower() != expected_sha.lower():
        return None
    if not isinstance(data.get("content"), str) or not isinstance(data.get("source_position"), list):
        return None
    return data


def _load_valid_execution_plan(record_dir: Path, expected_sha: str, rule_sheets: Any = None) -> dict[str, Any] | None:
    path = _preprocessed_dir(record_dir) / "rule_execution_plan.json"
    if not path.is_file():
        return None
    try:
        data = read_json(path)
    except Exception:
        return None
    if str(data.get("sha256") or "").lower() != expected_sha.lower():
        return None
    if (data.get("rule_sheets") or None) != (rule_sheets or None):
        return None
    return data if isinstance(data.get("rules"), list) else None


async def get_rule_execution_plan(host: Any, standard_id: str) -> dict[str, Any] | None:
    """Return the preprocessed dynamic capability analysis plan for an audit_rules standard."""
    record = await get_standard(host, standard_id)
    if record is None or material_type(record) != "audit_rules":
        return None
    record_dir = standard_dir(host, standard_id)
    expected_sha = str(record.get("sha256") or "").strip().lower()
    cached = await run_in_bg_desens(_load_valid_execution_plan, record_dir, expected_sha, record.get("rule_sheets"))
    if cached is not None:
        return cached
    # Lazy build if not yet preprocessed
    source = _contained_file(Path(str(record.get("file_path") or "")), record_dir)
    scripts = skill_root() / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from selected_rules import read_rule_document
    rules = await run_in_bg_desens(
        read_rule_document, source, document_id=standard_id,
        file_name=record["file_name"], rule_sheets=record.get("rule_sheets"),
    )
    sha = expected_sha or await run_in_bg_desens(_sha256, source)
    built = await run_in_bg_desens(
        _write_preprocessed_artifact, record_dir, "audit_rules", sha,
        rules=rules, rule_sheets=record.get("rule_sheets"),
    )
    return built.get("execution_plan")


async def update_rule_execution_plan_approvals(
    host: Any, standard_id: str, direct_rule_ids: list[str],
) -> dict[str, Any] | None:
    """Admin-only update of which operator-backed rules are approved for `code_direct`."""
    plan = await get_rule_execution_plan(host, standard_id)
    if plan is None:
        return None
    record = await get_standard(host, standard_id)
    if record is None:
        return None
    approved = {str(rid).strip() for rid in direct_rule_ids if str(rid).strip()}
    for item in plan.get("rules", []):
        if not isinstance(item, dict):
            continue
        rid = str(item.get("rule_id") or "")
        has_ops = bool(item.get("operators"))
        if rid in approved and has_ops:
            item["admin_approved_direct"] = True
            item["audit_track"] = "code_direct"
        else:
            item["admin_approved_direct"] = False
            if item.get("audit_track") == "code_direct":
                item["audit_track"] = "code_precheck_llm_review" if has_ops else "llm_semantic"
    rules_list = plan.get("rules", [])
    plan["summary"] = {
        "total_rules": len(rules_list),
        "code_precheck_llm_review": sum(1 for r in rules_list if r.get("audit_track") == "code_precheck_llm_review"),
        "code_direct": sum(1 for r in rules_list if r.get("audit_track") == "code_direct"),
        "llm_semantic": sum(1 for r in rules_list if r.get("audit_track") == "llm_semantic"),
        "llm_visual": sum(1 for r in rules_list if r.get("audit_track") == "llm_visual"),
    }
    record_dir = standard_dir(host, standard_id)
    await run_in_bg_desens(write_json, _preprocessed_dir(record_dir) / "rule_execution_plan.json", plan)
    return plan


async def prepare_standard(
    host: Any, standard_id: str, *, submit_text: Any = None,
) -> dict[str, Any] | None:
    """Read one shared source file locally, persist preprocessed indexes/plans, and track state."""
    record = await get_standard(host, standard_id)
    if record is None:
        return None
    category = material_type(record)
    try:
        await _update_read_state(host, standard_id, category,
                                record.get("rule_sheets"), read_status=READ_READING, read_error="",
                                desensitization_status="preparing")
    except asyncio.CancelledError:
        await asyncio.shield(_update_read_state(host, standard_id, category,
                                               record.get("rule_sheets"),
                                               read_status=READ_FAILED, read_error="读取任务已取消",
                                               desensitization_status="failed"))
        raise
    source = Path(str(record.get("file_path") or ""))
    try:
        record_dir = standard_dir(host, standard_id)
        try:
            record_dir.resolve().relative_to(standards_root(host).resolve())
        except ValueError as exc:
            raise ValueError("shared record directory escapes the library root") from exc
        source = _contained_file(source, record_dir)
        actual_source_sha = await run_in_bg_desens(_sha256, source)
        expected = str(record.get("sha256") or "").strip().lower()
        if expected and actual_source_sha != expected:
            raise ValueError("source SHA-256 differs from the uploaded record")

        # Strict order: local desensitization MUST succeed BEFORE any compilation/parsing/indexing.
        desens_fields: dict[str, Any] = {}
        try:
            import desensitization_service
            des_manifest = await run_in_bg_desens(
                desensitization_service.pre_desensitize_standard_sync,
                record_dir,
                source,
                str(record.get("file_name") or source.name),
                ocr_cache_dir=shared_root(host) / ".ocr-cache",
            )
            candidate_des = Path(str(des_manifest.get("desensitized_path") or "")).resolve()
            if not candidate_des.is_file() or candidate_des == source.resolve():
                raise RuntimeError("脱敏未生成有效的脱敏副本文件")
            effective_source = candidate_des
            desensitized_sha = str(des_manifest.get("desensitized_sha256") or "")
            if not desensitized_sha:
                raise RuntimeError("脱敏副本缺少有效哈希摘要")
            desens_fields = {
                "desensitization_status": str(des_manifest.get("desensitization_status") or "ready"),
                "desensitized_sha256": desensitized_sha,
                "desensitization_summary": desensitization_service._standard_db_summary(des_manifest),
            }
            # Persist desensitized state immediately before compilation/parsing begins.
            await _update_read_state(
                host, standard_id, category, record.get("rule_sheets"),
                read_status=READ_READING, read_error="", **desens_fields,
            )
        except Exception as des_exc:
            err_msg = f"文档脱敏失败，未执行编译解析：{type(des_exc).__name__}: {des_exc}"[:500]
            return await _update_read_state(
                host, standard_id, category, record.get("rule_sheets"),
                read_status=READ_FAILED,
                read_error=err_msg,
                desensitization_status="failed",
                desensitized_sha256="",
                desensitization_summary={"error": f"{type(des_exc).__name__}: {des_exc}"[:300]},
            )

        scripts = skill_root() / "scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        if material_type(record) == "audit_rules":
            from selected_rules import read_rule_document
            rules = await run_in_bg_desens(read_rule_document, effective_source,
                                            document_id=standard_id, file_name=record["file_name"],
                                            rule_sheets=record.get("rule_sheets"))
            sha = actual_source_sha
            material = {"sha256": sha, "content": json.dumps(rules, ensure_ascii=False),
                        "source_position": [item["source_position"] for item in rules]}
            existing_plan = await run_in_bg_desens(
                _load_valid_execution_plan, record_dir, sha, record.get("rule_sheets"),
            )
            existing_direct = {
                str(r.get("rule_id")) for r in (existing_plan or {}).get("rules", [])
                if isinstance(r, dict) and r.get("admin_approved_direct")
            }
            plan_override = None
            if submit_text is not None:
                from rule_analyzer import analyze_rules_with_llm
                plan_override = await analyze_rules_with_llm(rules, submit_text, allow_direct_ids=existing_direct)
            await run_in_bg_desens(
                _write_preprocessed_artifact, record_dir, category, sha,
                rules=rules, rule_sheets=record.get("rule_sheets"),
                existing_direct_ids=existing_direct, plan_override=plan_override,
                desensitized_sha256=desensitized_sha,
            )
        else:
            from audit_materials import read_material
            material = await run_in_bg_desens(read_material, effective_source)
            material_indexed = {**material, "sha256": actual_source_sha}
            await run_in_bg_desens(
                _write_preprocessed_artifact, record_dir, category, actual_source_sha,
                material=material_indexed, desensitized_sha256=desensitized_sha,
            )
            material = material_indexed
        return await _update_read_state(host, standard_id, category, record.get("rule_sheets"),
            read_status=READ_READY,
            read_error="", read_characters=len(material["content"]),
            source_position_count=len(material["source_position"]),
            sha256=actual_source_sha,
            **desens_fields,
        )
    except asyncio.CancelledError:
        await asyncio.shield(_update_read_state(host, standard_id, category,
                                               record.get("rule_sheets"),
                                               read_status=READ_FAILED, read_error="读取任务已取消"))
        raise
    except Exception as exc:
        # Keep the detail bounded and local; never interpret extraction failure as a business result.
        return await _update_read_state(host, standard_id, category, record.get("rule_sheets"), read_status=READ_FAILED,
                                       read_error=f"{type(exc).__name__}: {exc}"[:500])


async def update_standard(host: Any, standard_id: str, **fields: Any) -> dict[str, Any] | None:
    """Patch intended fields on one live standard using fresh transactional CAS retries."""
    repo = LibraryRepository(host)
    if "material_type" in fields:
        fields["material_type"] = validate_material_type(fields["material_type"])
        fields["kind"] = MATERIAL_TYPES[fields["material_type"]]
    physical_fields = {"file_name", "file_path", "extension", "size", "sha256", "created_at",
                       "read_status", "read_error", "pack", "uploaded_by"}
    for _attempt in range(5):
        try:
            async with repo.db.transaction() as tx:
                raw = await repo.get_raw(standard_id, tx)
                record = repo._decode(raw)
                if record is None or raw.get("deleted_at") is not None:
                    return None
                payload_raw = raw.get("payload", {})
                payload = record.get("payload", {})
                if not isinstance(payload, dict):
                    payload = {}
                physical = {key: value for key, value in fields.items() if key in physical_fields}
                payload_fields = {key: value for key, value in fields.items()
                                  if key not in physical_fields and key not in {
                                      "id", "owner_id", "tenant_id", "instance_namespace", "payload",
                                      "uploaded_by_id", "deleted_at", "updated_at",
                                  }}
                payload.update(payload_fields)
                values = {**physical, "updated_at": _now()}
                if payload_fields:
                    values["payload"] = json.dumps(payload, ensure_ascii=False)
                expected = {"payload": payload_raw, "updated_at": raw.get("updated_at"), "deleted_at": None}
                if await repo.compare_and_update(standard_id, expected, values, tx):
                    updated = await repo.get_raw(standard_id, tx)
                    return repo._decode(updated)
        except Exception as exc:
            if not _retryable_concurrency_error(exc):
                raise
    from errors import ProviderError
    raise ProviderError("Document changed repeatedly; retry the update.", status_code=409,
                        code="library_update_conflict")


async def delete_standard(host: Any, standard_id: str) -> bool:
    """Tombstone a standard while retaining source bytes for frozen runs."""
    repo = LibraryRepository(host)
    record = await repo.get(standard_id)
    if record is None:
        return False
    pack_name = ""
    for _attempt in range(5):
        try:
            async with repo.db.transaction() as tx:
                raw = await repo.get_raw(standard_id, tx)
                if raw is None or raw.get("deleted_at") is not None:
                    return False
                current = repo._decode(raw) or {}
                expected = {"payload": raw.get("payload", {}), "updated_at": raw.get("updated_at"),
                            "deleted_at": None}
                if await repo.compare_and_update(standard_id, expected,
                                                 {"deleted_at": _now(), "updated_at": _now()}, tx):
                    pack_name = str(current.get("pack") or "")
                    break
        except Exception as exc:
            if not _retryable_concurrency_error(exc):
                raise
    else:
        from errors import ProviderError
        raise ProviderError("Document changed repeatedly; retry the delete.", status_code=409,
                            code="library_update_conflict")
    if pack_name and not await _pack_used_by_other_standard(host, standard_id, pack_name):
        deactivate_pack(host, pack_name)
    return True


async def _pack_used_by_other_standard(host: Any, standard_id: str, pack_name: str) -> bool:
    """Return whether any other live shared material still references a rule pack."""
    repo = LibraryRepository(host)
    rows = await _all_documents(repo, {"pack": {"eq": pack_name}, "deleted_at": {"is_null": True}})
    return any(str(row.get("id")) != str(standard_id) and str((LibraryRepository._decode(row) or {}).get("pack") or "") == pack_name for row in rows)

def deactivate_pack(host: Any, pack_name: str) -> None:
    """Remove a pack from active configuration while retaining its bytes for snapshots."""
    config_path = rules_root(host) / "config.json"
    config = read_json(config_path)
    entries = [str(entry) for entry in config.get("packs") or [] if str(entry)]
    kept = [entry for entry in entries if Path(entry).name != pack_name]
    if kept != entries:
        config["packs"] = kept
        write_json(config_path, config)


async def compile_standard(host: Any, standard_id: str) -> None:
    """Desensitize first, then compile one uploaded standard into an active rule pack."""
    record = await get_standard(host, standard_id)
    if record is None:
        return
    await run_in_bg_desens(ensure_rules_config, host)
    source = Path(str(record.get("file_path") or ""))
    if not source.is_file():
        await update_standard(host, standard_id, status=STATUS_FAILED, error_message="原始标准文件已丢失")
        return

    # Strict order: desensitize BEFORE compiling the rule pack.
    record_dir = standard_dir(host, standard_id)
    try:
        source = _contained_file(source, record_dir)
        await update_standard(host, standard_id, desensitization_status="preparing", status=STATUS_COMPILING, error_message="")
        import desensitization_service
        des_manifest = await run_in_bg_desens(
            desensitization_service.pre_desensitize_standard_sync,
            record_dir,
            source,
            str(record.get("file_name") or source.name),
            ocr_cache_dir=shared_root(host) / ".ocr-cache",
        )
        compile_source = Path(str(des_manifest.get("desensitized_path") or "")).resolve()
        if not compile_source.is_file() or compile_source == source.resolve():
            raise RuntimeError("脱敏未生成有效的脱敏副本文件")
        await update_standard(
            host, standard_id,
            desensitization_status=str(des_manifest.get("desensitization_status") or "ready"),
            desensitized_sha256=str(des_manifest.get("desensitized_sha256") or ""),
            desensitization_summary=desensitization_service._standard_db_summary(des_manifest),
        )
    except Exception as des_exc:
        await update_standard(
            host, standard_id,
            desensitization_status="failed",
            desensitized_sha256="",
            desensitization_summary={"error": f"{type(des_exc).__name__}: {des_exc}"[:300]},
            status=STATUS_FAILED,
            error_message=f"文档脱敏失败，未执行编译：{type(des_exc).__name__}: {des_exc}"[:500],
        )
        return

    # Build a fresh revision so failed recompiles cannot remove an active pack.
    pack_name = f"standard-{uuid.uuid4().hex}"
    pack_dir = rules_root(host) / "packs" / pack_name
    pack_path = pack_dir / "pack.json"

    scripts = skill_root() / "scripts"
    compile_cmd = [
        sys.executable, str(scripts / "rules_compile.py"), str(compile_source),
        "--pack", pack_name,
        "--out", str(pack_dir),
        "--title", str(record.get("file_name") or pack_name),
        "--version", "1.0.0",
    ]
    published = False
    try:
        code, output = await _run(compile_cmd, cwd=scripts)
        if code != 0 or not pack_path.is_file():
            await update_standard(host, standard_id, status=STATUS_FAILED, error_message=_first_error(output) or "未从标准文件中解析出规则")
            return

        validate_cmd = [sys.executable, str(scripts / "rules_validate.py"), str(pack_path)]
        code, output = await _run(validate_cmd, cwd=scripts)
        if code != 0:
            await update_standard(host, standard_id, status=STATUS_FAILED, error_message=_first_error(output) or "规则包校验未通过")
            return

        published = await _publish_compiled_standard(host, standard_id, pack_name, pack_path)
    finally:
        if not published:
            if not await run_in_bg_desens(_configured_pack_is_active, host, pack_name):
                shutil.rmtree(pack_dir, ignore_errors=True)


async def _publish_compiled_standard(host: Any, standard_id: str, pack_name: str, pack_path: Path) -> bool:
    """Atomically activate a validated pack while holding the shared-library lock."""
    async with _ASYNC_LIBRARY_LOCK:
        current = await get_standard(host, standard_id)
        if current is None:
            return False
        previous = str(current.get("pack") or "")
        drop_previous = previous and not await _pack_used_by_other_standard(host, standard_id, previous)
        config_path = rules_root(host) / "config.json"
        config = read_json(config_path)
        packs = [entry for entry in config.get("packs", []) if not drop_previous or Path(entry).name != previous]
        pack = read_json(pack_path)
        pack["status"] = STATUS_ACTIVE
        write_json(pack_path, pack)
        config["packs"] = [*packs, f"packs/{pack_name}"]
        write_json(config_path, config)
        await update_standard(
            host, standard_id, status=STATUS_ACTIVE, error_message="", pack=pack_name,
            rules=len(pack.get("rules") or []), pack_version=str(pack.get("version") or "1.0.0"),
        )
        if drop_previous:
            shutil.rmtree(rules_root(host) / "packs" / previous, ignore_errors=True)
        return True


def _configured_pack_is_active(host: Any, pack_name: str) -> bool:
    """Check whether a failed publisher call committed this pack to shared config."""
    with _LIBRARY_LOCK:
        config = read_json(rules_root(host) / "config.json")
        return any(Path(str(entry)).name == pack_name for entry in config.get("packs", []))


async def _run(cmd: list[str], *, cwd: Path) -> tuple[int, str]:
    """Run a skill script with a wall-clock timeout and return its status code and combined output."""
    compile_timeout = max(30, int(os.environ.get("AUDIT_RULE_COMPILE_TIMEOUT_SECONDS", "180")))
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except OSError as exc:
        return 1, f"规则编译失败：{exc}"
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=compile_timeout)
    except asyncio.TimeoutError:
        if proc.returncode is None:
            pid = getattr(proc, "pid", None)
            if os.name == "nt" and pid:
                sys_root = (os.environ.get("SystemRoot") or os.environ.get("WINDIR") or "").strip()
                tk_exe = (
                    str(Path(sys_root) / "System32" / "taskkill.exe")
                    if sys_root and (Path(sys_root) / "System32" / "taskkill.exe").is_file()
                    else "taskkill"
                )
                try:
                    killer = await asyncio.create_subprocess_exec(
                        tk_exe, "/F", "/T", "/PID", str(pid),
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    await asyncio.wait_for(killer.wait(), timeout=10)
                except Exception:
                    pass
            try:
                proc.kill()
            except Exception:
                pass
            await proc.communicate()
        return 1, f"规则编译超时（超过 {compile_timeout}s）"
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.kill()
        await proc.communicate()
        raise
    return int(proc.returncode or 0), stdout.decode("utf-8", "replace")


def _first_error(output: str) -> str:
    """Extract the most useful line from a compiler/validator output."""
    lines = [line.strip() for line in str(output or "").splitlines() if line.strip()]
    for line in lines:
        if line.startswith(("  -", "[FAIL]", "错误", "未从")):
            return line.lstrip("- ").strip()[:400]
    return lines[-1][:400] if lines else ""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _contained_file(path: Path, root: Path) -> Path:
    """Resolve a standard source and reject symlinks or paths outside its ID directory."""
    resolved_root = root.resolve()
    resolved = path.resolve(strict=True)
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError(f"source path escapes its shared record directory: {path.name}") from exc
    if not resolved.is_file():
        raise ValueError(f"source file is not a regular file: {path.name}")
    return resolved


async def validate_frozen_rule_access(context: Any, manifest: dict[str, Any]) -> None:
    """Reject old implicit rules or sources whose role grant/category was revoked."""
    from errors import ProviderError
    rules = manifest.get("rules") or {}
    sources = rules.get("sources") or []
    if rules.get("selection_mode") != "authorized_documents" or not sources:
        raise ProviderError("请重新选择已授权的审核规范后发起审核。", status_code=409, code="audit_rules_reselection_required")
    for source in sources:
        ident = str(source.get("document_id") or "")
        record = await get_standard(context.host, ident)
        if (not record or material_type(record) != "audit_rules"
                or not await standard_accessible(context, ident)):
            raise ProviderError("审核规范授权或资料类别已变更，请重新选择。", status_code=409, code="audit_rules_revoked")
        if (source.get("rule_sheets") or None) != (record.get("rule_sheets") or None):
            raise ProviderError("审核规范工作表选择已变更，请重新选择。", status_code=409,
                                code="audit_rules_selection_changed")


def _load_cached_rule_pack(
    cache_path: Path,
    *,
    document_id: str,
    file_name: str,
    sha256: str,
    rule_sheets: Any,
) -> dict[str, Any] | None:
    """Return a cached parsed rule pack only when content hash and sheet selection match."""
    if not sha256 or not cache_path.is_file():
        return None
    try:
        cached = read_json(cache_path)
    except Exception:  # noqa: BLE001
        return None
    if (
        not isinstance(cached, dict)
        or cached.get("schema_version") != 1
        or str(cached.get("document_id") or "") != str(document_id)
        or str(cached.get("file_name") or "") != str(file_name)
        or str(cached.get("sha256") or "").lower() != sha256.lower()
        or (cached.get("rule_sheets") or None) != (rule_sheets or None)
    ):
        return None
    pack = cached.get("pack")
    if not isinstance(pack, dict) or not isinstance(pack.get("rules"), list) or not pack["rules"]:
        return None
    return pack


def _save_cached_rule_pack(
    cache_path: Path,
    *,
    document_id: str,
    file_name: str,
    sha256: str,
    rule_sheets: Any,
    pack: dict[str, Any],
) -> None:
    """Persist a single-document parsed rule pack atomically for future audit starts."""
    if not sha256:
        return
    import uuid as _uuid

    tmp_path = cache_path.parent / f".{cache_path.name}.{_uuid.uuid4().hex}.tmp"
    try:
        write_json(
            tmp_path,
            {
                "schema_version": 1,
                "document_id": document_id,
                "file_name": file_name,
                "sha256": sha256,
                "rule_sheets": rule_sheets or None,
                "pack": pack,
            },
        )
        tmp_path.replace(cache_path)
    except OSError:
        tmp_path.unlink(missing_ok=True)


def _snapshot_selected_rules(destination: Path, documents: list[dict[str, Any]]) -> dict[str, Any]:
    """Parse frozen, selected rule sources without adding bundled rules."""
    if not documents:
        raise ValueError("Select at least one authorized audit rule document.")
    scripts = skill_root() / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    doc_hashes = [str(item.get("sha256") or "") or _sha256(Path(item["path"])) for item in documents]
    pack: dict[str, Any] | None = None
    single_cache_path: Path | None = None
    if len(documents) == 1 and documents[0].get("pack_cache_path"):
        single_cache_path = Path(str(documents[0]["pack_cache_path"]))
        pack = _load_cached_rule_pack(
            single_cache_path,
            document_id=str(documents[0].get("document_id") or ""),
            file_name=str(documents[0].get("file_name") or ""),
            sha256=doc_hashes[0],
            rule_sheets=documents[0].get("rule_sheets"),
        )
    if pack is None:
        from selected_rules import build_selected_rule_pack
        pack = build_selected_rule_pack(documents)
        if single_cache_path is not None:
            _save_cached_rule_pack(
                single_cache_path,
                document_id=str(documents[0].get("document_id") or ""),
                file_name=str(documents[0].get("file_name") or ""),
                sha256=doc_hashes[0],
                rule_sheets=documents[0].get("rule_sheets"),
                pack=pack,
            )
    pack_path = destination / "selected" / "pack.json"
    write_json(pack_path, pack)
    from rule_analyzer import analyze_rules_heuristic_baseline, validate_rule_execution_plan
    merged_plan_rules: list[dict[str, Any]] = []
    approved_direct_ids: set[str] = set()
    for doc_entry in documents:
        plan_path = doc_entry.get("execution_plan_path")
        if plan_path and Path(plan_path).is_file():
            try:
                loaded_plan = read_json(Path(plan_path))
                for item in loaded_plan.get("rules", []):
                    if isinstance(item, dict):
                        merged_plan_rules.append(item)
                        if item.get("admin_approved_direct") and item.get("rule_id"):
                            approved_direct_ids.add(str(item["rule_id"]))
            except Exception:
                pass
    if merged_plan_rules:
        execution_plan = validate_rule_execution_plan(
            {"rules": merged_plan_rules}, pack["rules"], allow_direct_ids=approved_direct_ids,
        )
    else:
        execution_plan = analyze_rules_heuristic_baseline(pack["rules"])
    plan_file = destination / "selected" / "execution_plan.json"
    write_json(plan_file, execution_plan)
    write_json(destination / "config.json", {"version": 1, "selection_mode": "authorized_documents",
               "builtin": None, "packs": ["selected/pack.json"], "allow_overrides": False})
    return {"rules_dir": str(destination), "selection_mode": "authorized_documents",
            "rule_ids": [item["id"] for item in pack["rules"]],
            "execution_plan_file": str(plan_file),
            "execution_plan_summary": execution_plan.get("summary", {}),
            "sources": [{"document_id": item["document_id"], "file_name": item["file_name"],
                         "sha256": doc_sha,
                         "rule_sheets": item.get("rule_sheets")} for item, doc_sha in zip(documents, doc_hashes)],
            "labels": [pack["pack"]], "packs": [{"pack": pack["pack"], "sha256": _sha256(pack_path)}]}


async def snapshot_audit_library(
    host: Any, destination: Path, *, standard_ids: list[str] | None = None,
    attachment_records: list[dict[str, Any]] | None = None,
    prepare_materials: bool = True, access_context: Any = None,
) -> dict[str, Any]:
    """Freeze selected references, report attachments, and relevant rule packs.

    The shared-library lock is held throughout enumeration, validation, and copy,
    so later uploads/deletions cannot change the returned input set. When
    ``prepare_materials`` is false, source files are frozen first and extracted
    later by the audit workflow. Rule sources are always parsed before queueing.
    """
    destination = Path(destination).resolve()
    materials_root = destination / "materials"
    private_rules_root = destination / "rules"
    destination.mkdir(parents=True, exist_ok=True)
    materials_root.mkdir(parents=True, exist_ok=True)
    material_paths: list[Path] = []
    materials: list[dict[str, Any]] = []
    manifest_items: list[dict[str, Any]] = []
    rule_documents: list[dict[str, Any]] = []
    async with _ASYNC_LIBRARY_LOCK:
        selected_set = None if standard_ids is None else {str(item) for item in standard_ids}
        effective_context = access_context if access_context is not None else host
        if selected_set is None:
            selected_set = set(await list_standard_ids(host, context=effective_context))
        records = []
        for ident in sorted(selected_set):
            if not await standard_accessible(effective_context, ident):
                raise ValueError(f"selected shared material is unavailable: {ident}")
            record = await get_standard(host, ident)
            if record is not None:
                records.append(record)
        records.sort(key=lambda item: str(item.get("id") or ""))
        found_ids = {str(item.get("id") or "") for item in records}
        missing_ids = sorted((selected_set or set()) - found_ids)
        if missing_ids:
            raise ValueError(f"selected shared standards are unavailable: {', '.join(missing_ids)}")
        if selected_set is not None:
            records = [record for record in records if str(record.get("id") or "") in selected_set]
        if not any(material_type(record) == "audit_rules" for record in records):
            raise ValueError("Select at least one authorized audit rule document.")
        ids: set[str] = set()
        target_dirs: set[str] = set()
        for index, record in enumerate(records, start=1):
            standard_id = str(record.get("id") or "")
            if not standard_id or standard_id in ids:
                raise ValueError(f"shared library contains an invalid or duplicate record ID: {standard_id!r}")
            ids.add(standard_id)
            record_root = standard_dir(host, standard_id)
            try:
                source_path = await _snapshot_thread(
                    _contained_file, Path(str(record.get("file_path") or "")), record_root,
                )
            except (OSError, ValueError) as exc:
                raise ValueError(f"shared material {standard_id} source is unavailable: {exc}") from exc
            recorded_hash = str(record.get("sha256") or "").strip().lower()
            source_hash = await _snapshot_thread(_sha256, source_path) if prepare_materials or not recorded_hash else recorded_hash
            if recorded_hash and prepare_materials and source_hash != recorded_hash:
                raise ValueError(f"shared material {standard_id} hash differs from its record")
            original_name = safe_name(str(record.get("file_name") or source_path.name))
            if Path(original_name).suffix.lower() not in SUPPORTED_SUFFIXES:
                raise ValueError(f"shared material {standard_id} has unsupported type: {Path(original_name).suffix}")
            id_dir_name = safe_name(standard_id)
            if id_dir_name in target_dirs:
                raise ValueError(f"shared record IDs collide in snapshot path: {id_dir_name}")
            target_dirs.add(id_dir_name)
            target_dir = materials_root / id_dir_name
            target_dir.mkdir(parents=True, exist_ok=False)
            target = target_dir / original_name
            await _snapshot_thread(_link_or_copy, source_path, target)
            copied_hash = await _snapshot_thread(_sha256, target) if prepare_materials or not recorded_hash else recorded_hash
            if prepare_materials and copied_hash != source_hash:
                raise ValueError(f"shared material {standard_id} changed during snapshot copy")
            reference_id = f"M{index:02d}"
            category = material_type(record)
            if category == "audit_rules":
                if recorded_hash and await _snapshot_thread(_sha256, target) != recorded_hash:
                    raise ValueError(f"selected audit rule document changed: {standard_id}")
                cached_plan_path = _preprocessed_dir(record_root) / "rule_execution_plan.json"
                valid_plan = await _snapshot_thread(
                    _load_valid_execution_plan, record_root, copied_hash, record.get("rule_sheets"),
                )
                rule_documents.append({
                    "document_id": standard_id, "file_name": original_name, "path": target,
                    "sha256": copied_hash,
                    "rule_sheets": record.get("rule_sheets"),
                    "pack_cache_path": str(_preprocessed_dir(record_root) / "rule_pack.json"),
                    "execution_plan_path": str(cached_plan_path) if valid_plan is not None else None,
                })
            # Freeze preprocessed index files if available and SHA-256 matches
            prep_index_file = None
            for idx_name in ("standard_index.json", "ledger_index.json"):
                candidate_idx = _preprocessed_dir(record_root) / idx_name
                if await _snapshot_thread(candidate_idx.is_file):
                    try:
                        idx_payload = await _snapshot_thread(read_json, candidate_idx)
                        if (str(idx_payload.get("sha256") or "").lower() == copied_hash.lower()
                                or (idx_payload.get("desensitized_sha256")
                                    and str(idx_payload.get("desensitized_sha256")).lower() == copied_hash.lower())):
                            frozen_idx_dir = destination / "preprocessed" / id_dir_name
                            frozen_idx_dir.mkdir(parents=True, exist_ok=True)
                            frozen_idx = frozen_idx_dir / idx_name
                            await _snapshot_thread(_link_or_copy, candidate_idx, frozen_idx)
                            prep_index_file = str(frozen_idx)
                            break
                    except Exception:
                        pass
            if not prepare_materials:
                material_paths.append(target)
                manifest_items.append({
                    "reference_id": reference_id, "standard_id": standard_id,
                    "source": "shared_standard", "filename": original_name,
                    "kind": MATERIAL_TYPES[category], "material_type": category,
                    "sha256": copied_hash,
                    **({"preprocessed_index": prep_index_file} if prep_index_file else {}),
                    **(await _tag_snapshot(host, standard_id)),
                })
                continue
            scripts = skill_root() / "scripts"
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            if category == "audit_rules":
                from selected_rules import read_rule_document
                parsed_rules = await _snapshot_thread(read_rule_document,
                    target, document_id=standard_id, file_name=original_name,
                    rule_sheets=record.get("rule_sheets"),
                )
                extracted = {
                    "sha256": copied_hash,
                    "content": json.dumps(parsed_rules, ensure_ascii=False),
                    "source_position": [item["source_position"] for item in parsed_rules],
                }
            else:
                extracted = await _snapshot_thread(_load_valid_preprocessed_material, record_root, copied_hash)
                if extracted is None:
                    from audit_materials import read_material
                    extracted = await _snapshot_thread(read_material, target, destination / "extract" / id_dir_name)
            if extracted["sha256"] != copied_hash:
                raise ValueError(f"snapshot material {standard_id} hash changed during reading")
            material = {
                "reference_id": reference_id,
                "standard_id": standard_id,
                "filename": original_name,
                "kind": MATERIAL_TYPES[category], "material_type": category, "source": "shared_standard",
                "sha256": copied_hash,
                "content": extracted["content"],
                "source_position": extracted["source_position"],
            }
            material_paths.append(target)
            materials.append(material)
            manifest_items.append({
                "reference_id": reference_id, "standard_id": standard_id,
                "source": "shared_standard",
                "filename": original_name, "kind": MATERIAL_TYPES[category], "material_type": category,
                "sha256": copied_hash, "characters": len(extracted["content"]),
                "source_position_count": len(extracted["source_position"]),
                **(await _tag_snapshot(host, standard_id)),
            })
        selected_attachments = list(attachment_records or [])
        for attachment in selected_attachments:
            attachment_id = str(attachment.get("id") or "")
            original_name = safe_name(str(attachment.get("file_name") or ""))
            if not attachment_id or Path(original_name).suffix.lower() not in SUPPORTED_SUFFIXES:
                raise ValueError(f"selected report attachment has invalid metadata: {attachment_id!r}")
            source_path = Path(str(attachment.get("file_path") or ""))
            if not await _snapshot_thread(source_path.is_file):
                raise ValueError(f"selected report attachment is unavailable: {original_name}")
            expected_hash = str(attachment.get("sha256") or "").strip().lower()
            source_hash = await _snapshot_thread(_sha256, source_path) if prepare_materials or not expected_hash else expected_hash
            if expected_hash and prepare_materials and expected_hash != source_hash:
                raise ValueError(f"selected report attachment changed: {original_name}")
            id_dir_name = safe_name(attachment_id)
            target_dir = materials_root / f"attachment-{id_dir_name}"
            target_dir.mkdir(parents=True, exist_ok=False)
            target = target_dir / original_name
            await _snapshot_thread(_link_or_copy, source_path, target)
            copied_hash = await _snapshot_thread(_sha256, target) if prepare_materials or not expected_hash else expected_hash
            if prepare_materials and copied_hash != source_hash:
                raise ValueError(f"selected report attachment changed during snapshot copy: {original_name}")
            reference_id = f"M{len(manifest_items) + 1:02d}"
            if not prepare_materials:
                material_paths.append(target)
                manifest_items.append({
                    "reference_id": reference_id, "attachment_id": attachment_id,
                    "source": "report_attachment", "filename": original_name,
                    "kind": str(attachment.get("kind") or classify_material(original_name)),
                    "sha256": copied_hash,
                })
                continue
            scripts = skill_root() / "scripts"
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            from audit_materials import read_material
            extracted = await _snapshot_thread(read_material, target, destination / "extract" / f"attachment-{id_dir_name}")
            if extracted["sha256"] != copied_hash:
                raise ValueError(f"snapshot report attachment changed during reading: {original_name}")
            material = {
                "reference_id": reference_id,
                "attachment_id": attachment_id,
                "source": "report_attachment",
                "filename": original_name,
                "kind": extracted["kind"],
                "sha256": copied_hash,
                "content": extracted["content"],
                "source_position": extracted["source_position"],
            }
            material_paths.append(target)
            materials.append(material)
            manifest_items.append({
                "reference_id": reference_id, "attachment_id": attachment_id,
                "source": "report_attachment", "filename": original_name,
                "kind": extracted["kind"], "sha256": copied_hash,
                "characters": len(extracted["content"]),
                "source_position_count": len(extracted["source_position"]),
            })
        rule_snapshot = await _snapshot_thread(_snapshot_selected_rules, private_rules_root, rule_documents)
    snapshot = {
        "material_paths": material_paths,
        "materials": materials,
        "rules_dir": Path(rule_snapshot["rules_dir"]),
        "manifest": {"materials": manifest_items, "rules": rule_snapshot},
    }
    await _snapshot_thread(write_json, destination / "audit-library-snapshot.json", {
        **snapshot["manifest"],
        "material_paths": [str(path) for path in material_paths],
        "rules_dir": str(snapshot["rules_dir"]),
        "prepared": bool(prepare_materials),
    })
    return snapshot


async def _snapshot_thread(function: Any, *args: Any, **kwargs: Any) -> Any:
    """Run blocking snapshot work on the dedicated background audit pool."""
    worker = asyncio.create_task(run_in_bg_audit(function, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        try:
            worker.result()
        except Exception:
            pass
        raise


def _link_or_copy(source: Path, destination: Path) -> None:
    """Freeze an immutable uploaded file quickly, falling back across volumes."""
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)
