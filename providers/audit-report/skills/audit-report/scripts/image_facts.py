#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Extract deterministic image facts for photo-related rules.

Report image dimensions, displayed placements, SHA-256, and recurring image
and aspect ratio candidates as evidence for the active rules.
"""

from __future__ import annotations

import hashlib
import json
import statistics
import sys
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pymupdf

ImageScan = dict[int, list[dict[str, Any]]]
_PYMUPDF_LOCK: threading.RLock = sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", threading.RLock())


@contextmanager
def open_image_scan(pdf_path: Path):
    """Serialize document lifetime operations; callers lock each page separately."""
    with _PYMUPDF_LOCK:
        document = pymupdf.open(pdf_path)
    try:
        with _PYMUPDF_LOCK:
            count = document.page_count
        yield document, count
    finally:
        with _PYMUPDF_LOCK:
            document.close()


def _image_digest(image: bytes, mask: bytes | None) -> str:
    digest = hashlib.sha256(image)
    if mask:
        digest.update(mask)
    return digest.hexdigest()


def displayed_images(page: pymupdf.Page, digests: dict[int, str | None]) -> list[dict[str, Any]]:
    """Read only painted image blocks, including their actual masks, in display coordinates."""
    with _PYMUPDF_LOCK:
        # Match get_image_info for images crossing the page boundary.
        blocks = page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_IMAGES, clip=pymupdf.INFINITE_RECT())["blocks"]
        images = [block for block in blocks if block["type"] == 1]
        if not images:
            return []
        rotation = page.rotation_matrix
        for info in images:
            info["bbox"] = pymupdf.Rect(info["bbox"]) * rotation
        pdf = page.parent
        resources = page.get_images()

    refs = defaultdict(dict)
    for xref, smask, width, height, *_ in resources:
        refs[width, height][xref] = smask
    for info in images:
        candidates = refs[info["width"], info["height"]]
        # Older PyMuPDF versions omit the mask field. Never group ambiguous stamps by base color.
        if "mask" not in info and any(candidates.values()):
            if len(candidates) != 1:
                info.update(xref=0, sha256=None, masked=True)
                continue
            with _PYMUPDF_LOCK:
                mask = pdf.extract_image(next(iter(candidates.values())))["image"]
        else:
            mask = info.pop("mask", None)
        digest = _image_digest(info["image"], mask)
        info.update(sha256=digest, masked=bool(mask), xref=0)
        # Even one same-sized resource can be unrelated to an inline image.
        # Release the lock between resources and hash compressed bytes outside it.
        for xref, smask in candidates.items():
            if bool(smask) != bool(mask):
                continue
            if xref not in digests:
                try:
                    with _PYMUPDF_LOCK:
                        raw = pdf.extract_image(xref)["image"]
                        alpha = pdf.extract_image(smask)["image"] if smask else None
                    digests[xref] = _image_digest(raw, alpha)
                except (RuntimeError, ValueError, TypeError):
                    digests[xref] = None
            if digests[xref] == digest:
                info["xref"] = xref
                break
    return images


def scan_pdf(pdf_path: str | Path, image_scan: ImageScan | None = None) -> dict[str, Any]:
    """Return image facts, reusing the completed visual scan of this audit when available."""
    pdf_path = Path(pdf_path)
    images: list[dict[str, Any]] = []
    displayed_boxes: dict[int, list[list[float]]] = {}
    by_hash: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if not image_scan:
        image_scan = {}
        digests = {}
        with open_image_scan(pdf_path) as (document, page_count):
            for page_index in range(page_count):
                if page_index:
                    time.sleep(0)
                with _PYMUPDF_LOCK:
                    page = document[page_index]
                infos = displayed_images(page, digests)
                for info in infos:
                    info.pop("image")
                image_scan[page_index + 1] = infos
    for pno, infos in image_scan.items():
        if infos:
            displayed_boxes[pno] = [
                [round(value, 2) for value in (box.x0, box.y0, box.width, box.height)]
                for box in (info["bbox"] for info in infos)
            ]
        for info in infos:
            if not (digest := info["sha256"]):
                continue
            width, height = info["width"], info["height"]
            record = {
                "page": pno,
                "xref": info["xref"],
                "width": width,
                "height": height,
                "ratio": round(width / height, 3) if height else None,
                "sha256": digest,
            }
            images.append(record)
            by_hash[digest].append(record)

    duplicate_groups = [
        {"sha256": digest, "pages": [item["page"] for item in items], "count": len(items)}
        for digest, items in by_hash.items()
        if len(items) > 1
    ]
    ratios = [item["ratio"] for item in images if item["ratio"]]
    ratio_outliers = []
    if len(ratios) >= 4:
        median = statistics.median(ratios)
        ratio_outliers = [
            item for item in images
            if item["ratio"] and abs(item["ratio"] - median) > 0.15
        ]

    return {
        "pdf": str(pdf_path.resolve()),
        "page_count": len(image_scan),
        "image_count": len(images),
        "images": images,
        "displayed_boxes": displayed_boxes,
        "exact_duplicates": duplicate_groups,
        "ratio_median": round(statistics.median(ratios), 3) if ratios else None,
        "ratio_outliers": ratio_outliers,
    }


def to_markdown(facts: dict[str, Any]) -> str:
    """Render the facts as a compact material for the audit prompts."""
    lines = [
        "# 图片事实（本地确定性提取）",
        "",
        f"- 源 PDF：`{Path(facts['pdf']).name}`",
        f"- 总页数：{facts['page_count']}；图片对象数：{facts['image_count']}",
        f"- 照片比例中位数：{facts.get('ratio_median') or 'N/A'}",
        "",
        "> 以下只是本地图片尺寸/哈希候选事实，不是审核规则的最终判定。包括频繁重复的页眉/logo 图，模型仍需结合页面内容判断是否为检测照片或复用照片。",
        "",
        "## 精确重复图片候选（包括页眉/logo；仍需结合页面内容判断）",
    ]
    if facts["exact_duplicates"]:
        for group in facts["exact_duplicates"]:
            pages = "、".join(f"第 {page} 页" for page in group["pages"])
            lines.append(f"- `{group['sha256'][:16]}`：{pages}（{group['count']} 次）")
    else:
        lines.append("- 无")
    lines += ["", "## 比例异常候选（仅候选，需确认是否为检测照片）"]
    if facts["ratio_outliers"]:
        for item in facts["ratio_outliers"]:
            lines.append(
                f"- 第 {item['page']} 页：{item['width']}×{item['height']}，比例 {item['ratio']}"
            )
    else:
        lines.append("- 无")
    if displayed_boxes := facts.get("displayed_boxes"):
        lines += ["", "## 页面图片摆放框（左上角与显示宽高，单位 pt）"]
        for page, boxes in displayed_boxes.items():
            values = "；".join(f"({x:g}, {y:g}) {width:g}×{height:g}" for x, y, width, height in boxes)
            lines.append(f"- 第 {page} 页：{values}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    import argparse
    import sys

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Extract deterministic image facts from a PDF")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    facts = scan_pdf(args.pdf)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(facts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text = to_markdown(facts)
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(text, encoding="utf-8")
    if not args.json and not args.markdown:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
