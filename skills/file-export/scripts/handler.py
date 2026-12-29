# -*- coding: utf-8 -*-
# Copyright 2026  Qianyun, Inc., www.cloudchef.io, All rights reserved.

"""AtlasClaw executable handler for provider-agnostic file generation and download."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

_ENGINE_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_ENGINE_SRC) not in sys.path:
    sys.path.insert(0, str(_ENGINE_SRC))

from atlasclaw_file_export.engine import (  # noqa: E402
    ExportFormat,
    ExportSheet,
    ExportSpec,
    ExportedFileResult,
    export_file,
    is_reserved_basename,
)

_UNSET: Any = object()


def _has_link_or_reparse(path: Path) -> bool:
    return path.is_symlink() or (path.exists() and bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400))


def trusted_work_dir(ctx: Any) -> Path:
    """Resolve and validate the current user's trusted AtlasClaw work_dir.

    Requires a trusted session_manager.workspace_path and non-anonymous user_id.
    Rejects traversal, symbolic links, reparse points, and conflicting extra.work_dir
    values without falling back when identity is missing or invalid.

    Args:
        ctx: Runtime context carrying workspace, identity, and optional work_dir.

    Returns:
        Validated, created work_dir under the trusted workspace.

    Raises:
        ValueError: If identity, paths, or the runtime work_dir are invalid.
        OSError: If workspace inspection or directory creation fails.
    """
    deps = getattr(ctx, "deps", None)
    manager = getattr(deps, "session_manager", None)
    workspace_path = getattr(manager, "workspace_path", None)
    user_id = getattr(getattr(deps, "user_info", None), "user_id", None)
    if not isinstance(workspace_path, (str, Path)) or not str(workspace_path).strip():
        raise ValueError("A trusted session manager workspace path is required for file export.")
    if (
        not isinstance(user_id, str)
        or not user_id.strip()
        or user_id != user_id.strip()
        or user_id.endswith(".")
        or user_id.casefold() in ("anonymous", "atlasclaw-user", ".")
        or any(token in user_id for token in ("/", "\\", ".."))
        or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in user_id)
    ):
        raise ValueError("A trusted, non-anonymous user ID without path components is required.")
    safe_user_id = quote(user_id, safe="-._~")
    if safe_user_id in ("", ".", "..") or is_reserved_basename(safe_user_id):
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
            if candidate.is_relative_to(root) and _has_link_or_reparse(candidate):
                raise ValueError("The export workspace must not contain symbolic links or reparse points.")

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
    expected.mkdir(parents=True, exist_ok=True)
    check_segments(expected)
    return expected


async def export_file_handler(
    ctx: Any,
    title: str,
    output_format: str = "xlsx",
    filename: str | None = None,
    summary: str | None = None,
    sheets: list[dict[str, Any]] | None = None,
    content: Any = _UNSET,
    language: str | None = None,
) -> dict[str, Any]:
    """Generate a downloadable file in the current user's trusted AtlasClaw work_dir.

    Args:
        ctx: AtlasClaw runtime context carrying session_manager and user_info.
        title: Document or workbook title (also used to derive a safe default filename).
        output_format: Target file format: xlsx, csv, md, txt, or json.
        filename: Optional safe basename matching the user's language and target format.
        summary: Optional subtitle or summary description shown in tabular exports.
        sheets: Optional list of table sheet objects for xlsx, csv, md, txt, or json export.
        content: Optional raw content for md, txt, or json export (mutually exclusive with sheets).
        language: Optional explicit report chrome language ('en' or 'zh').

    Returns:
        Normalized tool payload with relative artifact paths and workspace:// links,
        or a failure payload for invalid inputs and unavailable export workspaces.
    """
    try:
        fmt = ExportFormat(output_format)
        validated_sheets = [ExportSheet.model_validate(sheet) for sheet in (sheets or [])]
        content_provided = content is not _UNSET and (content is not None or (fmt == ExportFormat.JSON and not validated_sheets))
        spec = ExportSpec(
            title=title,
            subtitle=summary or "",
            language=language,
            sheets=validated_sheets,
            content=None if not content_provided else content,
            content_provided=content_provided,
            compact_intro=True,
        )

        def generate() -> ExportedFileResult:
            work_dir = trusted_work_dir(ctx)
            return export_file(spec, work_dir, format=fmt, output_filename=filename)

        exported = await asyncio.to_thread(generate)
        artifact_paths = [exported.filename, exported.metadata_filename] if exported.metadata_filename else exported.filename
        internal = {"download_path": exported.filename}
        if exported.metadata_filename:
            internal["metadata_path"] = exported.metadata_filename
        return {
            "success": True,
            "download_path": artifact_paths,
            "artifact_path": artifact_paths,
            "format": exported.format.value,
            "sheet_count": exported.sheet_count,
            "row_count": exported.row_count,
            "byte_size": exported.byte_size,
            "output": exported.summary,
            "_internal": json.dumps(internal, ensure_ascii=False),
        }
    except (ValueError, RuntimeError) as error:
        message = str(error)
        if "ExportSheet" in message:
            message += " | Hint: each sheet requires 'name' (str), 'columns' (list[str]), and 'rows'."
        return {"success": False, "error": message, "output": message}
    except OSError:
        message = "Export workspace is unavailable."
        return {"success": False, "error": message, "output": message}
