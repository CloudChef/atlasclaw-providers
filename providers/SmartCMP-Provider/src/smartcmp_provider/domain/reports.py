"""Pure presentation and spreadsheet-safety helpers for general reports."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any


XML_ILLEGAL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def is_reserved_basename(value: str) -> bool:
    """Return whether a basename names a Windows device, consistently on Python 3.11 and 3.14."""
    stem = value.split(".", 1)[0].rstrip(" ")
    return re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3]", stem, re.IGNORECASE) is not None


def sanitize_spreadsheet_cell(value: Any, *, max_length: int = 4000) -> Any:
    """Prepare a scalar for safe spreadsheet display.

    Args:
        value: Scalar or JSON-compatible collection to display.
        max_length: Maximum string length, including the protective prefix.

    Returns:
        Original numeric scalar or a truncated, formula-neutralized string.

    Raises:
        ValueError: If max_length is not positive.
    """
    if max_length < 1:
        raise ValueError("max_length must be positive.")
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    elif value is not None and not isinstance(value, (str, int, float, bool, Decimal)):
        value = str(value)
    if isinstance(value, str):
        value = XML_ILLEGAL_CHARACTERS.sub("", value)
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
            value = "'" + value
        value = value[:max_length]
    return value


def _display(value: Any) -> str:
    if value is None:
        return "Unknown"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        return "; ".join(f"{_label(str(key))}: {_display(child)}" for key, child in value.items())
    if isinstance(value, (list, tuple)):
        return "; ".join(_display(child) for child in value) or "None"
    return str(value)


def _label(value: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value).replace("_", " ").capitalize()


def _markdown_cell(value: Any) -> str:
    return _display(value).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", "<br>").replace("<", "&lt;").replace(">", "&gt;")

