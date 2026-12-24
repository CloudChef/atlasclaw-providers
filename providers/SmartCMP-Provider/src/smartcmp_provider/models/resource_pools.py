"""Inputs for read-only resource-pool capacity analysis."""

from typing import Literal
from pydantic import BaseModel, Field, model_validator


class ResourcePoolUsageQuery(BaseModel):
    """Validate the capacity metric and percentage thresholds."""

    sort_by: Literal["storage", "cpu", "memory", "server"] | None = None
    warning_threshold: float = Field(default=80, ge=0, le=100)
    critical_threshold: float = Field(default=90, ge=0, le=100)

    @model_validator(mode="after")
    def validate_thresholds(self) -> "ResourcePoolUsageQuery":
        """Return this query; reject a critical threshold below the warning threshold."""
        if self.critical_threshold < self.warning_threshold:
            raise ValueError("critical_threshold must be at least warning_threshold.")
        return self
