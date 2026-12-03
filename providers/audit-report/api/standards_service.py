# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Provider-shared audit reference materials and legacy rule-pack operations.

Standards live in a provider-shared library with per-document role grants.
Files live under ``<provider-data-root>/_shared`` instead of the
per-user provider directory::

    _shared/
    |-- standards/<id>/original.<ext>   uploaded reference file
    |-- standards/<id>/standard.json    metadata + read/legacy compile state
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
import sqlite3
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any

from storage import has_configured_shared_data_dir, shared_data_dir

import batch_audit

from upload_types import SUPPORTED_SUFFIXES, validate_upload

STATUS_COMPILING = "compiling"
STATUS_ACTIVE = "active"
STATUS_FAILED = "failed"
STATUS_UPLOADED = "uploaded"
READ_READING = "reading"
READ_READY = "ready"
READ_FAILED = "failed"
_LIBRARY_LOCK = RLock()
MATERIAL_TYPES = {"audit_rules": "audit_rules", "test_standard": "standard",
                  "equipment_ledger": "ledger", "reference": "supplement"}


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


def _db_path(host: Any) -> Path:
    return standards_root(host) / "library.db"


def _scope(host: Any) -> str:
    return str(standards_root(host).resolve())


@contextmanager
def _connect(host: Any):
    """Yield a configured SQLite connection and always close its file handle."""
    path = _db_path(host)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=5000")
    db.execute("PRAGMA journal_mode=WAL")
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def _ensure_library(host: Any) -> None:
    """Create the shared library index and idempotently import legacy JSON records."""
    if _db_path(host).is_file():
        with _connect(host) as existing:
            if existing.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone():
                if existing.execute("SELECT 1 FROM schema_migrations WHERE version=1").fetchone():
                    return
    with _LIBRARY_LOCK, _connect(host) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS library_documents(
          scope TEXT NOT NULL, id TEXT NOT NULL, file_name TEXT NOT NULL DEFAULT '',
          file_path TEXT NOT NULL DEFAULT '', extension TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL DEFAULT 0,
          sha256 TEXT NOT NULL DEFAULT '', uploaded_by TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '',
          read_status TEXT NOT NULL DEFAULT '', read_error TEXT NOT NULL DEFAULT '', pack TEXT NOT NULL DEFAULT '',
          payload TEXT NOT NULL, deleted_at TEXT,
          PRIMARY KEY(scope,id));
        CREATE TABLE IF NOT EXISTS library_tags(
          scope TEXT NOT NULL,id TEXT NOT NULL,name TEXT NOT NULL,normalized_name TEXT NOT NULL,
          created_by TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
          PRIMARY KEY(scope,id),UNIQUE(scope,normalized_name));
        CREATE TABLE IF NOT EXISTS library_document_tags(
          scope TEXT NOT NULL,document_id TEXT NOT NULL,tag_id TEXT NOT NULL,
          PRIMARY KEY(scope,document_id,tag_id));
        CREATE INDEX IF NOT EXISTS ix_library_document_tags_tag ON library_document_tags(scope,tag_id,document_id);
        CREATE TABLE IF NOT EXISTS library_document_roles(
          scope TEXT NOT NULL,document_id TEXT NOT NULL,role_scope TEXT NOT NULL,role_id TEXT NOT NULL,
          granted_by TEXT NOT NULL,granted_at TEXT NOT NULL,
          PRIMARY KEY(scope,document_id,role_scope,role_id));
        CREATE INDEX IF NOT EXISTS ix_library_document_roles_role
          ON library_document_roles(scope,role_scope,role_id,document_id);
        CREATE TABLE IF NOT EXISTS library_changes(
          id INTEGER PRIMARY KEY AUTOINCREMENT,actor_id TEXT NOT NULL,action TEXT NOT NULL,
          affected_ids TEXT NOT NULL,created_at TEXT NOT NULL);
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(library_documents)").fetchall()}
        for name, declaration in {
            "file_name": "TEXT NOT NULL DEFAULT ''", "file_path": "TEXT NOT NULL DEFAULT ''",
            "extension": "TEXT NOT NULL DEFAULT ''", "size": "INTEGER NOT NULL DEFAULT 0",
            "sha256": "TEXT NOT NULL DEFAULT ''", "uploaded_by": "TEXT NOT NULL DEFAULT ''",
            "created_at": "TEXT NOT NULL DEFAULT ''", "updated_at": "TEXT NOT NULL DEFAULT ''",
            "read_status": "TEXT NOT NULL DEFAULT ''", "read_error": "TEXT NOT NULL DEFAULT ''",
            "pack": "TEXT NOT NULL DEFAULT ''", "payload": "TEXT NOT NULL DEFAULT '{}'", "deleted_at": "TEXT",
        }.items():
            if name not in columns:
                db.execute(f"ALTER TABLE library_documents ADD COLUMN {name} {declaration}")
        db.execute("CREATE INDEX IF NOT EXISTS ix_library_documents_order ON library_documents(scope,deleted_at,created_at DESC,id DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS ix_library_documents_name ON library_documents(scope,file_name)")
        migration = db.execute("SELECT 1 FROM schema_migrations WHERE version=1").fetchone()
        if migration:
            return
        db.execute("BEGIN IMMEDIATE")
        scope = _scope(host)
        rows = db.execute("SELECT id FROM library_documents WHERE scope=?", (scope,)).fetchall()
        known = {row[0] for row in rows}
        root = standards_root(host)
        for folder in root.iterdir() if root.is_dir() else ():
            if not folder.is_dir() or folder.name in known:
                continue
            record = read_json(folder / "standard.json")
            if record:
                record.setdefault("id", folder.name)
                db.execute("INSERT OR IGNORE INTO library_documents(scope,id,file_name,file_path,extension,size,sha256,uploaded_by,created_at,updated_at,read_status,read_error,pack,payload) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (scope, folder.name, str(record.get("file_name") or ""), str(record.get("file_path") or ""),
                            str(record.get("extension") or ""), int(record.get("size") or 0), str(record.get("sha256") or ""),
                            str(record.get("uploaded_by") or ""), str(record.get("created_at") or ""),
                            str(record.get("updated_at") or ""), str(record.get("read_status") or ""),
                            str(record.get("read_error") or ""), str(record.get("pack") or ""),
                            json.dumps(record, ensure_ascii=False)))
            elif (folder / "standard.json").is_file():
                raise ValueError(f"legacy shared material metadata is unreadable: {folder.name}/standard.json")
        db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(1,?)", (_now(),))
        db.commit()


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


def can_operation(context: Any, operation: str) -> bool:
    """Check the trusted admin flag or an explicitly granted provider operation."""
    admin, _, operations = access_values(context)
    return admin or operation in operations


def _require_operation(context: Any, operation: str) -> None:
    """Reject a provider operation that Core did not grant to this request."""
    if not can_operation(context, operation):
        from errors import ProviderError
        raise ProviderError("This operation is not allowed.", status_code=403, code="operation_forbidden")


def standard_accessible(context: Any, standard_id: str) -> bool:
    """Return whether the current request may read one shared source document."""
    admin, roles, _ = access_values(context)
    if admin or can_operation(context, "library.manage"):
        return get_standard(getattr(context, "host", context), standard_id) is not None
    if not roles:
        return False
    host = getattr(context, "host", context)
    _ensure_library(host)
    marks = ",".join("?" for _ in roles)
    with _connect(host) as db:
        row = db.execute(
            f"SELECT 1 FROM library_document_roles WHERE scope=? AND document_id=? AND role_id IN ({marks}) "
            "AND EXISTS (SELECT 1 FROM library_documents d WHERE d.scope=library_document_roles.scope "
            "AND d.id=library_document_roles.document_id AND d.deleted_at IS NULL) LIMIT 1",
            [_scope(host), standard_id, *sorted(roles)],
        ).fetchone()
    return row is not None


def standard_authorized_for_retry(context: Any, standard_id: str) -> bool:
    """Check current access evidence for a frozen source, including a deleted tombstone."""
    admin, roles, _ = access_values(context)
    if admin or can_operation(context, "library.manage"):
        return True
    if not roles:
        return False
    host = getattr(context, "host", context)
    _ensure_library(host)
    marks = ",".join("?" for _ in roles)
    with _connect(host) as db:
        row = db.execute(f"SELECT 1 FROM library_document_roles WHERE scope=? AND document_id=? AND role_id IN ({marks}) LIMIT 1",
                         [_scope(host), standard_id, *sorted(roles)]).fetchone()
    return row is not None


def require_standard_access(context: Any, standard_id: str) -> dict[str, Any]:
    """Return a readable standard or hide unauthorized IDs as not found."""
    from errors import ProviderError
    host = getattr(context, "host", context)
    record = get_standard(host, standard_id) if standard_accessible(context, standard_id) else None
    if record is None:
        raise ProviderError("Standard not found", status_code=404, code="standard_not_found")
    return record


def tag_list(context: Any, *, manageable: bool = False) -> list[dict[str, Any]]:
    """Return tags visible through accessible documents, or the full directory for managers."""
    host = getattr(context, "host", context)
    _ensure_library(host)
    scope = _scope(host)
    admin, roles, _ = access_values(context)
    manage = manageable and (admin or can_operation(context, "library.tags.manage")
                             or can_operation(context, "library.manage")
                             or can_operation(context, "library.access.manage"))
    if manage:
        query = "SELECT t.id,t.name,COUNT(x.document_id) AS document_count FROM library_tags t LEFT JOIN library_document_tags x ON x.scope=t.scope AND x.tag_id=t.id WHERE t.scope=? GROUP BY t.id ORDER BY lower(t.name),t.id"
        args: list[Any] = [scope]
    else:
        acl = "" if admin or can_operation(context, "library.manage") else " AND EXISTS (SELECT 1 FROM library_document_roles r WHERE r.scope=x.scope AND r.document_id=x.document_id AND r.role_id IN (" + (",".join("?" for _ in roles) or "NULL") + "))"
        query = "SELECT t.id,t.name,COUNT(DISTINCT x.document_id) AS document_count FROM library_tags t JOIN library_document_tags x ON x.scope=t.scope AND x.tag_id=t.id JOIN library_documents d ON d.scope=x.scope AND d.id=x.document_id AND d.deleted_at IS NULL WHERE t.scope=?" + acl + " GROUP BY t.id ORDER BY lower(t.name),t.id"
        args = [scope, *([] if admin or can_operation(context, "library.manage") else sorted(roles))]
    with _connect(host) as db:
        return [dict(row) for row in db.execute(query, args).fetchall()]


def mutate_tags(context: Any, action: str, *, tag_id: str = "", name: str = "") -> dict[str, Any] | bool:
    """Create, rename, or delete one tag while preserving document and role links."""
    from errors import ProviderError
    _require_operation(context, "library.tags.manage")
    host = getattr(context, "host", context)
    _ensure_library(host)
    scope = _scope(host)
    now = _now()
    with _connect(host) as db:
        if action == "create" or action == "rename":
            clean = str(name or "").strip()
            if not clean:
                raise ProviderError("Tag name is required.", status_code=422, code="invalid_tag")
            ident = tag_id or uuid.uuid4().hex
            try:
                if action == "create":
                    db.execute("INSERT INTO library_tags(scope,id,name,normalized_name,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                               (scope, ident, clean, clean.casefold(), str(getattr(context, "user_id", "")), now, now))
                else:
                    cur = db.execute("UPDATE library_tags SET name=?,normalized_name=?,updated_at=? WHERE scope=? AND id=?",
                                     (clean, clean.casefold(), now, scope, tag_id))
                    if not cur.rowcount:
                        raise ProviderError("Tag not found.", status_code=404, code="tag_not_found")
            except sqlite3.IntegrityError as exc:
                raise ProviderError("A tag with this name already exists.", status_code=409, code="tag_duplicate") from exc
            return {"id": ident, "name": clean}
        cur = db.execute("DELETE FROM library_tags WHERE scope=? AND id=?", (scope, tag_id))
        db.execute("DELETE FROM library_document_tags WHERE scope=? AND tag_id=?", (scope, tag_id))
        return bool(cur.rowcount)


def batch_update(context: Any, ids: list[str], *, action: str,
                 tag_ids: Any = None, role_ids: list[dict[str, str]] | None = None,
                 replace_role_ids: list[dict[str, str]] | None = None,
                 replace_tag_names: list[str] | None = None,
                 category: str | None = None,
                 rule_sheets: list[str] | None = None) -> dict[str, Any]:
    """Apply tag changes or incremental/replacement role updates with item-level results."""
    from errors import ProviderError
    _require_operation(context, "library.manage" if action in {"tags", "metadata"} else "library.access.manage")
    if category is not None:
        validate_material_type(category)
    if rule_sheets is not None:
        if (not isinstance(rule_sheets, list)
                or any(not isinstance(item, str) or not item.strip() for item in rule_sheets)):
            from errors import ProviderError
            raise ProviderError("rule_sheets must be a list of worksheet names.", status_code=422,
                                code="invalid_rule_sheets")
        rule_sheets = list(dict.fromkeys(item.strip() for item in rule_sheets))
    update_tags = action == "tags" or (action == "metadata" and replace_tag_names is not None)
    host = getattr(context, "host", context)
    _ensure_library(host)
    scope = _scope(host)
    actor = str(getattr(context, "user_id", "") or getattr(getattr(host, "user", None), "user_id", ""))
    results = []
    with _LIBRARY_LOCK, _connect(host) as db:
        if update_tags and replace_tag_names is not None:
            db.execute("BEGIN IMMEDIATE")
        if update_tags:
            if replace_tag_names is not None:
                normalized_names = [name.casefold() for name in replace_tag_names]
                if normalized_names:
                    present_names = {row[0] for row in db.execute(
                        f"SELECT normalized_name FROM library_tags WHERE scope=? AND normalized_name IN ({','.join('?' for _ in normalized_names)})",
                        [scope, *normalized_names]).fetchall()}
                else:
                    present_names = set()
                missing_tag_names = [name for name in replace_tag_names if name.casefold() not in present_names]
                has_valid_document = any(db.execute(
                    "SELECT 1 FROM library_documents WHERE scope=? AND id=? AND deleted_at IS NULL",
                    (scope, ident)).fetchone() for ident in ids)
                if missing_tag_names and has_valid_document:
                    _require_operation(context, "library.tags.manage")
            else:
                add_tags, remove_tags = tag_ids or ([], [])
                requested_tags = set(add_tags) | set(remove_tags)
                if requested_tags:
                    present = {row[0] for row in db.execute(
                        f"SELECT id FROM library_tags WHERE scope=? AND id IN ({','.join('?' for _ in requested_tags)})",
                        [scope, *sorted(requested_tags)]).fetchall()}
                    if present != requested_tags:
                        raise ProviderError("One or more tags are unavailable.", status_code=422, code="invalid_tags")
        for ident in ids:
            exists = db.execute("SELECT 1 FROM library_documents WHERE scope=? AND id=? AND deleted_at IS NULL",
                                (scope, ident)).fetchone()
            if not exists:
                results.append({"id": ident, "success": False, "error_code": "not_found", "message": "Document not found."})
                continue
            replace_savepoint = False
            if action == "metadata":
                db.execute("SAVEPOINT document_metadata")
            try:
                if update_tags:
                    if replace_tag_names is not None:
                        db.execute("SAVEPOINT replace_document_tags")
                        replace_savepoint = True
                        for name in missing_tag_names:
                            db.execute("INSERT OR IGNORE INTO library_tags(scope,id,name,normalized_name,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                                       (scope, uuid.uuid4().hex, name, name.casefold(), actor, _now(), _now()))
                        if replace_tag_names:
                            rows = db.execute(
                                f"SELECT id,normalized_name FROM library_tags WHERE scope=? AND normalized_name IN ({','.join('?' for _ in replace_tag_names)})",
                                [scope, *[name.casefold() for name in replace_tag_names]]).fetchall()
                            tag_by_name = {row["normalized_name"]: row["id"] for row in rows}
                            tag_ids_to_add = [tag_by_name[name.casefold()] for name in replace_tag_names]
                        else:
                            tag_ids_to_add = []
                        db.execute("DELETE FROM library_document_tags WHERE scope=? AND document_id=?", (scope, ident))
                        for tag_id in tag_ids_to_add:
                            db.execute("INSERT INTO library_document_tags(scope,document_id,tag_id) VALUES(?,?,?)",
                                       (scope, ident, tag_id))
                        db.execute("RELEASE SAVEPOINT replace_document_tags")
                        replace_savepoint = False
                    else:
                        add, remove = tag_ids or ([], [])
                        for tag in add:
                            db.execute("INSERT OR IGNORE INTO library_document_tags(scope,document_id,tag_id) VALUES(?,?,?)", (scope, ident, tag))
                        for tag in remove:
                            db.execute("DELETE FROM library_document_tags WHERE scope=? AND document_id=? AND tag_id=?", (scope, ident, tag))
                elif action == "access":
                    if replace_role_ids is not None:
                        db.execute("SAVEPOINT replace_document_roles")
                        replace_savepoint = True
                        db.execute("DELETE FROM library_document_roles WHERE scope=? AND document_id=?", (scope, ident))
                        for entry in replace_role_ids:
                            db.execute("INSERT INTO library_document_roles(scope,document_id,role_scope,role_id,granted_by,granted_at) VALUES(?,?,?,?,?,?)",
                                       (scope, ident, str(entry["scope"]), str(entry["id"]), actor, _now()))
                        db.execute("RELEASE SAVEPOINT replace_document_roles")
                        replace_savepoint = False
                    else:
                        for entry in role_ids or []:
                            role_id, role_scope = str(entry["id"]), str(entry["scope"])
                            if entry.get("add"):
                                db.execute("INSERT OR IGNORE INTO library_document_roles(scope,document_id,role_scope,role_id,granted_by,granted_at) VALUES(?,?,?,?,?,?)",
                                           (scope, ident, role_scope, role_id, actor, _now()))
                            else:
                                db.execute("DELETE FROM library_document_roles WHERE scope=? AND document_id=? AND role_scope=? AND role_id=?",
                                           (scope, ident, role_scope, role_id))
                if action == "metadata" and category is not None:
                    row = db.execute("SELECT payload FROM library_documents WHERE scope=? AND id=?", (scope, ident)).fetchone()
                    record = json.loads(row[0])
                    record.update(material_type=category, kind=MATERIAL_TYPES[category], updated_at=_now())
                    db.execute("UPDATE library_documents SET payload=?,updated_at=? WHERE scope=? AND id=?",
                               (json.dumps(record, ensure_ascii=False), record["updated_at"], scope, ident))
                if action == "metadata" and rule_sheets is not None:
                    row = db.execute("SELECT payload FROM library_documents WHERE scope=? AND id=?", (scope, ident)).fetchone()
                    record = json.loads(row[0])
                    record["rule_sheets"] = rule_sheets
                    record["updated_at"] = _now()
                    db.execute("UPDATE library_documents SET payload=?,updated_at=? WHERE scope=? AND id=?",
                               (json.dumps(record, ensure_ascii=False), record["updated_at"], scope, ident))
                if action == "metadata":
                    db.execute("RELEASE SAVEPOINT document_metadata")
                results.append({"id": ident, "success": True, "error_code": "", "message": ""})
            except sqlite3.Error:
                if replace_savepoint:
                    savepoint = "replace_document_tags" if update_tags else "replace_document_roles"
                    db.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    db.execute(f"RELEASE SAVEPOINT {savepoint}")
                if action == "metadata":
                    db.execute("ROLLBACK TO SAVEPOINT document_metadata")
                    db.execute("RELEASE SAVEPOINT document_metadata")
                results.append({"id": ident, "success": False, "error_code": "storage_error", "message": "Update failed."})
        if results:
            db.execute("INSERT INTO library_changes(actor_id,action,affected_ids,created_at) VALUES(?,?,?,?)",
                       (actor, action, json.dumps([x["id"] for x in results if x["success"]]), _now()))
    succeeded = sum(1 for item in results if item["success"])
    return {"items": results, "succeeded": succeeded, "failed": len(results) - succeeded}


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
    """Write an indented UTF-8 JSON document atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def standard_dir(host: Any, standard_id: str) -> Path:
    """Return one standard's directory inside the shared library."""
    return standards_root(host) / str(standard_id)


def get_standard(host: Any, standard_id: str) -> dict[str, Any] | None:
    """Return one standard record, or ``None`` when it does not exist."""
    _ensure_library(host)
    with _connect(host) as db:
        row = db.execute("SELECT payload FROM library_documents WHERE scope=? AND id=? AND deleted_at IS NULL",
                         (_scope(host), str(standard_id))).fetchone()
    if not row:
        return None
    record = json.loads(row[0])
    record["material_type"] = material_type(record)
    record["kind"] = MATERIAL_TYPES[record["material_type"]]
    return record


def _tag_snapshot(host: Any, standard_id: str) -> dict[str, Any]:
    """Capture current tag IDs and names for an immutable audit manifest."""
    _ensure_library(host)
    with _connect(host) as db:
        rows = db.execute("SELECT t.id,t.name FROM library_document_tags x JOIN library_tags t "
                          "ON t.scope=x.scope AND t.id=x.tag_id WHERE x.scope=? AND x.document_id=? "
                          "ORDER BY lower(t.name),t.id", (_scope(host), standard_id)).fetchall()
    return {"tag_ids": [row["id"] for row in rows], "tag_names_at_run": [row["name"] for row in rows]}


def list_standards(host: Any, *, context: Any = None, page: int = 1, page_size: int = 20,
                   query: str = "", tag_ids: list[str] | None = None,
                   untagged: bool = False, include_total: bool = False,
                   assigned_role: str = "", assigned_only: bool = False) -> Any:
    """Return the ACL-filtered, stable page of shared materials."""
    _ensure_library(host)
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 20), 100))
    scope = _scope(host)
    admin, role_ids, _ = access_values(context) if context is not None else (False, set(), set())
    show_role_ids = context is not None and (admin or can_operation(context, "library.access.manage"))
    tag_ids = list(dict.fromkeys(str(i) for i in (tag_ids or [])))
    if untagged and tag_ids:
        from errors import ProviderError
        raise ProviderError("untagged cannot be combined with tag_ids.", status_code=422, code="invalid_filter")
    where = ["d.scope=?", "d.deleted_at IS NULL"]
    args: list[Any] = [scope]
    if not admin and not can_operation(context, "library.manage"):
        if not role_ids:
            return {"items": [], "total": 0, "page": page, "page_size": page_size} if include_total else []
        marks = ",".join("?" for _ in role_ids)
        where.append(f"EXISTS (SELECT 1 FROM library_document_roles r WHERE r.scope=d.scope AND r.document_id=d.id AND r.role_id IN ({marks}))")
        args.extend(sorted(role_ids))
    if query.strip():
        where.append("lower(d.file_name) LIKE ?")
        args.append(f"%{query.strip().lower()}%")
    if untagged:
        where.append("NOT EXISTS (SELECT 1 FROM library_document_tags x WHERE x.scope=d.scope AND x.document_id=d.id)")
    elif tag_ids:
        marks = ",".join("?" for _ in tag_ids)
        where.append(f"EXISTS (SELECT 1 FROM library_document_tags x WHERE x.scope=d.scope AND x.document_id=d.id AND x.tag_id IN ({marks}))")
        args.extend(tag_ids)
    if assigned_role and assigned_only:
        where.append("EXISTS (SELECT 1 FROM library_document_roles ar WHERE ar.scope=d.scope AND ar.document_id=d.id AND ar.role_id=?)")
        args.append(assigned_role)
    predicate = " AND ".join(where)
    with _connect(host) as db:
        total = db.execute(f"SELECT COUNT(*) FROM library_documents d WHERE {predicate}", args).fetchone()[0]
        rows = db.execute(f"SELECT d.id,d.payload FROM library_documents d WHERE {predicate} "
                          "ORDER BY d.created_at DESC,d.id DESC LIMIT ? OFFSET ?",
                          [*args, page_size, (page - 1) * page_size]).fetchall()
        items = []
        for row in rows:
            item = json.loads(row["payload"])
            item["material_type"] = material_type(item)
            item["kind"] = MATERIAL_TYPES[item["material_type"]]
            tags = db.execute("SELECT t.id,t.name FROM library_document_tags x JOIN library_tags t "
                              "ON t.scope=x.scope AND t.id=x.tag_id WHERE x.scope=? AND x.document_id=? ORDER BY lower(t.name),t.id",
                              (scope, row["id"])).fetchall()
            item["tag_ids"] = [tag["id"] for tag in tags]
            item["tags"] = [{"id": tag["id"], "name": tag["name"]} for tag in tags]
            if show_role_ids:
                assignments = db.execute(
                    "SELECT role_id FROM library_document_roles WHERE scope=? AND document_id=? ORDER BY role_id",
                    (scope, row["id"]),
                ).fetchall()
                item["role_ids"] = [assignment["role_id"] for assignment in assignments]
            items.append(item)
    if include_total:
        return {"items": items, "total": total, "page": page, "page_size": page_size}
    return items


def list_standard_ids(host: Any, *, context: Any, query: str = "", tag_ids: list[str] | None = None,
                     untagged: bool = False) -> list[str]:
    """Return all matching accessible IDs for explicit default/replacement selection actions."""
    _ensure_library(host)
    admin, roles, _ = access_values(context)
    tags = list(dict.fromkeys(str(value) for value in (tag_ids or [])))
    if untagged and tags:
        from errors import ProviderError
        raise ProviderError("untagged cannot be combined with tag_ids.", status_code=422, code="invalid_filter")
    where, args = ["d.scope=?", "d.deleted_at IS NULL"], [_scope(host)]
    if not admin and not can_operation(context, "library.manage"):
        if not roles:
            return []
        where.append("EXISTS (SELECT 1 FROM library_document_roles r WHERE r.scope=d.scope AND r.document_id=d.id AND r.role_id IN (" + ",".join("?" for _ in roles) + "))")
        args.extend(sorted(roles))
    if query.strip():
        where.append("lower(d.file_name) LIKE ?")
        args.append(f"%{query.strip().lower()}%")
    if untagged:
        where.append("NOT EXISTS (SELECT 1 FROM library_document_tags x WHERE x.scope=d.scope AND x.document_id=d.id)")
    elif tags:
        where.append("EXISTS (SELECT 1 FROM library_document_tags x WHERE x.scope=d.scope AND x.document_id=d.id AND x.tag_id IN (" + ",".join("?" for _ in tags) + "))")
        args.extend(tags)
    with _connect(host) as db:
        return [row[0] for row in db.execute("SELECT d.id FROM library_documents d WHERE " + " AND ".join(where) +
            " ORDER BY d.created_at DESC,d.id DESC", args).fetchall()]


def list_role_catalog(host: Any, role_id: str, *, page: int = 1, page_size: int = 20,
                      query: str = "", tag_ids: list[str] | None = None, assigned: str = "all",
                      untagged: bool = False) -> dict[str, Any]:
    """Return assignment-only metadata for a Core role without exposing source paths or read errors."""
    from errors import ProviderError
    _ensure_library(host)
    page, page_size = max(1, int(page)), max(1, min(int(page_size), 100))
    tags = list(dict.fromkeys(str(value) for value in (tag_ids or [])))
    if untagged and tags:
        raise ProviderError("untagged cannot be combined with tag_ids.", status_code=422, code="invalid_filter")
    if assigned not in {"all", "true", "false"}:
        raise ProviderError("assigned must be all, true, or false.", status_code=422, code="invalid_filter")
    where, args = ["d.scope=?", "d.deleted_at IS NULL"], [_scope(host)]
    if query.strip():
        where.append("lower(d.file_name) LIKE ?")
        args.append(f"%{query.strip().lower()}%")
    if untagged:
        where.append("NOT EXISTS (SELECT 1 FROM library_document_tags x WHERE x.scope=d.scope AND x.document_id=d.id)")
    elif tags:
        where.append("EXISTS (SELECT 1 FROM library_document_tags x WHERE x.scope=d.scope AND x.document_id=d.id AND x.tag_id IN (" + ",".join("?" for _ in tags) + "))")
        args.extend(tags)
    if assigned == "true":
        where.append("EXISTS (SELECT 1 FROM library_document_roles r WHERE r.scope=d.scope AND r.document_id=d.id AND r.role_id=?)")
        args.append(role_id)
    elif assigned == "false":
        where.append("NOT EXISTS (SELECT 1 FROM library_document_roles r WHERE r.scope=d.scope AND r.document_id=d.id AND r.role_id=?)")
        args.append(role_id)
    condition = " AND ".join(where)
    scope = _scope(host)
    with _connect(host) as db:
        total = db.execute("SELECT COUNT(*) FROM library_documents d WHERE " + condition, args).fetchone()[0]
        assigned_count = db.execute("SELECT COUNT(*) FROM library_document_roles WHERE scope=? AND role_id=? AND document_id IN (SELECT id FROM library_documents WHERE scope=? AND deleted_at IS NULL)",
                                    (scope, role_id, scope)).fetchone()[0]
        rows = db.execute("SELECT d.id,d.file_name,d.payload,d.created_at FROM library_documents d WHERE " + condition +
                          " ORDER BY d.created_at DESC,d.id DESC LIMIT ? OFFSET ?",
                          [*args, page_size, (page - 1) * page_size]).fetchall()
        items = []
        for row in rows:
            tags_rows = db.execute("SELECT t.id,t.name FROM library_document_tags x JOIN library_tags t ON t.scope=x.scope AND t.id=x.tag_id WHERE x.scope=? AND x.document_id=? ORDER BY lower(t.name),t.id",
                                   (scope, row["id"])).fetchall()
            is_assigned = db.execute("SELECT 1 FROM library_document_roles WHERE scope=? AND document_id=? AND role_id=?",
                                     (scope, row["id"], role_id)).fetchone() is not None
            items.append({"id": row["id"], "file_name": row["file_name"],
                          "created_at": row["created_at"], "tags": [dict(tag) for tag in tags_rows],
                          "assigned": is_assigned})
    return {"items": items, "total": total, "assigned_count": assigned_count,
            "page": page, "page_size": page_size}


def create_standard(
    host: Any,
    *,
    standard_id: str,
    file_name: str,
    file_path: Path,
    extension: str,
    size: int,
    sha256: str,
    pages: int | None,
    uploader: str,
    material_type: str = "reference",
    rule_sheets: list[str] | None = None,
) -> dict[str, Any]:
    """Persist a shared source record before local reading starts."""
    record = {
        "id": standard_id,
        "file_name": file_name,
        "file_path": str(file_path),
        "extension": extension,
        "size": int(size),
        "sha256": sha256,
        "pages": pages,
        "status": STATUS_UPLOADED,
        "error_message": "",
        "material_type": validate_material_type(material_type),
        "kind": MATERIAL_TYPES[material_type],
        "rule_sheets": list(dict.fromkeys(rule_sheets)) if rule_sheets else None,
        "read_status": READ_READING,
        "read_error": "",
        "pack": "",
        "rules": 0,
        "shared": True,
        "uploaded_by": uploader,
        "created_at": _now(),
        "updated_at": _now(),
    }
    with _LIBRARY_LOCK:
        _ensure_library(host)
        with _connect(host) as db:
            db.execute("INSERT OR REPLACE INTO library_documents(scope,id,file_name,file_path,extension,size,sha256,uploaded_by,created_at,updated_at,read_status,read_error,pack,payload,deleted_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                       (_scope(host), standard_id, record["file_name"], record["file_path"], record["extension"],
                        record["size"], record["sha256"], record["uploaded_by"], record["created_at"],
                        record["updated_at"], record["read_status"], record["read_error"], record["pack"],
                        json.dumps(record, ensure_ascii=False)))
    return record


def _update_read_state(host: Any, standard_id: str, expected_category: str,
                       expected_rule_sheets: list[str] | None = None,
                       **fields: Any) -> dict[str, Any] | None:
    """Do not let a previous-category reader overwrite the current reading state."""
    with _LIBRARY_LOCK:
        record = get_standard(host, standard_id)
        if (record is None or material_type(record) != expected_category
                or (record.get("rule_sheets") or None) != (expected_rule_sheets or None)):
            return record
        return update_standard(host, standard_id, **fields)


async def prepare_standard(host: Any, standard_id: str) -> dict[str, Any] | None:
    """Read one shared source file locally and track its independent read state.

    This does not compile or activate rules; legacy compile fields are retained.
    """
    record = get_standard(host, standard_id)
    if record is None:
        return None
    category = material_type(record)
    try:
        await asyncio.to_thread(_update_read_state, host, standard_id, category,
                                record.get("rule_sheets"), read_status=READ_READING, read_error="")
    except asyncio.CancelledError:
        await asyncio.shield(asyncio.to_thread(_update_read_state, host, standard_id, category,
                                               record.get("rule_sheets"),
                                               read_status=READ_FAILED, read_error="读取任务已取消"))
        raise
    source = Path(str(record.get("file_path") or ""))
    try:
        record_dir = standard_dir(host, standard_id)
        try:
            record_dir.resolve().relative_to(standards_root(host).resolve())
        except ValueError as exc:
            raise ValueError("shared record directory escapes the library root") from exc
        source = _contained_file(source, record_dir)
        scripts = skill_root() / "scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        if material_type(record) == "audit_rules":
            from selected_rules import read_rule_document
            rules = await asyncio.to_thread(read_rule_document, source,
                                            document_id=standard_id, file_name=record["file_name"],
                                            rule_sheets=record.get("rule_sheets"))
            material = {"sha256": await asyncio.to_thread(_sha256, source), "content": json.dumps(rules, ensure_ascii=False),
                        "source_position": [item["source_position"] for item in rules]}
        else:
            from audit_materials import read_material
            material = await asyncio.to_thread(read_material, source)
        expected = str(record.get("sha256") or "").strip().lower()
        if expected and material["sha256"] != expected:
            raise ValueError("source SHA-256 differs from the uploaded record")
        return await asyncio.to_thread(
            _update_read_state, host, standard_id, category, record.get("rule_sheets"),
            read_status=READ_READY,
            read_error="", read_characters=len(material["content"]),
            source_position_count=len(material["source_position"]),
            sha256=material["sha256"],
        )
    except asyncio.CancelledError:
        await asyncio.shield(asyncio.to_thread(_update_read_state, host, standard_id, category,
                                               record.get("rule_sheets"),
                                               read_status=READ_FAILED, read_error="读取任务已取消"))
        raise
    except Exception as exc:
        # Keep the detail bounded and local; never interpret extraction failure as a business result.
        return await asyncio.to_thread(_update_read_state, host, standard_id, category, record.get("rule_sheets"), read_status=READ_FAILED,
                                       read_error=f"{type(exc).__name__}: {exc}"[:500])


def update_standard(host: Any, standard_id: str, **fields: Any) -> dict[str, Any] | None:
    """Update fields on a standard record."""
    with _LIBRARY_LOCK:
        record = get_standard(host, standard_id)
        if record is None:
            return None
        if "material_type" in fields:
            fields["kind"] = MATERIAL_TYPES[validate_material_type(fields["material_type"])]
        record.update(fields)
        record["updated_at"] = _now()
        _ensure_library(host)
        with _connect(host) as db:
            db.execute("UPDATE library_documents SET payload=?,file_name=?,file_path=?,extension=?,size=?,sha256=?,uploaded_by=?,created_at=?,updated_at=?,read_status=?,read_error=?,pack=? WHERE scope=? AND id=? AND deleted_at IS NULL",
                       (json.dumps(record, ensure_ascii=False), str(record.get("file_name") or ""),
                        str(record.get("file_path") or ""), str(record.get("extension") or ""),
                        int(record.get("size") or 0), str(record.get("sha256") or ""),
                        str(record.get("uploaded_by") or ""), str(record.get("created_at") or ""),
                        str(record.get("updated_at") or ""), str(record.get("read_status") or ""),
                        str(record.get("read_error") or ""), str(record.get("pack") or ""), _scope(host), standard_id))
        return record


def delete_standard(host: Any, standard_id: str) -> bool:
    """Tombstone a standard while retaining source bytes for frozen runs and rollback."""
    with _LIBRARY_LOCK:
        record = get_standard(host, standard_id)
        if record is None:
            return False
        pack_name = str(record.get("pack") or "")
        if pack_name and not _pack_used_by_other_standard(host, standard_id, pack_name):
            deactivate_pack(host, pack_name)
        _ensure_library(host)
        with _connect(host) as db:
            cursor = db.execute("UPDATE library_documents SET deleted_at=? WHERE scope=? AND id=? AND deleted_at IS NULL",
                                (_now(), _scope(host), standard_id))
        return cursor.rowcount > 0


def _pack_used_by_other_standard(host: Any, standard_id: str, pack_name: str) -> bool:
    # Legacy records can refer to the same filename-derived pack.
    _ensure_library(host)
    with _connect(host) as db:
        rows = db.execute("SELECT payload FROM library_documents WHERE scope=? AND deleted_at IS NULL AND id!=?",
                          (_scope(host), standard_id)).fetchall()
    return any(json.loads(row[0]).get("pack") == pack_name for row in rows)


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
    """Compile one uploaded standard into an active rule pack."""
    record = get_standard(host, standard_id)
    if record is None:
        return
    await asyncio.to_thread(ensure_rules_config, host)
    source = Path(str(record.get("file_path") or ""))
    if not source.is_file():
        await asyncio.to_thread(update_standard, host, standard_id, status=STATUS_FAILED, error_message="原始标准文件已丢失")
        return
    # Build a fresh revision so failed recompiles cannot remove an active pack.
    pack_name = f"standard-{uuid.uuid4().hex}"
    pack_dir = rules_root(host) / "packs" / pack_name
    pack_path = pack_dir / "pack.json"
    await asyncio.to_thread(update_standard, host, standard_id, status=STATUS_COMPILING, error_message="")

    scripts = skill_root() / "scripts"
    compile_cmd = [
        sys.executable, str(scripts / "rules_compile.py"), str(source),
        "--pack", pack_name,
        "--out", str(pack_dir),
        "--title", str(record.get("file_name") or pack_name),
        "--version", "1.0.0",
    ]
    published = False
    try:
        code, output = await _run(compile_cmd, cwd=scripts)
        if code != 0 or not pack_path.is_file():
            await asyncio.to_thread(update_standard, host, standard_id, status=STATUS_FAILED, error_message=_first_error(output) or "未从标准文件中解析出规则")
            return

        validate_cmd = [sys.executable, str(scripts / "rules_validate.py"), str(pack_path)]
        code, output = await _run(validate_cmd, cwd=scripts)
        if code != 0:
            await asyncio.to_thread(update_standard, host, standard_id, status=STATUS_FAILED, error_message=_first_error(output) or "规则包校验未通过")
            return

        publish_task = asyncio.create_task(asyncio.to_thread(
            _publish_compiled_standard, host, standard_id, pack_name, pack_path,
        ))
        try:
            published = await asyncio.shield(publish_task)
        except asyncio.CancelledError:
            published = await publish_task
            raise
    finally:
        if not published:
            if not await asyncio.to_thread(_configured_pack_is_active, host, pack_name):
                shutil.rmtree(pack_dir, ignore_errors=True)


def _publish_compiled_standard(host: Any, standard_id: str, pack_name: str, pack_path: Path) -> bool:
    """Atomically activate a validated pack while holding the shared-library lock."""
    with _LIBRARY_LOCK:
        current = get_standard(host, standard_id)
        if current is None:
            return False
        previous = str(current.get("pack") or "")
        drop_previous = previous and not _pack_used_by_other_standard(host, standard_id, previous)
        config_path = rules_root(host) / "config.json"
        config = read_json(config_path)
        packs = [entry for entry in config.get("packs", []) if not drop_previous or Path(entry).name != previous]
        pack = read_json(pack_path)
        pack["status"] = STATUS_ACTIVE
        write_json(pack_path, pack)
        config["packs"] = [*packs, f"packs/{pack_name}"]
        write_json(config_path, config)
        update_standard(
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
    """Run a skill script and return its status code and combined output."""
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
        stdout, _ = await proc.communicate()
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


def _snapshot_rules(
    host: Any, destination: Path, selected_standard_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Copy base rules and only rule packs selected through shared standards."""
    config_path = ensure_rules_config(host)
    source_root = rules_root(host).resolve()
    config = read_json(config_path)
    builtin_configured = Path(str(config.get("builtin") or "builtin/rules.json"))
    builtin_source = builtin_configured if builtin_configured.is_absolute() else source_root / builtin_configured
    if not builtin_source.is_file():
        raise FileNotFoundError(f"enabled builtin rules are missing: {builtin_source}")
    try:
        builtin_payload = json.loads(builtin_source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"enabled builtin rules are unreadable: {builtin_source.name}") from exc
    if not isinstance(builtin_payload, dict) or not isinstance(builtin_payload.get("rules"), list):
        raise ValueError(f"enabled builtin rules have invalid structure: {builtin_source.name}")

    destination.mkdir(parents=True, exist_ok=True)
    builtin_target = destination / "builtin" / "rules.json"
    builtin_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(builtin_source, builtin_target)
    pack_targets: list[str] = []
    pack_sources: list[dict[str, str]] = []
    used_names: set[str] = set()
    selected_pack_names: set[str] | None = None
    if selected_standard_ids is not None:
        selected_pack_names = {
            str(record.get("pack") or "")
            for standard_id in selected_standard_ids
            if (record := get_standard(host, standard_id)) is not None and record.get("pack")
        }
    for entry in config.get("packs") or []:
        configured = Path(str(entry))
        source = configured if configured.is_absolute() else source_root / configured
        if selected_pack_names is not None:
            configured_name = source.parent.name if source.suffix.lower() == ".json" else source.name
            if not configured_name or configured_name not in selected_pack_names:
                continue
        if source.is_dir():
            pack_dir = source
            pack_file = pack_dir / "pack.json"
        else:
            pack_file = source
            pack_dir = pack_file.parent
        if not pack_file.is_file():
            raise FileNotFoundError(f"enabled rule pack is missing: {entry}")
        try:
            payload = json.loads(pack_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"enabled rule pack is unreadable: {entry}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("rules"), list):
            raise ValueError(f"enabled rule pack has invalid structure: {entry}")
        if payload.get("status", "active") != "active":
            # Drafts are intentionally not enabled in a private audit snapshot.
            continue
        pack_name = safe_name(str(payload.get("pack") or pack_dir.name))
        if selected_pack_names is not None and pack_name not in selected_pack_names:
            continue
        if pack_name in used_names:
            raise ValueError(f"enabled rule packs collide in private snapshot: {pack_name}")
        used_names.add(pack_name)
        target = destination / "packs" / pack_name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise FileExistsError(f"private rule snapshot already exists: {target.name}")
        shutil.copytree(pack_dir, target)
        pack_targets.append(f"packs/{pack_name}")
        pack_sources.append({"pack": pack_name, "sha256": _sha256(target / "pack.json")})

    private_config = {
        "version": int(config.get("version") or 1),
        "builtin": "builtin/rules.json",
        "packs": pack_targets,
        "allow_overrides": bool(config.get("allow_overrides", False)),
    }
    write_json(destination / "config.json", private_config)
    rules, labels = batch_audit.load_rule_set(skill_root(), rules_dir=destination)
    if len(rules) < len(builtin_payload["rules"]) or len(labels) < 1 + len(pack_targets):
        raise ValueError("private rule snapshot did not load every enabled rule source")
    return {
        "rules_dir": str(destination),
        "builtin_sha256": _sha256(builtin_target),
        "packs": pack_sources,
        "rule_ids": [rule.rule_id for rule in rules],
        "labels": labels,
    }


def validate_frozen_rule_access(context: Any, manifest: dict[str, Any]) -> None:
    """Reject old implicit rules or sources whose role grant/category was revoked."""
    from errors import ProviderError
    rules = manifest.get("rules") or {}
    sources = rules.get("sources") or []
    if rules.get("selection_mode") != "authorized_documents" or not sources:
        raise ProviderError("请重新选择已授权的审核规范后发起审核。", status_code=409, code="audit_rules_reselection_required")
    for source in sources:
        ident = str(source.get("document_id") or "")
        record = get_standard(context.host, ident)
        if (not record or material_type(record) != "audit_rules"
                or not standard_accessible(context, ident)):
            raise ProviderError("审核规范授权或资料类别已变更，请重新选择。", status_code=409, code="audit_rules_revoked")
        if (source.get("rule_sheets") or None) != (record.get("rule_sheets") or None):
            raise ProviderError("审核规范工作表选择已变更，请重新选择。", status_code=409,
                                code="audit_rules_selection_changed")


def _snapshot_selected_rules(destination: Path, documents: list[dict[str, Any]]) -> dict[str, Any]:
    """Parse frozen, selected rule sources without adding bundled rules."""
    if not documents:
        raise ValueError("Select at least one authorized audit rule document.")
    scripts = skill_root() / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from selected_rules import build_selected_rule_pack
    pack = build_selected_rule_pack(documents)
    pack_path = destination / "selected" / "pack.json"
    write_json(pack_path, pack)
    write_json(destination / "config.json", {"version": 1, "selection_mode": "authorized_documents",
               "builtin": None, "packs": ["selected/pack.json"], "allow_overrides": False})
    return {"rules_dir": str(destination), "selection_mode": "authorized_documents",
            "rule_ids": [item["id"] for item in pack["rules"]],
            "sources": [{"document_id": item["document_id"], "file_name": item["file_name"],
                         "sha256": _sha256(Path(item["path"])),
                         "rule_sheets": item.get("rule_sheets")} for item in documents],
            "labels": [pack["pack"]], "packs": [{"pack": pack["pack"], "sha256": _sha256(pack_path)}]}


def snapshot_audit_library(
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
    with _LIBRARY_LOCK:
        selected_set = None if standard_ids is None else {str(item) for item in standard_ids}
        effective_context = access_context if access_context is not None else host
        if selected_set is None:
            selected_set = set(list_standard_ids(host, context=effective_context))
        records = []
        for ident in sorted(selected_set):
            if not standard_accessible(effective_context, ident):
                raise ValueError(f"selected shared material is unavailable: {ident}")
            record = get_standard(host, ident)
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
                source_path = _contained_file(Path(str(record.get("file_path") or "")), record_root)
            except (OSError, ValueError) as exc:
                raise ValueError(f"shared material {standard_id} source is unavailable: {exc}") from exc
            recorded_hash = str(record.get("sha256") or "").strip().lower()
            source_hash = _sha256(source_path) if prepare_materials or not recorded_hash else recorded_hash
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
            _link_or_copy(source_path, target)
            copied_hash = _sha256(target) if prepare_materials or not recorded_hash else recorded_hash
            if prepare_materials and copied_hash != source_hash:
                raise ValueError(f"shared material {standard_id} changed during snapshot copy")
            reference_id = f"M{index:02d}"
            category = material_type(record)
            if category == "audit_rules":
                if recorded_hash and _sha256(target) != recorded_hash:
                    raise ValueError(f"selected audit rule document changed: {standard_id}")
                rule_documents.append({"document_id": standard_id, "file_name": original_name, "path": target,
                                       "rule_sheets": record.get("rule_sheets")})
            if not prepare_materials:
                material_paths.append(target)
                manifest_items.append({
                    "reference_id": reference_id, "standard_id": standard_id,
                    "source": "shared_standard", "filename": original_name,
                    "kind": MATERIAL_TYPES[category], "material_type": category,
                    "sha256": copied_hash, **_tag_snapshot(host, standard_id),
                })
                continue
            scripts = skill_root() / "scripts"
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            if category == "audit_rules":
                from selected_rules import read_rule_document
                parsed_rules = read_rule_document(
                    target, document_id=standard_id, file_name=original_name,
                    rule_sheets=record.get("rule_sheets"),
                )
                extracted = {
                    "sha256": copied_hash,
                    "content": json.dumps(parsed_rules, ensure_ascii=False),
                    "source_position": [item["source_position"] for item in parsed_rules],
                }
            else:
                from audit_materials import read_material
                extracted = read_material(target, destination / "extract" / id_dir_name)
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
                **_tag_snapshot(host, standard_id),
            })
        selected_attachments = list(attachment_records or [])
        for attachment in selected_attachments:
            attachment_id = str(attachment.get("id") or "")
            original_name = safe_name(str(attachment.get("file_name") or ""))
            if not attachment_id or Path(original_name).suffix.lower() not in SUPPORTED_SUFFIXES:
                raise ValueError(f"selected report attachment has invalid metadata: {attachment_id!r}")
            source_path = Path(str(attachment.get("file_path") or ""))
            if not source_path.is_file():
                raise ValueError(f"selected report attachment is unavailable: {original_name}")
            expected_hash = str(attachment.get("sha256") or "").strip().lower()
            source_hash = _sha256(source_path) if prepare_materials or not expected_hash else expected_hash
            if expected_hash and prepare_materials and expected_hash != source_hash:
                raise ValueError(f"selected report attachment changed: {original_name}")
            id_dir_name = safe_name(attachment_id)
            target_dir = materials_root / f"attachment-{id_dir_name}"
            target_dir.mkdir(parents=True, exist_ok=False)
            target = target_dir / original_name
            _link_or_copy(source_path, target)
            copied_hash = _sha256(target) if prepare_materials or not expected_hash else expected_hash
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
            extracted = read_material(target, destination / "extract" / f"attachment-{id_dir_name}")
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
        rule_snapshot = _snapshot_selected_rules(private_rules_root, rule_documents)
    snapshot = {
        "material_paths": material_paths,
        "materials": materials,
        "rules_dir": Path(rule_snapshot["rules_dir"]),
        "manifest": {"materials": manifest_items, "rules": rule_snapshot},
    }
    write_json(destination / "audit-library-snapshot.json", {
        **snapshot["manifest"],
        "material_paths": [str(path) for path in material_paths],
        "rules_dir": str(snapshot["rules_dir"]),
        "prepared": bool(prepare_materials),
    })
    return snapshot


def _link_or_copy(source: Path, destination: Path) -> None:
    """Freeze an immutable uploaded file quickly, falling back across volumes."""
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)
