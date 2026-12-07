from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
pytest_plugins = ("core_db_test_support",)
USES_CORE_DB_TEST_SUPPORT = True
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))

import audit_delivery  # noqa: E402
import audit_service  # noqa: E402
import handlers  # noqa: E402
import audit_workflow  # noqa: E402
import run_document_audit  # noqa: E402
from errors import ProviderError  # noqa: E402
from core_db_test_support import LazyCoreDB  # noqa: E402
from store import HostDocumentRepository  # noqa: E402


def _write_minimal_docx(path: Path, text: str = "Editable audit report") -> None:
    """Write a minimal valid editable Word document for delivery tests."""
    document = Document()
    document.add_paragraph(text)
    document.save(path)


def _context(reports: Path, user_id: str = "alice") -> SimpleNamespace:
    host = SimpleNamespace(
        data_dir=reports / "legacy" / user_id,
        config={"reports_dir": str(reports)},
        user=SimpleNamespace(user_id=user_id, tenant_id="tenant-a"),
    )
    context = SimpleNamespace(
        host=host, user_id=user_id, provider_type="audit-report", provider_instance="default",
        path_params={"document_id": "doc-1"},
        effective_role_ids=(), allowed_operations=("@provider_user", "library.manage"),
        run_text=lambda **_kwargs: (_ for _ in ()).throw(AssertionError("regeneration called text model")),
        run_visual=lambda **_kwargs: (_ for _ in ()).throw(AssertionError("regeneration called visual model")),
    )
    host.db = LazyCoreDB(context)
    return context


def test_saved_summary_source_uses_manifest_selection_and_keeps_legacy_fallback(tmp_path: Path) -> None:
    output_dir = tmp_path / "run"
    output_dir.mkdir()
    first = output_dir / "audit-main-raw.md"
    retry = output_dir / "audit-main-retry-02-raw.md"
    first.write_text("first invalid summary", encoding="utf-8")
    retry.write_text("completed retry summary", encoding="utf-8")
    (output_dir / "workflow.json").write_text(json.dumps({
        "summary": {"completed_response_file": retry.name},
    }), encoding="utf-8")

    assert run_document_audit._saved_summary_source_markdown(output_dir) == "completed retry summary"

    (output_dir / "workflow.json").unlink()
    assert run_document_audit._saved_summary_source_markdown(output_dir) == "first invalid summary"


def test_saved_summary_source_does_not_fallback_from_missing_or_unsafe_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "run"
    output_dir.mkdir()
    (output_dir / "audit-main-raw.md").write_text("stale first response", encoding="utf-8")
    workflow = output_dir / "workflow.json"
    workflow.write_text(json.dumps({
        "summary": {"completed_response_file": "audit-main-retry-02-raw.md"},
    }), encoding="utf-8")
    assert run_document_audit._saved_summary_source_markdown(output_dir) is None

    workflow.write_text(json.dumps({
        "summary": {"completed_response_file": "../outside.md"},
    }), encoding="utf-8")
    assert run_document_audit._saved_summary_source_markdown(output_dir) is None

    workflow.write_text("{invalid json", encoding="utf-8")
    assert run_document_audit._saved_summary_source_markdown(output_dir) is None
    workflow.write_text(json.dumps(["not", "an", "object"]), encoding="utf-8")
    assert run_document_audit._saved_summary_source_markdown(output_dir) is None

    symlink_target = output_dir / "linked-summary.md"
    symlink_target.write_text("linked response", encoding="utf-8")
    original_is_symlink = Path.is_symlink

    def is_symlink(path: Path) -> bool:
        return path.name == "linked-summary.md" or original_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)
    workflow.write_text(json.dumps({
        "summary": {"completed_response_file": symlink_target.name},
    }), encoding="utf-8")
    assert run_document_audit._saved_summary_source_markdown(output_dir) is None
@pytest.mark.asyncio
async def test_regenerate_report_uses_saved_outputs_and_preserves_old_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = tmp_path / "reports"
    context = _context(reports)
    user_root = reports / "tenant-a" / "alice"
    doc_root = user_root / "documents" / "doc-1"
    old_attempt = doc_root / "runs" / "original-attempt"
    old_attempt.mkdir(parents=True)
    source_pdf = user_root / "documents" / "doc-1" / "prepared.pdf"
    source_pdf.write_bytes(b"%PDF-prepared")
    old_pdf = old_attempt / "audit-report.pdf"
    old_pdf.write_bytes(b"%PDF-old")
    (old_attempt / "workflow.json").write_text('{"saved":true}', encoding="utf-8")
    (old_attempt / "completion.json").write_text(json.dumps({
        "completion_status": "needs_review",
        "warnings": ["required_visual_stage_failed", "reference_material_unavailable:ledger.xlsx"],
    }), encoding="utf-8")
    (old_attempt / "visual" / "001-raw.md").parent.mkdir(parents=True)
    (old_attempt / "visual" / "001-raw.md").write_text("saved visual observation", encoding="utf-8")
    report = (
        "# 审核报告\n\n## 1. 审核对象\n\n"
        "| 项目 | 内容 |\n| --- | --- |\n"
        "| 文件名 | `model-name.pdf` |\n| 文件大小 | 未提供 |\n| SHA-256 | 未提供 |\n\n"
        "**总评：通过**\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R20 | 设备信息 | 外来设备信息一致性 | B | 待复核 | 模型覆盖行缺失、重复或格式不完整 |\n"
    )
    (old_attempt / "audit-raw.md").write_text(report, encoding="utf-8")
    summary = report.replace(
        "| R20 | 设备信息 | 外来设备信息一致性 | B | 待复核 | 模型覆盖行缺失、重复或格式不完整 |",
        "| R20 | 设备信息 | 外来设备信息一致性 | B | 通过/待复核 | S41 是否外来无法确认 |",
    )
    (old_attempt / "audit-main-raw.md").write_text(summary, encoding="utf-8")

    store = HostDocumentRepository(context.host)
    await store.create({
        "id": "doc-1", "user_id": "alice", "tenant_id": "tenant-a",
        "file_name": "known-source-name.pdf", "file_path": str(source_pdf),
        "extension": ".pdf", "size": 123456, "sha256": "a" * 64,
        "status": "completed", "report_path": str(old_pdf), "report_name": old_pdf.name,
        "desensitized_path": str(source_pdf),
    })

    monkeypatch.setitem(sys.modules, "_rules", SimpleNamespace(
        load_rules=lambda _root=None: SimpleNamespace(
            ids=["R20"], rules={"R20": {"module": "设备信息", "name": "外来设备信息一致性", "severity": "B"}},
        ),
    ))

    generated_at = "2026-12-01T08:30:00+00:00"

    def local_delivery(markdown_path: Path, _source: Path, output_docx: Path, **_kwargs) -> dict:
        assert "known-source-name.pdf" in markdown_path.read_text(encoding="utf-8")
        from docx import Document

        document = Document()
        document.add_paragraph("Regenerated editable Word report")
        document.save(output_docx)
        output_docx.with_suffix(".html").write_text("<html>report</html>", encoding="utf-8")
        path = str(output_docx.resolve())
        return {"report_file": path, "report_docx": path, "report_format": "docx",
                "report_generated_at": generated_at, "report_pdf": None,
                "errors": [], "evidence_errors": [], "findings": []}

    monkeypatch.setattr(audit_delivery, "deliver_report", local_delivery)
    request = SimpleNamespace()
    result = await handlers.regenerate_report(request, context)
    key = (store.task_scope, "doc-1")
    active = audit_service._TASKS.get(key)
    if active is not None:
        await asyncio.wait_for(active[1], timeout=5)

    updated = await store.get("doc-1", "alice")
    new_report = Path(updated["report_path"])
    assert result["id"] == "doc-1"
    assert updated["status"] == "completed"
    assert updated["report_format"] == "docx"
    delivery_metadata = json.loads((new_report.parent / "delivery.json").read_text(encoding="utf-8"))
    assert updated["report_generated_at"] == delivery_metadata["report_generated_at"]
    assert new_report.suffix == ".docx"
    assert new_report != old_pdf and new_report.is_file()
    assert old_pdf.is_file() and (old_attempt / "workflow.json").is_file()
    assert (new_report.parent / "visual" / "001-raw.md").read_text(encoding="utf-8") == "saved visual observation"

    regenerated = (new_report.parent / "audit.md").read_text(encoding="utf-8")
    assert "| R20 | 设备信息 | 外来设备信息一致性 | B | 待复核 | 模型原始覆盖记录" in regenerated
    assert "known-source-name.pdf" in regenerated
    assert "123,456 bytes" in regenerated
    assert f"`{'a' * 64}`" in regenerated
    assert "通过/待复核" in regenerated
    assert "S41 是否外来无法确认" in regenerated
    completion = json.loads((new_report.parent / "completion.json").read_text(encoding="utf-8"))
    assert completion["completion_status"] == "needs_review"
    assert "coverage_row_missing:R20" in completion["warnings"]
    assert "required_visual_stage_failed" in completion["warnings"]
    assert "reference_material_unavailable:ledger.xlsx" in completion["warnings"]
    verification = json.loads((new_report.parent / "verification.json").read_text(encoding="utf-8"))
    assert verification["completion_status"] == "needs_review"
    assert next(item for item in verification["results"] if item["rule"] == "R20")["verdict"] == "REVIEW"


@pytest.mark.asyncio
async def test_regenerate_report_requires_owner_and_rejects_competing_job(tmp_path: Path) -> None:
    reports = tmp_path / "reports"
    alice_context = _context(reports)
    alice_root = reports / "tenant-a" / "alice"
    store = HostDocumentRepository(alice_context.host)
    original = alice_root / "documents" / "doc-1" / "runs" / "attempt" / "audit-report.pdf"
    original.parent.mkdir(parents=True)
    original.write_bytes(b"%PDF")
    raw = (
        "# 审核报告\n**总评：通过**\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n| R20 | 设备信息 | R20 | B | 待复核 | 待复核 |\n"
    )
    (original.parent / "audit-raw.md").write_text(raw, encoding="utf-8")
    (original.parent / "audit-main-raw.md").write_text(raw, encoding="utf-8")
    prepared = alice_root / "documents" / "doc-1" / "prepared.pdf"
    prepared.parent.mkdir(parents=True, exist_ok=True)
    prepared.write_bytes(b"%PDF")
    await store.create({
        "id": "doc-1", "user_id": "alice", "file_name": "source.pdf", "file_path": str(prepared),
        "extension": ".pdf", "size": 4, "sha256": "hash", "status": "completed",
        "report_path": str(original), "desensitized_path": str(prepared),
    })

    bob_context = _context(reports, "bob")
    with pytest.raises(ProviderError) as not_owner:
        await handlers.regenerate_report(SimpleNamespace(), bob_context)
    assert not_owner.value.status_code == 404

    key = (store.task_scope, "doc-1")
    sentinel = asyncio.create_task(asyncio.sleep(5))
    audit_service._TASKS[key] = ("doc-1", sentinel)
    try:
        with pytest.raises(ProviderError) as conflict:
            await handlers.regenerate_report(SimpleNamespace(), alice_context)
        assert conflict.value.status_code == 409
        assert conflict.value.code == "audit_already_running"
    finally:
        audit_service._TASKS.pop(key, None)
        sentinel.cancel()
        with pytest.raises(asyncio.CancelledError):
            await sentinel


def test_report_regeneration_route_is_owner_scoped_and_uses_audit_capability() -> None:
    routes = json.loads((ROOT / "runtime-api.json").read_text(encoding="utf-8"))["routes"]
    route = next(item for item in routes if item["id"] == "documents.report_regenerate")
    assert route["method"] == "POST"
    assert route["path"] == "documents/{document_id}/report/regenerate"
    assert route["handler"] == "regenerate_report"
    assert route["capability"] == "audit" and route["access"] == "user"


def _publication_report() -> str:
    return """# 审核报告

**总评：不通过**

**一句话结论**：存在一项待复核问题。

## 2. 问题清单

| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 问题摘要 | 理由/依据 |
| --- | --- | --- | --- | --- | --- | --- |
| F-R01-0001 | R01 | 成立 | A | 第 1 页 | 页码字段不一致 | 规则条件已满足 |

### F-R01-0001 [A] 页码字段不一致（R01）
- **规则号**：`R01`
- **页码**：第 1 页
- **问题摘要**：页码字段不一致

## 4. 检查覆盖表

| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |
| --- | --- | --- | --- | --- | --- |
| R01 | 文件 | 页码唯一性 | A | 不通过 | 第 1 页 |

**最终处置**：有效问题共 1 项，均成立。总评“不通过”。
"""


def _one_rule_set() -> SimpleNamespace:
    return SimpleNamespace(
        ids=["R01"],
        rules={"R01": {"module": "文件", "name": "页码唯一性", "severity": "A"}},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("delivery_mode", [
    "raises", "invalid", "missing_path", "missing_file",
    "empty_file", "valid_pdf_missing_path", "valid_pdf_missing_file",
])
async def test_saved_report_fallback_gates_canonical_markdown_and_renders_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delivery_mode: str,
) -> None:
    raw = _publication_report() + (
        '\n\n```summary_provenance\n{"schema_version":1,"rules":[],"findings":[]}\n```\n'
    )
    output_dir = tmp_path / delivery_mode
    output_dir.mkdir()
    raw_path = output_dir / "audit-raw.md"
    raw_path.write_text(raw, encoding="utf-8")
    stale_enriched = output_dir / "stale-enriched.md"
    stale_enriched.write_text(raw.replace("F-R01-0001", "F-R01-9999"), encoding="utf-8")
    fallback_sources: list[Path] = []
    monkeypatch.setattr(run_document_audit, "normalize_publishable_report", lambda markdown, *_args, **_kwargs: markdown)

    original_fallback = run_document_audit._render_report_docx_fallback

    def render_fallback(markdown_path: Path, output_docx: Path) -> None:
        fallback_sources.append(markdown_path)
        source = markdown_path.read_text(encoding="utf-8")
        assert "| R01 | 文件 | 页码唯一性 | A | 待复核 |" in source
        original_fallback(markdown_path, output_docx)

    monkeypatch.setattr(run_document_audit, "_render_report_docx_fallback", render_fallback)

    def local_delivery(_markdown_path: Path, _source: Path, output_docx: Path, **_kwargs):
        if delivery_mode == "raises":
            raise RuntimeError("delivery failed")
        if delivery_mode == "invalid":
            return "invalid delivery result"
        result = {
            "report_file": None, "report_docx": None, "report_format": "docx",
            "report_generated_at": "2026-12-01T08:30:00+00:00", "report_pdf": None,
            "errors": [], "evidence_errors": [], "findings": [],
            "enriched_markdown": str(stale_enriched),
        }
        if delivery_mode.startswith("valid_pdf"):
            _write_minimal_docx(output_docx, "Ungated delivery")
            result.update({"report_file": str(output_docx.resolve()), "report_docx": str(output_docx.resolve())})
        if delivery_mode in {"missing_file", "valid_pdf_missing_file"}:
            result["published_markdown"] = str(output_dir / "missing-published.md")
        if delivery_mode == "empty_file":
            empty_published = output_dir / "empty-published.md"
            empty_published.write_text("", encoding="utf-8")
            result["published_markdown"] = str(empty_published)
        return result

    monkeypatch.setattr(audit_delivery, "deliver_report", local_delivery)
    result = await run_document_audit.render_saved_report(
        raw, output_dir, tmp_path / "source.pdf", ["R01"], ruleset=_one_rule_set(),
    )

    published = (output_dir / "audit.md").read_text(encoding="utf-8")
    assert raw_path.read_text(encoding="utf-8") == raw
    assert "summary_provenance" not in published
    assert "| F-R01-0001 | R01 | 待复核 | — |" in published
    assert "| R01 | 文件 | 页码唯一性 | A | 待复核 |" in published
    assert "**总评：待复核**" in published
    assert "F-R01-9999" not in published
    assert fallback_sources == [output_dir / "audit.md"]
    assert result["report_format"] == "docx"
    assert result["report_pdf"] is None
    assert Path(result["report_file"]).is_file()
    report_doc = Document(result["report_file"])
    assert any("审核报告" in paragraph.text for paragraph in report_doc.paragraphs)
    assert result["completion_status"] == "needs_review"


def test_incomplete_shell_strips_summary_contract_from_saved_partial_without_rewriting_raw(
    tmp_path: Path,
) -> None:
    partial = tmp_path / "projects" / "001-raw.md"
    partial.parent.mkdir(parents=True)
    raw = (
        "## Project review\nKnown partial result.\n\n"
        "```summary_provenance\n{\"schema_version\":1,\"rules\":[],\"findings\":[]}\n```\n"
    )
    raw_bytes = raw.encode("utf-8")
    partial.write_bytes(raw_bytes)

    shell = run_document_audit._incomplete_report_shell(tmp_path, "RuntimeError", ["R01"])

    assert "summary_provenance" not in shell
    assert "Known partial result." in shell
    assert partial.read_bytes() == raw_bytes


@pytest.mark.asyncio
async def test_audit_prepared_syncs_existing_published_markdown_without_gating_raw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ruleset = _one_rule_set()
    raw = _publication_report()
    published = raw.replace("页码字段不一致", "交付门槛已同步的问题说明")
    output_dir = tmp_path / "normal"
    source_pdf = tmp_path / "source.pdf"
    source_pdf.write_bytes(b"%PDF-source")
    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("## Page 1\nsource", 1))
    selected_summary = raw.replace("页码字段不一致", "completed retry summary source")
    preserved_sources = []

    def normalize(markdown, *_args, **kwargs):
        preserved_sources.append(kwargs.get("preserved_source_markdown"))
        return markdown

    monkeypatch.setattr(run_document_audit, "normalize_publishable_report", normalize)
    monkeypatch.setattr(run_document_audit, "_gate_after_delivery_failure", lambda *_args: pytest.fail("gated markdown should be reused"))
    monkeypatch.setitem(sys.modules, "_rules", SimpleNamespace(load_rules=lambda *_args: ruleset))

    async def execute_audit(*_args, **_kwargs):
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "audit-main-raw.md").write_text("invalid first summary", encoding="utf-8")
        (output_dir / "audit-main-retry-02-raw.md").write_text(selected_summary, encoding="utf-8")
        (output_dir / "workflow.json").write_text(json.dumps({
            "summary": {"completed_response_file": "audit-main-retry-02-raw.md"},
        }), encoding="utf-8")
        return raw

    monkeypatch.setattr(audit_workflow, "execute_audit", execute_audit)
    published_path = output_dir / "published.md"

    def local_delivery(_markdown_path: Path, _source: Path, output_docx: Path, **_kwargs):
        _write_minimal_docx(output_docx, "Published editable report")
        output_docx.with_suffix(".html").write_text("<html />", encoding="utf-8")
        published_path.write_text(published, encoding="utf-8")
        docx_path = str(output_docx.resolve())
        return {
            "report_file": docx_path, "report_docx": docx_path, "report_format": "docx",
            "report_generated_at": "2026-12-01T08:30:00+00:00", "report_pdf": None,
            "errors": [], "evidence_errors": [], "findings": [],
            "published_markdown": str(published_path),
        }

    monkeypatch.setattr(audit_delivery, "deliver_report", local_delivery)
    result = await run_document_audit.audit_prepared(
        source_pdf, [], output_dir, lambda _prompt: None, rules_dir=None,
        require_visual=False,
    )

    assert (output_dir / "audit.md").read_text(encoding="utf-8") == published
    assert "交付门槛已同步的问题说明" in (output_dir / "audit.md").read_text(encoding="utf-8")
    assert (output_dir / "audit-raw.md").read_text(encoding="utf-8") == raw
    assert preserved_sources == [selected_summary]
    assert result["published_markdown_path"] == str((output_dir / "audit.md").resolve())


@pytest.mark.asyncio
async def test_saved_report_syncs_existing_published_markdown_without_regating_raw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _publication_report()
    published = raw.replace("页码字段不一致", "保存报告的最终处置")
    selected_summary = raw.replace("页码字段不一致", "completed retry summary source")
    output_dir = tmp_path / "saved-success"
    output_dir.mkdir()
    raw_path = output_dir / "audit-raw.md"
    raw_path.write_text(raw, encoding="utf-8")
    (output_dir / "audit-main-raw.md").write_text("invalid first summary", encoding="utf-8")
    (output_dir / "audit-main-retry-02-raw.md").write_text(selected_summary, encoding="utf-8")
    (output_dir / "workflow.json").write_text(json.dumps({
        "summary": {"completed_response_file": "audit-main-retry-02-raw.md"},
    }), encoding="utf-8")
    published_path = output_dir / "published.md"
    published_path.write_text(published, encoding="utf-8")
    preserved_sources = []

    def normalize(markdown, *_args, **kwargs):
        preserved_sources.append(kwargs.get("preserved_source_markdown"))
        return markdown

    monkeypatch.setattr(run_document_audit, "normalize_publishable_report", normalize)
    monkeypatch.setattr(run_document_audit, "_gate_after_delivery_failure", lambda *_args: pytest.fail("published Markdown should be reused"))
    monkeypatch.setattr(run_document_audit, "_render_report_docx_fallback", lambda *_args: pytest.fail("valid delivery should not fall back"))

    def local_delivery(_markdown_path: Path, _source: Path, output_docx: Path, **_kwargs):
        _write_minimal_docx(output_docx, "Published editable report")
        output_docx.with_suffix(".html").write_text("<html />", encoding="utf-8")
        docx_path = str(output_docx.resolve())
        return {
            "report_file": docx_path, "report_docx": docx_path, "report_format": "docx",
            "report_generated_at": "2026-12-01T08:30:00+00:00", "report_pdf": None,
            "errors": [], "evidence_errors": [], "findings": [],
            "published_markdown": str(published_path),
        }

    monkeypatch.setattr(audit_delivery, "deliver_report", local_delivery)
    result = await run_document_audit.render_saved_report(
        raw, output_dir, tmp_path / "source.pdf", ["R01"], ruleset=_one_rule_set(),
    )

    assert (output_dir / "audit.md").read_text(encoding="utf-8") == published
    assert "保存报告的最终处置" in (output_dir / "audit.md").read_text(encoding="utf-8")
    assert raw_path.read_text(encoding="utf-8") == raw
    assert preserved_sources == [selected_summary]
    assert result["published_markdown_path"] == str((output_dir / "audit.md").resolve())


@pytest.mark.asyncio
async def test_saved_regeneration_recomputes_delivery_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = (
        "# 审核报告\n\n## 1. 审核对象\n\n"
        "| 项目 | 内容 |\n| --- | --- |\n"
        "| 文件名 | `original-report.docx` |\n"
        "\n文件名：未提供（源报告全文；M06记为 `visual-source.pdf`）\n\n"
        "**总评：通过**\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 文件 | 页码唯一性 | A | 通过 | 已核对 |\n"
    )
    output_dir = tmp_path / "saved-warning-refresh"
    output_dir.mkdir()
    (output_dir / "completion.json").write_text(json.dumps({
        "completion_status": "needs_review",
        "warnings": ["delivery_evidence_incomplete", "required_visual_stage_failed"],
    }), encoding="utf-8")
    monkeypatch.setattr(run_document_audit, "normalize_publishable_report", lambda markdown, *_args, **_kwargs: markdown)

    def local_delivery(_markdown_path: Path, _source: Path, output_docx: Path, **_kwargs):
        _write_minimal_docx(output_docx, "Regenerated report")
        return {
            "report_file": str(output_docx), "report_docx": str(output_docx),
            "report_format": "docx", "report_generated_at": "2026-12-01T08:30:00+00:00",
            "report_pdf": None, "errors": [], "evidence_errors": [], "findings": [],
            "published_markdown": str(output_dir / "audit.md"),
        }

    monkeypatch.setattr(audit_delivery, "deliver_report", local_delivery)
    result = await run_document_audit.render_saved_report(
        raw, output_dir, tmp_path / "source.pdf", ["R01"], ruleset=_one_rule_set(),
    )

    published = (output_dir / "audit.md").read_text(encoding="utf-8")
    assert result["completion_status"] == "needs_review"
    assert "required_visual_stage_failed" in result["warnings"]
    assert "delivery_evidence_incomplete" not in result["warnings"]


@pytest.mark.asyncio
async def test_saved_regeneration_rechecks_prior_coverage_warnings_and_preserves_other_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    rule_ids = ["R19", "R27", "R33", "R43"]
    finding_rules = list(zip(rule_ids, [f"F-000-{index:03d}" for index in range(1, 5)]))
    coverage_rows = "\n".join(
        f"| {rule_id} | 模块 | 检查项 | B | 成立（{finding_id}） | 已确认 |"
        for rule_id, finding_id in finding_rules
    )
    candidate_rows = "\n".join(
        f"| {finding_id} | {finding_id} | 成立 | {rule_id} | 已确认 |"
        for rule_id, finding_id in finding_rules
    )
    issue_rows = "\n".join(
        f"| {finding_id} | {rule_id} | 成立 | B | 已核实 |"
        for rule_id, finding_id in finding_rules
    )
    finding_details = "\n\n".join(
        f"### {finding_id} [B] 已确认问题（{rule_id}）\n"
        f"- **规则号**：`{rule_id}`\n- **原文上下文**：已核实。"
        for rule_id, finding_id in finding_rules
    )
    raw = (
        "# 审核报告\n**总评：不通过**\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n| --- | --- | --- | --- | --- | --- |\n"
        f"{coverage_rows}\n\n## 2. 问题清单\n**候选处置表**\n\n"
        "| 原候选编号 | 最终问题编号 | 处置 | 规则号 | 说明 |\n| --- | --- | --- | --- | --- |\n"
        f"{candidate_rows}\n\n**问题总表**\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n| --- | --- | --- | --- | --- |\n"
        f"{issue_rows}\n\n{finding_details}\n"
    )
    output_dir = tmp_path / "repeat-regeneration"
    output_dir.mkdir()
    (output_dir / "completion.json").write_text(json.dumps({
        "completion_status": "needs_review",
        "warnings": [*(f"coverage_row_missing:{rule_id}" for rule_id in rule_ids),
                     "required_visual_stage_failed", "reference_material_unavailable:ledger.xlsx"],
    }), encoding="utf-8")
    rule_set = SimpleNamespace(
        ids=rule_ids,
        rules={rule_id: {"module": "模块", "name": "检查项", "severity": "B"}
               for rule_id in rule_ids},
        severity={rule_id: "B" for rule_id in rule_ids},
        selection_mode="builtin",
    )

    def local_delivery(markdown_path: Path, _source: Path, output_docx: Path, **_kwargs):
        _write_minimal_docx(output_docx, "Rebuilt report")
        return {
            "report_file": str(output_docx), "report_docx": str(output_docx),
            "report_format": "docx", "report_generated_at": "2026-12-01T08:30:00+00:00",
            "report_pdf": None, "errors": [], "evidence_errors": [], "findings": [],
            "published_markdown": str(markdown_path),
        }

    monkeypatch.setattr(audit_delivery, "deliver_report", local_delivery)
    result = await run_document_audit.render_saved_report(
        raw, output_dir, tmp_path / "source.pdf", rule_ids, ruleset=rule_set,
    )

    assert not any(item.startswith("coverage_row_missing:") for item in result["warnings"])
    assert "required_visual_stage_failed" in result["warnings"]
    assert "reference_material_unavailable:ledger.xlsx" in result["warnings"]


@pytest.mark.asyncio
async def test_fallback_gate_uses_delivery_findings_when_published_markdown_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _publication_report()
    output_dir = tmp_path / "fallback-with-findings"
    output_dir.mkdir()
    monkeypatch.setattr(run_document_audit, "normalize_publishable_report", lambda markdown, *_args, **_kwargs: markdown)
    rendered_sources: list[str] = []
    gate_inputs: list[dict] = []
    original_gate = run_document_audit._gate_after_delivery_failure

    def gate(markdown: str, delivery_result: dict) -> str:
        gate_inputs.append(delivery_result)
        return original_gate(markdown, delivery_result)

    monkeypatch.setattr(run_document_audit, "_gate_after_delivery_failure", gate)

    original_fallback = run_document_audit._render_report_docx_fallback

    def render_fallback(markdown_path: Path, output_docx: Path) -> None:
        rendered_sources.append(markdown_path.read_text(encoding="utf-8"))
        original_fallback(markdown_path, output_docx)

    monkeypatch.setattr(run_document_audit, "_render_report_docx_fallback", render_fallback)

    def local_delivery(_markdown_path: Path, _source: Path, output_docx: Path, **_kwargs):
        _write_minimal_docx(output_docx, "Legacy delivery cannot satisfy the Word contract")
        docx_path = str(output_docx.resolve())
        return {
            "report_file": docx_path, "report_docx": docx_path, "report_format": "docx",
            "report_generated_at": "2026-12-01T08:30:00+00:00", "report_pdf": None,
            "errors": [], "evidence_errors": [],
            "findings": [{"id": "F-R01-0001", "evidence_verified": True}],
        }

    monkeypatch.setattr(audit_delivery, "deliver_report", local_delivery)
    result = await run_document_audit.render_saved_report(
        raw, output_dir, tmp_path / "source.pdf", ["R01"], ruleset=_one_rule_set(),
    )

    assert len(rendered_sources) == 1
    assert gate_inputs[0]["findings"] == [{
        "id": "F-R01-0001", "evidence_verified": False, "status": "error",
        "verification_reason": "本地证据图片缺失或路径不安全，需人工复核。",
    }]
    assert "| F-R01-0001 | R01 | 待复核 | — |" in rendered_sources[0]
    assert "| R01 | 文件 | 页码唯一性 | A | 待复核 |" in rendered_sources[0]
    assert result["report_format"] == "docx" and result["report_pdf"] is None
    assert Path(result["report_file"]).is_file()
    fallback_doc = Document(result["report_file"])
    assert any("审核报告" in paragraph.text for paragraph in fallback_doc.paragraphs)
