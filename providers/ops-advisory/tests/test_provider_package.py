# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Provider package contract: manifest, HTTP route, chat tool registration and handler."""

import inspect
import json
from types import SimpleNamespace

import pytest

from conftest import PROVIDER_ROOT, FakeModel, make_context, provider_cache

pytest.importorskip("app.atlasclaw.core.provider_cache", reason="Run with AtlasClaw core on PYTHONPATH")


def test_manifest_declares_extension_api_cache_and_operation():
    from app.atlasclaw.api.service_provider_schemas import load_provider_schema_definition
    from app.atlasclaw.core.provider_http_runtime import load_provider_http_manifest

    schema = load_provider_schema_definition(PROVIDER_ROOT / "provider.schema.json")
    assert schema.extension_only and schema.cache_namespaces == {
        "version-review:support": None, "version-review:cve": 86400}
    manifest = load_provider_http_manifest(
        PROVIDER_ROOT, provider_type=schema.provider_type, runtime_capabilities=schema.runtime_capabilities,
        operation_permissions=tuple(item["id"] for item in schema.operation_permissions))
    (route,) = manifest.routes
    assert (route.method, route.path, route.required_operation) == ("POST", "version-reviews", "version-review.run")
    assert route.timeout_seconds == 600


def test_chat_tool_is_registered_without_model_visible_provider_context():
    from app.atlasclaw.skills.registry import SkillRegistry

    registry = SkillRegistry()
    assert registry.load_from_directory(str(PROVIDER_ROOT / "skills"), provider="ops-advisory") == 1
    meta, handler = registry._skills["ops_advisory_version_review"]
    assert meta.provider_type == "ops-advisory" and meta.result_mode == "tool_only_ok"
    assert set(meta.parameters_schema["properties"]) == {"items", "check_cve", "cache_only"}
    assert "provider_context" not in inspect.signature(handler).parameters


class _Request:
    def __init__(self, body):
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode()

    async def body(self):
        return self._body


@pytest.mark.asyncio
async def test_http_handler_reviews_and_rejects_unknown_fields(database):
    import importlib.util

    spec = importlib.util.spec_from_file_location("ops_advisory_handlers", PROVIDER_ROOT / "api" / "handlers.py")
    handlers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(handlers)
    report = {"support": "supported", "support_basis": "厂商政策", "support_sources": ["https://example.org"],
              "support_end_date": "2099-01", "retry_needed": False}
    model = FakeModel(lambda batch, cve: {str(i): report for i in range(len(batch))})
    context = make_context(provider_cache(), model)
    result = await handlers.create_version_review(
        _Request({"items": ["Ubuntu 22.04"], "check_cve": False}), context)
    assert result["results"][0]["item"]["product"] == "Ubuntu"
    with pytest.raises(handlers.ReviewRequestError) as error:
        await handlers.create_version_review(_Request({"items": ["Ubuntu 22.04"], "cve": False}), context)
    assert error.value.status_code == 422
    with pytest.raises(handlers.ReviewRequestError):
        await handlers.create_version_review(_Request(b"not json"), context)


@pytest.mark.asyncio
async def test_chat_handler_returns_structured_errors():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ops_advisory_skill", PROVIDER_ROOT / "skills" / "version-review" / "scripts" / "handler.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (await module.review(SimpleNamespace(), items=["Ubuntu 22.04"]))["error"]["code"] == \
        "provider_context_unavailable"
    context = make_context(cache=None, model=FakeModel(lambda batch, cve: {}))
    assert (await module.review(SimpleNamespace(), items=["Ubuntu 22.04"], provider_context=context))[
        "error"]["code"] == "cache_unavailable"
