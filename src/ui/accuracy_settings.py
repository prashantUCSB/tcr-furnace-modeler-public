"""
Model accuracy configuration widget.

Exposes a preset dropdown (Fast / Standard / High / Research) plus an
optional collapsible "Advanced…" section with individual spinboxes and
tooltips explaining the physics trade-off behind each parameter.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Dict

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QFormLayout, QGroupBox,
    QComboBox, QSpinBox, QToolButton, QFrame,
)
from PyQt6.QtCore import pyqtSignal, Qt


# ---------------------------------------------------------------------------
# Config dataclass
# ---------------------------------------------------------------------------

@dataclass
class AccuracyConfig:
    """Parameters that trade accuracy for speed."""
    diff_n_points: int = 300
    """Spatial grid points for concentration profiles and Rsh/xj integration."""

    massoud_n_steps: int = 200
    """ODE time-steps for Massoud thin-oxide correction AND diffusion PDE solver."""

    pw_grid: int = 30
    """N for the N×N grid in the Experiment Designer process-window contour."""

    rsh_steps: int = 15
    """Time points evaluated for the Rsh vs. drive-in time evolution curve."""


PRESETS: Dict[str, AccuracyConfig] = {
    "Fast":     AccuracyConfig(diff_n_points=150,  massoud_n_steps=80,   pw_grid=15,  rsh_steps=8),
    "Standard": AccuracyConfig(diff_n_points=500,  massoud_n_steps=350,  pw_grid=40,  rsh_steps=20),
    "High":     AccuracyConfig(diff_n_points=800,  massoud_n_steps=600,  pw_grid=60,  rsh_steps=30),
    "Research": AccuracyConfig(diff_n_points=1500, massoud_n_steps=1000, pw_grid=85,  rsh_steps=50),
    "Ultra":    AccuracyConfig(diff_n_points=2000, massoud_n_steps=1500, pw_grid=100, rsh_steps=60),
}

# Used internally by the Quick Calc tabs (Oxidation / Diffusion) — higher than
# "Fast" so the live slider preview is meaningfully more accurate, while still
# staying well under "Standard" so dragging a slider doesn't feel sluggish.
# Multi-core parallelism (Rsh sweep, process-window grid) keeps Standard+ fast
# enough that Quick Calc no longer needs to settle for the coarsest tier.
QUICK_CALC_ACCURACY = AccuracyConfig(
    diff_n_points=250, massoud_n_steps=150, pw_grid=20, rsh_steps=12,
)

_TOOLTIPS = {
    "diff_n_points": (
        "Spatial grid resolution for concentration profiles, R_sh, and x_j.\n\n"
        "Higher → smoother profile, more accurate junction depth (x_j) and\n"
        "sheet resistance (R_sh), but proportionally slower.\n\n"
        "500 (Standard) is adequate for most ECE 124 processes.\n"
        "Use 800+ (High) when x_j < 0.2 μm or comparing to SIMS data.\n"
        "Use 1500 (Research) for publication-quality figures or very shallow junctions.\n"
        "Use 2000 (Ultra) only for final report figures — the Rsh sweep runs\n"
        "across CPU cores via a process pool, but a single Ultra profile is still slow."
    ),
    "massoud_n_steps": (
        "Dual-purpose step count used by two solvers:\n\n"
        "① Massoud (1985) thin-oxide ODE correction — adds exponential fast-growth terms\n"
        "   to Deal-Grove for the first ~200 Å. Only active when 'Massoud' model is selected.\n"
        "   Below 100: fast-growth spike under-resolved → thickness over-predicted.\n"
        "   Above 400: improvement is < 0.1 Å — diminishing returns.\n\n"
        "② Diffusion PDE time-stepper — backward-Euler tridiagonal solver used for\n"
        "   concentration-dependent pre-dep and drive-in profiles.\n"
        "   Below 80: visible staircase artifacts in the profile tail.\n"
        "   350 (Standard): smooth and accurate for most processes.\n"
        "   1000 (Research) / 1500 (Ultra): < 0.05 % error on very steep gradients."
    ),
    "pw_grid": (
        "Grid density N for the N×N Process Window contour in the Experiment Designer.\n\n"
        "Cost scales as N²: 40→1600 calls, 60→3600 calls, 100→10000 calls.\n"
        "Each call to oxide_thickness() is ~0.5–1 ms (Deal-Grove); the grid is computed\n"
        "in parallel across all CPU cores, so wall-clock time scales roughly as N²/cores.\n\n"
        "15 (Fast): quick first look at the shape of the window.\n"
        "40 (Standard): smooth enough for most exploration.\n"
        "60–100: fine contours suitable for report figures."
    ),
    "rsh_steps": (
        "Number of time points computed for the R_sh vs. drive-in time curve.\n\n"
        "Each point calls diffuse() with the full spatial grid. At High accuracy and\n"
        "above (diffusion grid ≥ 800 pts), points are evaluated across all CPU cores\n"
        "with a process pool (~4x speedup at Ultra); below that the per-call cost is\n"
        "too small to be worth the ~0.5s pool start-up, so it runs as a simple loop.\n\n"
        "8 (Fast): just the highlights — fast but misses early-phase curvature.\n"
        "20 (Standard): smooth enough to see the log-like R_sh decline.\n"
        "30–60: reveals subtle features in the first few minutes of drive-in."
    ),
}


# ---------------------------------------------------------------------------
# Widget
# ---------------------------------------------------------------------------

class AccuracyWidget(QWidget):
    """
    Drop-in accuracy control for any panel's left-side scroll area.
    Emits config_changed(AccuracyConfig) whenever the user changes a setting.
    """
    config_changed = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._config = AccuracyConfig()
        self._build_ui()

    def get_config(self) -> AccuracyConfig:
        return self._config

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        box = QGroupBox("Model Accuracy")
        vl = QVBoxLayout(box)
        vl.setSpacing(4)

        # Preset selector
        pf = QFormLayout()
        self.preset_combo = QComboBox()
        for name in PRESETS:
            self.preset_combo.addItem(name)
        self.preset_combo.setCurrentText("Standard")
        self.preset_combo.setToolTip(
            "Fast: coarser grid (~3× faster) — good for quick iteration\n"
            "Standard: default for class use\n"
            "High: finer grid, better for thin oxides and shallow junctions\n"
            "Research: high accuracy for figures and SIMS comparison\n"
            "Ultra: maximum accuracy — final report figures only.\n"
            "Rsh sweeps and Designer grids use all CPU cores, so High/Research/\n"
            "Ultra are far more practical than they used to be."
        )
        pf.addRow("Preset:", self.preset_combo)
        vl.addLayout(pf)

        # Advanced toggle
        self._adv_btn = QToolButton()
        self._adv_btn.setText("▸ Advanced…")
        self._adv_btn.setCheckable(True)
        self._adv_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._adv_btn.setStyleSheet("border: none; color: #888; font-size: 10px;")
        vl.addWidget(self._adv_btn)

        # Advanced section (collapsed by default)
        self._adv_frame = QFrame()
        self._adv_frame.setVisible(False)
        adv_form = QFormLayout(self._adv_frame)
        adv_form.setSpacing(3)

        self._spins: dict[str, QSpinBox] = {}
        _specs = [
            ("diff_n_points",   "Diffusion grid pts:",    50,  2000, 50),
            ("massoud_n_steps", "PDE / thin-ox steps:",    20,  2000, 20),
            ("pw_grid",         "Process window N×N:",    8,   100,  1),
            ("rsh_steps",       "R_sh time points:",      5,   100,  1),
        ]
        for key, label, lo, hi, step in _specs:
            spin = QSpinBox()
            spin.setRange(lo, hi)
            spin.setSingleStep(step)
            spin.setValue(getattr(self._config, key))
            spin.setToolTip(_TOOLTIPS[key])
            adv_form.addRow(label, spin)
            self._spins[key] = spin

        vl.addWidget(self._adv_frame)
        root.addWidget(box)

        # Signals
        self.preset_combo.currentTextChanged.connect(self._on_preset_changed)
        self._adv_btn.toggled.connect(self._on_adv_toggled)
        for key, spin in self._spins.items():
            spin.valueChanged.connect(lambda _, k=key: self._on_spin_changed())

        self._on_preset_changed("Standard")

    # ------------------------------------------------------------------

    def _on_preset_changed(self, name: str):
        cfg = PRESETS.get(name)
        if cfg is None:
            return
        for key, spin in self._spins.items():
            spin.blockSignals(True)
            spin.setValue(getattr(cfg, key))
            spin.blockSignals(False)
        self._config = AccuracyConfig(**{k: s.value() for k, s in self._spins.items()})
        self.config_changed.emit(self._config)

    def _on_adv_toggled(self, checked: bool):
        self._adv_frame.setVisible(checked)
        self._adv_btn.setText("▾ Advanced…" if checked else "▸ Advanced…")

    def _on_spin_changed(self):
        self._config = AccuracyConfig(**{k: s.value() for k, s in self._spins.items()})
        self.config_changed.emit(self._config)
