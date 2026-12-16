# -*- coding: utf-8 -*-
"""Shared pytest fixture for provider handlers backed by the Core async database."""
from __future__ import annotations

import sys
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from types import SimpleNamespace

import pytest_asyncio

CORE_ROOT = Path(os.environ["ATLASCLAW_CORE_ROOT"]) if os.environ.get("ATLASCLAW_CORE_ROOT") else None
if CORE_ROOT is None:
    candidates = [Path(__file__).resolve().parents[5] / "atlasclaw"]
    candidates.extend(parent / "atlasclaw" for parent in Path(__file__).resolve().parents)
    CORE_ROOT = next((candidate for candidate in candidates if (candidate / "app/atlasclaw/db/database.py").is_file()), None)
if CORE_ROOT is None:
    raise RuntimeError("Core source is required; set ATLASCLAW_CORE_ROOT for provider storage tests")
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

PROVIDER_ROOT = Path(__file__).resolve().parents[1]

from app.atlasclaw.db.database import DatabaseConfig, DatabaseManager
from app.atlasclaw.core.provider_storage import ProviderDatabase, load_provider_schema

_MANAGER: DatabaseManager | None = None
_SCHEMA: Any = None
_ALIASES = {"audit-report-shared-library": "test-shared-library"}


@pytest_asyncio.fixture(autouse=True)
async def core_provider_database(request: Any, tmp_path: Path):
    global _MANAGER, _SCHEMA
    if not getattr(request.module, "USES_CORE_DB_TEST_SUPPORT", False):
        yield None
        return
    manager = DatabaseManager()
    await manager.initialize(DatabaseConfig(db_type="sqlite", sqlite_path=str(tmp_path / "core.db")))
    schema = load_provider_schema(PROVIDER_ROOT)
    bootstrap = ProviderDatabase(
        manager, schema, "audit-report", "default", "bootstrap", "tenant-a",
        allowed_operations=("library.manage", "library.tags.manage", "library.access.manage", "@provider_user"),
        is_admin=True, namespace_aliases=_ALIASES,
    )
    await bootstrap.initialize()
    _MANAGER, _SCHEMA = manager, schema
    try:
        yield manager, schema
    finally:
        _MANAGER = _SCHEMA = None
        await manager.close()


class LazyCoreDB:
    """Create a real scoped Core DB facade lazily for a synchronous test context builder."""

    def __init__(self, context: Any) -> None:
        self.context = context
        self._db: ProviderDatabase | None = None

    async def _get(self) -> ProviderDatabase:
        if self._db is None:
            if _MANAGER is None or _SCHEMA is None:
                raise RuntimeError("core_provider_database fixture is required")
            context = self.context
            host_user = context.host.user
            self._db = ProviderDatabase(
                _MANAGER, _SCHEMA, "audit-report", str(getattr(context, "provider_instance", "default")),
                str(getattr(host_user, "storage_user_id", None) or context.user_id),
                str(getattr(host_user, "tenant_id", "default")),
                tuple(getattr(context, "effective_role_ids", ())),
                tuple(getattr(context, "allowed_operations", ())),
                is_admin=bool(getattr(context, "is_admin", False)),
                namespace_aliases=_ALIASES,
            )
            # Tests configure no legacy source stores; register each requested
            # fixture instance as an explicit empty instance in Core's state ledger.
            _MANAGER._provider_storage_explicit_init = True
            try:
                await self._db.initialize(register_empty_instance=True)
            finally:
                _MANAGER._provider_storage_explicit_init = False
        return self._db

    async def query(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).query(*args, **kwargs)

    async def get(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).get(*args, **kwargs)

    async def count(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).count(*args, **kwargs)

    async def create(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).create(*args, **kwargs)

    async def create_if_absent(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).create_if_absent(*args, **kwargs)

    async def update(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).update(*args, **kwargs)

    async def delete(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).delete(*args, **kwargs)

    async def management_query(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).management_query(*args, **kwargs)

    async def management_get(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).management_get(*args, **kwargs)

    async def management_delete(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).management_delete(*args, **kwargs)

    async def compare_and_update(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).compare_and_update(*args, **kwargs)

    async def has_shared_role_access(self, *args: Any, **kwargs: Any) -> Any:
        return await (await self._get()).has_shared_role_access(*args, **kwargs)

    @asynccontextmanager
    async def transaction(self):
        async with (await self._get()).transaction() as tx:
            yield tx


class TestDocumentStore:
    """Legacy test constructor backed by the real Core provider database fixture."""

    def __init__(self, data_dir: Path, user_id: str = "alice", provider_instance: str = "default") -> None:
        from store import HostDocumentRepository

        self.host = SimpleNamespace(data_dir=data_dir, user=SimpleNamespace(
            user_id=user_id, tenant_id="tenant-a", is_admin=True))
        self.context = SimpleNamespace(host=self.host, user_id=user_id, effective_role_ids=(),
            allowed_operations=("@provider_user", "library.manage", "library.tags.manage", "library.access.manage"),
            is_admin=True, provider_instance=provider_instance)
        self.host.db = LazyCoreDB(self.context)
        self._repository = HostDocumentRepository(self.host)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._repository, name)

    @property
    def task_scope(self) -> str:
        return self._repository.task_scope

    async def create(self, *args: Any, **kwargs: Any) -> Any:
        return await self._repository.create(*args, **kwargs)

    async def get(self, *args: Any, **kwargs: Any) -> Any:
        return await self._repository.get(*args, **kwargs)

    async def update(self, *args: Any, **kwargs: Any) -> Any:
        return await self._repository.update(*args, **kwargs)

    async def set_material_selection(self, *args: Any, **kwargs: Any) -> Any:
        return await self._repository.set_material_selection(*args, **kwargs)

    async def list(self, *args: Any, **kwargs: Any) -> Any:
        return await self._repository.list(*args, **kwargs)

    @asynccontextmanager
    async def transaction(self):
        async with (await self._get()).transaction() as tx:
            yield tx
