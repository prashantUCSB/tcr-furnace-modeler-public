"""
CalibrationWidget — fit Deal-Grove B and B/A scale factors to measured thickness data.

Workflow
--------
1. Enter (T, time, atmosphere, measured thickness) rows manually, or load from a
   Filmetrics FILMeasure CSV export.
2. Click "Fit B and B/A" — scipy.optimize finds f_B and f_BA that minimise the
   weighted sum-of-squares between measured and predicted thicknesses, using
   Plummer et al. literature constants as the starting point.
3. Review the fit-quality scatter plot (measured vs predicted, 1:1 line).
4. Click "Apply Calibration to Session" — the host panel receives the scale factors
   via the `calibration_applied` signal and uses them for all subsequent calculations.
5. Optionally save/load calibration as a JSON file for future sessions.

CSV auto-detection
------------------
Filmetrics FILMeasure exports a CSV whose first row contains a header with
"Thickness" in the column name (followed by a unit in parentheses if present).
Units "A" or "Å" → already Angstroms.  Unit "nm" → multiply by 10.  No unit
→ auto-detect: values > 1000 are assumed Å, values ≤ 1000 are assumed nm.
Multiple thickness rows (e.g. a mapping scan) are each added as a separate
measurement row in the table.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
import matplotlib.ticker as ticker

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QGroupBox, QLabel, QComboBox, QDoubleSpinBox,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
    QSplitter, QFileDialog, QMessageBox, QAbstractItemView,
    QDialog, QDialogButtonBox,
)
from PyQt6.QtCore import Qt, pyqtSignal

from src.engines.oxidation.deal_grove import (
    OxidationType, CrystalOrientation, OxidationModel,
    DealGroveParams, DEAL_GROVE_LIBRARY, K_B_EV,
    oxide_thickness, rate_constants,
)
from src.ui.theme import COLORS


# ---------------------------------------------------------------------------
# Helper: build calibrated DealGroveParams for a step
# ---------------------------------------------------------------------------

def make_cal_params(
    step: dict,
    orientation: CrystalOrientation,
    f_B: float,
    f_BA: float,
) -> DealGroveParams:
    """
    Return a DealGroveParams whose pre-exponentials are scaled by f_B / f_BA.

    For MIXED atmosphere the effective (B, B/A) at the step temperature are
    computed from the literature wet+dry interpolation, scaled, then re-encoded
    as flat-Arrhenius params (Ea = 0) so that rate_constants() returns exactly
    the scaled values at that temperature.  This is a valid approximation
    because calibration runs are typically done at a single temperature.
    """
    ox = step["ox_type"]
    T  = step["temp_C"]
    T_K = T + 273.15

    if ox == OxidationType.MIXED:
        # Compute uncalibrated wet and dry constants, then scale and interpolate
        sf = step.get("steam_frac", 0.5)
        p_w = DEAL_GROVE_LIBRARY[(OxidationType.WET, orientation)]
        p_d = DEAL_GROVE_LIBRARY[(OxidationType.DRY, orientation)]
        B_w  = p_w.B_pre  * np.exp(-p_w.B_Ea  / (K_B_EV * T_K)) * f_B
        B_d  = p_d.B_pre  * np.exp(-p_d.B_Ea  / (K_B_EV * T_K)) * f_B
        BA_w = p_w.BA_pre * np.exp(-p_w.BA_Ea / (K_B_EV * T_K)) * f_BA
        BA_d = p_d.BA_pre * np.exp(-p_d.BA_Ea / (K_B_EV * T_K)) * f_BA
        B_eff  = sf * B_w  + (1.0 - sf) * B_d
        BA_eff = sf * BA_w + (1.0 - sf) * BA_d
        return DealGroveParams(B_pre=B_eff, B_Ea=0.0, BA_pre=BA_eff, BA_Ea=0.0)
    else:
        p = DEAL_GROVE_LIBRARY[(ox, orientation)]
        return DealGroveParams(
            B_pre=p.B_pre * f_B,   B_Ea=p.B_Ea,
            BA_pre=p.BA_pre * f_BA, BA_Ea=p.BA_Ea,
        )


# ---------------------------------------------------------------------------
# Main widget
# ---------------------------------------------------------------------------

class CalibrationWidget(QWidget):
    """
    Table-based calibration entry + scipy fit + session-apply widget.

    Embed this in a QTabWidget tab; connect `calibration_applied` to a slot
    in the host panel that stores and uses the returned dict.
    """
    calibration_applied = pyqtSignal(object)   # emits dict | None

    _ATM_LIST  = ["Dry O₂", "Wet (Steam)", "Mixed (Steam + O₂)"]
    _ATM_TO_OX = {
        "Dry O₂":              OxidationType.DRY,
        "Wet (Steam)":          OxidationType.WET,
        "Mixed (Steam + O₂)":  OxidationType.MIXED,
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._fit_result: dict | None = None
        self._build_ui()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_calibration(self) -> dict | None:
        """Return applied calibration dict {f_B, f_BA, orientation} or None."""
        if self._fit_result and self._fit_result.get("applied"):
            return self._fit_result
        return None

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # ====================== LEFT: data + fit controls ======================
        left_w = QWidget()
        left_l = QVBoxLayout(left_w)
        left_l.setSpacing(6)

        # --- Measurement table ---
        tbl_box = QGroupBox("Calibration Measurements")
        tbl_box.setToolTip(
            "Enter each (T, time, atmosphere, measured thickness) data point.\n"
            "Use the Load CSV button to import Filmetrics FILMeasure exports.\n"
            "All measurements share the same initial oxide (set below).")
        tbl_v = QVBoxLayout(tbl_box)

        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(
            ["T (°C)", "Time (min)", "Atmosphere", "Measured (Å)", "Weight"])
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(0, 72)
        self._table.setColumnWidth(1, 72)
        self._table.setColumnWidth(3, 90)
        self._table.setColumnWidth(4, 58)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setAlternatingRowColors(True)
        self._table.setMinimumHeight(160)
        tbl_v.addWidget(self._table)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("+ Add Row")
        add_btn.setToolTip("Append a blank measurement row")
        add_btn.clicked.connect(lambda: self._add_row())
        rm_btn = QPushButton("Remove")
        rm_btn.setToolTip("Remove selected rows")
        rm_btn.clicked.connect(self._remove_selected)
        csv_btn = QPushButton("Load CSV…")
        csv_btn.setToolTip(
            "Import Filmetrics FILMeasure or any CSV with a Thickness column.\n"
            "You will be prompted for T, time, and atmosphere.")
        csv_btn.clicked.connect(self._load_csv)
        clr_btn = QPushButton("Clear All")
        clr_btn.clicked.connect(lambda: self._table.setRowCount(0))
        for b in (add_btn, rm_btn, csv_btn, clr_btn):
            btn_row.addWidget(b)
        tbl_v.addLayout(btn_row)
        left_l.addWidget(tbl_box, stretch=1)

        # --- Fit options ---
        opt_box = QGroupBox("Fit Options")
        opt_f = QFormLayout(opt_box)

        self._orient_combo = QComboBox()
        for o in CrystalOrientation:
            self._orient_combo.addItem(o.value, o)
        opt_f.addRow("Orientation:", self._orient_combo)

        self._model_combo = QComboBox()
        for m in [OxidationModel.DEAL_GROVE, OxidationModel.MASSOUD]:
            self._model_combo.addItem(m.value, m)
        opt_f.addRow("Model:", self._model_combo)

        self._init_ox_spin = QDoubleSpinBox()
        self._init_ox_spin.setRange(0, 5000)
        self._init_ox_spin.setValue(0)
        self._init_ox_spin.setSuffix(" Å")
        self._init_ox_spin.setDecimals(0)
        self._init_ox_spin.setSingleStep(10)
        self._init_ox_spin.setToolTip(
            "Starting oxide thickness shared by all measurements.\n"
            "Use 0 Å for bare silicon (most calibration runs).")
        opt_f.addRow("Initial oxide:", self._init_ox_spin)
        left_l.addWidget(opt_box)

        # --- Fit results ---
        fit_box = QGroupBox("Fit Results")
        fit_f = QFormLayout(fit_box)

        fit_btn = QPushButton("Fit B and B/A to Data")
        fit_btn.setProperty("class", "primary")
        fit_btn.setToolTip(
            "Minimise weighted sum-of-squares between measured and predicted\n"
            "thicknesses, fitting two scale factors: f_B (on B_pre) and f_BA\n"
            "(on BA_pre). Activation energies are kept at literature values.")
        fit_btn.clicked.connect(self._run_fit)
        fit_f.addRow(fit_btn)

        self._lbl_fB  = QLabel("—")
        self._lbl_fBA = QLabel("—")
        self._lbl_B   = QLabel("—")
        self._lbl_BA  = QLabel("—")
        self._lbl_rms = QLabel("—")
        self._lbl_n   = QLabel("—")
        for lbl in (self._lbl_fB, self._lbl_fBA, self._lbl_B,
                    self._lbl_BA, self._lbl_rms):
            lbl.setProperty("class", "result")
        fit_f.addRow("B scale factor:", self._lbl_fB)
        fit_f.addRow("B/A scale factor:", self._lbl_fBA)
        fit_f.addRow("B at 1000°C wet (μm²/hr):", self._lbl_B)
        fit_f.addRow("B/A at 1000°C wet (μm/hr):", self._lbl_BA)
        fit_f.addRow("RMS residual:", self._lbl_rms)
        fit_f.addRow("Points used:", self._lbl_n)
        left_l.addWidget(fit_box)

        # --- Apply / persist ---
        act_box = QGroupBox("Apply & Save")
        act_f = QFormLayout(act_box)

        apply_btn = QPushButton("Apply Calibration to Session")
        apply_btn.setProperty("class", "primary")
        apply_btn.setToolTip(
            "Use these scale factors in all subsequent Oxidation calculations\n"
            "for this session. A [CAL] indicator appears in the results summary.")
        apply_btn.clicked.connect(self._apply_calibration)
        act_f.addRow(apply_btn)

        revert_btn = QPushButton("Revert to Literature Values")
        revert_btn.setToolTip("Stop applying calibration; revert to Plummer et al. constants.")
        revert_btn.clicked.connect(self._clear_calibration)
        act_f.addRow(revert_btn)

        save_btn = QPushButton("Save Calibration JSON…")
        save_btn.clicked.connect(self._save_calibration)
        load_cal_btn = QPushButton("Load Calibration JSON…")
        load_cal_btn.clicked.connect(self._load_calibration)
        io_row = QHBoxLayout()
        io_row.addWidget(save_btn)
        io_row.addWidget(load_cal_btn)
        act_f.addRow(io_row)

        self._status_lbl = QLabel("No calibration applied — using literature values.")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 10px;")
        act_f.addRow(self._status_lbl)
        left_l.addWidget(act_box)

        splitter.addWidget(left_w)

        # ====================== RIGHT: fit quality plot ======================
        self._fig = Figure(figsize=(5, 4.5), facecolor=COLORS["bg_secondary"])
        self._canvas = FigureCanvasQTAgg(self._fig)
        self._draw_empty_plot()
        splitter.addWidget(self._canvas)
        splitter.setSizes([460, 540])
        root.addWidget(splitter)

    # ------------------------------------------------------------------
    # Table helpers
    # ------------------------------------------------------------------

    def _add_row(self, T: float = 1000.0, time: float = 60.0,
                 atm: str = "Wet (Steam)", measured: float = 0.0,
                 weight: float = 1.0):
        r = self._table.rowCount()
        self._table.insertRow(r)

        for col, val in enumerate([f"{T:.0f}", f"{time:.1f}"]):
            item = QTableWidgetItem(val)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self._table.setItem(r, col, item)

        combo = QComboBox()
        combo.addItems(self._ATM_LIST)
        idx = self._ATM_LIST.index(atm) if atm in self._ATM_LIST else 0
        combo.setCurrentIndex(idx)
        self._table.setCellWidget(r, 2, combo)

        for col, val in enumerate([f"{measured:.1f}", f"{weight:.2f}"], start=3):
            item = QTableWidgetItem(val)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self._table.setItem(r, col, item)

    def _remove_selected(self):
        rows = sorted({idx.row() for idx in self._table.selectedIndexes()},
                      reverse=True)
        for r in rows:
            self._table.removeRow(r)

    # ------------------------------------------------------------------
    # CSV import
    # ------------------------------------------------------------------

    def _load_csv(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Measurement CSV",
            str(Path.home()),
            "CSV / text files (*.csv *.txt);;All files (*)",
        )
        if not path:
            return
        try:
            thicknesses = _parse_filmetrics_csv(path)
        except Exception as e:
            QMessageBox.warning(self, "CSV Import Error", str(e))
            return
        if not thicknesses:
            QMessageBox.information(self, "CSV Import",
                                    "No thickness values found in the file.")
            return

        dlg = _CsvMetaDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        T_c, time_min, atm = dlg.get_values()
        for t_A in thicknesses:
            self._add_row(T_c, time_min, atm, t_A, 1.0)
        self._status_lbl.setText(
            f"Loaded {len(thicknesses)} point(s) from {Path(path).name}")

    # ------------------------------------------------------------------
    # Measurement extraction
    # ------------------------------------------------------------------

    def _get_measurements(self) -> list[dict]:
        rows = []
        init_A = self._init_ox_spin.value()
        for r in range(self._table.rowCount()):
            try:
                T      = float(self._table.item(r, 0).text())
                time   = float(self._table.item(r, 1).text())
                cb     = self._table.cellWidget(r, 2)
                atm    = cb.currentText() if cb else "Dry O₂"
                meas_A = float(self._table.item(r, 3).text())
                wt     = float((self._table.item(r, 4) or
                                QTableWidgetItem("1")).text())
                if meas_A <= 0 or time <= 0:
                    continue
                rows.append(dict(
                    temp_C=T, time_min=time,
                    ox_type=self._ATM_TO_OX.get(atm, OxidationType.DRY),
                    atm_text=atm,
                    measured_A=meas_A, weight=max(wt, 0.0),
                    init_A=init_A,
                    steam_frac=1.0 if "Wet" in atm else (
                        0.5 if "Mixed" in atm else 0.0),
                ))
            except (AttributeError, ValueError, TypeError):
                continue
        return rows

    # ------------------------------------------------------------------
    # Fitting
    # ------------------------------------------------------------------

    def _run_fit(self):
        from scipy.optimize import minimize

        meas = self._get_measurements()
        if len(meas) < 2:
            QMessageBox.warning(self, "Insufficient Data",
                                "Need at least 2 valid measurement rows to fit.")
            return

        orientation = self._orient_combo.currentData() or CrystalOrientation.SI_100
        model       = self._model_combo.currentData() or OxidationModel.DEAL_GROVE

        def _cost(log_params):
            f_B, f_BA = float(np.exp(log_params[0])), float(np.exp(log_params[1]))
            total = 0.0
            for m in meas:
                p_sc = make_cal_params(m, orientation, f_B, f_BA)
                try:
                    pred = oxide_thickness(
                        m["temp_C"], m["time_min"] / 60.0,
                        m["ox_type"], orientation, m["init_A"],
                        model, params=p_sc,
                        steam_fraction=m["steam_frac"],
                    ).thickness_A
                except Exception:
                    pred = 0.0
                total += m["weight"] * (pred - m["measured_A"]) ** 2
            return total

        res = minimize(_cost, [0.0, 0.0], method="Nelder-Mead",
                       options={"xatol": 1e-7, "fatol": 0.01, "maxiter": 10000})
        f_B  = float(np.exp(res.x[0]))
        f_BA = float(np.exp(res.x[1]))
        rms_A = float(np.sqrt(_cost(res.x) / len(meas)))

        # Display B and B/A at 1000°C wet for reference
        p_w_ref = DEAL_GROVE_LIBRARY[(OxidationType.WET, orientation)]
        T_K_ref = 1273.15
        B_lit  = p_w_ref.B_pre  * np.exp(-p_w_ref.B_Ea  / (K_B_EV * T_K_ref))
        BA_lit = p_w_ref.BA_pre * np.exp(-p_w_ref.BA_Ea / (K_B_EV * T_K_ref))

        self._fit_result = dict(
            f_B=f_B, f_BA=f_BA, rms_A=rms_A, n=len(meas),
            orientation=orientation, model=model, applied=False,
        )

        sign_B  = "↑" if f_B  > 1 else "↓"
        sign_BA = "↑" if f_BA > 1 else "↓"
        self._lbl_fB.setText(f"{f_B:.4f}  {sign_B}  ({(f_B - 1)*100:+.1f}%)")
        self._lbl_fBA.setText(f"{f_BA:.4f}  {sign_BA}  ({(f_BA - 1)*100:+.1f}%)")
        self._lbl_B.setText(
            f"{B_lit * f_B:.5f}   (lit: {B_lit:.5f})")
        self._lbl_BA.setText(
            f"{BA_lit * f_BA:.3f}   (lit: {BA_lit:.3f})")
        self._lbl_rms.setText(f"{rms_A:.1f} Å")
        self._lbl_n.setText(str(len(meas)))
        self._status_lbl.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 10px;")
        self._status_lbl.setText(
            "Fit complete. Click 'Apply Calibration to Session' to use.")
        self._plot_fit(meas, f_B, f_BA, orientation, model)

    # ------------------------------------------------------------------
    # Apply / persist
    # ------------------------------------------------------------------

    def _apply_calibration(self):
        if not self._fit_result:
            QMessageBox.information(self, "No Fit",
                                    "Run a fit first before applying.")
            return
        self._fit_result["applied"] = True
        self._status_lbl.setStyleSheet(
            f"color: {COLORS['accent_green']}; font-size: 10px;")
        self._status_lbl.setText(
            f"[ACTIVE]  B×{self._fit_result['f_B']:.4f}  "
            f"B/A×{self._fit_result['f_BA']:.4f}  "
            f"RMS {self._fit_result['rms_A']:.0f} Å")
        self.calibration_applied.emit(self._fit_result)

    def _clear_calibration(self):
        if self._fit_result:
            self._fit_result["applied"] = False
        self._status_lbl.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 10px;")
        self._status_lbl.setText("No calibration applied — using literature values.")
        self.calibration_applied.emit(None)

    def _save_calibration(self):
        if not self._fit_result:
            QMessageBox.information(self, "No Calibration", "Run a fit first.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Calibration",
            str(Path.home() / "furnace_calibration.json"),
            "JSON files (*.json)",
        )
        if not path:
            return
        payload = {
            "f_B":        self._fit_result["f_B"],
            "f_BA":       self._fit_result["f_BA"],
            "rms_A":      self._fit_result["rms_A"],
            "n_points":   self._fit_result["n"],
            "orientation": self._fit_result["orientation"].value,
            "model":       self._fit_result["model"].value,
        }
        with open(path, "w") as f:
            json.dump(payload, f, indent=2)
        self._status_lbl.setText(f"Saved: {Path(path).name}")

    def _load_calibration(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Calibration",
            str(Path.home()),
            "JSON files (*.json)",
        )
        if not path:
            return
        try:
            with open(path) as f:
                d = json.load(f)
            ori_map = {o.value: o for o in CrystalOrientation}
            mod_map = {m.value: m for m in OxidationModel}
            self._fit_result = dict(
                f_B=d["f_B"], f_BA=d["f_BA"],
                rms_A=d.get("rms_A", 0.0),
                n=d.get("n_points", "?"),
                orientation=ori_map.get(d.get("orientation", ""),
                                        CrystalOrientation.SI_100),
                model=mod_map.get(d.get("model", ""),
                                   OxidationModel.DEAL_GROVE),
                applied=False,
            )
            self._lbl_fB.setText(f"{d['f_B']:.4f}  ({(d['f_B']-1)*100:+.1f}%)")
            self._lbl_fBA.setText(f"{d['f_BA']:.4f}  ({(d['f_BA']-1)*100:+.1f}%)")
            self._lbl_rms.setText(f"{d.get('rms_A', 0):.1f} Å")
            self._lbl_n.setText(str(d.get("n_points", "?")))
            self._status_lbl.setText(
                f"Loaded from {Path(path).name}. Click Apply to activate.")
        except Exception as e:
            QMessageBox.warning(self, "Load Error", str(e))

    # ------------------------------------------------------------------
    # Plots
    # ------------------------------------------------------------------

    def _draw_empty_plot(self):
        self._fig.clf()
        self._fig.set_facecolor(COLORS["bg_secondary"])
        ax = self._fig.add_subplot(111)
        ax.set_facecolor(COLORS["bg_card"])
        for sp in ax.spines.values():
            sp.set_color(COLORS["border"])
        ax.text(0.5, 0.5,
                "Enter calibration data and click\n'Fit B and B/A' to see results here.",
                ha="center", va="center", transform=ax.transAxes,
                color=COLORS["text_secondary"], fontsize=9)
        ax.set_xticks([]); ax.set_yticks([])
        self._fig.tight_layout(pad=1.2)
        self._canvas.draw()

    def _plot_fit(self, meas: list[dict], f_B: float, f_BA: float,
                  orientation, model):
        self._fig.clf()
        self._fig.set_facecolor(COLORS["bg_secondary"])
        ax = self._fig.add_subplot(111)
        ax.set_facecolor(COLORS["bg_card"])
        for sp in ax.spines.values():
            sp.set_color(COLORS["border"])

        atm_colors = {
            "Dry O₂":              COLORS.get("ox_dry",      "#E8A838"),
            "Wet (Steam)":          COLORS.get("ox_wet",      "#4FA3E0"),
            "Mixed (Steam + O₂)":  COLORS.get("accent_teal", "#2ABFBF"),
        }
        seen_labels: set[str] = set()
        measured_vals, predicted_vals = [], []

        for m in meas:
            p_sc = make_cal_params(m, orientation, f_B, f_BA)
            try:
                pred = oxide_thickness(
                    m["temp_C"], m["time_min"] / 60.0,
                    m["ox_type"], orientation, m["init_A"],
                    model, params=p_sc,
                    steam_fraction=m["steam_frac"],
                ).thickness_A
            except Exception:
                continue
            measured_vals.append(m["measured_A"])
            predicted_vals.append(pred)
            lbl = m["atm_text"] if m["atm_text"] not in seen_labels else None
            if lbl:
                seen_labels.add(lbl)
            ax.scatter(
                [m["measured_A"]], [pred],
                color=atm_colors.get(m["atm_text"], "#aaaaaa"),
                s=60, zorder=5, edgecolors="white", linewidths=0.5,
                label=lbl,
            )

        if measured_vals:
            measured_arr  = np.array(measured_vals)
            predicted_arr = np.array(predicted_vals)
            lo = min(measured_arr.min(), predicted_arr.min()) * 0.92
            hi = max(measured_arr.max(), predicted_arr.max()) * 1.08
            ax.plot([lo, hi], [lo, hi],
                    color=COLORS["border"], linewidth=1.2,
                    linestyle="--", zorder=2, label="1:1 line")

            rms_A = float(np.sqrt(np.mean((predicted_arr - measured_arr) ** 2)))
            # Draw ±RMS error band
            ax.fill_between([lo, hi],
                            [lo - rms_A, hi - rms_A],
                            [lo + rms_A, hi + rms_A],
                            alpha=0.10, color=COLORS["border"], zorder=1,
                            label=f"±{rms_A:.0f} Å RMS band")

        ax.set_xlabel(r"Measured thickness ($\AA$)", color=COLORS["text_secondary"])
        ax.set_ylabel(r"Fitted thickness ($\AA$)", color=COLORS["text_secondary"])
        rms_disp = float(np.sqrt(
            np.mean((np.array(predicted_vals) - np.array(measured_vals))**2)
        )) if measured_vals else 0.0
        ax.set_title(
            fr"Fit Quality  |  RMS = {rms_disp:.0f} Å"
            "\n"
            fr"$B\times${f_B:.4f}   $B/A\times${f_BA:.4f}",
            color=COLORS["text_primary"], fontsize=9,
        )
        ax.tick_params(colors=COLORS["text_secondary"], labelsize=8)
        ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(4))
        ax.yaxis.set_minor_locator(ticker.AutoMinorLocator(4))
        ax.grid(True, which="major", alpha=0.22, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        if seen_labels:
            ax.legend(fontsize=8, facecolor=COLORS["bg_card"],
                      labelcolor=COLORS["text_primary"]).set_draggable(True)
        self._fig.tight_layout(pad=1.2)
        self._canvas.draw()


# ---------------------------------------------------------------------------
# Metadata dialog — shown after CSV load to get T, time, atmosphere
# ---------------------------------------------------------------------------

class _CsvMetaDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("CSV Measurement Details")
        self.setMinimumWidth(300)
        v = QVBoxLayout(self)
        note = QLabel(
            "Specify the process conditions for the measurements in this file.\n"
            "All rows will be assigned the same T, time, and atmosphere.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 10px;")
        v.addWidget(note)

        f = QFormLayout()
        self._T_spin = QDoubleSpinBox()
        self._T_spin.setRange(400, 1150); self._T_spin.setValue(1000)
        self._T_spin.setSuffix(" °C");   self._T_spin.setDecimals(0)
        self._T_spin.setSingleStep(10)
        f.addRow("Temperature:", self._T_spin)

        self._t_spin = QDoubleSpinBox()
        self._t_spin.setRange(0.1, 1440); self._t_spin.setValue(60)
        self._t_spin.setSuffix(" min");   self._t_spin.setDecimals(1)
        f.addRow("Hold time:", self._t_spin)

        self._atm_combo = QComboBox()
        self._atm_combo.addItems(CalibrationWidget._ATM_LIST)
        self._atm_combo.setCurrentIndex(1)  # default Wet
        f.addRow("Atmosphere:", self._atm_combo)
        v.addLayout(f)

        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok |
            QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def get_values(self) -> tuple[float, float, str]:
        return (self._T_spin.value(),
                self._t_spin.value(),
                self._atm_combo.currentText())


# ---------------------------------------------------------------------------
# Filmetrics FILMeasure / generic CSV parser
# ---------------------------------------------------------------------------

def _parse_filmetrics_csv(path: str) -> list[float]:
    """
    Return a list of oxide thickness values in Å from a Filmetrics or generic CSV.

    Detection order:
    1. Column header contains "thickness":
       - "(a)" or "(å)" or "(angstrom)" in header → values are already Å
       - "(nm)" in header → multiply by 10
       - no unit → values > 500 assumed Å, ≤ 500 assumed nm × 10
    2. No header or no matching column → try to parse the entire file as
       one numeric value per line (bare single-column format).
    """
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(fh, dialect)
        all_rows = [r for r in reader if any(c.strip() for c in r)]

    if not all_rows:
        raise ValueError("File is empty.")

    # --- Try to find a thickness column ---
    header = [c.strip().lower() for c in all_rows[0]]
    thick_col = -1
    unit_nm   = False
    unit_A    = False
    for i, h in enumerate(header):
        if "thickness" in h:
            thick_col = i
            h_lower = h
            if any(u in h_lower for u in ("(a)", "(å)", "angstrom", "(a)")):
                unit_A = True
            elif "(nm)" in h_lower or "nm" in h_lower:
                unit_nm = True
            break

    values: list[float] = []

    if thick_col >= 0:
        # Header row found — parse data rows
        for row in all_rows[1:]:
            if thick_col >= len(row):
                continue
            cell = row[thick_col].strip().replace(",", "")
            try:
                val = float(cell)
            except ValueError:
                continue
            if unit_nm:
                val *= 10.0
            elif not unit_A:
                # Auto-detect: small values are likely nm
                if val <= 500:
                    val *= 10.0
            if val > 0:
                values.append(val)
    else:
        # No recognized header — try parsing whole file as numeric lines
        for row in all_rows:
            for cell in row:
                cell = cell.strip().replace(",", "")
                try:
                    val = float(cell)
                    if val > 0:
                        # Auto-detect unit
                        if val <= 500:
                            val *= 10.0
                        values.append(val)
                        break   # one value per line
                except ValueError:
                    continue

    if not values:
        raise ValueError(
            "No positive thickness values found.\n"
            "Expected a CSV column named 'Thickness (A)', 'Thickness (nm)', "
            "or 'Thickness'.\n"
            f"File: {path}"
        )
    return values
