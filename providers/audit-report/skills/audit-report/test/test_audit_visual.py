# -*- coding: utf-8 -*-
"""Visual review pipeline: page grouping, rendering and response validation."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pymupdf
import pytest

SKILL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import audit_visual  # noqa: E402


@pytest.mark.asyncio
async def test_transcribe_material_images_sends_original_bytes_and_provenance(tmp_path: Path) -> None:
    image_path = tmp_path / "rule.png"
    image_path.write_bytes(b"original embedded image bytes")
    calls: list[tuple[str, list[dict]]] = []

    async def submit(prompt: str, images: list[dict]) -> str:
        calls.append((prompt, images))
        return "Image transcription: red formula marker at M01:rules.xlsx:Sheet1!C4."

    result = await audit_visual.transcribe_material_images(
        [{"path": str(image_path), "sheet": "Sheet1", "cell": "C4", "media_type": "image/png",
          "identifier": "M01:rules.xlsx:Sheet1!C4"}],
        submit,
        tmp_path / "material-visual",
    )

    assert "Sheet1!C4" in calls[0][0]
    assert calls[0][1][0]["data"] == b"original embedded image bytes"
    assert calls[0][1][0]["identifier"] == "M01:rules.xlsx:Sheet1!C4"
    assert result == "Image transcription: red formula marker at M01:rules.xlsx:Sheet1!C4."
    manifest = json.loads((tmp_path / "material-visual" / "material-visual.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "complete"
    assert manifest["images"][0]["identifier"] == "M01:rules.xlsx:Sheet1!C4"
    assert manifest["images"][0]["sha256"]
    assert manifest["response_sha256"]


@pytest.mark.asyncio
async def test_missing_material_image_writes_safe_preparation_manifest(tmp_path: Path) -> None:
    output_dir = tmp_path / "material-visual"
    called = False

    async def submit(_prompt: str, _images: list[dict]) -> str:
        nonlocal called
        called = True
        return "unused"

    with pytest.raises(ValueError):
        await audit_visual.transcribe_material_images(
            [{"path": str(tmp_path / "private-missing.png"), "identifier": "M01:Sheet1!C4"}],
            submit, output_dir,
        )

    manifest = json.loads((output_dir / "material-visual.json").read_text(encoding="utf-8"))
    assert not called
    assert manifest["status"] == "failed"
    assert manifest["images"][0]["identifier"] == "M01:Sheet1!C4"
    assert manifest["diagnostics"]["stage"] == "preparation"
    assert manifest["diagnostics"]["code"] == "material_image_missing"
    assert str(tmp_path) not in json.dumps(manifest)


@pytest.mark.asyncio
async def test_invalid_pdf_writes_visual_preparation_manifest(tmp_path: Path) -> None:
    pdf_path = tmp_path / "private-report.pdf"
    pdf_path.write_bytes(b"not a PDF")
    called = False

    async def submit(_prompt: str, _images: list[dict]) -> str:
        nonlocal called
        called = True
        return "unused"

    with pytest.raises(Exception):
        await audit_visual.inspect_report(pdf_path, "", submit, tmp_path / "visual")

    manifest = json.loads((tmp_path / "visual" / "visual.json").read_text(encoding="utf-8"))
    assert not called
    assert manifest["status"] == "failed"
    assert manifest["diagnostics"]["stage"] == "preparation"
    assert manifest["diagnostics"]["code"] == "visual_pdf_invalid"
    assert manifest["diagnostics"]["source"] == "private-report.pdf"


@pytest.mark.asyncio
async def test_missing_page_markers_are_recorded_before_model_call(tmp_path: Path) -> None:
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 2)
    called = False

    async def submit(_prompt: str, _images: list[dict]) -> str:
        nonlocal called
        called = True
        return "unused"

    with pytest.raises(ValueError):
        await audit_visual.inspect_report(pdf_path, "## Page 1\nOnly page one.", submit, tmp_path / "visual")

    manifest = json.loads((tmp_path / "visual" / "visual.json").read_text(encoding="utf-8"))
    assert not called
    assert manifest["status"] == "failed"
    assert manifest["diagnostics"]["stage"] == "preparation"
    assert manifest["diagnostics"]["code"] == "visual_page_markers_invalid"
    assert manifest["diagnostics"]["validation"]["missing_pages"] == [2]


@pytest.mark.asyncio
async def test_preparation_diagnostics_retain_all_pages_for_large_reports(tmp_path: Path) -> None:
    pdf_path = tmp_path / "large-report.pdf"
    _pdf(pdf_path, 300)

    async def submit(_prompt: str, _images: list[dict]) -> str:
        pytest.fail("page marker validation must happen before model submission")

    with pytest.raises(ValueError):
        await audit_visual.inspect_report(pdf_path, "## Page 1\nPage one", submit, tmp_path / "visual")

    manifest = json.loads((tmp_path / "visual" / "visual.json").read_text(encoding="utf-8"))
    validation = manifest["diagnostics"]["validation"]
    assert len(validation["expected_pages"]) == 300
    assert validation["expected_pages"][-1] == 300
    assert validation["missing_pages"][-1] == 300
    assert validation["missing_page_count"] == 299


def test_recovery_marks_only_unfinished_protocol_groups_interrupted(tmp_path: Path) -> None:
    manifest = {
        "status": "running", "writer_lock_protocol": audit_visual.WRITER_LOCK_PROTOCOL,
        "pages": [
            {"page": 1, "group": 1, "status": "complete"},
            {"page": 2, "group": 2, "status": "running"},
        ],
        "groups": [
            {"group": 1, "pages": [1], "status": "complete", "response_sha256": "a" * 64},
            {"group": 2, "pages": [2], "status": "running", "attempts": [{"status": "running"}]},
        ],
        "errors": [],
    }
    (tmp_path / "visual.json").write_text(json.dumps(manifest), encoding="utf-8")

    with audit_visual._visual_writer_lock(tmp_path):
        assert audit_visual._recover_interrupted_visual_attempt(tmp_path)

    recovered = json.loads((tmp_path / "visual.json").read_text(encoding="utf-8"))
    assert recovered["status"] == "failed"
    assert recovered["groups"][0]["response_sha256"] == "a" * 64
    assert recovered["groups"][0]["status"] == "complete"
    assert recovered["groups"][1]["status"] == "interrupted"
    assert recovered["groups"][1]["attempts"][0]["status"] == "interrupted"
    assert recovered["pages"][1]["status"] == "interrupted"


@pytest.mark.asyncio
async def test_material_image_core_failure_persists_safe_diagnostics(tmp_path: Path) -> None:
    image_path = tmp_path / "rule.png"
    image_path.write_bytes(b"source image")
    output_dir = tmp_path / "material-visual"

    class ProviderHttpRuntimeError(RuntimeError):
        diagnostics = {
            "status": 502, "code": "visual_output_invalid", "cause_category": "empty_text",
            "exception_chain": ["ProviderHttpRuntimeError", "AgentValidationError"],
            "response_metadata": {"upstream_status": 429, "x-request-id": "request-429"},
        }

    async def submit(_prompt: str, _payload: list[dict]) -> str:
        raise ProviderHttpRuntimeError("PRIVATE RESPONSE BODY")

    with pytest.raises(ProviderHttpRuntimeError):
        await audit_visual.transcribe_material_images(
            [{"path": str(image_path), "identifier": "M01:rules.xlsx:Sheet1!C4"}], submit, output_dir,
        )

    manifest = json.loads((output_dir / "material-visual.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    assert manifest["images"][0]["identifier"] == "M01:rules.xlsx:Sheet1!C4"
    assert manifest["images"][0]["sha256"]
    assert manifest["diagnostics"]["category"] == "empty_text"
    assert manifest["diagnostics"]["causes"][0]["exception_chain"] == [
        "ProviderHttpRuntimeError", "AgentValidationError",
    ]
    assert manifest["diagnostics"]["response_metadata"]["upstream_status"] == 429
    assert "PRIVATE" not in json.dumps(manifest)
    assert not (output_dir / "material-images.md").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(("response", "category"), [
    ("", "empty_text"), ("No source identifier was included.", "missing_identifiers"),
])
async def test_invalid_material_transcription_keeps_raw_private_but_is_not_promoted(
    tmp_path: Path, response: str, category: str,
) -> None:
    image_path = tmp_path / "rule.png"
    image_path.write_bytes(b"source image")
    output_dir = tmp_path / "material-visual"

    async def submit(_prompt: str, _payload: list[dict]) -> str:
        return response

    with pytest.raises(ValueError):
        await audit_visual.transcribe_material_images(
            [{"path": str(image_path), "identifier": "M01:rules.xlsx:Sheet1!C4"}], submit, output_dir,
        )

    manifest = json.loads((output_dir / "material-visual.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    assert manifest["attempts"][0]["status"] == "invalid_format"
    assert manifest["attempts"][0]["diagnostics"]["category"] == category
    assert (output_dir / "material-images-raw.md").read_text(encoding="utf-8") == response
    assert not (output_dir / "material-images.md").exists()


@pytest.mark.asyncio
async def test_material_image_cancellation_is_recorded(tmp_path: Path) -> None:
    image_path = tmp_path / "rule.png"
    image_path.write_bytes(b"source image")
    output_dir = tmp_path / "material-visual"
    started = asyncio.Event()

    async def submit(_prompt: str, _payload: list[dict]) -> str:
        started.set()
        await asyncio.Event().wait()
        return "unreachable"

    task = asyncio.create_task(audit_visual.transcribe_material_images(
        [{"path": str(image_path), "identifier": "M01:rules.xlsx:Sheet1!C4"}], submit, output_dir,
    ))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    manifest = json.loads((output_dir / "material-visual.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "cancelled"
    assert manifest["attempts"][0]["status"] == "cancelled"
    assert manifest["images"][0]["identifier"] == "M01:rules.xlsx:Sheet1!C4"


def _pdf(path: Path, page_count: int) -> None:
    with pymupdf.open() as pdf:
        for number in range(1, page_count + 1):
            page = pdf.new_page()
            page.insert_text((40, 60), f"Synthetic page {number}")
        pdf.save(path)


def _report(page_count: int) -> str:
    return "\n\n".join(
        f"## Page {number}\n\nSynthetic text for page {number}"
        for number in range(1, page_count + 1)
    )


@pytest.mark.asyncio
async def test_inspect_report_renders_each_page_and_validates_headings(tmp_path, monkeypatch):
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 3)
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_args, **_kwargs: "visual prompt")

    async def submit(prompt: str, images: list[dict]) -> str:
        assert prompt == "visual prompt"
        assert all(image["data"].startswith(b"\x89PNG\r\n\x1a\n") for image in images)
        assert all(image["media_type"] == "image/png" for image in images)
        return "\n\n".join(f"### Page {image['page']}\nObservation {image['page']}." for image in images)

    reviews = await audit_visual.inspect_report(pdf_path, _report(3), submit, tmp_path)

    assert len(reviews) == 1
    assert reviews[0]["pages"] == [1, 2, 3]
    assert reviews[0]["context_pages"] == []
    manifest = json.loads((tmp_path / "visual.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "complete"
    assert manifest["render_dpi"] == audit_visual.RENDER_DPI
    assert all(page["status"] == "complete" for page in manifest["pages"])
    assert len(manifest["groups"][0]["images"]) == 3
    assert (tmp_path / "visual" / "001-raw.md").is_file()


@pytest.mark.asyncio
async def test_inspect_report_fails_when_response_misses_a_page(tmp_path, monkeypatch):
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 2)
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_args, **_kwargs: "visual prompt")

    async def submit(_prompt: str, _images: list[dict]) -> str:
        return "### Page 1\nOnly one page"

    with pytest.raises(RuntimeError):
        await audit_visual.inspect_report(pdf_path, _report(2), submit, tmp_path)
    manifest = json.loads((tmp_path / "visual.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    for attempt in manifest["groups"][0]["attempts"]:
        assert attempt["diagnostics"]["category"] == "agent_validation"
        assert attempt["diagnostics"]["code"] == "visual_page_headings_mismatch"
        assert attempt["diagnostics"]["validation"]["expected_pages"] == [1, 2]
        assert attempt["diagnostics"]["validation"]["actual_headings"] == [1]
        assert attempt["diagnostics"]["validation"]["missing_pages"] == [2]
        assert attempt["diagnostics"]["validation"]["duplicate_pages"] == []
        assert attempt["diagnostics"]["validation"]["unexpected_pages"] == []
    assert manifest["groups"][0]["diagnostics"]["validation"]["missing_pages"] == [2]


def test_visual_validation_reports_duplicate_and_unexpected_page_headings() -> None:
    with pytest.raises(audit_visual._VisualValidationError) as raised:
        audit_visual._validate_response("### Page 1\nA\n### Page 1\nB\n### Page 3\nC", [1, 2], [])

    assert raised.value.diagnostics["code"] == "visual_page_headings_mismatch"
    assert raised.value.diagnostics["validation"]["missing_pages"] == [2]
    assert raised.value.diagnostics["validation"]["duplicate_pages"] == [1]
    assert raised.value.diagnostics["validation"]["unexpected_pages"] == [3]


@pytest.mark.parametrize("category", ["http", "incomplete", "retry_exhausted", "model_error"])
def test_core_diagnostic_categories_and_response_metadata_are_preserved(category: str) -> None:
    class ProviderHttpRuntimeError(RuntimeError):
        diagnostics = {
            "status": 502, "code": "visual_call_failed", "cause_category": category,
            "response_metadata": {
                "upstream_status": 429, "x-request-id": "request-429",
                "response_summaries": [{
                    "state": "interrupted", "finish_reason": "error",
                    "part_types": ["ThinkingPart"], "text_lengths": [120, 0],
                }],
            },
        }

    diagnostic = audit_visual._safe_diagnostics(ProviderHttpRuntimeError("secret body"))
    assert diagnostic["category"] == category
    assert diagnostic["status"] == 502
    assert diagnostic["response_metadata"]["upstream_status"] == 429
    assert diagnostic["response_metadata"]["response_summaries"][0]["state"] == "interrupted"
    assert "secret body" not in json.dumps(diagnostic)


@pytest.mark.asyncio
async def test_visual_format_retry_carries_the_previous_observation(tmp_path, monkeypatch):
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 2)
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_args, **_kwargs: "visual prompt")
    prompts: list[str] = []
    responses = [
        "### Page 1\nOriginal observed label and evidence.",
        "### Page 1\nOriginal observed label and evidence.\n\n### Page 2\nSecond page observation.",
    ]

    async def submit(prompt: str, _images: list[dict]) -> str:
        prompts.append(prompt)
        return responses.pop(0)

    await audit_visual.inspect_report(pdf_path, _report(2), submit, tmp_path)

    assert len(prompts) == 2
    assert "Original observed label and evidence." in prompts[1]


@pytest.mark.asyncio
async def test_failed_attempt_keeps_valid_completed_groups_loadable(tmp_path, monkeypatch):
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 9)
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_args, **_kwargs: "visual prompt")

    async def submit(_prompt: str, images: list[dict]) -> str:
        if images[0]["page"] == 1:
            raise TimeoutError("upstream secret response body")
        return "### Page 9\nPage 9 is visually legible."

    with pytest.raises(RuntimeError):
        await audit_visual.inspect_report(pdf_path, _report(9), submit, tmp_path)

    manifest = json.loads((tmp_path / "visual.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    results = audit_visual.load_completed_visual_results(tmp_path)
    assert [result["pages"] for result in results] == [[9]]
    assert results[0]["group"] == 2
    assert results[0]["markdown"].replace("\r\n", "\n") == "### Page 9\nPage 9 is visually legible."
    serialized = json.dumps(manifest)
    assert "upstream secret response body" not in serialized
    assert manifest["groups"][0]["diagnostics"]["category"] == "timeout"


@pytest.mark.asyncio
async def test_visual_diagnostics_keep_safe_status_and_cause_without_exception_secrets(tmp_path, monkeypatch):
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 1)
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_args, **_kwargs: "visual prompt")

    class UpstreamFailure(RuntimeError):
        diagnostics = {
            "code": "gateway_timeout", "status": 504, "body": "PRIVATE RESPONSE BODY",
            "cause_category": "upstream_http_error", "exception_chain": ["RateLimitError", "RuntimeError"],
            "response_metadata": {
                "upstream_status": 429, "x-request-id": "req-1234", "retry-after": "2",
                "failed_attempt_count": 2,
                "response_summaries": [{
                    "state": "incomplete", "finish_reason": "length", "part_types": ["TextPart"],
                    "text_lengths": [412, 210],
                    "model_name": "provider/model-v2", "provider_name": "provider",
                    "provider_response_id": "resp-1234", "prompt": "PRIVATE PROMPT",
                }],
            },
        }

    async def submit(_prompt: str, _images: list[dict]) -> str:
        try:
            raise RuntimeError("PRIVATE CAUSE BODY")
        except RuntimeError as cause:
            raise UpstreamFailure("PRIVATE ERROR BODY") from cause

    with pytest.raises(RuntimeError):
        await audit_visual.inspect_report(pdf_path, _report(1), submit, tmp_path)

    manifest = json.loads((tmp_path / "visual.json").read_text(encoding="utf-8"))
    diagnostic = manifest["errors"][0]["diagnostics"]
    assert diagnostic["status"] == 504
    assert diagnostic["code"] == "gateway_timeout"
    assert diagnostic["causes"][0]["cause_category"] == "upstream_http_error"
    assert diagnostic["causes"][0]["exception_chain"] == ["RateLimitError", "RuntimeError"]
    assert diagnostic["causes"][1]["type"] == "RuntimeError"
    assert diagnostic["response_metadata"]["failed_attempt_count"] == 2
    assert diagnostic["response_metadata"]["upstream_status"] == 429
    assert diagnostic["response_metadata"]["x-request-id"] == "req-1234"
    assert diagnostic["response_metadata"]["retry-after"] == "2"
    assert diagnostic["response_metadata"]["response_summaries"][0]["text_lengths"] == [412, 210]
    serialized = json.dumps(manifest)
    assert "PRIVATE" not in serialized
    assert "RESPONSE BODY" not in serialized


@pytest.mark.asyncio
async def test_core_empty_text_category_is_not_hidden_by_wrapper_502(tmp_path, monkeypatch):
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 1)
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_args, **_kwargs: "visual prompt")

    class ProviderHttpRuntimeError(RuntimeError):
        diagnostics = {
            "status": 502, "code": "visual_output_invalid", "cause_category": "empty_text",
            "exception_chain": ["ProviderHttpRuntimeError", "AgentValidationError"],
            "response_metadata": {"upstream_status": 429, "x-request-id": "request-429"},
        }

    async def submit(_prompt: str, _images: list[dict]) -> str:
        raise ProviderHttpRuntimeError("unsafe body")

    with pytest.raises(RuntimeError):
        await audit_visual.inspect_report(pdf_path, _report(1), submit, tmp_path)

    manifest = json.loads((tmp_path / "visual.json").read_text(encoding="utf-8"))
    diagnostic = manifest["errors"][0]["diagnostics"]
    assert diagnostic["category"] == "empty_text"
    assert diagnostic["status"] == 502
    assert diagnostic["response_metadata"]["upstream_status"] == 429


@pytest.mark.asyncio
async def test_partial_retry_reuses_only_identity_bound_completed_group(tmp_path, monkeypatch):
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 9)
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_args, **_kwargs: "visual prompt")
    identity = lambda: "authorized actual model identity"

    class IdentifiedResponse(str):
        cache_identity = "authorized actual model identity"

    async def first_submit(_prompt: str, images: list[dict]) -> str:
        if images[0]["page"] == 1:
            raise TimeoutError("secret")
        return IdentifiedResponse("### Page 9\nPage 9 is visually legible.")

    with pytest.raises(RuntimeError):
        await audit_visual.inspect_report(
            pdf_path, _report(9), first_submit, tmp_path / "first",
            visual_cache_identity=identity, visual_cache_context="wrapper-v1",
        )

    submitted_pages: list[int] = []

    async def retry_submit(_prompt: str, images: list[dict]) -> str:
        submitted_pages.extend(image["page"] for image in images)
        return IdentifiedResponse("\n\n".join(
            f"### Page {page}\nPage {page} is visually legible." for page in range(1, 9)
        ))

    results = await audit_visual.inspect_report(
        pdf_path, _report(9), retry_submit, tmp_path / "retry",
        visual_cache_dir=tmp_path / "first",
        visual_cache_identity=identity, visual_cache_context="wrapper-v1",
    )
    assert submitted_pages == list(range(1, 9))
    assert [result["pages"] for result in results] == [list(range(1, 9)), [9]]
    assert results[1]["reused"] is True
    assert results[1]["group"] == 2

    third_attempt_submissions: list[int] = []

    async def should_not_submit(_prompt: str, images: list[dict]) -> str:
        third_attempt_submissions.extend(image["page"] for image in images)
        return "unexpected submission"

    third_results = await audit_visual.inspect_report(
        pdf_path, _report(9), should_not_submit, tmp_path / "third",
        visual_cache_dir=tmp_path / "retry",
        visual_cache_identity=identity, visual_cache_context="wrapper-v1",
    )
    assert third_attempt_submissions == []
    assert [result["reused"] for result in third_results] == [True, True]
    assert [result["group"] for result in third_results] == [1, 2]


@pytest.mark.asyncio
async def test_retry_response_without_identity_clears_prior_attempt_identity(tmp_path, monkeypatch):
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 1)
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_args, **_kwargs: "visual prompt")

    class IdentifiedResponse(str):
        cache_identity = "model-1"

    responses = [IdentifiedResponse("### Page 2\nWrong page."), "### Page 1\nCorrect page."]

    async def initial_submit(_prompt: str, _images: list[dict]) -> str:
        return responses.pop(0)

    await audit_visual.inspect_report(
        pdf_path, _report(1), initial_submit, tmp_path / "corrected",
        visual_cache_identity=lambda: "model-1", visual_cache_context="context-v1",
    )
    manifest = json.loads((tmp_path / "corrected" / "visual.json").read_text(encoding="utf-8"))
    assert manifest["groups"][0]["cache_identity"] is None

    submissions = 0

    async def retry_submit(_prompt: str, _images: list[dict]) -> str:
        nonlocal submissions
        submissions += 1
        return "### Page 1\nNew review."

    await audit_visual.inspect_report(
        pdf_path, _report(1), retry_submit, tmp_path / "retry",
        visual_cache_dir=tmp_path / "corrected",
        visual_cache_identity=lambda: "model-1", visual_cache_context="context-v1",
    )
    assert submissions == 1


@pytest.mark.asyncio
async def test_partial_cache_identity_and_context_mismatch_force_submission(tmp_path, monkeypatch):
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 1)
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_args, **_kwargs: "visual prompt")
    identity_value = "model-1"
    calls = 0

    class IdentifiedResponse(str):
        def __new__(cls, value: str, cache_identity: str):
            result = super().__new__(cls, value)
            result.cache_identity = cache_identity
            return result

    async def identity() -> str:
        return identity_value

    async def submit(_prompt: str, _images: list[dict]) -> str:
        nonlocal calls
        calls += 1
        return IdentifiedResponse("### Page 1\nPage 1 is visually legible.", identity_value)

    await audit_visual.inspect_report(
        pdf_path, _report(1), submit, tmp_path / "initial",
        visual_cache_identity=identity, visual_cache_context="context-1",
    )

    identity_value = "model-2"
    changed_identity = await audit_visual.inspect_report(
        pdf_path, _report(1), submit, tmp_path / "changed-identity",
        visual_cache_dir=tmp_path / "initial",
        visual_cache_identity=identity, visual_cache_context="context-1",
    )
    assert calls == 2
    assert changed_identity[0]["reused"] is False

    changed_context = await audit_visual.inspect_report(
        pdf_path, _report(1), submit, tmp_path / "changed-context",
        visual_cache_dir=tmp_path / "changed-identity",
        visual_cache_identity=identity, visual_cache_context="context-2",
    )
    assert calls == 3
    assert changed_context[0]["reused"] is False


@pytest.mark.asyncio
async def test_cancellation_preserves_complete_group_results(tmp_path, monkeypatch):
    pdf_path = tmp_path / "synthetic.pdf"
    _pdf(pdf_path, 9)
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_args, **_kwargs: "visual prompt")
    first_group_done = asyncio.Event()
    second_group_started = asyncio.Event()

    async def submit(_prompt: str, images: list[dict]) -> str:
        if images[0]["page"] == 1:
            return "\n\n".join(f"### Page {page}\nPage {page} is visually legible."
                                  for page in range(1, 9))
        second_group_started.set()
        await asyncio.Event().wait()
        return "### Page 9\nNever returned."

    async def progress(update: dict) -> None:
        if update["completed"] == 1:
            first_group_done.set()

    task = asyncio.create_task(audit_visual.inspect_report(
        pdf_path, _report(9), submit, tmp_path, on_progress=progress,
    ))
    await first_group_done.wait()
    await second_group_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    manifest = json.loads((tmp_path / "visual.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "cancelled"
    assert manifest["groups"][0]["status"] == "complete"
    assert manifest["groups"][1]["status"] == "cancelled"
    assert [result["pages"] for result in audit_visual.load_completed_visual_results(tmp_path)] == [
        list(range(1, 9)),
    ]
    assert manifest["errors"][0]["status"] == "cancelled"


def test_completed_result_loader_rejects_hashless_tampered_and_traversing_groups(tmp_path):
    response = "### Page 1\nPage 1 is visually legible."
    response_path = tmp_path / "safe.md"
    response_path.write_text(response, encoding="utf-8")
    response_sha256 = __import__("hashlib").sha256(response_path.read_bytes()).hexdigest()
    manifest = {
        "status": "failed", "page_count": 1, "group_size": audit_visual.GROUP_SIZE,
        "pages": [{"page": 1, "group": 1, "status": "complete"}],
        "groups": [{"group": 1, "pages": [1], "context_pages": [], "status": "complete",
                    "completed_response_file": "safe.md",
                    "response_sha256": response_sha256}],
    }
    manifest_path = tmp_path / "visual.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert len(audit_visual.load_completed_visual_results(tmp_path)) == 1

    manifest["groups"].append(dict(manifest["groups"][0]))
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert audit_visual.load_completed_visual_results(tmp_path) == []
    manifest["groups"].pop()

    manifest["groups"][0].pop("response_sha256")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert audit_visual.load_completed_visual_results(tmp_path) == []

    manifest["groups"][0]["response_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert audit_visual.load_completed_visual_results(tmp_path) == []

    manifest["groups"][0]["response_sha256"] = response_sha256
    response_path.write_text("### Page 2\nWrong page.", encoding="utf-8")
    manifest["groups"][0]["response_sha256"] = __import__("hashlib").sha256(
        response_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert audit_visual.load_completed_visual_results(tmp_path) == []

    manifest["groups"][0].update(response_sha256=response_sha256,
                                  completed_response_file="../outside.md")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert audit_visual.load_completed_visual_results(tmp_path) == []
