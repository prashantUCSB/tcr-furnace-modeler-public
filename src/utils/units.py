"""Unit conversion utilities and display formatting."""
from __future__ import annotations
import numpy as np

# -------------------------------------------------------------------
# Conversion factors
# -------------------------------------------------------------------
A_TO_NM = 0.1
NM_TO_A = 10.0
A_TO_UM = 1e-4
UM_TO_A = 1e4
UM_TO_CM = 1e-4
CM_TO_UM = 1e4
NM_TO_UM = 1e-3
UM_TO_NM = 1e3

MIN_TO_HR = 1.0 / 60.0
HR_TO_MIN = 60.0
SEC_TO_MIN = 1.0 / 60.0
MIN_TO_SEC = 60.0


def angstrom_to(value: float, unit: str) -> float:
    """Convert Å to the requested unit."""
    conv = {"Å": 1.0, "nm": A_TO_NM, "μm": A_TO_UM, "mm": A_TO_UM * 1e-3, "cm": A_TO_UM * 1e-4}
    return value * conv.get(unit, 1.0)


def um_to(value: float, unit: str) -> float:
    """Convert μm to the requested unit."""
    conv = {"μm": 1.0, "nm": UM_TO_NM, "Å": UM_TO_A, "mm": 1e-3, "cm": UM_TO_CM, "m": 1e-6}
    return value * conv.get(unit, 1.0)


def conc_to_cm3(value: float, unit: str) -> float:
    """Convert concentration to cm⁻³."""
    conv = {"cm⁻³": 1.0, "m⁻³": 1e-6, "atoms/cm³": 1.0}
    return value * conv.get(unit, 1.0)


# -------------------------------------------------------------------
# Smart formatting
# -------------------------------------------------------------------

def format_thickness(value_A: float, unit: str = "Å") -> str:
    """Format oxide/film thickness with appropriate precision."""
    if unit == "Å":
        return f"{value_A:.1f} Å"
    elif unit == "nm":
        return f"{value_A * A_TO_NM:.2f} nm"
    elif unit == "μm":
        return f"{value_A * A_TO_UM:.4f} μm"
    return f"{value_A:.1f} Å"


def format_depth(value_um: float, unit: str = "μm") -> str:
    """Format diffusion depth."""
    if unit == "μm":
        return f"{value_um:.3f} μm"
    elif unit == "nm":
        return f"{value_um * UM_TO_NM:.1f} nm"
    elif unit == "Å":
        return f"{value_um * UM_TO_A:.0f} Å"
    return f"{value_um:.3f} μm"


def format_resistance(value: float) -> str:
    """Format sheet resistance with appropriate precision."""
    if value >= 1e6:
        return f"{value/1e6:.2f} MΩ/sq"
    elif value >= 1e3:
        return f"{value/1e3:.2f} kΩ/sq"
    return f"{value:.2f} Ω/sq"


def format_concentration(value_cm3: float) -> str:
    """Format dopant concentration in scientific notation."""
    if value_cm3 <= 0:
        return "0 cm⁻³"
    exp = int(np.floor(np.log10(value_cm3)))
    mantissa = value_cm3 / 10**exp
    return f"{mantissa:.2f}×10^{exp} cm⁻³"


def format_time(value_min: float) -> str:
    """Format process time."""
    if value_min >= 60:
        h = int(value_min // 60)
        m = value_min % 60
        return f"{h}h {m:.0f}min"
    return f"{value_min:.1f} min"


def safe_unit_label(quantity: str) -> str:
    """Return standard unit label for a given quantity name."""
    labels = {
        "oxide_thickness": "Å",
        "junction_depth": "μm",
        "lateral_diffusion": "μm",
        "sheet_resistance": "Ω/sq",
        "concentration": "cm⁻³",
        "temperature": "°C",
        "time": "min",
        "flow_rate": "slm",
        "resistivity": "Ω·cm",
    }
    return labels.get(quantity, "")
