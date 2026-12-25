"""Validated atomic billing-analysis inputs."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class BillingQuery(BaseModel):
    """Describe billing grouping, time selection, and permission-scoped filters."""

    model_config = ConfigDict(extra="forbid")
    category: Literal["TOP_SPEND", "COST_AGGREGATE", "COST_TREND"] = Field(
        default="COST_AGGREGATE",
        description="COST_AGGREGATE: complete grouped distribution by business group, project, cloud account, or owner. "
                    "TOP_SPEND: Top-N ranked leaderboard only. COST_TREND: time-series trend over DAY, WEEK, or MONTH.",
    )
    group_field: Literal["externalId", "externalName", "resourceId", "businessGroupId", "projectId", "cloudEntryId", "ownerId", "chargeModelType"] = "externalId"
    period: Literal["last_month", "this_month", "last_7_days", "last_30_days", "custom"] | None = None
    start_date: str | None = None
    end_date: str | None = None
    top_number: int = Field(default=10, ge=1, le=100, strict=True)
    time_interval: Literal["DAY", "WEEK", "MONTH"] = "DAY"
    business_group_ids: list[str] = Field(default_factory=list)
    project_ids: list[str] = Field(default_factory=list)
    cloud_entry_ids: list[str] = Field(default_factory=list)
    owner_ids: list[str] = Field(default_factory=list)
