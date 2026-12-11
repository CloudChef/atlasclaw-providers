# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Version review through the shared pipeline and Core's database-backed cache."""

import sqlite3

import pytest

from conftest import FakeModel, make_context, provider_cache
from ops_advisory.catalog import identity_key
from ops_advisory.domains.version_review import VersionReview
from ops_advisory.pipeline import run_review
from ops_advisory.service import ReviewRequestError, review_versions

SOURCE = "https://example.org/lifecycle"
ITEM = {"kind": "os", "product": "ExampleOS", "version": "1.0"}


def support(eol="2001-12-31", eos="2001-12-31", status="ended"):
    return {"support": status, "support_basis": "Vendor policy", "support_sources": [SOURCE],
            "eol_date": eol, "eos_date": eos, "retry_needed": False}


def assessment(**overrides):
    return {**support(), "security": "none_found", "security_basis": "Advisories reviewed",
            "security_sources": [SOURCE], "findings": [], **overrides}


def answer_all(report_for):
    return lambda batch, cve: {str(i): report_for(item, cve) for i, item in enumerate(batch)}


@pytest.mark.asyncio
async def test_cache_hits_support_seeding_partial_batches_and_references(database):
    model = FakeModel(answer_all(lambda item, cve: assessment(support="supported", eol_date="2099-05", eos_date="2098-05") if cve else support()))
    context = make_context(provider_cache(), model)

    # cache_only miss and curated vendor reference never call the model.
    assert (await review_versions(context, items=[ITEM], cache_only=True))["needs_analysis"] == [ITEM]
    domain = VersionReview()
    ref = await run_review(
        domain,
        ["MySQL 5.6", "Ubuntu 22.04"],
        domain.options(check_cve=False, cache_only=True),
        cache=provider_cache(),
        model=model,
        today="2026-04-20",
    )
    mysql_ref, ubuntu_ref = ref["results"][0], ref["results"][1]
    assert mysql_ref["cache"] == "reference" and mysql_ref["report"]["support_provenance"] == "vendor_reference"
    assert mysql_ref["report"]["eol_date"] == "2021-02-05" and mysql_ref["report"]["eos_date"] == "2021-02-05"
    assert "support_end_date" not in mysql_ref["report"]
    assert ubuntu_ref["cache"] == "reference"
    assert ubuntu_ref["report"]["eol_date"] == "2032-04" and ubuntu_ref["report"]["eos_date"] == "2027-05"
    assert model.batches == []

    # Cold full review deduplicates, caches CVE (86400s), and seeds lifecycle cache (no TTL).
    cold = await review_versions(context, items=[ITEM, dict(ITEM)])
    assert cold["errors"] == [] and cold["analysis_attempts"] == 1 and len(model.batches) == 1
    assert model.require_web_search_calls == [False]
    assert cold["results"][0]["cache"] == "stored" and cold["ttl_seconds"] == 86400
    assert cold["results"][0]["report"]["support_provenance"] == "model_unverified"

    warm = await review_versions(context, items=[ITEM])
    assert warm["results"][0]["cache"] == "hit" and warm["analysis_attempts"] == 0
    support_only = await review_versions(context, items=[ITEM], check_cve=False)
    assert support_only["results"][0]["cache"] == "hit" and support_only["ttl_seconds"] is None
    assert support_only["results"][0]["report"]["eol_date"] == "2099-05"
    assert support_only["results"][0]["report"]["eos_date"] == "2098-05"
    assert "security" not in support_only["results"][0]["report"]
    assert len(model.batches) == 1

    # Partial hits send only misses in one batch and preserve input order.
    second, third = {**ITEM, "version": "2.0"}, {**ITEM, "version": "3.0"}
    mixed = await review_versions(context, items=[ITEM, third, second], check_cve=False)
    assert [r["cache"] for r in mixed["results"]] == ["hit", "stored", "stored"]
    assert [r["item"]["version"] for r in mixed["results"]] == ["1.0", "3.0", "2.0"]
    assert len(model.batches) == 2 and sorted(i["version"] for i in model.batches[-1]) == ["2.0", "3.0"]


@pytest.mark.asyncio
async def test_support_refreshes_only_after_all_recorded_cutoffs_pass(database):
    model = FakeModel(answer_all(lambda item, cve: support(eol="2099-01", eos="2098-01", status="supported")))
    context = make_context(provider_cache(), model)
    await review_versions(context, items=[ITEM], check_cve=False)

    # When only eos_date has passed but eol_date is still in the future, cache remains fresh (no re-query).
    with sqlite3.connect(database) as db:
        db.execute("UPDATE extension_cache_entries SET payload = json_set(payload, '$.eos_date', '2001-01')")
    still_fresh = await review_versions(context, items=[ITEM], check_cve=False)
    assert still_fresh["results"][0]["cache"] == "hit" and len(model.batches) == 1

    # Reverse: eol_date passed while eos_date is still in the future -> still fresh.
    with sqlite3.connect(database) as db:
        db.execute("UPDATE extension_cache_entries SET payload = json_set(payload, '$.eol_date', '2001-01', '$.eos_date', '2099-01')")
    reverse_fresh = await review_versions(context, items=[ITEM], check_cve=False)
    assert reverse_fresh["results"][0]["cache"] == "hit" and len(model.batches) == 1

    # Once both eol_date and eos_date have passed, cache expires and refreshes via the model.
    with sqlite3.connect(database) as db:
        db.execute("UPDATE extension_cache_entries SET payload = json_set(payload, '$.eos_date', '2001-01')")
    refreshed = await review_versions(context, items=[ITEM], check_cve=False)
    assert refreshed["results"][0]["cache"] == "stored" and len(model.batches) == 2

    # Legacy cached payload without eol_date/eos_date keys is rejected as stale (even for ended) and refreshed.
    with sqlite3.connect(database) as db:
        db.execute(
            "UPDATE extension_cache_entries SET payload = ?",
            ('{"support":"ended","support_basis":"old","support_sources":["https://example.org"],"support_end_date":"2020-01-01"}',),
        )
    migrated = await review_versions(context, items=[ITEM], check_cve=False)
    assert migrated["results"][0]["cache"] == "stored" and len(model.batches) == 3
    assert "support_end_date" not in migrated["results"][0]["report"]
    assert migrated["results"][0]["report"]["eol_date"] == "2099-01"

    # Mixed YYYY-MM / YYYY-MM-DD precision boundary & single-date active freshness.
    domain = VersionReview()
    support_opts = domain.options(check_cve=False, cache_only=False)
    mixed_payload = support(eol="2027-05", eos="2027-05-15", status="supported")
    assert domain.is_fresh(mixed_payload, support_opts, "2027-05-20") is True
    assert domain.is_fresh(mixed_payload, support_opts, "2027-06-01") is False
    single_date = support(eol=None, eos="2027-05-15", status="supported")
    assert domain.is_fresh(single_date, support_opts, "2027-05-15") is True
    assert domain.is_fresh(single_date, support_opts, "2027-05-16") is False
    assert domain.is_fresh(support(eol=None, eos=None, status="conditional"), support_opts, "2026-04-20") is False
    assert domain.is_fresh(support(eol=None, eos=None, status="conditional"), domain.options(check_cve=True, cache_only=False), "2026-04-20") is True


@pytest.mark.asyncio
async def test_invalid_incomplete_and_unparseable_answers_are_not_cached(database):
    def answer(batch, cve):
        reports = {}
        for index, item in enumerate(batch):
            if item["version"] == "bad-link":
                reports[str(index)] = {**support(), "support_sources": ["Vendor docs", SOURCE]}
            elif item["version"] == "bad-status":
                reports[str(index)] = {**support(), "support": "invalid"}
            elif item["version"] == "no-end":
                reports[str(index)] = support(eol=None, eos=None, status="supported")
            elif item["version"] == "past-conditional":
                reports[str(index)] = support(eol=None, eos="2020-01-01", status="conditional")
        return reports

    context = make_context(provider_cache(), FakeModel(answer))
    items = [{**ITEM, "version": "bad-link"}, {**ITEM, "version": "bad-status"}, {**ITEM, "version": "no-end"}, {**ITEM, "version": "past-conditional"}, "CentOS 8"]
    result = await review_versions(context, items=items, check_cve=False)
    assert [r["cache"] for r in result["results"]] == ["uncached", "uncached", "uncached"]
    assert result["results"][0]["report"]["warnings"] == [{"field": "support_sources", "rule": "invalid_url"}]
    codes = [(e["code"], e.get("details")) for e in result["errors"]]
    assert ("invalid_identity", None) in codes
    assert ("analysis_failed", [{"field": "support", "rule": "literal_error"}]) in codes
    assert (await review_versions(context, items=[items[0], items[2], items[3]], check_cve=False, cache_only=True))["needs_analysis"] == [items[0], items[2], items[3]]

    # Affected without valid advisory URL downgrades to unknown and is not cached.
    finding = {"id": "CVE-2099-0001", "severity": "critical", "severity_basis": "CVSS 9.8",
               "affected_versions": "1.0", "fixed_version": None, "source": "not a url"}
    downgraded = await review_versions(
        make_context(provider_cache(), FakeModel(answer_all(lambda item, cve: assessment(security="affected", findings=[finding])))),
        items=[ITEM],
    )
    assert downgraded["results"][0]["report"]["security"] == "unknown" and downgraded["results"][0]["cache"] == "uncached"

    # Unparseable output reports analysis_failed.
    broken = await review_versions(make_context(provider_cache(), FakeModel(lambda batch, cve: "not json")), items=[ITEM], check_cve=False)
    assert broken["errors"][0]["code"] == "analysis_failed" and broken["needs_analysis"] == [ITEM]


@pytest.mark.asyncio
async def test_contradictory_ended_and_support_plan_cache_behavior(database):
    cache = provider_cache()

    def contradictory(batch, cve):
        return {
            "0": support(eol="2099-01-11", eos="2022-01-11", status="ended"),
            "1": support(eol="2099-05-31", eos="2098-05-31", status="ended"),
            "2": support(eol="2098-01-01", eos="2099-01-01", status="supported"),
        }

    items = [{**ITEM, "version": "10.0"}, {**ITEM, "version": "11.0"}, {**ITEM, "version": "12.0"}]
    res = await review_versions(make_context(cache, FakeModel(contradictory)), items=items, check_cve=False)
    assert [r["cache"] for r in res["results"]] == ["uncached", "uncached", "uncached"]
    assert res["results"][0]["report"]["support"] == "conditional"
    assert res["results"][0]["report"]["warnings"] == [{"field": "support", "rule": "ended_with_future_cutoff"}]
    assert res["results"][1]["report"]["support"] == "supported"
    assert res["results"][1]["report"]["warnings"] == [{"field": "support", "rule": "ended_with_future_cutoff"}]
    assert res["results"][2]["report"]["warnings"] == [{"field": "eol_date", "rule": "eol_before_eos"}]

    # Previously poisoned ended cache row with future eol_date is rejected by is_fresh and refreshed.
    model = FakeModel(answer_all(lambda item, cve: support(eol="2099-01-09", eos="2024-01-09", status="conditional")))
    await review_versions(make_context(cache, model), items=[ITEM], check_cve=False)
    with sqlite3.connect(database) as db:
        db.execute("UPDATE extension_cache_entries SET payload = json_set(payload, '$.support', 'ended')")
    healed = await review_versions(make_context(cache, model), items=[ITEM], check_cve=False)
    assert healed["results"][0]["cache"] == "stored" and healed["results"][0]["report"]["support"] == "conditional"
    assert len(model.batches) == 2

    # Explicit support_plan ended (eos_date past, extended eol_date future) caches and hits cleanly.
    planned_item = {**ITEM, "version": "13.0", "support_plan": "standard"}
    plan_model = FakeModel(answer_all(lambda item, cve: support(eol="2099-05-31", eos="2024-05-31", status="ended")))
    first = await review_versions(make_context(cache, plan_model), items=[planned_item], check_cve=False)
    second = await review_versions(make_context(cache, plan_model), items=[planned_item], check_cve=False)
    assert first["results"][0]["cache"] == "stored" and first["results"][0]["report"]["support"] == "ended"
    assert second["results"][0]["cache"] == "hit" and len(plan_model.batches) == 1


@pytest.mark.asyncio
async def test_busy_lease_request_validation_and_permission_check(database):
    cache = provider_cache()
    other = {**ITEM, "version": "2.0"}
    await cache.claim("version-review:support", identity_key(ITEM), "othernode")
    model = FakeModel(answer_all(lambda item, cve: support()))
    domain = VersionReview()

    async def call_model(prompt):
        return (await model.run_grounded_text(prompt=prompt.prompt, system_prompt=prompt.system_prompt)).output

    result = await run_review(
        domain, [ITEM, other], domain.options(check_cve=False, cache_only=False),
        cache=cache, model=call_model, busy_wait_seconds=0,
    )
    assert result["errors"] == [{"item": ITEM, "code": "analysis_busy"}]
    assert result["needs_analysis"] == [ITEM] and model.batches == [[other]]

    context = make_context(cache, model)
    for kwargs in ({"items": []}, {"items": "Ubuntu 22.04"}, {"items": [ITEM], "check_cve": "no"}):
        with pytest.raises(ReviewRequestError):
            await review_versions(context, **kwargs)
    with pytest.raises(ReviewRequestError) as denied:
        await review_versions(make_context(cache, model, operations=()), items=[ITEM])
    assert denied.value.status_code == 403
