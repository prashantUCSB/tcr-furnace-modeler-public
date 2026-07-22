"""
Centralized export for calculation results.

Writes a self-contained, timestamped folder per export containing:
  - summary.csv   — flat key/value table of headline numbers
  - data.json     — full structured dump (incl. raw NumPy arrays as lists)
  - recipe.json   — exact process parameters used
  - *.png         — every figure passed in, at 200 dpi

Used by:
  - File → Export Results… (manual export of the active panel's last result)
  - Per-panel "Auto-save" checkbox (writes automatically after every Calculate)
  - Quick Calc tabs' lightweight "Save" button

Each panel that wants to participate implements:
    def export_data(self) -> dict | None:
        return {"summary": {...}, "data": {...}, "recipe": {...},
                "figures": {"name": matplotlib.figure.Figure, ...}}
    returning None when there is nothing calculated yet.
"""
from __future__ import annotations

import csv
import datetime
import json
import re
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np

# Project root / exports — src/ui/export_manager.py -> src/ui -> src -> <root>
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EXPORTS_ROOT = PROJECT_ROOT / "exports"


def _json_default(obj: Any):
    """json.dump 'default' hook: make NumPy arrays/scalars and Enums serializable."""
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    if isinstance(obj, np.bool_):
        return bool(obj)
    if hasattr(obj, "value") and not isinstance(obj, (str, int, float)):
        return obj.value  # Enum members
    if isinstance(obj, (datetime.date, datetime.datetime)):
        return obj.isoformat()
    return str(obj)


def _safe_slug(text: str) -> str:
    """Filesystem-safe slug: alnum, dash, underscore only."""
    slug = re.sub(r"[^A-Za-z0-9_\-]+", "_", text.strip())
    return slug.strip("_") or "export"


def make_export_folder(process_type: str, root: Optional[Path] = None) -> Path:
    """Create <root>/<timestamp>_<process_type>/ and return its Path."""
    root = root or EXPORTS_ROOT
    ts = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    folder = root / f"{ts}_{_safe_slug(process_type)}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def write_summary_csv(folder: Path, summary: Dict[str, Any],
                       filename: str = "summary.csv") -> Path:
    """Flat key/value table — opens cleanly in Excel/Sheets."""
    path = folder / filename
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Parameter", "Value"])
        for k, v in summary.items():
            writer.writerow([k, v])
    return path


def write_data_json(folder: Path, data: Dict[str, Any],
                     filename: str = "data.json") -> Path:
    """Full structured dump, including raw profile/curve arrays."""
    path = folder / filename
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=_json_default)
    return path


def write_recipe_json(folder: Path, recipe: Dict[str, Any],
                       filename: str = "recipe.json") -> Path:
    """The exact process parameters used — makes the export self-documenting."""
    path = folder / filename
    with open(path, "w", encoding="utf-8") as f:
        json.dump(recipe, f, indent=2, default=_json_default)
    return path


def save_figure_png(folder: Path, figure, filename: str) -> Path:
    """Save a matplotlib Figure as a 200 dpi PNG (matches savefig.dpi rcParam)."""
    if not filename.lower().endswith(".png"):
        filename += ".png"
    path = folder / _safe_slug(filename[:-4])
    path = path.with_suffix(".png")
    figure.savefig(path, dpi=200, facecolor=figure.get_facecolor())
    return path


def export_all(
    process_type: str,
    summary: Optional[Dict[str, Any]] = None,
    data: Optional[Dict[str, Any]] = None,
    recipe: Optional[Dict[str, Any]] = None,
    figures: Optional[Dict[str, Any]] = None,   # name -> matplotlib Figure
    root: Optional[Path] = None,
) -> Path:
    """
    Write everything for one calculation into a single timestamped folder.

    Any of summary/data/recipe/figures may be omitted (None or empty) — only
    the parts that are present get written. Returns the folder Path.
    """
    folder = make_export_folder(process_type, root)
    if summary:
        write_summary_csv(folder, summary)
    if data:
        write_data_json(folder, data)
    if recipe:
        write_recipe_json(folder, recipe)
    if figures:
        for name, fig in figures.items():
            if fig is not None:
                save_figure_png(folder, fig, name)
    return folder
