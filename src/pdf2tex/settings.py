"""Persist desktop preferences in the per-user config directory."""
from __future__ import annotations

import json

from .platforms import current_platform

DEFAULTS = {"ocr": "auto", "dpi": 216, "output_parent": ""}
OCR_MODES = ("auto", "always", "never")
DPI_CHOICES = (150, 216, 300, 600)


def load() -> dict:
    path = current_platform().config_dir() / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(DEFAULTS)
    settings = dict(DEFAULTS)
    if data.get("ocr") in OCR_MODES:
        settings["ocr"] = data["ocr"]
    if data.get("dpi") in DPI_CHOICES:
        settings["dpi"] = data["dpi"]
    if isinstance(data.get("output_parent"), str):
        settings["output_parent"] = data["output_parent"]
    return settings


def save(settings: dict) -> None:
    path = current_platform().config_dir() / "settings.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
