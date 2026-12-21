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


def test_default_concurrency_is_10_and_per_model_buckets_do_not_block_each_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default per-model concurrency is 10, and two users with distinct model tokens run 10+10=20 concurrently."""
    monkeypatch.delenv("AUDIT_MAX_CONCURRENT_DOCUMENTS", raising=False)
    assert audit_service.max_concurrent_document_audits() == 10

    class FakeStore:
        def __init__(self) -> None:
            self.progress_calls: list[tuple[str, int | None, str | None]] = []

        async def update(self, doc_id: str, **fields):
            self.progress_calls.append((doc_id, fields.get("progress"), fields.get("progress_text")))

    class FakeVisualRuntime:
        def __init__(self, fingerprint: str) -> None:
            self._fp = fingerprint

        async def _resolve_binding(self, **_kwargs):
            from types import SimpleNamespace
            return SimpleNamespace(token=SimpleNamespace(credential_fingerprint=self._fp, token_id="t1")), "u"

    async def _scenario() -> None:
        from types import SimpleNamespace

        ctx_alice = SimpleNamespace(visual_runtime=FakeVisualRuntime("fp-deepseek-alice"))
        ctx_bob = SimpleNamespace(visual_runtime=FakeVisualRuntime("fp-kimi-bob"))
        key_alice = await audit_service._resolve_model_bucket_key(ctx_alice)
        key_bob = await audit_service._resolve_model_bucket_key(ctx_bob)
        assert key_alice == "token:fp-deepseek-alice"
        assert key_bob == "token:fp-kimi-bob"

        store = FakeStore()
        gate = asyncio.Event()
        active_alice = 0
        active_bob = 0

        async def _hold(bucket_key: str, is_alice: bool, idx: int) -> None:
            nonlocal active_alice, active_bob
            async with audit_service._acquire_document_audit_slot(
                store, f"{bucket_key}-{idx}", bucket_key=bucket_key,  # type: ignore[arg-type]
            ):
                if is_alice:
                    active_alice += 1
                else:
                    active_bob += 1
                await gate.wait()

        tasks = [
            *[asyncio.create_task(_hold(key_alice, True, i)) for i in range(10)],
            *[asyncio.create_task(_hold(key_bob, False, i)) for i in range(10)],
        ]
        await asyncio.sleep(0.03)
        # Both Alice's 10 docs and Bob's 10 docs run simultaneously with zero queuing!
        assert active_alice == 10
        assert active_bob == 10
        assert audit_service._get_audit_scheduler().active == 20
        assert store.progress_calls == []
        gate.set()
        await asyncio.gather(*tasks)

    asyncio.run(_scenario())


def test_http_429_triggers_gentle_adaptive_bucket_queuing_and_auto_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HTTP 429 rate-limit waits + retries via cooldown without EVER shrinking document or call concurrency slots."""
    monkeypatch.delenv("AUDIT_MAX_CONCURRENT_DOCUMENTS", raising=False)
    monkeypatch.delenv("AUDIT_MODEL_BUCKET_MAX_CALLS", raising=False)

    class FakeStore:
        def __init__(self) -> None:
            self.progress_calls: list[tuple[str, int | None, str | None]] = []

        async def update(self, doc_id: str, **fields):
            self.progress_calls.append((doc_id, fields.get("progress"), fields.get("progress_text")))

    async def _scenario() -> None:
        import time

        store = FakeStore()
        bucket_key = "token:flaky-kimi"
        sched = audit_service._get_audit_scheduler()
        bucket = sched.bucket(bucket_key)

        # Simulate 9 active documents when an upstream HTTP 429 rate-limit arrives
        gates = [asyncio.Event() for _ in range(9)]

        async def _doc_worker(i: int, g: asyncio.Event) -> None:
            async with audit_service._acquire_document_audit_slot(
                store, f"d-{i}", bucket_key=bucket_key,  # type: ignore[arg-type]
            ):
                await g.wait()

        running_docs = [asyncio.create_task(_doc_worker(i, gates[i])) for i in range(9)]
        await asyncio.sleep(0.02)
        assert bucket.active == 9
        assert bucket.effective_doc_limit() == 10

        # Upstream returns HTTP 429 -> record_throttle sets cooldown wait but NEVER shrinks doc (10) or call (32) slots!
        cooldown = bucket.record_throttle(retry_after_seconds=0.05, base_seconds=0.05)
        assert cooldown >= 0.05
        assert bucket.is_throttled() is True
        assert bucket.effective_doc_limit() == 10
        assert bucket.effective_call_limit() == 32

        # Repeated 429s extend/maintain cooldown wait but NEVER reduce doc slots below 10 or call slots below 32
        for _ in range(10):
            bucket.record_throttle(retry_after_seconds=0.05, base_seconds=0.05)
        assert bucket.effective_doc_limit() == 10
        assert bucket.effective_call_limit() == 32
        assert bucket.dynamic_doc_cap is None
        assert bucket.dynamic_call_cap is None

        # A 10th document arriving during cooldown STILL enters its 10th concurrency slot immediately!
        tenth_entered = asyncio.Event()
        tenth_gate = asyncio.Event()

        async def _tenth_doc() -> None:
            async with audit_service._acquire_document_audit_slot(
                store, "d-10", bucket_key=bucket_key,  # type: ignore[arg-type]
            ):
                tenth_entered.set()
                await tenth_gate.wait()

        t10 = asyncio.create_task(_tenth_doc())
        await asyncio.sleep(0.02)
        assert tenth_entered.is_set() is True
        assert bucket.active == 10

        # An 11th document (exceeding the full 10-doc cap) enters the wait queue with rate-limit notice while cooldown is active
        eleventh_entered = False

        async def _eleventh_doc() -> None:
            nonlocal eleventh_entered
            async with audit_service._acquire_document_audit_slot(
                store, "d-11", bucket_key=bucket_key,  # type: ignore[arg-type]
            ):
                eleventh_entered = True

        t11 = asyncio.create_task(_eleventh_doc())
        await asyncio.sleep(0.02)
        assert eleventh_entered is False
        assert any(msg and "模型触发限流保护，已进入审核队列" in msg for _id, _p, msg in store.progress_calls)

        # Concurrent LLM calls wait out the cooldown window and then all 6 execute concurrently without call-slot reduction
        call_notices = 0

        async def _on_queued() -> None:
            nonlocal call_notices
            call_notices += 1

        max_inflight_calls = 0
        inflight = 0
        t_start = time.monotonic()

        async def _make_call() -> None:
            nonlocal inflight, max_inflight_calls
            async with audit_service._acquire_bucket_call_slot(bucket_key, on_queued=_on_queued) as b:
                inflight += 1
                max_inflight_calls = max(max_inflight_calls, inflight)
                await asyncio.sleep(0.02)
                inflight -= 1
                b.record_success()

        await asyncio.gather(*[_make_call() for _ in range(6)])
        elapsed = time.monotonic() - t_start
        assert elapsed >= 0.03  # waited for cooldown before sending
        assert max_inflight_calls == 6  # all 6 call slots preserved simultaneously after cooldown
        assert call_notices >= 1
        assert bucket.is_throttled() is False
        assert bucket.effective_doc_limit() == 10
        assert bucket.effective_call_limit() == 32

        tenth_gate.set()
        for g in gates:
            g.set()
        await asyncio.gather(*running_docs, t10, t11)
        assert eleventh_entered is True

    asyncio.run(_scenario())


def test_background_audit_and_desens_executors_never_starve_foreground_threads() -> None:
    """Saturating background audit & desensitization pools with 40 tasks leaves foreground asyncio.to_thread instant."""
    import contextvars
    import time
    import bg_executors
    import _bg_pool

    assert bg_executors.get_bg_audit_executor() is _bg_pool.get_bg_audit_executor()
    assert bg_executors.get_bg_audit_executor() is not bg_executors.get_bg_desens_executor()

    stage_var: contextvars.ContextVar[str] = contextvars.ContextVar("stage_var", default="none")

    async def _scenario() -> None:
        release = threading.Event()
        bg_thread_names: set[str] = set()
        name_lock = threading.Lock()

        def _heavy_bg_work() -> str:
            with name_lock:
                bg_thread_names.add(threading.current_thread().name)
            release.wait(timeout=3.0)
            return stage_var.get()

        tok = stage_var.set("project-review:1.1")
        try:
            bg_tasks = [
                *[asyncio.create_task(bg_executors.run_in_bg_audit(_heavy_bg_work)) for _ in range(20)],
                *[asyncio.create_task(_bg_pool.run_bg_audit(_heavy_bg_work)) for _ in range(10)],
                *[asyncio.create_task(bg_executors.run_in_bg_desens(_heavy_bg_work)) for _ in range(15)],
            ]
        finally:
            stage_var.reset(tok)

        # Give background pools time to fill every single background worker thread
        await asyncio.sleep(0.05)

        # Now fire 10 foreground requests on Python's default asyncio.to_thread executor!
        t0 = time.perf_counter()
        fg_threads = await asyncio.gather(*[
            asyncio.to_thread(lambda: threading.current_thread().name)
            for _ in range(10)
        ])
        fg_elapsed_ms = (time.perf_counter() - t0) * 1000.0

        release.set()
        bg_results = await asyncio.gather(*bg_tasks)

        assert fg_elapsed_ms < 120.0, f"Foreground threads were starved ({fg_elapsed_ms:.1f}ms)!"
        assert all(not name.startswith("audit-bg-") for name in fg_threads)
        assert any(name.startswith("audit-bg-worker") for name in bg_thread_names)
        assert any(name.startswith("audit-bg-desens") for name in bg_thread_names)
        assert set(bg_results) == {"project-review:1.1"}

    asyncio.run(_scenario())


