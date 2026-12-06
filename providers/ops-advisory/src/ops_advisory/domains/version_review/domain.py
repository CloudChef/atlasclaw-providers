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


def _support_cacheable(report: dict[str, Any]) -> bool:
    """Cache a support conclusion only when it can expire by itself.

    Active support needs a recorded end date, which is the refresh trigger for
    an entry without time-based expiry. Ended support needs evidence.
    """
    if report["support"] in _ACTIVE_SUPPORT:
        return bool(report.get("support_end_date"))
    return report["support"] == "ended" and bool(report.get("support_end_date") or report.get("support_sources"))


class VersionReview:
    """Domain for ``POST version-reviews`` and the ``version-review`` Skill.

    Modes:
        ``support``: vendor support state and end date; no time-based expiry,
        refreshed once the recorded support phase has ended.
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

    def is_fresh(self, payload: dict[str, Any], options: ReviewOptions, today: str) -> bool:
        """Expire an active support conclusion once its recorded phase end has passed."""
        end = payload.get("support_end_date")
        if payload.get("support") in _ACTIVE_SUPPORT and isinstance(end, str) and end:
            return today[: len(end)] <= end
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
        question = ("Is each version supported, until when, and which published High/Critical advisories overlap "
                    "that product release or series?" if cve
                    else "Is each version supported, and what is its support end date?")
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
        for index in range(len(identities)):
            value = raw.get(str(index))
            try:
                if not isinstance(value, dict):
                    raise ValueError("missing_item_report")
                analyses[index] = self._analysis(dict(value), options.mode == CVE_MODE)
            except (ValueError, ValidationError) as exc:
                analyses[index] = exc
        return analyses

    @staticmethod
    def _analysis(fields: dict[str, Any], cve: bool) -> Analysis:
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
        if warnings:
            report["warnings"] = warnings
        if cve:
            complete = any(report[f] != "unknown" and report[f"{f}_sources"] for f in ("support", "security"))
        else:
            complete = _support_cacheable(report)
        return Analysis(report=report, cacheable=complete and not warnings and not result.retry_needed)

    def present(self, identity: dict[str, str], report: dict[str, Any], options: ReviewOptions,
                today: str) -> dict[str, Any]:
        facts = reference_for(identity, today)
        if facts:
            return {**report, **facts, "support_provenance": "vendor_reference"}
        return {**report, "support_provenance": "model_unverified"}

    def derived(self, identity: dict[str, str], report: dict[str, Any],
                options: ReviewOptions) -> list[DerivedEntry]:
        """Reuse a complete support conclusion from a full review for support-only requests."""
        if options.mode != CVE_MODE or not _support_cacheable(report):
            return []
        payload = {field: report[field] for field in SUPPORT_FIELDS}
        return [DerivedEntry(namespace=f"{self.name}:{SUPPORT_MODE}", identity=identity, payload=payload)]
