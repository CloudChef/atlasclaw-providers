# -*- coding: utf-8 -*-
"""Regression tests for short-report audit latency optimizations and 0/1/multi-project routing."""
from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PIL import Image
import pymupdf
import pytest

PROVIDER_ROOT = Path(__file__).resolve().parents[1]
API_DIR = PROVIDER_ROOT / "api"
SCRIPTS_DIR = PROVIDER_ROOT / "skills" / "audit-report" / "scripts"
for _p in (str(API_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import audit_service  # noqa: E402
import audit_visual  # noqa: E402
import audit_workflow  # noqa: E402
import handlers  # noqa: E402
import run_document_audit  # noqa: E402


def _make_photo_bytes(width: int = 240, height: int = 180) -> bytes:
    """Create a non-solid multi-color test photo PNG."""
    img = Image.new("RGB", (width, height))
    px = img.load()
    for y in range(height):
        for x in range(width):
            px[x, y] = ((x * 7) % 256, (y * 11) % 256, ((x + y) * 5) % 256)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_solid_black_bytes(width: int = 180, height: int = 60) -> bytes:
    """Create a pure black desensitization redaction patch."""
    img = Image.new("RGB", (width, height), (0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _build_seven_page_report_pdf(
    pdf_path: Path,
    *,
    include_test_photo_on_page_5: bool,
    include_vector_chart_on_page_6: bool,
) -> str:
    """Build a 7-page desensitized PDF (cover + summary + project + back cover)."""
    black_patch = _make_solid_black_bytes()
    header_logo = _make_photo_bytes(64, 48)
    test_photo = _make_photo_bytes(320, 240)

    with pymupdf.open() as pdf:
        for pno in range(1, 8):
            page = pdf.new_page(width=595, height=842)
            # Recurring small header logo across all 7 pages (top margin y1 <= 80)
            page.insert_image(pymupdf.Rect(36, 24, 92, 62), stream=header_logo)
            if pno == 1:
                # Desensitized cover black box over customer logo/name
                page.insert_image(pymupdf.Rect(60, 120, 240, 175), stream=black_patch)
                page.insert_text((60, 220), "检测报告 GDTSQ2602143A01C 封面")
            elif pno == 5 and include_test_photo_on_page_5:
                page.insert_text((60, 110), "3.1 燃烧特性试验前后样品照片")
                page.insert_image(pymupdf.Rect(80, 150, 420, 410), stream=test_photo)
            elif pno == 6 and include_vector_chart_on_page_6:
                page.insert_text((60, 110), "3.1 试验温度-时间曲线图")
                shape = page.new_shape()
                for idx in range(30):
                    x0 = 80 + idx * 12
                    y0 = 350 - (idx % 5) * 18
                    x1 = x0 + 12
                    y1 = 350 - ((idx + 1) % 7) * 22
                    shape.draw_line((x0, y0), (x1, y1))
                shape.finish(color=(0.1, 0.3, 0.8), width=1.2)
                shape.commit()
            # Pure text & simple orthogonal table grid lines + fill-only diagonal background watermark curves
            else:
                page.insert_text((60, 120), f"第 {pno} 页 纯文字与表格记录内容，无试验照片。")
                # Simulate Word template gray fill-only diagonal watermark curves (`color=None`, `fill=(0.75, 0.75, 0.75)`)
                wm = page.new_shape()
                for w_idx in range(32):
                    wm.draw_bezier(
                        (120 + w_idx * 4, 520 - w_idx * 5),
                        (128 + w_idx * 4, 512 - w_idx * 5),
                        (134 + w_idx * 4, 516 - w_idx * 5),
                        (140 + w_idx * 4, 508 - w_idx * 5),
                    )
                wm.finish(color=None, fill=(0.75, 0.75, 0.75))
                wm.commit()
                shape = page.new_shape()
                shape.draw_rect(pymupdf.Rect(60, 150, 520, 320))
                shape.draw_line((60, 200), (520, 200))
                shape.draw_line((220, 150), (220, 320))
                shape.finish(color=(0, 0, 0), width=0.8)
                shape.commit()
        pdf.save(pdf_path)

    return "\n\n".join(
        f"## Page {pno}\n第 {pno} 页正文文本记录 GDTSQ2602143A01C"
        for pno in range(1, 8)
    )


@pytest.mark.asyncio
async def test_modality_bucket_separation_502_no_throttle_and_short_doc_priority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Visual 502 errors never slash doc/text concurrency; separate buckets & short-doc queue priority work."""
    monkeypatch.setenv("AUDIT_MAX_CONCURRENT_DOCUMENTS", "3")

    class DualBindingRuntime:
        async def _resolve_binding(self, *, skill_id: str, required_capabilities: dict[str, Any]):
            fp = "fp-vision-qwen" if required_capabilities.get("vision") else "fp-text-deepseek"
            return SimpleNamespace(token=SimpleNamespace(credential_fingerprint=fp, token_id=fp)), "ok"

    ctx = SimpleNamespace(visual_runtime=DualBindingRuntime())
    doc_key = await audit_service._resolve_model_bucket_key(ctx)
    text_key = await audit_service._resolve_model_bucket_key(ctx, kind="text")
    vis_key = await audit_service._resolve_model_bucket_key(ctx, kind="visual")
    assert doc_key == "token:fp-text-deepseek"
    assert text_key == "text:token:fp-text-deepseek"
    assert vis_key == "visual:token:fp-vision-qwen"

    # 502 error classification must NOT be treated as rate-limit
    class FakeGateway502Error(RuntimeError):
        status_code = 502

    info_502 = audit_service._classify_model_call_error(FakeGateway502Error("Upstream HTTP 502 Bad Gateway"))
    assert info_502["is_transient_retryable"] is True
    assert info_502["is_rate_limit"] is False
    assert info_502["upstream_status"] == 502

    # Short-report priority in document slot queue: 7-page doc wakes ahead of 58-page and 36-page queued docs
    class FakeStore:
        async def update(self, _doc_id: str, **_fields: Any) -> None:
            return None

    store = FakeStore()
    bkey = "token:short-priority-test"
    hold_gates = [asyncio.Event() for _ in range(3)]
    wake_order: list[str] = []

    async def _holder(idx: int) -> None:
        async with audit_service._acquire_document_audit_slot(
            store, f"active-{idx}", bucket_key=bkey, page_count=40,  # type: ignore[arg-type]
        ):
            await hold_gates[idx].wait()

    holders = [asyncio.create_task(_holder(i)) for i in range(3)]
    await asyncio.sleep(0.02)

    async def _queued(doc_id: str, pages: int) -> None:
        async with audit_service._acquire_document_audit_slot(
            store, doc_id, bucket_key=bkey, page_count=pages,  # type: ignore[arg-type]
        ):
            wake_order.append(doc_id)

    q_long_1 = asyncio.create_task(_queued("doc-58p", 58))
    await asyncio.sleep(0.01)
    q_long_2 = asyncio.create_task(_queued("doc-36p", 36))
    await asyncio.sleep(0.01)
    q_short = asyncio.create_task(_queued("doc-7p", 7))
    await asyncio.sleep(0.02)

    # Release slots one by one: 7-page short report must wake FIRST ahead of 58p and 36p!
    for g in hold_gates:
        g.set()
        await asyncio.sleep(0.02)

    await asyncio.gather(*holders, q_long_1, q_long_2, q_short)
    assert wake_order == ["doc-7p", "doc-58p", "doc-36p"]


@pytest.mark.asyncio
async def test_image_free_report_skips_visual_and_selective_report_uses_jpeg_with_502_split(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0-image report makes 0 visual LLM calls; 2-image 7-page report only sends [5, 6] as JPEG & auto-splits on 502."""
    monkeypatch.setattr(audit_visual, "_build_visual_prompt", lambda *_a, **_kw: "visual prompt")

    # Case A: 7-page report with only desensitization black patch & recurring header logo -> 0 candidate pages!
    text_only_pdf = tmp_path / "no-images.pdf"
    report_txt = _build_seven_page_report_pdf(
        text_only_pdf,
        include_test_photo_on_page_5=False,
        include_vector_chart_on_page_6=False,
    )
    assert audit_visual.detect_visual_candidate_pages(text_only_pdf) == []

    visual_calls = 0

    async def fail_if_visual_called(_prompt: str, _images: list[dict[str, Any]]) -> str:
        nonlocal visual_calls
        visual_calls += 1
        raise AssertionError("Image-free report must not call visual LLM")

    skipped_out = tmp_path / "vis-skipped"
    res_skipped = await audit_visual.inspect_report(
        text_only_pdf,
        report_txt,
        fail_if_visual_called,
        skipped_out,
        visual_dpi=audit_visual.SELECTIVE_RENDER_DPI,
        only_visual_pages=True,
        image_format="jpeg",
    )
    assert res_skipped == []
    assert visual_calls == 0
    skipped_manifest = json.loads((skipped_out / "visual.json").read_text(encoding="utf-8"))
    assert skipped_manifest["status"] == "skipped"
    assert skipped_manifest["candidate_pages"] == []
    assert all(p["status"] == "skipped_no_image" for p in skipped_manifest["pages"])

    # Case B: 7-page report with photo on page 5 and vector curve chart on page 6 -> ONLY [5, 6] sent as JPEG!
    mixed_pdf = tmp_path / "two-visual-pages.pdf"
    mixed_txt = _build_seven_page_report_pdf(
        mixed_pdf,
        include_test_photo_on_page_5=True,
        include_vector_chart_on_page_6=True,
    )
    assert audit_visual.detect_visual_candidate_pages(mixed_pdf) == [5, 6]

    class Gateway502(RuntimeError):
        status_code = 502

    submitted_batches: list[list[int]] = []

    async def selective_submit(_prompt: str, images: list[dict[str, Any]]) -> str:
        pages = [img["page"] for img in images]
        submitted_batches.append(pages)
        # Verify JPEG payload format (FF D8 FF magic bytes)
        assert all(img["media_type"] == "image/jpeg" for img in images)
        assert all(img["data"].startswith(b"\xff\xd8\xff") for img in images)
        # Simulate 502 when >1 image is sent in one request -> should auto-split into [5] and [6]!
        if len(images) > 1:
            raise Gateway502("upstream 502 on multi-image payload")
        return f"### Page {pages[0]}\n第 {pages[0]} 页图像清晰无异常。"

    mixed_out = tmp_path / "vis-selective"
    res_mixed = await audit_visual.inspect_report(
        mixed_pdf,
        mixed_txt,
        selective_submit,
        mixed_out,
        visual_dpi=audit_visual.SELECTIVE_RENDER_DPI,
        only_visual_pages=True,
        image_format="jpeg",
    )
    assert submitted_batches == [[5, 6], [5], [6]]
    assert len(res_mixed) == 1
    assert res_mixed[0]["pages"] == [5, 6]
    mixed_manifest = json.loads((mixed_out / "visual.json").read_text(encoding="utf-8"))
    assert mixed_manifest["status"] == "complete"
    assert mixed_manifest["candidate_pages"] == [5, 6]
    assert [p["status"] for p in mixed_manifest["pages"]] == [
        "skipped_no_image", "skipped_no_image", "skipped_no_image", "skipped_no_image",
        "complete", "complete", "skipped_no_image",
    ]


@pytest.mark.asyncio
async def test_zero_one_and_multi_project_routing_and_lean_pass_contract(tmp_path: Path) -> None:
    """0 projects -> 0 post-index LLM calls; 1 project -> merges cover+backmatter & skips cross-review; >=2 -> runs cross."""
    ruleset = SimpleNamespace(
        selection_mode="authorized_documents",
        ids=["R04", "R09", "R12"],
        severity={"R04": "A", "R09": "B", "R12": "A"},
        packs=[],
        builtin_ids=[],
        skipped_drafts=[],
        rules={
            "R04": {"id": "R04", "module": "编号核查", "title": "样品编号与报告编号映射", "severity": "A", "fail_when": "封面报告编号与样品编号前7位不一致"},
            "R09": {"id": "R09", "module": "日期核查", "title": "封面与分项及签发日期逻辑", "severity": "B", "fail_when": "检测日期晚于末页签发日期"},
            "R12": {"id": "R12", "module": "跨项目日期", "title": "跨项目检测日期冲突", "severity": "A", "fail_when": "不同检测项目顺序试验检测日期重合超过1天"},
        },
    )

    # 1. Zero-project report -> 0 project-review, 0 cross-review, 0 summary LLM calls!
    zero_report = "## Page 1\n报告编号：GDTSQ2602143A01C\n仅封面声明说明\n## Page 2\n附页说明，无任何检测项目。"
    zero_stages: list[str] = []

    async def submit_zero(_prompt: str) -> str:
        stage = audit_workflow.CURRENT_AUDIT_STAGE.get() or "index"
        zero_stages.append(stage)
        return json.dumps({"projects": [], "no_projects_reason": "文档仅含封面与声明页，无检测项目"})

    zero_out = tmp_path / "run-zero"
    zero_md = await audit_workflow.execute_audit(
        zero_report, [], 2, submit_zero, zero_out, ruleset=ruleset,
    )
    assert zero_stages == ["index"]  # Only 1 index call; 0 project, 0 cross, 0 summary calls!
    zero_wf = json.loads((zero_out / "workflow.json").read_text(encoding="utf-8"))
    assert zero_wf["status"] == "complete"
    assert zero_wf["cross_review"]["status"] == "skipped"
    assert zero_wf["summary"]["mode"] == "local_zero_project_fast_path"
    assert "**总评：通过**" in zero_md
    assert (zero_out / "audit-main-raw.md").is_file()

    # 2. Single-project 7-page report (Cover p1-2, Project p3-6, Back-cover declaration p7)
    #    -> Exposes p1..7 including Page 7 backmatter, accepts lean PASS `evidence: []` without contract-repair,
    #       skips cross-review (0 cross calls), and finishes summary locally (0 summary calls)!
    one_proj_report = "\n\n".join([
        "## Page 1\n封面 报告编号：GDTSQ2602143A01C\n收样日期：2026-05-10",
        "## Page 2\n目录\n3.1 燃烧特性 ........ 3",
        "## Page 3\n3.1 检测项目：燃烧特性\n检测标准：GB 8410-2006\n样品编号：2603143A-01001",
        "## Page 4\n燃烧速度实测记录表：0 mm/min",
        "## Page 5\n试验设备记录：燃烧箱",
        "## Page 6\n单项结论：合格",
        "## Page 7\n检测报告声明与封底签发页\n签发日期：2026-05-12\n--- 报告结束 ---",
    ])
    one_stages: list[str] = []
    captured_project_prompt = ""

    async def submit_one(prompt: str) -> str:
        nonlocal captured_project_prompt
        stage = audit_workflow.CURRENT_AUDIT_STAGE.get() or "unknown"
        one_stages.append(stage)
        if stage.startswith("index"):
            return json.dumps({
                "projects": [{"id": "3.1", "title": "燃烧特性", "page_start": 3, "page_end": 6}],
                "no_projects_reason": "",
            })
        if stage.startswith("project-review"):
            captured_project_prompt = prompt
            # Extract REPORT line span for FAIL rule R04; intentionally leave PASS rule R09 with `"evidence": []`!
            loc_idx = prompt.index("## Evidence locator map for this stage")
            arr_start = prompt.index("[", loc_idx)
            exposed = json.loads(prompt[arr_start:prompt.index("\n\n", arr_start) if "\n\n" in prompt[arr_start:] else len(prompt)].splitlines()[0])
            rep_span = next(item for item in exposed if item["reference_id"] == "REPORT")
            md = (
                "## 项目 3.1 燃烧特性\n\n"
                "### 核查依据\n"
                "| 规则号 | 结果 | 依据/限制 |\n"
                "| --- | --- | --- |\n"
                "| R04 | 不通过 | 第1页报告编号 GDTSQ2602143A01C 与第3页样品编号 2603143A-01001 前7位不一致 |\n"
                "| R09 | 通过 | 第1页收样日期与第7页封底签发日期 2026-05-12 顺序一致 |\n"
                "| R12 | 不适用 | 单项目报告无跨项目对比对象 |\n\n"
                "### 规则核查\n已完成全页公共页与分项规则核查。\n\n"
                "### 项目问题\n\n"
                "### F-001-001 [A] 样品编号前7位与封面报告编号不一致（R04）\n"
                "- **规则号**：`R04`\n"
                "- **等级**：`A`\n"
                "- **页码**：第 1、3 页\n"
                "- **证据类型**：`文字`\n"
                "- **位置**：封面报告编号与第3页样品编号栏\n"
                "- **原文上下文**：\n"
                "  - 问题处：「样品编号：2603143A-01001」\n"
                "- **对照依据**：第1页报告编号 GDTSQ2602143A01C\n"
                "- **证据区域**：无\n"
                "- **对照证据区域**：无\n"
                "- **不规范说明**：前7位数字不一致。\n"
                "- **影响**：影响样品追溯。\n"
                "- **整改建议**：核对并修正样品编号。\n"
            )
            contract = {
                "schema_version": 1,
                "rules": [
                    {
                        "rule_id": "R04",
                        "evidence": [{"reference_id": "REPORT", "line_start": rep_span["line_start"], "line_end": rep_span["line_end"]}],
                        "reason": "封面报告编号与第3页样品编号不一致。",
                    },
                    {
                        "rule_id": "R09",
                        "evidence": [],  # Lean PASS contract: empty evidence auto-binds exposed REPORT span without retry!
                        "reason": "封面与第7页签发日期逻辑一致。",
                    },
                    {
                        "rule_id": "R12",
                        "evidence": [],
                        "reason": "单项目报告无跨项目对比对象。",
                    },
                ],
                "materials": [],
                "facts": [],
                "facts_reason": "单项目报告无需跨项目事实索引。",
            }
            return md + "\n\n```audit_contract\n" + json.dumps(contract, ensure_ascii=False) + "\n```\n"
        raise AssertionError(f"Unexpected LLM stage called for 1-project report: {stage}")

    one_out = tmp_path / "run-one"
    one_md = await audit_workflow.execute_audit(
        one_proj_report, [], 7, submit_one, one_out, ruleset=ruleset,
    )
    # Verified TOC on Page 2 (`3.1 燃烧特性 ........ 3`) resolves index locally in 0 LLM calls,
    # leaving ONLY 1 total LLM call (`project-review:3.1`) for the entire 7-page single-project report!
    assert [s for s in one_stages if s.startswith("cross")] == []
    assert [s for s in one_stages if s.startswith("summary")] == []
    assert [s for s in one_stages if s.startswith("project-review")] == ["project-review:3.1"]
    assert "<BACKMATTER>" in captured_project_prompt
    assert "签发日期：2026-05-12" in captured_project_prompt
    assert "单项目报告全页合并核查约定" in captured_project_prompt
    one_wf = json.loads((one_out / "workflow.json").read_text(encoding="utf-8"))
    assert one_wf["status"] == "complete"
    assert one_wf["cross_review"]["status"] == "skipped"
    assert one_wf["cross_review"]["mode"] == "single_project_skip_cross"
    assert one_wf["summary"]["mode"] == "local_single_project_fast_path"
    assert "**总评：不通过**" in one_md
    assert "样品编号前7位与封面报告编号不一致" in one_md

    # 3. Multi-project report (>= 2 projects) -> MUST still run cross-review!
    two_proj_report = "\n\n".join([
        "## Page 1\n封面 报告编号：GDTSQ2602143A01C",
        "## Page 2\n2.1 燃烧特性\n检测日期：2026-05-10~2026-05-12",
        "## Page 3\n2.2 耐热试验\n检测日期：2026-05-11~2026-05-13",
    ])
    two_stages: list[str] = []

    async def submit_two(prompt: str) -> str:
        stage = audit_workflow.CURRENT_AUDIT_STAGE.get() or "unknown"
        two_stages.append(stage)
        if stage.startswith("index"):
            return json.dumps({
                "projects": [
                    {"id": "2.1", "title": "燃烧特性", "page_start": 2, "page_end": 2},
                    {"id": "2.2", "title": "耐热试验", "page_start": 3, "page_end": 3},
                ],
                "no_projects_reason": "",
            })
        if stage.startswith("project-review") or stage.startswith("cross-group-"):
            heading = "## 项目核查" if stage.startswith("project-review") else "## 分组核查"
            sub_sections = (
                "\n### 规则核查\n已核查。\n### 项目问题\n无。\n"
                if stage.startswith("project-review")
                else "\n### 跨项目问题\n无。\n"
            )
            # Determine expected rules in this stage from prompt
            stage_rids = [rid for rid in ("R04", "R09", "R12") if f"| {rid} |" in prompt or f'"{rid}"' in prompt]
            rows = "\n".join(f"| {rid} | 通过 | 已核查无异常 |" for rid in stage_rids)
            md = f"{heading}\n\n### 核查依据\n| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n{rows}\n{sub_sections}"
            contract = {
                "schema_version": 1,
                "rules": [{"rule_id": rid, "evidence": [], "reason": "无异常"} for rid in stage_rids],
                "materials": [],
                "facts": [],
                "facts_reason": "无额外事实",
            }
            return md + "\n```audit_contract\n" + json.dumps(contract, ensure_ascii=False) + "\n```"
        raise AssertionError(f"Unexpected stage {stage}")

    two_out = tmp_path / "run-two"
    await audit_workflow.execute_audit(
        two_proj_report, [], 3, submit_two, two_out, ruleset=ruleset,
    )
    assert any(s.startswith("cross-group-") for s in two_stages), "Multi-project (>=2) report must execute cross-review"
    two_wf = json.loads((two_out / "workflow.json").read_text(encoding="utf-8"))
    assert two_wf["cross_review"]["status"] == "complete"


@pytest.mark.asyncio
async def test_end_to_end_audit_prepared_image_free_single_project_and_ui_progress_stages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full audit_prepared on an image-free 7-page 1-project PDF runs 0 visual calls, 0 cross calls, 0 summary calls, and renders clean UI stage badges."""
    import _rules

    custom_rules = _rules.RuleSet(
        rules={
            "R04": {"id": "R04", "module": "编号", "title": "编号映射", "severity": "A"},
            "R09": {"id": "R09", "module": "日期", "title": "日期逻辑", "severity": "B"},
        },
    )
    monkeypatch.setattr(_rules, "load_rules", lambda *_a, **_kw: custom_rules)

    data_root = tmp_path / "data"
    doc_id = "doc-7p-clean"
    run_id = "attempt-001"
    doc_dir = data_root / "documents" / doc_id
    run_dir = doc_dir / "runs" / run_id
    prep_dir = doc_dir / "prepared-v10"
    prep_dir.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir(parents=True, exist_ok=True)

    prepared_pdf = prep_dir / "desensitized.pdf"
    _build_seven_page_report_pdf(
        prepared_pdf,
        include_test_photo_on_page_5=False,
        include_vector_chart_on_page_6=False,
    )
    (prep_dir / "preparation.json").write_text(
        json.dumps({"prepared_page_count": 7, "page_count": 7}), encoding="utf-8",
    )

    one_proj_text = "\n\n".join([
        "## Page 1\n封面 报告编号：GDTSQ2602143A01C\n收样日期：2026-05-10",
        "## Page 2\n目录\n1 样品信息 ........ 2\n3.1 燃烧特性 ........ 3\n样品信息汇总表",
        "## Page 3\n3.1 检测项目：燃烧特性\n检测标准：GB 8410-2006\n样品编号：2602143A-01001",
        "## Page 4\n燃烧速度实测记录表：0 mm/min",
        "## Page 5\n试验设备记录：燃烧箱",
        "## Page 6\n单项结论：合格",
        "## Page 7\n检测报告声明与封底签发页\n签发日期：2026-05-12",
    ])
    monkeypatch.setattr(run_document_audit, "report_text", lambda _p: (one_proj_text, 7))

    text_calls = 0
    visual_calls = 0

    async def submit_text(_prompt: str) -> str:
        nonlocal text_calls
        text_calls += 1
        md = (
            "## 项目 3.1 燃烧特性\n\n"
            "### 核查依据\n"
            "| 规则号 | 结果 | 依据/限制 |\n"
            "| --- | --- | --- |\n"
            "| R04 | 通过 | 样品编号与报告编号一致 |\n"
            "| R09 | 通过 | 封面与末页签发日期顺序正常 |\n\n"
            "### 数值核查\n实测值符合标准要求。\n\n"
            "### 设备台账\n无未匹配台账项。\n\n"
            "### 项目问题\n无。\n"
        )
        contract = {
            "schema_version": 1,
            "rules": [
                {"rule_id": "R04", "evidence": [], "reason": "一致"},
                {"rule_id": "R09", "evidence": [], "reason": "正常"},
            ],
            "materials": [],
            "facts": [],
            "facts_reason": "无",
        }
        return md + "\n```audit_contract\n" + json.dumps(contract, ensure_ascii=False) + "\n```"

    async def submit_visual(_prompt: str, _images: list[dict[str, Any]]) -> str:
        nonlocal visual_calls
        visual_calls += 1
        raise AssertionError("Image-free 7-page report must not invoke submit_visual")

    delivery = await run_document_audit.audit_prepared(
        prepared_pdf,
        [],
        run_dir,
        submit_text,
        visual_pdf=prepared_pdf,
        submit_visual=submit_visual,
        require_visual=True,
        source_metadata={"file_name": "GDTSQ2602143A01C.pdf", "report_no": "GDTSQ2602143A01C"},
    )
    assert visual_calls == 0
    assert text_calls == 1  # TOC parsed locally (0) + 1 unified project call + 0 cross + 0 summary = 1 LLM call total!
    assert delivery["completion_status"] == "complete"
    assert delivery["warnings"] == []
    assert Path(delivery["report_docx"]).is_file()

    # Verify UI progress payload displays clean skipped badges for both visual and cross_review
    fake_ctx = SimpleNamespace(host=SimpleNamespace(data_dir=data_root))
    doc_record = {
        "id": doc_id,
        "user_id": "u1",
        "status": "completed",
        "progress": 100,
        "desensitized_path": str(prepared_pdf),
        "snapshot_attempt_id": run_id,
        "report_path": str(run_dir / "audit-report.docx"),
    }
    ui_payload = handlers._build_document_progress_payload(fake_ctx, doc_record)
    by_key = {stage["key"]: stage for stage in ui_payload["stages"]}
    assert by_key["visual"]["status"] == "skipped"
    assert "无待核查图片页" in by_key["visual"]["detail"]
    assert by_key["cross_review"]["status"] == "skipped"
    assert "单项目报告" in by_key["cross_review"]["detail"]


def test_rate_limit_preserves_full_concurrency_slots_and_pass_na_backfill_skips_external_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HTTP 429 cooldown never reduces doc/call concurrency slots; PASS/NA contract backfill preserves strict FAIL/ledger checks."""
    monkeypatch.setenv("AUDIT_MAX_CONCURRENT_DOCUMENTS", "10")
    monkeypatch.setenv("AUDIT_MODEL_BUCKET_MAX_CALLS", "32")

    bucket = audit_service._ModelBucketScheduler("token:fixed-slots")
    for _ in range(8):
        delay = bucket.record_throttle(retry_after_seconds=0.05, base_seconds=0.05)
        assert delay >= 0.05
    assert bucket.effective_doc_limit() == 10
    assert bucket.effective_call_limit() == 32
    assert bucket.dynamic_doc_cap is None
    assert bucket.dynamic_call_cap is None

    fake_stage_ev = SimpleNamespace(
        catalog=lambda: {
            "exposed_ranges": [
                {"reference_id": "REPORT", "line_start": 1, "line_end": 40},
            ],
        },
    )
    fake_ruleset = SimpleNamespace(
        rules={
            "R01": {"requires": []},
            "R06": {"requires": []},
            "R19": {"requires": ["ledger"]},
            "R40": {"requires": []},
        },
    )
    rule_results = {"R01": "通过", "R06": "不适用", "R19": "通过", "R40": "不通过"}
    rule_responses = {
        "R01": {"status": "responded", "result": "通过", "basis": "页码连续完整"},
        "R06": {"status": "responded", "result": "不适用", "basis": "报告无样品数量汇总"},
        "R19": {"status": "responded", "result": "通过", "basis": "台账一致"},
        "R40": {"status": "responded", "result": "不通过", "basis": "小数位不一致"},
    }
    raw = "正文\n```audit_contract\n" + json.dumps({
        "schema_version": 1,
        "rules": [],
        "materials": [],
        "facts": [],
        "facts_reason": "无",
    }, ensure_ascii=False) + "\n```"

    updated = audit_workflow._autofill_pass_rule_report_evidence(
        raw,
        rule_results,
        fake_stage_ev,
        rule_responses=rule_responses,
        ruleset=fake_ruleset,
        expected_rule_ids=["R01", "R06", "R19", "R40"],
    )
    contract_json = updated.split("```audit_contract\n", 1)[1].split("\n```", 1)[0]
    parsed = json.loads(contract_json)
    by_rid = {item["rule_id"]: item for item in parsed["rules"]}
    # Report-only PASS and NA are backfilled; ledger-dependent PASS (R19) and FAIL (R40) are NOT auto-fabricated!
    assert set(by_rid) == {"R01", "R06"}
    assert by_rid["R01"]["evidence"] == [{"reference_id": "REPORT", "line_start": 1, "line_end": 16}]
    assert by_rid["R06"]["evidence"] == []


def test_deterministic_rate_of_change_and_row_decimal_precheck() -> None:
    """Precheck operator deterministically catches (pre-post)/pre*100% calculation errors and row decimal outliers."""
    import audit_operators

    sample_text = (
        "## Page 9\n"
        "扭矩测量 Torque measurement\n"
        "样品编号 1 2 3 4 5 6\n"
        "试验前Pre-test\n"
        "9.00 9.06 9.28 9.17 9.14 9.04\n"
        "（N∙m）\n"
        "2603799A-02001 试验后Post-test\n"
        "7.34 7.33 7.63 7.42 7.33 7.35\n"
        "（N∙m）\n"
        "变化Change\n"
        "18.44 19.1 20.78 19.08 19.80 18.69\n"
        "（%）\n"
    )
    payload, md = audit_operators.run_active_operators(
        sample_text,
        9,
        [],
        active_operators=["env_format_and_numeric_check"],
    )
    op = payload["operators"]["env_format_and_numeric_check"]
    assert len(op["rate_change_anomalies"]) == 1
    anomaly = op["rate_change_anomalies"][0]
    assert anomaly["column"] == 3
    assert anomaly["expected_change"] == 17.78
    assert anomaly["reported_change"] == "20.78"
    assert len(op["decimal_inconsistencies"]) == 1
    assert "19.1" in op["decimal_inconsistencies"][0]["detail"]
    assert "17.78%" in md and "20.78%" in md


@pytest.mark.asyncio
async def test_material_image_cache_parses_h3_and_skips_second_vision_call(tmp_path: Path) -> None:
    """Multi-image transcriptions using `### <identifier>` headings must populate `_visual_cache` and skip LLM calls on subsequent runs."""
    import audit_visual

    img1 = tmp_path / "logo1.png"
    img2 = tmp_path / "formula2.png"
    img1.write_bytes(b"fake-png-bytes-1")
    img2.write_bytes(b"fake-png-bytes-2")
    id1 = "M02:ledger.xlsx:Sheet1!B1:image1.png:aa7fa5a4f9bb"
    id2 = "M04:rules.xlsx:Sheet1!D45:image1.png:9c43f321178d"
    items = [
        {"path": str(img1), "identifier": id1, "sheet": "Sheet1", "cell": "B1", "media_type": "image/png"},
        {"path": str(img2), "identifier": id2, "sheet": "Sheet1", "cell": "D45", "media_type": "image/png"},
    ]
    calls = 0

    async def fake_submit_visual(prompt: str, payload: list[dict]) -> str:
        nonlocal calls
        calls += 1
        return (
            f"### {id1}\n\n- **Logo:** GDTS 帅测检测\n\n---\n\n"
            f"### {id2}\n\n- **Formula:** (pre - post) / pre * 100%\n"
        )

    cache_dir = tmp_path / "_visual_cache"
    out1 = await audit_visual.transcribe_material_images(
        items, fake_submit_visual, tmp_path / "run1",
        visual_cache_dir=cache_dir, visual_cache_identity="qwen3.7-plus",
    )
    assert calls == 1
    assert id1 in out1 and id2 in out1

    # Second run on another document sharing the same tenant `_visual_cache` MUST make 0 vision calls!
    out2 = await audit_visual.transcribe_material_images(
        items, fake_submit_visual, tmp_path / "run2",
        visual_cache_dir=cache_dir, visual_cache_identity="qwen3.7-plus",
    )
    assert calls == 1
    assert "GDTS 帅测检测" in out2 and "(pre - post) / pre * 100%" in out2
    m2 = json.loads((tmp_path / "run2" / "material-visual.json").read_text(encoding="utf-8"))
    assert m2["cache_hit"] is True
    assert all(im["status"] == "cached" and im["cached"] is True for im in m2["images"])


def test_page_agnostic_visual_facts_eager_and_supplement_project_prefetch() -> None:
    """Page-agnostic compact visual-facts must be eager, and supplement PDFs must prefetch project-title stems."""
    import audit_evidence
    import audit_workflow

    materials = [
        {
            "reference_id": "M01",
            "filename": "Q-JLY-spec.pdf",
            "kind": "supplement",
            "content": "\n".join([f"第{i}条 通用技术要求说明" for i in range(1, 180)] + [
                "4.5 短周期热老化：85±2℃ 保持 24h 后表面不得出现起泡、裂纹或变形。"
            ]),
            "sha256": "a" * 64,
        },
        {
            "reference_id": "M05",
            "filename": "embedded-material-images.md",
            "kind": "visual-facts",
            "content": "## M04:rules.xlsx:Sheet1!D45:image1.png\n变化率计算公式图片描述",
            "sha256": "b" * 64,
        },
        {
            "reference_id": "M07",
            "filename": "image-facts.md",
            "kind": "visual-facts",
            "content": "# 本地图片尺寸事实\n\n- 图片数量：0\n",
            "sha256": "c" * 64,
        },
    ]
    eager = audit_workflow._materials_for_project(materials, 1, 3)
    eager_ids = {item["reference_id"] for item in eager}
    assert "M05" in eager_ids and "M07" in eager_ids

    store = audit_evidence.EvidenceStore(materials, "## Page 1\n3.1 耐短周期热老化\n", 1)
    hits = store.prefetch_supplement_matches("3.1 耐短周期热老化", ["M01"])
    assert len(hits) == 1
    assert hits[0]["status"] == "ok"
    assert "短周期热老化" in hits[0]["content"]




