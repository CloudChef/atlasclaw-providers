from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import sys


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from pptx import Presentation

from handler import create_deck_handler  # noqa: E402


def _slide_all_text(slide) -> str:
    chunks: list[str] = []
    for shape in slide.shapes:
        if shape.has_text_frame:
            chunks.append(shape.text_frame.text)
        if shape.has_table:
            for row in shape.table.rows:
                chunks.append(" | ".join(cell.text for cell in row.cells))
    return "\n".join(chunks)


def test_create_deck_handler_returns_absolute_artifact_path_inside_work_dir(tmp_path: Path) -> None:
    """Verify the PPTX artifact contract used by AtlasClaw download collection."""

    work_dir = tmp_path / "users" / "admin" / "work_dir"
    ctx = SimpleNamespace(deps=SimpleNamespace(extra={"work_dir": str(work_dir)}))

    result = create_deck_handler(
        ctx,
        items=[{"title": "Approval request", "approver": "alice"}],
        title="Approvals",
        output_filename="approvals.pptx",
    )

    artifact_path = Path(result["artifact_path"])
    assert result["success"] is True
    assert artifact_path.is_absolute()
    assert artifact_path.is_file()
    assert artifact_path.resolve().relative_to(work_dir.resolve())
    assert result["file_path"] == result["artifact_path"]


def test_create_deck_handler_renders_table_rows_and_statuses(tmp_path: Path) -> None:
    work_dir = tmp_path / "users" / "admin" / "work_dir"
    ctx = SimpleNamespace(deps=SimpleNamespace(extra={"work_dir": str(work_dir)}))

    result = create_deck_handler(
        ctx,
        items=[
            {
                "title": "测试申请汇总",
                "type": "table",
                "headers": ["编号", "名称", "状态"],
                "rows": [
                    ["RES20261216000007", "ac136imfs01", "已完成"],
                    ["RES20261216000008", "ac136imfs02", "已拒绝"],
                ],
            }
        ],
        title="测试申请记录",
        subtitle="RES20261216000007 / RES20261216000008",
        output_filename="test_applications.pptx",
    )

    assert result["success"] is True
    prs = Presentation(result["artifact_path"])
    detail_text = _slide_all_text(prs.slides[2])
    assert "测试申请汇总" in detail_text
    assert "Type: table" not in detail_text
    assert "RES20261216000007" in detail_text
    assert "ac136imfs01" in detail_text
    assert "已完成" in detail_text
    assert "RES20261216000008" in detail_text
    assert "ac136imfs02" in detail_text
    assert "已拒绝" in detail_text


def test_create_deck_handler_renders_arbitrary_record_fields_and_bullets(tmp_path: Path) -> None:
    work_dir = tmp_path / "users" / "admin" / "work_dir"
    ctx = SimpleNamespace(deps=SimpleNamespace(extra={"work_dir": str(work_dir)}))

    result = create_deck_handler(
        ctx,
        items=[
            {"title": "RES20261216000007", "name": "ac136imfs01", "status": "已完成"},
            {"title": "RES20261216000008", "名称": "ac136imfs02", "状态": "已拒绝"},
            {"title": "处理结果概览", "bullets": ["共 2 项申请", "已完成 1 项，已拒绝 1 项"]},
            {
                "title": "Requests",
                "table": [
                    {"ID": "DEMO-01", "Name": "Atlas", "Status": "Completed"},
                    {"ID": "DEMO-02", "Name": "Cedar", "Status": "Rejected"},
                ],
            },
        ],
        title="申请状态汇总",
        output_filename="explicit.pptx",
    )

    assert result["success"] is True
    prs = Presentation(result["artifact_path"])
    summary_text = _slide_all_text(prs.slides[1])
    assert "已完成" in summary_text
    assert "已拒绝" in summary_text

    slide3 = _slide_all_text(prs.slides[2])
    assert "RES20261216000007" in slide3
    assert "ac136imfs01" in slide3
    assert "已完成" in slide3

    slide4 = _slide_all_text(prs.slides[3])
    assert "RES20261216000008" in slide4
    assert "ac136imfs02" in slide4
    assert "已拒绝" in slide4

    slide5 = _slide_all_text(prs.slides[4])
    assert "共 2 项申请" in slide5
    assert "已完成 1 项，已拒绝 1 项" in slide5

    slide6 = _slide_all_text(prs.slides[5])
    assert "DEMO-01" in slide6
    assert "Atlas" in slide6
    assert "Completed" in slide6
    assert "DEMO-02" in slide6
    assert "Cedar" in slide6
    assert "Rejected" in slide6
