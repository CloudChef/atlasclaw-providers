"""AtlasClaw scope binding and compact dataset projection for reporting tools."""

from __future__ import annotations

import asyncio
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import quote

from _atlasclaw_adapter import RunContext, execute_with_request, tool_result
from smartcmp_provider.domain.reports import _display, _label, _markdown_cell, default_readable_columns, is_reserved_basename, is_technical_id_column
from smartcmp_provider.services.dataset_store import DatasetScope, DatasetStore


def trusted_work_dir(ctx: RunContext[Any]) -> Path:
    """Return the trusted work directory for ctx; invalid scope raises ValueError, I/O raises OSError."""
    deps = getattr(ctx, "deps", None)
    manager = getattr(deps, "session_manager", None)
    workspace_path = getattr(manager, "workspace_path", None)
    user_id = getattr(getattr(deps, "user_info", None), "user_id", None)
    if not isinstance(workspace_path, (str, Path)) or not str(workspace_path).strip():
        raise ValueError("A trusted session manager workspace path is required for report export.")
    if (
        not isinstance(user_id, str) or not user_id.strip() or user_id != user_id.strip()
        or user_id.casefold() in ("anonymous", "atlasclaw-user", ".")
        or any(token in user_id for token in ("/", "\\", ".."))
        or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in user_id)
    ):
        raise ValueError("A trusted, non-anonymous user ID without path components is required.")
    safe_user_id = quote(user_id, safe="-._~")
    if safe_user_id in ("", ".", "..") or safe_user_id.endswith((".", " ")) or is_reserved_basename(safe_user_id):
        raise ValueError("A trusted, non-anonymous user ID without path components is required.")
    workspace = Path(workspace_path)
    if ".." in workspace.parts:
        raise ValueError("The workspace path must not contain parent traversal.")
    root = workspace.expanduser().resolve()
    expected = root / "users" / safe_user_id / "work_dir"

    def check_segments(path: Path) -> None:
        for candidate in (path, *path.parents):
            if candidate == root:
                break
            if candidate.is_relative_to(root) and (
                candidate.is_symlink()
                or (candidate.exists() and getattr(candidate.lstat(), "st_file_attributes", 0) & 0x400)
            ):
                raise ValueError("The report workspace must not contain symbolic links or reparse points.")

    check_segments(expected)
    extra = getattr(deps, "extra", None)
    if isinstance(extra, dict) and extra.get("work_dir") not in (None, ""):
        raw_extra = Path(str(extra["work_dir"]))
        if ".." in raw_extra.parts:
            raise ValueError("The runtime work_dir path is invalid.")
        raw_extra = raw_extra.expanduser().absolute()
        check_segments(raw_extra)
        if raw_extra.resolve() != expected:
            raise ValueError("Runtime work_dir conflicts with the trusted user workspace.")

    current = root
    for part in ("users", safe_user_id, "work_dir"):
        current = current / part
        if current.is_symlink() or (current.exists() and getattr(current.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("The report workspace must not contain symbolic links or reparse points.")
        if not current.resolve().is_relative_to(root):
            raise ValueError("The report directory must remain inside the trusted workspace.")
        current.mkdir(parents=False, exist_ok=True)
        if current.is_symlink() or getattr(current.lstat(), "st_file_attributes", 0) & 0x400:
            raise ValueError("The report workspace must not contain symbolic links or reparse points.")
        if not current.resolve().is_relative_to(root):
            raise ValueError("The report directory must remain inside the trusted workspace.")
    return current



def dataset_store(ctx: RunContext[Any]) -> DatasetStore:
    """Bind trusted runtime scope to storage; missing identity or session raises ValueError."""
    deps = getattr(ctx, "deps", None)
    info = getattr(deps, "user_info", None)
    extra = getattr(deps, "extra", None)
    if not isinstance(extra, dict):
        raise ValueError("Dataset scope requires a selected provider instance.")
    scope = DatasetScope(user_id=getattr(info, "user_id", None), tenant_id=getattr(info, "tenant_id", None),
                         instance_name=extra.get("provider_instance_name"),
                         session_key=getattr(deps, "session_key", None))
    try:
        return DatasetStore(trusted_work_dir(ctx), scope)
    except OSError:
        raise ValueError("Dataset workspace is unavailable.") from None


def _preview_cell(value: Any, column_type: str | None) -> str:
    """Format a Markdown preview cell without mutating the underlying dataset value."""
    if column_type == "percentage" and value is not None and not isinstance(value, bool):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            pass
        else:
            if number.is_finite():
                return f"{number * Decimal('100'):.2f}%"
    return _markdown_cell(value)


async def execute_dataset(ctx: RunContext[Any], operation: Any, query: Any) -> dict[str, Any]:
    """Execute a query, persist its snapshot, and return summary/preview/ref; failures propagate."""
    store = dataset_store(ctx)
    dataset, request = await execute_with_request(ctx, operation, query)
    if request.context.instance.name != store.scope.instance_name:
        raise ValueError("Dataset instance scope mismatch.")
    reference = await asyncio.to_thread(store.save, dataset)
    data = dataset.model_dump(mode="json")
    summary = dict(data["summary"])
    for key, value in list(summary.items()):
        if isinstance(value, list) and len(value) > 10:
            summary[key] = value[:10]
            summary[key + "_preview_omitted"] = len(value) - 10
    preview = [{key: (_display(value)[:300] if isinstance(value, (str, dict, list)) else value)
                for key, value in row.items()} for row in data["rows"][:10]]
    payload = {"dataset_ref": reference}
    coverage = dataset.coverage
    lines = [f"{dataset.title}: {coverage.fetched} rows; coverage {'complete' if coverage.complete else 'partial'}.",
             coverage.reason or "", f"Dataset reference: `{reference}`.",
             "Available columns: " + ", ".join(dataset.columns), ""]
    lines.extend(f"- {_label(key)}: {_markdown_cell(value)}" for key, value in summary.items())
    if dataset.currency:
        lines.append(f"- Currency: {_markdown_cell(dataset.currency)}")
    if dataset.unit:
        lines.append(f"- Unit: {_markdown_cell(dataset.unit)}")
    if preview:
        non_empty = [key for key in dataset.columns if any(
            row.get(key) is not None and not (isinstance(row.get(key), str) and not row[key].strip())
            for row in data["rows"][:10]
        )]
        non_empty_set = set(non_empty)
        business = [key for key in non_empty if not is_technical_id_column(key, non_empty_set)]
        if business:
            needed_ids = [
                key for key in default_readable_columns(non_empty, rows=dataset.rows)
                if key not in business
            ]
            columns = (business + needed_ids)[:8]
        else:
            columns = non_empty[:8]
    else:
        columns = []
    if columns:
        lines.extend(["", "| " + " | ".join(_markdown_cell(_label(key)) for key in columns) + " |",
                      "| " + " | ".join("---" for _ in columns) + " |"])
        lines.extend(
            "| " + " | ".join(_preview_cell(row.get(key), dataset.column_types.get(key)) for key in columns) + " |"
            for row in preview
        )
    text = "\n".join(lines)
    return tool_result(payload, summary=text, internal={"dataset_ref": reference, "coverage": data["coverage"]}, request=request)
