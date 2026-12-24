"""Shared snapshot and coverage contracts for chainable data-domain queries."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


class DatasetCoverage(BaseModel):
    """Describe source coverage, independently of the limited LLM preview."""

    total: int | None = Field(default=None, ge=0)
    fetched: int = Field(ge=0)
    complete: bool
    reason: str | None = None
    as_of: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Dataset(BaseModel):
    """Carry a bounded table, source provenance, and its computed summary."""

    title: str
    source_tool: str
    query_params: dict[str, Any] = Field(default_factory=dict)
    coverage: DatasetCoverage
    unit: str | None = None
    currency: str | None = None
    columns: list[str] = Field(min_length=1, max_length=50)
    column_types: dict[str, Literal["text", "integer", "decimal", "percentage"]] = Field(default_factory=dict)
    rows: list[dict[str, Any]] = Field(max_length=10000)
    summary: dict[str, Any] = Field(default_factory=dict)


def make_dataset(title: str, source_tool: str, rows: list[dict[str, Any]], *,
                 query_params: dict[str, Any], total: int | None, complete: bool,
                 reason: str | None = None, summary: dict[str, Any] | None = None,
                 unit: str | None = None, currency: str | None = None,
                 columns: list[str] | None = None,
                 column_types: dict[str, Literal["text", "integer", "decimal", "percentage"]] | None = None) -> Dataset:
    """Build a dataset from rows and explicit coverage; invalid limits raise ValueError."""
    columns = columns or list(dict.fromkeys(key for row in rows for key in row)) or ["Record"]
    return Dataset(title=title, source_tool=source_tool, query_params=query_params,
                   coverage=DatasetCoverage(total=total, fetched=len(rows), complete=complete, reason=reason),
                   unit=unit, currency=currency, columns=columns, column_types=column_types or {},
                   rows=rows, summary=summary or {})
