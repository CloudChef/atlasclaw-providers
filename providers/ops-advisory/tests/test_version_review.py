# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Version review through the shared pipeline and Core's database-backed cache."""

import sqlite3

import pytest

from conftest import FakeModel, make_context, provider_cache
from ops_advisory.service import ReviewRequestError, review_versions

SOURCE = "https://example.org/lifecycle"
ITEM = {"kind": "os", "product": "ExampleOS", "version": "1.0"}


def support(end="2001-12-31", status="ended"):
    return {"support": status, "support_basis": "厂商政策", "support_sources": [SOURCE],
            "support_end_date": end, "retry_needed": False}


def assessment(**overrides):
    return {**support(), "security": "none_found", "security_basis": "已核查公告", "security_sources": [SOURCE],
            "findings": [], **overrides}


def answer_all(report_for):
    return lambda batch, cve: {str(i): report_for(item, cve) for i, item in enumerate(batch)}


@pytest.mark.asyncio
async def test_cold_warm_and_cache_only_never_call_model_on_hits(database):
    model = FakeModel(answer_all(lambda item, cve: assessment() if cve else support()))
    context = make_context(provider_cache(), model)
    assert (await review_versions(context, items=[ITEM], cache_only=True))["needs_analysis"] == [ITEM]
    assert model.batches == []

    cold = await review_versions(context, items=[ITEM, dict(ITEM)])
    assert cold["errors"] == [] and cold["analysis_attempts"] == 1 and len(model.batches) == 1
    row = cold["results"][0]
    assert row["cache"] == "stored" and row["expires_at"] and cold["ttl_seconds"] == 86400
    assert row["report"]["support_provenance"] == "model_unverified"

    warm = await review_versions(context, items=[ITEM])
    assert warm["results"][0]["cache"] == "hit" and warm["analysis_attempts"] == 0
    assert len(model.batches) == 1


@pytest.mark.asyncio
async def test_full_review_seeds_support_cache_and_support_has_no_ttl(database):
    model = FakeModel(answer_all(lambda item, cve: assessment(support="supported", support_end_date="2099-05")))
    context = make_context(provider_cache(), model)
    await review_versions(context, items=[ITEM])
    support_only = await review_versions(context, items=[ITEM], check_cve=False)
    assert len(model.batches) == 1
    row = support_only["results"][0]
    assert row["cache"] == "hit" and row["expires_at"] is None and support_only["ttl_seconds"] is None
    assert "security" not in row["report"] and row["report"]["support_end_date"] == "2099-05"


@pytest.mark.asyncio
async def test_partial_hits_send_only_misses_in_one_request(database):
    model = FakeModel(answer_all(lambda item, cve: support()))
    context = make_context(provider_cache(), model)
    await review_versions(context, items=[ITEM], check_cve=False)
    second, third = {**ITEM, "version": "2.0"}, {**ITEM, "version": "3.0"}
    mixed = await review_versions(context, items=[ITEM, third, second], check_cve=False)
    assert [r["cache"] for r in mixed["results"]] == ["hit", "stored", "stored"]
    assert [r["item"]["version"] for r in mixed["results"]] == ["1.0", "3.0", "2.0"]
    assert len(model.batches) == 2 and sorted(i["version"] for i in model.batches[-1]) == ["2.0", "3.0"]


@pytest.mark.asyncio
async def test_support_refreshes_after_recorded_phase_end(database):
    model = FakeModel(answer_all(lambda item, cve: support(end="2099-01", status="supported")))
    context = make_context(provider_cache(), model)
    await review_versions(context, items=[ITEM], check_cve=False)
    with sqlite3.connect(database) as db:
        db.execute("UPDATE extension_cache_entries SET payload = json_set(payload, '$.support_end_date', '2001-01')")
    refreshed = await review_versions(context, items=[ITEM], check_cve=False)
    assert refreshed["results"][0]["cache"] == "stored" and len(model.batches) == 2


@pytest.mark.asyncio
async def test_reviewed_vendor_facts_answer_support_without_model(database):
    model = FakeModel(answer_all(lambda item, cve: support()))
    result = await review_versions(make_context(provider_cache(), model), items=["MySQL 5.6"], check_cve=False)
    row = result["results"][0]
    assert row["cache"] == "reference" and row["report"]["support_provenance"] == "vendor_reference"
    assert model.batches == []


@pytest.mark.asyncio
async def test_incomplete_and_failed_answers_are_not_cached(database):
    def answer(batch, cve):
        reports = {}
        for index, item in enumerate(batch):
            if item["version"] == "bad-link":
                reports[str(index)] = {**support(), "support_sources": ["Vendor docs", SOURCE]}
            elif item["version"] == "bad-status":
                reports[str(index)] = {**support(), "support": "invalid"}
        return reports

    model = FakeModel(answer)
    context = make_context(provider_cache(), model)
    items = [{**ITEM, "version": "bad-link"}, {**ITEM, "version": "bad-status"}, "CentOS 8"]
    result = await review_versions(context, items=items, check_cve=False)
    assert result["results"][0]["cache"] == "uncached"
    assert result["results"][0]["report"]["warnings"] == [{"field": "support_sources", "rule": "invalid_url"}]
    codes = [(e["code"], e.get("details")) for e in result["errors"]]
    assert ("invalid_identity", None) in codes
    assert ("analysis_failed", [{"field": "support", "rule": "literal_error"}]) in codes
    assert [i["version"] for i in result["needs_analysis"]] == ["bad-status"]
    again = await review_versions(context, items=items[:1], check_cve=False, cache_only=True)
    assert again["needs_analysis"] == [items[0]]


@pytest.mark.asyncio
async def test_affected_without_valid_advisory_source_is_downgraded(database):
    finding = {"id": "CVE-2099-0001", "severity": "critical", "severity_basis": "CVSS 9.8",
               "affected_versions": "1.0", "fixed_version": None, "source": "not a url"}
    model = FakeModel(answer_all(lambda item, cve: assessment(security="affected", findings=[finding])))
    result = await review_versions(make_context(provider_cache(), model), items=[ITEM])
    report = result["results"][0]["report"]
    assert report["security"] == "unknown" and report["findings"] == []
    assert result["results"][0]["cache"] == "uncached"


@pytest.mark.asyncio
async def test_unparseable_model_output_reports_every_item(database):
    model = FakeModel(lambda batch, cve: "not json")
    result = await review_versions(make_context(provider_cache(), model), items=[ITEM], check_cve=False)
    assert result["errors"][0]["code"] == "analysis_failed" and result["needs_analysis"] == [ITEM]


@pytest.mark.asyncio
async def test_active_support_without_end_date_is_not_cached(database):
    model = FakeModel(answer_all(lambda item, cve: support(end=None, status="supported")))
    context = make_context(provider_cache(), model)
    first = await review_versions(context, items=[ITEM], check_cve=False)
    assert first["results"][0]["cache"] == "uncached"
    assert (await review_versions(context, items=[ITEM], check_cve=False, cache_only=True))["needs_analysis"] == [ITEM]


@pytest.mark.asyncio
async def test_key_refreshed_by_another_node_is_reported_busy_within_budget(database):
    from ops_advisory.catalog import identity_key
    from ops_advisory.domains.version_review import VersionReview
    from ops_advisory.pipeline import run_review

    cache = provider_cache()
    other = {**ITEM, "version": "2.0"}
    await cache.claim("version-review:support", identity_key(ITEM), "othernode")
    model = FakeModel(answer_all(lambda item, cve: support()))
    domain = VersionReview()
    result = await run_review(domain, [ITEM, other], domain.options(check_cve=False, cache_only=False),
                              cache=cache, model=lambda prompt: _call(model, prompt), busy_wait_seconds=0)
    assert result["errors"] == [{"item": ITEM, "code": "analysis_busy"}]
    assert result["needs_analysis"] == [ITEM] and result["results"][0]["item"] == other
    assert model.batches == [[other]]


async def _call(model, prompt):
    return (await model.run_grounded_text(prompt=prompt.prompt, system_prompt=prompt.system_prompt)).output


@pytest.mark.asyncio
async def test_request_validation_and_operation_grant(database):
    model = FakeModel(answer_all(lambda item, cve: support()))
    context = make_context(provider_cache(), model)
    for kwargs in ({"items": []}, {"items": "Ubuntu 22.04"}, {"items": [ITEM], "check_cve": "no"}):
        with pytest.raises(ReviewRequestError):
            await review_versions(context, **kwargs)
    with pytest.raises(ReviewRequestError) as denied:
        await review_versions(make_context(provider_cache(), model, operations=()), items=[ITEM])
    assert denied.value.status_code == 403
