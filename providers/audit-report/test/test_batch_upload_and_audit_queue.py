# -*- coding: utf-8 -*-
"""Regression and stress tests for PyMuPDF isolation, bounded prewarm, and 30-doc FIFO audit queue."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading

import pymupdf
import pytest

_PROV_ROOT = Path(__file__).resolve().parents[1]
_API_DIR = _PROV_ROOT / "api"
_AUDIT_SCRIPTS = _PROV_ROOT / "skills" / "audit-report" / "scripts"
_DESENS_SCRIPTS = _PROV_ROOT / "skills" / "document-desensitize" / "scripts"
for _p in (_API_DIR, _AUDIT_SCRIPTS, _DESENS_SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import admin_audit_service  # noqa: E402
import audit_delivery  # noqa: E402
import audit_preparation  # noqa: E402
import audit_service  # noqa: E402
import audit_visual  # noqa: E402
import desensitization_service  # noqa: E402
import desensitize_report  # noqa: E402
import evidence  # noqa: E402


def _make_sample_pdf(path: Path, pages: int = 4) -> Path:
    with audit_preparation._PYMUPDF_LOCK:
        doc = pymupdf.open()
        try:
            for idx in range(pages):
                p = doc.new_page(width=595, height=842)
                p.insert_text((72, 90), f"Report Page {idx + 1}\nApplicant: Qiao Luming Technology Co., Ltd\nTel: 13812345678")
            doc.save(str(path))
        finally:
            doc.close()
    return path


def test_shared_process_wide_pymupdf_lock_and_concurrent_thread_stress(tmp_path: Path) -> None:
    """All runtime modules must share one process-wide RLock and survive 16-thread concurrent PDF access."""
    locks = {
        id(desensitize_report._PYMUPDF_LOCK),
        id(audit_preparation._PYMUPDF_LOCK),
        id(audit_visual._PYMUPDF_LOCK),
        id(audit_delivery._PYMUPDF_LOCK),
        id(desensitization_service._PYMUPDF_LOCK),
        id(admin_audit_service._PYMUPDF_LOCK),
        id(evidence._PYMUPDF_LOCK),
    }
    assert len(locks) == 1, "All modules must share sys._atlasclaw_pymupdf_rlock"

    pdf_path = _make_sample_pdf(tmp_path / "stress.pdf", pages=6)
    preview_cache = tmp_path / "preview-cache"

    def _worker(i: int) -> int:
        if i % 2 == 0:
            imgs = audit_visual._render_pages(pdf_path, [1, 2, 3], dpi=96)
            return len(imgs)
        png, headers = desensitization_service._render_pdf_page_preview(
            pdf_path, preview_cache, f"k{i}", page=(i % 6) + 1, dpi=96,
        )
        assert len(png) > 100
        return int(headers["X-Page-Count"])

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(_worker, range(32)))
    assert len(results) == 32
    assert set(results) == {3, 6}


def test_isolated_subprocess_prepare_report_streams_progress(tmp_path: Path) -> None:
    """prepare_report runs desensitize_report in an isolated child process and forwards progress."""
    src_pdf = _make_sample_pdf(tmp_path / "source.pdf", pages=5)
    out_dir = tmp_path / "prepared"
    progress_events: list[tuple[int, str]] = []

    rec = audit_preparation.prepare_report(
        src_pdf,
        out_dir,
        scan_residual=True,
        progress_callback=lambda pct, msg: progress_events.append((pct, msg)),
    )
    assert Path(rec["pdf"]).is_file()
    assert rec["prepared_page_count"] == 5
    assert len(progress_events) >= 1


def test_30_documents_fifo_audit_queue_respects_concurrency_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Submitting 30 documents together runs at most 4 concurrently and drains all 30 in FIFO order."""
    monkeypatch.setenv("AUDIT_MAX_CONCURRENT_DOCUMENTS", "4")

    class FakeStore:
        def __init__(self) -> None:
            self.progress_calls: list[tuple[str, int | None, str | None]] = []

        async def update(self, doc_id: str, **fields):
            self.progress_calls.append((doc_id, fields.get("progress"), fields.get("progress_text")))

    async def _scenario() -> None:
        store = FakeStore()
        active = 0
        peak_active = 0
        started_order: list[str] = []
        completed_order: list[str] = []
        gate = asyncio.Event()

        async def _run_one(idx: int) -> None:
            nonlocal active, peak_active
            doc_id = f"doc-{idx:02d}"
            async with audit_service._acquire_document_audit_slot(store, doc_id):  # type: ignore[arg-type]
                started_order.append(doc_id)
                active += 1
                peak_active = max(peak_active, active)
                await gate.wait()
                await asyncio.sleep(0.005)
                active -= 1
                completed_order.append(doc_id)

        tasks = [asyncio.create_task(_run_one(i)) for i in range(1, 31)]
        await asyncio.sleep(0.03)
        # First 4 enter immediately; remaining 26 must sit in FIFO queue
        assert active == 4
        assert peak_active == 4
        assert started_order == ["doc-01", "doc-02", "doc-03", "doc-04"]
        queued_msgs = [msg for _id, _p, msg in store.progress_calls if msg and "已进入审核队列" in msg]
        assert len(queued_msgs) >= 26

        gate.set()
        await asyncio.gather(*tasks)
        assert peak_active <= 4
        assert started_order == [f"doc-{i:02d}" for i in range(1, 31)]
        assert len(completed_order) == 30

    asyncio.run(_scenario())


def test_upload_prewarm_is_bounded_and_deduplicated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Batch-uploading 20 files schedules at most 1 prewarm worker at a time and deduplicates same doc_id."""
    monkeypatch.setenv("ATLASCLAW_ENABLE_TEST_PREWARM", "1")
    monkeypatch.setenv("ATLASCLAW_PREWARM_CONCURRENCY", "1")

    active_lock = threading.Lock()
    active = 0
    peak = 0
    processed: list[str] = []

    def _fake_prewarm(_host, doc):
        nonlocal active, peak
        import time
        with active_lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.01)
        with active_lock:
            processed.append(str(doc["id"]))
            active -= 1
        return True

    monkeypatch.setattr(desensitization_service, "_prewarm_document_desensitization_sync", _fake_prewarm)

    async def _scenario() -> None:
        docs = []
        for i in range(15):
            f = tmp_path / f"r{i}.pdf"
            f.write_bytes(b"%PDF-1.4\n")
            docs.append({"id": f"d-{i}", "file_path": str(f), "status": "pending"})

        tasks = []
        for d in docs:
            t1 = desensitization_service.schedule_document_desensitization_prewarm(object(), d)
            t2 = desensitization_service.schedule_document_desensitization_prewarm(object(), d)
            assert t1 is not None
            assert t2 is None  # duplicate while inflight must be coalesced
            tasks.append(t1)

        await asyncio.gather(*tasks)
        assert peak == 1
        assert len(processed) == 15

    asyncio.run(_scenario())
