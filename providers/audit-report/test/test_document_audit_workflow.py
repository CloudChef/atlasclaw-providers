# -*- coding: utf-8 -*-
"""Preparation, configured API and report container integration regressions."""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/audit-report/scripts"
sys.path.insert(0, str(SCRIPTS))
from audit_preparation import prepare_report, report_text
import audit_preparation
import extract_report
import run_document_audit
import audit_delivery
import audit_workflow
from run_document_audit import configured_model, validate_markdown
from desensitize_report import desensitize_pdf


def _write_test_docx(path: Path, image_paths: list[Path] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph("Audit report")
    for image_path in image_paths or []:
        if image_path.is_file():
            try:
                Image.open(image_path).verify()
            except OSError:
                continue
            document.add_picture(str(image_path))
    document.save(path)


def _successful_delivery(_markdown: Path, _source_pdf: Path, output_docx: Path, **_kwargs) -> dict:
    _write_test_docx(output_docx)
    return {
        "report_file": str(output_docx), "report_docx": str(output_docx), "report_format": "docx",
        "report_generated_at": "2026-12-01T00:00:00+00:00",
        "errors": [], "evidence_errors": [], "findings": [],
    }


def test_existing_desensitizer_is_called_before_text_extraction(tmp_path: Path) -> None:
    source = tmp_path / "private.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 70), "Client Name: PRIVATE_CLIENT\nReport No: RPT-2026-001")
        page.insert_text((40, 130), "Applicant name:")
        page.insert_text((240, 130), "SPLIT_PRIVATE_CLIENT")
        page.insert_text((40, 160), "Applicant address:")
        page.insert_text((240, 160), "SPLIT_PRIVATE_LOCATION")
        page.insert_text((40, 190), "Applicant name:")
        page.insert_text((160, 190), "PRIVATE_PERSON")
        page.insert_text((350, 190), "Report No:")
        page.insert_text((450, 190), "KEEP-2026")
        pdf.set_metadata({"author": "PRIVATE_CLIENT"})
        pdf.save(source)
    result = prepare_report(source, tmp_path / "outputs")
    assert result["preparation_version"] == audit_preparation.PREPARATION_VERSION
    assert result["source_format"] == "pdf"
    assert result["conversion_renderer"] == "none (source PDF)"
    assert result["pagination_matches_source"] is True
    assert result["pagination_basis"] == "source_pdf_page_count_only"
    assert result["source_page_count"] == 1
    assert result["prepared_page_count"] == 1
    text, pages = report_text(result["pdf"])
    assert pages == 1
    assert "PRIVATE_CLIENT" not in text
    assert "SPLIT_PRIVATE_LOCATION" not in text
    assert "RPT-2026-001" in text
    assert "PRIVATE_PERSON" not in text
    assert "KEEP-2026" in text
    with pymupdf.open(result["pdf"]) as pdf:
        assert not pdf.metadata.get("author")
    assert prepare_report(source, tmp_path / "outputs") == result
    prepared = Path(result["pdf"])
    prepared.write_bytes(b"corrupt")
    refreshed = prepare_report(source, tmp_path / "outputs")
    assert report_text(refreshed["pdf"])[1] == 1


def test_report_text_layout_keeps_columns_and_blank_pages(tmp_path: Path) -> None:
    source = tmp_path / "layout-columns.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 72), "LEFT-COLUMN-001")
        page.insert_text((350, 72), "RIGHT-COLUMN-002")
        pdf.new_page()  # A blank physical page must keep its page marker.
        rotated = pdf.new_page()
        rotated.insert_text((200, 200), "ROTATED-TEXT-003", rotate=90)
        pdf.save(source)

    text, page_count = report_text(source)

    assert page_count == 3
    assert "## Page 1" in text and "LEFT-COLUMN-001" in text and "RIGHT-COLUMN-002" in text
    assert re.search(r"LEFT-COLUMN-001 {2,}RIGHT-COLUMN-002", text)
    assert "## Page 2\n\n\n\n## Page 3" in text
    assert "ROTATED-TEXT-003" in text


def test_report_text_falls_back_to_native_text_on_layout_character_mismatch(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "layout-mismatch.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 72), "NATIVE-CHARACTERS-RETAINED")
        pdf.save(source)

    def fake_run(command, **_kwargs):
        Path(command[-1]).write_text("WRONG-LAYOUT-TEXT\f", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(audit_preparation.subprocess, "run", fake_run)
    text, page_count = report_text(source)

    assert page_count == 1
    assert "NATIVE-CHARACTERS-RETAINED" in text
    assert "WRONG-LAYOUT-TEXT" not in text


def test_report_text_fails_closed_when_layout_cli_fails(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "layout-failure.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.save(source)

    def failed_run(command, **_kwargs):
        return subprocess.CompletedProcess(command, 2)

    monkeypatch.setattr(audit_preparation.subprocess, "run", failed_run)
    with pytest.raises(RuntimeError, match="layout text extraction failed"):
        report_text(source)


def test_preparation_and_layout_extraction_add_no_subprocess_timeout(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "unbounded-local-work.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 70), "LOCAL TEXT")
        pdf.save(source)

    original_run = subprocess.run
    calls = []

    def inspect_run(command, **kwargs):
        assert "timeout" not in kwargs
        calls.append(command)
        return original_run(command, **kwargs)

    monkeypatch.setattr(audit_preparation.subprocess, "run", inspect_run)
    result = prepare_report(source, tmp_path / "prepared")
    text, page_count = report_text(result["pdf"])

    assert len(calls) == 2
    assert page_count == 1 and "LOCAL TEXT" in text


def test_libreoffice_conversion_adds_no_fixed_timeout(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "word.docx"
    source.write_bytes(b"synthetic")
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    calls = []

    def fake_run(command, **kwargs):
        assert "timeout" not in kwargs
        calls.append(command)
        (output_dir / "word.pdf").write_bytes(b"synthetic pdf")
        return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(extract_report, "find_soffice", lambda: "mock-soffice")
    monkeypatch.setattr(extract_report.subprocess, "run", fake_run)
    converted, error = extract_report.convert_office(source, output_dir, "pdf")

    assert error == "" and converted == output_dir / "word.pdf"
    assert len(calls) == 1


def test_docx_preparation_records_conversion_pagination_as_unverified(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "word.docx"
    _write_test_docx(source)

    def fake_convert(_source: Path, output_dir: Path, _target: str):
        converted = output_dir / "desensitized.pdf"
        with pymupdf.open() as pdf:
            pdf.new_page()
            pdf.new_page()
            pdf.save(converted)
        return converted, ""

    monkeypatch.setattr(extract_report, "convert_office", fake_convert)
    result = prepare_report(source, tmp_path / "prepared")

    assert result["source_format"] == "docx"
    assert result["conversion_renderer"] == "LibreOffice"
    assert result["pagination_matches_source"] is False
    assert result["pagination_basis"] == "converted_docx_pdf_physical_page_index"
    assert result["prepared_page_count"] == 2


def test_docx_word_fallback_renderer_is_recorded(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "word.docx"
    _write_test_docx(source)

    def fake_word(_source: Path, target: Path) -> Path:
        with pymupdf.open() as pdf:
            pdf.new_page()
            pdf.save(target)
        return target

    monkeypatch.setattr(extract_report, "convert_office", lambda *_args: (None, "unavailable"))
    monkeypatch.setattr(audit_preparation, "_convert_docx_with_word", fake_word)
    result = prepare_report(source, tmp_path / "prepared")

    assert result["source_format"] == "docx"
    assert result["conversion_renderer"] == "Microsoft Word"
    assert result["pagination_matches_source"] is False


def test_docx_pagination_features_expose_only_structural_flags(tmp_path: Path) -> None:
    source = tmp_path / "numbered.docx"
    document = Document()
    document.add_paragraph("PRIVATE NUMBERED HEADING", style="List Number")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    document.sections[0].footer.paragraphs[0]._p.append(field)
    document.save(source)

    features = audit_preparation._docx_pagination_features(source)

    assert features == {"has_automatic_numbering": True, "has_page_number_fields": True}
    assert "PRIVATE NUMBERED HEADING" not in json.dumps(features)


def test_image_spanning_header_or_footer_band_remains_visible(tmp_path: Path) -> None:
    source, output = tmp_path / "image-layout.pdf", tmp_path / "desensitized.pdf"

    def image_bytes(color: tuple[int, int, int]) -> bytes:
        buffer = io.BytesIO()
        Image.new("RGB", (20, 20), color).save(buffer, format="PNG")
        return buffer.getvalue()

    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_image(pymupdf.Rect(15, 15, 55, 55), stream=image_bytes((255, 0, 0)))
        page.insert_image(pymupdf.Rect(80, 120, 160, 210), stream=image_bytes((0, 255, 0)))
        page.insert_image(pymupdf.Rect(200, 790, 240, 830), stream=image_bytes((0, 0, 255)))
        page.insert_image(pymupdf.Rect(270, 700, 350, 790), stream=image_bytes((255, 255, 0)))
        pdf.save(source)

    stats = desensitize_pdf(source, output)
    with pymupdf.open(output) as pdf:
        page = pdf[0]
        pixmap = page.get_pixmap(dpi=72, alpha=False)

    def pixel(x: int, y: int) -> tuple[int, int, int]:
        offset = (y * pixmap.width + x) * pixmap.n
        return tuple(pixmap.samples[offset:offset + 3])

    assert stats["removed_header_images"] == 2
    assert pixel(35, 35) == (0, 0, 0)  # Small header logo was redacted.
    assert pixel(120, 170) == (0, 255, 0)  # Body photo crossing the header band remains.
    assert pixel(220, 810) == (0, 0, 0)  # Small footer logo was redacted.
    assert pixel(310, 745) == (255, 255, 0)  # Body photo crossing the footer band remains.


def test_old_preparation_cache_without_version_is_regenerated(tmp_path: Path, monkeypatch) -> None:
    source, output_dir = tmp_path / "source.pdf", tmp_path / "prepared"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.save(source)
    first = audit_preparation.prepare_report(source, output_dir)
    assert first["preparation_version"] == audit_preparation.PREPARATION_VERSION
    record_path = output_dir / "preparation.json"
    legacy_record = json.loads(record_path.read_text(encoding="utf-8"))
    legacy_record.pop("preparation_version")
    record_path.write_text(json.dumps(legacy_record), encoding="utf-8")

    original_run = audit_preparation.subprocess.run
    calls = 0

    def counted_run(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original_run(*args, **kwargs)

    monkeypatch.setattr(audit_preparation.subprocess, "run", counted_run)
    rebuilt = audit_preparation.prepare_report(source, output_dir)
    assert calls == 1
    assert rebuilt["preparation_version"] == audit_preparation.PREPARATION_VERSION


def test_model_credentials_resolve_from_core_env_without_modifying_environment(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AUDIT_TEST_KEY", raising=False)
    (tmp_path / ".env").write_text("AUDIT_TEST_KEY=synthetic-value\n", encoding="utf-8")
    cfg = tmp_path / "atlasclaw.json"
    cfg.write_text(json.dumps({"model": {"primary": "one", "tokens": [{"id": "one", "model": "test",
        "api_key": "${AUDIT_TEST_KEY}", "base_url": "https://example.invalid/v1"}]}}), encoding="utf-8")
    model = configured_model(cfg)
    assert model["api_key"] == "synthetic-value"


def test_source_identity_still_applies_with_pagination_metadata() -> None:
    markdown = "# 报告\n\n## 1. 审核对象\n\n| 文件名 | 模型值 |\n"
    result = run_document_audit._apply_source_identity(markdown, {
        "file_name": "source.docx", "size": 123, "sha256": "a" * 64,
        "source_format": "docx", "conversion_renderer": "LibreOffice",
        "pagination_matches_source": False,
    })

    assert result is not None
    assert "`source.docx`" in result
    assert "123 bytes" in result
    assert "a" * 64 in result

    context = run_document_audit._source_pagination_context({
        "source_format": "pdf", "conversion_renderer": "none (source PDF)",
        "pagination_matches_source": True, "pagination_basis": "source_pdf_page_count_only",
        "source_page_count": 9, "prepared_page_count": 9,
    })
    assert "源 PDF 与脱敏 PDF 的物理页数是否一致：true" in context
    assert "不表示已验证逐页内容映射、目录内容或页码正确" in context
    docx_context = run_document_audit._source_pagination_context({
        "source_format": "docx", "conversion_renderer": "LibreOffice",
        "pagination_matches_source": False,
        "pagination_basis": "converted_docx_pdf_physical_page_index", "prepared_page_count": 9,
        "has_automatic_numbering": True, "has_page_number_fields": True,
    })
    assert "不要创建标题断言“原报告目录/章节编号错误”的已确认问题" in docx_context
    assert "相应规则的待复核说明" in docx_context
    assert "源 DOCX 是否含自动段落编号：true" in docx_context
    assert "自动段落编号或页码字段也可能由转换器重新计算" in docx_context
    assert "不表示具体章节使用了该字段" in docx_context


def test_configured_model_preserves_explicit_token_limit_without_reasoning_override(tmp_path: Path) -> None:
    cfg = tmp_path / "atlasclaw.json"
    cfg.write_text(json.dumps({
        "model": {"primary": "one", "max_tokens": 49152,
                  "tokens": [{"id": "one", "provider": "openrouter", "model": "qwen-test",
                              "api_key": "secret", "base_url": "https://openrouter.ai/api/v1"}]}
    }), encoding="utf-8")

    model = configured_model(cfg)

    assert model["max_tokens"] == 49152
    assert "reasoning_effort" not in model
    assert model["provider"] == "openrouter"


class _FakeStreamResponse:
    status_code = 200

    def __init__(self, events):
        self.events = events

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def aiter_lines(self):
        for event in self.events:
            yield "data: " + (json.dumps(event) if event != "[DONE]" else event)


class _FakeAsyncClient:
    payload = None
    options = None

    def __init__(self, **kwargs):
        type(self).options = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    def stream(self, _method, _url, *, headers, json):
        type(self).payload = json
        return _FakeStreamResponse([
            {"choices": [{"delta": {"content": "text result"}, "finish_reason": "stop"}],
             "usage": {"completion_tokens": 7}},
            "[DONE]",
        ])


@pytest.mark.asyncio
async def test_request_markdown_leaves_generation_limits_to_model_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_document_audit.httpx, "AsyncClient", _FakeAsyncClient)
    model = {"model": "qwen-test", "api_key": "secret", "base_url": "https://openrouter.ai/api/v1",
             "provider": "openrouter"}
    text, usage = await run_document_audit.request_markdown(model, "Review extracted report text")

    content = _FakeAsyncClient.payload["messages"][1]["content"]
    assert content == "Review extracted report text"
    assert all("image_url" not in str(message) for message in _FakeAsyncClient.payload["messages"])
    assert "reasoning" not in _FakeAsyncClient.payload
    assert "max_tokens" not in _FakeAsyncClient.payload
    assert "temperature" not in _FakeAsyncClient.payload
    assert _FakeAsyncClient.options == {"timeout": None}
    assert text == "text result" and usage["completion_tokens"] == 7


@pytest.mark.asyncio
async def test_request_markdown_keeps_explicit_token_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_document_audit.httpx, "AsyncClient", _FakeAsyncClient)
    await run_document_audit.request_markdown(
        {"model": "model-test", "api_key": "secret", "base_url": "https://example.invalid/v1"},
        "prompt", max_tokens=6144,
    )
    assert _FakeAsyncClient.payload["max_tokens"] == 6144


@pytest.mark.asyncio
async def test_request_markdown_rejects_length_with_safe_finish_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    class TruncatedClient(_FakeAsyncClient):
        def stream(self, _method, _url, *, headers, json):
            type(self).payload = json
            return _FakeStreamResponse([
                {"choices": [{"delta": {"content": "private partial body"}, "finish_reason": "length"}]},
                "[DONE]",
            ])

    monkeypatch.setattr(run_document_audit.httpx, "AsyncClient", TruncatedClient)
    with pytest.raises(RuntimeError) as exc:
        await run_document_audit.request_markdown(
            {"model": "gpt-test", "api_key": "secret", "base_url": "https://example.invalid/v1"}, "prompt")
    assert "finish_reason=length" in str(exc.value)
    assert "has_content=True" in str(exc.value)
    assert "private partial body" not in str(exc.value)
    assert "reasoning" not in TruncatedClient.payload
    assert "max_tokens" not in TruncatedClient.payload


def test_cli_token_limit_is_only_set_when_user_configures_it() -> None:
    model = {"max_tokens": 49152}
    assert run_document_audit._effective_max_tokens(model, explicit=8192) == 8192
    assert run_document_audit._effective_max_tokens(model, explicit=None) == 49152
    assert run_document_audit._effective_max_tokens({"max_tokens": None}, explicit=None) is None


@pytest.mark.asyncio
async def test_audit_prepared_uses_text_only_workflow_and_keeps_full_materials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import audit_materials
    from _rules import load_rules

    report_text_value = "## Page 1\ncomplete extracted page text"
    material = {"filename": "ledger.xlsx", "kind": "ledger", "content": "full workbook body",
                "sha256": "a" * 64}
    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: (report_text_value, 1))
    monkeypatch.setattr(audit_materials, "read_material", lambda _path: material)
    calls: list[str] = []
    execution: dict = {}

    async def execute(report, materials, count, submit, output, **kwargs):
        execution.update(report=report, materials=materials, count=count, kwargs=kwargs)
        calls.append(await submit("text-only project review prompt"))
        rows = "\n".join(
            f"| {rule} | 模块 | 检查项 | B | 通过 | 来源依据 |" for rule in load_rules().ids
        )
        return f"# 报告\n\n## 5. 检查覆盖表\n{rows}\n"

    monkeypatch.setattr(audit_workflow, "execute_audit", execute)
    monkeypatch.setattr(audit_delivery, "deliver_report", _successful_delivery)

    prompts: list[str] = []
    async def submit(prompt: str) -> str:
        assert isinstance(prompt, str)
        prompts.append(prompt)
        return "text response"

    await run_document_audit.audit_prepared(
        Path("prepared.pdf"), [Path("ledger.xlsx")], tmp_path, submit,
        source_metadata={
            "source_format": "docx", "conversion_renderer": "LibreOffice",
            "pagination_matches_source": False,
            "pagination_basis": "converted_docx_pdf_physical_page_index",
            "prepared_page_count": 1, "file_name": "source.docx",
        },
    )

    assert calls == ["text response"]
    assert "原始文件格式：docx" in prompts[0]
    assert "转换渲染器：LibreOffice" in prompts[0]
    assert "物理页索引；报告页脚或目录中的数字是原文印刷页码" in prompts[0]
    assert "不要创建标题断言“原报告目录/章节编号错误”的已确认问题" in prompts[0]
    assert execution["report"] == report_text_value
    assert execution["count"] == 1
    assert execution["materials"][0]["content"] == "full workbook body"
    assert set(execution["kwargs"]) == {"on_progress", "rules_dir", "ruleset"}
    submission = json.loads((tmp_path / "submission.json").read_text(encoding="utf-8"))
    assert submission["materials"][0]["characters"] == len("full workbook body")
    assert not any(key.startswith("visual_") or "image" in key for key in submission)
    assert (tmp_path / "audit-report.docx").is_file()


@pytest.mark.parametrize("scenario", ["later_failed", "first_failed", "all_failed", "corrupt_success"])
@pytest.mark.asyncio
async def test_audit_prepared_publishes_only_validated_visual_groups_after_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str,
) -> None:
    import hashlib
    import audit_materials
    import audit_visual
    import audit_index
    import image_facts
    from _rules import load_rules

    page_count = 16 if scenario == "first_failed" else 9
    completed_groups = {2} if scenario == "first_failed" else (
        {1} if scenario in {"later_failed", "corrupt_success"} else set()
    )
    pdf_path = tmp_path / "visual.pdf"
    with pymupdf.open() as pdf:
        for _ in range(page_count):
            pdf.new_page()
        pdf.save(pdf_path)
    report_text_value = "\n\n".join(
        f"## Page {page}\nText page {page}" for page in range(1, page_count + 1)
    )
    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: (report_text_value, page_count))
    monkeypatch.setattr(audit_materials, "read_material", lambda _path: {})
    monkeypatch.setattr(image_facts, "scan_pdf", lambda _path: [])

    visual_dir = tmp_path / "visual"
    visual_dir.mkdir()
    groups = []
    pages = []
    errors = []
    for group_number, start in enumerate(range(1, page_count + 1, audit_visual.GROUP_SIZE), start=1):
        group_pages = list(range(start, min(start + audit_visual.GROUP_SIZE, page_count + 1)))
        context_pages = [start - 1] if start > 1 else []
        is_complete = group_number in completed_groups
        declared_complete = is_complete or (scenario == "corrupt_success" and group_number == 2)
        for page in group_pages:
            pages.append({"page": page, "group": group_number,
                          "status": "complete" if declared_complete else "failed"})
        if declared_complete:
            valid_response = "\n\n".join(
                f"### Page {page}\nValidated visual observation {page}." for page in group_pages
            )
            response_bytes = valid_response.encode("utf-8")
            response_file = f"{group_number:03d}-complete.md"
            (visual_dir / response_file).write_bytes(response_bytes)
            groups.append({
                "group": group_number, "pages": group_pages, "context_pages": context_pages,
                "status": "complete", "completed_response_file": response_file,
                "response_sha256": (
                    "0" * 64 if scenario == "corrupt_success" and group_number == 2
                    else hashlib.sha256(response_bytes).hexdigest()
                ),
            })
        else:
            (visual_dir / f"{group_number:03d}-raw.md").write_text(
                "UNVALIDATED RAW SENTINEL", encoding="utf-8",
            )
            groups.append({"group": group_number, "pages": group_pages,
                           "context_pages": context_pages, "status": "failed"})
            errors.append({"group": group_number, "pages": group_pages, "status": "failed",
                           "diagnostics": {"category": "timeout", "type": "TimeoutError",
                                           "request_id": "private-request-id"}})
    manifest = {
        "status": "failed", "page_count": page_count, "group_size": audit_visual.GROUP_SIZE,
        "pages": pages, "groups": groups, "errors": errors,
    }
    (visual_dir / "visual.json").write_text(json.dumps(manifest), encoding="utf-8")

    inspection_kwargs: dict = {}

    async def failed_inspection(*_args, **_kwargs):
        inspection_kwargs.update(_kwargs)
        raise TimeoutError("safe failure")

    monkeypatch.setattr(audit_visual, "inspect_report", failed_inspection)

    async def fake_index(*_args, **_kwargs):
        return {"projects": [], "summary": ""}

    monkeypatch.setattr(audit_index, "build_index_artifact", fake_index)
    seen_materials: list[dict] = []

    async def execute(report, materials, count, submit, output, **kwargs):
        seen_materials.extend(materials)
        rows = "\n".join(
            f"| {rule} | 模块 | 检查项 | B | 通过 | 来源依据 |" for rule in load_rules().ids
        )
        return f"# 报告\n\n## 5. 检查覆盖表\n{rows}\n"

    monkeypatch.setattr(audit_workflow, "execute_audit", execute)
    monkeypatch.setattr(audit_delivery, "deliver_report", _successful_delivery)
    progress_events: list[dict] = []

    async def capture_progress(event: dict) -> None:
        progress_events.append(event)

    await run_document_audit.audit_prepared(
        pdf_path, [], tmp_path, lambda _prompt: asyncio.sleep(0, result="ok"),
        on_progress=capture_progress,
        visual_pdf=pdf_path, submit_visual=lambda *_args: asyncio.sleep(0, result="unused"),
        require_visual=True,
        source_metadata={"source_format": "docx", "pagination_matches_source": False},
        visual_cache_context=hashlib.sha256(b"system-context").hexdigest(),
    )

    visual_material = next(item for item in seen_materials if item.get("filename") == "visual-review.md")
    for group_number, start in enumerate(range(1, page_count + 1, audit_visual.GROUP_SIZE), start=1):
        group_pages = list(range(start, min(start + audit_visual.GROUP_SIZE, page_count + 1)))
        if group_number in completed_groups:
            assert f"Validated visual observation {group_pages[0]}." in visual_material["content"]
            assert f"视觉页组 {group_number}" in visual_material["content"]
        else:
            assert f"第 {group_number} 组" in visual_material["content"]
            assert all(str(page) in visual_material["content"] for page in group_pages)
    assert "UNVALIDATED RAW SENTINEL" not in visual_material["content"]
    assert "private-request-id" not in visual_material["content"]
    if scenario == "corrupt_success":
        assert "视觉页组未能完成核查" in visual_material["content"]
    else:
        assert "视觉模型请求超时" in visual_material["content"]
    expected_cache_context = hashlib.sha256((
        run_document_audit._source_pagination_context(
            {"source_format": "docx", "pagination_matches_source": False},
        ) + "\0" + hashlib.sha256(b"system-context").hexdigest()
    ).encode("utf-8")).hexdigest()
    assert inspection_kwargs["visual_cache_context"] == expected_cache_context
    final_visual_event = next(event for event in reversed(progress_events) if event.get("stage") == "visual")
    if completed_groups:
        assert final_visual_event["message"] == run_document_audit._report_resource("visual-progress-partial.md")
    else:
        assert final_visual_event["message"] == run_document_audit._report_resource("visual-progress-failed.md")
    assert (tmp_path / "audit-report.docx").is_file()


@pytest.mark.parametrize(("diagnostics", "expected_reason", "expected_trace"), [
    ({"category": "http", "status": 502,
      "response_metadata": {"upstream_status": 429}}, "视觉服务请求失败", "HTTP 429"),
    ({"category": "upstream_http_error", "status": 429}, "视觉服务请求失败", "HTTP 429"),
    ({"category": "provider_http_error", "status": 502}, "视觉服务请求失败", "HTTP 502"),
    ({"category": "agent_validation", "code": "visual_page_format_invalid"},
     "视觉响应未通过格式校验", "code=visual_page_format_invalid"),
    ({"category": "validation_error", "code": "visual_page_format_invalid"},
     "视觉响应未通过格式校验", "code=visual_page_format_invalid"),
    ({"category": "incomplete", "finish_reason": "length"}, "视觉模型响应不完整", ""),
    ({"category": "incomplete_output", "finish_reason": "length"}, "视觉模型响应不完整", ""),
    ({"category": "retry_exhausted"}, "视觉服务多次尝试后仍未完成", ""),
    ({"category": "model_error"}, "视觉模型处理未能完成", ""),
])
def test_visual_failure_reason_maps_core_categories(
    diagnostics: dict, expected_reason: str, expected_trace: str,
) -> None:
    reason, trace = run_document_audit._visual_failure_reason(diagnostics)

    assert reason == expected_reason
    assert expected_trace in trace
    assert "response_metadata" not in trace


def test_visual_preparation_reasons_include_missing_source_and_pages() -> None:
    reason, trace = run_document_audit._visual_failure_reason({
        "stage": "preparation", "category": "preparation_error", "code": "material_image_missing",
        "source": "rules.xlsx", "source_identifier": "M01:Sheet1!C4",
    })
    assert "本地准备阶段缺失" in reason
    assert "rules.xlsx" in trace
    assert "M01:Sheet1!C4" in trace

    reason, trace = run_document_audit._visual_failure_reason({
        "stage": "preparation", "category": "preparation_error", "code": "visual_page_markers_invalid",
        "validation": {"missing_pages": [2, 4]},
    })
    assert "页面标记不完整" in reason
    assert "missing_pages=2,4" in trace

    reason, trace = run_document_audit._visual_failure_reason({
        "stage": "preparation", "category": "preparation_error", "code": "visual_page_markers_invalid",
        "validation": {"missing_pages": list(range(1, 301)), "missing_page_count": 300},
    })
    assert "missing_page_count=300" in trace
    assert "missing_pages=" + ",".join(map(str, range(1, 31))) in trace
    assert "31" not in trace


def test_visual_failure_details_uses_root_preparation_diagnostics(tmp_path: Path) -> None:
    visual_dir = tmp_path / "visual"
    visual_dir.mkdir()
    (visual_dir / "visual.json").write_text(json.dumps({
        "status": "failed", "diagnostics": {
            "stage": "preparation", "category": "preparation_error",
            "code": "visual_page_markers_invalid",
            "validation": {"missing_pages": [2]},
        },
    }), encoding="utf-8")
    details = run_document_audit._visual_failure_details(
        visual_dir, [], group_size=8, report_page_count=2,
    )
    assert "报告页面标记不完整" in details
    assert "missing_pages=2" in details


@pytest.mark.parametrize("failed_task", ["transcription", "inspection"])
@pytest.mark.asyncio
async def test_embedded_and_page_visual_tasks_start_together_and_keep_survivor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed_task: str,
) -> None:
    import audit_materials
    import audit_visual
    import image_facts
    from _rules import load_rules

    prepared_pdf = tmp_path / "prepared.pdf"
    visual_pdf = tmp_path / "visual.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.save(prepared_pdf)
        pdf.save(visual_pdf)
    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("## Page 1\nreport", 1))
    monkeypatch.setattr(image_facts, "scan_pdf", lambda _path: [])
    monkeypatch.setattr(run_document_audit, "_input_dependency_warnings", lambda *_args: [])
    monkeypatch.setattr(audit_materials, "read_material", lambda _path: {
        "filename": "material.xlsx", "kind": "rules", "content": "material text",
        "sha256": "b" * 64,
        "embedded_images": [{"identifier": "material-image-1", "source_filename": "material.xlsx"}],
    })
    started: set[str] = set()
    both_started = asyncio.Event()
    release = asyncio.Event()
    visual_prompts: list[str] = []

    async def pause_until_both_started(name: str) -> None:
        started.add(name)
        if started == {"transcription", "inspection"}:
            both_started.set()
        await release.wait()

    async def transcribe(_images, _submit, output, **_kwargs):
        await pause_until_both_started("transcription")
        if failed_task == "transcription":
            output.mkdir(parents=True, exist_ok=True)
            (output / "material-visual.json").write_text(json.dumps({
                "status": "failed",
                "diagnostics": {"category": "timeout", "code": "visual_timeout",
                                "request_id": "private-request-id"},
            }), encoding="utf-8")
            raise RuntimeError("transcription failed")
        return "transcribed material facts"

    async def inspect(_pdf, _text, submit_visual, _output, **_kwargs):
        await pause_until_both_started("inspection")
        await submit_visual("page visual prompt", [])
        if failed_task == "inspection":
            raise RuntimeError("page inspection failed")
        return [{"pages": [1], "markdown": "page visual facts"}]

    monkeypatch.setattr(audit_visual, "transcribe_material_images", transcribe)
    monkeypatch.setattr(audit_visual, "inspect_report", inspect)
    captured_materials: list[dict] = []

    async def execute(_report, materials, _count, submit, _output, **_kwargs):
        captured_materials.extend(materials)
        await submit("page directory prompt")
        rows = "\n".join(
            f"| {rule} | 模块 | 检查项 | B | 通过 | 来源依据 |" for rule in load_rules().ids
        )
        return f"# 报告\n\n## 5. 检查覆盖表\n{rows}\n"

    monkeypatch.setattr(audit_workflow, "execute_audit", execute)
    monkeypatch.setattr(audit_delivery, "deliver_report", _successful_delivery)

    async def submit(_prompt: str) -> str:
        return json.dumps({"projects": [{"id": "P1", "title": "Project",
                                         "page_start": 1, "page_end": 1}]})

    async def submit_visual(prompt: str, _images: list[dict]) -> str:
        visual_prompts.append(prompt)
        return "visual response"

    progress: list[dict] = []
    task = asyncio.create_task(run_document_audit.audit_prepared(
        prepared_pdf, [Path("material.xlsx")], tmp_path / "out", submit,
        visual_pdf=visual_pdf, submit_visual=submit_visual, require_visual=True,
        source_metadata={
            "source_format": "docx", "conversion_renderer": "LibreOffice",
            "pagination_matches_source": False,
            "pagination_basis": "converted_docx_pdf_physical_page_index", "prepared_page_count": 1,
        },
        on_progress=lambda event: _capture_progress(progress, event),
    ))
    try:
        try:
            await asyncio.wait_for(both_started.wait(), timeout=2)
            concurrent_start = True
        except asyncio.TimeoutError:
            concurrent_start = False
    finally:
        release.set()
    result = await task

    assert concurrent_start
    assert any(event["stage"] == "visual" and "并行" in event["message"] for event in progress)
    assert "原始文件格式：docx" in visual_prompts[0]
    filenames = [item["filename"] for item in captured_materials]
    assert filenames.index("embedded-material-images.md") < filenames.index("visual-review.md")
    if failed_task == "transcription":
        assert any("page visual facts" in str(item.get("content")) for item in captured_materials)
        assert "embedded_material_visual_stage_failed" in result["warnings"]
        unavailable = next(item for item in captured_materials
                           if item["filename"] == "embedded-material-images.md")
        assert "视觉模型请求超时" in unavailable["content"]
        assert "private-request-id" not in unavailable["content"]
        assert unavailable["source_position"][0]["identifier"].startswith("M01:material.xlsx:")
    else:
        assert any("transcribed material facts" in str(item.get("content")) for item in captured_materials)
        assert "required_visual_stage_failed" in result["warnings"]


@pytest.mark.asyncio
async def test_index_starts_before_visual_finishes_and_is_passed_without_repeating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import audit_visual
    import image_facts
    from _rules import load_rules

    prepared_pdf = tmp_path / "prepared.pdf"
    visual_pdf = tmp_path / "visual.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.save(prepared_pdf)
        pdf.save(visual_pdf)
    report = "## Page 1\nreport text"
    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: (report, 1))
    monkeypatch.setattr(run_document_audit, "_input_dependency_warnings", lambda *_args: [])
    monkeypatch.setattr(image_facts, "scan_pdf", lambda _path: [])

    index_started = asyncio.Event()
    visual_started = asyncio.Event()
    visual_finished = asyncio.Event()
    both_started = asyncio.Event()
    release_visual = asyncio.Event()
    text_calls: list[str] = []

    async def inspect(_pdf, _text, _submit_visual, _output, **_kwargs):
        visual_started.set()
        if index_started.is_set():
            both_started.set()
        await release_visual.wait()
        visual_finished.set()
        return [{"pages": [1], "markdown": "visual evidence"}]

    monkeypatch.setattr(audit_visual, "inspect_report", inspect)
    execute_kwargs: dict[str, object] = {}

    async def execute(_report, _materials, _count, _submit, _output, **kwargs):
        execute_kwargs.update(kwargs)
        assert visual_finished.is_set()
        rules = load_rules()
        rows = "\n".join(
            f"| {rule} | 模块 | 检查项 | B | 通过 | 来源依据 |" for rule in rules.ids
        )
        return f"# 报告\n\n## 5. 检查覆盖表\n{rows}\n"

    monkeypatch.setattr(audit_workflow, "execute_audit", execute)
    monkeypatch.setattr(audit_delivery, "deliver_report", _successful_delivery)

    async def submit(prompt: str) -> str:
        text_calls.append(prompt)
        index_started.set()
        if visual_started.is_set() and not visual_finished.is_set():
            both_started.set()
        return json.dumps({"projects": [{"id": "P1", "title": "Project",
                                         "page_start": 1, "page_end": 1}]})

    task = asyncio.create_task(run_document_audit.audit_prepared(
        prepared_pdf, [], tmp_path / "out", submit,
        visual_pdf=visual_pdf,
        submit_visual=lambda *_args: asyncio.sleep(0, result="visual response"),
        require_visual=True,
    ))
    try:
        await asyncio.wait_for(both_started.wait(), timeout=3)
        assert not visual_finished.is_set()
    finally:
        release_visual.set()
    await task

    artifact = execute_kwargs["index_artifact"]
    assert artifact.matches_inputs(report, 1, load_rules())
    assert len(text_calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("page_count", [1, 3])
@pytest.mark.parametrize("visual_mode", ["complete", "partial", "none", "missing_bridge"])
async def test_failed_overlapped_index_does_not_import_unvalidated_visual_raw_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page_count: int, visual_mode: str,
) -> None:
    import audit_visual
    import image_facts
    import _rules

    custom_rules = _rules.RuleSet(rules={"Q01": {"severity": "B"}, "Q02": {"severity": "C"}})
    monkeypatch.setattr(_rules, "load_rules", lambda *_args, **_kwargs: custom_rules)

    prepared_pdf = tmp_path / "prepared.pdf"
    visual_pdf = tmp_path / "visual.pdf"
    with pymupdf.open() as pdf:
        for _ in range(page_count):
            pdf.new_page()
        pdf.save(prepared_pdf)
        pdf.save(visual_pdf)
    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: (
        "\n".join(f"## Page {page}\nreport" for page in range(1, page_count + 1)), page_count,
    ))
    monkeypatch.setattr(run_document_audit, "_input_dependency_warnings", lambda *_args: [])
    monkeypatch.setattr(image_facts, "scan_pdf", lambda _path: [])

    async def inspect(_pdf, _text, _submit_visual, output, **_kwargs):
        output.mkdir(parents=True, exist_ok=True)
        (output / "001-raw.md").write_text("Completed visual evidence", encoding="utf-8")
        pages = [1] if visual_mode == "partial" else list(range(1, page_count + 1))
        return [{"pages": pages, "markdown": "Completed visual evidence"}]

    monkeypatch.setattr(audit_visual, "inspect_report", inspect)
    if visual_mode in {"complete", "partial"}:
        monkeypatch.setattr(audit_workflow, "execute_audit", lambda *_args, **_kwargs: pytest.fail(
            "failed precomputed index must not trigger a second index request"
        ))
    monkeypatch.setattr(audit_delivery, "deliver_report", _successful_delivery)

    index_calls = 0

    async def submit(_prompt: str) -> str:
        nonlocal index_calls
        index_calls += 1
        return "partial index response"

    audit_kwargs = ({
        "visual_pdf": visual_pdf,
        "submit_visual": lambda *_args: asyncio.sleep(0, result="visual response"),
        "require_visual": True,
    } if visual_mode in {"complete", "partial"} else {
        **({"visual_pdf": visual_pdf} if visual_mode == "missing_bridge" else {}),
        "require_visual": visual_mode == "missing_bridge",
    })
    result = await run_document_audit.audit_prepared(
        prepared_pdf, [tmp_path / "missing-authorized-material.docx"], tmp_path / "out", submit,
        **audit_kwargs,
    )

    published = (tmp_path / "out" / "audit.md").read_text(encoding="utf-8")
    assert result["completion_status"] == "needs_review"
    assert "Completed visual evidence" not in published
    assert "partial index response" in published
    assert "audit_workflow_incomplete" in result["warnings"]
    assert index_calls == 2  # Existing index format correction attempts only.
    stage = json.loads((tmp_path / "out" / "index" / "index-stage.json").read_text(encoding="utf-8"))
    assert stage["index"]["status"] == "failed"
    assert stage["index"]["input_identity"]["report_text_sha256"]
    assert len(stage["requests"]) == 2
    workflow = json.loads((tmp_path / "out" / "workflow.json").read_text(encoding="utf-8"))
    coverage = json.loads((tmp_path / "out" / "coverage.json").read_text(encoding="utf-8"))
    assert workflow["index"]["status"] == "failed"
    assert len(workflow["requests"]) == 2
    expected_visual_status = (
        "validated_observations" if visual_mode == "complete" or (visual_mode == "partial" and page_count == 1) else
        "partial" if visual_mode == "partial" else "not_submitted"
    )
    assert workflow.get("visual", {}).get("status", "not_submitted") == expected_visual_status
    assert workflow.get("visual", {}).get("observed_pages", []) == (
        ([1] if visual_mode == "partial" else list(range(1, page_count + 1)))
        if visual_mode in {"complete", "partial"} else []
    )
    if visual_mode in {"complete", "partial"}:
        assert workflow["projects"] == []
        assert workflow["cross_group_plan"]["status"] == "not_submitted"
        assert workflow["summary"]["status"] == "not_submitted"
    assert coverage["page_count"] == page_count
    assert [page["page"] for page in coverage["pages"]] == list(range(1, page_count + 1))
    assert all(page["project_requests"] == [] for page in coverage["pages"])
    assert coverage["rule_ids"] == ["Q01", "Q02"]
    assert set(coverage["cross_rules"]) == {"Q01", "Q02"}
    if visual_mode in {"complete", "partial"}:
        assert coverage["material_statuses"]["M01"]["status"] == "read_failed"
        assert workflow["materials"][0]["status"] == "read_failed"
        assert workflow["index"]["reason"]
    if visual_mode in {"complete", "partial"}:
        assert coverage["stage_provenance"]["project-review"]["status"] == "not_submitted"
        assert coverage["summary_stage"]["status"] == "not_submitted"


async def _capture_progress(events: list[dict], event: dict) -> None:
    events.append(event)


@pytest.mark.asyncio
async def test_cancelling_parallel_visual_work_cancels_and_drains_every_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import audit_materials
    import audit_index
    import audit_visual

    prepared_pdf = tmp_path / "prepared.pdf"
    visual_pdf = tmp_path / "visual.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.save(prepared_pdf)
        pdf.save(visual_pdf)
    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("## Page 1\nreport", 1))
    monkeypatch.setattr(audit_materials, "read_material", lambda _path: {
        "filename": "material.xlsx", "kind": "rules", "content": "material text",
        "sha256": "b" * 64, "embedded_images": [{"identifier": "material-image-1"}],
    })
    started: set[str] = set()
    cancelled: set[str] = set()
    both_started = asyncio.Event()

    async def wait_for_cancel(name: str) -> None:
        started.add(name)
        if len(started) == 3:
            both_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.add(name)

    async def transcribe(*_args, **_kwargs):
        await wait_for_cancel("transcription")

    async def inspect(*_args, **_kwargs):
        await wait_for_cancel("inspection")

    async def build_index(*_args, **_kwargs):
        await wait_for_cancel("index")

    monkeypatch.setattr(audit_visual, "transcribe_material_images", transcribe)
    monkeypatch.setattr(audit_visual, "inspect_report", inspect)
    monkeypatch.setattr(audit_index, "build_index_artifact", build_index)

    async def submit(_prompt: str) -> str:
        return "unused"

    task = asyncio.create_task(run_document_audit.audit_prepared(
        prepared_pdf, [Path("material.xlsx")], tmp_path / "out", submit,
        visual_pdf=visual_pdf, submit_visual=lambda *_args: asyncio.sleep(0, result="unused"),
        require_visual=True,
    ))
    await asyncio.wait_for(both_started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cancelled == {"transcription", "inspection", "index"}


@pytest.mark.asyncio
async def test_selected_excel_sheet_image_reaches_vision_then_text_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as ExcelImage
    from _rules import load_rules

    workbook_path = tmp_path / "rules.xlsx"
    red_path = tmp_path / "red.png"
    blue_path = tmp_path / "blue.png"
    Image.new("RGB", (4, 4), (255, 0, 0)).save(red_path)
    Image.new("RGB", (4, 4), (0, 0, 255)).save(blue_path)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    sheet["A1"] = "selected"
    red = ExcelImage(str(red_path)); red.anchor = "D45"; sheet.add_image(red)
    other = workbook.create_sheet("Other")
    other["A1"] = "excluded"
    blue = ExcelImage(str(blue_path)); blue.anchor = "D23"; other.add_image(blue)
    workbook.save(workbook_path)
    digest = __import__("hashlib").sha256(workbook_path.read_bytes()).hexdigest()

    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("## Page 1\nreport", 1))
    monkeypatch.setattr(run_document_audit, "_input_dependency_warnings", lambda *args: [])
    monkeypatch.setattr(audit_visual := __import__("audit_visual"), "inspect_report", lambda *args, **kwargs: _empty_visual())
    observed: dict[str, object] = {}

    async def _empty_visual():
        return []

    async def execute(_report, materials, _count, _submit, _output, **_kwargs):
        observed["materials"] = materials
        rows = "\n".join(f"| {rule} | module | title | B | 通过 | evidence |" for rule in load_rules().ids)
        return f"# report\n\n## 5. 覆盖\n{rows}\n"

    monkeypatch.setattr(audit_workflow, "execute_audit", execute)
    monkeypatch.setattr(audit_delivery, "deliver_report", _successful_delivery)
    vision_identifiers: list[str] = []

    async def submit_visual(prompt: str, images: list[dict]) -> str:
        vision_identifiers.extend(image["identifier"] for image in images)
        return "\n".join(f"{image['identifier']}: exact visual transcription" for image in images)

    async def submit_text(_prompt: str) -> str:
        return json.dumps({"projects": [{"id": "P1", "title": "Project",
                                         "page_start": 1, "page_end": 1}]})

    async def submit(prompt: str, images: list[dict] | None = None):
        return await submit_visual(prompt, images) if images is not None else await submit_text(prompt)

    await run_document_audit.audit_prepared(
        Path("prepared.pdf"), [workbook_path], tmp_path / "out", submit,
        visual_pdf=tmp_path / "unused.pdf", submit_visual=submit_visual,
        material_manifest={"materials": [{"reference_id": "M01", "standard_id": "std-1",
                                            "filename": workbook_path.name, "sha256": digest}],
                           "rules": {"sources": [{"document_id": "std-1", "file_name": workbook_path.name,
                                                    "sha256": digest, "rule_sheets": ["Sheet1"]}]}},
    )

    assert len(vision_identifiers) == 1
    assert any(identifier.startswith("M01:rules.xlsx:Sheet1!D45:image1.png:") for identifier in vision_identifiers)
    materials = observed["materials"]
    assert any("M01:rules.xlsx:Sheet1!D45:image1.png:" in item["content"] for item in materials)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("findings", "errors", "evidence_errors", "should_complete"),
    [
        ([], [], [], True),
        ([{"id": "F-001003", "status": "captured", "image": "evidence/F-001003.png",
           "images": [{"page": 1, "image": "evidence/F-001003.png",
                       "reference": "evidence/F-001003.png"}],
           "evidence_verified": False, "verification_reason": "对照区域待复核。"}], [], [], True),
        ([{"id": "F-001001", "status": "error", "image": None, "images": []}],
         ["F-001001: capture failed"], ["F-001001: capture failed"], False),
        ([{"id": "F-001002", "status": "captured", "image": "evidence/F-001002.png",
           "images": [{"page": 1, "image": "evidence/missing.png",
                       "reference": "evidence/missing.png"}]}], [], [], False),
    ],
)
async def test_audit_prepared_publishes_docx_for_incomplete_evidence_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    findings: list[dict], errors: list[str], evidence_errors: list[str], should_complete: bool,
) -> None:
    from _rules import load_rules

    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("## Page 1\nreport", 1))

    async def execute(*_args, **_kwargs):
        rows = "\n".join(
            (f"| {rule_id} | 模块 | 检查项 | B | 不适用 | 没有对应输入 |"
             if set(rule.get("requires") or []) & {"standard", "ledger", "materials"}
             else f"| {rule_id} | 模块 | 检查项 | B | 通过 | 来源依据 |")
            for rule_id, rule in load_rules().rules.items()
        )
        return f"# 报告\n\n**总评：通过**\n\n## 5. 检查覆盖表\n{rows}\n"

    def fake_delivery(markdown_path: Path, _source_pdf: Path, output_docx: Path, **_kwargs) -> dict:
        image_paths = []
        for finding in findings:
            if isinstance(finding, dict) and finding.get("evidence_verified") is False:
                for image in [finding.get("image"), *[
                    item.get(key) for item in finding.get("images", []) if isinstance(item, dict)
                    for key in ("image", "reference")
                ]]:
                    if image:
                        image_path = Path(image)
                        if not image_path.is_absolute():
                            image_path = output_docx.parent / image_path
                        image_path.parent.mkdir(parents=True, exist_ok=True)
                        Image.new("RGB", (8, 8), "red").save(image_path, format="PNG")
                        image_paths.append(image_path)
        _write_test_docx(output_docx, image_paths)
        published_path = output_docx.parent / "audit-published.md"
        published_path.write_text(markdown_path.read_text(encoding="utf-8"), encoding="utf-8")
        return {
            "report_file": str(output_docx), "report_docx": str(output_docx), "report_format": "docx",
            "report_generated_at": "2026-12-01T00:00:00+00:00", "errors": errors,
            "evidence_errors": evidence_errors, "findings": findings,
            "published_markdown": str(published_path),
        }

    monkeypatch.setattr(audit_workflow, "execute_audit", execute)
    monkeypatch.setattr(audit_delivery, "deliver_report", fake_delivery)

    async def submit(_prompt: str) -> str:
        raise AssertionError("mocked workflow should not submit model requests")

    result = await run_document_audit.audit_prepared(Path("prepared.pdf"), [], tmp_path, submit)
    assert result["report_docx"] == str(tmp_path / "audit-report.docx")
    assert result["completion_status"] == ("complete" if should_complete else "needs_review")
    if not should_complete:
        assert "delivery_evidence_incomplete" in result["warnings"]
        assert "证据截图未完整生成" in (tmp_path / "audit.md").read_text(encoding="utf-8")
    saved = json.loads((tmp_path / "delivery.json").read_text(encoding="utf-8"))
    assert saved["findings"] == findings
    assert (tmp_path / "audit-report.docx").is_file()


@pytest.mark.asyncio
async def test_unresolved_workflow_provenance_stays_pending_in_final_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from _rules import load_rules

    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("## Page 1\nreport source", 1))
    monkeypatch.setattr(run_document_audit, "_input_dependency_warnings", lambda *_args: [])

    async def execute(*_args, **_kwargs):
        workflow = {
            "status": "needs_review",
            "projects": [{"id": "P1", "status": "needs_review", "provenance": {
                "status": "needs_review", "pending_reason": "引用位置不在本次提交的原文范围内。",
                "affected_rule_ids": ["R01"], "affected_finding_ids": ["F-001-001"],
            }}],
            "cross_review": {"provenance": {"status": "complete"}},
        }
        (tmp_path / "workflow.json").write_text(json.dumps(workflow), encoding="utf-8")
        rows = "\n".join(
            f"| {rule_id} | 模块 | 检查项 | B | 待复核 | 来源位置尚未核实 |"
            for rule_id in load_rules().ids
        )
        return (
            "# 审核报告\n\n**总评：待复核**\n\n## 5. 检查覆盖表\n"
            "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n| --- | --- | --- | --- | --- | --- |\n"
            + rows
            + "\n\n## 问题清单\n| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| F-001-001 | R01 | 待复核 | — | 来源位置尚未核实。 |\n"
        )

    def deliver(markdown_path: Path, _source_pdf: Path, output_docx: Path, **_kwargs) -> dict:
        report = markdown_path.read_text(encoding="utf-8")
        row = next(line for line in report.splitlines() if line.startswith("| F-001-001 |"))
        disposition = row.split("|")[3].strip()
        result = _successful_delivery(markdown_path, _source_pdf, output_docx)
        published = output_docx.parent / "audit-published.md"
        published.write_text(report, encoding="utf-8")
        result.update(findings=[{"id": "F-001-001", "disposition": disposition}],
                      published_markdown=str(published))
        return result

    monkeypatch.setattr(audit_workflow, "execute_audit", execute)
    monkeypatch.setattr(audit_delivery, "deliver_report", deliver)

    async def submit(_prompt: str) -> str:
        raise AssertionError("mocked workflow should not submit model requests")

    result = await run_document_audit.audit_prepared(Path("prepared.pdf"), [], tmp_path, submit)
    final_report = (tmp_path / "audit.md").read_text(encoding="utf-8")
    assert result["completion_status"] == "needs_review"
    assert any("引用位置不在本次提交" in warning for warning in result["warnings"]), result["warnings"]
    assert any(line.startswith("| F-R01-") and "| R01 | 待复核 |" in line
               for line in final_report.splitlines())
    final_finding_row = next(
        line for line in final_report.splitlines()
        if line.startswith("| F-R01-") and "| R01 |" in line
    )
    assert final_finding_row.split("|")[3].strip() == "待复核"


@pytest.mark.asyncio
async def test_missing_final_recaptured_png_downgrades_finding_and_publishes_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from _rules import load_rules

    source_pdf = tmp_path / "source.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 70), "Prepared report content")
        pdf.save(source_pdf)
    finding = (
        "### F-R29-0001 [B] Missing evidence reference\n\n"
        "- **规则号**：`R29`\n- **页码**：第 1 页\n"
        "- **证据类型**：图像\n- **证据区域**：[0.1, 0.1, 0.8, 0.8]\n"
        "- **不规范说明**：证据引用的本地图片不存在。\n"
        "![F-R29-0001 证据：第 88 页](evidence/F-R29-0001-p88.png)\n"
    )

    async def execute(*_args, **_kwargs):
        rows = "\n".join(
            f"| {rule_id} | 模块 | 检查项 | B | 通过 | 来源依据 |"
            for rule_id in load_rules().ids
        )
        return (
            "# 审核报告\n\n**总评：不通过**\n\n## 5. 检查覆盖表\n" + rows
            + "\n\n## 问题清单\n\n| 问题编号 | 规则号 | 复核结果 | 问题摘要 | 页码 |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| F-R29-0001 | R29 | 成立 | 引用缺失图片 | 第 1 页 |\n\n" + finding
        )

    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("## Page 1\nreport", 1))
    monkeypatch.setattr(audit_workflow, "execute_audit", execute)
    real_delivery = audit_delivery.deliver_report

    def delete_fresh_evidence(markdown: Path, source: Path, output: Path, **kwargs) -> dict:
        result = real_delivery(markdown, source, output, **kwargs)
        for finding in result["findings"]:
            for image in [finding.get("image"), *[
                entry.get("image") for entry in finding.get("images", []) if isinstance(entry, dict)
            ]]:
                if image:
                    Path(image).unlink(missing_ok=True)
        return result

    monkeypatch.setattr(audit_delivery, "deliver_report", delete_fresh_evidence)

    async def submit(_prompt: str) -> str:
        raise AssertionError("the mocked workflow should not call the model bridge")

    result = await run_document_audit.audit_prepared(source_pdf, [], tmp_path / "out", submit)

    report = (tmp_path / "out" / "audit.md").read_text(encoding="utf-8")
    document = Document(result["report_docx"])
    docx_text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    docx_text += "\n" + "\n".join(cell.text for table in document.tables for row in table.rows for cell in row.cells)
    assert result["completion_status"] == "needs_review"
    assert "待复核" in report and "F-R29-0001" in report
    assert "未嵌入" in docx_text or "待复核" in docx_text
    assert Path(result["report_docx"]).is_file()
    assert result["findings"][0]["evidence_verified"] is False


@pytest.mark.asyncio
async def test_initial_missing_png_recaptured_with_redbox_remains_confirmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from _rules import load_rules

    source_pdf = tmp_path / "source.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 70), "Prepared report content")
        pdf.save(source_pdf)

    async def execute(*_args, **_kwargs):
        rows = "\n".join(
            f"| {rule_id} | 模块 | 检查项 | B | 通过 | 来源依据 |" for rule_id in load_rules().ids
        )
        return (
            "# 审核报告\n\n**总评：不通过**\n\n## 5. 检查覆盖表\n" + rows
            + "\n\n## 问题清单\n\n| 问题编号 | 规则号 | 复核结果 | 问题摘要 | 页码 |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| F-R29-0001 | R29 | 成立 | 引用缺失图片 | 第 1 页 |\n\n"
            "### F-R29-0001 [B] Missing evidence reference\n\n"
            "- **规则号**：`R29`\n- **页码**：第 1 页\n- **证据类型**：图像\n"
            "- **证据区域**：[0.1, 0.1, 0.8, 0.8]\n"
            "- **不规范说明**：初始证据引用尚无对应文件。\n"
            "![F-R29-0001 证据：第 88 页](evidence/F-R29-0001-p88.png)\n"
        )

    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("## Page 1\nreport", 1))
    monkeypatch.setattr(audit_workflow, "execute_audit", execute)

    async def submit(_prompt: str) -> str:
        raise AssertionError("the mocked workflow should not call the model bridge")

    result = await run_document_audit.audit_prepared(source_pdf, [], tmp_path / "out", submit)

    report = (tmp_path / "out" / "audit.md").read_text(encoding="utf-8")
    assert result["findings"][0]["evidence_verified"] is True
    assert "| F-R29-0001 | R29 | 成立 |" in report
    assert "delivery_evidence_incomplete" not in result["warnings"]


@pytest.mark.asyncio
async def test_failed_html_fallback_does_not_expose_stale_preview_but_keeps_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from _rules import load_rules

    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("report", 1))

    async def execute(*_args, **_kwargs):
        rows = "\n".join(
            f"| {rule_id} | 模块 | 检查项 | B | 通过 | 来源依据 |" for rule_id in load_rules().ids
        )
        return f"# 审核报告\n\n## 5. 检查覆盖表\n{rows}\n"

    def failed_delivery(_markdown: Path, _source_pdf: Path, output_docx: Path, **_kwargs) -> dict:
        output_docx.with_suffix(".html").write_text("stale preview", encoding="utf-8")
        return {"report_file": None, "report_docx": None, "report_format": "docx",
                "report_generated_at": None, "errors": ["render failed"],
                "evidence_errors": [], "findings": []}

    monkeypatch.setattr(audit_workflow, "execute_audit", execute)
    monkeypatch.setattr(audit_delivery, "deliver_report", failed_delivery)
    monkeypatch.setattr(run_document_audit.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=1))

    async def submit(_prompt: str) -> str:
        raise AssertionError("the mocked workflow should not call the model bridge")

    result = await run_document_audit.audit_prepared(
        tmp_path / "source.pdf", [], tmp_path / "out", submit,
    )

    assert Path(result["report_docx"]).is_file()
    assert result["report_html"] is None
    assert "HTML 预览不可用；可编辑 Word 报告已生成。" in result["warnings"]
    assert not (tmp_path / "out" / "audit-report.html").exists()


def test_delivery_gate_accepts_real_capture_path_shape(tmp_path: Path) -> None:
    report_dir = tmp_path / "report"
    evidence_dir = report_dir / "evidence"
    evidence_dir.mkdir(parents=True)
    report_docx = report_dir / "audit-report.docx"
    primary = evidence_dir / "F-021001.png"
    page_image = evidence_dir / "F-021001-p33.png"
    comparison_image = evidence_dir / "F-021001-compare1-p32.png"
    for path, color in ((primary, "red"), (page_image, "green"), (comparison_image, "blue")):
        Image.new("RGB", (8, 8), color).save(path, format="PNG")
    _write_test_docx(report_docx, [primary, page_image, comparison_image])
    result = {
        "report_file": str(report_docx), "report_docx": str(report_docx), "report_format": "docx",
        "report_generated_at": "2026-12-01T00:00:00+00:00", "errors": [], "evidence_errors": [],
        "findings": [{
            "id": "F-021001", "status": "captured", "image": str(primary),
            "images": [{"page": 33, "image": str(page_image),
                        "reference": "evidence/F-021001-p33.png"}],
            "comparison_images": [{"page": 32, "image": str(comparison_image),
                                   "reference": "evidence/F-021001-compare1-p32.png"}],
        }],
    }
    run_document_audit._validate_delivery_result(result, report_dir)


def test_delivery_gate_rejects_missing_comparison_image(tmp_path: Path) -> None:
    report_dir = tmp_path / "report"
    evidence_dir = report_dir / "evidence"
    evidence_dir.mkdir(parents=True)
    report_docx = report_dir / "audit-report.docx"
    primary = evidence_dir / "F-021003.png"
    comparison = evidence_dir / "F-021003-compare1-p52.png"
    Image.new("RGB", (8, 8), "red").save(primary, format="PNG")
    Image.new("RGB", (8, 8), "blue").save(comparison, format="PNG")
    _write_test_docx(report_docx, [primary, comparison])
    result = {
        "report_file": str(report_docx), "report_docx": str(report_docx), "report_format": "docx",
        "report_generated_at": "2026-12-01T00:00:00+00:00", "errors": [], "evidence_errors": [],
        "findings": [{
            "id": "F-021003", "status": "captured", "image": str(primary),
            "images": [{"page": 53, "image": str(primary), "reference": "evidence/F-021003.png"}],
            "comparison_images": [{"page": 52, "image": str(comparison),
                                   "reference": "evidence/../outside.png"}],
        }],
    }

    with pytest.raises(RuntimeError, match="comparison reference is missing or empty"):
        run_document_audit._validate_delivery_result(result, report_dir)


def test_material_manifest_matching_preserves_provenance_by_filename_and_hash() -> None:
    materials = [
        {"filename": "same.pdf", "sha256": "a", "kind": "supplement"},
        {"filename": "same.pdf", "sha256": "b", "kind": "supplement"},
    ]
    manifest = {"materials": [
        {"filename": "same.pdf", "sha256": "b", "source": "shared_standard",
         "standard_id": "S-B", "reference_id": "M02"},
        {"filename": "same.pdf", "sha256": "a", "source": "report_attachment",
         "attachment_id": "A-A", "reference_id": "M01"},
    ]}

    annotated = run_document_audit._apply_material_manifest(materials, manifest)

    assert [(item["source"], item.get("attachment_id"), item.get("standard_id"),
             item["reference_id"]) for item in annotated] == [
        ("report_attachment", "A-A", None, "M01"),
        ("shared_standard", None, "S-B", "M02"),
    ]
    assert run_document_audit._next_material_reference_id(annotated) == "M03"


def test_material_manifest_digest_mismatch_withholds_material_body() -> None:
    material = {"filename": "same.pdf", "sha256": "actual", "kind": "supplement",
                "content": "changed file content"}
    manifest = {"materials": [{
        "filename": "same.pdf", "sha256": "frozen", "source": "report_attachment",
        "attachment_id": "A-A", "reference_id": "M01",
    }]}

    [annotated] = run_document_audit._apply_material_manifest([material], manifest)

    assert annotated["read_error"] == "sha256_mismatch"
    assert annotated["expected_sha256"] == "frozen"
    assert annotated["source"] == "report_attachment"
    assert "changed file content" not in annotated["content"]


def test_material_manifest_none_preserves_legacy_cli_materials() -> None:
    materials = [{"filename": "legacy.xlsx", "content": "legacy content"}]
    assert run_document_audit._apply_material_manifest(materials, None) is materials


@pytest.mark.asyncio
async def test_unreadable_selected_attachment_is_kept_for_model_and_report_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from _rules import load_rules
    import audit_materials

    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("## Page 1\nreport", 1))

    def fail_read(_path):
        raise ValueError("encrypted document")

    monkeypatch.setattr(audit_materials, "read_material", fail_read)
    observed: dict[str, list[dict]] = {}

    async def execute(_report, materials, _count, _submit, _output, **_kwargs):
        observed["materials"] = materials
        rows = "\n".join(
            f"| {rule_id} | 模块 | 检查项 | A | {'待复核' if rule_id == 'R46' else '不适用'} | 输入状态 |"
            for rule_id in load_rules().ids
        )
        return f"# 报告\n\n## 5. 检查覆盖表\n{rows}\n"

    monkeypatch.setattr(audit_workflow, "execute_audit", execute)
    monkeypatch.setattr(audit_delivery, "deliver_report", _successful_delivery)

    async def submit(_prompt: str) -> str:
        return "unused"

    result = await run_document_audit.audit_prepared(
        Path("prepared.pdf"), [Path("missing-plan.pdf")], tmp_path, submit,
        material_manifest={"materials": [{
            "reference_id": "M02", "filename": "missing-plan.pdf", "kind": "supplement",
            "sha256": "", "source": "report_attachment", "attachment_id": "A9",
        }]},
    )

    item = observed["materials"][0]
    assert item["reference_id"] == "M02"
    assert item["source"] == "report_attachment" and item["attachment_id"] == "A9"
    assert item["read_error"] == "ValueError" and "unavailable" in item["content"]
    assert run_document_audit._next_material_reference_id(observed["materials"]) == "M03"
    assert result["report_docx"] == str(tmp_path / "audit-report.docx")


@pytest.mark.parametrize("bad_path_kind", ["escape", "empty"])
def test_delivery_gate_rejects_escaped_or_empty_evidence(
    tmp_path: Path, bad_path_kind: str,
) -> None:
    report_dir = tmp_path / "report"
    evidence_dir = report_dir / "evidence"
    evidence_dir.mkdir(parents=True)
    report_docx = report_dir / "audit-report.docx"
    primary = evidence_dir / "F-021002.png"
    bad_file = tmp_path / "external.png" if bad_path_kind == "escape" else evidence_dir / "empty.png"
    Image.new("RGB", (8, 8), "red").save(primary, format="PNG")
    bad_file.write_bytes(b"outside evidence") if bad_path_kind == "escape" else bad_file.write_bytes(b"")
    _write_test_docx(report_docx, [primary])
    result = {
        "report_file": str(report_docx), "report_docx": str(report_docx), "report_format": "docx",
        "report_generated_at": "2026-12-01T00:00:00+00:00", "errors": [], "evidence_errors": [],
        "findings": [{
            "id": "F-021002", "status": "captured", "image": str(primary),
            "images": [{"page": 33, "image": str(bad_file),
                        "reference": str(bad_file) if bad_path_kind == "escape" else "evidence/empty.png"}],
        }],
    }
    with pytest.raises(RuntimeError, match="delivery is incomplete"):
        run_document_audit._validate_delivery_result(result, report_dir)


@pytest.mark.asyncio
async def test_cli_records_stage_usage_and_explicit_token_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_document_audit, "prepare_report", lambda *_args: {"pdf": "prepared.pdf"})
    monkeypatch.setattr(run_document_audit, "configured_model", lambda *_args: {
        "model": "qwen-test", "max_tokens": 49152, "api_key": "secret", "base_url": "unused",
    })
    requests: list[tuple[str, int]] = []

    async def fake_request(_model, prompt, max_tokens):
        assert isinstance(prompt, str)
        requests.append((prompt, max_tokens))
        return "response", {"completion_tokens": len(requests)}

    monkeypatch.setattr(run_document_audit, "request_markdown", fake_request)

    async def fake_audit_prepared(_pdf, _materials, _out, submit, *, on_progress, **_kwargs):
        await submit("# 本次任务：识别报告项目目录")
        await submit("# 本次任务：一个项目的完整审核")
        await submit("# 本次任务：全局审核与汇总")

    monkeypatch.setattr(run_document_audit, "audit_prepared", fake_audit_prepared)
    args = argparse.Namespace(
        out=tmp_path, report=Path("report.pdf"), core_config=Path("config.json"),
        model_token_id=None, max_output_tokens=8192, materials=[], no_visual=True, visual_dpi=144,
    )
    await run_document_audit.run_cli(args)

    assert all(item[1] == 8192 for item in requests)
    usage = json.loads((tmp_path / "model-usage.json").read_text(encoding="utf-8"))
    assert [item["stage"] for item in usage["requests"]] == ["index", "project-review", "summary"]
    assert [item["usage"]["completion_tokens"] for item in usage["requests"]] == [1, 2, 3]
    assert all("image_identifiers" not in item for item in usage["requests"])
    assert "secret" not in (tmp_path / "model-usage.json").read_text(encoding="utf-8")


def test_incomplete_rule_container_cannot_be_published() -> None:
    md = "# 审核报告\n\n" + "\n".join(f"| R{i:02d} | 模块 | 检查项 | A | 通过 | 模型说明 |" for i in range(1, 47))
    assert validate_markdown(md) == md
    with pytest.raises(ValueError, match="R19"):
        validate_markdown(md.replace("| R19 |", "| missing |"))
    with pytest.raises(ValueError, match="R01"):
        validate_markdown(md.replace("| R01 | 模块 | 检查项 | A | 通过 |", "| R01 | 模块 | 检查项 | A | <结果> |"))
    with pytest.raises(ValueError, match="R01"):
        validate_markdown(md.replace("| R01 | 模块 | 检查项 | A | 通过 | 模型说明 |", "| R01 | 模块 | 检查项 | A | 通过 | |"))


@pytest.mark.parametrize("wrapped", [
    "说明文字\n\n# 报告\n\n| R01 | 模块 | 检查项 | A | 通过 | 依据 |",
    "```markdown\n# 报告\n\n| R01 | 模块 | 检查项 | A | 通过 | 依据 |\n```",
    "```md\n# 报告\n\n| R01 | 模块 | 检查项 | A | 通过 | 依据 |\n```",
    "```\n# 报告\n\n| R01 | 模块 | 检查项 | A | 通过 | 依据 |\n```",
    "~~~MD\n# 报告\n\n| R01 | 模块 | 检查项 | A | 通过 | 依据 |\n~~~",
    "````markdown\n# 报告\n\n| R01 | 模块 | 检查项 | A | 通过 | 依据 |\n````",
])
def test_markdown_container_accepts_preface_short_body_and_common_fences(wrapped: str) -> None:
    assert validate_markdown(wrapped, required_rule_ids=["R01"])


@pytest.mark.parametrize("status", ["待复核", "证据不足"])
def test_coverage_review_status_is_accepted_as_distinct_from_pass_or_not_applicable(status: str) -> None:
    markdown = (
        "# 审核报告\n\n## 5. 检查覆盖表\n"
        f"| R01 | 文件完整性 | 页码连续 | B | {status} | 当前只提供已脱敏的报告文本，相关视觉或原件材料在本轮输入中无法核实；该状态需要复核，不能据此当作通过或不适用。 |\n"
    )

    assert validate_markdown(markdown, required_rule_ids=["R01"]) == markdown.strip()
