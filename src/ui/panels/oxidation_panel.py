"""
Oxidation Process Panel — multi-step, mixed atmosphere, sample geometry.

Supports:
- Multiple sequential oxidation steps (Dry / Wet / Mixed)
- Mixed-atmosphere Deal-Grove via mole-fraction interpolation
- Cumulative thickness-vs-time plot with per-step coloring
- Boat uniformity with TC-calibration uncertainty band
- Sample geometry: 4" wafer (vertical) or piece (flat on tray)
"""
from __future__ import annotations

import numpy as np
import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QGroupBox, QLabel, QComboBox, QDoubleSpinBox, QSpinBox,
    QPushButton, QCheckBox, QSplitter, QScrollArea, QTabWidget, QSlider,
)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer
from PyQt6.QtGui import QFont

from src.ui.plot_utils import attach_mouse_tracker

from src.engines.oxidation.deal_grove import (
    OxidationType, CrystalOrientation, OxidationModel,
    oxide_thickness, OxidationResult,
    auto_select_model,
)
from src.engines.simulation.time_stepper import simulate_oxidation_cycle, ThermalSchedule
from src.engines.furnace.temperature_profile import (
    FurnaceGeometry, FurnaceSetpoint, temperature_profile_boat,
    temperature_profile_full_tube,
)
from src.engines.furnace.flow_model import FlowConfig
from src.ui.theme import COLORS
from src.ui.accuracy_settings import AccuracyWidget, AccuracyConfig
from src.ui.calc_worker import CalcWorker
from src.ui.calibration_widget import CalibrationWidget, make_cal_params

# Per-atmosphere colors for the multi-step plot
_ATM_COLORS = {
    "Dry O₂":              COLORS.get("ox_dry",       "#E8A838"),
    "Wet (Steam)":          COLORS.get("ox_wet",       "#4FA3E0"),
    "Mixed (Steam + O₂)":  COLORS.get("accent_teal",  "#2ABFBF"),
}
_STEP_PALETTE = [
    "#E8A838", "#4FA3E0", "#2ABFBF", "#7AC74F",
    "#CF6679", "#A78BFA", "#FB923C", "#34D399",
]

# ---------------------------------------------------------------------------
# SiO₂ interference-color colormap spanning 0 → 10 000 Å
#
# Colors approximate what you see under white-light inspection for thermally-
# grown SiO₂ on silicon (refractive index n ≈ 1.46, normal incidence).
# Keypoints:
#   0 Å     → bare silicon (steel-gray)
#   ~200 Å  → buff / tan
#   ~400 Å  → straw / gold
#   ~700 Å  → orange-red
#   ~1 000 Å→ red / magenta
#   ~1 200 Å→ violet / deep purple
#   ~1 500 Å→ deep blue
#   ~1 800 Å→ sky blue
#   ~2 200 Å→ pale green
#   ~2 700 Å→ yellow-green
#   ~3 000 Å→ yellow
#   ~3 500 Å→ amber / orange (2nd order)
#   ~4 000 Å→ salmon-red (2nd order)
#   ~4 500 Å→ violet (2nd order)
#   ~5 000 Å→ red/magenta (user-observed; 2nd-order spectrum)
#   ~6 000 Å→ pale yellow-green
#   ~10 000 Å → muted pale (washed-out 3rd order)
# ---------------------------------------------------------------------------

from matplotlib.colors import LinearSegmentedColormap as _LSC

# Colormap stops: (thickness_Å, (R, G, B)).
# Positions are set to actual_Å / 10000 so that p = mean_v / _OXIDE_CMAP_MAX_A
# maps directly to the correct interference color.  Previous version used uniform
# index spacing which misaligned every stop by up to 50 % of the full range.
_OXIDE_CMAP_DATA = [
    (0,     (0.52, 0.54, 0.58)),   # bare Si (steel-gray)
    (200,   (0.82, 0.76, 0.62)),   # buff / tan
    (400,   (0.94, 0.84, 0.28)),   # straw / gold
    (650,   (0.88, 0.55, 0.10)),   # amber-orange
    (900,   (0.75, 0.10, 0.06)),   # red
    (1100,  (0.62, 0.06, 0.72)),   # violet
    (1400,  (0.14, 0.10, 0.85)),   # deep blue
    (1800,  (0.12, 0.55, 0.88)),   # sky blue
    (2200,  (0.18, 0.78, 0.60)),   # blue-green
    (2600,  (0.45, 0.82, 0.22)),   # yellow-green
    (2900,  (0.95, 0.92, 0.12)),   # yellow
    (3300,  (0.95, 0.78, 0.08)),   # amber (2nd order)
    (3700,  (0.85, 0.38, 0.10)),   # orange-red (2nd order)
    (4200,  (0.62, 0.06, 0.72)),   # violet (2nd order)
    (4600,  (0.12, 0.38, 0.82)),   # blue (2nd order)
    (5000,  (0.82, 0.15, 0.42)),   # red/magenta (user-observed at 5 kÅ)
    (5500,  (0.60, 0.80, 0.48)),   # pale green (3rd order onset)
    (7000,  (0.85, 0.82, 0.62)),   # muted buff
    (10000, (0.72, 0.72, 0.70)),   # washed-out gray
]
_OXIDE_CMAP_MAX_A = 10_000.0   # Å — full span of the colormap
_oxide_cmap_positions = [t / _OXIDE_CMAP_MAX_A for t, _ in _OXIDE_CMAP_DATA]
_oxide_cmap_colors    = [c                      for _, c in _OXIDE_CMAP_DATA]
_OXIDE_COLORMAP = _LSC.from_list(
    "SiO2_interference",
    list(zip(_oxide_cmap_positions, _oxide_cmap_colors)),
)

# ---------------------------------------------------------------------------
# Step row widget
# ---------------------------------------------------------------------------

class _StepRow(QWidget):
    """One row in the multi-step process table."""

    removed = pyqtSignal(object)   # emits self

    _ATM = ["Dry O₂", "Wet (Steam)", "Mixed (Steam + O₂)"]

    def __init__(self, idx: int = 0, atm: str = "Dry O₂",
                 temp_C: float = 1000.0, time_min: float = 10.0,
                 steam_pct: float = 100.0, parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 1, 0, 1)
        h.setSpacing(4)

        self._idx_label = QLabel(f"{idx + 1}.")
        self._idx_label.setFixedWidth(22)
        f = self._idx_label.font()
        f.setBold(True)
        self._idx_label.setFont(f)

        self.atm_combo = QComboBox()
        self.atm_combo.addItems(self._ATM)
        ai = self._ATM.index(atm) if atm in self._ATM else 0
        self.atm_combo.setCurrentIndex(ai)
        self.atm_combo.setFixedWidth(145)
        self.atm_combo.setToolTip("Oxidant atmosphere for this step")

        self.temp_spin = QDoubleSpinBox()
        self.temp_spin.setRange(400, 1150)
        self.temp_spin.setValue(temp_C)
        self.temp_spin.setSuffix(" °C")
        self.temp_spin.setDecimals(0)
        self.temp_spin.setSingleStep(10)
        self.temp_spin.setFixedWidth(88)
        self.temp_spin.setToolTip("Process temperature for this step")

        self.time_spin = QDoubleSpinBox()
        self.time_spin.setRange(0.1, 600)
        self.time_spin.setValue(time_min)
        self.time_spin.setSuffix(" min")
        self.time_spin.setDecimals(1)
        self.time_spin.setSingleStep(5)
        self.time_spin.setFixedWidth(80)
        self.time_spin.setToolTip("Hold time at process temperature")

        self._steam_lbl = QLabel("P_H₂O:")
        self.steam_spin = QDoubleSpinBox()
        self.steam_spin.setRange(0, 100)
        self.steam_spin.setValue(steam_pct)
        self.steam_spin.setSuffix(" %")
        self.steam_spin.setDecimals(0)
        self.steam_spin.setSingleStep(5)
        self.steam_spin.setFixedWidth(68)

        self._rm_btn = QPushButton("×")
        self._rm_btn.setFixedSize(22, 22)
        self._rm_btn.setToolTip("Remove this step")
        self._rm_btn.clicked.connect(lambda: self.removed.emit(self))

        h.addWidget(self._idx_label)
        h.addWidget(self.atm_combo)
        h.addWidget(self.temp_spin)
        h.addWidget(self.time_spin)
        h.addWidget(self._steam_lbl)
        h.addWidget(self.steam_spin)
        h.addStretch()
        h.addWidget(self._rm_btn)

        self.atm_combo.currentIndexChanged.connect(self._on_atm_changed)
        self._on_atm_changed()

    def _on_atm_changed(self):
        idx = self.atm_combo.currentIndex()
        is_wet   = idx == 1   # "Wet (Steam)"
        is_mixed = idx == 2   # "Mixed (Steam + O₂)"
        self._steam_lbl.setVisible(is_wet or is_mixed)
        self.steam_spin.setVisible(is_wet or is_mixed)
        if is_wet:
            self._steam_lbl.setText("P_H₂O:")
            self._steam_lbl.setToolTip(
                "Steam partial pressure as % of total atmosphere (0%=dry O₂, 100%=pure steam).\n"
                "Use < 100% when O₂ dilutes steam (e.g. pyrogenic or steam + O₂ furnaces).\n"
                "Affects B and B/A linearly through Deal-Grove surface concentration.")
            if self.steam_spin.value() == 0.0:
                self.steam_spin.setValue(100.0)
        elif is_mixed:
            self._steam_lbl.setText("H₂O:")
            self._steam_lbl.setToolTip("Steam mole fraction in mixed atmosphere (0%=dry, 100%=wet)")

    def set_index(self, idx: int):
        self._idx_label.setText(f"{idx + 1}.")

    def get_data(self) -> dict:
        atm = self.atm_combo.currentText()
        steam_pct = self.steam_spin.value()
        if "Mixed" in atm:
            ox_type   = OxidationType.MIXED
            steam_frac = steam_pct / 100.0
        elif "Wet" in atm:
            steam_frac = steam_pct / 100.0
            # Use MIXED mode to scale B and B/A by P_H₂O fraction.
            # At 100% steam this is equivalent to WET; below 100% the
            # interpolation correctly reduces both rate constants linearly.
            ox_type = OxidationType.WET if steam_frac >= 0.999 else OxidationType.MIXED
        else:
            ox_type    = OxidationType.DRY
            steam_frac = 0.0
        return {
            "atmosphere": atm,
            "ox_type": ox_type,
            "temp_C": self.temp_spin.value(),
            "time_min": self.time_spin.value(),
            "steam_frac": steam_frac,
        }


# ---------------------------------------------------------------------------
# Quick Calculator tab
# ---------------------------------------------------------------------------

class _OxCalcTab(QWidget):
    """
    Interactive Dry–Wet–Dry quick calculator.

    Sliders for Temperature, Dry-1, Wet, and Dry-2 durations produce live
    thickness readouts (oxide_thickness() is algebraic — sub-millisecond).
    The inverse solver (brentq) finds the wet time needed to hit a target.
    """

    def __init__(self, panel: "OxidationPanel", parent=None):
        super().__init__(parent)
        self._panel = panel
        self._last_calc: dict | None = None
        self._build_ui()

    # ------------------------------------------------------------------
    def _make_slider_row(self, label: str, lo: int, hi: int, val: int,
                         suffix: str, step: int = 1):
        """Return (QHBoxLayout, QSlider, value QLabel)."""
        lbl_w = QLabel(label)
        lbl_w.setFixedWidth(90)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        slider.setValue(val)
        slider.setSingleStep(step)
        slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        slider.setTickInterval(max(1, (hi - lo) // 5))
        val_lbl = QLabel(f"{val} {suffix}")
        val_lbl.setFixedWidth(80)
        val_lbl.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        val_lbl.setStyleSheet(
            f"color: {COLORS['accent_blue']}; font-weight: 700; font-size: 12px;")

        def _upd(v, s=suffix, ll=val_lbl):
            ll.setText(f"{v} {s}")

        slider.valueChanged.connect(_upd)
        row = QHBoxLayout()
        row.addWidget(lbl_w)
        row.addWidget(slider, 1)
        row.addWidget(val_lbl)
        return row, slider, val_lbl

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.setContentsMargins(8, 8, 8, 8)

        info = QLabel(
            "Interactive Dry – Wet – Dry recipe calculator.\n"
            "Uses Model · Orientation · Initial Oxide from the main panel  "
            "(updates automatically)."
        )
        info.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 11px; padding: 4px;")
        info.setWordWrap(True)
        root.addWidget(info)

        # ---- Sliders ----
        ctrl_box = QGroupBox("Process Parameters")
        ctrl_l = QVBoxLayout(ctrl_box)
        ctrl_l.setSpacing(6)

        r_t,  self._s_temp, _ = self._make_slider_row("Temperature:", 700, 1150, 1000, "°C", step=5)
        r_d1, self._s_d1,   _ = self._make_slider_row("Dry  1:",   0,  60,  10, "min")
        r_w,  self._s_wet,  _ = self._make_slider_row("Wet:",       0, 180,  60, "min")
        r_d2, self._s_d2,   _ = self._make_slider_row("Dry  2:",   0,  60,  10, "min")
        for r in (r_t, r_d1, r_w, r_d2):
            ctrl_l.addLayout(r)
        root.addWidget(ctrl_box)

        # ---- Live results ----
        res_box = QGroupBox("Live Results")
        res_l = QFormLayout(res_box)
        res_l.setSpacing(4)
        self._lbl_r1  = QLabel("—")
        self._lbl_r2  = QLabel("—")
        self._lbl_r3  = QLabel("—")
        self._lbl_tot = QLabel("—")
        self._lbl_tot.setProperty("class", "result")
        for lbl in (self._lbl_r1, self._lbl_r2, self._lbl_r3):
            lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 11px;")
        res_l.addRow("Dry 1 growth:", self._lbl_r1)
        res_l.addRow("Wet growth:",   self._lbl_r2)
        res_l.addRow("Dry 2 growth:", self._lbl_r3)
        res_l.addRow("Total:",        self._lbl_tot)
        root.addWidget(res_box)

        # ---- Target / inverse ----
        tgt_box = QGroupBox("Target Thickness  (inverse solver)")
        tgt_l = QHBoxLayout(tgt_box)
        tgt_l.addWidget(QLabel("Target:"))
        self._target_spin = QDoubleSpinBox()
        self._target_spin.setRange(100, 30000)
        self._target_spin.setValue(6000)
        self._target_spin.setSuffix(" Å")
        self._target_spin.setDecimals(0)
        self._target_spin.setFixedWidth(110)
        tgt_l.addWidget(self._target_spin)
        tgt_l.addSpacing(8)
        self._find_btn = QPushButton("Find Wet Time →")
        self._find_btn.setProperty("class", "primary")
        self._find_btn.clicked.connect(self._find_wet_time)
        tgt_l.addWidget(self._find_btn)
        self._tgt_lbl = QLabel("")
        self._tgt_lbl.setStyleSheet(
            f"color: {COLORS['accent_green']}; font-weight: bold; font-size: 12px;")
        tgt_l.addWidget(self._tgt_lbl, 1)
        root.addWidget(tgt_box)

        # ---- Save ----
        save_row = QHBoxLayout()
        self._save_btn = QPushButton("💾 Save this calculation")
        self._save_btn.setToolTip(
            "Export the current slider settings, per-step thickness, and the\n"
            "mini-plot to a timestamped folder under exports/.")
        self._save_btn.clicked.connect(self._save)
        save_row.addWidget(self._save_btn)
        self._save_lbl = QLabel("")
        self._save_lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 10px;")
        save_row.addWidget(self._save_lbl, 1)
        root.addLayout(save_row)

        # ---- Mini plot ----
        self._fig = Figure(figsize=(5, 2.8), facecolor=COLORS["bg_secondary"])
        self._canvas = FigureCanvasQTAgg(self._fig)
        self._canvas.setMinimumHeight(175)
        root.addWidget(self._canvas, 1)

        # Connect sliders
        for s in (self._s_temp, self._s_d1, self._s_wet, self._s_d2):
            s.valueChanged.connect(self._compute)
        self._target_spin.valueChanged.connect(self._compute)

        self._compute()

    # ------------------------------------------------------------------
    def _compute(self):
        T       = self._s_temp.value()
        d1_min  = self._s_d1.value()
        wet_min = self._s_wet.value()
        d2_min  = self._s_d2.value()
        panel   = self._panel

        model  = panel.model_combo.currentData()  or OxidationModel.DEAL_GROVE
        orient = panel.orient_combo.currentData() or CrystalOrientation.SI_100
        a0     = panel.init_ox_spin.value()

        try:
            r1 = oxide_thickness(T, d1_min  / 60.0, OxidationType.DRY, orient, a0,             model)
            r2 = oxide_thickness(T, wet_min / 60.0, OxidationType.WET, orient, r1.thickness_A, model)
            r3 = oxide_thickness(T, d2_min  / 60.0, OxidationType.DRY, orient, r2.thickness_A, model)

            self._lbl_r1.setText( f"+{r1.thickness_A - a0:.0f} Å  →  {r1.thickness_A:.0f} Å")
            self._lbl_r2.setText( f"+{r2.thickness_A - r1.thickness_A:.0f} Å  →  {r2.thickness_A:.0f} Å")
            self._lbl_r3.setText( f"+{r3.thickness_A - r2.thickness_A:.0f} Å  →  {r3.thickness_A:.0f} Å")
            self._lbl_tot.setText(f"{r3.thickness_A:.0f} Å   ({r3.thickness_A / 10:.1f} nm)")
            self._last_calc = dict(T=T, d1_min=d1_min, wet_min=wet_min, d2_min=d2_min,
                                    a0=a0, r1=r1, r2=r2, r3=r3,
                                    model=model.value, orient=orient.value)

            self._update_plot(T, d1_min, wet_min, d2_min, a0, r1, r2, r3, model, orient)
        except Exception as e:
            self._lbl_tot.setText(f"Error: {e}")

    def _find_wet_time(self):
        """Inverse: binary-search the wet time that achieves the target thickness."""
        from scipy.optimize import brentq

        target  = self._target_spin.value()
        T       = self._s_temp.value()
        d1_min  = self._s_d1.value()
        d2_min  = self._s_d2.value()
        panel   = self._panel
        model   = panel.model_combo.currentData()  or OxidationModel.DEAL_GROVE
        orient  = panel.orient_combo.currentData() or CrystalOrientation.SI_100
        a0      = panel.init_ox_spin.value()

        r1 = oxide_thickness(T, d1_min / 60.0, OxidationType.DRY, orient, a0, model)

        def _residual(t_min: float) -> float:
            r2 = oxide_thickness(T, t_min / 60.0, OxidationType.WET, orient, r1.thickness_A, model)
            r3 = oxide_thickness(T, d2_min / 60.0, OxidationType.DRY, orient, r2.thickness_A, model)
            return r3.thickness_A - target

        try:
            if _residual(0.0) >= 0:
                self._tgt_lbl.setText("Already at target with zero wet time.")
                return
            f600 = _residual(600.0)
            if f600 <= 0:
                self._tgt_lbl.setText("Cannot reach target within 600 min wet.")
                return
            t_sol = brentq(_residual, 0.0, 600.0, xtol=0.2)
            self._s_wet.setValue(int(round(t_sol)))
            self._tgt_lbl.setText(f"→ {t_sol:.1f} min")
        except Exception as e:
            self._tgt_lbl.setText(f"Error: {e}")

    def _save(self):
        """Export the current Quick Calc slider state + mini-plot to exports/."""
        if self._last_calc is None:
            self._save_lbl.setText("Nothing to save yet.")
            return
        c = self._last_calc
        summary = {
            "Temperature (°C)": c["T"],
            "Dry 1 (min)": c["d1_min"], "Wet (min)": c["wet_min"], "Dry 2 (min)": c["d2_min"],
            "Final thickness (Å)": round(c["r3"].thickness_A, 1),
            "Model": c["model"], "Orientation": c["orient"],
        }
        data = {
            "temperature_C": c["T"],
            "steps": [
                {"label": "Dry 1", "time_min": c["d1_min"], "thickness_A": c["r1"].thickness_A},
                {"label": "Wet",   "time_min": c["wet_min"], "thickness_A": c["r2"].thickness_A},
                {"label": "Dry 2", "time_min": c["d2_min"], "thickness_A": c["r3"].thickness_A},
            ],
            "initial_oxide_A": c["a0"], "model": c["model"], "orientation": c["orient"],
        }
        recipe = dict(summary)  # slider settings double as the recipe here
        from src.ui.export_manager import export_all
        try:
            folder = export_all("oxidation_quick_calc", summary=summary, data=data,
                                 recipe=recipe, figures={"quick_calc_plot": self._fig})
            self._save_lbl.setText(f"Saved: {folder}")
        except OSError as e:
            self._save_lbl.setText(f"Save failed: {e}")

    def _update_plot(self, T, d1_min, wet_min, d2_min,
                     a0, r1, r2, r3, model, orient):
        """Mini thickness-vs-time curve with per-step coloring."""
        self._fig.clf()
        self._fig.set_facecolor(COLORS["bg_secondary"])
        ax = self._fig.add_subplot(111)
        ax.set_facecolor(COLORS["bg_card"])
        for sp in ax.spines.values():
            sp.set_color(COLORS["border"])

        n_pts  = 60
        target = self._target_spin.value()
        steps  = [
            (d1_min,  OxidationType.DRY, a0,             COLORS["ox_dry"], "Dry 1"),
            (wet_min, OxidationType.WET, r1.thickness_A, COLORS["ox_wet"], "Wet"),
            (d2_min,  OxidationType.DRY, r2.thickness_A, COLORS["ox_dry"], "Dry 2"),
        ]
        t_cur = 0.0
        for t_min, ox_type, a_start, color, lbl in steps:
            if t_min < 0.01:
                t_cur += t_min
                continue
            t_hr_arr = np.linspace(0.0, t_min / 60.0, n_pts)
            th_arr   = np.array([
                oxide_thickness(T, t, ox_type, orient, a_start, model).thickness_A
                for t in t_hr_arr
            ])
            ax.plot(t_cur + t_hr_arr * 60.0, th_arr,
                    color=color, linewidth=2.2, label=lbl)
            ax.axvline(t_cur + t_min, color=COLORS["border"],
                       linewidth=0.7, linestyle=":", alpha=0.6)
            t_cur += t_min

        ax.axhline(target, color=COLORS["accent_green"], linewidth=1.4,
                   linestyle="--", alpha=0.85, label=f"Target {target:.0f} Å")

        ax.set_xlabel("Time (min)", color=COLORS["text_secondary"], fontsize=8)
        ax.set_ylabel(r"Oxide ($\AA$)", color=COLORS["text_secondary"], fontsize=8)
        ax.set_title(fr"{T}$^\circ$C    Total: {r3.thickness_A:.0f} Å",
                     color=COLORS["text_primary"], fontsize=9)
        ax.tick_params(colors=COLORS["text_secondary"], labelsize=7)
        ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(5))
        ax.yaxis.set_minor_locator(ticker.AutoMinorLocator(5))
        ax.grid(True, which="major", alpha=0.22, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        ax.legend(fontsize=7, facecolor=COLORS["bg_card"],
                  labelcolor=COLORS["text_primary"],
                  loc="upper left").set_draggable(True)
        self._fig.tight_layout(pad=1.2)
        self._canvas.draw()


# ---------------------------------------------------------------------------
# Main panel
# ---------------------------------------------------------------------------

class OxidationPanel(QWidget):
    """Oxidation process simulation panel."""

    result_ready         = pyqtSignal(object)
    progress_updated     = pyqtSignal(int)
    computation_started  = pyqtSignal(str)
    computation_finished = pyqtSignal()
    export_saved         = pyqtSignal(str)   # emitted with folder path (or error message)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._furnace_geometry = FurnaceGeometry()
        self._furnace_setpoint = FurnaceSetpoint()
        self._flow_config = FlowConfig()
        self._schedule = ThermalSchedule()
        self._last_result: OxidationResult | None = None
        self._last_step_results: list[dict] | None = None
        self._last_init_A: float = 0.0
        self._step_rows: list[_StepRow] = []
        self._worker: CalcWorker | None = None
        self._wafer_map_core: dict | None = None
        self._mtrack1: int | None  = None  # mouse-tracker CID for canvas1
        self._mtrack2: int | None  = None  # mouse-tracker CID for canvas2
        self._mtrack3: int | None  = None  # mouse-tracker CID for canvas3
        self._mtrackwm: int | None = None  # mouse-tracker CID for canvas_wm
        self._cal_params: dict | None = None  # active calibration {f_B, f_BA, ...}
        self._build_ui()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def update_furnace_config(self, geometry, setpoint, flow_config, schedule):
        self._furnace_geometry = geometry
        self._furnace_setpoint = setpoint
        self._flow_config = flow_config
        self._schedule = schedule

    def get_recipe(self) -> dict:
        return {
            "type": "oxidation_multistep",
            "steps": [r.get_data() for r in self._step_rows],
            "model": self.model_combo.currentData().value if self.model_combo.currentData() else "",
            "orientation": self.orient_combo.currentData().value if self.orient_combo.currentData() else "",
            "initial_oxide_A": self.init_ox_spin.value(),
            "doped_enhancement": self.doped_enhancement_spin.value(),
            "poly_grain_size_nm": self.poly_grain_spin.value(),
            "simulation_mode": self.mode_combo.currentText(),
            "sample_type": self.sample_type_combo.currentText(),
            "piece_width_mm": self.piece_w_spin.value(),
            "piece_length_mm": self.piece_l_spin.value(),
            "wafer_diam_mm": self.wafer_diam_spin.value(),
            "tc_uncertainty_C": self.tc_uncertainty_spin.value(),
        }

    def export_data(self) -> dict | None:
        """Gather everything for File → Export Results… / auto-save. None if no result yet."""
        if self._last_result is None:
            return None
        r = self._last_result
        summary = {
            "Final thickness (Å)": round(r.thickness_A, 3),
            "Final thickness (nm)": round(r.thickness_nm, 4),
            "B (μm²/hr)": round(r.B, 6),
            "B/A (μm/hr)": round(r.BA, 6),
            "A (μm)": round(r.A, 6),
            "tau (hr)": round(r.tau, 6),
            "Model": r.model.value,
        }
        data = {
            "final": {
                "thickness_A": r.thickness_A, "thickness_nm": r.thickness_nm,
                "B": r.B, "BA": r.BA, "A": r.A, "tau": r.tau, "model": r.model.value,
            },
            "steps": [
                {
                    "label": sr["step"].get("atmosphere", ""),
                    "temp_C": sr["step"].get("temp_C"),
                    "time_min": sr["step"].get("time_min"),
                    "thickness_A": sr["result"].thickness_A,
                    "time_points_hr": sr["result"].time_points_hr,
                    "thickness_profile_A": sr["result"].thickness_profile_A,
                }
                for sr in (self._last_step_results or [])
            ],
            "initial_oxide_A": self._last_init_A,
        }
        figures = {
            "thickness_vs_time": self.fig1,
            "boat_uniformity": self.fig2,
            "radial_sample": self.fig3,
            "wafer_heatmap": self.fig_wm,
        }
        return dict(summary=summary, data=data, recipe=self.get_recipe(), figures=figures)

    def _maybe_autosave(self):
        """Called after every successful Calculate; writes an export only if
        the 'Auto-save results' checkbox is checked."""
        if not self.autosave_cb.isChecked():
            return
        from src.ui.export_manager import export_all
        ed = self.export_data()
        if ed is None:
            return
        try:
            folder = export_all("oxidation", **ed)
            self.export_saved.emit(str(folder))
        except OSError as e:
            self.export_saved.emit(f"Auto-save failed: {e}")

    def load_recipe(self, params: dict):
        mod_map = {v.value: v for v in OxidationModel}
        ori_map = {v.value: v for v in CrystalOrientation}
        if "steps" in params:
            while self._step_rows:
                self._remove_step(self._step_rows[0])
            for s in params["steps"]:
                atm = s.get("atmosphere", "Dry O₂")
                raw_frac = s.get("steam_frac", 0.0)
                # Legacy recipes stored 0.0 for wet steps — restore to 100%
                if "Wet" in atm and raw_frac == 0.0:
                    raw_frac = 1.0
                self._add_step(
                    atm=atm,
                    temp_C=s.get("temp_C", 1000),
                    time_min=s.get("time_min", 30),
                    steam_pct=raw_frac * 100,
                )
        if "model" in params:
            m = mod_map.get(params["model"])
            if m:
                for i in range(self.model_combo.count()):
                    if self.model_combo.itemData(i) == m:
                        self.model_combo.setCurrentIndex(i)
                        break
        if "orientation" in params:
            o = ori_map.get(params["orientation"])
            if o:
                for i in range(self.orient_combo.count()):
                    if self.orient_combo.itemData(i) == o:
                        self.orient_combo.setCurrentIndex(i)
                        break
        if "initial_oxide_A" in params:
            self.init_ox_spin.setValue(params["initial_oxide_A"])
        if "doped_enhancement" in params:
            self.doped_enhancement_spin.setValue(params["doped_enhancement"])
        if "poly_grain_size_nm" in params:
            self.poly_grain_spin.setValue(params["poly_grain_size_nm"])
        if "tc_uncertainty_C" in params:
            self.tc_uncertainty_spin.setValue(params["tc_uncertainty_C"])

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # ---- Left: parameters ----
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setMinimumWidth(260)
        left_w = QWidget()
        left_l = QVBoxLayout(left_w)
        left_l.setSpacing(8)
        left_scroll.setWidget(left_w)

        # ---- Process Steps ----
        steps_box = QGroupBox("Process Steps")
        steps_box.setToolTip(
            "Each step starts where the previous one ended.\n"
            "Steps run in order; final oxide is the cumulative result."
        )
        steps_vl = QVBoxLayout(steps_box)
        steps_vl.setSpacing(2)

        # Column header
        hdr = QHBoxLayout()
        for txt, w in [("#", 22), ("Atmosphere", 145), ("Temp", 88), ("Time", 80)]:
            lbl = QLabel(txt)
            lbl.setFixedWidth(w)
            lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 10px;")
            hdr.addWidget(lbl)
        hdr.addStretch()
        steps_vl.addLayout(hdr)

        # Container for step rows
        self._steps_container = QVBoxLayout()
        self._steps_container.setSpacing(2)
        steps_vl.addLayout(self._steps_container)

        # Default recipe: Dry 10 min → Wet 60 min → Dry 10 min
        self._add_step("Dry O₂",        1000, 10,  0)
        self._add_step("Wet (Steam)",    1000, 60, 100)
        self._add_step("Dry O₂",        1000, 10,  0)

        add_btn = QPushButton("+ Add Step")
        add_btn.setToolTip("Append another oxidation step")
        add_btn.clicked.connect(lambda: self._add_step())
        steps_vl.addWidget(add_btn)
        left_l.addWidget(steps_box)

        # ---- Physical Model ----
        model_box = QGroupBox("Physical Model")
        mf = QFormLayout(model_box)
        self.model_combo = QComboBox()
        for m in OxidationModel:
            self.model_combo.addItem(m.value, m)
        self.orient_combo = QComboBox()
        for o in CrystalOrientation:
            self.orient_combo.addItem(o.value, o)
        self.init_ox_spin = self._dspin(0, 10000, 0, " Å", step=10, decimals=0)
        self.init_ox_spin.setToolTip("Starting oxide thickness before step 1")
        self.doped_enhancement_spin = self._dspin(1.0, 2.0, 1.0, "×", step=0.05, decimals=2)
        self.doped_enhancement_spin.setToolTip(
            "Linear-rate enhancement for heavily doped substrate (n+ ≈ 1.35, p+ ≈ 1.15)")
        self.poly_grain_spin = self._dspin(5, 500, 50, " nm", step=5, decimals=0)
        self.poly_grain_spin.setToolTip("Poly-Si grain size (Han-Helms model only)")
        mf.addRow("Model:", self.model_combo)
        mf.addRow("Orientation:", self.orient_combo)
        mf.addRow("Initial oxide:", self.init_ox_spin)
        mf.addRow("Doped enhancement:", self.doped_enhancement_spin)
        mf.addRow("Poly grain size:", self.poly_grain_spin)
        self.model_combo.currentIndexChanged.connect(self._update_model_visibility)
        left_l.addWidget(model_box)
        self._update_model_visibility()

        # ---- Simulation Mode ----
        cycle_box = QGroupBox("Simulation Mode")
        cycle_box.setToolTip(
            "Steady-State: computes growth at constant T for each step hold time.\n"
            "Full Thermal Cycle: integrates growth over ramp + hold + cool using furnace schedule."
        )
        cf = QFormLayout(cycle_box)
        self.mode_combo = QComboBox()
        self.mode_combo.addItems([
            "Steady-State (hold time only)",
            "Full Thermal Cycle (ramp + hold + cool)",
        ])
        cf.addRow("Mode:", self.mode_combo)
        left_l.addWidget(cycle_box)

        # ---- Sample Configuration ----
        samp_box = QGroupBox("Sample Configuration")
        samp_box.setToolTip("Controls the Radial/Sample Uniformity tab and boat uniformity calculation")
        sf = QFormLayout(samp_box)
        self.sample_type_combo = QComboBox()
        self.sample_type_combo.addItems([
            "Wafer (vertical in boat slots)",
            "Piece (flat on tray)",
        ])
        self.sample_type_combo.setToolTip(
            "Wafer: vertical; use wafer diameter for radial uniformity.\n"
            "Piece: flat on tray; enter piece dimensions for sample profile.")
        self.wafer_diam_spin = self._dspin(25, 200, 100, " mm", step=5, decimals=1)
        self.wafer_diam_spin.setToolTip("Wafer diameter (25 mm = 1\", 100 mm = 4\")")
        self.piece_w_spin = self._dspin(0.5, 100, 15.0, " mm", step=0.5, decimals=1)
        self.piece_w_spin.setToolTip("Piece width (short axis, mm)")
        self.piece_l_spin = self._dspin(0.5, 200, 20.0, " mm", step=0.5, decimals=1)
        self.piece_l_spin.setToolTip("Piece length (long axis, mm)")
        sf.addRow("Sample type:", self.sample_type_combo)
        sf.addRow("Wafer diameter:", self.wafer_diam_spin)
        sf.addRow("Piece width:", self.piece_w_spin)
        sf.addRow("Piece length:", self.piece_l_spin)
        self.sample_type_combo.currentIndexChanged.connect(self._on_sample_type_changed)
        left_l.addWidget(samp_box)
        self._on_sample_type_changed()

        # ---- Boat Uniformity ----
        uni_box = QGroupBox("Boat Uniformity")
        uf = QFormLayout(uni_box)
        self.calc_uniformity_cb = QCheckBox("Calculate boat profile")
        self.calc_uniformity_cb.setChecked(True)
        self.tc_uncertainty_spin = self._dspin(0, 20, 3, " °C", step=1, decimals=0)
        self.tc_uncertainty_spin.setToolTip(
            "TC calibration uncertainty ±ΔT → shown as shaded band on boat uniformity plot.\n"
            "Typical wall-TC drift: ±3–5 °C → ±40–130 Å depending on oxide thickness.")
        uf.addRow(self.calc_uniformity_cb)
        uf.addRow("TC uncertainty ±:", self.tc_uncertainty_spin)
        left_l.addWidget(uni_box)

        # ---- Accuracy ----
        self._accuracy = AccuracyWidget()
        left_l.addWidget(self._accuracy)

        # ---- Calculate ----
        self.calc_btn = QPushButton("Calculate")
        self.calc_btn.setProperty("class", "primary")
        self.calc_btn.clicked.connect(self.run_calculation)
        left_l.addWidget(self.calc_btn)

        self.autosave_cb = QCheckBox("📁 Auto-save results to exports/")
        self.autosave_cb.setToolTip(
            "After every Calculate, automatically write a timestamped folder\n"
            "to exports/ containing summary.csv, data.json, recipe.json and\n"
            "all four plot images. Use File → Export Results… to export the\n"
            "current result on demand without enabling this."
        )
        left_l.addWidget(self.autosave_cb)

        # ---- Results Summary ----
        res_box = QGroupBox("Results Summary")
        rf = QFormLayout(res_box)
        self.lbl_thickness = QLabel("—")
        self.lbl_thickness.setProperty("class", "result")
        self.lbl_steps_detail = QLabel("—")
        self.lbl_steps_detail.setWordWrap(True)
        self.lbl_steps_detail.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 10px;")
        self.lbl_B = QLabel("—")
        self.lbl_BA = QLabel("—")
        self.lbl_A = QLabel("—")
        rf.addRow("Final thickness:", self.lbl_thickness)
        rf.addRow("Steps:", self.lbl_steps_detail)
        rf.addRow("B (μm²/hr):", self.lbl_B)
        rf.addRow("B/A (μm/hr):", self.lbl_BA)
        rf.addRow("A (μm):", self.lbl_A)
        left_l.addWidget(res_box)

        self.warn_label = QLabel("")
        self.warn_label.setWordWrap(True)
        self.warn_label.setStyleSheet(
            f"color: {COLORS['accent_orange']}; font-size: 10px;")
        left_l.addWidget(self.warn_label)
        left_l.addStretch()

        # ---- Right: plots ----
        right_w = QWidget()
        right_l = QVBoxLayout(right_w)
        self.plot_tabs = QTabWidget()

        self.fig1, self.ax1 = plt.subplots(figsize=(7, 4.5),
                                            facecolor=COLORS["bg_secondary"])
        self.canvas1 = FigureCanvasQTAgg(self.fig1)

        self.fig2, self.ax2 = plt.subplots(figsize=(7, 4.5),
                                            facecolor=COLORS["bg_secondary"])
        self.canvas2 = FigureCanvasQTAgg(self.fig2)

        self.fig3, self.ax3 = plt.subplots(figsize=(7, 4.5),
                                            facecolor=COLORS["bg_secondary"])
        self.canvas3 = FigureCanvasQTAgg(self.fig3)

        self.plot_tabs.addTab(self.canvas1, "Thickness vs. Time")
        self.plot_tabs.addTab(self.canvas2, "Boat Uniformity")
        self.plot_tabs.addTab(self.canvas3, "Radial / Sample")

        # ---- Wafer 2D Map tab ----
        self.fig_wm = Figure(figsize=(9, 4.5), facecolor=COLORS["bg_secondary"])
        self.canvas_wm = FigureCanvasQTAgg(self.fig_wm)

        wm_widget = QWidget()
        wm_vl = QVBoxLayout(wm_widget)
        wm_vl.setContentsMargins(0, 0, 0, 4)
        wm_vl.addWidget(self.canvas_wm, stretch=1)

        # Slot slider row
        sl_row = QHBoxLayout()
        sl_row.addWidget(QLabel("Slot:"))
        self.slot_slider = QSlider(Qt.Orientation.Horizontal)
        self.slot_slider.setMinimum(0)
        self.slot_slider.setMaximum(24)
        self.slot_slider.setValue(12)
        self.slot_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.slot_slider.setTickInterval(5)
        self.slot_slider.setToolTip(
            "Slide to select a wafer slot along the tube axis (z-position).\n"
            "The 2D map above shows oxide thickness or temperature across that wafer's face."
        )
        sl_row.addWidget(self.slot_slider, stretch=1)
        self.slot_label = QLabel("Run a calculation to populate")
        self.slot_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 10px;")
        sl_row.addWidget(self.slot_label)
        wm_vl.addLayout(sl_row)

        # Controls row
        ctrl_row = QHBoxLayout()
        ctrl_row.addWidget(QLabel("Show:"))
        self.map_metric_combo = QComboBox()
        self.map_metric_combo.addItems(["Oxide Thickness (Å)", "Temperature (°C)"])
        self.map_metric_combo.setToolTip("Switch between oxide thickness map and temperature map")
        ctrl_row.addWidget(self.map_metric_combo)
        ctrl_row.addSpacing(20)
        ctrl_row.addWidget(QLabel("Edge ΔT:"))
        self.edge_dT_spin = self._dspin(0, 30, 8.0, " °C", step=0.5, decimals=1)
        self.edge_dT_spin.setToolTip(
            "Center-to-edge temperature drop across the wafer or piece face.\n"
            "Center is hottest; edge loses heat to cooler gas flowing along the tube wall.\n"
            "For a 4\" wafer at 1000°C typical value: 2–10°C (8°C default matches radial plot).\n"
            "To calibrate: measure edge vs. center oxide thickness, divide by dOx/dT sensitivity.")
        ctrl_row.addWidget(self.edge_dT_spin)
        ctrl_row.addSpacing(12)
        ctrl_row.addWidget(QLabel("Conv. ΔT:"))
        self.conv_dT_spin = self._dspin(0, 5, 0.5, " °C", step=0.1, decimals=1)
        self.conv_dT_spin.setToolTip(
            "Top-to-bottom temperature asymmetry from natural convection.\n"
            "In a horizontal tube, hot gas rises (buoyancy) — top of vertical wafer\n"
            "is slightly hotter than the bottom.\n"
            "Typical: 0.2–1°C at 1000°C. Zero for strongly forced gas flow.")
        ctrl_row.addWidget(self.conv_dT_spin)
        ctrl_row.addStretch()
        wm_vl.addLayout(ctrl_row)

        self.plot_tabs.addTab(wm_widget, "Wafer 2D Map")

        # Connect wafer map controls
        self.slot_slider.valueChanged.connect(self._plot_wafer_heatmap)
        self.map_metric_combo.currentIndexChanged.connect(
            lambda _: self._plot_wafer_heatmap(self.slot_slider.value()))
        self.edge_dT_spin.valueChanged.connect(
            lambda _: self._plot_wafer_heatmap(self.slot_slider.value()))
        self.conv_dT_spin.valueChanged.connect(
            lambda _: self._plot_wafer_heatmap(self.slot_slider.value()))

        # ---- Sensitivity tab ----
        self.fig_sens = Figure(figsize=(7, 4.5), facecolor=COLORS["bg_secondary"])
        self.canvas_sens = FigureCanvasQTAgg(self.fig_sens)
        self.plot_tabs.addTab(self.canvas_sens, "Sensitivity")

        # ---- Calibration tab ----
        self._cal_widget = CalibrationWidget()
        self._cal_widget.calibration_applied.connect(self._on_calibration_changed)
        self.plot_tabs.addTab(self._cal_widget, "Calibration")

        # Quick Calculator (insert BEFORE Thickness vs. Time so it's the first tab)
        self._ox_calc = _OxCalcTab(self)
        self.plot_tabs.insertTab(0, self._ox_calc, "⚡  Quick Calc")
        self.plot_tabs.setCurrentIndex(1)   # default to Thickness vs. Time on launch

        right_l.addWidget(self.plot_tabs)

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_w)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([380, 800])
        root.addWidget(splitter)

    # ------------------------------------------------------------------
    # Widget helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _dspin(lo, hi, val, suffix="", step=1.0, decimals=1) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setValue(val)
        s.setSuffix(suffix)
        s.setSingleStep(step)
        s.setDecimals(decimals)
        return s

    def _add_step(self, atm: str = "Dry O₂", temp_C: float = 1000.0,
                  time_min: float = 30.0, steam_pct: float = 0.0):
        idx = len(self._step_rows)
        row = _StepRow(idx, atm, temp_C, time_min, steam_pct, parent=self)
        row.removed.connect(self._remove_step)
        self._step_rows.append(row)
        self._steps_container.addWidget(row)
        self._refresh_step_indices()

    def _remove_step(self, row: _StepRow):
        if len(self._step_rows) <= 1:
            return  # always keep at least one step
        self._step_rows.remove(row)
        self._steps_container.removeWidget(row)
        row.setParent(None)
        row.deleteLater()
        self._refresh_step_indices()

    def _refresh_step_indices(self):
        for i, row in enumerate(self._step_rows):
            row.set_index(i)

    def _update_model_visibility(self):
        m = self.model_combo.currentData()
        self.poly_grain_spin.setEnabled(m == OxidationModel.POLY_SI)
        self.doped_enhancement_spin.setEnabled(m == OxidationModel.DOPED_SI)
        if not hasattr(self, "warn_label"):
            return
        init_A = self.init_ox_spin.value()
        if auto_select_model(init_A, 0) == OxidationModel.MASSOUD:
            self.warn_label.setText(
                "Tip: Initial oxide < 250 Å — Massoud thin-oxide model recommended.")
        else:
            self.warn_label.setText("")

    def _on_sample_type_changed(self):
        is_piece = self.sample_type_combo.currentIndex() == 1
        self.piece_w_spin.setEnabled(is_piece)
        self.piece_l_spin.setEnabled(is_piece)
        self.wafer_diam_spin.setEnabled(not is_piece)

    # ------------------------------------------------------------------
    # Core calculation
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Calculation — gather / compute (worker thread) / present (main thread)
    # ------------------------------------------------------------------

    def run_calculation(self):
        if self._worker and self._worker.isRunning():
            return
        self.warn_label.setText("")
        params = self._gather_params()
        acc    = self._accuracy.get_config()

        def _fn(prog, cxl):
            return self._do_compute(params, acc, prog, cxl)

        self._worker = CalcWorker(_fn, parent=self)
        self._worker.progress_updated.connect(self.progress_updated)
        self._worker.result_ready.connect(self._on_result)
        self._worker.error_occurred.connect(self._on_error)
        self._worker.cancelled.connect(self._on_cancelled)
        self._worker.finished.connect(self._on_worker_done)

        self.calc_btn.setText("■ Cancel")
        try:
            self.calc_btn.clicked.disconnect()
        except TypeError:
            pass
        self.calc_btn.clicked.connect(self.cancel_calculation)

        self.computation_started.emit("Oxidation…")
        self._worker.start()

    def _on_calibration_changed(self, cal: dict | None):
        self._cal_params = cal

    def _gather_params(self) -> dict:
        return dict(
            steps        = [row.get_data() for row in self._step_rows],
            orientation  = self.orient_combo.currentData() or CrystalOrientation.SI_100,
            model        = self.model_combo.currentData() or OxidationModel.DEAL_GROVE,
            init_A       = self.init_ox_spin.value(),
            doped        = self.doped_enhancement_spin.value(),
            grain        = self.poly_grain_spin.value(),
            full_cycle   = self.mode_combo.currentIndex() == 1,
            do_uniformity = self.calc_uniformity_cb.isChecked(),
            tc_unc       = self.tc_uncertainty_spin.value(),
            sample_type  = self.sample_type_combo.currentIndex(),
            wafer_diam   = self.wafer_diam_spin.value(),
            piece_w      = self.piece_w_spin.value(),
            piece_l      = self.piece_l_spin.value(),
            cal_params   = self._cal_params,   # None if no calibration applied
            # furnace state snapshot
            furnace_geometry = self._furnace_geometry,
            furnace_setpoint = self._furnace_setpoint,
            schedule     = self._schedule,
        )

    def _do_compute(self, p: dict, acc: AccuracyConfig, prog, cxl) -> dict:
        """Runs in the worker thread — no Qt widget access."""
        n_steps = len(p["steps"])

        # Multi-step computation
        step_results = self._calc_multistep_pure(
            p["steps"], p["orientation"], p["model"],
            p["init_A"], p["doped"], p["grain"],
            p["full_cycle"], p["schedule"],
            acc.massoud_n_steps,
            lambda i: prog(50 * (i + 1) / n_steps),
            cxl,
            cal_params=p.get("cal_params"),
        )
        prog(50); cxl()

        # Boat uniformity
        positions_mm = temps_C = ox_A = ox_lo = ox_hi = None
        if p["do_uniformity"]:
            positions_mm, temps_C, ox_A, ox_lo, ox_hi = self._calc_boat_pure(
                p["steps"], p["init_A"], p["orientation"], p["model"],
                p["doped"], p["grain"], p["tc_unc"],
                p["furnace_geometry"], p["furnace_setpoint"],
                acc.massoud_n_steps,
                lambda i, n: prog(50 + 50 * (i + 1) / n),
                cxl,
                cal_params=p.get("cal_params"),
            )
        prog(100)

        # Sensitivity dOx/dT for 2D wafer map (2 × n_steps engine calls)
        _dT = 1.5
        _cur_p = _cur_m = p["init_A"]
        for _s in p["steps"]:
            _cur_p = oxide_thickness(
                _s["temp_C"] + _dT, _s["time_min"] / 60.0,
                _s["ox_type"], p["orientation"], _cur_p, p["model"],
                doped_enhancement=p["doped"], poly_grain_size_nm=p["grain"],
                steam_fraction=_s["steam_frac"],
            ).thickness_A
            _cur_m = oxide_thickness(
                _s["temp_C"] - _dT, _s["time_min"] / 60.0,
                _s["ox_type"], p["orientation"], _cur_m, p["model"],
                doped_enhancement=p["doped"], poly_grain_size_nm=p["grain"],
                steam_fraction=_s["steam_frac"],
            ).thickness_A
        sens_A_per_C = (_cur_p - _cur_m) / (2.0 * _dT)

        # Full tube temperature profile (used for piece-on-tray z-interpolation)
        tube_z_mm, tube_T_C = temperature_profile_full_tube(
            p["furnace_geometry"], p["furnace_setpoint"], n_points=300
        )

        return dict(
            step_results=step_results,
            positions_mm=positions_mm, temps_C=temps_C,
            ox_A=ox_A, ox_lo=ox_lo, ox_hi=ox_hi,
            do_uniformity=p["do_uniformity"],
            init_A=p["init_A"],
            orientation=p["orientation"], model=p["model"],
            steps=p["steps"],
            sample_type=p["sample_type"],
            wafer_diam=p["wafer_diam"],
            piece_w=p["piece_w"], piece_l=p["piece_l"],
            sens_A_per_C=sens_A_per_C,
            tube_z_mm=tube_z_mm, tube_T_C=tube_T_C,
        )

    @staticmethod
    def _calc_multistep_pure(steps, orientation, model, init_A, doped, grain,
                              full_cycle, schedule, n_time_pts, progress_cb, cxl,
                              cal_params=None):
        """Pure-Python multi-step calculation (no Qt)."""
        current_A = init_A
        results = []
        for i, step in enumerate(steps):
            cxl()
            t_hr = step["time_min"] / 60.0
            p_cal = (make_cal_params(step, orientation,
                                     cal_params["f_B"], cal_params["f_BA"])
                     if cal_params else None)
            if full_cycle:
                sched = ThermalSchedule(
                    T_load_C=schedule.T_load_C,
                    T_process_C=step["temp_C"],
                    ramp_rate_C_per_min=schedule.ramp_rate_C_per_min,
                    hold_time_min=step["time_min"],
                    cool_rate_C_per_min=schedule.cool_rate_C_per_min,
                    T_unload_C=schedule.T_unload_C,
                )
                cycle = simulate_oxidation_cycle(
                    sched, step["ox_type"], orientation,
                    current_A, model,
                    doped_enhancement=doped,
                    steam_fraction=step["steam_frac"],
                )
                from src.engines.oxidation.deal_grove import rate_constants, OxidationResult
                B, BA = rate_constants(step["temp_C"], step["ox_type"], orientation,
                                       params=p_cal, doped_enhancement=doped,
                                       steam_fraction=step["steam_frac"])
                A = B / BA
                result = OxidationResult(
                    thickness_A=float(cycle.oxide_thickness_A[-1]),
                    thickness_nm=float(cycle.oxide_thickness_A[-1]) / 10.0,
                    B=B, BA=BA, A=A, tau=0.0,
                    model=model,
                    time_points_hr=cycle.time_min / 60.0,
                    thickness_profile_A=cycle.oxide_thickness_A,
                )
            else:
                result = oxide_thickness(
                    step["temp_C"], t_hr, step["ox_type"],
                    orientation, current_A, model,
                    doped_enhancement=doped,
                    poly_grain_size_nm=grain,
                    time_profile=True,
                    n_time_points=n_time_pts,
                    steam_fraction=step["steam_frac"],
                    params=p_cal,
                )
            results.append({"step": step, "result": result, "init_A": current_A})
            current_A = result.thickness_A
            progress_cb(i)
        return results

    @staticmethod
    def _calc_boat_pure(steps, init_A, orientation, model, doped, grain,
                         tc_unc, geometry, setpoint, n_time_pts,
                         progress_cb, cxl, cal_params=None):
        """
        Pure-Python boat uniformity calculation (no Qt).

        Models the temperature gradient across the boat (delta_T below).
        Gas-phase oxidant depletion is deliberately NOT modeled here: per
        PROMPT_ENGINEERING.md §7.3, a mass-balance analysis at actual
        MRL-906HT flow rates (>1000 sccm, 50+ wafers) found cumulative
        depletion ≈0.03% — negligible next to the temperature-driven term,
        not worth the added complexity.
        """
        positions_mm, center_temps_C = temperature_profile_boat(geometry, setpoint)
        mid = len(center_temps_C) // 2
        T_center_nominal = center_temps_C[mid]
        delta_T = center_temps_C - T_center_nominal
        n = len(positions_mm)
        ox_A  = np.zeros(n)
        ox_lo = np.zeros(n)
        ox_hi = np.zeros(n)

        for i in range(n):
            cxl()
            dT = delta_T[i]
            for arr, sign in [(ox_A, 0.0), (ox_lo, -tc_unc), (ox_hi, +tc_unc)]:
                cur = init_A
                for step in steps:
                    T_slot = step["temp_C"] + dT + sign
                    t_hr   = step["time_min"] / 60.0
                    p_cal  = (make_cal_params(step, orientation,
                                             cal_params["f_B"], cal_params["f_BA"])
                              if cal_params else None)
                    r = oxide_thickness(
                        T_slot, t_hr, step["ox_type"],
                        orientation, cur, model,
                        doped_enhancement=doped,
                        poly_grain_size_nm=grain,
                        n_time_points=n_time_pts,
                        steam_fraction=step["steam_frac"],
                        params=p_cal,
                    )
                    cur = r.thickness_A
                arr[i] = cur
            progress_cb(i, n)

        return positions_mm, center_temps_C, ox_A, ox_lo, ox_hi

    def _on_result(self, r: dict):
        step_results = r["step_results"]
        self._last_result = step_results[-1]["result"]
        self._last_step_results = step_results
        self._last_init_A = r["init_A"]

        self._update_summary_multistep(step_results, r["init_A"])
        self._plot_multistep(step_results, r["init_A"])

        if r["do_uniformity"] and r["ox_A"] is not None:
            self._plot_boat_uniformity(
                r["positions_mm"], r["temps_C"],
                r["ox_A"], r["ox_lo"], r["ox_hi"])

        last_step = r["steps"][-1]
        final_A   = step_results[-1]["result"].thickness_A
        self._plot_sample(
            last_step["temp_C"], last_step["time_min"] / 60.0,
            last_step["ox_type"], r["orientation"],
            init_A_cumulative=final_A - (step_results[-1]["result"].thickness_A
                                          - step_results[-1]["init_A"]),
            model=r["model"],
            steam_frac=last_step["steam_frac"],
        )
        self._build_wafer_map_core(r)
        self._plot_sensitivity(r["steps"], r["orientation"], r["model"],
                               r["init_A"])
        self.result_ready.emit(self._last_result)
        self._maybe_autosave()

    def _on_error(self, msg: str):
        self.warn_label.setText(f"Error: {msg}")

    def _on_cancelled(self):
        self.warn_label.setText("Calculation cancelled.")

    def _on_worker_done(self):
        try:
            self.calc_btn.clicked.disconnect()
        except TypeError:
            pass
        self.calc_btn.setText("Calculate")
        self.calc_btn.clicked.connect(self.run_calculation)
        self.computation_finished.emit()

    def cancel_calculation(self):
        if self._worker and self._worker.isRunning():
            self._worker.request_cancel()

    # ------------------------------------------------------------------
    # Plots
    # ------------------------------------------------------------------

    def _plot_multistep(self, step_results: list[dict], init_A: float):
        """Cumulative thickness-vs-time plot with per-step coloring."""
        ax = self.ax1
        ax.clear()
        ax.set_facecolor(COLORS["bg_card"])
        self.fig1.set_facecolor(COLORS["bg_secondary"])

        t_offset_min = 0.0
        prev_thick = init_A

        for i, sr in enumerate(step_results):
            step = sr["step"]
            result = sr["result"]
            color = _STEP_PALETTE[i % len(_STEP_PALETTE)]
            atm_label = step["atmosphere"]
            T_C = step["temp_C"]
            t_min = step["time_min"]

            if result.time_points_hr is not None and result.thickness_profile_A is not None:
                t_global = result.time_points_hr * 60.0 + t_offset_min
                ax.plot(t_global, result.thickness_profile_A,
                        color=color, linewidth=2,
                        label=f"Step {i+1}: {atm_label} {T_C:.0f}°C")

                # Mark step endpoint
                ax.plot(t_global[-1], result.thickness_A,
                        "o", color=color, markersize=6, zorder=5)
                ax.annotate(
                    f"{result.thickness_A:.0f} Å",
                    (t_global[-1], result.thickness_A),
                    xytext=(4, 4), textcoords="offset points",
                    color=color, fontsize=8,
                )
            else:
                # No profile — draw a line from step start to end
                t_vals = [t_offset_min, t_offset_min + t_min]
                # Quick approximation: dense interior sampling for a smooth curve
                _t_int = np.linspace(0, step["time_min"] / 60.0, 60)
                _thick = np.array([
                    oxide_thickness(
                        T_C, t, step["ox_type"],
                        self.orient_combo.currentData() or CrystalOrientation.SI_100,
                        sr["init_A"],
                        self.model_combo.currentData() or OxidationModel.DEAL_GROVE,
                        steam_fraction=step["steam_frac"],
                    ).thickness_A
                    for t in _t_int
                ])
                ax.plot(_t_int * 60 + t_offset_min, _thick,
                        color=color, linewidth=2,
                        label=f"Step {i+1}: {atm_label} {T_C:.0f}°C")

            # Step boundary vertical line
            if i < len(step_results) - 1:
                ax.axvline(t_offset_min + t_min,
                           color=COLORS["border"], linewidth=0.8, linestyle=":", alpha=0.7)

            t_offset_min += t_min
            prev_thick = result.thickness_A

        # Initial oxide line
        if init_A > 0:
            ax.axhline(init_A, color=COLORS["text_secondary"],
                       linestyle=":", linewidth=0.8, alpha=0.5, label=f"Initial: {init_A:.0f} Å")

        final_A = step_results[-1]["result"].thickness_A
        ax.axhline(final_A, color=COLORS["accent_green"],
                   linestyle="--", alpha=0.6, linewidth=1.0,
                   label=f"Final: {final_A:.0f} Å ({final_A/10:.1f} nm)")

        n_steps = len(step_results)
        total_min = sum(sr["step"]["time_min"] for sr in step_results)
        ax.set_xlabel("Cumulative time (min)", color=COLORS["text_secondary"])
        ax.set_ylabel(r"Oxide Thickness ($\AA$)", color=COLORS["text_secondary"])
        ax.set_title(
            fr"{n_steps}-Step Process  |  Total time: {total_min:.0f} min  "
            fr"|  Final: {final_A:.1f} Å",
            color=COLORS["text_primary"], fontsize=9,
        )
        ax.tick_params(colors=COLORS["text_secondary"])
        ax.legend(fontsize=8, facecolor=COLORS["bg_card"],
                  labelcolor=COLORS["text_primary"], loc="upper left").set_draggable(True)
        ax.minorticks_on()
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        self.fig1.tight_layout()
        self.canvas1.draw()
        if self._mtrack1:
            self.canvas1.mpl_disconnect(self._mtrack1)
        self._mtrack1 = attach_mouse_tracker(self.canvas1, ax)

    def _plot_boat_uniformity(
        self,
        positions_mm: np.ndarray,
        temps_C: np.ndarray,
        ox_A: np.ndarray,
        ox_lo: np.ndarray,
        ox_hi: np.ndarray,
    ):
        """
        Face-view uniformity plot.

        Top subplot: each sample drawn as a circle (vertical wafer) or rectangle
        (flat piece on tray), filled with its SiO₂ interference color and
        annotated with the predicted oxide thickness in Å.

        Bottom subplot: furnace temperature profile along the boat axis with
        ±TC-uncertainty shading.
        """
        from matplotlib.gridspec import GridSpec
        from matplotlib.patches import Circle, Rectangle

        self.fig2.clf()
        self.fig2.set_facecolor(COLORS["bg_secondary"])

        n      = len(ox_A)
        tc_unc = self.tc_uncertainty_spin.value()
        is_piece = self.sample_type_combo.currentIndex() == 1

        # ---- Metrics ----
        mean_A   = float(np.mean(ox_A))
        std_A    = float(np.std(ox_A))
        ptv_A    = float(ox_A.max() - ox_A.min())
        nu_pct   = 100.0 * std_A / mean_A if mean_A > 0 else 0.0
        mid      = n // 2
        ctr_end  = float(ox_A[mid] - (ox_A[0] + ox_A[-1]) / 2.0)
        tc_band  = float((ox_hi - ox_lo).max() / 2) if tc_unc > 0 else 0.0

        # ---- Layout: face view (top) + temperature profile (bottom) ----
        gs = GridSpec(2, 1, figure=self.fig2,
                      height_ratios=[3, 1], hspace=0.42,
                      left=0.05, right=0.97, top=0.93, bottom=0.10)
        ax_top = self.fig2.add_subplot(gs[0])
        ax_bot = self.fig2.add_subplot(gs[1])
        self.ax2 = ax_top

        for ax in (ax_top, ax_bot):
            ax.set_facecolor(COLORS["bg_card"])
            ax.tick_params(colors=COLORS["text_secondary"])
            for sp in ax.spines.values():
                sp.set_color(COLORS["border"])

        # ---- Face view ----
        ax_top.set_xlim(0.5, n + 0.5)
        ax_top.set_ylim(-0.28, 1.42)
        ax_top.axis("off")

        # Adaptive sample size and font as boat grows
        R     = max(0.27, min(0.42, 9.0 / n))   # half-size in data units
        fsize = max(5.0,  min(8.5, 130.0 / n))  # annotation font size

        for k in range(n):
            x  = k + 1
            yc = 0.5

            # Map predicted thickness → SiO₂ interference color
            c_pos   = float(np.clip(ox_A[k] / _OXIDE_CMAP_MAX_A, 0.0, 1.0))
            face_c  = _OXIDE_COLORMAP(c_pos)
            bright  = 0.299 * face_c[0] + 0.587 * face_c[1] + 0.114 * face_c[2]
            txt_col = "black" if bright > 0.50 else "white"

            if not is_piece:
                patch = Circle((x, yc), R,
                               facecolor=face_c,
                               edgecolor=COLORS["border"],
                               linewidth=0.6, zorder=2)
            else:
                W_r = R * 1.55
                H_r = R * 1.15
                patch = Rectangle((x - W_r, yc - H_r), 2 * W_r, 2 * H_r,
                                  facecolor=face_c,
                                  edgecolor=COLORS["border"],
                                  linewidth=0.6, zorder=2)
            ax_top.add_patch(patch)

            # Å annotation inside the sample shape
            ax_top.text(x, yc, f"{ox_A[k]:.0f}",
                        ha="center", va="center",
                        fontsize=fsize, fontweight="bold",
                        color=txt_col, zorder=3)

            # Slot number below each sample
            ax_top.text(x, yc - R - 0.10, str(k + 1),
                        ha="center", va="top",
                        fontsize=max(4.0, fsize - 2.5),
                        color=COLORS["text_secondary"], zorder=3)

            # TC uncertainty bracket below the slot number (when tc_unc > 0)
            if tc_unc > 0:
                half_unc = (ox_hi[k] - ox_lo[k]) / 2.0
                # Vertical scale: map Å uncertainty to axis units
                ax_scale = 0.14 / max(ptv_A + 2.0 * tc_band, 1.0)
                by = yc - R - 0.21
                bh = half_unc * ax_scale
                ax_top.plot([x, x], [by - bh, by + bh],
                            color=COLORS["accent_orange"], linewidth=1.4, zorder=4)
                for ey in (by - bh, by + bh):
                    ax_top.plot([x - 0.05, x + 0.05], [ey, ey],
                                color=COLORS["accent_orange"], linewidth=1.0, zorder=4)

        # Gas flow arrow — right to left (tube entrance on right)
        arr_y = 1.30
        ax_top.annotate(
            "", xy=(0.6, arr_y), xytext=(n + 0.4, arr_y),
            arrowprops=dict(arrowstyle="-|>",
                            color=COLORS["text_secondary"],
                            lw=1.2, mutation_scale=11),
            annotation_clip=False, zorder=5,
        )
        ax_top.text((n + 1.0) / 2.0, arr_y + 0.05,
                    "← gas flow",
                    ha="center", va="bottom",
                    fontsize=7, color=COLORS["text_secondary"], zorder=5)

        # Unified two-line title — avoids fig.text() / ax.text() collisions above axes
        unit = "piece" if is_piece else "wafer"
        title_parts = [
            f"NU: {nu_pct:.3f}%",
            f"PtV: {ptv_A:.0f} Å",
            f"Ctr$-$End: {ctr_end:+.0f} Å",
        ]
        if tc_unc > 0:
            title_parts.append(fr"TC $\pm${tc_unc:.0f}$^\circ$C $\to$ $\pm${tc_band:.0f} Å")
            # PtV above is the *deterministic* (temperature-gradient) spread only —
            # add the TC calibration band so the headline number reflects the
            # realistic worst-case total an operator would actually see, not just
            # the idealized zero-calibration-error figure.
            title_parts.append(fr"Total incl. TC: $\pm${(ptv_A / 2.0 + tc_band):.0f} Å")
        subtitle = f"Mean {mean_A:.1f} Å  ·  1$\\sigma$ {std_A:.1f} Å  ·  {n} {unit}s"
        ax_top.set_title(
            subtitle + "\n" + "   |   ".join(title_parts),
            color=COLORS["text_primary"], fontsize=8.5, pad=4,
        )

        # ---- Temperature profile ----
        slot_nums = np.arange(1, n + 1)
        ax_bot.plot(slot_nums, temps_C,
                    color=COLORS["accent_red"], linewidth=1.5,
                    marker=".", markersize=3.5)
        if tc_unc > 0:
            ax_bot.fill_between(slot_nums,
                                temps_C - tc_unc, temps_C + tc_unc,
                                alpha=0.22, color=COLORS["accent_orange"],
                                label=f"±{tc_unc:.0f}°C TC band")
            ax_bot.legend(fontsize=7, facecolor=COLORS["bg_card"],
                          labelcolor=COLORS["text_primary"],
                          loc="lower center").set_draggable(True)
        ax_bot.set_xlabel("Slot #", color=COLORS["text_secondary"], fontsize=8)
        ax_bot.set_ylabel(r"$T$ ($^\circ$C)", color=COLORS["text_secondary"], fontsize=8)
        ax_bot.set_title("Furnace Temperature Profile",
                         color=COLORS["text_primary"], fontsize=8)
        ax_bot.set_xlim(0.5, n + 0.5)
        ax_bot.xaxis.set_minor_locator(ticker.AutoMinorLocator(5))
        ax_bot.yaxis.set_minor_locator(ticker.AutoMinorLocator(5))
        ax_bot.tick_params(labelsize=7)
        ax_bot.grid(True, which="major", alpha=0.22, color=COLORS["border"])
        ax_bot.grid(True, which="minor", alpha=0.07, color=COLORS["border"])

        self.canvas2.draw()
        if self._mtrack2:
            self.canvas2.mpl_disconnect(self._mtrack2)
        self._mtrack2 = attach_mouse_tracker(self.canvas2, ax_bot)

    def _plot_sample(
        self,
        T_C: float,
        t_hr: float,
        ox_type: OxidationType,
        orientation,
        init_A_cumulative: float,
        model,
        steam_frac: float,
    ):
        """Radial (wafer) or 1D sample (piece) uniformity plot."""
        ax = self.ax3
        ax.clear()
        ax.set_facecolor(COLORS["bg_card"])
        self.fig3.set_facecolor(COLORS["bg_secondary"])

        is_piece = self.sample_type_combo.currentIndex() == 1

        if is_piece:
            self._plot_piece_profile(
                ax, T_C, t_hr, ox_type, orientation,
                init_A_cumulative, model, steam_frac)
        else:
            self._plot_wafer_radial(
                ax, T_C, t_hr, ox_type, orientation,
                init_A_cumulative, model, steam_frac)

        self.fig3.tight_layout()
        self.canvas3.draw()
        if self._mtrack3:
            self.canvas3.mpl_disconnect(self._mtrack3)
        self._mtrack3 = attach_mouse_tracker(self.canvas3, self.ax3)

    def _plot_wafer_radial(self, ax, T_C, t_hr, ox_type, orientation,
                           init_A, model, steam_frac):
        diam_mm = self.wafer_diam_spin.value()
        n = 150
        r_mm = np.linspace(0, diam_mm / 2.0, n)
        # Parabolic edge cooling: ΔT_edge ≈ 8°C for 4" wafer
        dT_edge = 8.0 * (diam_mm / 100.0)**2
        T_r = T_C - dT_edge * (2.0 * r_mm / diam_mm)**2

        ox_A = np.array([
            oxide_thickness(T, t_hr, ox_type, orientation, init_A, model,
                            steam_fraction=steam_frac).thickness_A
            for T in T_r
        ])

        color = COLORS.get("ox_wet", "#4FA3E0") if ox_type == OxidationType.WET \
            else COLORS.get("accent_teal", "#2ABFBF") if ox_type == OxidationType.MIXED \
            else COLORS.get("ox_dry", "#E8A838")

        # Mirror the profile (−R to +R)
        ax.plot(np.concatenate([-r_mm[::-1], r_mm]),
                np.concatenate([ox_A[::-1], ox_A]),
                color=color, linewidth=2)
        ax.axhline(ox_A[0], color=COLORS["accent_green"], linestyle="--", alpha=0.7,
                   label=f"Center: {ox_A[0]:.1f} Å")

        nu = 100.0 * (ox_A[0] - ox_A[-1]) / ox_A[0] if ox_A[0] > 0 else 0
        ax.set_xlabel("Radius (mm)", color=COLORS["text_secondary"])
        ax.set_ylabel(r"Oxide Thickness ($\AA$)", color=COLORS["text_secondary"])
        ax.set_title(
            fr"Wafer Radial Uniformity ({diam_mm:.1f} mm ø)  |  "
            fr"Edge$-$Centre: {nu:.2f}%  |  $\Delta T_{{\mathrm{{edge}}}}$ $\approx$ {dT_edge:.1f}$^\circ$C",
            color=COLORS["text_primary"], fontsize=9,
        )
        ax.legend(fontsize=9, facecolor=COLORS["bg_card"],
                  labelcolor=COLORS["text_primary"]).set_draggable(True)
        ax.tick_params(colors=COLORS["text_secondary"])
        ax.minorticks_on()
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])

    def _plot_piece_profile(self, ax, T_C, t_hr, ox_type, orientation,
                            init_A, model, steam_frac):
        w_mm = self.piece_w_spin.value()
        l_mm = self.piece_l_spin.value()
        n = 150

        # --- Width (transverse to tube axis): parabolic edge cooling ---
        # Heat lost from piece edges to cooler tube-wall gas.  Same physics as
        # radial uniformity on a wafer.
        dT_edge = 5.0   # °C centre-to-edge for a ~15 mm piece
        x_w = np.linspace(0, w_mm / 2.0, n)
        dT_w = dT_edge * (2.0 * x_w / w_mm) ** 2
        ox_w = np.array([
            oxide_thickness(T_C - dT, t_hr, ox_type, orientation, init_A, model,
                            steam_fraction=steam_frac).thickness_A
            for dT in dT_w
        ])

        # --- Length (along tube axis): use actual furnace temperature gradient ---
        # The temperature variation along the piece's length is set by how the
        # furnace temperature profile varies at different z-positions, NOT by
        # simple edge cooling (which is the same physics as the width direction).
        # x_l goes from −l/2 to +l/2 (both sides from centre).
        x_l = np.linspace(-l_mm / 2.0, l_mm / 2.0, 2 * n - 1)
        try:
            z_tube, T_tube = temperature_profile_full_tube(
                self._furnace_geometry, self._furnace_setpoint)
            boat_ctr_z = (self._furnace_geometry.boat_start_mm
                          + (self._furnace_geometry.n_slots - 1)
                          * self._furnace_geometry.slot_pitch_mm / 2.0)
            z_along = boat_ctr_z + x_l
            T_along  = np.interp(z_along, z_tube, T_tube,
                                  left=float(T_tube[0]), right=float(T_tube[-1]))
            T_ctr    = float(np.interp(boat_ctr_z, z_tube, T_tube))
            dT_l = T_along - T_ctr   # can be positive or negative
            note = "(furnace profile)"
        except Exception:
            # Fallback: symmetric edge cooling if furnace data unavailable
            dT_l = dT_edge * (2.0 * x_l / l_mm) ** 2
            note = "(edge-cooling approx)"

        ox_l = np.array([
            oxide_thickness(T_C + dT, t_hr, ox_type, orientation, init_A, model,
                            steam_fraction=steam_frac).thickness_A
            for dT in dT_l
        ])

        color_w = COLORS.get("accent_teal", "#2ABFBF")
        color_l = COLORS.get("accent_orange", "#FB923C")

        ax.plot(np.concatenate([-x_w[::-1], x_w]),
                np.concatenate([ox_w[::-1], ox_w]),
                color=color_w, linewidth=2, label=f"Along width ({w_mm:.1f} mm)")
        ax.plot(x_l, ox_l,
                color=color_l, linewidth=2, linestyle="--",
                label=f"Along length ({l_mm:.1f} mm) {note}")

        nu_w = 100.0 * (ox_w[0] - ox_w[-1]) / ox_w[0] if ox_w[0] > 0 else 0
        ptv_l = ox_l.max() - ox_l.min()
        nu_l = 100.0 * ptv_l / ox_l.mean() if ox_l.mean() > 0 else 0
        ax.set_xlabel(r"Distance from centre (mm)", color=COLORS["text_secondary"])
        ax.set_ylabel(r"Oxide Thickness ($\AA$)", color=COLORS["text_secondary"])
        ax.set_title(
            fr"Piece Profile ({w_mm:.1f} $\times$ {l_mm:.1f} mm, flat on tray)  |  "
            fr"Width NU: {nu_w:.2f}%   Length PtV: {ptv_l:.0f} Å ({nu_l:.2f}%)",
            color=COLORS["text_primary"], fontsize=9,
        )
        ax.legend(fontsize=9, facecolor=COLORS["bg_card"],
                  labelcolor=COLORS["text_primary"]).set_draggable(True)
        ax.tick_params(colors=COLORS["text_secondary"])
        ax.minorticks_on()
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])

    # ------------------------------------------------------------------
    # Sensitivity tornado chart
    # ------------------------------------------------------------------

    def _plot_sensitivity(self, steps, orientation, model, init_A: float):
        """
        Tornado chart: perturb B, B/A, T, and P_H₂O each by ±20% (or ±5°C for T)
        and show the resulting ±Å change in final oxide thickness.

        B and B/A are perturbed by constructing a synthetic DealGroveParams whose
        pre-exponential gives the scaled value at each step's temperature. This
        approach works for all atmosphere types including MIXED.
        """
        from src.engines.oxidation.deal_grove import (
            DealGroveParams, rate_constants, K_B_EV
        )

        def _make_scaled_params(s: dict, scale_B: float, scale_BA: float) -> DealGroveParams:
            """Synthetic params that reproduce (B*scale_B, BA*scale_BA) at step temperature."""
            B0, BA0 = rate_constants(s["temp_C"], s["ox_type"], orientation,
                                     steam_fraction=s["steam_frac"])
            T_K = s["temp_C"] + 273.15
            # Back-calculate pre-exponentials for Ea=0 (flat Arrhenius),
            # so the scaled value holds exactly at s["temp_C"].
            return DealGroveParams(
                B_pre=B0 * scale_B,  B_Ea=0.0,
                BA_pre=BA0 * scale_BA, BA_Ea=0.0,
            )

        def _run(steps_mod) -> float:
            cur = init_A
            for s in steps_mod:
                cur = oxide_thickness(
                    s["temp_C"], s["time_min"] / 60.0,
                    s["ox_type"], orientation, cur, model,
                    steam_fraction=s["steam_frac"],
                    params=s.get("_params"),
                ).thickness_A
            return cur

        baseline = _run(steps)

        pct_B    = 0.20   # ±20% on rate constants
        pct_BA   = 0.20
        pct_ph2o = 0.20
        dT_C     = 5.0    # ±5°C on temperature

        # Build perturbation cases: (label, steps_with_perturbed_params)
        cases: list[tuple[str, list[dict]]] = []

        # ---- B perturbation ----
        for sign, tag in [(+1, "+20%"), (-1, "−20%")]:
            mods = [{**s, "_params": _make_scaled_params(s, 1 + sign * pct_B, 1.0)}
                    for s in steps]
            cases.append((fr"$B$ {tag}", mods))

        # ---- B/A perturbation ----
        for sign, tag in [(+1, "+20%"), (-1, "−20%")]:
            mods = [{**s, "_params": _make_scaled_params(s, 1.0, 1 + sign * pct_BA)}
                    for s in steps]
            cases.append((fr"$B/A$ {tag}", mods))

        # ---- Temperature perturbation ----
        for sign, tag in [(+1, f"+{dT_C:.0f}°C"), (-1, f"−{dT_C:.0f}°C")]:
            mods = [{**s, "temp_C": s["temp_C"] + sign * dT_C} for s in steps]
            cases.append((fr"$T$ {tag}", mods))

        # ---- P_H₂O perturbation (only if any wet step exists) ----
        has_wet = any(s["steam_frac"] > 0 for s in steps)
        if has_wet:
            from src.engines.oxidation.deal_grove import OxidationType as _OT
            for sign, tag in [(+1, "+20%"), (-1, "−20%")]:
                mods = []
                for s in steps:
                    new_frac = float(np.clip(s["steam_frac"] * (1 + sign * pct_ph2o), 0.0, 1.0))
                    ot = s["ox_type"]
                    if new_frac >= 0.999:
                        ot = _OT.WET
                    elif new_frac > 0:
                        ot = _OT.MIXED
                    mods.append({**s, "steam_frac": new_frac, "ox_type": ot})
                cases.append((fr"$P_{{H_2O}}$ {tag}", mods))

        labels = [c[0] for c in cases]
        deltas = [_run(c[1]) - baseline for c in cases]

        # Group pairs: B+, B−, BA+, BA−, T+, T−, [ph2o+, ph2o−]
        n_pairs = len(labels) // 2
        bar_labels  = []
        bar_lo      = []   # negative side (min of each pair)
        bar_hi      = []   # positive side (max of each pair)
        bar_centers = []
        for i in range(n_pairs):
            d0, d1 = deltas[2 * i], deltas[2 * i + 1]
            lo, hi = min(d0, d1), max(d0, d1)
            # Label: strip the ±tag; keep the parameter name only
            raw = labels[2 * i]
            # Extract just the parameter part (before the space+tag)
            param_lbl = raw.rsplit(" ", 1)[0]
            bar_labels.append(param_lbl)
            bar_lo.append(lo)
            bar_hi.append(hi)
            bar_centers.append((lo + hi) / 2.0)

        # Sort by total span (widest bar at top)
        spans   = [hi - lo for lo, hi in zip(bar_lo, bar_hi)]
        order   = sorted(range(n_pairs), key=lambda k: spans[k])
        bar_labels  = [bar_labels[k]  for k in order]
        bar_lo      = [bar_lo[k]      for k in order]
        bar_hi      = [bar_hi[k]      for k in order]
        bar_centers = [bar_centers[k] for k in order]

        # ---- Draw ----
        self.fig_sens.clf()
        self.fig_sens.set_facecolor(COLORS["bg_secondary"])
        ax = self.fig_sens.add_subplot(111)
        ax.set_facecolor(COLORS["bg_card"])
        for sp in ax.spines.values():
            sp.set_color(COLORS["border"])

        y = np.arange(n_pairs)
        h = 0.55

        col_pos = COLORS.get("accent_green",  "#4ADE80")
        col_neg = COLORS.get("accent_red",    "#F87171")
        col_neu = COLORS.get("accent_teal",   "#2ABFBF")

        for i, (lo, hi) in enumerate(zip(bar_lo, bar_hi)):
            left  = min(lo, 0)
            right = max(hi, 0)
            if hi >= 0 and lo >= 0:
                ax.barh(y[i], right - left, left=left, height=h,
                        color=col_pos, alpha=0.82, zorder=2)
            elif hi <= 0 and lo <= 0:
                ax.barh(y[i], right - left, left=left, height=h,
                        color=col_neg, alpha=0.82, zorder=2)
            else:
                # Straddles zero — two halves
                ax.barh(y[i], abs(lo), left=lo, height=h,
                        color=col_neg, alpha=0.82, zorder=2)
                ax.barh(y[i], abs(hi), left=0,  height=h,
                        color=col_pos, alpha=0.82, zorder=2)

            # Annotate ± values at bar tips
            fsize = 7.5
            if abs(hi) > 0.5:
                ax.text(hi + 0.01 * max(abs(hi), abs(lo), 1),
                        y[i], f"+{hi:.0f} Å",
                        va="center", ha="left", fontsize=fsize,
                        color=COLORS["text_secondary"])
            if abs(lo) > 0.5:
                ax.text(lo - 0.01 * max(abs(hi), abs(lo), 1),
                        y[i], f"{lo:.0f} Å",
                        va="center", ha="right", fontsize=fsize,
                        color=COLORS["text_secondary"])

        ax.set_yticks(y)
        ax.set_yticklabels(bar_labels, fontsize=9)
        ax.axvline(0, color=COLORS["border"], linewidth=1.0, zorder=3)
        ax.set_xlabel(r"$\Delta$ Oxide Thickness (Å) from baseline",
                      color=COLORS["text_secondary"], fontsize=9)
        ax.set_title(
            fr"Parameter Sensitivity  |  Baseline: {baseline:.0f} Å"
            "\n"
            fr"$B$, $B/A$, $P_{{H_2O}}$: ±20%  ·  $T$: ±{dT_C:.0f}°C",
            color=COLORS["text_primary"], fontsize=9,
        )
        ax.tick_params(colors=COLORS["text_secondary"], labelsize=8)
        ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(4))
        ax.grid(True, which="major", alpha=0.22, color=COLORS["border"], axis="x")
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"], axis="x")
        self.fig_sens.tight_layout(pad=1.3)
        self.canvas_sens.draw()

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------

    def _update_summary_multistep(self, step_results: list[dict], init_A: float):
        final_A = step_results[-1]["result"].thickness_A
        last_r = step_results[-1]["result"]

        cal_tag = ""
        if self._cal_params and self._cal_params.get("applied"):
            cal_tag = (f"  [CAL ×{self._cal_params['f_B']:.3f}/"
                       f"{self._cal_params['f_BA']:.3f}]")
        self.lbl_thickness.setText(
            f"{final_A:.1f} Å  ({final_A / 10:.2f} nm){cal_tag}")

        lines = []
        cur = init_A
        for i, sr in enumerate(step_results):
            step = sr["step"]
            r = sr["result"]
            delta = r.thickness_A - cur
            lines.append(
                f"Step {i+1} {step['atmosphere'][:3]} "
                f"{step['temp_C']:.0f}°C {step['time_min']:.0f}min → "
                f"+{delta:.0f} Å → {r.thickness_A:.0f} Å"
            )
            cur = r.thickness_A
        self.lbl_steps_detail.setText("\n".join(lines))

        self.lbl_B.setText(f"{last_r.B:.4f}")
        self.lbl_BA.setText(f"{last_r.BA:.4f}")
        self.lbl_A.setText(f"{last_r.A:.4f}")

    # ------------------------------------------------------------------
    # 2D Wafer Heatmap
    # ------------------------------------------------------------------

    def _build_wafer_map_core(self, r: dict):
        """Store per-slot data needed to generate 2D wafer maps without re-running."""
        if r["positions_mm"] is not None:
            positions_mm = r["positions_mm"]
            temps_C      = r["temps_C"]
            ox_A         = r["ox_A"]
        else:
            # No boat calc: single virtual slot at tube centre
            positions_mm = np.array([self._furnace_geometry.tube_length_mm / 2.0])
            temps_C      = np.array([float(r["steps"][-1]["temp_C"])])
            ox_A         = np.array([r["step_results"][-1]["result"].thickness_A])

        n_slots = len(positions_mm)
        self._wafer_map_core = dict(
            positions_mm = positions_mm,
            temps_C      = temps_C,
            ox_A         = ox_A,
            sens_A_per_C = float(r.get("sens_A_per_C", 100.0)),
            sample_type  = r["sample_type"],
            wafer_diam   = r["wafer_diam"],
            piece_w      = r["piece_w"],
            piece_l      = r["piece_l"],
            tube_id_mm   = self._furnace_geometry.tube_id_mm,
            tube_z_mm    = r.get("tube_z_mm"),
            tube_T_C     = r.get("tube_T_C"),
        )
        self.slot_slider.setMaximum(n_slots - 1)
        mid = n_slots // 2
        self.slot_slider.setValue(mid)
        self._plot_wafer_heatmap(mid)

    def _plot_wafer_heatmap(self, slot_idx: int = 0):
        """Redraw the 2D heatmap for the wafer at the given slot index."""
        if self._wafer_map_core is None:
            return

        from matplotlib.gridspec import GridSpec
        from matplotlib.patches import Circle, Rectangle

        d           = self._wafer_map_core
        n_slots     = len(d["positions_mm"])
        slot_idx    = max(0, min(int(slot_idx), n_slots - 1))
        T_slot      = float(d["temps_C"][slot_idx])
        ox_A_slot   = float(d["ox_A"][slot_idx])
        z_slot      = float(d["positions_mm"][slot_idx])
        sens        = float(d["sens_A_per_C"])
        sample_type = d["sample_type"]
        R_tube_mm   = d["tube_id_mm"] / 2.0

        edge_dT   = self.edge_dT_spin.value()
        conv_dT   = self.conv_dT_spin.value()
        show_temp = self.map_metric_combo.currentIndex() == 1

        n_grid = 60

        # ---- Build 2D temperature-deviation and mask arrays ----
        if sample_type == 0:  # vertical wafer (circle centered in tube)
            R_w  = d["wafer_diam"] / 2.0
            xi   = np.linspace(-R_w, R_w, n_grid)
            yi   = np.linspace(-R_w, R_w, n_grid)
            XX, YY = np.meshgrid(xi, yi)
            r2d  = np.sqrt(XX**2 + YY**2)
            mask = r2d <= R_w
            # Radial: center hottest (same sign convention as Radial/Sample tab)
            dT_r    = -edge_dT * (r2d / R_w)**2
            # Vertical convection: top slightly hotter (+y = up)
            dT_conv = conv_dT * (YY / R_w)
            dT_2d   = np.where(mask, dT_r + dT_conv, np.nan)

        else:  # flat piece on tray
            W, L = d["piece_w"], d["piece_l"]
            xi = np.linspace(-W / 2.0, W / 2.0, n_grid)
            yi = np.linspace(-L / 2.0, L / 2.0, n_grid)
            XX, YY = np.meshgrid(xi, yi)
            mask = np.ones((n_grid, n_grid), bool)
            # Transverse (x): edge cooling across piece width
            dT_trans = -edge_dT * (XX / (W / 2.0))**2
            # Along tube (y): interpolate furnace temperature profile
            if d["tube_z_mm"] is not None:
                z_along  = z_slot + YY
                T_along  = np.interp(z_along, d["tube_z_mm"], d["tube_T_C"],
                                      left=float(d["tube_T_C"][0]),
                                      right=float(d["tube_T_C"][-1]))
                dT_along = T_along - T_slot
            else:
                dT_along = np.zeros_like(XX)
            dT_2d = dT_trans + dT_along

        T_2d   = T_slot  + dT_2d
        ox_2d  = ox_A_slot + sens * dT_2d
        vals   = np.where(mask, T_2d if show_temp else ox_2d, np.nan)
        vals_flat = vals[~np.isnan(vals)]

        # ---- Redraw figure ----
        self.fig_wm.clf()
        self.fig_wm.set_facecolor(COLORS["bg_secondary"])
        gs  = GridSpec(1, 2, figure=self.fig_wm,
                       width_ratios=[3, 1.1],
                       wspace=0.38, left=0.08, right=0.93,
                       top=0.87, bottom=0.13)
        ax  = self.fig_wm.add_subplot(gs[0])   # heatmap
        atx = self.fig_wm.add_subplot(gs[1])   # tube cross-section

        for a in (ax, atx):
            a.set_facecolor(COLORS["bg_card"])
            a.tick_params(colors=COLORS["text_secondary"])
            for spine in a.spines.values():
                spine.set_color(COLORS["border"])

        # ---- Heatmap ----
        vmin = float(np.nanmin(vals)) if len(vals_flat) else 0.0
        vmax = float(np.nanmax(vals)) if len(vals_flat) else 1.0

        if show_temp:
            # Temperature: inferno reads hot=bright which is intuitive
            cmap_use  = "inferno"
            vmin_plot = vmin
            vmax_plot = vmax
        else:
            # Oxide: slice the interference-color colormap so the nominal
            # thickness sits at the correct interference color and small
            # uniformity variations are exaggerated for contrast.
            sigma_v  = float(np.nanstd(vals_flat)) if len(vals_flat) > 1 else 1.0
            mean_v   = float(np.nanmean(vals_flat)) if len(vals_flat) else ox_A_slot
            # How much of the colormap to show (p_half × 2 = fraction of full span).
            # We use 20× actual sigma or ≥ 8 % of the full span.
            p_half = np.clip(sigma_v * 20.0 / _OXIDE_CMAP_MAX_A, 0.08, 0.40)
            p_ctr  = np.clip(mean_v / _OXIDE_CMAP_MAX_A, p_half, 1.0 - p_half)
            # Build a sub-colormap from that slice so the correct interference
            # color is centred in the displayed range.
            n_sl = 64
            positions  = np.linspace(p_ctr - p_half, p_ctr + p_half, n_sl)
            positions  = np.clip(positions, 0.0, 1.0)
            slice_cols = [_OXIDE_COLORMAP(p) for p in positions]
            from matplotlib.colors import LinearSegmentedColormap
            cmap_use  = LinearSegmentedColormap.from_list("oxide_slice", slice_cols)
            vmin_plot = max(0.0, mean_v - p_half * _OXIDE_CMAP_MAX_A)
            vmax_plot =          mean_v + p_half * _OXIDE_CMAP_MAX_A

        im = ax.pcolormesh(XX, YY, vals, cmap=cmap_use,
                           vmin=vmin_plot, vmax=vmax_plot, shading="gouraud")
        if vmax > vmin + 1e-6:
            levels = np.linspace(vmin, vmax, 8)[1:-1]
            ax.contour(XX, YY, vals, levels=levels,
                       colors="white", linewidths=0.55, alpha=0.50)

        if sample_type == 0:  # circular wafer
            R_w = d["wafer_diam"] / 2.0
            theta_w = np.linspace(0, 2 * np.pi, 300)
            ax.plot(R_w * np.cos(theta_w), R_w * np.sin(theta_w),
                    color="white", linewidth=1.2, linestyle="--", alpha=0.8)
            # Primary flat (orientation notch) at bottom
            flat_hw = R_w * 0.5
            ax.plot([-flat_hw, flat_hw], [-R_w, -R_w],
                    color="white", linewidth=2.8, alpha=0.9, solid_capstyle="round")
            ax.text(0, -R_w * 1.10, "⊥ primary flat",
                    ha="center", va="top", fontsize=7,
                    color=COLORS["text_secondary"])
            ax.set_aspect("equal")
            ax.set_xlabel("x — horizontal (mm)",
                          color=COLORS["text_secondary"], fontsize=9)
            ax.set_ylabel("y — vertical (mm)",
                          color=COLORS["text_secondary"], fontsize=9)
        else:  # rectangular piece
            W, L = d["piece_w"], d["piece_l"]
            rect = Rectangle((-W / 2, -L / 2), W, L,
                             fill=False, edgecolor="white",
                             linewidth=1.2, linestyle="--", alpha=0.8)
            ax.add_patch(rect)
            ax.set_aspect("equal")
            ax.set_xlabel("width — transverse to tube (mm)",
                          color=COLORS["text_secondary"], fontsize=9)
            ax.set_ylabel("length — along tube axis (mm)",
                          color=COLORS["text_secondary"], fontsize=9)

        cbar = self.fig_wm.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
        if show_temp:
            cbar.set_label(r"Temperature ($^\circ$C)", color=COLORS["text_secondary"], fontsize=9)
        else:
            cbar.set_label(r"Oxide thickness ($\AA$)", color=COLORS["text_secondary"], fontsize=9)
        cbar.ax.tick_params(colors=COLORS["text_secondary"])

        # Title with statistics
        unit_str = r"$^\circ$C" if show_temp else r"Å"
        if len(vals_flat) > 0:
            mean_v  = float(np.mean(vals_flat))
            sigma_v = float(np.std(vals_flat))
            nu_pct  = 100.0 * sigma_v / mean_v if mean_v > 0 else 0.0
            title = (
                fr"Slot {slot_idx + 1}/{n_slots}  |  z = {z_slot:.0f} mm  |  "
                fr"$T_{{\mathrm{{ctr}}}}$ = {T_slot:.1f}$^\circ$C  |  "
                fr"{'$T$' if show_temp else 'Ox'}: {mean_v:.1f} ± {sigma_v:.2f} {unit_str}  |  "
                fr"NU = {nu_pct:.3f}%"
            )
        else:
            title = fr"Slot {slot_idx + 1}/{n_slots}  |  z = {z_slot:.0f} mm"
        ax.set_title(title, color=COLORS["text_primary"], fontsize=8.5)

        # Update slot label
        self.slot_label.setText(
            f"Slot {slot_idx + 1}/{n_slots}   z = {z_slot:.0f} mm   "
            f"T = {T_slot:.1f}°C   Ox = {ox_A_slot:.0f} Å"
        )

        # ---- Tube cross-section diagram ----
        theta_t = np.linspace(0, 2 * np.pi, 300)
        cos_t   = np.cos(theta_t)
        sin_t   = np.sin(theta_t)

        # Tube interior fill + wall ring
        atx.fill(R_tube_mm * cos_t, R_tube_mm * sin_t,
                  color="#1e1e2e", alpha=0.7, zorder=1)
        atx.plot(R_tube_mm * cos_t, R_tube_mm * sin_t,
                  color=COLORS.get("border", "#444"), linewidth=2.5, zorder=2)

        if sample_type == 0:  # vertical wafer circle inside tube
            R_w = d["wafer_diam"] / 2.0
            wafer_p = Circle((0.0, 0.0), R_w,
                              facecolor=COLORS.get("accent_blue", "#4FA3E0"),
                              edgecolor="white", linewidth=0.8,
                              alpha=0.85, zorder=3)
            atx.add_patch(wafer_p)
            atx.text(0, 0, f"⌀{d['wafer_diam']:.0f}mm\nvertical",
                      ha="center", va="center", fontsize=7.5,
                      color="white", fontweight="bold")
            # Primary flat mark (arc at bottom)
            flat_ang = np.radians(np.linspace(246, 294, 40))
            atx.plot(R_w * np.cos(flat_ang), R_w * np.sin(flat_ang),
                      color="white", linewidth=3, zorder=4, solid_capstyle="round")
            atx.text(0, -R_w * 1.18, "primary flat",
                      ha="center", fontsize=6, color=COLORS["text_secondary"])
            # Natural convection arrow (hot gas up on right side of wafer)
            if conv_dT > 0.05:
                atx.annotate(
                    "", xy=(R_tube_mm * 0.72, R_tube_mm * 0.68),
                    xytext=(R_tube_mm * 0.72, -R_tube_mm * 0.68),
                    arrowprops=dict(arrowstyle="-|>",
                                    color=COLORS.get("accent_red", "#CF6679"),
                                    lw=1.3),
                )
                atx.text(R_tube_mm * 0.80, 0.0,
                          f"+{conv_dT:.1f}°C\nhot↑",
                          ha="left", va="center", fontsize=6.5,
                          color=COLORS.get("accent_red", "#CF6679"))
            # Radial gradient annotation
            if edge_dT > 0.1:
                atx.annotate(
                    "", xy=(R_w * 0.96, 0.0), xytext=(0.0, 0.0),
                    arrowprops=dict(arrowstyle="-|>",
                                    color=COLORS.get("accent_orange", "#E8A838"),
                                    lw=1.0),
                )
                atx.text(R_w * 0.50, R_tube_mm * 0.10,
                          f"−{edge_dT:.1f}°C",
                          ha="center", va="bottom", fontsize=6,
                          color=COLORS.get("accent_orange", "#E8A838"))

        else:  # flat piece on tray (rectangle at tube bottom)
            W = d["piece_w"]
            piece_y = -R_tube_mm + 0.5
            piece_h = max(3.0, R_tube_mm * 0.08)
            pr = Rectangle((-W / 2.0, piece_y), W, piece_h,
                            facecolor=COLORS.get("accent_orange", "#E8A838"),
                            edgecolor="white", linewidth=0.8,
                            alpha=0.85, zorder=3)
            atx.add_patch(pr)
            # Tray floor
            atx.axhline(-R_tube_mm, color=COLORS["text_secondary"],
                         linewidth=1.5, linestyle="--", alpha=0.5, zorder=2)
            atx.text(0, -R_tube_mm - R_tube_mm * 0.08, "tray floor",
                      ha="center", va="top", fontsize=6,
                      color=COLORS["text_secondary"])
            atx.text(0, piece_y + piece_h / 2,
                      f"{W:.0f}mm\npiece",
                      ha="center", va="center", fontsize=7,
                      color="white", fontweight="bold")
            # Edge-cooling arrow
            if edge_dT > 0.1:
                atx.annotate(
                    "", xy=(W / 2.0, piece_y + piece_h * 0.5),
                    xytext=(0.0, piece_y + piece_h * 0.5),
                    arrowprops=dict(arrowstyle="-|>",
                                    color=COLORS.get("accent_orange", "#E8A838"),
                                    lw=1.0),
                )
                atx.text(W * 0.28, piece_y + piece_h * 1.6,
                          f"−{edge_dT:.1f}°C",
                          ha="center", fontsize=6.5,
                          color=COLORS.get("accent_orange", "#E8A838"))

        # Gas flow — looking into the tube (z into screen ⊙)
        atx.text(R_tube_mm * 0.88, R_tube_mm * 0.90,
                  "⊙ gas →z", ha="right", va="top",
                  fontsize=6.5, color=COLORS["text_secondary"])
        atx.text(0, R_tube_mm * 1.05,
                  f"i.d. = {d['tube_id_mm']:.0f} mm",
                  ha="center", va="bottom", fontsize=6.5,
                  color=COLORS["text_secondary"])

        atx.set_aspect("equal")
        atx.set_xlim(-R_tube_mm * 1.2, R_tube_mm * 1.2)
        atx.set_ylim(-R_tube_mm * 1.38, R_tube_mm * 1.18)
        atx.set_title("Cross-section\n(view along tube axis)",
                       color=COLORS["text_primary"], fontsize=8)
        atx.set_xlabel("horizontal (mm)",
                        color=COLORS["text_secondary"], fontsize=8)
        atx.set_ylabel("vertical (mm)",
                        color=COLORS["text_secondary"], fontsize=8)
        ax.minorticks_on()

        self.canvas_wm.draw()
        if self._mtrackwm:
            self.canvas_wm.mpl_disconnect(self._mtrackwm)
        self._mtrackwm = attach_mouse_tracker(self.canvas_wm, ax)
