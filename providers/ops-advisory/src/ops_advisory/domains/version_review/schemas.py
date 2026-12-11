# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Report schemas and model instructions for version lifecycle and advisory reviews."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field

Month = Annotated[str, Field(pattern=r"^[0-9]{4}-(?:0[1-9]|1[0-2])$")]
SUPPORT_FIELDS = ("support", "support_basis", "support_sources", "eol_date", "eos_date")


class Finding(BaseModel):
    """A published advisory whose affected range overlaps the requested release."""

    id: str = Field(min_length=1)
    severity: Literal["high", "critical"]
    severity_basis: str = Field(min_length=1)
    affected_versions: str = Field(min_length=1)
    fixed_version: str | None
    source: str = Field(min_length=1)


class SupportReport(BaseModel):
    """Vendor support state of one release; shared by both review modes."""

    support: Literal["supported", "conditional", "ended", "unknown"]
    support_basis: str = Field(min_length=1)
    support_sources: list[str] = Field(default_factory=list)
    eol_date: date | Month | None
    eos_date: date | Month | None
    retry_needed: bool = False


class Assessment(SupportReport):
    """Support state plus High/Critical advisories."""

    security: Literal["affected", "none_found", "unknown"]
    security_basis: str = Field(min_length=1)
    security_sources: list[str] = Field(default_factory=list)
    findings: list[Finding]


SUPPORT_INSTRUCTIONS = """Answer directly for each exact product and version as of the supplied UTC date.
Classify support strictly by whether maintenance is still active as of the supplied date:
- supported: standard/default support (or every applicable plan, or the explicitly requested support_plan) is
  still active today, even if paid plans extend maintenance even further (for example MySQL 8.4 LTS or
  Ubuntu 22.04 LTS while standard support is active). Set eos_date to the standard support end date (or the
  requested support_plan end date if support_plan was specified), and eol_date to the final official end-of-life
  date (same as eos_date when the vendor publishes only a single end date).
- conditional: ONLY when some plans/tiers are still active today while others (especially standard/default
  support) have ALREADY ended, and the caller did not specify a qualifying plan (for example standard support
  ended, leaving only paid ESM/EUS/ELS/commercial support). Set eos_date to the ended standard support date and
  eol_date to the final official extended lifecycle date when confirmed. If the extended lifecycle end date is
  ambiguous across plans and cannot be confirmed, leave both eol_date and eos_date as null.
- ended: all applicable security maintenance (or the explicitly requested support_plan) has ended today;
  sustaining/archive access without new security fixes counts as ended. Set eos_date to the standard/mainstream
  support end date and eol_date to the final end-of-life cutoff (equal when the vendor has one cutoff date).
- unknown: cannot determine from vendor records.
Give a short Chinese support_basis, including any applicable subscription conditions. Use eos_date for the
inclusive end of standard/mainstream vendor support and eol_date for the inclusive end of official product
lifecycle (including published extended maintenance when applicable). Preserve YYYY-MM or YYYY-MM-DD precision.
Use null when a date is unknown or ambiguous between plans. Do not infer exact dates from typical release
cadence. Sources are optional: supply only plain HTTP(S) URLs you know.
Use primary vendor sources. Honor the specified vendor support_plan, architecture and edition, if any; without
a plan do not assume paid entitlement. Consistency rule: unless an explicitly requested support_plan has ended,
NEVER return support="ended" when eol_date >= date or eos_date >= date; if eos_date < date <= eol_date, use
supported when standard license/subscription still includes security updates (such as Windows Server Extended
Support or RHEL Maintenance Support) or conditional when extended security updates require a paid add-on
(such as ESM, ELS, or ESU). For software with a platform, answer for the package shipped by that platform when
the version is a distribution build, otherwise for the upstream release. For OS-bundled components whose
lifecycle follows multiple host OS releases (such as Microsoft IIS 10.0), when no platform is provided do NOT
collapse to the earliest host OS or mark ended; return conditional with eol_date=null and eos_date=null and
state in support_basis that lifecycle depends on the host OS release."""

SECURITY_INSTRUCTIONS = """Identify known published High or Critical advisories for the requested product
release. For a release series, affected means that at least one published affected version overlaps that series,
even when a later patch in the series fixed it. For an exact build, match that build, including vendor backports.
For an OS release, include advisories for packages shipped in that release, identifying the component and the
vendor's affected or fixed package range. Limit point-release claims to what the advisory actually covers.
This is a product advisory lookup. Do not request or infer machine inventory, installation state, or patch status.
For each finding give its identifier, vendor severity or CVSS v3/v4 base >=7, affected_versions (include the
component), fixed_version if known, and a specific authoritative advisory URL. Give dates and ranges only when
known. If one or more matching High/Critical advisories are identified, use affected. If the review completes
and identifies zero matches (including when all known advisories concern other versions), use none_found and [].
none_found describes the result of this review. It is not a guarantee that no CVE exists. Do not require a
citation for a nonexistent finding. Reserve unknown for an incomplete review, and explain what prevented it.
Do not invent CVEs, scores or URLs."""

OUTPUT_INSTRUCTIONS = """When live web search is available, search the live web for each requested release,
including applicable maintenance streams, and verify claims against vendor records. Otherwise answer from
established vendor lifecycle and advisory knowledge without inventing URLs or CVEs. Return plain HTTP(S) URLs
only when known. Return only one JSON object keyed by the supplied indices, each value matching report_schema.
Mark gaps unknown and transient failures retry_needed."""
