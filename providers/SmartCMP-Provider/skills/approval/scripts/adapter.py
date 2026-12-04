"""AtlasClaw Tool adapters for SmartCMP approval reads and decisions."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Literal


_SHARED_SCRIPTS = Path(__file__).resolve().parents[2] / "shared" / "scripts"
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))

from _atlasclaw_adapter import (  # noqa: E402
    RunContext,
    execute_with_request,
    list_workflow_internal,
    resolve_selected_provider_request,
    tool_error,
    tool_result,
)
from _approval_object_actions import attach_approval_object_metadata  # noqa: E402
from smartcmp_provider.domain.views import (  # noqa: E402
    project_approval_detail,
    project_pending_list,
)
from smartcmp_provider.models.approvals import (  # noqa: E402
    ApprovalDecisionInput,
    ApprovalDetailQuery,
    ApprovalListResult,
    ApprovalListQuery,
)
from smartcmp_provider.operations.approvals import (  # noqa: E402
    execute_approval_decision,
    get_pending_approval_detail,
)
from smartcmp_provider.services.approval_analysis import (  # noqa: E402
    get_approval_analysis_bundle,
)
from smartcmp_provider.services.approval_queue import (  # noqa: E402
    get_pending_approval_queue,
)


async def list_pending(
    ctx: RunContext[Any],
    days: int | None = None,
) -> dict[str, Any]:
    """List pending approvals visible to the selected SmartCMP principal."""

    try:
        queue, request = await execute_with_request(
            ctx,
            get_pending_approval_queue,
            ApprovalListQuery(days=days),
        )
        result = project_pending_list(
            ApprovalListResult(items=queue.items, total=queue.total)
        )
        items: list[dict[str, Any]] = []
        for index, (projected, raw) in enumerate(
            zip(result.items, queue.items, strict=True),
            start=1,
        ):
            item = attach_approval_object_metadata(
                projected.model_dump(mode="json"),
                item=raw,
                ui_base_url=request.context.instance.ui_base_url,
                include_detail_actions=False,
            )
            item["index"] = index
            items.append(item)
        payload = {"items": items, "total": result.total}
        return tool_result(
            payload,
            summary=_format_pending_output(items, total=result.total),
            internal=list_workflow_internal(
                items,
                fields=("request_id", "name", "applicant"),
                total=result.total,
            ),
            request=request,
        )
    except (ValueError, RuntimeError) as error:
        return tool_error(error)


async def get_request_detail(
    ctx: RunContext[Any],
    identifier: str,
    days: int = 90,
) -> dict[str, Any]:
    """Return one pending approval selected by visible SmartCMP Request ID."""

    try:
        raw_result, request = await execute_with_request(
            ctx,
            get_pending_approval_detail,
            ApprovalDetailQuery(request_id=identifier, days=days),
        )
        result = project_approval_detail(raw_result)
        projected = attach_approval_object_metadata(
            result.model_dump(mode="json"),
            item=raw_result.item,
            ui_base_url=request.context.instance.ui_base_url,
            include_detail_actions=True,
        )
        return tool_result(
            projected,
            summary=_format_detail_output(result.model_dump(mode="json")),
            request=request,
        )
    except (ValueError, RuntimeError) as error:
        return tool_error(error)


def _format_pending_output(
    items: list[dict[str, Any]],
    *,
    total: int,
) -> str:
    """Render the complete visible result required by ``tool_only_ok``."""

    if not items:
        return "No pending SmartCMP approval requests were found."
    lines = [
        f"Found {total} pending approval requests.",
        "",
        "| # | Request ID | Name | Catalog | Applicant | Step | Approver |",
        "|---:|---|---|---|---|---|---|",
    ]
    for item in items:
        lines.append(
            "| {index} | {request_id} | {name} | {catalog_name} | "
            "{applicant} | {approval_step} | {current_approver} |".format(
                **{
                    key: str(item.get(key) or "-").replace("|", "\\|")
                    for key in (
                        "index",
                        "request_id",
                        "name",
                        "catalog_name",
                        "applicant",
                        "approval_step",
                        "current_approver",
                    )
                }
            )
        )
    return "\n".join(lines)


def _format_detail_output(detail: dict[str, Any]) -> str:
    """Render one approval detail without exposing workflow-internal IDs."""

    request = detail.get("request")
    if not isinstance(request, dict):
        request = {}
    fields = (
        ("Request ID", detail.get("request_id")),
        ("Name", request.get("name")),
        ("Catalog", request.get("catalog_name")),
        ("Description", request.get("description")),
        ("Applicant", request.get("applicant")),
        ("Approval step", request.get("approval_step")),
        ("Current approver", request.get("current_approver")),
        ("State", request.get("state")),
    )
    lines = ["SmartCMP approval detail:"]
    lines.extend(
        f"- {label}: {value}"
        for label, value in fields
        if value not in (None, "")
    )
    return "\n".join(lines)


async def analyze_request(
    ctx: RunContext[Any],
    identifier: str,
    days: int = 90,
) -> dict[str, Any]:
    """Collect read-only approval evidence without making a decision."""

    try:
        bundle, request = await execute_with_request(
            ctx,
            get_approval_analysis_bundle,
            ApprovalDetailQuery(request_id=identifier, days=days),
        )
        detail, result = bundle
        projected = attach_approval_object_metadata(
            result.model_dump(mode="json"),
            item=detail.item,
            ui_base_url=request.context.instance.ui_base_url,
            include_detail_actions=True,
        )
        return tool_result(
            projected,
            summary=f"Collected read-only evidence for {result.request_id}.",
            request=request,
        )
    except (ValueError, RuntimeError) as error:
        return tool_error(error)


async def approve(
    ctx: RunContext[Any],
    ids: str | list[str],
    reason: str | None = None,
) -> dict[str, Any]:
    """Approve user-confirmed SmartCMP Request IDs exactly once."""

    return await _decide(ctx, decision="approve", ids=ids, reason=reason)


async def reject(
    ctx: RunContext[Any],
    ids: str | list[str],
    reason: str | None = None,
) -> dict[str, Any]:
    """Reject SmartCMP requests, or request the missing rejection reason safely."""

    return await _decide(ctx, decision="reject", ids=ids, reason=reason)


async def _decide(
    ctx: Any,
    *,
    decision: Literal["approve", "reject"],
    ids: str | list[str],
    reason: str | None,
) -> dict[str, Any]:
    """Execute one already-confirmed approval decision through SmartCMP Provider."""

    try:
        extra = getattr(getattr(ctx, "deps", None), "extra", None) or {}
        if (
            extra.get("authenticated_webhook_authority") is True
            and extra.get("webhook_qualified_skill") == "smartcmp:preapproval-agent"
        ):
            # Pin preapproval webhook runs to the triggering request ID to prevent cross-request execution.
            ids = extra.get("webhook_request_id")
            if not isinstance(ids, str) or not ids.strip():
                raise ValueError("Preapproval request ID is missing")
        request_ids = _request_id_values(ids)
        if not request_ids:
            raise ValueError("At least one SmartCMP Request ID is required.")
        normalized_reason = str(reason or "").strip()
        if decision == "reject" and not normalized_reason:
            request = await resolve_selected_provider_request(ctx)
            return tool_result(
                {
                    "decision": decision,
                    "request_ids": list(request_ids),
                    "required_input": "reason",
                    "executed": False,
                },
                summary=(
                    "Please provide a rejection reason for "
                    f"{', '.join(request_ids)}. No rejection was executed."
                ),
                request=request,
            )
        result, request = await execute_with_request(
            ctx,
            execute_approval_decision,
            ApprovalDecisionInput(
                decision=decision,
                request_ids=request_ids,
                reason=normalized_reason,
            ),
        )
        verb = "Approved" if decision == "approve" else "Rejected"
        summary_parts: list[str] = []
        for outcome, label in (
            ("succeeded", verb),
            ("failed", "Failed"),
            ("unknown", "Unknown"),
        ):
            rows = []
            for item in result.items:
                if item.outcome != outcome:
                    continue
                detail = str(item.message or item.status or "").strip()
                rows.append(
                    f"{item.request_id} ({detail})" if detail else item.request_id
                )
            if rows:
                summary_parts.append(f"{label}: {', '.join(rows)}")
        summary = ". ".join(summary_parts) or "SmartCMP returned no item-level results."
        return tool_result(result, summary=summary, request=request)
    except (ValueError, RuntimeError) as error:
        return tool_error(error)


def _request_id_values(value: str | list[str]) -> tuple[str, ...]:
    """Preserve each opaque Request ID instead of splitting on its content."""

    values = (value,) if isinstance(value, str) else tuple(value)
    return tuple(candidate for item in values if (candidate := str(item).strip()))
