# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""OS and software version support lifecycle and High/Critical advisory review."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from pydantic import ValidationError

from ...catalog import identity_key, normalize_identity
from ...ports import Analysis, DerivedEntry, Prompt, ReviewOptions
from .schemas import (
    OUTPUT_INSTRUCTIONS,
    SECURITY_INSTRUCTIONS,
    SUPPORT_FIELDS,
    SUPPORT_INSTRUCTIONS,
    Assessment,
    SupportReport,
)

SUPPORT_MODE = "support"
CVE_MODE = "cve"
_REFERENCES = Path(__file__).resolve().parent / "references" / "lifecycle.json"
_ACTIVE_SUPPORT = frozenset({"supported", "conditional"})


@lru_cache(maxsize=1)
def _reference_records() -> tuple[dict[str, Any], ...]:
    return tuple(json.loads(_REFERENCES.read_text(encoding="utf-8")))


def reference_for(identity: dict[str, str], today: str) -> Optional[dict[str, Any]]:
    """Return reviewed vendor support facts for an exact identity inside their validity window."""
    for record in _reference_records():
        if record["item"] == identity and record["from"] <= today and (record["until"] is None or today < record["until"]):
            return dict(record["support"])
    return None


def _url(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a source URL")
    url = value.strip()
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("Evidence requires an HTTP(S) source URL")
    return url


def _strip_fence(text: str) -> str:
    encoded = text.strip()
    if encoded.startswith("```") and encoded.endswith("```"):
        encoded = encoded[3:-3].strip()
        if encoded.lower().startswith("json"):
            encoded = encoded[4:].strip()
    return encoded


def _lifecycle_cutoff_dates(report: dict[str, Any]) -> tuple[str, ...]:
    """Return non-empty recorded lifecycle cutoff dates (eol_date / eos_date)."""
    return tuple(
        value.strip()
        for field in ("eol_date", "eos_date")
        if isinstance((value := report.get(field)), str) and value.strip()
    )


def _cutoff_in_future(end: str, today: str) -> bool:
    """Return True when a YYYY-MM or YYYY-MM-DD cutoff date has not passed as of today."""
    return today[: len(end)] <= end


def _has_unexpired_cutoff(report: dict[str, Any], today: str) -> bool:
    """Return True when at least one recorded cutoff date has not passed as of today."""
    return any(_cutoff_in_future(end, today) for end in _lifecycle_cutoff_dates(report))


def _date_before(first: str, second: str) -> bool:
    """Return True when first is strictly earlier than second at their common precision."""
    prefix = min(len(first), len(second))
    return first[:prefix] < second[:prefix]


def _is_contradictory_ended(report: dict[str, Any], today: str, *, has_support_plan: bool = False) -> bool:
    """Return True when an ended classification contradicts recorded unexpired cutoff dates."""
    if report.get("support") != "ended":
        return False
    if has_support_plan:
        eos = report.get("eos_date")
        return isinstance(eos, str) and bool(eos.strip()) and _cutoff_in_future(eos.strip(), today)
    return _has_unexpired_cutoff(report, today)


def _support_cacheable(report: dict[str, Any], today: str, *, has_support_plan: bool = False) -> bool:
    """Cache a support conclusion only when it can expire cleanly on its own.

    Active support needs at least one recorded cutoff date (eol_date or eos_date)
    that has not already passed; otherwise storing it would cause immediate cache
    misses on every read. Ended support needs a date or source evidence and must
    not carry a contradictory unexpired cutoff date.
    """
    dates = _lifecycle_cutoff_dates(report)
    if report["support"] in _ACTIVE_SUPPORT:
        return bool(dates) and _has_unexpired_cutoff(report, today)
    return (
        report["support"] == "ended"
        and bool(dates or report.get("support_sources"))
        and not _is_contradictory_ended(report, today, has_support_plan=has_support_plan)
    )


class VersionReview:
    """Domain for ``POST version-reviews`` and the ``version-review`` Skill.

    Modes:
        ``support``: vendor support state, EOL and EOS dates; no time-based expiry,
        refreshed once all recorded lifecycle cutoff dates have passed.
        ``cve``: support plus High/Critical advisories; 24 hour retention.
    """

    name = "version-review"

    @staticmethod
    def options(*, check_cve: bool, cache_only: bool) -> ReviewOptions:
        if not isinstance(check_cve, bool) or not isinstance(cache_only, bool):
            raise ValueError("check_cve and cache_only must be booleans")
        return ReviewOptions(mode=CVE_MODE if check_cve else SUPPORT_MODE, cache_only=cache_only)

    def normalize(self, raw: Any) -> dict[str, str]:
        return normalize_identity(raw)

    def key(self, identity: dict[str, str]) -> str:
        return identity_key(identity)

    def namespace(self, options: ReviewOptions) -> str:
        return f"{self.name}:{options.mode}"

    def is_fresh(self, payload: dict[str, Any], options: ReviewOptions, today: str, *,
                 identity: Optional[dict[str, str]] = None) -> bool:
        """Keep a cached conclusion fresh only when it uses the eol_date/eos_date schema,
        is not a contradictory ended record with future dates, and (for active support)
        at least one recorded cutoff date has not passed.
        """
        if "eol_date" not in payload or "eos_date" not in payload:
            return False
        if _is_contradictory_ended(payload, today, has_support_plan=bool((identity or {}).get("support_plan"))):
            return False
        if payload.get("support") in _ACTIVE_SUPPORT:
            dates = _lifecycle_cutoff_dates(payload)
            if dates:
                return _has_unexpired_cutoff(payload, today)
            if options.mode == SUPPORT_MODE:
                return False
        return True

    def reference(self, identity: dict[str, str], options: ReviewOptions, today: str) -> Optional[dict[str, Any]]:
        # Reviewed vendor facts fully answer the support question; advisories still need research.
        if options.mode != SUPPORT_MODE:
            return None
        return reference_for(identity, today)

    def prompt(self, identities: list[dict[str, str]], options: ReviewOptions, today: str) -> Prompt:
        cve = options.mode == CVE_MODE
        schema = Assessment if cve else SupportReport
        system_prompt = "\n\n".join([
            SUPPORT_INSTRUCTIONS,
            SECURITY_INSTRUCTIONS if cve else "Only answer the support question.",
            OUTPUT_INSTRUCTIONS,
        ])
        question = (
            "Is each version supported, what are its EOL (eol_date) and EOS (eos_date) dates, and which published "
            "High/Critical advisories overlap that product release or series?"
            if cve
            else "Is each version supported, and what are its EOL (eol_date) and EOS (eos_date) dates?"
        )
        request = {
            "question": question,
            "date": today,
            "items": {str(index): {"item": identity} for index, identity in enumerate(identities)},
            "report_schema": schema.model_json_schema(),
        }
        return Prompt(system_prompt=system_prompt, prompt=json.dumps(request, ensure_ascii=False))

    def parse(self, output: str, identities: list[dict[str, str]], options: ReviewOptions,
              today: str) -> dict[int, Analysis | Exception]:
        raw = json.loads(_strip_fence(output))
        if not isinstance(raw, dict):
            raise ValueError("Expected reports keyed by index")
        analyses: dict[int, Analysis | Exception] = {}
        for index, identity in enumerate(identities):
            value = raw.get(str(index))
            try:
                if not isinstance(value, dict):
                    raise ValueError("missing_item_report")
                analyses[index] = self._analysis(
                    dict(value),
                    options.mode == CVE_MODE,
                    today=today,
                    has_support_plan=bool(identity.get("support_plan")),
                )
            except (ValueError, ValidationError) as exc:
                analyses[index] = exc
        return analyses

    @staticmethod
    def _analysis(
        fields: dict[str, Any],
        cve: bool,
        *,
        today: str,
        has_support_plan: bool = False,
    ) -> Analysis:
        warnings: list[dict[str, str]] = []
        for field in ("support_sources", "security_sources") if cve else ("support_sources",):
            sources = fields.get(field) or []
            fields[field] = []
            for source in sources if isinstance(sources, list) else [sources]:
                try:
                    fields[field].append(_url(source))
                except ValueError:
                    warnings.append({"field": field, "rule": "invalid_url"})
        if cve:
            findings = fields.get("findings")
            if isinstance(findings, list):
                for pos, finding in enumerate(findings):
                    try:
                        _url(finding.get("source") if isinstance(finding, dict) else None)
                    except ValueError:
                        warnings.append({"field": f"findings.{pos}.source", "rule": "invalid_url"})
            security = fields.get("security")
            if security == "affected" and not fields["security_sources"]:
                warnings.append({"field": "security_sources", "rule": "missing_valid_security_source"})
                fields.update(security="unknown", findings=[], security_basis="Missing valid security advisory source URL.")
            elif any(w["field"].startswith("findings.") for w in warnings):
                fields.update(security="unknown", findings=[], security_basis="Advisory finding source URL is invalid and could not be verified.")
            elif security == "affected" and not findings:
                warnings.append({"field": "findings", "rule": "missing_findings"})
                fields.update(security="unknown", findings=[], security_basis="Marked affected without any specific advisory findings.")
            elif security != "affected" and findings:
                warnings.append({"field": "findings", "rule": "unexpected_findings"})
                fields["findings"] = []
        result = (Assessment if cve else SupportReport).model_validate(fields)
        report = result.model_dump(mode="json", exclude={"retry_needed"})
        # Reject contradictory ended classifications carrying unexpired cutoff dates.
        if _is_contradictory_ended(report, today, has_support_plan=has_support_plan):
            warnings.append({"field": "support", "rule": "ended_with_future_cutoff"})
            eos_val = report.get("eos_date")
            report["support"] = (
                "supported" if isinstance(eos_val, str) and _cutoff_in_future(eos_val, today) else "conditional"
            )
        eol_val, eos_val = report.get("eol_date"), report.get("eos_date")
        if isinstance(eol_val, str) and isinstance(eos_val, str) and _date_before(eol_val, eos_val):
            warnings.append({"field": "eol_date", "rule": "eol_before_eos"})
        if warnings:
            report["warnings"] = warnings
        if cve:
            complete = any(report[f] != "unknown" and report[f"{f}_sources"] for f in ("support", "security"))
        else:
            complete = _support_cacheable(report, today, has_support_plan=has_support_plan)
        return Analysis(report=report, cacheable=complete and not warnings and not result.retry_needed)

    def present(self, identity: dict[str, str], report: dict[str, Any], options: ReviewOptions,
                today: str) -> dict[str, Any]:
        facts = reference_for(identity, today)
        if facts:
            return {**report, **facts, "support_provenance": "vendor_reference"}
        return {**report, "support_provenance": "model_unverified"}

    def derived(self, identity: dict[str, str], report: dict[str, Any],
                options: ReviewOptions, today: str) -> list[DerivedEntry]:
        """Reuse a complete support conclusion from a full review for support-only requests."""
        has_plan = bool(identity.get("support_plan"))
        if options.mode != CVE_MODE or not _support_cacheable(report, today, has_support_plan=has_plan):
            return []
        payload = {field: report[field] for field in SUPPORT_FIELDS}
        return [DerivedEntry(namespace=f"{self.name}:{SUPPORT_MODE}", identity=identity, payload=payload)]
