"""
Diffusion / Doping Process Panel.

Controls:
- Dopant type (P, B, As, Sb)
- Source type (Saint-Gobain PH-1000N, BN-975, BN-1000)
- Pre-deposition temperature and time
- Drive-in conditions (temperature, time, atmosphere)
- Diffusion model (constant D, Fair, Tsai, OED)
- Results: concentration profile, sheet resistance, junction depth, lateral spread
- Segregation and PSG/BSG glass thickness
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
    QGroupBox, QLabel, QComboBox, QDoubleSpinBox,
    QPushButton, QCheckBox, QSplitter, QScrollArea, QTabWidget,
    QSlider, QRadioButton,
)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer

from src.ui.plot_utils import attach_mouse_tracker

from src.engines.diffusion.diffusion_engine import (
    DopantType, DiffusionModel, diffuse, solid_solubility,
    intrinsic_diffusivity, oed_enhancement_factor, DiffusionResult,
)
from src.engines.diffusion.source_model import (
    SourceType, BoatGeometry, SOURCE_CATALOG,
    surface_concentration, glass_thickness_A, DriveInSpec,
)
from src.engines.furnace.temperature_profile import FurnaceGeometry, FurnaceSetpoint
from src.ui.theme import COLORS
from src.ui.accuracy_settings import AccuracyWidget, AccuracyConfig, QUICK_CALC_ACCURACY
from src.ui.calc_worker import CalcWorker


# ---------------------------------------------------------------------------
# Quick Calculator tab
# ---------------------------------------------------------------------------

class _DiffCalcTab(QWidget):
    """
    Interactive quick diffusion calculator.

    Sliders for pre-dep time, drive-in time, and drive-in temperature compute
    C_s / Rsh / x_j in a background thread (Quick Calc accuracy, ~150 ms per call).
    Inverse mode solves for the drive-in time to reach a target Rsh or x_j.
    """

    def __init__(self, panel: "DiffusionPanel", parent=None):
        super().__init__(parent)
        self._panel = panel
        self._worker = None
        self._inv_worker = None
        self._last_calc: dict | None = None
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._trigger_compute)
        self._build_ui()

    # ------------------------------------------------------------------
    def _make_slider_row(self, label: str, lo: int, hi: int, val: int,
                         suffix: str, step: int = 1):
        lbl_w = QLabel(label)
        lbl_w.setFixedWidth(115)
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
            "Interactive diffusion quick-calc (Quick Calc accuracy — ~150 ms per step).\n"
            "Reads Dopant · Source · Model · Substrate from the main panel."
        )
        info.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 11px; padding: 4px;")
        info.setWordWrap(True)
        root.addWidget(info)

        # ---- Sliders ----
        ctrl_box = QGroupBox("Process Parameters")
        ctrl_l = QVBoxLayout(ctrl_box)
        ctrl_l.setSpacing(6)

        r_pd, self._s_pd,   _ = self._make_slider_row("Pre-dep time:",    5, 120, 30, "min")
        r_dt, self._s_di_t, _ = self._make_slider_row("Drive-in time:",   0, 300, 60, "min", step=5)
        r_dT, self._s_di_T, _ = self._make_slider_row("Drive-in temp:", 800, 1150, 1000, "°C", step=5)
        for r in (r_pd, r_dt, r_dT):
            ctrl_l.addLayout(r)
        root.addWidget(ctrl_box)

        # ---- Live results ----
        res_box = QGroupBox("Live Results")
        res_l = QFormLayout(res_box)
        res_l.setSpacing(4)
        self._lbl_cs      = QLabel("—")
        self._lbl_rsh_pd  = QLabel("—")
        self._lbl_xj_pd   = QLabel("—")
        self._lbl_rsh_di  = QLabel("—")
        self._lbl_xj_di   = QLabel("—")
        self._lbl_status  = QLabel("")
        for lbl in (self._lbl_rsh_di, self._lbl_xj_di):
            lbl.setProperty("class", "result")
        for lbl in (self._lbl_cs, self._lbl_rsh_pd, self._lbl_xj_pd):
            lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 11px;")
        self._lbl_status.setStyleSheet(
            f"color: {COLORS['accent_orange']}; font-size: 10px; font-style: italic;")
        res_l.addRow("C_surface:",        self._lbl_cs)
        res_l.addRow("Rsh (pre-dep):",    self._lbl_rsh_pd)
        res_l.addRow("x_j  (pre-dep):",   self._lbl_xj_pd)
        res_l.addRow("Rsh (drive-in):",   self._lbl_rsh_di)
        res_l.addRow("x_j  (drive-in):",  self._lbl_xj_di)
        res_l.addRow(self._lbl_status)
        root.addWidget(res_box)

        # ---- Inverse solver ----
        inv_box = QGroupBox("Inverse: Find Drive-In Time")
        inv_vl  = QVBoxLayout(inv_box)
        rb_row  = QHBoxLayout()
        self._rb_rsh = QRadioButton("Target Rsh  (Ω/sq):")
        self._rb_xj  = QRadioButton("Target x_j  (μm):")
        self._rb_rsh.setChecked(True)
        rb_row.addWidget(self._rb_rsh)
        rb_row.addWidget(self._rb_xj)
        rb_row.addStretch()
        inv_vl.addLayout(rb_row)

        tgt_row = QHBoxLayout()
        self._inv_target = QDoubleSpinBox()
        self._inv_target.setRange(0.01, 1e6)
        self._inv_target.setValue(100.0)
        self._inv_target.setDecimals(2)
        self._inv_target.setFixedWidth(110)
        tgt_row.addWidget(self._inv_target)
        tgt_row.addSpacing(8)
        self._find_btn = QPushButton("Find Drive-In Time →")
        self._find_btn.setProperty("class", "primary")
        self._find_btn.clicked.connect(self._find_time)
        tgt_row.addWidget(self._find_btn)
        inv_vl.addLayout(tgt_row)

        self._inv_result_lbl = QLabel("")
        self._inv_result_lbl.setStyleSheet(
            f"color: {COLORS['accent_green']}; font-weight: bold; font-size: 12px;")
        inv_vl.addWidget(self._inv_result_lbl)
        root.addWidget(inv_box)

        # Update target spin range when radio changes
        self._rb_rsh.toggled.connect(self._on_target_type_changed)
        self._on_target_type_changed()

        # ---- Save ----
        save_row = QHBoxLayout()
        self._save_btn = QPushButton("💾 Save this calculation")
        self._save_btn.setToolTip(
            "Export the current slider settings, C_s/Rsh/xj readouts, and the\n"
            "mini concentration-profile plot to a timestamped folder under exports/.")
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
        for s in (self._s_pd, self._s_di_t, self._s_di_T):
            s.valueChanged.connect(lambda _: self._timer.start())

        QTimer.singleShot(50, self._trigger_compute)

    def _on_target_type_changed(self):
        if self._rb_rsh.isChecked():
            self._inv_target.setRange(1, 1e6)
            self._inv_target.setValue(100.0)
            self._inv_target.setSuffix("  Ω/sq")
        else:
            self._inv_target.setRange(0.01, 100)
            self._inv_target.setValue(1.0)
            self._inv_target.setSuffix("  μm")

    # ------------------------------------------------------------------
    def _trigger_compute(self):
        if self._worker and self._worker.isRunning():
            self._timer.start()   # retry once worker finishes
            return

        p = self._gather_params()
        self._lbl_status.setText("Computing…")

        def _fn(prog, cxl):
            return _DiffCalcTab._do_compute(p, prog, cxl)

        self._worker = CalcWorker(_fn, parent=self)
        self._worker.result_ready.connect(self._on_result)
        self._worker.error_occurred.connect(
            lambda msg: self._lbl_status.setText(f"Error: {msg}"))
        self._worker.finished.connect(lambda: self._lbl_status.setText(""))
        self._worker.start()

    def _gather_params(self) -> dict:
        panel = self._panel
        return dict(
            dopant    = panel.dopant_combo.currentData()  or DopantType.PHOSPHORUS,
            source    = panel.source_combo.currentData()  or SourceType.PH_1000N,
            source_act= panel.source_activity.value(),
            model     = panel.model_combo.currentData()   or DiffusionModel.FAIR,
            T_pd      = panel.predep_temp.value(),
            t_pd_s    = self._s_pd.value()   * 60.0,
            T_di      = self._s_di_T.value(),
            t_di_s    = self._s_di_t.value() * 60.0,
            C_bg      = panel._substrate_background(),
            boat      = panel._get_boat(),
            max_d     = panel.max_depth.value(),
            lat_f     = panel.lateral_factor.value(),
        )

    @staticmethod
    def _do_compute(p: dict, prog, cxl) -> dict:
        """Quick Calc accuracy diffusion. Runs in worker thread."""
        n_pts, n_pde = QUICK_CALC_ACCURACY.diff_n_points, QUICK_CALC_ACCURACY.massoud_n_steps
        C_s = surface_concentration(p["T_pd"], p["T_pd"], p["source"],
                                     p["boat"], p["source_act"])
        prog(20)
        predep = diffuse(
            p["T_pd"], p["t_pd_s"], p["dopant"], C_s, p["C_bg"],
            model=p["model"], max_depth_um=p["max_d"],
            n_points=n_pts, lateral_factor=p["lat_f"], n_time_steps=n_pde,
        )
        prog(60); cxl()
        drivein = None
        if p["t_di_s"] > 0:
            drivein = diffuse(
                p["T_di"], p["t_di_s"], p["dopant"], C_s, p["C_bg"],
                model=p["model"], max_depth_um=p["max_d"],
                n_points=n_pts, initial_profile=predep.concentration,
                lateral_factor=p["lat_f"], source_active=False, n_time_steps=n_pde,
            )
        prog(100)
        return dict(C_s=C_s, predep=predep, drivein=drivein,
                    dopant=p["dopant"], C_bg=p["C_bg"])

    def _on_result(self, r: dict):
        try:
            from src.utils.units import format_concentration
            cs_str = format_concentration(r["C_s"])
        except Exception:
            cs_str = f"{r['C_s']:.2e} cm⁻³"

        predep  = r["predep"]
        drivein = r["drivein"]

        self._lbl_cs.setText(cs_str)
        self._lbl_rsh_pd.setText(f"{predep.sheet_resistance_ohm_sq:.1f} Ω/sq")
        self._lbl_xj_pd.setText(f"{predep.junction_depth_um:.3f} μm")

        if drivein is not None:
            self._lbl_rsh_di.setText(f"{drivein.sheet_resistance_ohm_sq:.1f} Ω/sq")
            self._lbl_xj_di.setText(f"{drivein.junction_depth_um:.3f} μm")
        else:
            self._lbl_rsh_di.setText("(no drive-in)")
            self._lbl_xj_di.setText("(no drive-in)")

        self._last_calc = r
        self._update_plot(r)

    def _find_time(self):
        """Background inverse solver: drive-in time → target Rsh or x_j."""
        if self._inv_worker and self._inv_worker.isRunning():
            return

        use_rsh = self._rb_rsh.isChecked()
        target  = self._inv_target.value()
        p       = self._gather_params()
        max_t   = max(p["t_di_s"] * 6.0, 3600.0)   # search up to 6× slider or 1 hr

        def _fn(prog, cxl):
            from scipy.optimize import brentq
            n_pts  = QUICK_CALC_ACCURACY.diff_n_points
            n_pde  = QUICK_CALC_ACCURACY.massoud_n_steps

            C_s = surface_concentration(p["T_pd"], p["T_pd"], p["source"],
                                         p["boat"], p["source_act"])
            predep = diffuse(
                p["T_pd"], p["t_pd_s"], p["dopant"], C_s, p["C_bg"],
                model=p["model"], max_depth_um=p["max_d"],
                n_points=n_pts, lateral_factor=p["lat_f"], n_time_steps=n_pde,
            )
            prog(15); cxl()

            def _residual(t_s: float) -> float:
                r = diffuse(
                    p["T_di"], t_s, p["dopant"], C_s, p["C_bg"],
                    model=p["model"], max_depth_um=p["max_d"],
                    n_points=n_pts, initial_profile=predep.concentration,
                    lateral_factor=p["lat_f"], source_active=False, n_time_steps=n_pde,
                )
                val = r.sheet_resistance_ohm_sq if use_rsh else r.junction_depth_um
                return val - target

            f_lo = _residual(10.0)   # 10 s drive-in
            f_hi = _residual(max_t)
            prog(50); cxl()

            if (f_lo > 0) == (f_hi > 0):
                # Target not bracketed — might already be satisfied or unreachable
                label = "Rsh" if use_rsh else "x_j"
                return dict(found=False, msg=f"{label} target not reachable within search range.")

            try:
                t_sol = brentq(_residual, 10.0, max_t, xtol=5.0, maxiter=40)
                prog(100)
                return dict(found=True, t_min=t_sol / 60.0)
            except Exception as exc:
                return dict(found=False, msg=str(exc))

        self._inv_result_lbl.setText("Solving…")
        self._find_btn.setEnabled(False)
        self._inv_worker = CalcWorker(_fn, parent=self)
        self._inv_worker.result_ready.connect(self._on_inverse_result)
        self._inv_worker.error_occurred.connect(
            lambda m: self._inv_result_lbl.setText(f"Error: {m}"))
        self._inv_worker.finished.connect(
            lambda: self._find_btn.setEnabled(True))
        self._inv_worker.start()

    def _on_inverse_result(self, r: dict):
        if r.get("found"):
            t_min = r["t_min"]
            self._s_di_t.setValue(int(round(t_min)))
            self._inv_result_lbl.setText(f"→ {t_min:.1f} min drive-in")
        else:
            self._inv_result_lbl.setText(r.get("msg", "Error"))

    def _save(self):
        """Export the current Quick Calc slider state + mini-plot to exports/."""
        if self._last_calc is None:
            self._save_lbl.setText("Nothing to save yet.")
            return
        r = self._last_calc
        predep, drivein = r["predep"], r["drivein"]
        summary = {
            "Pre-dep time (min)": self._s_pd.value(),
            "Drive-in time (min)": self._s_di_t.value(),
            "Drive-in temp (°C)": self._s_di_T.value(),
            "C_surface (cm^-3)": f"{r['C_s']:.4e}",
            "Rsh after pre-dep (ohm/sq)": round(predep.sheet_resistance_ohm_sq, 3),
            "xj after pre-dep (um)": round(predep.junction_depth_um, 4),
        }
        if drivein is not None:
            summary["Rsh after drive-in (ohm/sq)"] = round(drivein.sheet_resistance_ohm_sq, 3)
            summary["xj after drive-in (um)"] = round(drivein.junction_depth_um, 4)
        data = {
            "C_surface": r["C_s"],
            "predep_depth_um": predep.depth_um, "predep_concentration": predep.concentration,
            "drivein_depth_um": drivein.depth_um if drivein is not None else None,
            "drivein_concentration": drivein.concentration if drivein is not None else None,
            "dopant": r["dopant"].value,
        }
        recipe = dict(summary)  # slider settings double as the recipe here
        from src.ui.export_manager import export_all
        try:
            folder = export_all("diffusion_quick_calc", summary=summary, data=data,
                                 recipe=recipe, figures={"quick_calc_plot": self._fig})
            self._save_lbl.setText(f"Saved: {folder}")
        except OSError as e:
            self._save_lbl.setText(f"Save failed: {e}")

    def _update_plot(self, r: dict):
        """Mini concentration profile."""
        predep  = r["predep"]
        drivein = r["drivein"]

        self._fig.clf()
        self._fig.set_facecolor(COLORS["bg_secondary"])
        ax = self._fig.add_subplot(111)
        ax.set_facecolor(COLORS["bg_card"])
        for sp in ax.spines.values():
            sp.set_color(COLORS["border"])

        ax.semilogy(predep.depth_um, predep.concentration,
                    color=COLORS["accent_orange"], linewidth=2, label="After pre-dep")
        if drivein is not None:
            ax.semilogy(drivein.depth_um, drivein.concentration,
                        color=COLORS["accent_blue"], linewidth=2, label="After drive-in")
            xj = drivein.junction_depth_um
            ax.axvline(xj, color=COLORS["accent_blue"], linestyle=":", lw=1.2, alpha=0.8)

        ax.axhline(r["C_bg"], color=COLORS["text_secondary"], lw=1.0,
                   linestyle="--", alpha=0.6, label=f"Bg {r['C_bg']:.1e}")

        c_floor = max(r["C_bg"] * 0.1, 1e12)
        ax.set_ylim(bottom=c_floor)
        any_above = predep.concentration > c_floor
        if drivein is not None:
            any_above = any_above | (drivein.concentration > c_floor)
        if any_above.any():
            ax.set_xlim(0, float(predep.depth_um[any_above][-1]) * 1.25)

        ax.set_xlabel(r"Depth ($\mu$m)", color=COLORS["text_secondary"], fontsize=8)
        ax.set_ylabel(r"Conc. (cm$^{-3}$)", color=COLORS["text_secondary"], fontsize=8)
        ax.set_title(f"{r['dopant'].value}  —  Quick Calc preview",
                     color=COLORS["text_primary"], fontsize=9)
        ax.tick_params(colors=COLORS["text_secondary"], labelsize=7)
        ax.yaxis.set_major_formatter(ticker.LogFormatterSciNotation())
        ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(5))
        ax.grid(True, which="major", alpha=0.22, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        ax.legend(fontsize=7, facecolor=COLORS["bg_card"],
                  labelcolor=COLORS["text_primary"],
                  loc="upper right").set_draggable(True)
        self._fig.tight_layout(pad=1.2)
        self._canvas.draw()


# ---------------------------------------------------------------------------
# Main panel
# ---------------------------------------------------------------------------

class DiffusionPanel(QWidget):
    """Doping/diffusion process simulation panel."""

    result_ready         = pyqtSignal(object)
    progress_updated     = pyqtSignal(int)
    computation_started  = pyqtSignal(str)
    computation_finished = pyqtSignal()
    export_saved         = pyqtSignal(str)   # emitted with folder path (or error message)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._furnace_geometry = FurnaceGeometry()
        self._furnace_setpoint = FurnaceSetpoint()
        self._last_predep: DiffusionResult | None = None
        self._last_drivein: DiffusionResult | None = None
        self._last_result_dict: dict | None = None
        self._worker: CalcWorker | None = None
        self._mtrack1: int | None = None
        self._mtrack2: int | None = None
        self._mtrack3: int | None = None
        self._build_ui()

    def update_furnace_config(self, geometry, setpoint, *_):
        self._furnace_geometry = geometry
        self._furnace_setpoint = setpoint

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # ---- Left: Parameters ----
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setMinimumWidth(260)
        left_w = QWidget()
        left_l = QVBoxLayout(left_w)
        left_l.setSpacing(8)
        left_scroll.setWidget(left_w)

        # Dopant and source
        src_box = QGroupBox("Dopant Source")
        sf = QFormLayout(src_box)
        self.dopant_combo = QComboBox()
        for d in DopantType:
            self.dopant_combo.addItem(d.value, d)
        self.source_combo = QComboBox()
        for s in SourceType:
            self.source_combo.addItem(s.value, s)
        self.source_activity = self._dspin(0.1, 1.0, 1.0, "  (1=fresh)", step=0.05, decimals=2)
        sf.addRow("Dopant:", self.dopant_combo)
        sf.addRow("Source:", self.source_combo)
        sf.addRow("Source activity:", self.source_activity)
        left_l.addWidget(src_box)

        # Substrate
        sub_box = QGroupBox("Substrate")
        subf = QFormLayout(sub_box)
        self.sub_resistivity = self._dspin(0.001, 10000, 130, " Ω·cm")
        self.sub_type_combo = QComboBox()
        self.sub_type_combo.addItems(["p-type (Boron)", "n-type (Phosphorus)"])
        subf.addRow("Resistivity:", self.sub_resistivity)
        subf.addRow("Substrate type:", self.sub_type_combo)
        left_l.addWidget(sub_box)

        # Pre-deposition
        predep_box = QGroupBox("Pre-Deposition")
        pdf = QFormLayout(predep_box)
        self.predep_temp = self._dspin(750, 1000, 900, " °C", decimals=0)
        self.predep_time = self._dspin(5, 120, 30, " min")
        self.n_sources = self._dspin(1, 12, 6, " wafers", decimals=0)
        self.n_samples = self._dspin(1, 25, 6, " wafers", decimals=0)
        self.double_sided_cb = QCheckBox("Double-sided doping")
        self.double_sided_cb.setChecked(True)
        self.cs_label = QLabel("C_s: —")
        self.cs_label.setStyleSheet(f"color: {COLORS['accent_teal']};")
        pdf.addRow("Temperature:", self.predep_temp)
        pdf.addRow("Time:", self.predep_time)
        pdf.addRow("N sources:", self.n_sources)
        pdf.addRow("N samples:", self.n_samples)
        pdf.addRow(self.double_sided_cb)
        pdf.addRow("Surface conc.:", self.cs_label)
        self.predep_temp.valueChanged.connect(self._update_cs_label)
        self.source_combo.currentIndexChanged.connect(self._update_cs_label)
        self.source_activity.valueChanged.connect(self._update_cs_label)
        left_l.addWidget(predep_box)

        # Drive-in
        di_box = QGroupBox("Drive-In Oxidation")
        dif = QFormLayout(di_box)
        self.do_drivein_cb = QCheckBox("Perform drive-in oxidation")
        self.do_drivein_cb.setChecked(True)
        self.di_temp = self._dspin(800, 1150, 1000, " °C", decimals=0)
        self.di_time = self._dspin(5, 600, 60, " min")
        self.di_oxide_target = self._dspin(100, 10000, 3000, " Å")
        self.di_ox_type_combo = QComboBox()
        self.di_ox_type_combo.addItems(["Wet (Steam)", "Dry O₂", "N₂ only"])
        self.strip_psg_cb = QCheckBox("Strip PSG/BSG before drive-in")
        self.strip_psg_cb.setChecked(True)
        dif.addRow(self.do_drivein_cb)
        dif.addRow("Temperature:", self.di_temp)
        dif.addRow("Time:", self.di_time)
        dif.addRow("Oxide target:", self.di_oxide_target)
        dif.addRow("Atmosphere:", self.di_ox_type_combo)
        dif.addRow(self.strip_psg_cb)
        left_l.addWidget(di_box)

        # Diffusion model
        mod_box = QGroupBox("Diffusion Model")
        modf = QFormLayout(mod_box)
        self.model_combo = QComboBox()
        for m in DiffusionModel:
            self.model_combo.addItem(m.value, m)
        self.model_combo.setCurrentIndex(1)  # Fair default
        self.max_depth = self._dspin(1, 100, 20, " μm")
        modf.addRow("Model:", self.model_combo)
        modf.addRow("Sim depth:", self.max_depth)
        left_l.addWidget(mod_box)

        # Lateral diffusion
        lat_box = QGroupBox("Lateral Diffusion")
        latf = QFormLayout(lat_box)
        self.lateral_factor = self._dspin(0.5, 1.0, 0.78, "", step=0.01, decimals=2)
        self.min_feature = self._dspin(0.1, 100, 1.0, " μm", step=0.5)
        self.field_ox_spin = self._dspin(0, 20000, 3000, " Å", step=100, decimals=0)
        self.field_ox_spin.setToolTip(
            "Field oxide (mask) thickness shown in the lateral cross-section.\n"
            "The 'With oxide' subplot adds the drive-in gate oxide grown in the window.\n"
            "Set to 0 to hide the oxide blocks entirely.")
        latf.addRow("Lateral factor:", self.lateral_factor)
        latf.addRow("Min feature size:", self.min_feature)
        latf.addRow("Field oxide:", self.field_ox_spin)
        left_l.addWidget(lat_box)

        # Accuracy
        self._accuracy = AccuracyWidget()
        left_l.addWidget(self._accuracy)

        # Calculate
        self.calc_btn = QPushButton("Calculate Doping")
        self.calc_btn.setProperty("class", "primary")
        self.calc_btn.clicked.connect(self.run_calculation)
        left_l.addWidget(self.calc_btn)

        self.autosave_cb = QCheckBox("📁 Auto-save results to exports/")
        self.autosave_cb.setToolTip(
            "After every Calculate Doping, automatically write a timestamped\n"
            "folder to exports/ containing summary.csv, data.json, recipe.json\n"
            "and all three plot images. Use File → Export Results… to export\n"
            "the current result on demand without enabling this."
        )
        left_l.addWidget(self.autosave_cb)

        # Results
        res_box = QGroupBox("Results")
        rf = QFormLayout(res_box)
        self.lbl_Rsh_pd = QLabel("—")
        self.lbl_xj_pd = QLabel("—")
        self.lbl_Rsh_di = QLabel("—")
        self.lbl_xj_di = QLabel("—")
        self.lbl_xj_lat = QLabel("—")
        self.lbl_glass = QLabel("—")
        self.lbl_Cs = QLabel("—")
        for lbl in (self.lbl_Rsh_pd, self.lbl_xj_pd, self.lbl_Rsh_di,
                    self.lbl_xj_di, self.lbl_xj_lat, self.lbl_glass, self.lbl_Cs):
            lbl.setProperty("class", "result")
        rf.addRow("Rsh after pre-dep:", self.lbl_Rsh_pd)
        rf.addRow("x_j after pre-dep:", self.lbl_xj_pd)
        rf.addRow("Rsh after drive-in:", self.lbl_Rsh_di)
        rf.addRow("x_j after drive-in:", self.lbl_xj_di)
        rf.addRow("x_j lateral:", self.lbl_xj_lat)
        rf.addRow("PSG/BSG thickness:", self.lbl_glass)
        rf.addRow("C_surface:", self.lbl_Cs)
        left_l.addWidget(res_box)
        self.warn_label = QLabel("")
        self.warn_label.setWordWrap(True)
        self.warn_label.setStyleSheet(f"color: {COLORS['accent_orange']}; font-size: 10px;")
        left_l.addWidget(self.warn_label)
        left_l.addStretch()

        # ---- Right: Plots ----
        right_w = QWidget()
        right_l = QVBoxLayout(right_w)
        self.plot_tabs = QTabWidget()

        self.fig1, self.ax1 = plt.subplots(figsize=(6, 4), facecolor=COLORS["bg_secondary"])
        self.canvas1 = FigureCanvasQTAgg(self.fig1)
        self.fig2, self.ax2 = plt.subplots(figsize=(6, 4), facecolor=COLORS["bg_secondary"])
        self.canvas2 = FigureCanvasQTAgg(self.fig2)
        self.fig3, self.ax3 = plt.subplots(figsize=(6, 4), facecolor=COLORS["bg_secondary"])
        self.canvas3 = FigureCanvasQTAgg(self.fig3)

        self.plot_tabs.addTab(self.canvas1, "Concentration Profile")
        self.plot_tabs.addTab(self.canvas2, "Sheet Resistance vs. Time")
        self.plot_tabs.addTab(self.canvas3, "Lateral Diffusion Cross-Section")

        self._diff_calc = _DiffCalcTab(self)
        self.plot_tabs.insertTab(0, self._diff_calc, "⚡  Quick Calc")
        self.plot_tabs.setCurrentIndex(1)   # default to Concentration Profile

        right_l.addWidget(self.plot_tabs)

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_w)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([360, 800])
        root.addWidget(splitter)

        self._update_cs_label()

    def _dspin(self, lo, hi, val, suffix="", step=1.0, decimals=1):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setValue(val)
        s.setSuffix(suffix)
        s.setSingleStep(step)
        s.setDecimals(decimals)
        return s

    def _substrate_background(self) -> float:
        """Compute substrate background doping from resistivity."""
        rho = self.sub_resistivity.value()
        is_p = self.sub_type_combo.currentIndex() == 0
        mu = 450.0 if is_p else 1400.0   # cm²/V·s (low-doping mobility)
        return 1.0 / (1.60218e-19 * mu * rho)

    def _get_boat(self) -> BoatGeometry:
        return BoatGeometry(
            n_sources=int(self.n_sources.value()),
            n_samples=int(self.n_samples.value()),
            double_sided=self.double_sided_cb.isChecked(),
        )

    def _update_cs_label(self):
        try:
            dopant = self.dopant_combo.currentData() or DopantType.PHOSPHORUS
            source = self.source_combo.currentData() or SourceType.PH_1000N
            T = self.predep_temp.value()
            boat = self._get_boat()
            C_s = surface_concentration(T, T, source, boat, self.source_activity.value())
            from src.utils.units import format_concentration
            self.cs_label.setText(format_concentration(C_s))
        except Exception:
            self.cs_label.setText("—")

    # ------------------------------------------------------------------
    # Calculation — gather / compute (worker thread) / present (main thread)
    # ------------------------------------------------------------------

    def run_calculation(self):
        if self._worker and self._worker.isRunning():
            return  # already running; button repurposed as Cancel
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

        self.computation_started.emit("Diffusion…")
        self._worker.start()

    def _gather_params(self) -> dict:
        """Read all widget values on the main thread before worker starts."""
        return dict(
            dopant     = self.dopant_combo.currentData() or DopantType.PHOSPHORUS,
            source     = self.source_combo.currentData() or SourceType.PH_1000N,
            model      = self.model_combo.currentData() or DiffusionModel.FAIR,
            T_pd       = self.predep_temp.value(),
            t_pd_s     = self.predep_time.value() * 60.0,
            T_di       = self.di_temp.value(),
            t_di_s     = self.di_time.value() * 60.0,
            C_bg       = self._substrate_background(),
            boat       = self._get_boat(),
            max_d      = self.max_depth.value(),
            lat_f      = self.lateral_factor.value(),
            source_act = self.source_activity.value(),
            do_drivein  = self.do_drivein_cb.isChecked(),
            di_atm      = self.di_ox_type_combo.currentText(),
            min_feat    = self.min_feature.value(),
            field_ox_A  = self.field_ox_spin.value(),
        )

    @staticmethod
    def _do_compute(p: dict, acc: AccuracyConfig, prog, cxl) -> dict:
        """
        Pure computation — runs in the worker thread.
        No Qt widget access allowed here.
        """
        import os
        import numpy as np
        from concurrent.futures import ProcessPoolExecutor, as_completed
        from src.engines.diffusion.source_model import glass_thickness_A

        n_pts  = acc.diff_n_points
        n_pde  = acc.massoud_n_steps   # PDE time steps (reused for diffusion solver)

        C_s     = surface_concentration(p["T_pd"], p["T_pd"], p["source"],
                                         p["boat"], p["source_act"])
        glass_A = glass_thickness_A(p["T_pd"], p["t_pd_s"], p["source"])
        prog(10); cxl()

        predep = diffuse(p["T_pd"], p["t_pd_s"], p["dopant"], C_s, p["C_bg"],
                         model=p["model"], max_depth_um=p["max_d"],
                         n_points=n_pts, lateral_factor=p["lat_f"],
                         n_time_steps=n_pde)
        prog(35); cxl()

        drivein         = None
        oed_rate        = 0.0
        di_oxide_A      = 0.0   # oxide grown on bare Si in window during drive-in
        field_ox_A_init = p.get("field_ox_A", 0.0)   # field oxide before drive-in (Å)
        field_ox_A_after = field_ox_A_init            # updated below if drive-in is run
        if p["do_drivein"]:
            from src.engines.oxidation.deal_grove import OxidationType, oxide_thickness
            t_hr = p["t_di_s"] / 3600.0
            if "Wet" in p["di_atm"]:
                # Doping enhancement is weak for typical TCR substrates (lightly doped);
                # the default doped_enhancement=1.0 is appropriate.  OED rate
                # drives the interstitial injection model in diffuse().
                r_wet      = oxide_thickness(p["T_di"], t_hr, OxidationType.WET)
                oed_rate   = r_wet.thickness_A / max(p["t_di_s"] / 60.0, 1.0)
                di_oxide_A = r_wet.thickness_A   # bare-Si window: starts from 0
                # Field oxide: Deal-Grove on existing thick initial oxide (parabolic regime)
                if field_ox_A_init > 0:
                    field_ox_A_after = oxide_thickness(
                        p["T_di"], t_hr, OxidationType.WET,
                        initial_oxide_A=field_ox_A_init).thickness_A
            elif "Dry" in p["di_atm"]:
                r_dry = oxide_thickness(p["T_di"], t_hr, OxidationType.DRY)
                di_oxide_A = r_dry.thickness_A
                if field_ox_A_init > 0:
                    field_ox_A_after = oxide_thickness(
                        p["T_di"], t_hr, OxidationType.DRY,
                        initial_oxide_A=field_ox_A_init).thickness_A
            drivein = diffuse(p["T_di"], p["t_di_s"], p["dopant"], C_s, p["C_bg"],
                              model=p["model"], max_depth_um=p["max_d"],
                              n_points=n_pts,
                              initial_profile=predep.concentration,
                              oed_oxidation_rate_A_per_min=oed_rate,
                              lateral_factor=p["lat_f"],
                              source_active=False,
                              n_time_steps=n_pde)
        prog(60); cxl()

        # Rsh vs drive-in time. Each point diffuses from the same predep
        # profile for a different duration — independent calls, candidates
        # for concurrency.
        #
        # MEASURED (not assumed): diffuse()'s tridiagonal solve is pure
        # NumPy and does NOT release the GIL meaningfully — a ThreadPoolExecutor
        # here is actually ~3x SLOWER than a plain serial loop (GIL contention
        # between threads beats serial). A ProcessPoolExecutor gives real
        # speedup (~4x at Ultra resolution) but costs ~0.4-0.5s just to spawn
        # the worker processes, so it only pays off once the per-call cost is
        # large enough to amortize that — below "High" accuracy, the serial
        # loop is both simpler and faster.
        n_rsh = acc.rsh_steps
        t_steps_s = np.linspace(0, p["t_di_s"], n_rsh) if p["do_drivein"] else np.array([0.0])
        rsh_vals  = np.zeros(len(t_steps_s))
        xj_vals   = np.zeros(len(t_steps_s))
        rsh_vals[0] = predep.sheet_resistance_ohm_sq
        xj_vals[0]  = predep.junction_depth_um

        if p["do_drivein"] and p["t_di_s"] > 0 and len(t_steps_s) > 1:
            ic  = predep.concentration   # shared read-only; each call does .copy() internally
            pts = t_steps_s[1:]

            def _one_rsh(t_s: float):
                return diffuse(
                    p["T_di"], t_s, p["dopant"], C_s, p["C_bg"],
                    model=p["model"], max_depth_um=p["max_d"],
                    n_points=n_pts,
                    initial_profile=ic,
                    oed_oxidation_rate_A_per_min=oed_rate,
                    lateral_factor=p["lat_f"],
                    source_active=False,
                    n_time_steps=n_pde,
                )

            def _run_serial():
                for k, t in enumerate(pts, start=1):
                    cxl()
                    try:
                        r = _one_rsh(t)
                        rsh_vals[k] = r.sheet_resistance_ohm_sq
                        xj_vals[k]  = r.junction_depth_um
                    except Exception:
                        rsh_vals[k] = np.nan
                        xj_vals[k]  = np.nan
                    prog(60 + 40 * k / len(pts))

            if n_pts >= 800:
                try:
                    with ProcessPoolExecutor(max_workers=os.cpu_count() or 4) as ex:
                        future_to_k = {
                            ex.submit(diffuse, p["T_di"], float(t), p["dopant"], C_s, p["C_bg"],
                                      model=p["model"], max_depth_um=p["max_d"], n_points=n_pts,
                                      initial_profile=ic, oed_oxidation_rate_A_per_min=oed_rate,
                                      lateral_factor=p["lat_f"], source_active=False,
                                      n_time_steps=n_pde): k
                            for k, t in enumerate(pts, start=1)
                        }
                        done = 0
                        for fut in as_completed(future_to_k):
                            cxl()          # honour cancel between completions
                            k = future_to_k[fut]
                            try:
                                r = fut.result()
                                rsh_vals[k] = r.sheet_resistance_ohm_sq
                                xj_vals[k]  = r.junction_depth_um
                            except Exception:
                                rsh_vals[k] = np.nan
                                xj_vals[k]  = np.nan
                            done += 1
                            prog(60 + 40 * done / len(pts))
                except Exception:
                    # Fall back to serial if process-pool spawn fails for any
                    # reason (e.g. a restricted/sandboxed environment).
                    _run_serial()
            else:
                _run_serial()

            # Junction depth is physically non-decreasing during drive-in (profile
            # spreads outward conserving dose).  Enforce monotonicity to suppress
            # residual numerical noise from large-dt steps at early time points.
            xj_vals = np.maximum.accumulate(xj_vals)

        return dict(
            C_s=C_s, glass_A=glass_A,
            predep=predep, drivein=drivein, oed_rate=oed_rate,
            di_oxide_A=di_oxide_A,
            field_ox_A_init=field_ox_A_init,
            field_ox_A_after=field_ox_A_after,
            t_steps_min=t_steps_s / 60.0,
            rsh_vals=rsh_vals, xj_vals=xj_vals,
            dopant=p["dopant"], C_bg=p["C_bg"],
            T_di=p["T_di"], t_di_s=p["t_di_s"],
            model=p["model"], max_d=p["max_d"], lat_f=p["lat_f"],
            do_drivein=p["do_drivein"], min_feat=p["min_feat"],
        )

    def _on_result(self, r: dict):
        predep  = r["predep"]
        drivein = r["drivein"]

        self._last_predep  = predep
        self._last_drivein = drivein
        self._last_result_dict = r

        # Update result labels
        self.lbl_Cs.setText(f"{r['C_s']:.2e} cm⁻³")
        self.lbl_glass.setText(f"{r['glass_A']:.1f} Å")
        self.lbl_Rsh_pd.setText(f"{predep.sheet_resistance_ohm_sq:.2f} Ω/sq")
        self.lbl_xj_pd.setText(f"{predep.junction_depth_um:.3f} μm")

        if drivein is not None:
            self.lbl_Rsh_di.setText(f"{drivein.sheet_resistance_ohm_sq:.2f} Ω/sq")
            self.lbl_xj_di.setText(f"{drivein.junction_depth_um:.3f} μm")
            self.lbl_xj_lat.setText(f"{drivein.lateral_diffusion_um:.3f} μm")
            if drivein.lateral_diffusion_um > r["min_feat"] * 0.5:
                self.warn_label.setText(
                    f"⚠ Lateral diffusion ({drivein.lateral_diffusion_um:.2f} μm) "
                    f"exceeds 50% of min feature size ({r['min_feat']} μm)"
                )
        else:
            self.lbl_Rsh_di.setText("(no drive-in)")
            self.lbl_xj_di.setText("(no drive-in)")
            self.lbl_xj_lat.setText(f"{predep.lateral_diffusion_um:.3f} μm")

        # Plots (must be on main thread)
        self._plot_concentration(predep, drivein, r["dopant"], r["C_bg"])
        self._plot_Rsh_vs_time(predep, drivein,
                               r["T_di"], r["t_di_s"], r["dopant"],
                               r["t_steps_min"], r["rsh_vals"], r["xj_vals"],
                               r["do_drivein"])
        self._plot_lateral_xsection(
            drivein or predep,
            r.get("di_oxide_A", 0.0),
            r.get("field_ox_A_init", 0.0),
            r.get("field_ox_A_after", 0.0),
        )
        self.result_ready.emit(drivein or predep)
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
        self.calc_btn.setText("Calculate Doping")
        self.calc_btn.clicked.connect(self.run_calculation)
        self.computation_finished.emit()

    def cancel_calculation(self):
        if self._worker and self._worker.isRunning():
            self._worker.request_cancel()

    def _plot_concentration(self, predep, drivein, dopant, C_bg):
        ax = self.ax1
        ax.clear()
        ax.set_facecolor(COLORS["bg_card"])
        self.fig1.set_facecolor(COLORS["bg_secondary"])

        depth = predep.depth_um

        # Compute x_max first — needed by both the annotation and set_xlim
        c_floor = max(C_bg * 0.1, 1e12)
        any_above = predep.concentration > c_floor
        if drivein is not None:
            any_above = any_above | (drivein.concentration > c_floor)
        x_max = float(depth[any_above][-1]) * 1.25 if any_above.any() else float(depth[-1])

        ax.semilogy(depth, predep.concentration, color=COLORS["accent_orange"],
                    linewidth=2, label="After pre-dep")

        if drivein is not None:
            ax.semilogy(depth, drivein.concentration, color=COLORS["accent_blue"],
                        linewidth=2, label="After drive-in")
            xj = drivein.junction_depth_um
            ax.axvline(xj, color=COLORS["accent_green"],
                       linestyle=":", linewidth=1.5, alpha=0.9,
                       label=fr"$x_j$ = {xj:.3f} $\mu$m")
            ann_x = min(xj + x_max * 0.04, x_max * 0.97)
            ax.annotate(fr"$x_j$ = {xj:.3f} $\mu$m",
                        xy=(xj, C_bg * 5), xytext=(ann_x, C_bg * 5),
                        color=COLORS["accent_green"], fontsize=8,
                        arrowprops=dict(arrowstyle="->", color=COLORS["accent_green"], lw=0.9))

        ax.axhline(C_bg, color=COLORS["text_secondary"], linestyle="--",
                   linewidth=1.0, alpha=0.6, label=f"Background: {C_bg:.1e} cm⁻³")

        ax.set_xlim(0, min(x_max, float(depth[-1])))
        ax.set_ylim(bottom=c_floor)

        # Surface concentration annotation
        C_surf = float(predep.concentration[0])
        ax.annotate(f"C_s = {C_surf:.1e} cm⁻³",
                    xy=(0, C_surf), xytext=(x_max * 0.05, C_surf * 0.5),
                    color=COLORS["accent_orange"], fontsize=8)

        ax.set_xlabel(r"Depth ($\mu$m)", color=COLORS["text_secondary"])
        ax.set_ylabel(r"Concentration (cm$^{-3}$)", color=COLORS["text_secondary"])
        ax.set_title(f"{dopant.value} Concentration Profile", color=COLORS["text_primary"])
        ax.tick_params(colors=COLORS["text_secondary"])
        ax.yaxis.set_major_formatter(ticker.LogFormatterSciNotation())
        ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(5))
        ax.legend(fontsize=9, facecolor=COLORS["bg_card"],
                  labelcolor=COLORS["text_primary"]).set_draggable(True)
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.08, color=COLORS["border"])
        self.fig1.tight_layout()
        self.canvas1.draw()
        if self._mtrack1:
            self.canvas1.mpl_disconnect(self._mtrack1)
        self._mtrack1 = attach_mouse_tracker(self.canvas1, ax)

    def _plot_Rsh_vs_time(self, predep, drivein, T_di, t_di_s, dopant,
                           t_steps_min, rsh_vals, xj_vals, do_drivein):
        """
        Plot pre-computed Rsh and xj vs drive-in time.

        Uses fig.clf() + add_subplot() each call so that the previous twinx
        axis is destroyed rather than accumulated (accumulated twinx axes render
        as blurred/doubled tick labels on the right spine).
        """
        self.fig2.clf()
        self.fig2.set_facecolor(COLORS["bg_secondary"])
        ax = self.fig2.add_subplot(111)
        self.ax2 = ax           # keep reference current for any external callers
        ax.set_facecolor(COLORS["bg_card"])
        for sp in ax.spines.values():
            sp.set_color(COLORS["border"])

        _minor_kw = dict(which="minor", length=2.5, color=COLORS["text_dim"])

        if not do_drivein or t_di_s <= 0:
            rsh = predep.sheet_resistance_ohm_sq
            ax.axhline(rsh, color=COLORS["accent_orange"], linewidth=2,
                       label=fr"$R_{{sh}}$ (pre-dep only) = {rsh:.1f} $\Omega$/sq")
            ax.set_xlabel("Drive-In Time (min)", color=COLORS["text_secondary"])
            ax.set_ylabel(r"Sheet Resistance ($\Omega$/sq)", color=COLORS["accent_orange"])
            ax.set_title(r"$R_{sh}$ vs. Drive-In Time", color=COLORS["text_primary"])
            ax.tick_params(colors=COLORS["text_secondary"])
            ax.legend(fontsize=9, facecolor=COLORS["bg_card"],
                      labelcolor=COLORS["text_primary"]).set_draggable(True)
            ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(5))
            ax.yaxis.set_minor_locator(ticker.AutoMinorLocator(5))
            ax.tick_params(**_minor_kw)
            ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
            ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
            self.fig2.tight_layout(pad=1.6)
            self.canvas2.draw()
            if self._mtrack2:
                self.canvas2.mpl_disconnect(self._mtrack2)
            self._mtrack2 = attach_mouse_tracker(self.canvas2, ax)
            return

        color_rsh = COLORS["accent_orange"]
        color_xj  = COLORS["accent_teal"]

        ax.plot(t_steps_min, rsh_vals, color=color_rsh, linewidth=2, marker="o",
                markersize=4, label=r"$R_{sh}$ ($\Omega$/sq)")
        ax.set_ylabel(r"Sheet Resistance ($\Omega$/sq)", color=color_rsh, labelpad=6)
        ax.tick_params(axis="y", colors=color_rsh)
        ax.yaxis.set_major_locator(ticker.MaxNLocator(nbins=6, prune="both"))
        ax.yaxis.set_minor_locator(ticker.AutoMinorLocator(5))
        ax.tick_params(**_minor_kw)

        t_di_min = t_di_s / 60.0
        if drivein is not None:
            ax.axvline(t_di_min, color=COLORS["accent_red"],
                       linestyle="--", alpha=0.7, linewidth=1.0,
                       label=f"t = {t_di_min:.0f} min → {drivein.sheet_resistance_ohm_sq:.1f} Ω/sq")

        # Fresh twinx on the fresh axis — guaranteed to be the only one.
        # Raise ax above ax_r so ax receives pick events (needed for draggable legend).
        ax_r = ax.twinx()
        ax.set_zorder(ax_r.get_zorder() + 1)
        ax.patch.set_visible(False)   # keep ax_r background visible through ax
        ax_r.set_facecolor(COLORS["bg_card"])
        ax_r.plot(t_steps_min, xj_vals, color=color_xj, linewidth=2, linestyle="--",
                  marker="s", markersize=4, label=r"$x_j$ ($\mu$m)")
        ax_r.set_ylabel(r"Junction Depth $x_j$ ($\mu$m)", color=color_xj, labelpad=8)
        ax_r.tick_params(axis="y", colors=color_xj, pad=4)
        # Tight-range the xj axis so small growth isn't squashed to a flat line
        xj_lo, xj_hi = min(xj_vals), max(xj_vals)
        xj_span = max(xj_hi - xj_lo, xj_hi * 0.05)   # at least 5% of final value
        xj_pad  = xj_span * 0.25
        ax_r.set_ylim(max(0, xj_lo - xj_pad), xj_hi + xj_pad)
        ax_r.yaxis.set_major_locator(ticker.MaxNLocator(nbins=5, prune="both"))
        ax_r.yaxis.set_minor_locator(ticker.AutoMinorLocator(5))
        ax_r.tick_params(**_minor_kw)
        for sp in ax_r.spines.values():
            sp.set_color(COLORS["border"])
        ax_r.spines["right"].set_color(color_xj)   # tint right spine to match axis

        ax.set_xlabel("Drive-In Time (min)", color=COLORS["text_secondary"])
        ax.set_title(
            fr"$R_{{sh}}$ & $x_j$ vs. Drive-In Time  |  {dopant.value} at {T_di:.0f}$^\circ$C",
            color=COLORS["text_primary"], fontsize=9, pad=6,
        )
        ax.tick_params(axis="x", colors=COLORS["text_secondary"])
        ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(5))

        lines1, lbls1 = ax.get_legend_handles_labels()
        lines2, lbls2 = ax_r.get_legend_handles_labels()
        ax.legend(lines1 + lines2, lbls1 + lbls2,
                  fontsize=8, facecolor=COLORS["bg_card"],
                  labelcolor=COLORS["text_primary"],
                  loc="upper right").set_draggable(True)
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        self.fig2.tight_layout(pad=1.6)
        self.canvas2.draw()
        if self._mtrack2:
            self.canvas2.mpl_disconnect(self._mtrack2)
        self._mtrack2 = attach_mouse_tracker(self.canvas2, ax)

    def _plot_lateral_xsection(self, result: DiffusionResult, di_oxide_A: float = 0.0,
                               field_ox_A_init: float = 0.0, field_ox_A_after: float = 0.0):
        """
        Two side-by-side lateral cross-sections:
          Left  — "As-processed": field oxide mask + gate oxide grown in window during drive-in
          Right — "After HF strip": field oxide removed, bare Si surface

        clf() + GridSpec guarantees a clean figure on every call.
        """
        from matplotlib.colors import LogNorm
        from matplotlib.gridspec import GridSpec

        self.fig3.clf()
        self.fig3.set_facecolor(COLORS["bg_secondary"])

        # Layout: [left xsec | narrow cbar | right xsec | narrow cbar]
        gs = GridSpec(1, 4, figure=self.fig3,
                      width_ratios=[18, 1.4, 18, 1.4], wspace=0.14,
                      left=0.07, right=0.93, top=0.83, bottom=0.13)
        ax_l  = self.fig3.add_subplot(gs[0])   # with oxide
        cax_l = self.fig3.add_subplot(gs[1])
        ax_r  = self.fig3.add_subplot(gs[2])   # after strip
        cax_r = self.fig3.add_subplot(gs[3])
        self.ax3 = ax_l

        for a in (ax_l, cax_l, ax_r, cax_r):
            a.set_facecolor(COLORS["bg_card"])
            a.tick_params(colors=COLORS["text_secondary"], labelsize=7)
            for sp in a.spines.values():
                sp.set_color(COLORS["border"])

        # ---- Physics quantities ----
        xj   = max(result.junction_depth_um, 0.02)
        xl   = max(result.lateral_diffusion_um, 0.01)
        C_bg = result.C_background
        C_s  = result.C_surface
        win  = self.min_feature.value() / 2.0      # half window width (μm)
        # Use the spinner value as fallback; prefer the computed post-drive-in value
        field_ox_A_spinner = self.field_ox_spin.value()
        _foa_after = field_ox_A_after if field_ox_A_after > 0 else field_ox_A_spinner
        _foa_init  = field_ox_A_init  if field_ox_A_init  > 0 else field_ox_A_spinner
        field_ox_um = _foa_after / 1e4            # post-drive-in field oxide (μm)
        gate_ox_um  = di_oxide_A / 1e4            # drive-in oxide grown on bare Si (μm)
        is_n = (result.dopant != DopantType.BORON)

        # ---- Shared extents ----
        plot_hw = max(win + xl * 2.8, win * 3.0, 0.5)
        y_max   = xj * 2.2
        # mask_h sets the ylim top; must accommodate both field oxide and drive-in oxide.
        # Ensure drive-in oxide takes at least 20% of the oxide region for visibility.
        mask_h  = max(field_ox_um, gate_ox_um * 5, xj * 0.18, 0.02)

        # ---- 2-D concentration grid ----
        n_x, n_y = 240, 180
        x_arr = np.linspace(-plot_hw, plot_hw, n_x)
        y_arr = np.linspace(0.0, y_max, n_y)
        XX, YY = np.meshgrid(x_arr, y_arr)
        C_row = np.interp(y_arr, result.depth_um, result.concentration,
                          left=float(C_s), right=float(C_bg))
        C_2d = np.tile(C_row[:, np.newaxis], (1, n_x))
        abs_X  = np.abs(XX)
        in_win = abs_X <= win
        ell    = ((abs_X - win) / xl) ** 2 + (YY / xj) ** 2
        in_cor = (abs_X > win) & (abs_X <= win + xl) & (ell <= 1.0)
        inside = (in_win & (YY <= xj)) | in_cor
        C_mask = np.where(inside, C_2d, np.nan)

        c_floor   = max(C_bg * 2.0, 1e13)
        c_ceil    = C_s * 0.98
        has_color = c_ceil > c_floor
        dope_cmap = "hot_r" if is_n else "Blues_r"
        norm2d    = LogNorm(vmin=c_floor, vmax=c_ceil, clip=True)

        theta = np.linspace(0.0, np.pi / 2.0, 150)
        jx = np.concatenate([
            -(win + xl * np.sin(theta[::-1])),
            [-win, win],
            win + xl * np.sin(theta),
        ])
        jy = np.concatenate([
            xj * np.cos(theta[::-1]),
            [xj, xj],
            xj * np.cos(theta),
        ])

        ox_col = "#7ec8e3"

        def _draw_panel(ax, show_gate_ox: bool):
            """Draw one cross-section panel. show_gate_ox = add grown oxide in window."""
            ax.set_facecolor("#252a38")
            ax.fill_between([-plot_hw, plot_hw], 0.0, y_max, color="#323a52", zorder=1)

            # Doped region
            pcm_ref = None
            if has_color:
                pcm_ref = ax.pcolormesh(XX, YY, C_mask, cmap=dope_cmap, norm=norm2d,
                                         shading="gouraud", zorder=2, alpha=0.92,
                                         rasterized=True)
            else:
                ax.fill([-win, win, win, -win], [0, 0, xj, xj],
                        color=COLORS["doping_n" if is_n else "doping_p"],
                        alpha=0.35, zorder=2)

            # Junction boundary
            ax.plot(jx, jy, color=COLORS["accent_green"], linewidth=1.8, zorder=4,
                    label=fr"Junction  $x_j$={xj:.2f} μm,  $x_l$={xl:.2f} μm")

            # Field oxide mask blocks — drawn at actual oxide height (field_ox_um),
            # not mask_h, so the drive-in oxide region below remains visible.
            if field_ox_um > 0:
                ax.fill_between([-plot_hw, -win], -field_ox_um, 0.0,
                                color=ox_col, alpha=0.88, zorder=5)
                ax.fill_between([win, plot_hw], -field_ox_um, 0.0,
                                color=ox_col, alpha=0.88, zorder=5)
                field_ox_A  = field_ox_um * 1e4   # post-drive-in
                growth_A    = field_ox_A - _foa_init
                if growth_A > 1:
                    ox_lbl = (fr"SiO$_2${chr(10)}{field_ox_A:.0f} Å"
                              fr"{chr(10)}({_foa_init:.0f}+{growth_A:.0f})")
                else:
                    ox_lbl = fr"SiO$_2${chr(10)}{field_ox_A:.0f} Å"
                for tx in (-plot_hw * 0.58, plot_hw * 0.58):
                    ax.text(tx, -field_ox_um * 0.5, ox_lbl,
                            ha="center", va="center", fontsize=6.5,
                            color="#0d1f2d", fontweight="bold", zorder=6)

            # Drive-in oxide in window (only on the "as-processed" panel)
            if show_gate_ox and gate_ox_um > 0.001:
                di_col = "#a8dff0"
                ax.fill_between([-win, win], -gate_ox_um, 0.0,
                                color=di_col, alpha=0.88, zorder=6)
                ax.text(0.0, -gate_ox_um * 0.5,
                        fr"Drive-in{chr(10)}{di_oxide_A:.0f} Å",
                        ha="center", va="center", fontsize=6.5,
                        color="#0d1f2d", fontweight="bold", zorder=7)

            ax.axhline(0.0, color="#c0c8d8", linewidth=0.9, zorder=5)

            # Window width annotation — text centered ON the arrow with opaque background
            ann_y = -max(mask_h, gate_ox_um if show_gate_ox else 0) * 0.65
            if win > 0.001 and abs(ann_y) > 0.001:
                ax.annotate("", xy=(win, ann_y), xytext=(-win, ann_y),
                            arrowprops=dict(arrowstyle="<->", color="white", lw=1.0), zorder=7)
                ax.text(0.0, ann_y,
                        fr"{2*win:.1f} μm window",
                        ha="center", va="center", fontsize=6.5, color="white", zorder=8,
                        bbox=dict(boxstyle="round,pad=0.2", fc="#252a38", ec="none", alpha=0.85))

            # Shared opaque-background style so floating labels stay legible
            # over the doping-concentration gradient and oxide-block text
            # regardless of what's underneath them.
            _lbl_bbox = dict(boxstyle="round,pad=0.18", fc="#252a38", ec="none", alpha=0.82)

            # xj vertical arrow — kept well clear of the right edge/colorbar
            x_ann = plot_hw * 0.50
            if x_ann < plot_hw - 0.01:
                ax.annotate("", xy=(x_ann, xj), xytext=(x_ann, 0.0),
                            arrowprops=dict(arrowstyle="<->",
                                            color=COLORS["accent_teal"], lw=1.2), zorder=7)
                ax.text(x_ann + plot_hw * 0.03, xj * 0.5,
                        fr"$x_j$={xj:.2f} μm",
                        va="center", ha="left", fontsize=7.5,
                        color=COLORS["accent_teal"], zorder=8, bbox=_lbl_bbox)

            # xl lateral arrow — pushed well below the oxide-thickness label
            # band (which can run 2-3 lines tall) to avoid overlapping it
            if xl > 0.005 and (win + xl) < plot_hw * 0.95:
                y_xl = max(xj * 0.20, mask_h * 0.30)
                ax.annotate("", xy=(win + xl, y_xl), xytext=(win, y_xl),
                            arrowprops=dict(arrowstyle="<->",
                                            color=COLORS["accent_orange"], lw=1.0), zorder=7)
                ax.text(win + xl / 2.0, y_xl + xj * 0.06,
                        fr"$x_l$={xl:.2f} μm",
                        va="bottom", ha="center", fontsize=7,
                        color=COLORS["accent_orange"], zorder=8, bbox=_lbl_bbox)

            ax.set_xlim(-plot_hw, plot_hw)
            ax.set_ylim(-mask_h * 1.6, y_max)
            ax.invert_yaxis()
            ax.set_xlabel(r"Lateral position ($\mu$m)",
                          color=COLORS["text_secondary"], fontsize=9)
            ax.tick_params(colors=COLORS["text_secondary"])
            ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(5))
            ax.yaxis.set_minor_locator(ticker.AutoMinorLocator(5))
            ax.tick_params(which="minor", length=2.5, color=COLORS["text_dim"])
            ax.legend(fontsize=7.5, facecolor=COLORS["bg_card"],
                      labelcolor=COLORS["text_primary"],
                      loc="lower right").set_draggable(True)
            ax.grid(True, which="major", alpha=0.15, color=COLORS["border"])
            ax.grid(True, which="minor", alpha=0.06, color=COLORS["border"])
            return pcm_ref

        pcm_l = _draw_panel(ax_l, show_gate_ox=True)
        pcm_r = _draw_panel(ax_r, show_gate_ox=False)

        # Y-label only on left panel
        ax_l.set_ylabel(r"Depth ($\mu$m)", color=COLORS["text_secondary"], fontsize=9)
        ax_r.set_ylabel("")
        ax_r.tick_params(labelleft=False)

        # Dopant/model/window info shared by both panels — shown once as a
        # figure-level suptitle so the two per-axes titles below stay short
        # enough to never overflow into each other's column.
        model_note = result.model.value if hasattr(result.model, "value") else str(result.model)
        self.fig3.suptitle(
            fr"{result.dopant.value}  |  model: {model_note}  |  {2*win:.1f} $\mu$m window",
            color=COLORS["text_primary"], fontsize=8.5, y=0.995,
        )
        ax_l.set_title("As-processed", color=COLORS["text_primary"], fontsize=8.5, pad=4)
        gate_label = f"Gate ox. {di_oxide_A:.0f} Å" if di_oxide_A > 1 else "no gate oxide"
        ax_r.set_title(
            fr"After HF strip  |  {gate_label} removed",
            color=COLORS["text_primary"], fontsize=8.5, pad=4,
        )

        # Colorbars — both panels share the same norm/cmap (computed once
        # above), so the tick labels are redundant; only the right (outer)
        # one shows numbers, since it has room for them. The inner one
        # (squeezed between the two panels) keeps just the gradient — giving
        # it numeric labels too left them clipped/illegible for lack of space.
        for pcm, cax, show_labels in ((pcm_l, cax_l, False), (pcm_r, cax_r, True)):
            if has_color and pcm is not None:
                cbar = self.fig3.colorbar(pcm, cax=cax)
                if show_labels:
                    cbar.set_label(r"Conc. (cm$^{-3}$)",
                                   color=COLORS["text_secondary"], fontsize=7.5, labelpad=4)
                    cbar.ax.tick_params(colors=COLORS["text_secondary"], labelsize=6.5)
                    cbar.ax.yaxis.set_minor_locator(
                        ticker.LogLocator(subs=[2, 3, 5], numticks=12))
                    cbar.ax.yaxis.set_minor_formatter(ticker.NullFormatter())
                else:
                    cbar.ax.set_yticklabels([])
                    cbar.ax.tick_params(left=False, right=False)
            else:
                cax.set_visible(False)

        self.canvas3.draw()
        if self._mtrack3:
            self.canvas3.mpl_disconnect(self._mtrack3)
        self._mtrack3 = attach_mouse_tracker(self.canvas3, ax_l)

    def get_recipe(self) -> dict:
        return {
            "type": "diffusion",
            "dopant": (self.dopant_combo.currentData() or DopantType.PHOSPHORUS).value,
            "source": (self.source_combo.currentData() or SourceType.PH_1000N).value,
            "source_activity": self.source_activity.value(),
            "substrate_resistivity_ohm_cm": self.sub_resistivity.value(),
            "predep_temp_C": self.predep_temp.value(),
            "predep_time_min": self.predep_time.value(),
            "drivein_temp_C": self.di_temp.value(),
            "drivein_time_min": self.di_time.value(),
            "drivein_oxide_target_A": self.di_oxide_target.value(),
            "drivein_atmosphere": self.di_ox_type_combo.currentText(),
            "model": (self.model_combo.currentData() or DiffusionModel.FAIR).value,
            "lateral_factor": self.lateral_factor.value(),
        }

    def export_data(self) -> dict | None:
        """Gather everything for File → Export Results… / auto-save. None if no result yet."""
        if self._last_predep is None or self._last_result_dict is None:
            return None
        predep  = self._last_predep
        drivein = self._last_drivein
        r       = self._last_result_dict

        summary = {
            "C_surface (cm^-3)": f"{r['C_s']:.4e}",
            "Glass thickness (A)": round(r["glass_A"], 2),
            "Rsh after pre-dep (ohm/sq)": round(predep.sheet_resistance_ohm_sq, 3),
            "xj after pre-dep (um)": round(predep.junction_depth_um, 4),
        }
        if drivein is not None:
            summary["Rsh after drive-in (ohm/sq)"] = round(drivein.sheet_resistance_ohm_sq, 3)
            summary["xj after drive-in (um)"] = round(drivein.junction_depth_um, 4)
            summary["xj lateral (um)"] = round(drivein.lateral_diffusion_um, 4)

        def _profile(res):
            if res is None:
                return None
            return {
                "depth_um": res.depth_um, "concentration_cm3": res.concentration,
                "junction_depth_um": res.junction_depth_um,
                "sheet_resistance_ohm_sq": res.sheet_resistance_ohm_sq,
                "lateral_diffusion_um": res.lateral_diffusion_um,
            }

        data = {
            "C_surface": r["C_s"], "glass_thickness_A": r["glass_A"],
            "predep": _profile(predep), "drivein": _profile(drivein),
            "rsh_vs_time": {
                "t_min": r["t_steps_min"], "rsh_ohm_sq": r["rsh_vals"], "xj_um": r["xj_vals"],
            },
        }
        figures = {
            "concentration_profile": self.fig1,
            "rsh_vs_time": self.fig2,
            "lateral_xsection": self.fig3,
        }
        return dict(summary=summary, data=data, recipe=self.get_recipe(), figures=figures)

    def _maybe_autosave(self):
        """Called after every successful Calculate Doping; writes an export
        only if the 'Auto-save results' checkbox is checked."""
        if not self.autosave_cb.isChecked():
            return
        from src.ui.export_manager import export_all
        ed = self.export_data()
        if ed is None:
            return
        try:
            folder = export_all("diffusion", **ed)
            self.export_saved.emit(str(folder))
        except OSError as e:
            self.export_saved.emit(f"Auto-save failed: {e}")
