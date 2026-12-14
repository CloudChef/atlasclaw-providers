# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable


Submit = Callable[[str], Awaitable[str]]
Progress = Callable[[dict[str, Any]], Any]


_SKELETON_TOC_LINE_RE = re.compile(
    r"^\s*((?:\d+(?:\.\d+)*)\.?\s*[^\r\n.·…]{2,260}?)\s*(?:[.·…]{2,}|\s{3,})\s*(\d{1,4})\s*$"
)
_TOC_ORPHAN_DOTS_RE = re.compile(r"^\s*[.·…]{2,}\s*(\d{1,4})\s*$")
_TOC_WRAP_TAIL_RE = re.compile(r"^\s*([^\d\s][^\r\n.·…]{0,140}?)\s*[.·…]{2,}\s*(\d{1,4})\s*$")
_TOC_SECTION_START_RE = re.compile(r"^\s*\d+(?:\.\d+)*[.、\s]+\S")
_TOC_TRAILING_PAGE_RE = re.compile(r"(?:[.·…]{2,}|\s{3,})\s*\d{1,4}\s*$")
_TOC_SEC_ID_RE = re.compile(r"^(\d+(?:\.\d+)*)[.、\s]+(.*)$")
_TOC_EXPLICIT_PROJECT_RE = re.compile(r"(?:检测项目|试验项目|测试项目|Test\s*Item)", re.IGNORECASE)
_TOC_BOILERPLATE_RE = re.compile(
    r"(?:^目录$|来样照片|功能参数|工作模式|功能状态|试验顺序|结论汇总|检测报告声明|报告发布和修订|测试样品|样品信息|附录|"
    r"Samples?\s+as-received|functional\s+parameter|operating\s+mode|test\s+sequence|conclusion\s+summary|"
    r"test\s+reports?\s+statement|release\s+and\s+revise)",
    re.IGNORECASE,
)
_TOC_PROJECT_PREFIX_STRIP_RE = re.compile(
    r"^(?:(?:检测项目|试验项目|测试项目)\s*)?(?:Test\s*Item\s*)?[:：]?\s*",
    re.IGNORECASE,
)
_PROJECT_BODY_MARKER_RE = re.compile(
    r"(?:检测标准|检测方法|检测结果|检测设备|Test\s*Standards?|Test\s*Method|Test\s*Results?|Test\s*Equipment)",
    re.IGNORECASE,
)
_DECLARATION_PAGE_RE = re.compile(
    r"(?:检测报告声明|报告发布和修订|Test\s*reports?\s*statement|Release\s+and\s+revise)",
    re.IGNORECASE,
)
_SKELETON_HEADING_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\s*[.、\s]+\S|.*(?:检测项目|试验项目|测试项目|结论汇总|来样照片|测试样品|检测报告声明|Test\s*Item))"
)
_RESULT_TABLE_MARKER_RE = re.compile(r"检测结果|样品编号|评判要求|Test\s*Result")


def _normalize_toc_lines(raw: str) -> list[str]:
    """Rejoin wrapped multi-line TOC entries (e.g. title line + orphan dot-leader/page line)."""
    out: list[str] = []
    for line in str(raw or "").splitlines():
        if line.startswith("## Page "):
            continue
        stripped = line.strip()
        if not stripped:
            continue
        if (
            _TOC_ORPHAN_DOTS_RE.match(stripped)
            and out
            and not _TOC_TRAILING_PAGE_RE.search(out[-1])
        ):
            out[-1] = out[-1].rstrip() + " " + stripped
            continue
        if (
            _TOC_WRAP_TAIL_RE.match(stripped)
            and out
            and _TOC_SECTION_START_RE.match(out[-1])
            and not _TOC_TRAILING_PAGE_RE.search(out[-1])
        ):
            out[-1] = out[-1].rstrip() + " " + stripped
            continue
        out.append(line)
    return out


def _extract_toc_entries_from_page(raw: str, page_count: int) -> list[tuple[str, int]]:
    entries: list[tuple[str, int]] = []
    for line in _normalize_toc_lines(raw):
        m = _SKELETON_TOC_LINE_RE.match(line)
        if not m:
            continue
        target = int(m.group(2))
        if 1 <= target <= page_count:
            title = re.sub(r"\s+", " ", m.group(1)).strip()
            entries.append((title, target))
    return entries


def _toc_entries_anchored(entries: list[tuple[str, int]], page_map: dict[int, str], page_count: int) -> bool:
    if len(entries) < 2:
        return False
    if any(b < a for (_t1, a), (_t2, b) in zip(entries, entries[1:])):
        return False
    for title, target in entries:
        core = re.sub(r"^\d+(?:\.\d+)*[.、\s]*", "", title)
        core = re.sub(r"[\s:：]+", "", core).strip()
        frag = core[:5]
        if not frag:
            continue
        window = "".join(
            re.sub(r"[\s:：]+", "", str(page_map.get(adj) or ""))
            for adj in (target - 1, target, target + 1)
            if 1 <= adj <= page_count
        )
        if frag not in window:
            return False
    return True


def detect_toc_pages(page_map: dict[int, str], page_count: int) -> list[int]:
    """Identify verified TOC pages in pages 1..6 using 3 deterministic signals.

    A page qualifies only when:
    1. Normalized text contains a TOC header (目录 / CONTENTS / CATALOGUE / TABLEOFCONTENTS),
       or immediately follows an already-verified TOC page as a continuation.
    2. At least 2 entries match `<title> <dots/spaces> <page>` with non-decreasing
       valid page numbers in `1..page_count`.
    3. 100% of extracted candidate entries match a title keyword on physical page `p`
       (or adjacent `p±1`), guarding against broken/stale TOC page numbers.
    """
    toc_pages: list[int] = []
    last_toc_target = 0
    for pno in range(1, min(7, page_count + 1)):
        raw = str(page_map.get(pno) or "")
        compact = re.sub(r"\s+", "", raw).upper()
        has_header = any(tok in compact for tok in ("目录", "CONTENTS", "CATALOGUE", "TABLEOFCONTENTS"))
        is_continuation = bool(toc_pages and pno == toc_pages[-1] + 1)
        if not (has_header or is_continuation):
            continue
        entries = _extract_toc_entries_from_page(raw, page_count)
        if not _toc_entries_anchored(entries, page_map, page_count):
            continue
        if is_continuation and not has_header and entries[0][1] < last_toc_target:
            continue
        toc_pages.append(pno)
        last_toc_target = entries[-1][1]
    return toc_pages


def parse_local_toc_index(
    page_map: dict[int, str],
    page_count: int,
    *,
    toc_pages: list[int] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Deterministically build & verify a project index directly from verified TOC pages (0 LLM calls).

    Returns `(index_obj, "")` when every extracted project passes strict physical-page
    anchoring and unassigned result-table checks; otherwise `(None, reason)` so callers
    seamlessly fall back to Tier 2 (compact TOC-anchored skeleton) or Tier 3 (chunked scan).
    """
    verified_toc = list(toc_pages) if toc_pages is not None else detect_toc_pages(page_map, page_count)
    if not verified_toc:
        return None, "no_verified_toc"

    all_entries: list[dict[str, Any]] = []
    for pno in verified_toc:
        for raw_title, target in _extract_toc_entries_from_page(str(page_map.get(pno) or ""), page_count):
            sm = _TOC_SEC_ID_RE.match(raw_title)
            sec_id = sm.group(1).strip() if sm else ""
            title_body = sm.group(2).strip() if sm else raw_title
            all_entries.append({
                "sec_id": sec_id,
                "raw_title": title_body,
                "full_title": raw_title,
                "page": target,
            })
    if len(all_entries) < 2:
        return None, "insufficient_toc_entries"

    # Pass A: explicit test-item markers (e.g. `检测项目 Test Item: ...`), excluding boilerplate/summary rows
    project_indices = [
        idx for idx, entry in enumerate(all_entries)
        if _TOC_EXPLICIT_PROJECT_RE.search(entry["full_title"])
        and not _TOC_BOILERPLATE_RE.search(entry["raw_title"])
    ]
    # Pass B: child sections (`x.y`) with test body markers on their target pages when no explicit marker exists
    if not project_indices:
        for idx, entry in enumerate(all_entries):
            if "." not in entry["sec_id"] or _TOC_BOILERPLATE_RE.search(entry["raw_title"]):
                continue
            pno = entry["page"]
            body_blob = str(page_map.get(pno) or "") + "\n" + str(page_map.get(min(page_count, pno + 1)) or "")
            if _PROJECT_BODY_MARKER_RE.search(body_blob):
                project_indices.append(idx)

    if not project_indices:
        return None, "no_project_entries_in_toc"

    projects: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    prev_end = 0
    for seq, idx in enumerate(project_indices, 1):
        entry = all_entries[idx]
        page_start = entry["page"]
        if page_start <= prev_end:
            return None, f"overlapping_toc_project_start:{entry['sec_id']}@{page_start}"
        next_page = None
        for nxt in all_entries[idx + 1:]:
            if nxt["page"] > page_start:
                next_page = nxt["page"]
                break
        if next_page is not None:
            page_end = next_page - 1
        else:
            page_end = page_count
            # Exclude a trailing declaration-only final page if it isn't listed as a separate TOC entry
            if page_end > page_start:
                last_txt = str(page_map.get(page_end) or "")
                if _DECLARATION_PAGE_RE.search(last_txt) and not _RESULT_TABLE_MARKER_RE.search(last_txt):
                    page_end -= 1
        if not (1 <= page_start <= page_end <= page_count):
            return None, f"invalid_toc_page_range:{page_start}..{page_end}"
        pid = entry["sec_id"] or f"P{seq}"
        if pid in seen_ids:
            return None, f"duplicate_toc_project_id:{pid}"
        seen_ids.add(pid)
        clean_title = _TOC_PROJECT_PREFIX_STRIP_RE.sub("", entry["raw_title"]).strip()
        clean_title = re.sub(r"\s+", " ", clean_title).strip(" :：") or entry["raw_title"]
        projects.append({
            "id": pid,
            "title": clean_title,
            "page_start": page_start,
            "page_end": page_end,
        })
        prev_end = page_end

    candidate = {"projects": projects}
    ok, reason = verify_skeleton_index_result(candidate, page_map, page_count)
    if not ok:
        return None, f"verify_failed:{reason}"
    return candidate, ""


def build_toc_anchored_skeleton(
    page_map: dict[int, str],
    page_count: int,
    toc_pages: list[int],
    *,
    max_chars: int = 28000,
) -> str:
    """Build a compact TOC-anchored skeleton (full TOC pages + heading snippets of referenced pages)."""
    toc_set = set(toc_pages)
    target_pages: set[int] = set(range(1, min(7, page_count + 1)))
    target_pages.update(range(max(1, page_count - 1), page_count + 1))
    for pno in toc_pages:
        for _title, target in _extract_toc_entries_from_page(str(page_map.get(pno) or ""), page_count):
            target_pages.add(target)
            if target + 1 <= page_count:
                target_pages.add(target + 1)

    parts: list[str] = []
    total_len = 0
    for pno in sorted(target_pages):
        raw = str(page_map.get(pno) or "")
        if pno in toc_set:
            block = raw
        else:
            lines = raw.splitlines()
            kept: list[str] = []
            non_empty = 0
            for line in lines:
                if line.startswith("## Page "):
                    kept.append(line)
                    continue
                stripped = line.strip()
                if not stripped:
                    continue
                if non_empty < 5 or _SKELETON_HEADING_RE.match(stripped):
                    kept.append(re.sub(r"[ \t]{2,}", " ", line))
                    non_empty += 1
                    if len(kept) >= 12:
                        break
            block = "\n".join(kept)
        if total_len + len(block) > max_chars and pno not in toc_set:
            break
        parts.append(block)
        total_len += len(block) + 2
    return "\n\n".join(parts)


def build_index_skeleton(
    page_map: dict[int, str],
    page_count: int,
    *,
    toc_pages: list[int] | None = None,
    head_lines: int = 12,
) -> tuple[str, list[int]]:
    """Build a compact skeleton view (full TOC pages + per-page top & heading lines)."""
    verified_toc = list(toc_pages) if toc_pages is not None else detect_toc_pages(page_map, page_count)
    toc_set = set(verified_toc)
    rendered_pages: list[str] = []
    for pno in range(1, page_count + 1):
        raw = str(page_map.get(pno) or "")
        if pno in toc_set:
            rendered_pages.append(raw)
            continue
        lines = raw.splitlines()
        kept: list[str] = []
        non_empty_seen = 0
        for line in lines:
            if line.startswith("## Page "):
                kept.append(line)
                continue
            stripped = line.strip()
            if not stripped:
                continue
            if non_empty_seen < head_lines:
                kept.append(line)
                non_empty_seen += 1
            elif _SKELETON_HEADING_RE.match(stripped):
                kept.append(line)
        rendered_pages.append("\n".join(kept))
    return "\n\n".join(rendered_pages), verified_toc


def verify_skeleton_index_result(
    index_obj: dict[str, Any],
    page_map: dict[int, str],
    page_count: int,
) -> tuple[bool, str]:
    """Deterministically verify a skeleton-derived project index against full page text."""
    projects = index_obj.get("projects")
    if not isinstance(projects, list):
        return False, "projects field is missing or not a list"
    if not projects:
        # Verify no obvious result-table pages were missed when 0 projects returned
        result_pages = [
            pno for pno in range(1, page_count + 1)
            if _RESULT_TABLE_MARKER_RE.search(str(page_map.get(pno) or ""))
        ]
        if len(result_pages) >= 2:
            return False, f"0 projects returned despite result-table markers on pages {result_pages[:5]}"
        return True, ""

    covered: set[int] = set()
    for proj in projects:
        ps = proj.get("page_start")
        pe = proj.get("page_end")
        if type(ps) is not int or type(pe) is not int or not (1 <= ps <= pe <= page_count):
            return False, f"invalid page range {ps}..{pe} for project {proj.get('id')}"
        covered.update(range(ps, pe + 1))
        pid = str(proj.get("id") or "").strip()
        title = str(proj.get("title") or "").strip()
        page_blob = re.sub(
            r"\s+", "",
            str(page_map.get(ps) or "") + str(page_map.get(min(page_count, ps + 1)) or ""),
        )
        title_clean = re.sub(r"\s+", "", title)
        pid_clean = re.sub(r"\s+", "", pid)
        anchored = (
            (len(pid_clean) >= 2 and pid_clean in page_blob)
            or (len(title_clean) >= 2 and title_clean[:4] in page_blob)
        )
        if not anchored:
            return False, f"project {pid} ({title}) not anchored on page {ps}"

    # Check for contiguous runs of >3 unassigned pages containing result tables
    run = 0
    for pno in range(1, page_count + 1):
        if pno not in covered and _RESULT_TABLE_MARKER_RE.search(str(page_map.get(pno) or "")):
            run += 1
            if run > 3:
                return False, f"contiguous unassigned result-table pages ending at page {pno}"
        else:
            run = 0
    return True, ""


def ruleset_snapshot_sha256(ruleset: Any) -> str:
    """Hash the resolved rule selection that determines index prompts."""
    rules = getattr(ruleset, "rules", {})
    snapshot = {
        "selection_mode": getattr(ruleset, "selection_mode", "builtin"),
        "packs": [
            {key: pack.get(key) for key in ("pack", "version", "status")}
            for pack in getattr(ruleset, "packs", [])
        ],
        "rules": [{"id": rule_id, "rule": rule} for rule_id, rule in rules.items()],
        "builtin_ids": list(getattr(ruleset, "builtin_ids", [])),
        "skipped_drafts": list(getattr(ruleset, "skipped_drafts", [])),
    }
    encoded = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ValidatedIndexArtifact:
    """Validated project index and the exact text-stage request records that produced it."""

    index: dict[str, Any]
    report_text_sha256: str
    page_count: int
    ruleset_snapshot_sha256: str
    index_manifest: dict[str, Any]
    requests: list[dict[str, Any]]

    def matches_inputs(self, report_text: str, page_count: int, ruleset: Any) -> bool:
        """Check that this artifact belongs to the supplied report and frozen rule selection."""
        return (
            self.report_text_sha256 == hashlib.sha256(report_text.encode("utf-8")).hexdigest()
            and self.page_count == page_count
            and self.ruleset_snapshot_sha256 == ruleset_snapshot_sha256(ruleset)
        )


def validate_index_artifact(
    artifact: ValidatedIndexArtifact,
    report_text: str,
    page_count: int,
    ruleset: Any,
    output_dir: Path,
) -> dict[str, Any]:
    """Revalidate an artifact's source identity, raw responses, chunks, and merged index."""
    if not artifact.matches_inputs(report_text, page_count, ruleset):
        if artifact.report_text_sha256 != hashlib.sha256(report_text.encode("utf-8")).hexdigest():
            raise ValueError("Index artifact report text does not match the current input")
        if artifact.page_count != page_count:
            raise ValueError("Index artifact page count does not match the current input")
        raise ValueError("Index artifact ruleset does not match the current input")
    if not isinstance(artifact.index, dict):
        raise ValueError("Index artifact index must be an object")
    if not isinstance(artifact.index_manifest, dict) or artifact.index_manifest.get("status") != "complete":
        raise ValueError("Index artifact manifest is not complete")
    if not isinstance(artifact.requests, list):
        raise ValueError("Index artifact requests must be an array")
    expected_identity = {
        "report_text_sha256": hashlib.sha256(report_text.encode("utf-8")).hexdigest(),
        "page_count": page_count,
        "ruleset_snapshot_sha256": ruleset_snapshot_sha256(ruleset),
    }
    if artifact.index_manifest.get("input_identity") != expected_identity:
        raise ValueError("Index artifact manifest input identity does not match the current inputs")

    import audit_workflow

    output_dir = Path(output_dir).resolve()
    index_dir = (output_dir / "index").resolve()

    def read_index_file(root: Path, relative: str) -> bytes:
        if not isinstance(relative, str) or not relative:
            raise ValueError("Index artifact response file is missing")
        path = (root / relative).resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise ValueError("Index artifact response file escapes its output directory") from exc
        return path.read_bytes()

    for request in artifact.requests:
        if not isinstance(request, dict):
            raise ValueError("Index artifact request record must be an object")
        response_file = request.get("response_file")
        response_digest = request.get("response_sha256")
        if request.get("status") == "received" and (
            not isinstance(response_file, str) or not isinstance(response_digest, str)
        ):
            raise ValueError("Received index request has no preserved response identity")
        if request.get("status") == "received":
            if not response_file.replace("\\", "/").startswith("index/"):
                raise ValueError("Index artifact response file is outside the index directory")
            response_bytes = read_index_file(output_dir, response_file)
            if hashlib.sha256(response_bytes).hexdigest() != response_digest:
                raise ValueError("Index artifact response hash does not match its request record")
        raw_response_file = request.get("raw_response_file")
        if isinstance(response_digest, str) and not isinstance(raw_response_file, str):
            raise ValueError("Index artifact request has no preserved raw response")
        if isinstance(raw_response_file, str) and isinstance(response_digest, str):
            if not raw_response_file.replace("\\", "/").startswith("index/"):
                raise ValueError("Index artifact raw response file is outside the index directory")
            raw_bytes = read_index_file(output_dir, raw_response_file)
            if hashlib.sha256(raw_bytes).hexdigest() != response_digest:
                raise ValueError("Index artifact raw response hash does not match its request record")

    index_record = artifact.index_manifest
    chunks = index_record.get("chunks")
    if chunks is not None and not isinstance(chunks, list):
        raise ValueError("Index artifact chunks must be an array")
    if chunks:
        if len(chunks) != len(range(1, page_count + 1, 32)):
            raise ValueError("Index artifact chunk count does not cover the current report")
        page_map = audit_workflow._pages(report_text, page_count)
        raw_project_ids: set[str] = set()
        raw_chunk_segments: list[list[dict[str, Any]]] = []
        for chunk_index, chunk in enumerate(chunks, 1):
            start = (chunk_index - 1) * 32 + 1
            formal_pages = list(range(start, min(start + 32, page_count + 1)))
            context_pages = ([start - 1] if start > 1 else [])
            if formal_pages[-1] < page_count:
                context_pages.append(formal_pages[-1] + 1)
            if (not isinstance(chunk, dict)
                    or chunk.get("chunk_index") != chunk_index
                    or chunk.get("status") != "complete"
                    or chunk.get("formal_pages") != formal_pages
                    or chunk.get("context_pages") != context_pages):
                raise ValueError("Index artifact chunk formal pages or context pages are invalid")
            response_file = chunk.get("completed_response_file")
            attempts = chunk.get("attempts")
            if not isinstance(attempts, list):
                raise ValueError("Index artifact chunk attempts must be an array")
            completed_attempt = next((item for item in reversed(attempts or [])
                                      if isinstance(item, dict) and item.get("status") == "complete"), None)
            if completed_attempt is None or completed_attempt.get("response_file") != response_file:
                raise ValueError("Index artifact chunk completed response differs from its attempt ledger")
            raw_bytes = read_index_file(index_dir, response_file)
            if hashlib.sha256(raw_bytes).hexdigest() != chunk.get("response_sha256"):
                raise ValueError("Index artifact chunk response hash does not match its manifest")
            raw = raw_bytes.decode("utf-8")
            scan = audit_workflow._validate_index_chunk(
                raw, formal_pages, page_count, page_map, known_project_ids=raw_project_ids,
            )
            if scan["project_ids"] != chunk.get("project_ids"):
                raise ValueError("Index artifact chunk project IDs differ from its validated response")
            raw_project_ids.update(scan["project_ids"])
            raw_chunk = audit_workflow._parse_json_object(raw, "directory chunk response")
            raw_chunk_segments.append(list(raw_chunk.get("segments", [])))

        try:
            _, project_ids, project_bounds, _ = audit_workflow.resolve_chunk_project_bounds(raw_chunk_segments)
        except ValueError as exc:
            raise ValueError(f"Index artifact chunk gap validation failed: {exc}") from exc
        if index_record.get("chunk_project_ids") != sorted(project_ids):
            raise ValueError("Index artifact merged project IDs differ from chunk scans")
        merge_attempts = index_record.get("merge_attempts")
        if (not isinstance(merge_attempts, list) or not merge_attempts
                or not isinstance(merge_attempts[-1], dict)
                or merge_attempts[-1].get("status") != "complete"):
            raise ValueError("Index artifact merge response is not complete")
        merge_file = index_record.get("merge_response_file")
        if merge_attempts[-1].get("response_file") != merge_file:
            raise ValueError("Index artifact merge response differs from its attempt ledger")
        merge_raw = read_index_file(index_dir, merge_file).decode("utf-8")
        parsed = audit_workflow._parse_index(merge_raw, page_count)
        if parsed != artifact.index:
            raise ValueError("Index artifact merged index differs from its preserved raw response")
        merged_projects = {project["id"]: project for project in parsed["projects"]}
        if set(merged_projects) != project_ids:
            raise ValueError("Index artifact merged directory project IDs differ from chunk scans")
        for project_id, project in merged_projects.items():
            if [project["page_start"], project["page_end"]] != project_bounds[project_id]:
                raise ValueError("Index artifact merged project range differs from its chunk boundaries")
        if audit_workflow._parse_index(json.dumps(artifact.index), page_count) != artifact.index:
            raise ValueError("Index artifact merged index is invalid")
    else:
        attempts = index_record.get("attempts", [])
        if not isinstance(attempts, list):
            raise ValueError("Index artifact attempts must be an array")
        completed = next((item for item in reversed(attempts)
                          if isinstance(item, dict) and item.get("status") == "complete"), None)
        if completed is None:
            raise ValueError("Index artifact has no completed validation attempt")
        raw = read_index_file(index_dir, completed.get("response_file")).decode("utf-8")
        if audit_workflow._parse_index(raw, page_count) != artifact.index:
            raise ValueError("Index artifact index differs from its preserved raw response")
        if audit_workflow._parse_index(json.dumps(artifact.index), page_count) != artifact.index:
            raise ValueError("Index artifact index is invalid")
    return artifact.index


async def build_index_artifact(
    report_text: str,
    page_count: int,
    submit: Submit,
    output_dir: Path,
    on_progress: Progress | None = None,
    *,
    rules_dir: Path | None = None,
    ruleset: Any = None,
    retry_run_dir: Path | None = None,
) -> ValidatedIndexArtifact:
    """Build and persist a validated project index independently of project review.

    The existing workflow validators and sequential chunk runner remain the source
    of index semantics. This helper owns only the awaitable index-stage boundary and
    its request ledger so a caller can overlap it with visual work.
    """
    if not isinstance(page_count, int) or isinstance(page_count, bool) or page_count < 1:
        raise ValueError("page_count must be a positive integer")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    index_dir = output_dir / "index"
    index_dir.mkdir(parents=True, exist_ok=True)

    from _rules import load_rules
    import audit_workflow

    active_rules = ruleset or load_rules(Path(rules_dir) if rules_dir is not None else None)
    input_identity = {
        "report_text_sha256": hashlib.sha256(report_text.encode("utf-8")).hexdigest(),
        "page_count": page_count,
        "ruleset_snapshot_sha256": ruleset_snapshot_sha256(active_rules),
    }
    manifest: dict[str, Any] = {
        "index": {"status": "pending", "attempts": [], "input_identity": input_identity},
        "requests": [],
    }
    manifest_path = index_dir / "index-stage.json"
    if retry_run_dir is not None and retry_run_dir.resolve() != output_dir.resolve():
        previous_dir = retry_run_dir / "index"
        try:
            saved = json.loads((previous_dir / "index-stage.json").read_bytes())
            saved_index = saved["index"]
            identity = saved_index["input_identity"]
            artifact = ValidatedIndexArtifact(
                json.loads((retry_run_dir / "index.json").read_bytes()),
                identity["report_text_sha256"], identity["page_count"], identity["ruleset_snapshot_sha256"],
                saved_index, saved["requests"],
            )
            validate_index_artifact(artifact, report_text, page_count, active_rules, retry_run_dir)
        except (OSError, ValueError, TypeError, KeyError):
            pass
        else:
            # Keep the validated responses with the new run without inheriting their elapsed time.
            shutil.copytree(previous_dir, index_dir, dirs_exist_ok=True)
            for request in artifact.requests:
                request.update(reused=True, duration_seconds=0)
                request.pop("started_at", None)
                request.pop("completed_at", None)
            artifact.index_manifest["reused"] = True
            audit_workflow._save_json(manifest_path, {"index": artifact.index_manifest, "requests": artifact.requests})
            await audit_workflow._emit(on_progress, "index", 1, 1, "已复用原审核项目目录")
            return artifact
    audit_workflow._save_json(manifest_path, manifest)

    async def send(
        stage: str, prompt: str, response_path: Path, source_pages: list[int],
        source_materials: list[str],
    ) -> str:
        prompt_sha256 = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        retryable_error_codes = {"text_model_incomplete", "text_model_empty"}
        for attempt in (1, 2):
            started_at = datetime.now(timezone.utc).isoformat()
            started_clock = time.perf_counter()
            request_record = {
                "stage": stage,
                "attempt": attempt,
                "source_pages": source_pages,
                "response_file": str(response_path.relative_to(output_dir)),
                "source_materials": source_materials,
                "prompt_sha256": prompt_sha256,
                "prompt_characters": len(prompt),
                "started_at": started_at,
                "status": "running",
            }
            manifest["requests"].append(request_record)
            request_sequence = len(manifest["requests"])
            request_record["sequence"] = request_sequence
            audit_workflow._save_json(manifest_path, manifest)
            try:
                stage_token = audit_workflow.CURRENT_AUDIT_STAGE.set(stage)
                try:
                    raw = await submit(prompt)
                finally:
                    audit_workflow.CURRENT_AUDIT_STAGE.reset(stage_token)
                if not isinstance(raw, str):
                    raise TypeError("submit callback must return a string")
                response_sha256 = hashlib.sha256(raw.encode("utf-8")).hexdigest()
                raw_response_path = index_dir / "raw-responses" / (
                    f"{request_sequence:05d}-attempt-{attempt:02d}{response_path.suffix or '.txt'}"
                )
                raw_response_path.parent.mkdir(parents=True, exist_ok=True)
                raw_response_path.write_bytes(raw.encode("utf-8"))
                request_record["raw_response_file"] = str(raw_response_path.relative_to(output_dir))
                request_record["response_sha256"] = response_sha256
                request_record["response_characters"] = len(raw)
                if not raw.strip():
                    request_record.update(status="failed", error_code="text_model_empty")
                    if attempt == 1:
                        audit_workflow._save_json(manifest_path, manifest)
                        continue
                    raise RuntimeError("Text model returned an empty response after retry")
                response_path.parent.mkdir(parents=True, exist_ok=True)
                response_path.write_bytes(raw.encode("utf-8"))
                request_record["status"] = "received"
                request_record["completed_at"] = datetime.now(timezone.utc).isoformat()
                request_record["duration_seconds"] = round(time.perf_counter() - started_clock, 3)
                return raw
            except asyncio.CancelledError:
                request_record["status"] = "cancelled"
                raise
            except Exception as exc:
                error_code = getattr(exc, "code", None)
                retryable = isinstance(error_code, str) and error_code in retryable_error_codes
                if retryable:
                    request_record["error_code"] = error_code
                request_record["status"] = "failed"
                request_record["error_type"] = type(exc).__name__
                if attempt == 1 and retryable:
                    audit_workflow._save_json(manifest_path, manifest)
                    continue
                raise
            finally:
                request_record.setdefault("completed_at", datetime.now(timezone.utc).isoformat())
                request_record.setdefault("duration_seconds", round(time.perf_counter() - started_clock, 3))
                audit_workflow._save_json(manifest_path, manifest)
        raise RuntimeError("Text model request exhausted its retry budget")

    try:
        page_map = audit_workflow._pages(report_text, page_count)
        await audit_workflow._emit(on_progress, "index", 0, 1, "识别报告项目目录")
        manifest["index"]["status"] = "running"
        audit_workflow._save_json(manifest_path, manifest)
        index: dict[str, Any] | None = None

        # Tier 1: Pure-Python verified TOC parser (0 LLM calls, < 0.2s even on 472+ pages)
        toc_started = time.perf_counter()
        verified_toc_pages = detect_toc_pages(page_map, page_count)
        if verified_toc_pages:
            local_toc_cand, local_toc_reason = parse_local_toc_index(
                page_map, page_count, toc_pages=verified_toc_pages,
            )
            if local_toc_cand is not None:
                try:
                    raw_local_toc = json.dumps(local_toc_cand, ensure_ascii=False, indent=2)
                    parsed_local_toc = audit_workflow._parse_index(raw_local_toc, page_count)
                    (index_dir / "index-local-toc.json").write_bytes(raw_local_toc.encode("utf-8"))
                    toc_elapsed = round(time.perf_counter() - toc_started, 3)
                    index = parsed_local_toc
                    manifest["index"].update({
                        "status": "complete",
                        "mode": "local_toc_fast_path",
                        "toc_pages": verified_toc_pages,
                        "duration_seconds": toc_elapsed,
                    })
                    manifest["index"]["attempts"].append({
                        "response_file": "index-local-toc.json",
                        "status": "complete",
                        "mode": "local_toc_fast_path",
                    })
                    audit_workflow._save_json(manifest_path, manifest)
                except ValueError as exc:
                    manifest["index"]["local_toc_fallback_reason"] = str(exc)
            elif local_toc_reason:
                manifest["index"]["local_toc_fallback_reason"] = local_toc_reason

        # Tier 2: Compact skeleton (1 LLM call; TOC-anchored when TOC exists on long reports)
        if index is None:
            if verified_toc_pages and page_count > 32:
                skeleton_text = build_toc_anchored_skeleton(page_map, page_count, verified_toc_pages)
            else:
                skeleton_text, verified_toc_pages = build_index_skeleton(
                    page_map, page_count, toc_pages=verified_toc_pages,
                )
            use_skeleton = (
                len(report_text) >= 4000
                and len(skeleton_text) < int(0.65 * len(report_text))
                and (page_count <= 32 or (bool(verified_toc_pages) and len(skeleton_text) <= 32000))
            )
        else:
            skeleton_text = ""
            use_skeleton = False
        if index is None and use_skeleton:
            index_builder, _, _ = audit_workflow._load_builders()
            skel_prompt = index_builder(
                skeleton_text, page_count, ruleset=active_rules,
                **({"rules_dir": rules_dir} if rules_dir is not None else {}),
            )
            entry = {"response_file": "index-skeleton-raw.txt", "status": "pending", "mode": "skeleton"}
            manifest["index"]["attempts"].append(entry)
            manifest["index"]["skeleton_toc_pages"] = verified_toc_pages
            manifest["index"]["skeleton_compression_ratio"] = round(len(skeleton_text) / max(1, len(report_text)), 3)
            audit_workflow._save_json(manifest_path, manifest)
            try:
                raw_skel = await send("index", skel_prompt, index_dir / "index-skeleton-raw.txt",
                                      list(range(1, page_count + 1)), [])
                cand_index = audit_workflow._parse_index(raw_skel, page_count)
                ok, reason = verify_skeleton_index_result(cand_index, page_map, page_count)
                if ok:
                    index = cand_index
                    entry["status"] = "complete"
                    manifest["index"]["status"] = "complete"
                    manifest["index"]["mode"] = "skeleton"
                else:
                    entry.update(status="fallback", fallback_reason=reason)
                    manifest["index"]["fallback_reason"] = reason
                    audit_workflow._save_json(manifest_path, manifest)
            except asyncio.CancelledError:
                entry["status"] = "cancelled"
                manifest["index"]["status"] = "cancelled"
                audit_workflow._save_json(manifest_path, manifest)
                raise
            except ValueError as exc:
                entry.update(status="fallback", fallback_reason=str(exc))
                manifest["index"]["fallback_reason"] = str(exc)
                audit_workflow._save_json(manifest_path, manifest)

        if index is None and page_count <= 32:
            index_builder, _, _ = audit_workflow._load_builders()
            base_prompt = index_builder(
                report_text, page_count, ruleset=active_rules,
                **({"rules_dir": rules_dir} if rules_dir is not None else {}),
            )
            index_error: ValueError | None = None
            for attempt in range(2):
                name = "index-raw.txt" if attempt == 0 else "index-retry-raw.txt"
                entry = {"response_file": name, "status": "pending"}
                manifest["index"]["attempts"].append(entry)
                audit_workflow._save_json(manifest_path, manifest)
                prompt = base_prompt
                if attempt:
                    from audit_project_prompts import render_prompt_template
                    prompt += "\n\n" + render_prompt_template("index-retry.md", ERROR=str(index_error))
                try:
                    raw = await send("index", prompt, index_dir / name,
                                     list(range(1, page_count + 1)), [])
                except asyncio.CancelledError:
                    entry["status"] = "cancelled"
                    manifest["index"]["status"] = "cancelled"
                    audit_workflow._save_json(manifest_path, manifest)
                    raise
                except Exception as exc:
                    entry.update(status="failed", error_type=type(exc).__name__)
                    manifest["index"]["status"] = "failed"
                    audit_workflow._save_json(manifest_path, manifest)
                    raise
                entry["status"] = "received"
                try:
                    index = audit_workflow._parse_index(raw, page_count)
                    entry["status"] = "complete"
                    manifest["index"]["status"] = "complete"
                    break
                except ValueError as exc:
                    entry["status"] = "invalid_format"
                    entry["error"] = str(exc)
                    index_error = exc
                    if attempt:
                        manifest["index"]["status"] = "failed"
                        raise
                    audit_workflow._save_json(manifest_path, manifest)
        elif index is None:
            chunk_builder, merge_builder = audit_workflow._load_chunk_index_builders()
            index = await audit_workflow._run_chunked_index(
                page_map, page_count, chunk_builder, merge_builder,
                send, index_dir, manifest, manifest_path, on_progress,
                ruleset=active_rules,
            )
        if index is None:
            raise ValueError("Directory response could not be validated")
        manifest["index"]["status"] = "complete"
        audit_workflow._save_json(manifest_path, manifest)
        await audit_workflow._emit(on_progress, "index", 1, 1, "项目目录已读取")
    except asyncio.CancelledError:
        if manifest["index"].get("status") != "cancelled":
            manifest["index"]["status"] = "cancelled"
        audit_workflow._save_json(manifest_path, manifest)
        raise
    except Exception:
        if manifest["index"].get("status") not in {"failed", "cancelled"}:
            manifest["index"]["status"] = "failed"
        audit_workflow._save_json(manifest_path, manifest)
        raise

    return ValidatedIndexArtifact(
        index=index,
        report_text_sha256=hashlib.sha256(report_text.encode("utf-8")).hexdigest(),
        page_count=page_count,
        ruleset_snapshot_sha256=ruleset_snapshot_sha256(active_rules),
        index_manifest=json.loads(json.dumps(manifest["index"], ensure_ascii=False)),
        requests=json.loads(json.dumps(manifest["requests"], ensure_ascii=False)),
    )
