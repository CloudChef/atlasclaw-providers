# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import audit_workflow  # noqa: E402
from _rules import load_rules  # noqa: E402
from audit_index import build_index_artifact, validate_index_artifact  # noqa: E402


def _report(page_count: int) -> str:
    return "\n\n".join(f"## Page {page}\nReport page {page}" for page in range(1, page_count + 1))


@pytest.mark.asyncio
async def test_short_index_artifact_keeps_exact_input_identity_and_raw_request(tmp_path: Path) -> None:
    response = json.dumps({"projects": [{"id": "P1", "title": "Project", "page_start": 1,
                                         "page_end": 1}]})
    prompts: list[str] = []

    async def submit(prompt: str) -> str:
        prompts.append(prompt)
        return response

    report_text = _report(1)
    ruleset = load_rules()
    artifact = await build_index_artifact(report_text, 1, submit, tmp_path, ruleset=ruleset)

    assert artifact.index == {"projects": [{"id": "P1", "title": "Project", "page_start": 1, "page_end": 1}]}
    assert artifact.matches_inputs(report_text, 1, ruleset)
    assert not artifact.matches_inputs(report_text + " changed", 1, ruleset)
    assert not artifact.matches_inputs(report_text, 2, ruleset)
    assert validate_index_artifact(artifact, report_text, 1, ruleset, tmp_path) == artifact.index
    changed_rules = load_rules()
    changed_rules.selection_mode = "authorized_documents"
    with pytest.raises(ValueError, match="ruleset"):
        validate_index_artifact(artifact, report_text, 1, changed_rules, tmp_path)
    assert len(prompts) == 1
    assert artifact.requests[0]["stage"] == "index"
    assert artifact.requests[0]["prompt_sha256"]
    assert artifact.requests[0]["response_sha256"]
    assert artifact.requests[0]["raw_response_file"].replace("\\", "/").startswith("index/")
    raw_path = tmp_path / artifact.requests[0]["raw_response_file"]
    assert raw_path.read_text(encoding="utf-8") == response
    stage = json.loads((tmp_path / "index" / "index-stage.json").read_text(encoding="utf-8"))
    assert stage["index"]["status"] == "complete"
    assert stage["index"]["input_identity"] == {
        "report_text_sha256": artifact.report_text_sha256,
        "page_count": 1,
        "ruleset_snapshot_sha256": artifact.ruleset_snapshot_sha256,
    }
    raw_path.write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="raw response hash"):
        validate_index_artifact(artifact, report_text, 1, ruleset, tmp_path)


@pytest.mark.asyncio
async def test_short_index_artifact_retries_invalid_response_and_preserves_both_raw_calls(
    tmp_path: Path,
) -> None:
    responses = iter(["not json", json.dumps({"projects": [], "no_projects_reason": "No projects"})])

    async def submit(_prompt: str) -> str:
        return next(responses)

    artifact = await build_index_artifact(_report(1), 1, submit, tmp_path, ruleset=load_rules())

    assert artifact.index == {"projects": [], "no_projects_reason": "No projects"}
    assert [item["stage"] for item in artifact.requests] == ["index", "index"]
    assert [item["status"] for item in artifact.index_manifest["attempts"]] == ["invalid_format", "complete"]
    assert [
        (tmp_path / item["raw_response_file"]).read_text(encoding="utf-8")
        for item in artifact.requests
    ] == ["not json", json.dumps({"projects": [], "no_projects_reason": "No projects"})]
    with pytest.raises(ValueError, match="report text"):
        validate_index_artifact(artifact, _report(1) + " changed", 1, load_rules(), tmp_path)


@pytest.mark.parametrize("first_failure", ["empty", "incomplete"])
@pytest.mark.asyncio
async def test_transport_retry_validates_each_raw_response_without_reusing_canonical_hash(
    tmp_path: Path, first_failure: str,
) -> None:
    response = json.dumps({"projects": [], "no_projects_reason": "No projects"})
    calls = 0

    class IncompleteResponseError(RuntimeError):
        code = "text_model_incomplete"

    async def submit(_prompt: str) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            if first_failure == "empty":
                return ""
            raise IncompleteResponseError("stream stopped before completion")
        return response

    report = _report(1)
    ruleset = load_rules()
    artifact = await build_index_artifact(report, 1, submit, tmp_path, ruleset=ruleset)

    assert calls == 2
    assert [request["status"] for request in artifact.requests] == ["failed", "received"]
    assert artifact.requests[0].get("error_code") == (
        "text_model_empty" if first_failure == "empty" else "text_model_incomplete"
    )
    if first_failure == "empty":
        assert (tmp_path / artifact.requests[0]["raw_response_file"]).read_bytes() == b""
    else:
        assert "raw_response_file" not in artifact.requests[0]
    assert validate_index_artifact(artifact, report, 1, ruleset, tmp_path) == artifact.index


@pytest.mark.asyncio
async def test_chunked_index_artifact_preserves_previous_response_identity_and_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    chunk_prompts: list[dict] = []

    def build_chunk(page_text, formal_pages, context_pages, page_count, chunk_index, chunk_count,
                    *, previous_scan_raw=None, ruleset=None):
        prompt = {"chunk": chunk_index, "formal_pages": formal_pages,
                  "context_pages": context_pages, "previous_scan_raw": previous_scan_raw}
        chunk_prompts.append(prompt)
        return json.dumps(prompt)

    def build_merge(scans, page_count, *, ruleset=None):
        return json.dumps({"merge": [scan["raw_response"] for scan in scans]})

    monkeypatch.setattr(audit_workflow, "_load_chunk_index_builders", lambda: (build_chunk, build_merge))
    calls: list[str] = []

    async def submit(prompt: str) -> str:
        payload = json.loads(prompt)
        if "chunk" in payload:
            chunk = payload["chunk"]
            calls.append(f"index-chunk:{chunk:03d}")
            if chunk == 1:
                body = {"segments": [{"id": "P", "title": "Project", "page_start": 1,
                                     "page_end": 32, "start_quote": "Report page 1"}],
                        "non_project_pages": []}
            else:
                body = {"segments": [{"id": "P", "title": "Project", "page_start": 33,
                                     "page_end": 33}], "non_project_pages": []}
            return json.dumps(body)
        calls.append("index-merge")
        return json.dumps({"projects": [{"id": "P", "title": "Project", "page_start": 1,
                                         "page_end": 33}]})

    artifact = await build_index_artifact(_report(33), 33, submit, tmp_path, ruleset=load_rules())

    assert calls == ["index-chunk:001", "index-chunk:002", "index-merge"]
    assert chunk_prompts[0]["previous_scan_raw"] is None
    assert chunk_prompts[1]["previous_scan_raw"] == json.dumps({
        "segments": [{"id": "P", "title": "Project", "page_start": 1,
                      "page_end": 32, "start_quote": "Report page 1"}],
        "non_project_pages": [],
    })
    assert [chunk["status"] for chunk in artifact.index_manifest["chunks"]] == ["complete", "complete"]
    assert [request["stage"] for request in artifact.requests] == calls
    assert validate_index_artifact(artifact, _report(33), 33, load_rules(), tmp_path) == artifact.index
    corrupted_manifest = json.loads(json.dumps(artifact.index_manifest))
    corrupted_manifest["chunks"][1]["formal_pages"] = [32, 33]
    with pytest.raises(ValueError, match="formal pages"):
        validate_index_artifact(
            replace(artifact, index_manifest=corrupted_manifest), _report(33), 33, load_rules(), tmp_path,
        )


@pytest.mark.asyncio
async def test_index_artifact_records_cancellation_and_reraises(tmp_path: Path) -> None:
    async def submit(_prompt: str) -> str:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await build_index_artifact(_report(1), 1, submit, tmp_path, ruleset=load_rules())

    stage = json.loads((tmp_path / "index" / "index-stage.json").read_text(encoding="utf-8"))
    assert stage["index"]["status"] == "cancelled"
    assert stage["requests"][0]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_local_toc_fast_path_parses_long_bilingual_and_wrapped_toc_with_zero_llm_calls(
    tmp_path: Path,
) -> None:
    pages: list[str] = []
    pages.append("## Page 1\n检测报告 封面")
    pages.append(
        "## Page 2\n"
        "目录Catalogue\n"
        "1. 来样照片             Samples as-received....................................................3\n"
        "2. 结论汇总&试验项目信息   Conclusion summary&Test item information.............................4\n"
        "       6.1 检测项目   Test Item: K-01 高低温存储   High/low temperature storage\n"
        "       .........................................................................................6\n"
        "       6.2 检测项目   Test Item: K-02 温度阶梯试验   Temperature step test......................25\n"
        "       6.3 检测项目   Test Item: M-01 自由跌落   Free fall......................................45\n"
        "7. 检测报告声明Test reports statement：.........................................................60\n"
    )
    pages.append("## Page 3\n1. 来样照片 Samples as-received")
    pages.append("## Page 4\n2. 结论汇总&试验项目信息 Conclusion summary")
    pages.append("## Page 5\n结论汇总续页")
    for pno in range(6, 25):
        head = "6.1 检测项目 Test Item: K-01 高低温存储 High/low temperature storage\n检测结果 样品编号" if pno == 6 else f"6.1 正文第 {pno} 页"
        pages.append(f"## Page {pno}\n{head}")
    for pno in range(25, 45):
        head = "6.2 检测项目 Test Item: K-02 温度阶梯试验 Temperature step test\n检测结果 样品编号" if pno == 25 else f"6.2 正文第 {pno} 页"
        pages.append(f"## Page {pno}\n{head}")
    for pno in range(45, 60):
        head = "6.3 检测项目 Test Item: M-01 自由跌落 Free fall\n检测结果 样品编号" if pno == 45 else f"6.3 正文第 {pno} 页"
        pages.append(f"## Page {pno}\n{head}")
    pages.append("## Page 60\n7. 检测报告声明Test reports statement")

    report = "\n\n".join(pages)
    llm_calls = 0

    async def fail_if_called(_prompt: str) -> str:
        nonlocal llm_calls
        llm_calls += 1
        raise AssertionError("LLM should not be called when verified local TOC succeeds")

    ruleset = load_rules()
    artifact = await build_index_artifact(report, 60, fail_if_called, tmp_path, ruleset=ruleset)

    assert llm_calls == 0
    assert artifact.index_manifest["mode"] == "local_toc_fast_path"
    assert artifact.index == {
        "projects": [
            {"id": "6.1", "title": "K-01 高低温存储 High/low temperature storage", "page_start": 6, "page_end": 24},
            {"id": "6.2", "title": "K-02 温度阶梯试验 Temperature step test", "page_start": 25, "page_end": 44},
            {"id": "6.3", "title": "M-01 自由跌落 Free fall", "page_start": 45, "page_end": 59},
        ]
    }
    assert validate_index_artifact(artifact, report, 60, ruleset, tmp_path) == artifact.index


def test_toc_anchored_skeleton_stays_compact_on_large_reports() -> None:
    import audit_index

    page_map = {1: "## Page 1\n封面"}
    page_map[2] = (
        "## Page 2\n目录\n"
        "1. 章节甲........................................5\n"
        "2. 章节乙........................................200\n"
        "3. 声明..........................................400\n"
    )
    for pno in range(3, 401):
        extra = "1. 章节甲 正文" if pno == 5 else ("2. 章节乙 正文" if pno == 200 else ("3. 声明" if pno == 400 else "数据行 " * 30))
        page_map[pno] = f"## Page {pno}\n{extra}\n" + ("附注内容\n" * 15)

    tocs = audit_index.detect_toc_pages(page_map, 400)
    assert tocs == [2]
    compact = audit_index.build_toc_anchored_skeleton(page_map, 400, tocs)
    assert len(compact) <= 28000
    assert "章节甲" in compact and "章节乙" in compact
