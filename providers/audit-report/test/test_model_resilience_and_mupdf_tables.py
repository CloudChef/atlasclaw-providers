# -*- coding: utf-8 -*-
"""Regression tests for pymupdf_layout crash bypass, transient 429 retries, and quota circuit breaker."""

from __future__ import annotations

import importlib
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest

pytest_plugins = ("core_db_test_support",)
USES_CORE_DB_TEST_SUPPORT = True

PROVIDER_ROOT = Path(__file__).resolve().parents[1]
API_DIR = PROVIDER_ROOT / "api"
SCRIPTS_DIR = PROVIDER_ROOT / "skills" / "audit-report" / "scripts"
DESENS_SCRIPTS_DIR = PROVIDER_ROOT / "skills" / "document-desensitize" / "scripts"
for _p in (str(API_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core_db_test_support import LazyCoreDB  # noqa: E402
from store import HostDocumentRepository  # noqa: E402


def _host_db(host: SimpleNamespace) -> None:
    context = SimpleNamespace(
        host=host,
        user_id="alice",
        effective_role_ids=(),
        allowed_operations=("@provider_user", "library.manage", "library.tags.manage", "library.access.manage"),
        is_admin=True,
    )
    host.user = SimpleNamespace(user_id="alice", tenant_id="default", is_admin=True)
    host.db = LazyCoreDB(context)


def test_find_page_tables_disables_pymupdf_layout_gnn_with_legacy_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(DESENS_SCRIPTS_DIR))
    desensitize_report = importlib.import_module("desensitize_report")

    seen_kwargs: list[dict[str, Any]] = []

    class ModernPage:
        def find_tables(self, **kwargs: Any) -> str:
            seen_kwargs.append(dict(kwargs))
            return "modern-tables"

    class LegacyPage:
        def find_tables(self) -> str:
            return "legacy-tables"

    assert desensitize_report._find_page_tables(ModernPage()) == "modern-tables"
    assert seen_kwargs == [{"use_layout": False}]
    assert desensitize_report._find_page_tables(LegacyPage()) == "legacy-tables"


def test_friendly_desensitization_error_translates_local_subprocess_failure() -> None:
    desensitization_service = importlib.import_module("desensitization_service")

    msg = desensitization_service._friendly_desensitization_error(
        "Local desensitization failed; no model request was made"
    )
    assert "Local desensitization failed" not in msg
    assert "本地文档脱敏处理异常" in msg


def test_handlers_stage_error_hint_extracts_nested_429_and_retry_after() -> None:
    handlers = importlib.import_module("handlers")

    vis_hint = handlers._collect_stage_error_hint(
        {
            "diagnostics": {
                "code": "visual_model_failed",
                "status": 502,
                "exception_chain": ["ModelRateLimitError", "RateLimitError", "HTTPStatusError"],
                "response_metadata": {"upstream_status": 429, "retry-after": "238612"},
            }
        },
        is_visual=True,
    )
    assert "ModelRateLimitError" in vis_hint
    assert "HTTP 429" in vis_hint
    assert "66.3 小时" in vis_hint

    proj_hint = handlers._collect_stage_error_hint(
        {
            "status": "failed",
            "error": "text_model_failed",
            "internal_error": "Provider text model operation failed: ModelRateLimitError",
        }
    )
    assert "ModelRateLimitError" in proj_hint
    assert "HTTP 429" in proj_hint


class _FakeHttpResponse:
    def __init__(self, status_code: int, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.headers = dict(headers or {})


class ModelRateLimitError(RuntimeError):
    def __init__(self, message: str = "429 Too Many Requests", retry_after: str | None = None) -> None:
        super().__init__(message)
        headers = {"retry-after": retry_after} if retry_after is not None else {}
        self.response = _FakeHttpResponse(429, headers=headers)


class ProviderHttpRuntimeError(RuntimeError):
    def __init__(
        self,
        detail: str,
        *,
        status_code: int = 502,
        code: str = "text_model_failed",
        response_metadata: dict[str, Any] | None = None,
        exception_chain: list[str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.response_metadata = dict(response_metadata or {})
        self.exception_chain = list(exception_chain or [])


def _make_single_page_pdf(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 72), "Test Report Page 1")
        doc.save(path)


@pytest.mark.asyncio
async def test_transient_429_retries_and_succeeds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    audit_service = importlib.import_module("audit_service")
    audit_preparation = importlib.import_module("audit_preparation")
    run_document_audit = importlib.import_module("run_document_audit")

    monkeypatch.setenv("AUDIT_MODEL_MAX_RETRIES", "2")
    monkeypatch.setenv("AUDIT_MODEL_RETRY_BASE_SECONDS", "0.05")

    host = SimpleNamespace(data_dir=tmp_path, shared_data_dir=tmp_path / "shared")
    _host_db(host)
    source = tmp_path / "source.pdf"
    _make_single_page_pdf(source)
    store = HostDocumentRepository(host)
    doc = await store.create({
        "id": "doc-transient-429",
        "user_id": "alice",
        "file_name": "source.pdf",
        "file_path": str(source),
        "extension": ".pdf",
        "size": source.stat().st_size,
        "sha256": "",
    })
    prepared_pdf = tmp_path / "documents" / doc["id"] / "prepared.pdf"
    _make_single_page_pdf(prepared_pdf)

    monkeypatch.setattr(audit_preparation, "prepare_report", lambda *_a, **_kw: {"pdf": str(prepared_pdf)})
    monkeypatch.setattr(audit_preparation, "prepare_visual_pdf", lambda *_a, **_kw: {"pdf": str(source)})

    async def fake_snapshot(_host: Any, _out: Path, **_kw: Any) -> dict[str, Any]:
        return {"material_paths": [], "rules_dir": SCRIPTS_DIR.parent / "rules"}

    monkeypatch.setattr(audit_service.standards_service, "snapshot_audit_library", fake_snapshot)

    calls = 0

    async def flaky_run_text(**_kwargs: Any) -> str:
        nonlocal calls
        calls += 1
        if calls <= 2:
            cause = ModelRateLimitError("short burst 429", retry_after="0.05")
            err = ProviderHttpRuntimeError(
                "Provider text model operation failed: ModelRateLimitError",
                status_code=502,
                code="text_model_failed",
            )
            err.__cause__ = cause
            raise err
        return "ok after retry"

    async def fake_audit_prepared(_pdf: Path, _mats: Any, attempt_dir: Path, submit: Any, **_kw: Any) -> dict[str, Any]:
        ans = await submit("check prompt")
        assert ans == "ok after retry"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        from docx import Document

        out_docx = attempt_dir / "audit-report.docx"
        word = Document()
        word.add_paragraph("ok")
        word.save(out_docx)
        (attempt_dir / "audit.md").write_text("# 审核报告\n**总评：通过**\n", encoding="utf-8")
        return {
            "report_file": str(out_docx),
            "report_docx": str(out_docx),
            "report_format": "docx",
            "report_generated_at": "2026-12-18T06:00:00+00:00",
        }

    monkeypatch.setattr(run_document_audit, "audit_prepared", fake_audit_prepared)
    monkeypatch.setattr(
        audit_service,
        "_llm_report_metadata",
        lambda *_a, **_kw: (
            {"verdict": "通过", "completion_status": "complete", "warnings": [], "completeness": {}},
            {"findings_total": 0, "findings_review": 0, "grade_summary": {"A": 0, "B": 0, "C": 0}},
        ),
    )

    context = SimpleNamespace(host=host, run_text=flaky_run_text, run_visual=lambda **_kw: "ok")
    await audit_service._run_document_audit(context, store, doc, tmp_path / "runs" / "attempt-1")

    assert calls == 3
    updated = await store.get(doc["id"], "alice")
    assert updated["status"] == "completed"


@pytest.mark.asyncio
async def test_long_quota_429_skips_retries_and_marks_document_failed_with_model_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    audit_service = importlib.import_module("audit_service")
    audit_preparation = importlib.import_module("audit_preparation")
    run_document_audit = importlib.import_module("run_document_audit")

    monkeypatch.setenv("AUDIT_MODEL_MAX_RETRIES", "3")
    monkeypatch.setenv("AUDIT_MODEL_RETRY_BASE_SECONDS", "0.05")

    host = SimpleNamespace(data_dir=tmp_path, shared_data_dir=tmp_path / "shared")
    _host_db(host)
    source = tmp_path / "source.pdf"
    _make_single_page_pdf(source)
    store = HostDocumentRepository(host)
    doc = await store.create({
        "id": "doc-quota-exhausted",
        "user_id": "alice",
        "file_name": "source.pdf",
        "file_path": str(source),
        "extension": ".pdf",
        "size": source.stat().st_size,
        "sha256": "",
    })
    prepared_pdf = tmp_path / "documents" / doc["id"] / "prepared.pdf"
    _make_single_page_pdf(prepared_pdf)

    monkeypatch.setattr(audit_preparation, "prepare_report", lambda *_a, **_kw: {"pdf": str(prepared_pdf)})
    monkeypatch.setattr(audit_preparation, "prepare_visual_pdf", lambda *_a, **_kw: {"pdf": str(source)})

    async def fake_snapshot(_host: Any, _out: Path, **_kw: Any) -> dict[str, Any]:
        return {"material_paths": [], "rules_dir": SCRIPTS_DIR.parent / "rules"}

    monkeypatch.setattr(audit_service.standards_service, "snapshot_audit_library", fake_snapshot)

    upstream_text_calls = 0

    async def quota_exhausted_text(**_kwargs: Any) -> str:
        nonlocal upstream_text_calls
        upstream_text_calls += 1
        cause = ModelRateLimitError("subscription weekly limit reached", retry_after="238612")
        err = ProviderHttpRuntimeError(
            "Provider text model operation failed: ModelRateLimitError",
            status_code=502,
            code="text_model_failed",
        )
        err.__cause__ = cause
        raise err

    async def fake_soft_audit_prepared(_pdf: Path, _mats: Any, attempt_dir: Path, submit: Any, **_kw: Any) -> dict[str, Any]:
        for _ in range(3):
            try:
                await submit("stage prompt")
            except Exception:
                pass
        attempt_dir.mkdir(parents=True, exist_ok=True)
        from docx import Document

        out_docx = attempt_dir / "audit-report.docx"
        word = Document()
        word.add_paragraph("pending shell")
        word.save(out_docx)
        (attempt_dir / "audit.md").write_text("# 审核报告\n**总评：待复核**\n", encoding="utf-8")
        return {
            "report_file": str(out_docx),
            "report_docx": str(out_docx),
            "report_format": "docx",
            "report_generated_at": "2026-12-18T06:00:00+00:00",
        }

    monkeypatch.setattr(run_document_audit, "audit_prepared", fake_soft_audit_prepared)
    context = SimpleNamespace(host=host, run_text=quota_exhausted_text, run_visual=lambda **_kw: "ok")
    await audit_service._run_document_audit(context, store, doc, tmp_path / "runs" / "attempt-quota")

    updated = await store.get(doc["id"], "alice")

    assert upstream_text_calls == 1
    assert updated["status"] == "failed"
    assert updated["error_code"] == "model_quota"
    assert "429" in updated["error_message"]
    assert "66.3 小时" in updated["error_message"]
