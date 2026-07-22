"""
Experiment Designer Panel.

Helps students design oxidation and diffusion experiments by:
  - Inverse design: given a target, find T / t / atmosphere
  - Process window: 2D contour maps (T×t, steam×T, predep-t×drive-in-t)
  - Arrhenius display: B and B/A vs 1000/T with activation energy annotation
  - Time-to-target curve: t(T) for a fixed target at any temperature
  - Recipe cards: 3 candidates (fast / standard / conservative) with NU%, badges, and
    measurement tool guidance
  - Sensitivity: d(result)/dT at current operating point

Physics references:
  [1] Deal & Grove (1965) J. Appl. Phys. 36, 3770
  [2] Plummer, Deal & Griffin (2000) Silicon VLSI Technology, Table 3-1
"""
from __future__ import annotations

import numpy as np
from dataclasses import dataclass, field
from typing import Optional
import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout,
    QGroupBox, QLabel, QComboBox, QDoubleSpinBox, QSpinBox,
    QPushButton, QCheckBox, QSplitter, QScrollArea, QTabWidget,
    QTextEdit, QFrame,
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont

from src.engines.oxidation.deal_grove import (
    OxidationType, CrystalOrientation, OxidationModel,
    oxide_thickness, rate_constants, DEAL_GROVE_LIBRARY, process_window_row,
)
from src.engines.diffusion.diffusion_engine import (
    DopantType, DiffusionModel, diffuse, solid_solubility,
)
from src.engines.diffusion.source_model import (
    SourceType, BoatGeometry, surface_concentration,
)
from src.engines.furnace.temperature_profile import (
    FurnaceGeometry, FurnaceSetpoint, temperature_profile_boat,
)
from src.engines.furnace.flow_model import FlowConfig
from src.engines.simulation.uniformity import oxidation_uniformity
from src.ui.theme import COLORS
from src.ui.accuracy_settings import AccuracyWidget, AccuracyConfig
from src.ui.calc_worker import CalcWorker

# ---------------------------------------------------------------------------
# TCR Standard Operating Procedures (reference library)
# ---------------------------------------------------------------------------
TCR_SOPS = [
    {"name": "TCR Field Oxide (300 nm wet)",
     "type": "oxidation", "temp_C": 1000, "time_min": 120,
     "atmosphere": "Wet (Steam)", "target_A": 3000,
     "note": "Standard 300 nm field oxide for isolation / mask."},
    {"name": "TCR Thin Oxide (~50 nm dry)",
     "type": "oxidation", "temp_C": 900, "time_min": 30,
     "atmosphere": "Dry O₂", "target_A": 500,
     "note": "Thin gate-quality oxide. Use Massoud model for accuracy."},
    {"name": "TCR P-doping Predep",
     "type": "predep", "temp_C": 900, "time_min": 30,
     "source": "PH-1000N", "dopant": "Phosphorus (n-type)"},
    {"name": "TCR P-doping Drive-In",
     "type": "drivein", "temp_C": 1000, "time_min": 60,
     "atmosphere": "Wet (Steam)",
     "note": "1000 °C 60 min wet drive-in gives R_sh ≈ 4–6 Ω/sq at x_j ≈ 1.5 μm."},
    {"name": "TCR B-doping Predep",
     "type": "predep", "temp_C": 950, "time_min": 20,
     "source": "BN-975", "dopant": "Boron (p-type)"},
]

MEASUREMENT_GUIDE = {
    "oxide_thin":  "Rudolf Auto-EL IV ellipsometer (< 100 nm; most accurate for thin films)",
    "oxide_mid":   "Filmetrics F20 reflectometer (100–800 nm; 5-point map across wafer)",
    "oxide_thick": "Filmetrics F20 reflectometer (> 800 nm; confirm with stylus profilometer if > 2 μm)",
    "sheet_res":   "Keithley 4-point probe (4PP) — measure 5 points across wafer, report mean ± σ",
    "junction":    "SIMS depth profile for x_j < 0.5 μm; spreading resistance (SRP) for > 0.5 μm",
}


# ---------------------------------------------------------------------------
# Physics helpers
# ---------------------------------------------------------------------------

def _time_for_oxide_A(T_C: float, target_A: float,
                       ox_type: OxidationType,
                       orientation: CrystalOrientation = CrystalOrientation.SI_100,
                       init_A: float = 0.0,
                       steam_frac: float = 0.0) -> float:
    """
    Analytically invert Deal-Grove to find the hold time (minutes) needed
    to grow `target_A` Å of oxide at temperature `T_C`.

    From x² + Ax = B(t + τ)  →  t = (x_t² + A·x_t)/B - τ
    """
    B, BA = rate_constants(T_C, ox_type, orientation,
                           steam_fraction=steam_frac)
    A = B / BA        # μm
    x_i = init_A * 1e-4   # Å → μm
    x_t = target_A * 1e-4
    if x_t <= x_i:
        return 0.0
    tau = (x_i**2 + A * x_i) / B
    t_hr = (x_t**2 + A * x_t) / B - tau
    return max(t_hr * 60.0, 0.0)   # → minutes


def _sensitivity_dox_dT(T_C: float, t_min: float,
                          ox_type: OxidationType,
                          orientation: CrystalOrientation,
                          init_A: float = 0.0,
                          steam_frac: float = 0.0,
                          dT: float = 5.0) -> float:
    """d(thickness)/dT in Å/°C via central finite difference."""
    x_hi = oxide_thickness(T_C + dT, t_min / 60, ox_type, orientation,
                            init_A, steam_fraction=steam_frac).thickness_A
    x_lo = oxide_thickness(T_C - dT, t_min / 60, ox_type, orientation,
                            init_A, steam_fraction=steam_frac).thickness_A
    return (x_hi - x_lo) / (2.0 * dT)


def _nu_for_recipe(T_C: float, t_min: float,
                    ox_type: OxidationType,
                    orientation: CrystalOrientation,
                    init_A: float,
                    geometry: FurnaceGeometry,
                    setpoint: FurnaceSetpoint,
                    steam_frac: float = 0.0) -> float:
    """Compute boat non-uniformity % for a given recipe."""
    from dataclasses import replace as dc_replace
    # oxidation_uniformity doesn't support MIXED — use WET as upper-bound proxy
    eff_type = OxidationType.WET if ox_type == OxidationType.MIXED else ox_type
    sp = dc_replace(setpoint, zone_setpoints_C=[T_C, T_C, T_C])
    fc = FlowConfig(
        process_temp_C=T_C,
        steam_partial_pressure=(1.0 if eff_type == OxidationType.WET else 0.0),
        tube_id_mm=geometry.tube_id_mm,
        tube_length_mm=geometry.tube_length_mm,
    )
    try:
        uni = oxidation_uniformity(geometry, sp, t_min / 60.0,
                                    eff_type, fc, orientation, init_A)
        return uni.oxide_nu_pct
    except Exception:
        return float("nan")


def _check_sop_match(T_C: float, t_min: float, atmosphere: str,
                      process_type: str = "oxidation") -> Optional[str]:
    """Return SOP name if recipe closely matches a TCR standard process, else None."""
    for sop in TCR_SOPS:
        if sop["type"] != process_type:
            continue
        if (abs(sop.get("temp_C", 0) - T_C) <= 15 and
                abs(sop.get("time_min", 0) - t_min) <= 20 and
                sop.get("atmosphere", "") == atmosphere):
            return sop["name"]
    return None


def _measurement_guidance(thickness_A: float) -> str:
    if thickness_A < 100:
        return MEASUREMENT_GUIDE["oxide_thin"]
    elif thickness_A < 8000:
        return MEASUREMENT_GUIDE["oxide_mid"]
    else:
        return MEASUREMENT_GUIDE["oxide_thick"]


# ---------------------------------------------------------------------------
# Recipe dataclass
# ---------------------------------------------------------------------------

@dataclass
class RecipeCandidate:
    label: str
    temp_C: float
    time_min: float
    atmosphere: str
    steam_frac: float
    predicted_A: float
    nu_pct: float
    sop_badge: str = ""
    measurement: str = ""
    sensitivity_A_per_C: float = 0.0
    brief: str = ""
    full_html: str = ""


# ---------------------------------------------------------------------------
# Main Panel
# ---------------------------------------------------------------------------

class ExperimentDesignerPanel(QWidget):
    """Guided experiment design assistant for oxidation and diffusion."""

    recipe_selected      = pyqtSignal(dict)
    progress_updated     = pyqtSignal(int)
    computation_started  = pyqtSignal(str)
    computation_finished = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._geometry = FurnaceGeometry()
        self._setpoint = FurnaceSetpoint()
        self._flow_config = FlowConfig()
        self._candidates: list[RecipeCandidate] = []
        self._last_design_result: dict | None = None
        self._worker: CalcWorker | None = None
        self._build_ui()

    def update_furnace_config(self, geometry, setpoint, flow_config, *_):
        self._geometry = geometry
        self._setpoint = setpoint
        self._flow_config = flow_config

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # ── Left: inputs + recommendations ─────────────────────────────
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setMaximumWidth(400)
        left_w = QWidget()
        left_l = QVBoxLayout(left_w)
        left_l.setSpacing(8)
        left_scroll.setWidget(left_w)

        # Mode
        mode_box = QGroupBox("Design Mode")
        mf = QFormLayout(mode_box)
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["Oxidation", "Diffusion / Doping",
                                   "Full Process (Oxidation → Diffusion)"])
        mf.addRow("Process:", self.mode_combo)
        self.explain_combo = QComboBox()
        self.explain_combo.addItems(["Brief (one-line)", "Full (physics + references)"])
        mf.addRow("Explanation depth:", self.explain_combo)
        left_l.addWidget(mode_box)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)

        # ── Oxidation targets ──
        self._ox_box = QGroupBox("Oxidation Target")
        of = QFormLayout(self._ox_box)
        self.ox_target_spin = self._dspin(10, 50000, 3000, " Å", step=100, decimals=0)
        self.ox_target_spin.setToolTip("Target final oxide thickness")
        self.ox_atm_combo = QComboBox()
        self.ox_atm_combo.addItems(["Any (optimize)", "Dry O₂", "Wet (Steam)",
                                     "Mixed (Steam + O₂)"])
        self.ox_steam_spin = self._dspin(0, 100, 50, " %", step=5, decimals=0)
        self.ox_steam_spin.setToolTip("Steam mole fraction for Mixed atmosphere")
        self.ox_nu_spin = self._dspin(0.1, 20, 5, " %", step=0.5, decimals=1)
        self.ox_nu_spin.setToolTip("Maximum acceptable boat non-uniformity (σ/mean × 100)")
        self.ox_time_budget = self._dspin(5, 600, 240, " min", step=15, decimals=0)
        self.ox_time_budget.setToolTip("Maximum available furnace time (hold only)")
        self.ox_init_spin = self._dspin(0, 5000, 0, " Å", step=10, decimals=0)
        self.ox_init_spin.setToolTip("Pre-existing oxide before this process step")
        of.addRow("Target thickness:", self.ox_target_spin)
        of.addRow("Atmosphere:", self.ox_atm_combo)
        of.addRow("Steam fraction:", self.ox_steam_spin)
        of.addRow("Max NU% budget:", self.ox_nu_spin)
        of.addRow("Max time budget:", self.ox_time_budget)
        of.addRow("Initial oxide:", self.ox_init_spin)
        left_l.addWidget(self._ox_box)
        self.ox_atm_combo.currentIndexChanged.connect(self._on_atm_changed)
        self._on_atm_changed()

        # ── Diffusion targets ──
        self._diff_box = QGroupBox("Diffusion / Doping Target")
        df = QFormLayout(self._diff_box)
        self.diff_dopant_combo = QComboBox()
        for d in DopantType:
            self.diff_dopant_combo.addItem(d.value, d)
        self.diff_source_combo = QComboBox()
        for s in SourceType:
            self.diff_source_combo.addItem(s.value, s)
        self.diff_rsh_spin = self._dspin(1, 10000, 30, " Ω/sq", step=5, decimals=0)
        self.diff_rsh_spin.setToolTip("Target sheet resistance after drive-in")
        self.diff_xj_spin = self._dspin(0.05, 20, 1.5, " μm", step=0.1, decimals=2)
        self.diff_xj_spin.setToolTip("Target junction depth after drive-in")
        self.diff_lat_spin = self._dspin(0.1, 10, 1.0, " μm", step=0.1, decimals=1)
        self.diff_lat_spin.setToolTip("Maximum lateral diffusion (< 50% of min feature size)")
        self.diff_bg_spin = self._dspin(1e12, 1e17, 1e14, " cm⁻³", step=1e13, decimals=0)
        self.diff_bg_spin.setToolTip("Substrate background doping (from resistivity)")
        df.addRow("Dopant:", self.diff_dopant_combo)
        df.addRow("Source:", self.diff_source_combo)
        df.addRow("Target R_sh:", self.diff_rsh_spin)
        df.addRow("Target x_j:", self.diff_xj_spin)
        df.addRow("Max lateral:", self.diff_lat_spin)
        df.addRow("Background N:", self.diff_bg_spin)
        left_l.addWidget(self._diff_box)

        # ── Temperature constraints ──
        constr_box = QGroupBox("Temperature Constraints")
        cf = QFormLayout(constr_box)
        self.T_lo_spin = self._dspin(800, 1050, 900, " °C", step=25, decimals=0)
        self.T_lo_spin.setToolTip("Lower bound for temperature search")
        self.T_hi_spin = self._dspin(850, 1150, 1100, " °C", step=25, decimals=0)
        self.T_hi_spin.setToolTip("Upper bound for temperature search (TCR limit: 1100 °C)")
        self.orient_combo = QComboBox()
        for o in CrystalOrientation:
            self.orient_combo.addItem(o.value, o)
        cf.addRow("T min:", self.T_lo_spin)
        cf.addRow("T max:", self.T_hi_spin)
        cf.addRow("Orientation:", self.orient_combo)
        left_l.addWidget(constr_box)

        # Accuracy
        self._accuracy = AccuracyWidget()
        left_l.addWidget(self._accuracy)

        # Design button
        self.design_btn = QPushButton("Design Experiment")
        self.design_btn.setProperty("class", "primary")
        self.design_btn.clicked.connect(self.run_design)
        left_l.addWidget(self.design_btn)

        # Recommendations display
        rec_box = QGroupBox("Recommendations")
        rl = QVBoxLayout(rec_box)
        self.rec_text = QTextEdit()
        self.rec_text.setReadOnly(True)
        self.rec_text.setMinimumHeight(280)
        self.rec_text.setHtml("<i style='color:gray'>Click <b>Design Experiment</b> to generate recommendations.</i>")
        rl.addWidget(self.rec_text)
        left_l.addWidget(rec_box)
        left_l.addStretch()

        # ── Right: plots ────────────────────────────────────────────────
        right_w = QWidget()
        right_l = QVBoxLayout(right_w)
        self.plot_tabs = QTabWidget()

        # Tab 1: Process Window (T × t contour)
        self.fig_pw, self.ax_pw = plt.subplots(figsize=(6, 4.5),
                                                 facecolor=COLORS["bg_secondary"])
        self.canvas_pw = FigureCanvasQTAgg(self.fig_pw)

        # Tab 2: Arrhenius (B and B/A vs 1000/T)
        self.fig_arr, self.ax_arr = plt.subplots(figsize=(6, 4.5),
                                                   facecolor=COLORS["bg_secondary"])
        self.canvas_arr = FigureCanvasQTAgg(self.fig_arr)

        # Tab 3: Time-to-Target vs Temperature
        self.fig_tt, self.ax_tt = plt.subplots(figsize=(6, 4.5),
                                                 facecolor=COLORS["bg_secondary"])
        self.canvas_tt = FigureCanvasQTAgg(self.fig_tt)

        # Tab 4: Sensitivity (d thickness / dT)
        self.fig_sens, self.ax_sens = plt.subplots(figsize=(6, 4.5),
                                                     facecolor=COLORS["bg_secondary"])
        self.canvas_sens = FigureCanvasQTAgg(self.fig_sens)

        self.plot_tabs.addTab(self.canvas_pw,   "Process Window (T × t)")
        self.plot_tabs.addTab(self.canvas_arr,  "Arrhenius (B, B/A vs T)")
        self.plot_tabs.addTab(self.canvas_tt,   "Time-to-Target vs T")
        self.plot_tabs.addTab(self.canvas_sens, "Sensitivity (dOx/dT)")

        right_l.addWidget(self.plot_tabs)

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_w)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter)

        self._on_mode_changed()
        # Draw Arrhenius immediately — always useful
        self._plot_arrhenius()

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

    def _on_mode_changed(self):
        mode = self.mode_combo.currentIndex()
        self._ox_box.setVisible(mode != 1)
        self._diff_box.setVisible(mode >= 1)

    def _on_atm_changed(self):
        is_mixed = self.ox_atm_combo.currentIndex() == 3
        self.ox_steam_spin.setEnabled(is_mixed)

    # ------------------------------------------------------------------
    # Core design routine
    # ------------------------------------------------------------------

    def run_design(self):
        if self._worker and self._worker.isRunning():
            return
        params = self._gather_design_params()
        acc    = self._accuracy.get_config()

        def _fn(prog, cxl):
            return self._do_compute_design(params, acc, prog, cxl)

        self._worker = CalcWorker(_fn, parent=self)
        self._worker.progress_updated.connect(self.progress_updated)
        self._worker.result_ready.connect(self._on_design_result)
        self._worker.error_occurred.connect(self._on_design_error)
        self._worker.cancelled.connect(lambda: self.rec_text.setHtml(
            "<i style='color:gray'>Cancelled.</i>"))
        self._worker.finished.connect(self._on_design_done)

        self.design_btn.setText("■ Cancel")
        try:
            self.design_btn.clicked.disconnect()
        except TypeError:
            pass
        self.design_btn.clicked.connect(self.cancel_calculation)

        self.computation_started.emit("Experiment Designer…")
        self._worker.start()

    def _gather_design_params(self) -> dict:
        return dict(
            mode        = self.mode_combo.currentIndex(),
            target_A    = self.ox_target_spin.value(),
            nu_budget   = self.ox_nu_spin.value(),
            time_limit  = self.ox_time_budget.value(),
            init_A      = self.ox_init_spin.value(),
            atm_idx     = self.ox_atm_combo.currentIndex(),
            steam_frac  = self.ox_steam_spin.value() / 100.0,
            steam_pct   = self.ox_steam_spin.value(),
            T_lo        = self.T_lo_spin.value(),
            T_hi        = self.T_hi_spin.value(),
            ori         = self.orient_combo.currentData() or CrystalOrientation.SI_100,
            # diffusion
            target_Rsh  = self.diff_rsh_spin.value(),
            target_xj   = self.diff_xj_spin.value(),
            C_bg        = self.diff_bg_spin.value(),
            dopant      = self.diff_dopant_combo.currentData(),
            source      = self.diff_source_combo.currentData(),
            geometry    = self._geometry,
            setpoint    = self._setpoint,
        )

    def _do_compute_design(self, p: dict, acc: AccuracyConfig, prog, cxl) -> dict:
        """Runs in worker thread — returns all arrays needed for rendering + plots."""
        import os
        from concurrent.futures import ProcessPoolExecutor, as_completed

        result = {}
        n = acc.pw_grid

        if p["mode"] != 1:  # oxidation or both
            # Recipe candidates (fast: 9 combos at most)
            atm_idx = p["atm_idx"]
            if atm_idx == 0:
                atms = [("Dry O₂", OxidationType.DRY, 0.0),
                        ("Wet (Steam)", OxidationType.WET, 1.0),
                        ("Mixed 50% H₂O", OxidationType.MIXED, 0.5)]
            elif atm_idx == 1:
                atms = [("Dry O₂", OxidationType.DRY, 0.0)]
            elif atm_idx == 2:
                atms = [("Wet (Steam)", OxidationType.WET, 1.0)]
            else:
                atms = [(f"Mixed {p['steam_pct']:.0f}% H₂O",
                         OxidationType.MIXED, p["steam_frac"])]

            T_pts   = [p["T_lo"], (p["T_lo"] + p["T_hi"]) / 2, p["T_hi"]]
            T_labels = ["Conservative", "Standard", "Fast"]
            candidates: list[RecipeCandidate] = []
            n_combo = len(atms) * len(T_pts)
            combo_i = 0

            for atm_label, ox_type, sf in atms:
                for T, lbl in zip(T_pts, T_labels):
                    cxl()
                    t_min = _time_for_oxide_A(T, p["target_A"], ox_type,
                                               p["ori"], p["init_A"], sf)
                    if 0 < t_min <= p["time_limit"]:
                        pred_A = oxide_thickness(T, t_min / 60, ox_type,
                                                  p["ori"], p["init_A"],
                                                  steam_fraction=sf).thickness_A
                        nu = _nu_for_recipe(T, t_min, ox_type, p["ori"],
                                             p["init_A"], p["geometry"],
                                             p["setpoint"], sf)
                        if np.isnan(nu) or nu <= p["nu_budget"]:
                            sens  = _sensitivity_dox_dT(T, t_min, ox_type,
                                                          p["ori"], p["init_A"], sf)
                            badge = _check_sop_match(T, t_min, atm_label, "oxidation")
                            meas  = _measurement_guidance(pred_A)
                            cand  = RecipeCandidate(
                                label=f"{lbl} — {atm_label} at {T:.0f} °C",
                                temp_C=T, time_min=t_min, atmosphere=atm_label,
                                steam_frac=sf, predicted_A=pred_A, nu_pct=nu,
                                sop_badge=badge, measurement=meas,
                                sensitivity_A_per_C=sens,
                            )
                            candidates.append(cand)
                    combo_i += 1
                    prog(40 * combo_i / n_combo)

            candidates.sort(key=lambda c: c.time_min)
            result["candidates"] = candidates[:4]
            result["atms"] = atms
            result["params_ox"] = p

            # Process window grid (slow: N×N)
            sf_pw = (1.0 if atm_idx == 2 else
                     p["steam_frac"] if atm_idx == 3 else
                     0.0 if atm_idx == 1 else 1.0)
            ox_pw = (OxidationType.WET if atm_idx in (0, 2) else
                     OxidationType.MIXED if atm_idx == 3 else OxidationType.DRY)
            T_arr = np.linspace(p["T_lo"], p["T_hi"], n)
            t_arr = np.linspace(5, p["time_limit"], n)
            TT, tt = np.meshgrid(T_arr, t_arr)
            Z = np.empty((n, n))

            # classic_deal_grove() is pure analytic Python/NumPy and does not
            # release the GIL, so threads give no real speedup here — use a
            # process pool instead (worth the spawn overhead once n is large
            # enough; for small grids the serial loop is already instant).
            if n >= 40:
                try:
                    with ProcessPoolExecutor(max_workers=os.cpu_count() or 4) as ex:
                        futures = {
                            ex.submit(process_window_row, t_arr[row_i] / 60.0, T_arr,
                                      ox_pw, p["ori"], p["init_A"], sf_pw): row_i
                            for row_i in range(n)
                        }
                        done = 0
                        for fut in as_completed(futures):
                            cxl()
                            row_i = futures[fut]
                            Z[row_i, :] = fut.result()
                            done += 1
                            prog(40 + 55 * done / n)
                except Exception:
                    # Fall back to a serial loop if process-pool spawn fails for
                    # any reason (e.g. restricted/sandboxed environment).
                    for row_i in range(n):
                        cxl()
                        Z[row_i, :] = process_window_row(
                            t_arr[row_i] / 60.0, T_arr, ox_pw, p["ori"], p["init_A"], sf_pw)
                        prog(40 + 55 * (row_i + 1) / n)
            else:
                for row_i in range(n):
                    cxl()
                    Z[row_i, :] = process_window_row(
                        t_arr[row_i] / 60.0, T_arr, ox_pw, p["ori"], p["init_A"], sf_pw)
                    prog(40 + 55 * (row_i + 1) / n)

            result["Z"] = Z
            result["TT"] = TT
            result["tt"] = tt
            result["ox_pw"] = ox_pw
            result["sf_pw"] = sf_pw

            # Time-to-target arrays (fast)
            T_line = np.linspace(p["T_lo"], p["T_hi"], 60)
            tt_curves = {}
            for ot, sf_t in [(OxidationType.DRY, 0.0),
                              (OxidationType.WET, 1.0),
                              (OxidationType.MIXED, 0.5)]:
                cxl()
                tt_curves[ot.value] = np.array([
                    _time_for_oxide_A(T, p["target_A"], ot,
                                       p["ori"], p["init_A"], sf_t)
                    for T in T_line
                ])
            result["T_line"] = T_line
            result["tt_curves"] = tt_curves

        prog(100)
        return result

    def _on_design_result(self, r: dict):
        """Called on main thread after worker completes."""
        self._last_design_result = r
        if "candidates" in r:
            self._candidates = r["candidates"]
            p = r["params_ox"]
            # Fill explanations (fast, can run on main thread)
            for cand in self._candidates:
                ox_type = next(
                    (ot for lbl, ot, sf in r["atms"]
                     if lbl in cand.label or sf == cand.steam_frac), OxidationType.WET)
                self._fill_explanation(cand, p["target_A"], ox_type,
                                        p["ori"], cand.temp_C, cand.time_min,
                                        cand.steam_frac)
            self._render_recommendations_oxide()
            self._plot_process_window_oxide_precomputed(
                r["Z"], r["TT"], r["tt"], r["ox_pw"], r["sf_pw"],
                p["target_A"], p["T_lo"], p["T_hi"],
                r.get("candidates", []))
            self._plot_time_to_target_oxide_precomputed(
                r["T_line"], r["tt_curves"],
                p["target_A"], p["T_lo"], p["T_hi"],
                p["init_A"], p["time_limit"],
                r.get("candidates", []))
            self._plot_sensitivity_oxide(
                p["target_A"], p["ori"], p["T_lo"], p["T_hi"], p["init_A"])
            self._plot_arrhenius()

    def _on_design_error(self, msg: str):
        self.rec_text.setHtml(f"<b style='color:red'>Error: {msg}</b>")

    def _on_design_done(self):
        try:
            self.design_btn.clicked.disconnect()
        except TypeError:
            pass
        self.design_btn.setText("Design Experiment")
        self.design_btn.clicked.connect(self.run_design)
        self.computation_finished.emit()

    def cancel_calculation(self):
        if self._worker and self._worker.isRunning():
            self._worker.request_cancel()

    def export_data(self) -> dict | None:
        """Gather everything for File → Export Results… (manual export only —
        Designer has no auto-save checkbox; runs are exploratory by nature)."""
        r = self._last_design_result
        if r is None:
            return None

        summary = {}
        for i, c in enumerate(self._candidates[:4], start=1):
            summary[f"Candidate {i}"] = c.label
            summary[f"Candidate {i} — predicted (Å)"] = round(c.predicted_A, 1)
            summary[f"Candidate {i} — NU %"] = round(c.nu_pct, 2)

        data = {
            "candidates": [
                {
                    "label": c.label, "temp_C": c.temp_C, "time_min": c.time_min,
                    "atmosphere": c.atmosphere, "steam_frac": c.steam_frac,
                    "predicted_A": c.predicted_A, "nu_pct": c.nu_pct,
                    "sensitivity_A_per_C": c.sensitivity_A_per_C,
                }
                for c in self._candidates
            ],
            "process_window_Z": r.get("Z"),
            "process_window_T": r.get("TT"),
            "process_window_t": r.get("tt"),
        }
        p = r.get("params_ox", {})
        recipe = {
            "type": "experiment_design_oxidation",
            "target_A": p.get("target_A"),
            "nu_budget_pct": p.get("nu_budget"),
            "time_limit_min": p.get("time_limit"),
            "initial_oxide_A": p.get("init_A"),
            "T_lo_C": p.get("T_lo"), "T_hi_C": p.get("T_hi"),
            "orientation": p["ori"].value if p.get("ori") else None,
        }
        figures = {
            "process_window": self.fig_pw,
            "arrhenius": self.fig_arr,
            "time_to_target": self.fig_tt,
            "sensitivity": self.fig_sens,
        }
        return dict(summary=summary, data=data, recipe=recipe, figures=figures)

    # ------------------------------------------------------------------
    # Oxidation design (helpers — not called directly, used from worker result)
    # ------------------------------------------------------------------

    def _fill_explanation(self, c: RecipeCandidate, target_A: float,
                           ox_type: OxidationType, ori: CrystalOrientation,
                           T: float, t_min: float, sf: float):
        B, BA = rate_constants(T, ox_type, ori, steam_fraction=sf)
        A_um = B / BA
        brief = (
            f"{T:.0f} °C  ·  {t_min:.0f} min  ·  {c.atmosphere}  →  "
            f"{c.predicted_A:.0f} Å ({c.predicted_A/10:.1f} nm)  |  "
            f"NU = {c.nu_pct:.2f}%  |  dOx/dT = {c.sensitivity_A_per_C:+.1f} Å/°C"
        )
        full = (
            f"<b>Rate constants at {T:.0f} °C:</b><br>"
            f"B = {B:.4f} μm²/hr (parabolic, E<sub>a</sub> ="
            f" {1.23 if ox_type == OxidationType.DRY else 0.78:.2f} eV)<br>"
            f"B/A = {BA:.4f} μm/hr (linear, E<sub>a</sub> = 2.00 eV)<br>"
            f"A = B/(B/A) = {A_um*1e4:.1f} Å  →  regime crossover thickness<br><br>"
            f"<b>Sensitivity:</b> a ±1 °C TC error changes final thickness by "
            f"±{abs(c.sensitivity_A_per_C):.1f} Å ({100*abs(c.sensitivity_A_per_C)/max(c.predicted_A,1):.2f}%/°C)<br>"
            f"Boat NU = {c.nu_pct:.2f}%  (σ = {c.nu_pct/100*c.predicted_A:.0f} Å)<br><br>"
            f"<b>Reference:</b> Deal &amp; Grove (1965) J. Appl. Phys. 36, 3770 [Ref. 1]<br>"
            f"Rate constants: Plummer, Deal &amp; Griffin (2000) Table 3-1 [Ref. 2]"
        )
        c.brief = brief
        c.full_html = full

    def _render_recommendations_oxide(self):
        full_mode = self.explain_combo.currentIndex() == 1
        bg = COLORS.get("bg_card", "#1e1e2e")
        border = COLORS.get("border", "#333")
        accent = COLORS.get("accent_green", "#7AC74F")
        text   = COLORS.get("text_primary", "#cdd6f4")
        orange = COLORS.get("accent_orange", "#E8A838")
        teal   = COLORS.get("accent_teal", "#2ABFBF")

        html = f"<div style='color:{text}; font-family:Segoe UI,sans-serif; font-size:11px;'>"

        if not self._candidates:
            html += ("<b style='color:red'>No recipe found within your constraints.</b><br>"
                     "Try: increasing the time budget, relaxing NU%, or raising T_max.")
        else:
            html += f"<b>{len(self._candidates)} recipe(s) found:</b><br><br>"
            palette = [COLORS.get("accent_blue","#4FA3E0"),
                       accent, orange, teal]
            for i, c in enumerate(self._candidates):
                col = palette[i % len(palette)]
                html += (
                    f"<div style='border-left:4px solid {col}; "
                    f"background:{bg}; padding:8px; margin-bottom:8px; "
                    f"border-radius:4px;'>"
                    f"<b style='color:{col}'>{i+1}. {c.label}</b><br>"
                )
                if c.sop_badge:
                    html += (f"<span style='background:#2a4; color:white; "
                             f"padding:1px 5px; border-radius:3px; font-size:10px;'>"
                             f"✓ {c.sop_badge}</span><br>")
                if full_mode:
                    html += f"{c.full_html}<br>"
                else:
                    html += f"{c.brief}<br>"
                html += (f"<i style='color:{teal}'>Measure with: {c.measurement}</i>"
                         f"</div>")

        html += self._rate_table_html()
        html += "</div>"
        self.rec_text.setHtml(html)

    def _rate_table_html(self) -> str:
        ori = self.orient_combo.currentData() or CrystalOrientation.SI_100
        temps = [900, 950, 1000, 1050, 1100]
        teal = COLORS.get("accent_teal", "#2ABFBF")
        text = COLORS.get("text_secondary", "#a6adc8")

        rows = ""
        for T in temps:
            B_d, BA_d = rate_constants(T, OxidationType.DRY, ori)
            B_w, BA_w = rate_constants(T, OxidationType.WET, ori)
            rows += (f"<tr><td>{T}</td>"
                     f"<td>{B_d:.4f}</td><td>{BA_d:.3f}</td>"
                     f"<td>{B_w:.3f}</td><td>{BA_w:.2f}</td></tr>")

        return (
            f"<br><b style='color:{teal}'>Rate Constants — {ori.value} Si:</b><br>"
            f"<table style='color:{text}; font-size:10px; border-collapse:collapse;'>"
            f"<tr style='border-bottom:1px solid {teal};'>"
            f"<th>T (°C)</th><th>B_dry</th><th>B/A_dry</th>"
            f"<th>B_wet</th><th>B/A_wet</th></tr>"
            + rows +
            f"</table>"
            f"<i style='color:{text}; font-size:9px;'>Units: B in μm²/hr, B/A in μm/hr</i><br>"
        )

    # ------------------------------------------------------------------
    # Diffusion design
    # ------------------------------------------------------------------

    def _design_diffusion(self):
        from scipy.optimize import brentq

        target_Rsh = self.diff_rsh_spin.value()
        target_xj  = self.diff_xj_spin.value()
        C_bg       = self.diff_bg_spin.value()
        dopant     = self.diff_dopant_combo.currentData() or DopantType.PHOSPHORUS
        source     = self.diff_source_combo.currentData() or SourceType.PH_1000N
        T_lo       = self.T_lo_spin.value()
        T_hi       = self.T_hi_spin.value()

        T_predep_candidates = [900, 900, 950]   # conservative, standard, aggressive predep
        T_di_candidates     = [950, 1000, 1050]
        labels = ["Conservative", "Standard", "Fast"]

        rec_html = ""
        teal = COLORS.get("accent_teal", "#2ABFBF")
        text = COLORS.get("text_primary", "#cdd6f4")
        palette = [COLORS.get("accent_blue","#4FA3E0"),
                   COLORS.get("accent_green","#7AC74F"),
                   COLORS.get("accent_orange","#E8A838")]

        rec_html = (f"<div style='color:{text}; font-family:Segoe UI,sans-serif; font-size:11px;'>"
                    f"<b>Diffusion Recipes targeting R_sh ≤ {target_Rsh:.0f} Ω/sq, "
                    f"x_j ≈ {target_xj:.2f} μm:</b><br><br>")

        full_mode = self.explain_combo.currentIndex() == 1

        for i, (T_pd, T_di, lbl) in enumerate(
                zip(T_predep_candidates, T_di_candidates, labels)):
            try:
                boat = BoatGeometry(n_sources=6, n_samples=6, double_sided=True)
                C_s  = surface_concentration(T_pd, T_pd, source, boat)
                predep = diffuse(T_pd, 30 * 60, dopant, C_s, C_bg,
                                  model=DiffusionModel.FAIR, n_points=300)

                # Binary-search drive-in time to hit target Rsh
                def rsh_at_t(t_min):
                    r = diffuse(T_di, t_min * 60, dopant, C_s, C_bg,
                                model=DiffusionModel.FAIR, n_points=300,
                                initial_profile=predep.concentration)
                    return r.sheet_resistance_ohm_sq - target_Rsh

                t_lo_s, t_hi_s = 5.0, 300.0
                try:
                    if rsh_at_t(t_lo_s) < 0:
                        t_di_min = t_lo_s
                    elif rsh_at_t(t_hi_s) > 0:
                        t_di_min = t_hi_s
                    else:
                        t_di_min = brentq(rsh_at_t, t_lo_s, t_hi_s, xtol=1.0)
                except Exception:
                    t_di_min = 60.0

                result = diffuse(T_di, t_di_min * 60, dopant, C_s, C_bg,
                                  model=DiffusionModel.FAIR, n_points=300,
                                  initial_profile=predep.concentration)
                Rsh = result.sheet_resistance_ohm_sq
                xj  = result.junction_depth_um
                col = palette[i % len(palette)]
                sop = _check_sop_match(T_di, t_di_min, "Wet (Steam)", "drivein")

                rec_html += (
                    f"<div style='border-left:4px solid {col}; padding:8px; "
                    f"margin-bottom:8px; border-radius:4px;'>"
                    f"<b style='color:{col}'>{i+1}. {lbl}</b><br>"
                )
                if sop:
                    rec_html += (f"<span style='background:#2a4; color:white; "
                                 f"padding:1px 5px; border-radius:3px; font-size:10px;'>"
                                 f"✓ {sop}</span><br>")

                brief = (f"Predep: {T_pd:.0f}°C 30 min  →  Drive-in: {T_di:.0f}°C "
                         f"{t_di_min:.0f} min wet  →  R_sh = {Rsh:.1f} Ω/sq, "
                         f"x_j = {xj:.3f} μm")
                if full_mode:
                    Dt = intrinsic_D_estimate(T_di) * t_di_min * 60
                    rec_html += (
                        f"{brief}<br>"
                        f"<b>Thermal budget (D·t):</b> ≈ {Dt:.2e} cm²  "
                        f"(diffusion length √(D·t) ≈ {np.sqrt(Dt)*1e4:.2f} Å)<br>"
                        f"<b>C_surface</b> from {source.value}: {C_s:.2e} cm⁻³<br>"
                        f"<i>Measure R_sh with 4PP; confirm x_j with SIMS or SRP.</i>"
                    )
                else:
                    rec_html += brief
                rec_html += "</div>"
            except Exception as exc:
                rec_html += f"<div style='color:gray;'>{lbl}: calculation failed ({exc})</div>"

        rec_html += (f"<br><i style='color:{teal}'>Measure sheet resistance with: "
                     f"{MEASUREMENT_GUIDE['sheet_res']}</i>")
        rec_html += "</div>"

        # Append to existing (oxidation may have run first)
        existing = self.rec_text.toHtml()
        self.rec_text.setHtml(existing + rec_html if "Recommendations" not in existing
                              else rec_html)

    # ------------------------------------------------------------------
    # Plots
    # ------------------------------------------------------------------

    def _plot_process_window_oxide_precomputed(self, Z, TT, tt, ox_type,
                                                sf, target_A, T_lo, T_hi,
                                                candidates):
        """
        Draw process window from a pre-computed Z grid.

        Uses fig.clf() + GridSpec with a pre-allocated colorbar axes so the
        colorbar never accumulates across repeated renders.  fig.colorbar(cax=)
        writes to the fixed axes rather than stealing space from the plot axes.
        """
        from matplotlib.gridspec import GridSpec

        self.fig_pw.clf()
        self.fig_pw.set_facecolor(COLORS["bg_secondary"])
        gs  = GridSpec(1, 2, figure=self.fig_pw,
                       width_ratios=[20, 1], wspace=0.06,
                       left=0.10, right=0.96, top=0.87, bottom=0.13)
        ax  = self.fig_pw.add_subplot(gs[0])
        cax = self.fig_pw.add_subplot(gs[1])
        self.ax_pw = ax   # keep reference current

        for a in (ax, cax):
            a.set_facecolor(COLORS["bg_card"])
            a.tick_params(colors=COLORS["text_secondary"])
            for sp in a.spines.values():
                sp.set_color(COLORS["border"])

        cf = ax.contourf(TT, tt, Z, levels=18,
                         cmap="viridis" if ox_type == OxidationType.WET else "plasma",
                         alpha=0.85)
        cbar = self.fig_pw.colorbar(cf, cax=cax)
        cbar.set_label("Oxide thickness (Å)", color=COLORS["text_secondary"],
                       fontsize=8, labelpad=4)
        cbar.ax.tick_params(colors=COLORS["text_secondary"], labelsize=7)

        cs_target = ax.contour(TT, tt, Z, levels=[target_A],
                               colors=["white"], linewidths=[2.5])
        ax.clabel(cs_target, fmt=f"Target {target_A:.0f} Å",
                  colors="white", fontsize=9)

        for c in candidates[:4]:
            mc = (COLORS.get("accent_orange", "#E8A838") if abs(c.temp_C - T_lo) < 1 else
                  COLORS.get("accent_green",  "#7AC74F") if abs(c.temp_C - T_hi) < 1 else
                  COLORS.get("accent_blue",   "#4FA3E0"))
            ax.plot(c.temp_C, c.time_min, "o", color=mc, markersize=8, zorder=5)
            ax.annotate(f" {c.time_min:.0f} min", (c.temp_C, c.time_min),
                        color=mc, fontsize=8, va="center")

        ax.set_xlabel("Temperature (°C)", color=COLORS["text_secondary"])
        ax.set_ylabel("Hold time (min)", color=COLORS["text_secondary"])
        ax.set_title(f"Process Window — {ox_type.value} Oxide (Å)\n"
                     f"White contour = {target_A:.0f} Å target",
                     color=COLORS["text_primary"], fontsize=9)
        ax.tick_params(colors=COLORS["text_secondary"])
        ax.minorticks_on()
        ax.grid(True, which="major", alpha=0.15, color="white")
        ax.grid(True, which="minor", alpha=0.05, color="white")
        self.canvas_pw.draw()

    def _plot_arrhenius(self):
        # clf() destroys the previous twiny axes so it never accumulates.
        self.fig_arr.clf()
        self.fig_arr.set_facecolor(COLORS["bg_secondary"])
        ax = self.fig_arr.add_subplot(111)
        self.ax_arr = ax   # keep reference current
        ax.set_facecolor(COLORS["bg_card"])
        for sp in ax.spines.values():
            sp.set_color(COLORS["border"])

        ori = self.orient_combo.currentData() or CrystalOrientation.SI_100
        T_arr = np.linspace(800, 1150, 120)
        T_K   = T_arr + 273.15
        inv_T = 1000.0 / T_K

        styles = [
            (OxidationType.DRY, COLORS.get("ox_dry", "#E8A838"), "Dry O₂"),
            (OxidationType.WET, COLORS.get("ox_wet", "#4FA3E0"), "Wet (Steam)"),
        ]

        for ox, color, label in styles:
            B_arr  = np.array([rate_constants(T, ox, ori)[0] for T in T_arr])
            BA_arr = np.array([rate_constants(T, ox, ori)[1] for T in T_arr])
            ax.semilogy(inv_T, B_arr,  color=color, linewidth=2,
                        label=f"B {label} (μm²/hr)")
            ax.semilogy(inv_T, BA_arr, color=color, linewidth=2, linestyle="--",
                        label=f"B/A {label} (μm/hr)")

        # Annotation: activation energies
        ax.text(0.97, 0.97,
                "Slopes: B_dry E_a = 1.23 eV   B_wet E_a = 0.78 eV\n"
                "B/A: E_a ≈ 2.00 eV (both)   [Deal & Grove 1965]",
                transform=ax.transAxes, ha="right", va="top",
                color=COLORS["text_secondary"], fontsize=8,
                bbox=dict(boxstyle="round,pad=0.3", facecolor=COLORS["bg_card"],
                          edgecolor=COLORS["border"], alpha=0.8))

        # Mark TCR common process temperatures
        for T_mark, lbl in [(900, "900°C"), (1000, "1000°C"), (1100, "1100°C")]:
            ax.axvline(1000 / (T_mark + 273.15), color=COLORS["border"],
                       linewidth=0.8, linestyle=":", alpha=0.7)
            ax.text(1000 / (T_mark + 273.15), ax.get_ylim()[0] * 2 if ax.get_ylim()[0] > 0 else 1e-5,
                    f" {lbl}", color=COLORS["text_secondary"], fontsize=8, va="bottom")

        # Secondary x-axis: temperature in °C
        ax2 = ax.twiny()
        T_ticks = np.array([800, 900, 950, 1000, 1050, 1100])
        ax2.set_xlim(ax.get_xlim())
        ax2.set_xticks(1000 / (T_ticks + 273.15))
        ax2.set_xticklabels([f"{T}°C" for T in T_ticks], fontsize=8)
        ax2.tick_params(colors=COLORS["text_secondary"])

        ax.set_xlabel("1000 / T  (K⁻¹)", color=COLORS["text_secondary"])
        ax.set_ylabel("Rate constant (μm²/hr or μm/hr)", color=COLORS["text_secondary"])
        ax.set_title("Arrhenius Plot: Deal-Grove Rate Constants [Ref. 1, 2]",
                     color=COLORS["text_primary"], fontsize=9)
        ax.tick_params(colors=COLORS["text_secondary"])
        ax.legend(fontsize=8, facecolor=COLORS["bg_card"],
                  labelcolor=COLORS["text_primary"], loc="lower left").set_draggable(True)
        ax.minorticks_on()
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        self.fig_arr.tight_layout()
        self.canvas_arr.draw()

    def _plot_time_to_target_oxide_precomputed(self, T_line, tt_curves,
                                                target_A, T_lo, T_hi,
                                                init_A, time_limit, candidates):
        """Draw time-to-target plot from pre-computed curves (worker result)."""
        self.fig_tt.clf()
        self.fig_tt.set_facecolor(COLORS["bg_secondary"])
        ax = self.fig_tt.add_subplot(111)
        self.ax_tt = ax
        ax.set_facecolor(COLORS["bg_card"])
        for sp in ax.spines.values():
            sp.set_color(COLORS["border"])

        color_map = {
            OxidationType.DRY.value:   COLORS.get("ox_dry", "#E8A838"),
            OxidationType.WET.value:   COLORS.get("ox_wet", "#4FA3E0"),
            OxidationType.MIXED.value: COLORS.get("accent_teal", "#2ABFBF"),
        }
        labels = {
            OxidationType.DRY.value:   "Dry O₂",
            OxidationType.WET.value:   "Wet (Steam)",
            OxidationType.MIXED.value: "Mixed 50%",
        }

        for ot_val, t_arr in tt_curves.items():
            color = color_map.get(ot_val, "#aaa")
            valid = (t_arr > 0) & (t_arr <= time_limit)
            ax.plot(T_line[valid], t_arr[valid], color=color,
                    linewidth=2, label=labels.get(ot_val, ot_val))

        for c in candidates[:4]:
            ax.plot(c.temp_C, c.time_min, "o",
                    color=COLORS.get("accent_green", "#7AC74F"),
                    markersize=7, zorder=5)

        ax.axhline(time_limit, color=COLORS.get("accent_red", "#CF6679"),
                   linestyle="--", linewidth=1, alpha=0.7,
                   label=f"Time budget ({time_limit:.0f} min)")

        ax.set_xlabel("Process temperature (°C)", color=COLORS["text_secondary"])
        ax.set_ylabel("Required hold time (min)", color=COLORS["text_secondary"])
        ax.set_title(f"Time to Grow {target_A:.0f} Å  ({target_A/10:.0f} nm)",
                     color=COLORS["text_primary"], fontsize=9)
        ax.tick_params(colors=COLORS["text_secondary"])
        ax.legend(fontsize=9, facecolor=COLORS["bg_card"],
                  labelcolor=COLORS["text_primary"]).set_draggable(True)
        ax.minorticks_on()
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        self.fig_tt.tight_layout()
        self.canvas_tt.draw()

    def _plot_sensitivity_oxide(self, target_A, ori, T_lo, T_hi, init_A):
        self.fig_sens.clf()
        self.fig_sens.set_facecolor(COLORS["bg_secondary"])
        ax = self.fig_sens.add_subplot(111)
        self.ax_sens = ax
        ax.set_facecolor(COLORS["bg_card"])
        for sp in ax.spines.values():
            sp.set_color(COLORS["border"])

        T_arr = np.linspace(T_lo, T_hi, 50)

        for ox_type, color, label in [
            (OxidationType.DRY, COLORS.get("ox_dry", "#E8A838"), "Dry O₂"),
            (OxidationType.WET, COLORS.get("ox_wet", "#4FA3E0"), "Wet (Steam)"),
        ]:
            sf = 0.0 if ox_type == OxidationType.DRY else 1.0
            # For each T, compute time needed for target, then compute dOx/dT
            sens = []
            for T in T_arr:
                t_min = _time_for_oxide_A(T, target_A, ox_type, ori, init_A, sf)
                if t_min <= 0:
                    sens.append(np.nan)
                    continue
                s = _sensitivity_dox_dT(T, t_min, ox_type, ori, init_A, sf)
                sens.append(s)
            ax.plot(T_arr, sens, color=color, linewidth=2, label=label)

        ax.axhline(0, color=COLORS["border"], linewidth=0.8)

        # Annotation: practical meaning
        ax.text(0.97, 0.05,
                "dOx/dT: Å gained per °C increase\n"
                "at the hold time needed for your target.\n"
                "Larger magnitude → TC calibration more critical.",
                transform=ax.transAxes, ha="right", va="bottom",
                color=COLORS["text_secondary"], fontsize=8,
                bbox=dict(boxstyle="round,pad=0.3", facecolor=COLORS["bg_card"],
                          edgecolor=COLORS["border"], alpha=0.8))

        ax.set_xlabel("Process temperature (°C)", color=COLORS["text_secondary"])
        ax.set_ylabel("dOx/dT  (Å per °C)", color=COLORS["text_secondary"])
        ax.set_title(f"TC Sensitivity for {target_A:.0f} Å Target\n"
                     f"Shows how much a ±1 °C error changes your final thickness",
                     color=COLORS["text_primary"], fontsize=9)
        ax.tick_params(colors=COLORS["text_secondary"])
        ax.legend(fontsize=9, facecolor=COLORS["bg_card"],
                  labelcolor=COLORS["text_primary"]).set_draggable(True)
        ax.minorticks_on()
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        self.fig_sens.tight_layout()
        self.canvas_sens.draw()


# ---------------------------------------------------------------------------
# Utility used internally (not in diffusion_engine public API)
# ---------------------------------------------------------------------------

def intrinsic_D_estimate(T_C: float, dopant: str = "P") -> float:
    """
    Rough intrinsic diffusivity D_0 at T_C for thermal budget estimate.
    P in Si: D_0 = 3.85 cm²/s, E_a = 3.66 eV  (Fahey et al. 1989)
    B in Si: D_0 = 0.76 cm²/s, E_a = 3.46 eV
    """
    k_B = 8.617e-5  # eV/K
    T_K = T_C + 273.15
    if dopant == "B":
        return 0.76 * np.exp(-3.46 / (k_B * T_K))
    return 3.85 * np.exp(-3.66 / (k_B * T_K))
