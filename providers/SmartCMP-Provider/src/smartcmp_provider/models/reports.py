"""Validated builtin-report and general exporter inputs."""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Literal
from pydantic import BaseModel, Field, ConfigDict, model_validator


class ReportFormat(str, Enum):
    """Identify supported report file formats."""

    XLSX = "xlsx"
    CSV = "csv"
    MD = "md"


class BuiltinReportId(str, Enum):
    """Whitelist verified SmartCMP builtin report identifiers."""

    OVERVIEW_RESOURCE = "overview_resource"
    OVERVIEW_ALL_RESOURCE = "overview_all_resource"
    EXPIRED_RESOURCE = "expired_resource"
    IPPOOL = "ippool"
    VSPHERE_STORAGE = "vsphere_storage"
    COST_CENTER_CHARGE = "cost_center_charge"
    PUBLIC_CLOUD_ACCOUNT_COST = "public_cloud_account_cost"


class BuiltinReportQuery(BaseModel):
    """Validate a builtin report and its endpoint-specific optional parameters."""

    model_config = ConfigDict(extra="forbid")
    report_id: BuiltinReportId
    params: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_params(self) -> "BuiltinReportQuery":
        """Return the validated query; reject parameters outside the endpoint allowlist."""
        allowed = {
            BuiltinReportId.COST_CENTER_CHARGE: {"costCenterId", "startDate", "endDate"},
            BuiltinReportId.PUBLIC_CLOUD_ACCOUNT_COST: {"accountId", "startDate", "endDate"},
        }.get(self.report_id, set())
        if set(self.params) - allowed:
            raise ValueError("Unsupported parameters for the selected builtin report.")
        return self


class ArithmeticColumn(BaseModel):
    """Define Decimal arithmetic over two raw dataset columns."""

    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1)
    op: Literal["diff", "sum", "ratio"]
    left: str
    right: str
    type: Literal["decimal", "integer", "percentage"] = "decimal"
    label: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def default_ratio_type(self) -> "ArithmeticColumn":
        """Return this definition with percentage formatting for an untyped ratio."""
        if self.op == "ratio" and "type" not in self.model_fields_set:
            self.type = "percentage"
        return self


class MapColumn(BaseModel):
    """Define string-key lookup over one raw column with an optional default."""

    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1)
    op: Literal["map"]
    source: str
    mapping: dict[str, str]
    default: str = ""
    label: str | None = Field(default=None, min_length=1)


class ConstantColumn(BaseModel):
    """Define a static text annotation column."""

    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1)
    op: Literal["constant"]
    value: str
    label: str | None = Field(default=None, min_length=1)


class DatasetReportReference(BaseModel):
    """Select, derive, and label columns from an immutable dataset snapshot."""

    model_config = ConfigDict(extra="forbid", strict=True)
    dataset_ref: str
    sheet_name: str = ""
    columns: list[str] = Field(default_factory=list, min_length=1)
    column_labels: dict[str, str] = Field(default_factory=dict)
    extra_columns: list[Annotated[ArithmeticColumn | MapColumn | ConstantColumn, Field(discriminator="op")]] = Field(default_factory=list)


class CustomReportSheet(BaseModel):
    """Describe one bounded table and its readable summary metrics."""

    name: str
    columns: list[str] = Field(min_length=1, max_length=50)
    column_types: dict[str, Literal["text", "integer", "decimal", "percentage"]] = Field(default_factory=dict)
    raw_columns: dict[str, str] | None = None
    rows: list[list[Any] | dict[str, Any]] = Field(default_factory=list, max_length=10000)
    summary_metrics: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CustomReportSpec(BaseModel):
    """Describe report presentation, provenance, and one or more tables."""

    title: str
    subtitle: str = ""
    filters_summary: str = ""
    language: Literal["en", "zh"] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    sheets: list[CustomReportSheet] = Field(min_length=1, max_length=10)


class ExportedReportResult(BaseModel):
    """Describe an exclusively created report artifact."""

    filename: str
    metadata_filename: str | None = None
    path: str
    format: ReportFormat
    sheet_count: int
    row_count: int
    byte_size: int
    summary: str
