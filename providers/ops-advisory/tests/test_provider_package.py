# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Provider package contract: manifest, HTTP route, chat tool registration, and handlers."""

import importlib.util
import inspect
import json
from types import SimpleNamespace

import pytest

from conftest import PROVIDER_ROOT, FakeModel, make_context, provider_cache

pytest.importorskip("app.atlasclaw.core.provider_cache", reason="Run with AtlasClaw core on PYTHONPATH")


def _load(name, rel_path):
    spec = importlib.util.spec_from_file_location(name, PROVIDER_ROOT / rel_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_manifest_and_skill_registration():
    from app.atlasclaw.api.service_provider_schemas import load_provider_schema_definition
    from app.atlasclaw.core.provider_http_runtime import load_provider_http_manifest
    from app.atlasclaw.skills.registry import SkillRegistry

    schema = load_provider_schema_definition(PROVIDER_ROOT / "provider.schema.json")
    assert schema.extension_only and schema.cache_namespaces == {
        "version-review:support": None, "version-review:cve": 86400}
    manifest = load_provider_http_manifest(
        PROVIDER_ROOT, provider_type=schema.provider_type, runtime_capabilities=schema.runtime_capabilities,
        operation_permissions=tuple(item["id"] for item in schema.operation_permissions))
    (route,) = manifest.routes
    assert (route.method, route.path, route.required_operation, route.timeout_seconds) == (
        "POST", "version-reviews", "version-review.run", 600)

    registry = SkillRegistry()
    assert registry.load_from_directory(str(PROVIDER_ROOT / "skills"), provider="ops-advisory") == 1
    meta, handler = registry._skills["ops_advisory_version_review"]
    assert meta.provider_type == "ops-advisory" and meta.result_mode == "llm"
    assert set(meta.parameters_schema["properties"]) == {"items", "check_cve", "cache_only"}
    assert "provider_context" not in inspect.signature(handler).parameters


@pytest.mark.asyncio
async def test_http_and_chat_handlers(database):
    handlers = _load("ops_advisory_handlers", "api/handlers.py")
    skill = _load("ops_advisory_skill", "skills/version-review/scripts/handler.py")

    report = {"support": "supported", "support_basis": "Vendor policy", "support_sources": ["https://example.org"],
              "eol_date": "2099-01", "eos_date": "2098-01", "retry_needed": False}
    model = FakeModel(lambda batch, cve: {str(i): report for i in range(len(batch))})
    context = make_context(provider_cache(), model)

    class _Req:
        def __init__(self, body):
            self._body = body if isinstance(body, bytes) else json.dumps(body).encode()

        async def body(self):
            return self._body

    result = await handlers.create_version_review(_Req({"items": ["Ubuntu 22.04"], "check_cve": False}), context)
    assert result["results"][0]["item"]["product"] == "Ubuntu"
    with pytest.raises(handlers.ReviewRequestError) as bad_field:
        await handlers.create_version_review(_Req({"items": ["Ubuntu 22.04"], "cve": False}), context)
    assert bad_field.value.status_code == 422
    with pytest.raises(handlers.ReviewRequestError):
        await handlers.create_version_review(_Req(b"not json"), context)

    assert (await skill.review(SimpleNamespace(), items=["Ubuntu 22.04"]))["error"]["code"] == "provider_context_unavailable"
    no_cache = make_context(cache=None, model=FakeModel(lambda batch, cve: {}))
    assert (await skill.review(SimpleNamespace(), items=["Ubuntu 22.04"], provider_context=no_cache))["error"]["code"] == "cache_unavailable"
