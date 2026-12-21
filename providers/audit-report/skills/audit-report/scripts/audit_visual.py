#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Submit every original report page to visual LLM review in bounded groups."""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from collections import Counter
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping

from PIL import Image
import pymupdf
from _bg_pool import run_bg_audit

_PYMUPDF_LOCK: threading.RLock = sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", threading.RLock())

VisualSubmit = Callable[[str, list[dict[str, Any]]], Awaitable[str]]
Progress = Callable[[dict[str, Any]], Awaitable[None]]
VisualCacheIdentity = Callable[[], Awaitable[str | None] | str | None]
PAGE_MARKER = re.compile(r"(?m)^## Page (\d+)\s*$")
GROUP_SIZE = 8
RENDER_DPI = 144
SELECTIVE_GROUP_SIZE = 8
SELECTIVE_RENDER_DPI = 108
MAX_SELECTIVE_LONG_EDGE = 1280
JPEG_QUALITY = 76
MATERIAL_IMAGE_GROUP_SIZE = 8
MATERIAL_MAX_LONG_EDGE = 1280
MATERIAL_JPEG_QUALITY = 80
VISUAL_HEADING = re.compile(r"(?m)^### Page (\d+)\s*$")
WRITER_LOCK_PROTOCOL = 1


@contextmanager
def _visual_writer_lock(output_dir: Path):
    """Hold an OS-released exclusive lock while this attempt owns its manifest."""
    lock_path = output_dir / ".visual-writer.lock"
    handle = lock_path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("A visual attempt already owns this output directory") from exc
        else:
            import fcntl

            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("A visual attempt already owns this output directory") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _split_material_sections(transcription: str, identifiers: list[str]) -> dict[str, str]:
    """Split a multi-image transcription by Markdown headings (`##`..`######` or bold header lines)."""
    if not identifiers:
        return {}

    def _clean_body(text: str) -> str:
        return re.sub(r"(?:\r?\n)+---[ \t]*\s*$", "", text.strip()).strip()

    if len(identifiers) == 1:
        ident = identifiers[0]
        cleaned = re.sub(
            rf"(?m)^#{{1,6}}\s+(?:\d+[.)、]\s+)?[*`\s]*{re.escape(ident)}[*`\s]*\r?\n?",
            "",
            transcription,
            count=1,
        ).strip()
        return {ident: _clean_body(cleaned or transcription)}
    positions: list[tuple[int, int, str]] = []
    for ident in identifiers:
        match = re.search(
            rf"(?m)^#{{1,6}}[ \t]+(?:\d+[.)、][ \t]+)?(?:location\s*[:：]\s*)?[*`\s]*{re.escape(ident)}[*`\s]*$",
            transcription,
            flags=re.IGNORECASE,
        )
        if match is None:
            match = re.search(
                rf"(?m)^[ \t]*(?:[-*][ \t]+)?(?:\*\*|`)?{re.escape(ident)}(?:\*\*|`)?[ \t]*$",
                transcription,
            )
        if match:
            positions.append((match.start(), match.end(), ident))
    if len(positions) != len(identifiers):
        return {}
    positions.sort(key=lambda item: item[0])
    result: dict[str, str] = {}
    for idx, (_start, body_start, ident) in enumerate(positions):
        body_end = positions[idx + 1][0] if idx + 1 < len(positions) else len(transcription)
        result[ident] = _clean_body(transcription[body_start:body_end])
    return result


def _optimize_material_image_for_vision(
    raw_data: bytes,
    default_media_type: str,
) -> tuple[bytes, str]:
    """Downscale oversized embedded workbook/document images and JPEG-compress opaque rasters for vision calls.

    Preserves full readability of stamps, logos, charts, and labels at up to 1280px long edge while preventing
    multi-megabyte raw PNG screenshots from consuming 10,000+ vision tokens per image. Falls back untouched if
    `raw_data` is not a decodable raster image (e.g. synthetic test fixtures).
    """
    if not raw_data:
        return raw_data, default_media_type
    try:
        with Image.open(io.BytesIO(raw_data)) as opened:
            width, height = opened.size
            if width < 1 or height < 1:
                return raw_data, default_media_type
            long_edge = max(width, height)
            needs_resize = long_edge > MATERIAL_MAX_LONG_EDGE
            if not needs_resize and len(raw_data) <= 96 * 1024 and default_media_type == "image/jpeg":
                return raw_data, default_media_type
            if opened.mode in ("RGBA", "LA") or (opened.mode == "P" and "transparency" in opened.info):
                rgba = opened.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                rgb = bg
            else:
                rgb = opened.convert("RGB")
            if needs_resize:
                scale = MATERIAL_MAX_LONG_EDGE / float(long_edge)
                new_size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
                resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
                rgb = rgb.resize(new_size, resample)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=MATERIAL_JPEG_QUALITY, optimize=True)
            compressed = buf.getvalue()
            if needs_resize or len(compressed) < len(raw_data):
                return compressed, "image/jpeg"
    except Exception:
        return raw_data, default_media_type
    return raw_data, default_media_type


async def _resolve_material_cache_identity(visual_cache_identity: Any) -> str | None:
    if visual_cache_identity is None:
        return None
    if isinstance(visual_cache_identity, str):
        return visual_cache_identity.strip() or None
    if callable(visual_cache_identity):
        try:
            value = visual_cache_identity()
            if asyncio.iscoroutine(value):
                value = await value
            return value.strip() if isinstance(value, str) and value.strip() else None
        except Exception:
            return None
    return None


async def transcribe_material_images(
    images: list[dict[str, Any]],
    submit_visual: VisualSubmit,
    output_dir: Path,
    *,
    rules_dir: Path | None = None,
    visual_cache_dir: Path | None = None,
    visual_cache_identity: Any = None,
    retry_dir: Path | None = None,
) -> str:
    """Send original embedded material images to the existing vision bridge.

    Supports SHA-256 disk caching (when `visual_cache_dir` is provided) and
    within-batch image deduplication so identical logos/headers across shared
    Excel workbooks are transcribed at most once while preserving every source
    identifier and sheet/cell anchor.
    """
    if not images:
        return ""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    final_path = output_dir / "material-images.md"
    raw_path = output_dir / "material-images-raw.md"
    final_path.unlink(missing_ok=True)
    raw_path.unlink(missing_ok=True)
    image_records = []
    for item in images:
        identifier = str(item.get("identifier") or f"{item.get('sheet', '')}!{item.get('cell', '')}".strip("!"))
        filename = Path(str(item.get("path") or "").replace("\\", "/")).name[:128]
        image_records.append({
            "identifier": identifier[:160], "filename": filename,
            "source": {key: item.get(key) for key in ("sheet", "cell", "row", "column", "sha256")
                       if item.get(key) is not None},
            "status": "pending",
        })
    attempt: dict[str, Any] = {"status": "running"}
    manifest: dict[str, Any] = {"status": "running", "images": image_records, "attempts": [attempt]}
    manifest_path = output_dir / "material-visual.json"
    _save_json(manifest_path, manifest)
    payload: list[dict[str, Any]] = []
    preparation_code = "material_image_read_failed"
    try:
        for index, item in enumerate(images):
            source = Path(str(item.get("path") or ""))
            if not source.is_file():
                raise _VisualPreparationError(
                    "material_image_missing", "Embedded material image is unavailable",
                )
            raw_data = await run_bg_audit(source.read_bytes)
            identifier = str(item.get("identifier") or f"{item.get('sheet', '')}!{item.get('cell', '')}".strip("!"))
            img_sha = hashlib.sha256(raw_data).hexdigest()
            raw_media_type = str(item.get("media_type") or "image/png")
            opt_data, opt_media_type = await run_bg_audit(
                _optimize_material_image_for_vision, raw_data, raw_media_type,
            )
            payload.append({
                "data": opt_data,
                "media_type": opt_media_type,
                "identifier": identifier,
                "sha256": img_sha,
                "raw_item": item,
                "source": {key: item.get(key) for key in ("sheet", "cell", "row", "column", "sha256")
                           if item.get(key) is not None},
            })
            image_records[index].update(
                source=payload[-1]["source"], sha256=img_sha,
                bytes=len(raw_data), sent_bytes=len(opt_data), status="prepared",
            )
    except asyncio.CancelledError:
        diagnostics = {"category": "cancelled", "type": "CancelledError", "causes": []}
        attempt.update(status="cancelled", diagnostics=diagnostics)
        manifest.update(status="cancelled", diagnostics=diagnostics)
        _save_json(manifest_path, manifest)
        raise
    except Exception as exc:
        diagnostics = getattr(exc, "diagnostics", None)
        if not isinstance(diagnostics, dict):
            diagnostics = {"stage": "preparation", "category": "preparation_error",
                           "code": preparation_code}
        diagnostics = dict(diagnostics)
        failed_index = next((index for index, record in enumerate(image_records)
                             if record.get("status") == "pending"), None)
        if failed_index is not None:
            diagnostics["source_identifier"] = image_records[failed_index]["identifier"]
            diagnostics["source"] = image_records[failed_index]["filename"]
            image_records[failed_index]["status"] = "failed"
        else:
            diagnostics["source_identifiers"] = [record["identifier"] for record in image_records]
        attempt.update(status="failed", diagnostics=diagnostics)
        manifest.update(status="failed", diagnostics=diagnostics)
        _save_json(manifest_path, manifest)
        raise

    if retry_dir is not None and retry_dir.resolve() != output_dir.resolve():
        try:
            previous = json.loads((retry_dir / manifest_path.name).read_bytes())
            previous_bytes = (retry_dir / final_path.name).read_bytes()
            transcription = previous_bytes.decode("utf-8")
            identity = ("identifier", "sha256", "source")
            same_images = [
                tuple(image[key] for key in identity) for image in previous["images"]
            ] == [tuple(image[key] for key in identity) for image in image_records]
            valid = (previous["status"] == "complete" and same_images and transcription.strip()
                     and previous["response_sha256"] == hashlib.sha256(previous_bytes).hexdigest()
                     and all(entry["identifier"] in transcription for entry in payload))
        except (OSError, ValueError, TypeError, KeyError):
            valid = False
        if valid:
            final_path.write_bytes(previous_bytes)
            for record in image_records:
                record["status"] = "cached"
            attempt.update(status="complete", cache_hit=True, response_file=final_path.name)
            manifest.update(status="complete", cache_hit=True, cache_hits=len(payload),
                            response_file=final_path.name, response_sha256=previous["response_sha256"])
            _save_json(manifest_path, manifest)
            return transcription

    # Resolve SHA-256 disk cache + within-batch deduplication
    cache_root: Path | None = None
    cache_identity = await _resolve_material_cache_identity(visual_cache_identity)
    if visual_cache_dir is not None:
        cache_root = Path(visual_cache_dir) / "material-images"
    cached_bodies: dict[str, str] = {}
    unique_misses: list[dict[str, Any]] = []
    seen_miss_shas: set[str] = set()
    cache_hits = 0

    for entry in payload:
        img_sha = entry["sha256"]
        if img_sha in cached_bodies:
            cache_hits += 1
            continue
        if cache_root is not None:
            ck = hashlib.sha256(f"v1|{cache_identity or 'default'}|{img_sha}".encode("utf-8")).hexdigest()
            cfile = cache_root / f"{ck}.json"
            if cfile.is_file():
                try:
                    cdata = json.loads(cfile.read_text(encoding="utf-8"))
                    if isinstance(cdata, dict) and isinstance(cdata.get("body"), str) and cdata["body"].strip():
                        cached_bodies[img_sha] = cdata["body"].strip()
                        cache_hits += 1
                        continue
                except (OSError, json.JSONDecodeError):
                    pass
        if img_sha not in seen_miss_shas:
            seen_miss_shas.add(img_sha)
            unique_misses.append(entry)

    # Pure cache hit path: zero vision LLM requests needed!
    if not unique_misses and all(entry["sha256"] in cached_bodies for entry in payload):
        sections = [
            f"## {entry['identifier']}\n{cached_bodies[entry['sha256']]}"
            for entry in payload
        ]
        transcription = "\n\n".join(sections)
        raw_bytes = transcription.encode("utf-8")
        raw_path.write_bytes(raw_bytes)
        final_path.write_bytes(raw_bytes)
        for record in image_records:
            record["status"] = "cached"
            record["cached"] = True
        attempt.update(
            status="complete", cache_hit=True, cache_hits=cache_hits,
            response_file=final_path.name,
            raw_response_file=raw_path.name,
            raw_response_sha256=hashlib.sha256(raw_bytes).hexdigest(),
        )
        manifest.update(
            status="complete", cache_hit=True, cache_hits=cache_hits,
            response_file=final_path.name,
            response_sha256=hashlib.sha256(raw_bytes).hexdigest(),
        )
        _save_json(manifest_path, manifest)
        return transcription

    # Submit ONLY deduplicated uncached representative images (chunked by MATERIAL_IMAGE_GROUP_SIZE)
    try:
        from audit_project_prompts import build_material_image_prompt
        for idx, record in enumerate(image_records):
            is_hit = payload[idx]["sha256"] in cached_bodies
            record["status"] = "cached" if is_hit else "submitted"
            record["cached"] = bool(is_hit)
        _save_json(manifest_path, manifest)
        chunk_transcriptions: list[str] = []
        for start_idx in range(0, len(unique_misses), MATERIAL_IMAGE_GROUP_SIZE):
            batch_entries = unique_misses[start_idx:start_idx + MATERIAL_IMAGE_GROUP_SIZE]
            submit_items = [entry["raw_item"] for entry in batch_entries]
            submit_payload = [
                {key: entry[key] for key in ("data", "media_type", "identifier", "source")}
                for entry in batch_entries
            ]
            prompt = build_material_image_prompt(submit_items)
            part_raw = await submit_visual(prompt, submit_payload)
            chunk_transcriptions.append(part_raw if isinstance(part_raw, str) else "")
        raw_transcription = (
            chunk_transcriptions[0]
            if len(chunk_transcriptions) == 1
            else "\n\n".join(part.strip() for part in chunk_transcriptions if part.strip())
        )
        submit_payload = [
            {key: entry[key] for key in ("data", "media_type", "identifier", "source")}
            for entry in unique_misses
        ]
    except asyncio.CancelledError:
        attempt.update(status="cancelled", diagnostics={
            "category": "cancelled", "type": "CancelledError", "causes": [],
        })
        manifest.update(status="cancelled", diagnostics=attempt["diagnostics"])
        _save_json(manifest_path, manifest)
        raise
    except Exception as exc:
        attempt.update(status="failed", diagnostics=_safe_diagnostics(exc))
        manifest.update(status="failed", diagnostics=attempt["diagnostics"])
        _save_json(manifest_path, manifest)
        raise

    if isinstance(raw_transcription, str):
        raw_bytes = raw_transcription.encode("utf-8")
        raw_path.write_bytes(raw_bytes)
        attempt.update(
            raw_response_file=raw_path.name,
            raw_response_sha256=hashlib.sha256(raw_bytes).hexdigest(),
        )
    else:
        attempt["raw_response_type"] = type(raw_transcription).__name__[:80]
    validation_category = "agent_validation"
    validation_code = "invalid_material_transcription"
    try:
        if not isinstance(raw_transcription, str) or not raw_transcription.strip():
            validation_category = "empty_text"
            validation_code = "empty_material_transcription"
            raise ValueError("Embedded material image transcription is empty")
        expected_identifiers = [str(item["identifier"] or "") for item in submit_payload]
        if any(not identifier for identifier in expected_identifiers):
            validation_category = "missing_identifiers"
            validation_code = "missing_source_identifiers"
            raise ValueError("Embedded material images are missing source identifiers")
        missing_identifiers = [identifier for identifier in expected_identifiers
                               if identifier and identifier not in raw_transcription]
        if missing_identifiers:
            validation_category = "missing_identifiers"
            validation_code = "transcription_omitted_identifiers"
            raise ValueError("Embedded material image transcription omitted source identifiers")
    except ValueError as exc:
        diagnostics = _safe_diagnostics(exc)
        diagnostics.update(category=validation_category, code=validation_code)
        attempt.update(status="invalid_format", diagnostics=diagnostics)
        manifest.update(status="failed", diagnostics=attempt["diagnostics"])
        _save_json(manifest_path, manifest)
        raise

    # Persist per-image cache entries and expand deduped/cached bodies back to all identifiers
    parsed_sections = _split_material_sections(raw_transcription, expected_identifiers)
    for entry in unique_misses:
        body = parsed_sections.get(entry["identifier"])
        if body:
            cached_bodies[entry["sha256"]] = body
            if cache_root is not None:
                try:
                    cache_root.mkdir(parents=True, exist_ok=True)
                    ck = hashlib.sha256(
                        f"v1|{cache_identity or 'default'}|{entry['sha256']}".encode("utf-8")
                    ).hexdigest()
                    _save_json(cache_root / f"{ck}.json", {
                        "version": 1, "sha256": entry["sha256"],
                        "identity": cache_identity or "default", "body": body,
                    })
                except OSError:
                    pass

    if len(unique_misses) < len(payload) and all(entry["sha256"] in cached_bodies for entry in payload):
        transcription = "\n\n".join(
            f"## {entry['identifier']}\n{cached_bodies[entry['sha256']]}"
            for entry in payload
        )
        final_bytes = transcription.encode("utf-8")
    else:
        transcription = raw_transcription
        final_bytes = raw_bytes

    final_path.write_bytes(final_bytes)
    attempt.update(
        status="complete", response_file=final_path.name,
        cache_hits=cache_hits, deduped_count=len(payload) - len(unique_misses),
    )
    manifest.update(
        status="complete", response_file=final_path.name,
        cache_hits=cache_hits, deduped_count=len(payload) - len(unique_misses),
        response_sha256=hashlib.sha256(final_bytes).hexdigest(),
    )
    _save_json(manifest_path, manifest)
    return transcription


def _save_json(path: Path, value: Any) -> None:
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    temporary.replace(path)


def _split_pages(report_text: str, page_count: int) -> dict[int, str]:
    matches = list(PAGE_MARKER.finditer(report_text))
    actual_headings = [int(item.group(1)) for item in matches]
    counts = Counter(actual_headings)
    duplicate_pages = sorted(number for number, count in counts.items() if count > 1)
    unexpected_pages = sorted(number for number in counts if not 1 <= number <= page_count)
    missing = [number for number in range(1, page_count + 1) if number not in counts]
    if duplicate_pages or unexpected_pages or missing:
        raise _VisualPreparationError(
            "visual_page_markers_invalid", "Visual page markers do not match the PDF pages",
            {"expected_pages": list(range(1, page_count + 1)),
             "expected_page_count": page_count, "actual_headings": actual_headings,
             "missing_pages": missing, "missing_page_count": len(missing),
             "duplicate_pages": duplicate_pages, "duplicate_page_count": len(duplicate_pages),
             "unexpected_pages": unexpected_pages, "unexpected_page_count": len(unexpected_pages),
             "empty_sections": []},
        )
    pages: dict[int, str] = {}
    for index, match in enumerate(matches):
        page_number = int(match.group(1))
        end = matches[index + 1].start() if index + 1 < len(matches) else len(report_text)
        pages[page_number] = report_text[match.start():end].rstrip()
    return pages


class _VisualPreparationError(ValueError):
    """Describe safe local visual preparation failures without arbitrary exception text."""

    def __init__(self, code: str, message: str, validation: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.diagnostics = {"stage": "preparation", "category": "preparation_error", "code": code}
        if validation is not None:
            self.diagnostics["validation"] = validation


class _VisualValidationError(ValueError):
    """Represent safe, page-structure validation details for a visual response."""

    def __init__(self, message: str, code: str, validation: dict[str, Any]) -> None:
        super().__init__(message)
        self.diagnostics = {
            "cause_category": "agent_validation", "code": code, "validation": validation,
        }


def _validate_response(raw: Any, pages: list[int], context_pages: list[int]) -> str:
    """Check per-page response structure only; page interpretations stay with the LLM."""
    if not isinstance(raw, str) or not raw.strip():
        raise _VisualValidationError(
            "Visual response is empty", "visual_response_empty",
            {"expected_pages": pages, "actual_headings": [], "missing_pages": pages,
             "duplicate_pages": [], "unexpected_pages": [], "empty_sections": []},
        )
    matches = list(VISUAL_HEADING.finditer(raw))
    found = [int(match.group(1)) for match in matches]
    if found != pages:
        missing = [page for page in pages if found.count(page) == 0]
        duplicates = sorted(page for page in set(found) if found.count(page) > 1)
        unexpected = [page for page in found if page not in pages]
        raise _VisualValidationError(
            f"Visual page headings must exactly cover {pages} once in order; "
            f"missing={missing}, duplicates={duplicates}, unexpected={unexpected} "
            f"(context pages are not coverage: {context_pages})",
            "visual_page_headings_mismatch",
            {"expected_pages": pages, "actual_headings": found, "missing_pages": missing,
             "duplicate_pages": duplicates, "unexpected_pages": unexpected, "empty_sections": []},
        )
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(raw)
        if not raw[match.end():end].strip():
            raise _VisualValidationError(
                f"Visual page section {pages[index]} has empty content",
                "visual_page_section_empty",
                {"expected_pages": pages, "actual_headings": found, "missing_pages": [],
                 "duplicate_pages": [], "unexpected_pages": [],
                 "empty_sections": [pages[index]]},
            )
    return raw


def _read_pdf_page_count(pdf_path: Path) -> int:
    """Read PDF page count in a worker thread under `_PYMUPDF_LOCK`."""
    with _PYMUPDF_LOCK:
        with pymupdf.open(pdf_path) as pdf:
            return int(pdf.page_count)


def _inspect_xref_visual_nature(pdf: Any, xref: int) -> tuple[str, bool]:
    """Return `(sha256_digest, is_solid_single_color_patch)` for one embedded PDF image xref."""
    raw_bytes: bytes | None = None
    pil_img: Image.Image | None = None
    if xref > 0:
        try:
            extracted = pdf.extract_image(xref)
            if isinstance(extracted, dict) and isinstance(extracted.get("image"), (bytes, bytearray)):
                raw_bytes = bytes(extracted["image"])
                pil_img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
        except Exception:
            pil_img = None
    if pil_img is None and xref > 0:
        try:
            pix = pymupdf.Pixmap(pdf, xref)
            if pix.n - pix.alpha != 3:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            raw_bytes = bytes(pix.samples)
            pil_img = Image.frombytes("RGB", (max(1, pix.width), max(1, pix.height)), raw_bytes)
        except Exception:
            return f"xref:{xref}", False
    if pil_img is None:
        return f"xref:{xref}", False
    digest = hashlib.sha256(raw_bytes or b"").hexdigest()
    try:
        extrema = pil_img.getextrema()
    except Exception:
        return digest, False
    # Pure black desensitization boxes or solid single-color bars have near-zero RGB channel spread
    if isinstance(extrema, (list, tuple)) and len(extrema) == 3 and all(
        isinstance(ch, tuple) and len(ch) == 2 for ch in extrema
    ):
        spread = max(int(ch[1]) - int(ch[0]) for ch in extrema)
        if spread <= 12:
            return digest, True
    return digest, False


def detect_visual_candidate_pages(
    pdf_path: Path,
    text_pages: Mapping[int, str] | None = None,
) -> list[int]:
    """Identify 1-based PDF pages containing meaningful photos, scans, or vector charts.

    Filters out pure-black/white desensitization patches, microscopic icons, and recurring
    header/footer template logos so pure-text reports make 0 vision LLM calls and reports
    with 1-2 photo pages only render and submit those pages.
    """
    pdf_path = Path(pdf_path)
    xref_cache: dict[int, tuple[str, bool]] = {}
    page_placements: dict[int, list[dict[str, Any]]] = {}
    digest_pages: dict[str, set[int]] = {}
    digest_all_margin_small: dict[str, bool] = {}
    stationary_placement_pages: dict[tuple[str, int, int, int, int], set[int]] = {}
    candidates: set[int] = set()

    with _PYMUPDF_LOCK:
        with pymupdf.open(pdf_path) as pdf:
            page_count = int(pdf.page_count)
            page_dims: dict[int, tuple[float, float]] = {}
            page_vector_boxes: dict[int, list[tuple[tuple[int, int, int, int], int]]] = {}
            box_page_occurrences: dict[tuple[int, int, int, int], set[int]] = {}
            for page_idx in range(page_count):
                pno = page_idx + 1
                page = pdf[page_idx]
                rect = page.rect
                pw = max(1.0, float(rect.width))
                ph = max(1.0, float(rect.height))
                page_dims[pno] = (pw, ph)
                page_area = pw * ph

                placements: list[dict[str, Any]] = []
                try:
                    img_infos = page.get_image_info(xrefs=True)
                except TypeError:
                    img_infos = page.get_image_info()
                for info in img_infos:
                    bbox = pymupdf.Rect(info.get("bbox") or (0, 0, 0, 0)) * page.rotation_matrix
                    disp_w = abs(float(bbox.width))
                    disp_h = abs(float(bbox.height))
                    px_w = int(info.get("width") or 0)
                    px_h = int(info.get("height") or 0)
                    # Skip tiny icons, thin borders, or 1x1 spacer masks
                    if disp_w < 32.0 or disp_h < 32.0:
                        continue
                    if (0 < px_w < 40) or (0 < px_h < 40):
                        continue
                    xref = int(info.get("xref") or 0)
                    if xref > 0:
                        if xref not in xref_cache:
                            xref_cache[xref] = _inspect_xref_visual_nature(pdf, xref)
                        digest, is_solid = xref_cache[xref]
                    else:
                        raw_digest = info.get("digest")
                        digest = (
                            raw_digest.hex()
                            if isinstance(raw_digest, (bytes, bytearray))
                            else f"inline:{pno}:{round(bbox.x0, 1)}:{round(bbox.y0, 1)}"
                        )
                        is_solid = False
                    if is_solid:
                        continue
                    area_ratio = (disp_w * disp_h) / page_area
                    in_header_or_footer = (float(bbox.y1) <= ph * 0.16) or (float(bbox.y0) >= ph * 0.86)
                    is_margin_logo_shape = in_header_or_footer and area_ratio < 0.08
                    pos_key = (
                        digest,
                        int(round(float(bbox.x0) / 10.0)),
                        int(round(float(bbox.y0) / 10.0)),
                        int(round(float(bbox.x1) / 10.0)),
                        int(round(float(bbox.y1) / 10.0)),
                    )
                    placements.append({
                        "digest": digest,
                        "pos_key": pos_key,
                        "area_ratio": area_ratio,
                        "is_margin_logo_shape": is_margin_logo_shape,
                    })
                    digest_pages.setdefault(digest, set()).add(pno)
                    stationary_placement_pages.setdefault(pos_key, set()).add(pno)
                    digest_all_margin_small[digest] = (
                        digest_all_margin_small.get(digest, True) and is_margin_logo_shape
                    )
                page_placements[pno] = placements

                # Collect stroked vector curve / chart plot segments (excluding fill-only glyph watermarks,
                # simple table grid lines, margin logos, and cross-page recurring watermark shapes)
                vec_entries: list[tuple[tuple[int, int, int, int], int]] = []
                try:
                    drawings = page.get_drawings()
                except Exception:
                    drawings = []
                for drawing in drawings:
                    # Fill-only shapes without stroke (`color is None`) are text glyph outlines / watermarks, not line charts
                    if drawing.get("color") is None:
                        continue
                    d_rect = drawing.get("rect")
                    box_key = (0, 0, 0, 0)
                    if d_rect is not None:
                        dr = pymupdf.Rect(d_rect)
                        if float(dr.y1) <= ph * 0.12 or float(dr.y0) >= ph * 0.90:
                            continue
                        if abs(float(dr.width)) < 8.0 and abs(float(dr.height)) < 8.0:
                            continue
                        box_key = (round(float(dr.x0)), round(float(dr.y0)), round(float(dr.x1)), round(float(dr.y1)))
                    seg_cnt = 0
                    for item in drawing.get("items") or ():
                        if not item:
                            continue
                        op = item[0]
                        if op == "c":
                            seg_cnt += 1
                        elif op == "l" and len(item) >= 3:
                            p1, p2 = item[1], item[2]
                            if abs(float(p1.x) - float(p2.x)) > 1.5 and abs(float(p1.y) - float(p2.y)) > 1.5:
                                seg_cnt += 1
                    if seg_cnt > 0:
                        vec_entries.append((box_key, seg_cnt))
                        if box_key != (0, 0, 0, 0):
                            box_page_occurrences.setdefault(box_key, set()).add(pno)
                page_vector_boxes[pno] = vec_entries

                # Check scanned / image-only pages (very little extractable text + large bitmap)
                if placements:
                    raw_txt = (
                        str(text_pages.get(pno) or "")
                        if text_pages is not None and pno in text_pages
                        else page.get_text("text")
                    )
                    body_txt = re.sub(r"(?m)^## Page \d+\s*$", "", raw_txt)
                    non_ws_chars = len(re.sub(r"\s+", "", body_txt))
                    if non_ws_chars < 25 and any(pl["area_ratio"] >= 0.15 for pl in placements):
                        candidates.add(pno)

            recurring_vector_watermarks = {
                bkey
                for bkey, bpages in box_page_occurrences.items()
                if len(bpages) >= 3 or (page_count >= 2 and len(bpages) == page_count)
            }
            for pno, vec_entries in page_vector_boxes.items():
                non_watermark_segs = sum(
                    cnt for bkey, cnt in vec_entries if bkey not in recurring_vector_watermarks
                )
                if non_watermark_segs >= 24:
                    candidates.add(pno)

    recurring_header_logos = {
        digest
        for digest, pages_with_digest in digest_pages.items()
        if digest_all_margin_small.get(digest, False)
        and (len(pages_with_digest) >= 3 or (page_count >= 2 and len(pages_with_digest) == page_count))
    }
    recurring_stationary_templates = {
        pos_key
        for pos_key, pages_with_pos in stationary_placement_pages.items()
        if len(pages_with_pos) >= 4 or (page_count >= 3 and len(pages_with_pos) == page_count)
    }
    for pno, placements in page_placements.items():
        if pno in candidates:
            continue
        if any(
            pl["digest"] not in recurring_header_logos and pl["pos_key"] not in recurring_stationary_templates
            for pl in placements
        ):
            candidates.add(pno)

    return sorted(candidates)


def _render_pages(
    pdf_path: Path,
    page_numbers: list[int],
    dpi: int = RENDER_DPI,
    *,
    image_format: str = "png",
) -> list[dict[str, Any]]:
    """Render selected one-based PDF pages as separate PNG or JPEG payloads without monopolizing `_PYMUPDF_LOCK`."""
    raw_rasters: list[tuple[int, int, int, bytes]] = []
    with _PYMUPDF_LOCK:
        pdf = pymupdf.open(pdf_path)
    try:
        for idx, page_number in enumerate(page_numbers):
            with _PYMUPDF_LOCK:
                if page_number < 1 or page_number > pdf.page_count:
                    raise ValueError(f"Requested image page is outside the PDF: {page_number}")
                page = pdf[page_number - 1]
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                raw_rasters.append((page_number, pix.width, pix.height, bytes(pix.samples)))
            if idx + 1 < len(page_numbers):
                time.sleep(0)
    finally:
        with _PYMUPDF_LOCK:
            pdf.close()

    use_jpeg = str(image_format or "png").strip().lower() in {"jpeg", "jpg"}
    images: list[dict[str, Any]] = []
    for page_number, width, height, samples in raw_rasters:
        buf = io.BytesIO()
        pil_image = Image.frombytes("RGB", (width, height), samples)
        if use_jpeg:
            long_edge = max(width, height)
            if long_edge > MAX_SELECTIVE_LONG_EDGE:
                scale = MAX_SELECTIVE_LONG_EDGE / float(long_edge)
                resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
                pil_image = pil_image.resize(
                    (max(1, int(round(width * scale))), max(1, int(round(height * scale)))),
                    resample,
                )
            pil_image.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
            media_type = "image/jpeg"
        else:
            pil_image.save(buf, format="PNG", compress_level=3)
            media_type = "image/png"
        images.append({
            "data": buf.getvalue(),
            "media_type": media_type,
            "identifier": f"page-{page_number}",
            "page": page_number,
        })
    return images


def _safe_diagnostics(exc: BaseException) -> dict[str, Any]:
    """Keep useful failure categories and codes without retaining arbitrary exception text."""
    direct_diagnostics = getattr(exc, "diagnostics", None)
    if isinstance(direct_diagnostics, Mapping) and direct_diagnostics.get("stage") == "preparation":
        safe: dict[str, Any] = {"stage": "preparation", "category": "preparation_error"}
        code = direct_diagnostics.get("code")
        if isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,63}", code):
            safe["code"] = code
        for key in ("source", "source_identifier"):
            value = direct_diagnostics.get(key)
            if isinstance(value, str) and len(value) <= 160 and "\\" not in value and not re.match(r"^[A-Za-z]:", value):
                safe[key] = value
        source_identifiers = direct_diagnostics.get("source_identifiers")
        if isinstance(source_identifiers, list):
            safe["source_identifiers"] = [value[:160] for value in source_identifiers[:100]
                                          if isinstance(value, str) and "\\" not in value]
        validation = direct_diagnostics.get("validation")
        if isinstance(validation, Mapping):
            safe_validation = {}
            for key in ("expected_pages", "actual_headings", "missing_pages", "duplicate_pages",
                        "unexpected_pages", "empty_sections"):
                value = validation.get(key)
                if isinstance(value, list) and all(type(item) is int and 1 <= item <= 1_000_000 for item in value):
                    safe_validation[key] = value
            for key in ("expected_page_count", "missing_page_count", "duplicate_page_count",
                        "unexpected_page_count"):
                value = validation.get(key)
                if type(value) is int and 0 <= value <= 1_000_000:
                    safe_validation[key] = value
            safe["validation"] = safe_validation
        return safe
    def safe_code(value: Any) -> str | None:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,63}", value):
            return None
        return value

    def field(error: BaseException, name: str) -> Any:
        try:
            diagnostics = getattr(error, "diagnostics", None)
            if isinstance(diagnostics, Mapping) and name in diagnostics:
                return diagnostics[name]
            return getattr(error, name, None)
        except Exception:
            return None

    def safe_label(value: Any, limit: int = 96) -> str | None:
        if not isinstance(value, str) or len(value) > limit \
                or not re.fullmatch(r"[A-Za-z0-9_.:/-]+", value):
            return None
        return value

    def safe_response_metadata(value: Any) -> dict[str, Any] | None:
        if not isinstance(value, Mapping):
            return None
        safe_summaries: list[dict[str, Any]] = []
        summaries = value.get("response_summaries")
        if isinstance(summaries, list):
            for summary in summaries[:8]:
                if not isinstance(summary, Mapping):
                    continue
                item: dict[str, Any] = {}
                state = summary.get("state")
                if isinstance(state, str) and state.lower() in {
                    "complete", "incomplete", "failed", "streaming", "cancelled", "interrupted", "unknown",
                }:
                    item["state"] = state.lower()
                reason = summary.get("finish_reason")
                if isinstance(reason, str) and reason.lower() in {
                    "stop", "length", "max_tokens", "content_filter", "tool_calls", "incomplete", "error",
                }:
                    item["finish_reason"] = reason.lower()
                part_types = summary.get("part_types")
                if isinstance(part_types, list):
                    item["part_types"] = [label for raw in part_types[:12]
                                           if (label := safe_label(raw, 64)) is not None]
                lengths = summary.get("text_lengths")
                if isinstance(lengths, Mapping):
                    safe_lengths = {
                        label: count for key, count in list(lengths.items())[:12]
                        if (label := safe_label(key, 64)) is not None
                        and isinstance(count, int) and 0 <= count <= 1_000_000_000
                    }
                    if safe_lengths:
                        item["text_lengths"] = safe_lengths
                elif isinstance(lengths, list):
                    item["text_lengths"] = [count for count in lengths[:12]
                                             if isinstance(count, int) and 0 <= count <= 1_000_000_000]
                for key in ("model_name", "provider_name", "provider_response_id"):
                    label = safe_label(summary.get(key))
                    if label:
                        item[key] = label
                if item:
                    safe_summaries.append(item)
        safe_metadata: dict[str, Any] = {}
        if safe_summaries:
            safe_metadata["response_summaries"] = safe_summaries
        attempts = value.get("failed_attempt_count")
        if isinstance(attempts, int) and 0 <= attempts <= 100:
            safe_metadata["failed_attempt_count"] = attempts
        upstream_status = value.get("upstream_status")
        if isinstance(upstream_status, int) and 100 <= upstream_status <= 599:
            safe_metadata["upstream_status"] = upstream_status
        for key in ("request-id", "x-request-id", "request_id", "x_request_id"):
            request_id = safe_label(value.get(key), 128)
            if request_id:
                safe_metadata[key] = request_id
        retry_after = value.get("retry-after")
        if isinstance(retry_after, int) and 0 <= retry_after <= 86_400:
            safe_metadata["retry-after"] = retry_after
        elif isinstance(retry_after, str) and re.fullmatch(r"[A-Za-z0-9 ,:./-]{1,40}", retry_after):
            safe_metadata["retry-after"] = retry_after
        return safe_metadata or None

    def safe_validation(value: Any) -> dict[str, Any] | None:
        if not isinstance(value, Mapping):
            return None
        allowed = (
            "expected_pages", "actual_headings", "missing_pages", "duplicate_pages",
            "unexpected_pages", "empty_sections",
        )
        safe: dict[str, Any] = {}
        for key in allowed:
            numbers = value.get(key)
            if isinstance(numbers, list) and len(numbers) <= 200 and all(
                type(number) is int and 1 <= number <= 1_000_000 for number in numbers
            ):
                safe[key] = numbers
        return safe or None

    causes: list[dict[str, Any]] = []
    current: BaseException | None = exc
    status: int | None = None
    upstream_status_seen = False
    code: str | None = None
    finish_reason: str | None = None
    while current is not None and len(causes) < 5:
        item: dict[str, Any] = {"type": type(current).__name__[:80]}
        current_code = safe_code(field(current, "code"))
        current_status = field(current, "status")
        if current_status is None:
            current_status = field(current, "status_code")
        if isinstance(current_status, int) and 100 <= current_status <= 599:
            item["status"] = current_status
            status = status or current_status
            diagnostic_data = field(current, "diagnostics")
            if not isinstance(diagnostic_data, Mapping) or "status" not in diagnostic_data:
                upstream_status_seen = True
        if current_code:
            item["code"] = current_code
            code = code or current_code
        reason = field(current, "finish_reason")
        if isinstance(reason, str) and reason.lower() in {
            "stop", "length", "max_tokens", "content_filter", "tool_calls", "incomplete", "error",
        }:
            item["finish_reason"] = reason.lower()
            finish_reason = finish_reason or reason.lower()
        if not causes:
            diagnostic_data = field(current, "diagnostics")
            if isinstance(diagnostic_data, Mapping):
                cause_category = safe_label(diagnostic_data.get("cause_category"), 80)
                if cause_category:
                    item["cause_category"] = cause_category
                exception_chain = diagnostic_data.get("exception_chain")
                if isinstance(exception_chain, list):
                    safe_chain = [label for raw in exception_chain[:5]
                                  if (label := safe_label(raw, 80)) is not None]
                    if safe_chain:
                        item["exception_chain"] = safe_chain
                validation = safe_validation(diagnostic_data.get("validation"))
                if validation:
                    item["validation"] = validation
            response_metadata = safe_response_metadata(field(current, "response_metadata"))
            if response_metadata:
                item["response_metadata"] = response_metadata
                upstream_status_seen = upstream_status_seen or isinstance(
                    response_metadata.get("upstream_status"), int,
                )
                if status is None and isinstance(response_metadata.get("upstream_status"), int):
                    status = response_metadata["upstream_status"]
                summaries = response_metadata.get("response_summaries", [])
                for summary in summaries:
                    summary_reason = summary.get("finish_reason")
                    if summary_reason:
                        item.setdefault("finish_reason", summary_reason)
                        finish_reason = finish_reason or summary_reason
        causes.append(item)
        current = current.__cause__ or current.__context__

    name = type(exc).__name__.lower()
    core_category = causes[0].get("cause_category") if causes else None
    known_core_categories = {
        "agent_validation", "empty_text", "http", "incomplete", "incomplete_output", "timeout",
        "upstream_http_error", "provider_http_error", "provider_error", "retry_exhausted",
        "model_error", "validation_error", "cancelled",
    }
    if core_category in known_core_categories:
        category = core_category
    elif isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or "timeout" in name or code and "timeout" in code.lower():
        category = "timeout"
    elif finish_reason in {"length", "max_tokens", "incomplete"} or any(
        item.get("response_metadata", {}).get("response_summaries")
        and any(summary.get("state") in {"incomplete", "interrupted"}
                for summary in item["response_metadata"]["response_summaries"])
        for item in causes
    ):
        category = "incomplete_output"
    elif upstream_status_seen:
        category = "upstream_http_error"
    elif isinstance(exc, (ValueError, TypeError)):
        category = "validation_error"
    else:
        category = "provider_error"
    result: dict[str, Any] = {"category": category, "type": type(exc).__name__[:80], "causes": causes}
    if code:
        result["code"] = code
    if status:
        result["status"] = status
    if finish_reason:
        result["finish_reason"] = finish_reason
    if causes and causes[0].get("validation"):
        result["validation"] = causes[0]["validation"]
    if causes and causes[0].get("response_metadata"):
        result["response_metadata"] = causes[0]["response_metadata"]
    return result


def load_completed_visual_results(output_dir: Path) -> list[dict[str, Any]]:
    """Load only completed, hash-verified, correctly formatted groups from a visual manifest.

    Failed and cancelled attempts may contain successful sibling groups. Invalid,
    missing, traversing, or tampered response references are skipped.
    """
    root = Path(output_dir).resolve()
    try:
        manifest = json.loads((root / "visual.json").read_text(encoding="utf-8"))
        page_count = manifest.get("page_count")
        group_size = manifest.get("group_size")
        page_records = manifest.get("pages")
        groups = manifest.get("groups")
    except (OSError, UnicodeError, json.JSONDecodeError, AttributeError):
        return []
    if (not isinstance(manifest, dict) or manifest.get("status") not in {"complete", "failed", "cancelled", "skipped"}
            or not isinstance(page_count, int) or page_count < 1
            or not isinstance(group_size, int) or group_size < 1
            or not isinstance(page_records, list) or len(page_records) != page_count
            or not isinstance(groups, list)):
        return []
    if [p.get("page") if isinstance(p, dict) else None for p in page_records] != list(range(1, page_count + 1)):
        return []
    is_selective = bool(manifest.get("only_visual_pages"))
    candidate_pages = manifest.get("candidate_pages") if is_selective else None
    if is_selective:
        if not isinstance(candidate_pages, list) or any(
            type(p) is not int or not (1 <= p <= page_count) for p in candidate_pages
        ):
            return []
        expected_group_slices = [
            candidate_pages[pos:pos + group_size]
            for pos in range(0, len(candidate_pages), group_size)
        ]
    else:
        expected_group_slices = [
            list(range(start, min(start + group_size, page_count + 1)))
            for start in range(1, page_count + 1, group_size)
        ]
    group_counts = Counter(
        group.get("group") for group in groups
        if isinstance(group, dict) and type(group.get("group")) is int
    )
    duplicate_groups = {number for number, count in group_counts.items() if count > 1}
    results: list[dict[str, Any]] = []
    for group in groups:
        if not isinstance(group, dict) or group.get("status") != "complete":
            continue
        number = group.get("group")
        if type(number) is not int or number < 1 or number > len(expected_group_slices) or number in duplicate_groups:
            continue
        expected_pages = expected_group_slices[number - 1]
        expected_context = [] if is_selective else ([expected_pages[0] - 1] if expected_pages and expected_pages[0] > 1 else [])
        pages, context = group.get("pages"), group.get("context_pages")
        if (not expected_pages or pages != expected_pages or context != expected_context
                or any(page_records[p - 1].get("status") != "complete"
                       or page_records[p - 1].get("group") != number for p in expected_pages)):
            continue
        relative = group.get("completed_response_file")
        recorded_hash = group.get("response_sha256")
        if not isinstance(relative, str) or not relative or not isinstance(recorded_hash, str) \
                or not re.fullmatch(r"[0-9a-f]{64}", recorded_hash):
            continue
        response_path = (root / relative).resolve()
        try:
            response_path.relative_to(root)
            response_bytes = response_path.read_bytes()
            if hashlib.sha256(response_bytes).hexdigest() != recorded_hash:
                continue
            response = response_bytes.decode("utf-8")
            _validate_response(response, pages, context)
        except (ValueError, OSError, UnicodeError):
            continue
        results.append({
            "group": number, "pages": pages, "context_pages": context, "markdown": response,
            "response_file": response_path.relative_to(root).as_posix(),
            "reused": bool(group.get("reused")), "submitted": bool(group.get("submitted")),
            "cache_source": group.get("cache_source"),
        })
    return results


def _load_complete_cache(
    cache_dir: Path | None,
    page_count: int,
    dpi: int,
    *,
    expected_group_size: int = GROUP_SIZE,
    only_visual_pages: bool = False,
    candidate_pages: list[int] | None = None,
    image_format: str = "png",
) -> tuple[dict[str, Any] | None, str | None]:
    """Read a structurally complete visual cache from one prior attempt directory."""
    if cache_dir is None:
        return None, None
    cache_dir = Path(cache_dir).resolve()
    manifest_path = cache_dir / "visual.json"
    try:
        raw_bytes = manifest_path.read_bytes()
        manifest = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, None
    if not isinstance(manifest, dict) or manifest.get("status") not in {"complete", "failed", "cancelled"}:
        return None, None
    try:
        cached_pages = int(manifest.get("page_count"))
        cached_dpi = int(manifest.get("render_dpi"))
        cached_group_size = int(manifest.get("group_size"))
    except (TypeError, ValueError):
        return None, None
    if cached_pages != page_count or cached_dpi != dpi or cached_group_size != expected_group_size:
        return None, None
    if bool(manifest.get("only_visual_pages")) != bool(only_visual_pages):
        return None, None
    cached_fmt = str(manifest.get("image_format") or "png").strip().lower()
    if cached_fmt != str(image_format or "png").strip().lower():
        return None, None

    expected_page_numbers = list(range(1, page_count + 1))
    pages = manifest.get("pages")
    if not isinstance(pages, list) or [item.get("page") if isinstance(item, dict) else None for item in pages] != expected_page_numbers:
        return None, None
    expected_groups: list[tuple[int, list[int], list[int]]] = []
    if only_visual_pages:
        cands = list(candidate_pages or [])
        if manifest.get("candidate_pages") != cands:
            return None, None
        for pos in range(0, len(cands), expected_group_size):
            group_number = len(expected_groups) + 1
            group_pages = cands[pos:pos + expected_group_size]
            expected_groups.append((group_number, group_pages, []))
    else:
        for start in range(1, page_count + 1, expected_group_size):
            group_number = len(expected_groups) + 1
            group_pages = list(range(start, min(start + expected_group_size, page_count + 1)))
            context = [start - 1] if start > 1 else []
            expected_groups.append((group_number, group_pages, context))
    groups = manifest.get("groups")
    if not isinstance(groups, list) or len(groups) != len(expected_groups):
        return None, None
    if any(not isinstance(page, dict) or page.get("page") != expected
           for page, expected in zip(pages, expected_page_numbers)):
        return None, None
    for cached_group, (number, group_pages, context_pages) in zip(groups, expected_groups):
        if (not isinstance(cached_group, dict) or cached_group.get("group") != number
                or cached_group.get("pages") != group_pages
                or cached_group.get("context_pages") != context_pages):
            return None, None
    return manifest, hashlib.sha256(raw_bytes).hexdigest()


def _cached_response(
    cache_dir: Path | None,
    cache_manifest: dict[str, Any] | None,
    cache_manifest_sha256: str | None,
    *,
    group_number: int,
    pages: list[int],
    context_pages: list[int],
    prompt_sha256: str,
    image_records: list[dict[str, Any]],
    cache_identity: str | None,
    cache_context: str | None,
) -> tuple[Path, str, dict[str, Any]] | None:
    """Return a prior group response only when prompt, rendered pages, and raw format match."""
    if (cache_dir is None or cache_manifest is None or cache_manifest_sha256 is None
            or not cache_identity or not isinstance(cache_context, str)):
        return None
    if cache_manifest.get("cache_context") != cache_context:
        return None
    cached_groups = cache_manifest.get("groups")
    if not isinstance(cached_groups, list) or group_number < 1 or group_number > len(cached_groups):
        return None
    source_group = cached_groups[group_number - 1]
    if (not isinstance(source_group, dict)
            or source_group.get("group") != group_number
            or source_group.get("status") != "complete"
            or source_group.get("pages") != pages
            or source_group.get("context_pages") != context_pages
            or source_group.get("cache_identity") != cache_identity):
        return None
    page_records = cache_manifest.get("pages")
    if not isinstance(page_records, list) or any(
        page > len(page_records) or not isinstance(page_records[page - 1], dict)
        or page_records[page - 1].get("status") != "complete"
        or page_records[page - 1].get("group") != group_number
        for page in pages
    ):
        return None
    source_prompt_sha256 = source_group.get("input_prompt_sha256")
    if not source_prompt_sha256:
        attempts = source_group.get("attempts")
        if not isinstance(attempts, list) or not attempts or not isinstance(attempts[0], dict):
            return None
        source_prompt_sha256 = attempts[0].get("prompt_sha256")
    if source_prompt_sha256 != prompt_sha256:
        return None
    cached_images = source_group.get("images")
    if not isinstance(cached_images, list):
        return None
    try:
        image_keys = ("page", "identifier", "media_type", "sha256", "bytes")
        current_image_fingerprints = [tuple(item[key] for key in image_keys) for item in image_records]
        cached_image_fingerprints = [tuple(item[key] for key in image_keys) for item in cached_images]
    except (KeyError, TypeError):
        return None
    if current_image_fingerprints != cached_image_fingerprints:
        return None

    response_name = source_group.get("completed_response_file")
    if not isinstance(response_name, str) or not response_name.strip():
        return None
    source_root = Path(cache_dir).resolve()
    response_path = (source_root / response_name).resolve()
    try:
        response_path.relative_to(source_root)
    except ValueError:
        return None
    if not response_path.is_file():
        return None
    try:
        response_bytes = response_path.read_bytes()
        response = response_bytes.decode("utf-8")
        _validate_response(response, pages, context_pages)
    except (OSError, UnicodeError, ValueError):
        return None
    response_sha256 = hashlib.sha256(response_bytes).hexdigest()
    recorded_response_sha256 = source_group.get("response_sha256")
    if not isinstance(recorded_response_sha256, str) or recorded_response_sha256 != response_sha256:
        return None
    source = {
        "attempt_dir": str(source_root),
        "manifest_file": "visual.json",
        "manifest_sha256": cache_manifest_sha256,
        "group": group_number,
        "response_file": response_path.relative_to(source_root).as_posix(),
        "response_sha256": response_sha256,
    }
    return response_path, response, source


def _build_visual_prompt(
    page_text: str,
    pages: list[int],
    context_pages: list[int],
    *,
    page_count: int = 0,
    rules_dir: Path | None = None,
) -> str:
    from audit_project_prompts import build_visual_prompt
    return build_visual_prompt(page_text, pages, context_pages, page_count=page_count, rules_dir=rules_dir)


async def _emit(
    callback: Progress | None, completed: int, total: int, message: str,
) -> None:
    if callback is None:
        return
    result = callback({"stage": "visual", "completed": completed, "total": total, "message": message})
    if inspect.isawaitable(result):
        await result


async def _inspect_report_impl(
    pdf_path: Path,
    report_text: str,
    submit_visual: VisualSubmit,
    output_dir: Path,
    on_progress: Progress | None = None,
    *,
    rules_dir: Path | None = None,
    visual_cache_dir: Path | None = None,
    visual_cache_identity: VisualCacheIdentity | None = None,
    visual_cache_context: str | None = None,
    visual_dpi: int = RENDER_DPI,
    only_visual_pages: bool = False,
    group_size: int | None = None,
    image_format: str = "png",
) -> list[dict[str, Any]]:
    """Render and submit report pages in bounded groups (selective image-bearing pages or full report)."""
    pdf_path, output_dir = Path(pdf_path), Path(output_dir)
    try:
        visual_dpi = int(visual_dpi)
        if visual_dpi < 1:
            raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise _VisualPreparationError(
            "visual_render_settings_invalid", "Visual render DPI must be a positive integer",
        ) from exc
    normalized_format = "jpeg" if str(image_format or "png").strip().lower() in {"jpeg", "jpg"} else "png"
    eff_group_size = (
        int(group_size)
        if isinstance(group_size, int) and group_size >= 1
        else (SELECTIVE_GROUP_SIZE if only_visual_pages else GROUP_SIZE)
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        page_count = await run_bg_audit(_read_pdf_page_count, pdf_path)
    except Exception as exc:
        raise _VisualPreparationError("visual_pdf_invalid", "Visual report PDF could not be opened") from exc
    if page_count < 1:
        raise _VisualPreparationError("visual_pdf_empty", "Visual review requires a non-empty PDF")
    text_pages = _split_pages(report_text, page_count)

    candidate_pages: list[int] | None = None
    manifest_path = output_dir / "visual.json"
    if only_visual_pages:
        try:
            candidate_pages = await run_bg_audit(detect_visual_candidate_pages, pdf_path, text_pages)
        except Exception:
            # Fail-safe: if local image detection encounters an unexpected PDF structure, inspect all pages
            candidate_pages = list(range(1, page_count + 1))
        if not candidate_pages:
            skipped_manifest: dict[str, Any] = {
                "status": "skipped",
                "skipped_reason": "no_visual_pages",
                "only_visual_pages": True,
                "candidate_pages": [],
                "image_format": normalized_format,
                "writer_lock_protocol": WRITER_LOCK_PROTOCOL,
                "page_count": page_count,
                "render_dpi": visual_dpi,
                "group_size": eff_group_size,
                "cache_context": visual_cache_context,
                "pages": [
                    {"page": page, "status": "skipped_no_image", "group": None}
                    for page in range(1, page_count + 1)
                ],
                "groups": [],
                "errors": [],
            }
            _save_json(manifest_path, skipped_manifest)
            await _emit(on_progress, 0, 0, "报告无待核查图片页，已自动跳过")
            return []

    cache_manifest, cache_manifest_sha256 = _load_complete_cache(
        visual_cache_dir,
        page_count,
        visual_dpi,
        expected_group_size=eff_group_size,
        only_visual_pages=only_visual_pages,
        candidate_pages=candidate_pages,
        image_format=normalized_format,
    )
    groups: list[dict[str, Any]] = []
    page_to_group: dict[int, int] = {}
    if only_visual_pages and candidate_pages is not None:
        for pos in range(0, len(candidate_pages), eff_group_size):
            page_numbers = candidate_pages[pos:pos + eff_group_size]
            g_num = len(groups) + 1
            for pno in page_numbers:
                page_to_group[pno] = g_num
            groups.append({
                "group": g_num,
                "pages": page_numbers,
                "context_pages": [],
                "status": "pending",
                "response_file": f"visual/{g_num:03d}-raw.md",
                "prompt_sha256": None,
                "input_prompt_sha256": None,
                "prompt_characters": None,
                "images": [],
                "attempts": [],
                "submitted": False,
                "reused": False,
                "cache_source": None,
                "error_type": None,
                "diagnostics": None,
                "cache_identity": None,
            })
    else:
        for start in range(1, page_count + 1, eff_group_size):
            page_numbers = list(range(start, min(start + eff_group_size, page_count + 1)))
            context_pages = [start - 1] if start > 1 else []
            g_num = len(groups) + 1
            for pno in page_numbers:
                page_to_group[pno] = g_num
            groups.append({
                "group": g_num,
                "pages": page_numbers,
                "context_pages": context_pages,
                "status": "pending",
                "response_file": f"visual/{g_num:03d}-raw.md",
                "prompt_sha256": None,
                "input_prompt_sha256": None,
                "prompt_characters": None,
                "images": [],
                "attempts": [],
                "submitted": False,
                "reused": False,
                "cache_source": None,
                "error_type": None,
                "diagnostics": None,
                "cache_identity": None,
            })
    manifest: dict[str, Any] = {
        "status": "running",
        "writer_lock_protocol": WRITER_LOCK_PROTOCOL,
        "page_count": page_count,
        "render_dpi": visual_dpi,
        "group_size": eff_group_size,
        "image_format": normalized_format,
        **({"only_visual_pages": True, "candidate_pages": candidate_pages} if only_visual_pages else {}),
        "cache_context": visual_cache_context,
        "pages": [
            (
                {"page": page, "status": "pending", "group": page_to_group[page]}
                if page in page_to_group
                else {"page": page, "status": "skipped_no_image", "group": None}
            )
            for page in range(1, page_count + 1)
        ],
        "groups": groups,
        "errors": [],
    }
    visual_max_concurrency = max(1, int(os.environ.get("AUDIT_VISUAL_MAX_CONCURRENCY", "8")))
    semaphore = asyncio.Semaphore(visual_max_concurrency)
    completed = 0
    _save_json(manifest_path, manifest)

    async def review_group(group: dict[str, Any]) -> dict[str, Any]:
        nonlocal completed
        page_numbers = list(group["pages"])
        context_pages = list(group["context_pages"])
        image_pages = context_pages + page_numbers
        async with semaphore:
            try:
                try:
                    images = await run_bg_audit(
                        lambda: _render_pages(pdf_path, image_pages, visual_dpi, image_format=normalized_format),
                    )
                except Exception as exc:
                    raise _VisualPreparationError(
                        "visual_page_render_failed", "Visual page rendering failed",
                    ) from exc
                page_text = "\n\n".join(text_pages[number] for number in image_pages)
                try:
                    prompt = await run_bg_audit(
                        _build_visual_prompt, page_text, page_numbers, context_pages,
                        page_count=page_count, rules_dir=rules_dir,
                    )
                except Exception as exc:
                    raise _VisualPreparationError(
                        "visual_prompt_build_failed", "Visual prompt construction failed",
                    ) from exc
                prompt_sha256 = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
                group["prompt_sha256"] = prompt_sha256
                group["input_prompt_sha256"] = prompt_sha256
                group["prompt_characters"] = len(prompt)
                group["images"] = [
                    {"page": image["page"], "identifier": image["identifier"],
                     "media_type": image["media_type"],
                     "sha256": hashlib.sha256(image["data"]).hexdigest(),
                     "bytes": len(image["data"])}
                    for image in images
                ]
                current_identity: str | None = None
                if visual_cache_identity is not None:
                    identity_value = visual_cache_identity()
                    if inspect.isawaitable(identity_value):
                        identity_value = await identity_value
                    if isinstance(identity_value, str) and identity_value:
                        current_identity = identity_value
                cached = _cached_response(
                    visual_cache_dir,
                    cache_manifest,
                    cache_manifest_sha256,
                    group_number=int(group["group"]),
                    pages=page_numbers,
                    context_pages=context_pages,
                    prompt_sha256=prompt_sha256,
                    image_records=group["images"],
                    cache_identity=current_identity,
                    cache_context=visual_cache_context,
                )
                if cached is not None:
                    cached_path, _cached_response_text, cache_source = cached
                    response_path = output_dir / str(group["response_file"])
                    response_path.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        shutil.copyfile(cached_path, response_path)
                        copied_bytes = response_path.read_bytes()
                        copied_sha256 = hashlib.sha256(copied_bytes).hexdigest()
                        if copied_sha256 != cache_source["response_sha256"]:
                            raise ValueError("Copied cached visual response hash changed")
                        copied_response = _validate_response(
                            copied_bytes.decode("utf-8"), page_numbers, context_pages,
                        )
                    except (OSError, UnicodeError, ValueError):
                        response_path.unlink(missing_ok=True)
                    else:
                        group.update(
                            status="complete",
                            prompt_sha256=prompt_sha256,
                            input_prompt_sha256=prompt_sha256,
                            prompt_characters=len(prompt),
                            reused=True,
                            cache_source=cache_source,
                            cache_identity=current_identity,
                            completed_response_file=response_path.relative_to(output_dir).as_posix(),
                            response_sha256=cache_source["response_sha256"],
                        )
                        for page_number in page_numbers:
                            manifest["pages"][page_number - 1]["status"] = "complete"
                        _save_json(manifest_path, manifest)
                        return {
                            "group": int(group["group"]),
                            "pages": page_numbers,
                            "context_pages": context_pages,
                            "markdown": copied_response,
                            "response_file": group["completed_response_file"],
                            "reused": True,
                            "submitted": False,
                            "cache_source": cache_source,
                        }
                image_payload = [
                    {key: image[key] for key in ("data", "media_type", "identifier", "page")}
                    for image in images
                ]
                response_path: Path | None = None
                last_format_error: ValueError | None = None
                previous_raw = ""
                for attempt_number in range(2):
                    response_name = (
                        f"visual/{group['group']:03d}-raw.md" if attempt_number == 0
                        else f"visual/{group['group']:03d}-retry-raw.md"
                    )
                    if attempt_number == 0:
                        attempt_prompt = prompt
                    else:
                        from audit_project_prompts import build_visual_retry_prompt
                        attempt_prompt = build_visual_retry_prompt(prompt, str(last_format_error), previous_raw)
                    attempt = {
                        "response_file": response_name,
                        "status": "running",
                        "prompt_sha256": hashlib.sha256(attempt_prompt.encode("utf-8")).hexdigest(),
                        "prompt_characters": len(attempt_prompt),
                    }
                    group["attempts"].append(attempt)
                    group["status"] = "running"
                    group["submitted"] = True
                    group["prompt_sha256"] = attempt["prompt_sha256"]
                    group["prompt_characters"] = attempt["prompt_characters"]
                    _save_json(manifest_path, manifest)
                    try:
                        raw = await submit_visual(attempt_prompt, image_payload)
                    except asyncio.CancelledError:
                        attempt["status"] = "cancelled"
                        attempt["diagnostics"] = {
                            "category": "cancelled", "type": "CancelledError", "causes": [],
                        }
                        raise
                    except Exception as exc:
                        diag = _safe_diagnostics(exc)
                        # If a multi-page group hits a 502/503/504 gateway payload error, automatically
                        # split into single-page sub-requests before failing the group.
                        can_split_gateway = (
                            attempt_number == 0
                            and len(page_numbers) > 1
                            and diag.get("status") in {502, 503, 504}
                            and diag.get("category") not in {"empty_text", "agent_validation", "validation_error"}
                        )
                        if can_split_gateway:
                            sub_sections: list[str] = []
                            by_page_img = {img["page"]: img for img in image_payload}
                            try:
                                for single_pno in page_numbers:
                                    single_prompt = await run_bg_audit(
                                        lambda p=single_pno: _build_visual_prompt(
                                            text_pages[p], [p], [], page_count=page_count, rules_dir=rules_dir,
                                        ),
                                    )
                                    single_raw = await submit_visual(single_prompt, [by_page_img[single_pno]])
                                    _validate_response(single_raw, [single_pno], [])
                                    sub_sections.append(single_raw.strip())
                                raw = "\n\n".join(sub_sections)
                                attempt["split_fallback_pages"] = list(page_numbers)
                            except asyncio.CancelledError:
                                attempt["status"] = "cancelled"
                                attempt["diagnostics"] = {
                                    "category": "cancelled", "type": "CancelledError", "causes": [],
                                }
                                raise
                            except Exception as split_exc:
                                attempt["status"] = "failed"
                                attempt["error_type"] = type(split_exc).__name__
                                attempt["diagnostics"] = _safe_diagnostics(split_exc)
                                raise
                        else:
                            attempt["status"] = "failed"
                            attempt["error_type"] = type(exc).__name__
                            attempt["diagnostics"] = diag
                            raise
                    actual_identity = getattr(raw, "cache_identity", None)
                    group["cache_identity"] = (
                        actual_identity if isinstance(actual_identity, str) and actual_identity else None
                    )
                    response_path = output_dir / response_name
                    response_path.parent.mkdir(parents=True, exist_ok=True)
                    if isinstance(raw, str):
                        response_path.write_text(raw, encoding="utf-8")
                        previous_raw = raw
                    else:
                        response_path.write_text("", encoding="utf-8")
                    try:
                        _validate_response(raw, page_numbers, context_pages)
                        attempt["status"] = "complete"
                        break
                    except ValueError as exc:
                        attempt["status"] = "invalid_format"
                        attempt["error_type"] = type(exc).__name__
                        attempt["diagnostics"] = _safe_diagnostics(exc)
                        last_format_error = exc
                        group["completed_response_file"] = response_name
                        _save_json(manifest_path, manifest)
                        if attempt_number:
                            raise
                if response_path is None:
                    raise ValueError("Visual model response is missing")
                completed_response = _validate_response(
                    response_path.read_text(encoding="utf-8"), page_numbers, context_pages,
                )
                group["status"] = "complete"
                group["reused"] = False
                group["completed_response_file"] = response_path.relative_to(output_dir).as_posix()
                group["response_sha256"] = hashlib.sha256(response_path.read_bytes()).hexdigest()
                for page_number in page_numbers:
                    manifest["pages"][page_number - 1]["status"] = "complete"
                _save_json(manifest_path, manifest)
                return {
                    "group": int(group["group"]),
                    "pages": page_numbers,
                    "context_pages": context_pages,
                    "markdown": completed_response,
                    "response_file": group["completed_response_file"],
                    "reused": False,
                    "submitted": True,
                }
            except asyncio.CancelledError:
                group["status"] = "cancelled"
                group["diagnostics"] = {"category": "cancelled", "type": "CancelledError", "causes": []}
                for page_number in page_numbers:
                    manifest["pages"][page_number - 1]["status"] = "cancelled"
                raise
            except Exception as exc:
                group["status"] = "failed"
                group["error_type"] = type(exc).__name__
                group["diagnostics"] = _safe_diagnostics(exc)
                manifest["errors"].append({
                    "group": group["group"], "pages": page_numbers, "status": "failed",
                    "diagnostics": group["diagnostics"],
                })
                for page_number in page_numbers:
                    manifest["pages"][page_number - 1]["status"] = "failed"
                raise
            finally:
                completed += 1
                _save_json(manifest_path, manifest)
                await _emit(on_progress, completed, len(groups),
                            f"视觉页组 {group['group']} 技术处理结束")

    try:
        await _emit(on_progress, 0, len(groups), "正在开始视觉页面核查")
        results = await asyncio.gather(*(review_group(group) for group in groups), return_exceptions=True)
        if any(isinstance(result, asyncio.CancelledError) for result in results):
            manifest["status"] = "cancelled"
            for group in groups:
                if group["status"] == "cancelled":
                    manifest["errors"].append({
                        "group": group["group"], "pages": group["pages"], "status": "cancelled",
                        "diagnostics": group["diagnostics"],
                    })
            _save_json(manifest_path, manifest)
            raise next(result for result in results if isinstance(result, asyncio.CancelledError))
        failures = [result for result in results if isinstance(result, BaseException)]
        if failures:
            manifest["status"] = "failed"
            manifest["diagnostics"] = {
                "category": "partial_failure" if any(group["status"] == "complete" for group in groups)
                else "visual_failure",
                "errors": manifest["errors"],
            }
            _save_json(manifest_path, manifest)
            first = failures[0]
            raise RuntimeError(
                f"visual review failed ({type(first).__name__}); no complete audit should be published"
            ) from first
        manifest["status"] = "complete"
        _save_json(manifest_path, manifest)
        await _emit(on_progress, len(groups), len(groups), "所有页面视觉核查已完成")
        return [result for result in results if isinstance(result, dict)]
    except asyncio.CancelledError:
        manifest["status"] = "cancelled"
        for group in groups:
            if group["status"] == "cancelled" and not any(
                error.get("group") == group["group"] for error in manifest["errors"]
            ):
                manifest["errors"].append({
                    "group": group["group"], "pages": group["pages"], "status": "cancelled",
                    "diagnostics": group["diagnostics"],
                })
        manifest["diagnostics"] = {"category": "cancelled", "errors": manifest["errors"]}
        _save_json(manifest_path, manifest)
        raise
    except Exception:
        if manifest["status"] == "running":
            manifest["status"] = "failed"
        _save_json(manifest_path, manifest)
        raise


def _recover_interrupted_visual_attempt(output_dir: Path) -> bool:
    """Finalize only a protocol-marked running manifest after its writer lock is acquired."""
    manifest_path = output_dir / "visual.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return False
    if (not isinstance(manifest, dict) or manifest.get("status") != "running"
            or manifest.get("writer_lock_protocol") != WRITER_LOCK_PROTOCOL):
        return False
    errors = manifest.get("errors")
    if not isinstance(errors, list):
        errors = []
        manifest["errors"] = errors
    groups = manifest.get("groups")
    pages = manifest.get("pages")
    if not isinstance(groups, list) or not isinstance(pages, list):
        return False
    for group in groups:
        if not isinstance(group, dict) or group.get("status") == "complete":
            continue
        group["status"] = "interrupted"
        group["diagnostics"] = {
            "category": "interrupted", "stage": "recovery", "code": "visual_attempt_interrupted",
        }
        for attempt in group.get("attempts", []):
            if isinstance(attempt, dict) and attempt.get("status") == "running":
                attempt.update(status="interrupted", diagnostics=group["diagnostics"])
        for page in group.get("pages", []):
            if isinstance(page, int) and 1 <= page <= len(pages) and isinstance(pages[page - 1], dict):
                pages[page - 1]["status"] = "interrupted"
        errors.append({"group": group.get("group"), "pages": group.get("pages", []),
                       "status": "interrupted", "diagnostics": group["diagnostics"]})
    manifest["status"] = "failed"
    manifest["diagnostics"] = {"category": "partial_failure", "stage": "recovery",
                               "code": "visual_attempt_interrupted"}
    _save_json(manifest_path, manifest)
    return True


async def inspect_report(
    pdf_path: Path,
    report_text: str,
    submit_visual: VisualSubmit,
    output_dir: Path,
    on_progress: Progress | None = None,
    *,
    rules_dir: Path | None = None,
    visual_cache_dir: Path | None = None,
    visual_cache_identity: VisualCacheIdentity | None = None,
    visual_cache_context: str | None = None,
    visual_dpi: int = RENDER_DPI,
    read_only_cache: bool = False,
    only_visual_pages: bool = False,
    group_size: int | None = None,
    image_format: str = "png",
) -> list[dict[str, Any]]:
    """Run an exclusive, recoverable visual attempt with preparation diagnostics."""
    output_dir = Path(output_dir)
    cache_dir = Path(visual_cache_dir) if visual_cache_dir is not None else None
    if cache_dir is not None and cache_dir.resolve() == output_dir.resolve():
        raise ValueError("Visual cache must refer to a separate prior attempt directory")
    output_dir.mkdir(parents=True, exist_ok=True)
    recovery_dir = cache_dir if not read_only_cache else None
    lock_dirs = sorted({output_dir.resolve(), *([recovery_dir.resolve()] if recovery_dir else [])}, key=str)
    with ExitStack() as stack:
        for directory in lock_dirs:
            directory.mkdir(parents=True, exist_ok=True)
            stack.enter_context(_visual_writer_lock(directory))
        _recover_interrupted_visual_attempt(output_dir)
        if recovery_dir is not None:
            _recover_interrupted_visual_attempt(recovery_dir)
        manifest_path = output_dir / "visual.json"
        initial = {"status": "running", "writer_lock_protocol": WRITER_LOCK_PROTOCOL}
        _save_json(manifest_path, initial)
        try:
            return await _inspect_report_impl(
                pdf_path, report_text, submit_visual, output_dir, on_progress,
                rules_dir=rules_dir,
                visual_cache_dir=cache_dir,
                visual_cache_identity=visual_cache_identity,
                visual_cache_context=visual_cache_context,
                visual_dpi=visual_dpi,
                only_visual_pages=only_visual_pages,
                group_size=group_size,
                image_format=image_format,
            )
        except Exception as exc:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                manifest = initial
            if isinstance(manifest, dict) and "groups" not in manifest:
                diagnostic = getattr(exc, "diagnostics", None)
                if not isinstance(diagnostic, Mapping) or diagnostic.get("stage") != "preparation":
                    diagnostic = {
                        "stage": "preparation", "category": "preparation_error",
                        "code": "visual_preparation_failed",
                    }
                else:
                    diagnostic = dict(diagnostic)
                diagnostic.setdefault("source", Path(str(pdf_path).replace("\\", "/")).name[:128])
                manifest.update(status="failed", diagnostics=diagnostic)
                _save_json(manifest_path, manifest)
            raise
