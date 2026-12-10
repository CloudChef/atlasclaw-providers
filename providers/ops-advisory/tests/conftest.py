# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Shared fixtures: provider source on sys.path and an Alembic-migrated AtlasClaw database."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio

PROVIDER_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROVIDER_ROOT / "src"))


def provider_cache():
    """Return Core's ProviderCache for this provider's declared namespaces."""
    from app.atlasclaw.api.service_provider_schemas import load_provider_schema_definition
    from app.atlasclaw.core.provider_cache import build_provider_cache

    return build_provider_cache(load_provider_schema_definition(PROVIDER_ROOT / "provider.schema.json"))


@pytest_asyncio.fixture
async def database(tmp_path):
    """Create an isolated AtlasClaw database with Core's ORM schema.

    Core's own tests cover migration 016. Running Alembic here would resolve
    the database from the developer's ``atlasclaw.json``, so it is avoided.
    """
    pytest.importorskip("app.atlasclaw.core.provider_cache", reason="Run with AtlasClaw core on PYTHONPATH")
    from app.atlasclaw.db.database import DatabaseConfig, init_database

    manager = await init_database(DatabaseConfig(db_type="sqlite", sqlite_path=str(tmp_path / "atlasclaw.db")))
    await manager.create_tables()
    yield tmp_path / "atlasclaw.db"
    await manager.close()


class FakeModel:
    """Grounded model double: records each batch and answers from a callback."""

    def __init__(self, answer):
        self.answer = answer
        self.batches: list[list[dict]] = []
        self.require_web_search_calls: list[bool] = []

    async def run_grounded_text(
        self, *, prompt, system_prompt, timeout_seconds=None, request_limit=1, skill_id="", require_web_search=True,
    ):
        request = json.loads(prompt)
        assert request_limit == 1 and system_prompt
        self.require_web_search_calls.append(require_web_search)
        batch = [value["item"] for value in request["items"].values()]
        self.batches.append(batch)
        cve = "security" in request["report_schema"]["properties"]
        output = self.answer(batch, cve)
        return SimpleNamespace(output=output if isinstance(output, str) else json.dumps(output), grounded=True)


def make_context(cache, model, operations=("version-review.run",)):
    """Provider runtime context double exposing the Host API 1.1 surface used by the provider."""

    def require_operation(operation):
        if operation not in operations:
            raise PermissionError(operation)

    host = SimpleNamespace(cache=cache, require_operation=require_operation)
    return SimpleNamespace(host=host, run_grounded_text=model.run_grounded_text)
