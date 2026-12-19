#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""L1 + L2 + L3 visual & image desensitization engine (pure onnxruntime + numpy + Pillow, zero cv2).

Layers:
  - L1: Strip all EXIF / XMP / IPTC / PNG text metadata from images.
  - L2: Local offline PP-OCRv4 Mobile ONNX text detection & recognition using already-installed
        `onnxruntime`, `numpy`, and `Pillow` (no OpenCV, no pyclipper, no GPU, zero network).
        Matches detected text boxes against the 8-category desensitization policy + custom terms
        while preserving whitelisted sample codes, dates, standard numbers, and lab readings.
  - L3: Reversible box manifest (`boxes`) supporting undo of individual OCR boxes and addition of
        user-drawn manual redaction boxes, rendered via true pixel erasure (solid black or mosaic).
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import threading
import uuid
from pathlib import Path
from typing import Any, Callable

from desensitize_core import (
    DesensitizationPolicy,
    classify_ocr_text_sensitivity,
    load_policy,
    scan_residual_risks,
    sha256_file,
)

SKILL_ROOT = Path(__file__).resolve().parents[1]
OCR_DET_FILENAME = "ch_PP-OCRv4_det_infer.onnx"
OCR_REC_FILENAME = "ch_PP-OCRv4_rec_infer.onnx"
OCR_DICT_FILENAME = "ppocr_keys_v1.txt"
OCR_CACHE_VERSION = "ppocrv4-pure-v1"

_OCR_ENGINE_LOCK = threading.Lock()
_OCR_ENGINE_SINGLETON: "LocalOnnxOcrEngine | None" = None


def resolve_ocr_model_dir(explicit_dir: str | Path | None = None) -> Path | None:
    """Locate offline PP-OCRv4 ONNX model files if present on disk."""
    candidates: list[Path] = []
    if explicit_dir:
        candidates.append(Path(explicit_dir))
    env_dir = os.environ.get("ATLASCLAW_OCR_MODEL_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend([
        SKILL_ROOT / "models",
        Path("/opt/atlasclaw/models/ocr"),
        Path(r"C:\Users\Administrator\Desktop\atlasclaw\atlasclaw\atlasclaw\models\ocr"),
    ])
    for cand in candidates:
        if (
            cand.is_dir()
            and (cand / OCR_DET_FILENAME).is_file()
            and (cand / OCR_REC_FILENAME).is_file()
            and (cand / OCR_DICT_FILENAME).is_file()
        ):
            return cand
    return None


def strip_image_metadata(input_path: Path, output_path: Path) -> dict[str, Any]:
    """L1: Re-encode image pixels cleanly without EXIF / ICC / XMP / PNG text metadata."""
    from PIL import Image, ImageOps

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(input_path) as img:
        img = ImageOps.exif_transpose(img)
        width, height = img.size
        had_info = bool(img.info)
        mode = "RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB"
        clean = img.convert(mode)
        ext = output_path.suffix.lower()
        if ext in (".jpg", ".jpeg"):
            clean.convert("RGB").save(output_path, format="JPEG", quality=92, optimize=True)
        elif ext == ".webp":
            clean.save(output_path, format="WEBP", quality=92)
        else:
            clean.save(output_path, format="PNG", optimize=True)
    return {"width": width, "height": height, "metadata_stripped": had_info}


def _connected_component_boxes(mask, min_pixels: int = 12) -> list[tuple[int, int, int, int]]:
    """Pure-Python/NumPy 4-connected component bounding boxes on a 2D boolean mask (zero cv2)."""
    import numpy as np

    h, w = mask.shape
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return []
    visited = np.zeros((h, w), dtype=np.bool_)
    boxes: list[tuple[int, int, int, int]] = []
    # Use a list-backed stack for speed in Python 3.11+
    mask_list = mask.tolist()
    vis_list = visited.tolist()
    for start_y, start_x in zip(ys.tolist(), xs.tolist()):
        if vis_list[start_y][start_x]:
            continue
        vis_list[start_y][start_x] = True
        stack = [(start_y, start_x)]
        min_x = max_x = start_x
        min_y = max_y = start_y
        count = 0
        while stack:
            cy, cx = stack.pop()
            count += 1
            if cx < min_x:
                min_x = cx
            elif cx > max_x:
                max_x = cx
            if cy < min_y:
                min_y = cy
            elif cy > max_y:
                max_y = cy
            if cy > 0 and mask_list[cy - 1][cx] and not vis_list[cy - 1][cx]:
                vis_list[cy - 1][cx] = True
                stack.append((cy - 1, cx))
            if cy + 1 < h and mask_list[cy + 1][cx] and not vis_list[cy + 1][cx]:
                vis_list[cy + 1][cx] = True
                stack.append((cy + 1, cx))
            if cx > 0 and mask_list[cy][cx - 1] and not vis_list[cy][cx - 1]:
                vis_list[cy][cx - 1] = True
                stack.append((cy, cx - 1))
            if cx + 1 < w and mask_list[cy][cx + 1] and not vis_list[cy][cx + 1]:
                vis_list[cy][cx + 1] = True
                stack.append((cy, cx + 1))
        if count >= min_pixels:
            boxes.append((min_x, min_y, max_x + 1, max_y + 1))
    return boxes


class LocalOnnxOcrEngine:
    """Offline PP-OCRv4 Mobile ONNX engine using strictly onnxruntime + numpy + Pillow."""

    def __init__(self, model_dir: Path) -> None:
        import onnxruntime as ort

        self.model_dir = Path(model_dir)
        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 2))
        sess_opts.log_severity_level = 3
        self._det = ort.InferenceSession(
            str(self.model_dir / OCR_DET_FILENAME),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        self._rec = ort.InferenceSession(
            str(self.model_dir / OCR_REC_FILENAME),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        self._det_input = self._det.get_inputs()[0].name
        self._rec_input = self._rec.get_inputs()[0].name
        keys = (self.model_dir / OCR_DICT_FILENAME).read_text(encoding="utf-8").splitlines()
        # Index 0 is CTC blank token; append space at the end matching PP-OCRv4 convention
        self._chars = ["<blank>", *keys, " "]

    def detect_and_recognize(
        self,
        image,
        *,
        target_regions: list[tuple[float, float, float, float]] | None = None,
    ) -> list[dict[str, Any]]:
        """Run detection + recognition on a PIL RGB Image; return normalized boxes + text."""
        import numpy as np
        from PIL import Image

        rgb = image.convert("RGB")
        orig_w, orig_h = rgb.size
        if orig_w < 8 or orig_h < 8:
            return []

        # 1. Detection preprocessing (limit long side to 960, align dims to multiple of 32)
        limit_side = 960.0
        ratio = 1.0
        if max(orig_w, orig_h) > limit_side:
            ratio = limit_side / float(max(orig_w, orig_h))
        resize_w = max(32, int(round((orig_w * ratio) / 32.0) * 32))
        resize_h = max(32, int(round((orig_h * ratio) / 32.0) * 32))
        det_img = rgb.resize((resize_w, resize_h), Image.Resampling.BILINEAR)

        arr = np.asarray(det_img, dtype=np.float32) / 255.0
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        arr = (arr - mean) / std
        inp = np.transpose(arr, (2, 0, 1))[None, :, :, :]

        det_out = self._det.run(None, {self._det_input: inp})[0]
        prob = det_out[0, 0]
        mask = prob > 0.30
        raw_boxes = _connected_component_boxes(mask, min_pixels=10)
        if not raw_boxes:
            return []

        scale_x = orig_w / float(resize_w)
        scale_y = orig_h / float(resize_h)

        results: list[dict[str, Any]] = []
        for x0, y0, x1, y1 in raw_boxes:
            box_prob = float(prob[y0:y1, x0:x1].mean())
            if box_prob < 0.45:
                continue
            # Unclip box gently (equivalent to DBNet unclip_ratio ~ 1.5 without pyclipper)
            bw = x1 - x0
            bh = y1 - y0
            pad_x = max(2.0, min(bw, bh) * 0.35)
            pad_y = max(2.0, min(bw, bh) * 0.30)
            ox0 = max(0, int(math.floor((x0 - pad_x) * scale_x)))
            oy0 = max(0, int(math.floor((y0 - pad_y) * scale_y)))
            ox1 = min(orig_w, int(math.ceil((x1 + pad_x) * scale_x)))
            oy1 = min(orig_h, int(math.ceil((y1 + pad_y) * scale_y)))
            if ox1 - ox0 < 6 or oy1 - oy0 < 6:
                continue
            if target_regions:
                nx0, ny0 = ox0 / float(orig_w), oy0 / float(orig_h)
                nx1, ny1 = ox1 / float(orig_w), oy1 / float(orig_h)
                if not any(
                    nx0 < rx1 and nx1 > rx0 and ny0 < ry1 and ny1 > ry0
                    for rx0, ry0, rx1, ry1 in target_regions
                ):
                    continue
            crop = rgb.crop((ox0, oy0, ox1, oy1))
            text, conf = self._recognize_crop(crop)
            if not text or conf < 0.45:
                continue
            results.append({
                "text": text,
                "confidence": round(conf, 4),
                "bbox": [
                    round(ox0 / orig_w, 5),
                    round(oy0 / orig_h, 5),
                    round(ox1 / orig_w, 5),
                    round(oy1 / orig_h, 5),
                ],
                "pixel_bbox": [ox0, oy0, ox1, oy1],
            })
        results.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
        return results

    def _recognize_crop(self, crop) -> tuple[str, float]:
        import numpy as np
        from PIL import Image

        rec_h = 48
        cw, ch = crop.size
        rec_w = max(16, min(640, int(math.ceil(rec_h * (cw / float(max(1, ch)))))))
        resized = crop.resize((rec_w, rec_h), Image.Resampling.BILINEAR)
        arr = (np.asarray(resized, dtype=np.float32) / 255.0 - 0.5) / 0.5
        inp = np.transpose(arr, (2, 0, 1))[None, :, :, :]
        logits = self._rec.run(None, {self._rec_input: inp})[0][0]  # (T, C)
        indices = logits.argmax(axis=1)
        probs = logits.max(axis=1)
        chars: list[str] = []
        confs: list[float] = []
        prev = -1
        n_chars = len(self._chars)
        for idx, score in zip(indices.tolist(), probs.tolist()):
            if idx != 0 and idx != prev and 0 < idx < n_chars:
                chars.append(self._chars[idx])
                confs.append(float(score))
            prev = idx
        text = "".join(chars).strip()
        mean_conf = (sum(confs) / len(confs)) if confs else 0.0
        return text, mean_conf


def get_ocr_engine(model_dir: str | Path | None = None) -> LocalOnnxOcrEngine | None:
    global _OCR_ENGINE_SINGLETON
    resolved = resolve_ocr_model_dir(model_dir)
    if resolved is None:
        return None
    with _OCR_ENGINE_LOCK:
        if _OCR_ENGINE_SINGLETON is None or _OCR_ENGINE_SINGLETON.model_dir != resolved:
            _OCR_ENGINE_SINGLETON = LocalOnnxOcrEngine(resolved)
        return _OCR_ENGINE_SINGLETON


def _make_box_id(source: str, index: int, bbox: list[float]) -> str:
    sig = f"{source}:{index}:{bbox[0]:.4f},{bbox[1]:.4f},{bbox[2]:.4f},{bbox[3]:.4f}"
    return f"{source[:3]}-{hashlib.sha256(sig.encode('utf-8')).hexdigest()[:10]}"


def _mask_preview_label(text: str) -> str:
    s = str(text or "").strip()
    if len(s) <= 2:
        return "***"
    return s[:1] + "***" + s[-1:]


def normalize_bbox(bbox: Any) -> list[float] | None:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        vals = [float(v) for v in bbox]
    except (TypeError, ValueError):
        return None
    x0, y0, x1, y1 = vals
    x0, x1 = sorted((max(0.0, min(1.0, x0)), max(0.0, min(1.0, x1))))
    y0, y1 = sorted((max(0.0, min(1.0, y0)), max(0.0, min(1.0, y1))))
    if x1 - x0 < 0.002 or y1 - y0 < 0.002:
        return None
    return [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)]


def apply_image_redactions(
    input_path: Path,
    output_path: Path,
    boxes: list[dict[str, Any]],
    *,
    style: str = "solid",
) -> dict[str, Any]:
    """Render true pixel-erased output image from original pixels + enabled redaction boxes."""
    from PIL import Image, ImageDraw, ImageOps

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(input_path) as raw:
        img = ImageOps.exif_transpose(raw)
        width, height = img.size
        work = img.convert("RGB")
        draw = ImageDraw.Draw(work)
        applied = 0
        for box in boxes:
            if not box.get("enabled", True):
                continue
            nb = normalize_bbox(box.get("bbox"))
            if nb is None:
                continue
            px0 = max(0, min(width - 1, int(math.floor(nb[0] * width))))
            py0 = max(0, min(height - 1, int(math.floor(nb[1] * height))))
            px1 = max(px0 + 1, min(width, int(math.ceil(nb[2] * width))))
            py1 = max(py0 + 1, min(height, int(math.ceil(nb[3] * height))))
            if style == "mosaic":
                region = work.crop((px0, py0, px1, py1))
                small_w = max(2, (px1 - px0) // 14)
                small_h = max(2, (py1 - py0) // 14)
                mosaic = region.resize((small_w, small_h), Image.Resampling.BILINEAR).resize(
                    (px1 - px0, py1 - py0), Image.Resampling.NEAREST
                )
                work.paste(mosaic, (px0, py0))
            else:
                draw.rectangle([px0, py0, px1, py1], fill=(15, 23, 42))
            applied += 1

        ext = output_path.suffix.lower()
        tmp_out = output_path.with_name(f".{output_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            if ext in (".jpg", ".jpeg"):
                work.save(tmp_out, format="JPEG", quality=92, optimize=True)
            elif ext == ".webp":
                work.save(tmp_out, format="WEBP", quality=92)
            else:
                work.save(tmp_out, format="PNG", optimize=True)
            _replace_with_retry(tmp_out, output_path)
        finally:
            tmp_out.unlink(missing_ok=True)

    return {
        "width": width,
        "height": height,
        "applied_boxes": applied,
        "desensitized_sha256": sha256_file(output_path),
    }


def _replace_with_retry(src: Path, dst: Path, *, retries: int = 12) -> None:
    import errno
    import time

    last_exc: OSError | None = None
    for attempt in range(max(1, retries)):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.02 * (attempt + 1))
        except OSError as exc:
            if getattr(exc, "winerror", None) in (5, 32) or exc.errno in (errno.EACCES, errno.EBUSY):
                last_exc = exc
                time.sleep(0.02 * (attempt + 1))
            else:
                raise
    if src.is_file():
        try:
            if dst.exists() and dst.stat().st_nlink > 1:
                dst.unlink()
            dst.write_bytes(src.read_bytes())
            src.unlink(missing_ok=True)
            return
        except OSError:
            pass
    if last_exc is not None:
        raise last_exc


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        _replace_with_retry(tmp, path)
    except OSError:
        pass
    finally:
        tmp.unlink(missing_ok=True)


def desensitize_image(
    input_path: Path,
    output_path: Path,
    *,
    policy: DesensitizationPolicy | None = None,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    enable_ocr: bool = True,
    ocr_model_dir: str | Path | None = None,
    ocr_cache_dir: Path | None = None,
    disabled_box_ids: set[str] | None = None,
    manual_boxes: list[dict[str, Any]] | None = None,
    style: str = "solid",
    ocr_runner: Callable[[Any], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Run full L1 + L2 (offline OCR) + L3 (manual/undoable boxes) desensitization on an image."""
    from PIL import Image, ImageOps

    pol = policy or load_policy("lab-audit-report", custom_terms=custom_terms)
    source_sha = sha256_file(input_path)
    disabled = set(disabled_box_ids or ())

    ocr_status = "disabled"
    raw_ocr_items: list[dict[str, Any]] = []
    if enable_ocr:
        cache_file = (ocr_cache_dir / f"{source_sha}-{OCR_CACHE_VERSION}.json") if ocr_cache_dir else None
        if cache_file and cache_file.is_file():
            try:
                raw_ocr_items = json.loads(cache_file.read_text(encoding="utf-8"))
                ocr_status = "cached"
            except (OSError, json.JSONDecodeError):
                raw_ocr_items = []
        if ocr_status != "cached":
            runner = ocr_runner
            if runner is None:
                engine = get_ocr_engine(ocr_model_dir)
                runner = engine.detect_and_recognize if engine is not None else None
            if runner is None:
                ocr_status = "models_unavailable"
            else:
                with Image.open(input_path) as raw:
                    rgb = ImageOps.exif_transpose(raw).convert("RGB")
                    raw_ocr_items = list(runner(rgb) or [])
                ocr_status = "ok"
                if cache_file:
                    _atomic_write_json(cache_file, raw_ocr_items)

    boxes: list[dict[str, Any]] = []
    remaining_texts: list[str] = []
    for idx, item in enumerate(raw_ocr_items):
        text = str(item.get("text") or "").strip()
        nb = normalize_bbox(item.get("bbox"))
        if not text or nb is None:
            continue
        is_sens, category, reason = classify_ocr_text_sensitivity(text, pol)
        if is_sens:
            box_id = _make_box_id("ocr", idx, nb)
            enabled = box_id not in disabled
            boxes.append({
                "box_id": box_id,
                "source": "ocr",
                "enabled": enabled,
                "bbox": nb,
                "category": category,
                "reason": reason,
                "confidence": item.get("confidence"),
                "matched_text_masked": _mask_preview_label(text),
            })
            if not enabled:
                remaining_texts.append(text)
        else:
            remaining_texts.append(text)

    for idx, mb in enumerate(manual_boxes or []):
        nb = normalize_bbox(mb.get("bbox") if isinstance(mb, dict) else mb)
        if nb is None:
            continue
        box_id = str(mb.get("box_id") or _make_box_id("man", idx, nb)) if isinstance(mb, dict) else _make_box_id("man", idx, nb)
        boxes.append({
            "box_id": box_id,
            "source": "manual",
            "enabled": True if not isinstance(mb, dict) else bool(mb.get("enabled", True)),
            "bbox": nb,
            "category": "manual_redaction",
            "reason": str(mb.get("reason") or "人工框选涂黑") if isinstance(mb, dict) else "人工框选涂黑",
        })

    render_info = apply_image_redactions(input_path, output_path, boxes, style=style)
    residual = scan_residual_risks("\n".join(remaining_texts), pol, location="图片OCR残余文本") if remaining_texts else []

    return {
        "file": str(input_path),
        "output": str(output_path),
        "type": "image",
        "source_sha256": source_sha,
        "desensitized_sha256": render_info["desensitized_sha256"],
        "width": render_info["width"],
        "height": render_info["height"],
        "metadata_cleared": True,
        "ocr_status": ocr_status,
        "ocr_detected_boxes": len(raw_ocr_items),
        "ocr_masked_boxes": sum(1 for b in boxes if b["source"] == "ocr" and b["enabled"]),
        "ocr_disabled_boxes": sum(1 for b in boxes if b["source"] == "ocr" and not b["enabled"]),
        "manual_boxes": sum(1 for b in boxes if b["source"] == "manual" and b["enabled"]),
        "applied_boxes": render_info["applied_boxes"],
        "boxes": boxes,
        "residual_warnings": residual,
    }


def detect_pdf_page_ocr_boxes(
    page,
    policy: DesensitizationPolicy,
    *,
    ocr_model_dir: str | Path | None = None,
    ocr_cache_dir: Path | None = None,
    disabled_box_ids: set[str] | None = None,
    ocr_runner: Callable[[Any], list[dict[str, Any]]] | None = None,
    dpi: int = 150,
    image_regions: list[tuple[float, float, float, float]] | None = None,
    raw_out: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Run L2 offline OCR on a scanned or image-bearing PDF page, returning normalized boxes."""
    from PIL import Image

    engine = None
    runner = ocr_runner
    if runner is None:
        engine = get_ocr_engine(ocr_model_dir)
        runner = engine.detect_and_recognize if engine is not None else None
    if runner is None:
        return [], "models_unavailable"

    pix = page.get_pixmap(dpi=dpi, alpha=False)
    png_bytes = pix.tobytes("png")
    region_tag = ""
    if image_regions and ocr_runner is None:
        region_sig = ";".join(f"{r[0]:.3f},{r[1]:.3f},{r[2]:.3f},{r[3]:.3f}" for r in image_regions)
        region_tag = "-" + hashlib.sha256(region_sig.encode("ascii")).hexdigest()[:10]
    page_sha = hashlib.sha256(png_bytes).hexdigest()
    raw_items: list[dict[str, Any]] | None = None
    cache_file = (ocr_cache_dir / f"pdfpage-{page_sha}{region_tag}-{OCR_CACHE_VERSION}.json") if ocr_cache_dir else None
    ocr_status = "ok"
    if cache_file and cache_file.is_file():
        try:
            raw_items = json.loads(cache_file.read_text(encoding="utf-8"))
            ocr_status = "cached"
        except (OSError, json.JSONDecodeError):
            raw_items = None
    if raw_items is None:
        with Image.open(io.BytesIO(png_bytes)) as pil_img:
            rgb_img = pil_img.convert("RGB")
            if engine is not None and ocr_runner is None and image_regions:
                raw_items = list(engine.detect_and_recognize(rgb_img, target_regions=image_regions) or [])
            else:
                raw_items = list(runner(rgb_img) or [])
        if cache_file:
            _atomic_write_json(cache_file, raw_items)

    if raw_out is not None and raw_items:
        raw_out.extend(raw_items)
    disabled = set(disabled_box_ids or ())
    boxes: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items):
        text = str(item.get("text") or "").strip()
        nb = normalize_bbox(item.get("bbox"))
        if not text or nb is None:
            continue
        is_sens, category, reason = classify_ocr_text_sensitivity(text, policy)
        if not is_sens:
            continue
        box_id = _make_box_id(f"p{page.number + 1}", idx, nb)
        boxes.append({
            "box_id": box_id,
            "page": page.number + 1,
            "source": "ocr",
            "enabled": box_id not in disabled,
            "bbox": nb,
            "category": category,
            "reason": reason,
            "confidence": item.get("confidence"),
            "matched_text_masked": _mask_preview_label(text),
        })
    return boxes, ocr_status
