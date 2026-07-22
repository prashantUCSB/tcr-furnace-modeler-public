"""
Recipe management — save, load, list, and version process recipes as JSON.
"""
from __future__ import annotations

import json
import os
import datetime
from pathlib import Path
from typing import Optional

from src.config import RECIPES_DIR


def _json_default(obj):
    """Make enums and numpy scalars JSON-serializable."""
    import numpy as np
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    if hasattr(obj, "value") and not isinstance(obj, (str, int, float, bool)):
        return obj.value  # any Enum subclass
    return str(obj)


def _ensure_dir():
    os.makedirs(RECIPES_DIR, exist_ok=True)


def save_recipe(name: str, recipe_data: dict, category: str = "oxidation") -> str:
    """
    Save a process recipe to JSON.

    Parameters
    ----------
    name        : recipe name (used as filename base)
    recipe_data : dict of all process parameters
    category    : "oxidation" | "diffusion" | "combined"

    Returns the file path.
    """
    _ensure_dir()
    safe_name = "".join(c if c.isalnum() or c in "-_. " else "_" for c in name)
    safe_name = safe_name.strip().replace(" ", "_")
    filename = f"{safe_name}.json"
    path = os.path.join(RECIPES_DIR, filename)

    payload = {
        "name": name,
        "category": category,
        "version": "1.0",
        "created": datetime.datetime.now().isoformat(),
        "modified": datetime.datetime.now().isoformat(),
        "parameters": recipe_data,
    }

    # If file exists, load and bump version
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                old = json.load(f)
            payload["created"] = old.get("created", payload["created"])
            old_ver = old.get("version", "1.0")
            parts = old_ver.split(".")
            payload["version"] = f"{parts[0]}.{int(parts[-1]) + 1}"
        except Exception:
            pass

    with open(path, "w") as f:
        json.dump(payload, f, indent=2, default=_json_default)
    return path


def load_recipe(name_or_path: str) -> dict:
    """
    Load a recipe by name (without .json) or full path.
    Returns the parameters dict plus metadata.
    """
    _ensure_dir()
    if os.path.isabs(name_or_path) and os.path.exists(name_or_path):
        path = name_or_path
    else:
        safe = name_or_path.replace(" ", "_")
        if not safe.endswith(".json"):
            safe += ".json"
        path = os.path.join(RECIPES_DIR, safe)

    if not os.path.exists(path):
        raise FileNotFoundError(f"Recipe not found: {path}")

    with open(path, "r") as f:
        return json.load(f)


def list_recipes(category: Optional[str] = None) -> list[dict]:
    """
    List all saved recipes. Optionally filter by category.
    Returns list of {name, category, version, modified, path} dicts.
    """
    _ensure_dir()
    results = []
    for fname in sorted(Path(RECIPES_DIR).glob("*.json")):
        try:
            with open(fname, "r") as f:
                data = json.load(f)
            if category and data.get("category") != category:
                continue
            results.append({
                "name": data.get("name", fname.stem),
                "category": data.get("category", "unknown"),
                "version": data.get("version", "1.0"),
                "modified": data.get("modified", ""),
                "path": str(fname),
            })
        except Exception:
            pass
    return results


def delete_recipe(name: str) -> bool:
    """Delete a recipe file. Returns True if deleted."""
    _ensure_dir()
    safe = name.replace(" ", "_")
    if not safe.endswith(".json"):
        safe += ".json"
    path = os.path.join(RECIPES_DIR, safe)
    if os.path.exists(path):
        os.remove(path)
        return True
    return False


def export_recipe_text(recipe: dict) -> str:
    """Format a recipe as human-readable text for printing/clipboard."""
    lines = [
        f"Recipe: {recipe.get('name', 'Unnamed')}",
        f"Category: {recipe.get('category', '?')}",
        f"Version: {recipe.get('version', '?')}",
        f"Modified: {recipe.get('modified', '?')}",
        "─" * 40,
        "Parameters:",
    ]
    for k, v in recipe.get("parameters", {}).items():
        lines.append(f"  {k}: {v}")
    return "\n".join(lines)
