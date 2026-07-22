"""
Furnace Configuration Panel.

Allows the user to:
- Select furnace preset (MRL 906-HT, Lindberg Blue M, SH, Custom)
- Set tube dimensions, zone temperatures, TC positions
- Configure gas flows (N2, O2, bubbler)
- View temperature and flow profiles
- Configure thermal schedule (ramp, hold, cool)
"""
from __future__ import annotations

import json
import os
import numpy as np
import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
import matplotlib.pyplot as plt

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QGroupBox, QLabel, QComboBox, QDoubleSpinBox, QSpinBox,
    QPushButton, QCheckBox, QSplitter, QScrollArea, QFrame,
    QTabWidget,
)
from PyQt6.QtCore import Qt, pyqtSignal

from src.engines.furnace.temperature_profile import (
    FurnaceGeometry, FurnaceSetpoint, FURNACE_PRESETS,
    temperature_profile_full_tube, temperature_profile_boat,
    flat_zone_range, uniformity_across_boat,
)
from src.engines.furnace.bubbler import BubblerConfig, steam_partial_pressure_atm, condensation_risk, TCR_BUBBLER
from src.engines.furnace.flow_model import FlowConfig, oxidant_profile, peclet_number, model_recommendation, gas_velocity_cms
from src.engines.simulation.time_stepper import ThermalSchedule, thermal_shock_assessment
from src.ui.theme import COLORS


class FurnacePanel(QWidget):
    """Main furnace configuration panel."""

    # Emitted when any furnace parameter changes — triggers profile replot
    config_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.geometry = FurnaceGeometry()
        self.setpoint = FurnaceSetpoint()
        self.bubbler = BubblerConfig(**{k: getattr(TCR_BUBBLER, k)
                                        for k in TCR_BUBBLER.__dataclass_fields__})
        self.flow_config = FlowConfig()
        self.schedule = ThermalSchedule()
        self._build_ui()
        # Restore last-used config; fall back to MRL 906-HT preset if none saved yet
        if not self.autoload_config():
            self._load_preset("MRL 906-HT")
            self._refresh_plots()

    # ------------------------------------------------------------------
    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: scrollable parameter panel
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setMinimumWidth(260)
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(4, 4, 4, 4)
        left_layout.setSpacing(8)
        left_scroll.setWidget(left_widget)

        # Preset selector
        preset_box = QGroupBox("Furnace Preset")
        pf = QFormLayout(preset_box)
        pf.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        pf.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(FURNACE_PRESETS.keys()) + ["Custom"])
        self.preset_combo.currentTextChanged.connect(self._load_preset)
        pf.addRow("Furnace Model:", self.preset_combo)
        left_layout.addWidget(preset_box)

        # Tube geometry
        geo_box = QGroupBox("Tube Geometry")
        gf = QFormLayout(geo_box)
        gf.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        gf.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.tube_len = self._dspin(500, 2000, 1200, " mm", step=50, decimals=0)
        self.tube_len.setToolTip("Total heated tube length from sealed end to loading port (mm)")
        self.tube_id = self._dspin(40, 200, 100, " mm", step=5, decimals=0)
        self.tube_id.setToolTip("Tube inner diameter — sets gas velocity and flow model geometry")
        self.n_slots = self._spin(5, 50, 25)
        self.n_slots.setToolTip("Number of wafer/piece slots loaded in the boat")
        self.slot_pitch = self._dspin(3, 20, 6.35, " mm", step=0.5, decimals=2)
        self.slot_pitch.setToolTip("Center-to-center spacing between adjacent wafer slots (mm).\n1/4\" pitch = 6.35 mm")
        self.boat_start = self._dspin(100, 800, 350, " mm", step=10, decimals=0)
        self.boat_start.setToolTip(
            "Distance from sealed (gas-inlet) end of tube to the FIRST wafer slot (mm).\n"
            "Increase to push boat deeper into the center of the flat zone.")
        gf.addRow("Tube length:", self.tube_len)
        gf.addRow("Inner diameter:", self.tube_id)
        gf.addRow("Boat slots:", self.n_slots)
        gf.addRow("Slot pitch (center-center):", self.slot_pitch)
        gf.addRow("Boat start z (inlet→slot 1):", self.boat_start)
        left_layout.addWidget(geo_box)

        # Zone setpoints
        zone_box = QGroupBox("Zone Temperatures")
        zf = QFormLayout(zone_box)
        zf.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        zf.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.t_zone1 = self._dspin(400, 1100, 1000, " °C", decimals=0)
        self.t_zone1.setToolTip("Zone 1 thermocouple setpoint — rear/gas-inlet side of tube")
        self.t_zone2 = self._dspin(400, 1100, 1000, " °C", decimals=0)
        self.t_zone2.setToolTip(
            "Zone 2 setpoint — center / flat zone (this is your process temperature).\n"
            "This value propagates to Oxidation and Diffusion panels.")
        self.t_zone3 = self._dspin(400, 1100, 1000, " °C", decimals=0)
        self.t_zone3.setToolTip("Zone 3 thermocouple setpoint — front/loading end of tube")
        self.end_drop_inlet = self._dspin(0, 200, 40, " °C", decimals=0)
        self.end_drop_inlet.setToolTip(
            "Temperature drop at the gas-inlet (sealed/rear) end of the tube relative to Zone 1 setpoint.\n"
            "Typical: 30–60 °C due to heat loss through the tube end cap.")
        self.end_drop_load = self._dspin(0, 200, 60, " °C", decimals=0)
        self.end_drop_load.setToolTip(
            "Temperature drop at the loading (front/open) end of the tube relative to Zone 3 setpoint.\n"
            "Usually larger than inlet drop due to convective losses at the open end. Typical: 40–80 °C.")
        self.end_decay = self._dspin(10, 300, 80, " mm")
        self.end_decay.setToolTip(
            "Characteristic length (mm) over which the end-effect temperature drop recovers to the zone setpoint.\n"
            "Shorter → sharper transitions at tube ends. Typical: 60–100 mm.")
        self.tc_correction = self._dspin(0, 30, 8, " °C", decimals=0)
        self.tc_correction.setToolTip(
            "Correction subtracted from TC reading to get gas/wafer temperature.\n"
            "TCs measure the tube wall, which runs slightly hotter than the gas inside.\n"
            "Typical: 5–10 °C. Use 0 to match TC setpoint directly.")
        zf.addRow("Zone 1 — rear (inlet):", self.t_zone1)
        zf.addRow("Zone 2 — center (process):", self.t_zone2)
        zf.addRow("Zone 3 — front (load end):", self.t_zone3)
        zf.addRow("End drop at inlet:", self.end_drop_inlet)
        zf.addRow("End drop at load end:", self.end_drop_load)
        zf.addRow("End-effect decay length:", self.end_decay)
        zf.addRow("TC → gas temp correction:", self.tc_correction)
        left_layout.addWidget(zone_box)

        # Gas flow
        gas_box = QGroupBox("Gas Flows")
        gfl = QFormLayout(gas_box)
        gfl.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        gfl.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.o2_flow = self._dspin(0, 20, 2.0, " slm", step=0.5, decimals=1)
        self.n2_flow = self._dspin(0, 20, 5.0, " slm", step=0.5, decimals=1)
        self.bubbler_temp = self._dspin(20, 100, 100, " °C", decimals=0)
        self.flow_model_combo = QComboBox()
        self.flow_model_combo.addItems(["Plug Flow", "Axial Dispersion"])
        gfl.addRow("O₂ flow:", self.o2_flow)
        gfl.addRow("N₂ purge:", self.n2_flow)
        gfl.addRow("Bubbler temp:", self.bubbler_temp)
        gfl.addRow("Flow model:", self.flow_model_combo)
        left_layout.addWidget(gas_box)

        # Thermal schedule
        sched_box = QGroupBox("Thermal Schedule")
        sf = QFormLayout(sched_box)
        sf.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        sf.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.t_load = self._dspin(200, 900, 800, " °C", decimals=0)
        self.t_load.setToolTip(
            "Temperature at which wafers are pushed into the tube.\n"
            "Should be below 800 °C to avoid thermal shock.\n"
            "TCR standard: 800 °C.")
        self.ramp_rate = self._dspin(0.1, 100, 5.0, " °C/min", step=0.5, decimals=1)
        self.ramp_rate.setToolTip(
            "Rate at which furnace ramps from Load Temp to Process Temp.\n"
            "⚠ Keep ≤ 5 °C/min through the 550–750 °C slip zone to prevent wafer damage.\n"
            "TCR standard: 5 °C/min.")
        self.hold_time = self._dspin(1, 600, 60, " min")
        self.hold_time.setToolTip(
            "Time spent at process temperature (Zone 2 setpoint).\n"
            "Oxide growth and diffusion calculations use this value as the process time.\n"
            "Note: ramp also contributes to growth — use Full Thermal Cycle mode to account for it.")
        self.cool_rate = self._dspin(0, 100, 3.0, " °C/min", step=0.5, decimals=1)
        self.cool_rate.setToolTip(
            "Controlled cool-down rate after hold.\n"
            "Set to 0 for uncontrolled pull (instantaneous withdrawal at Unload Temp).\n"
            "⚠ ≤ 3 °C/min through 550–750 °C slip zone. TCR standard: 3 °C/min.")
        self.t_unload = self._dspin(100, 900, 800, " °C", decimals=0)
        self.t_unload.setToolTip(
            "Temperature at which wafers are pulled from the tube.\n"
            "Should be ≤ 800 °C. Wafers pulled below 800 °C are safe from thermal shock.\n"
            "TCR standard: 800 °C.")
        sf.addRow("Load temperature:", self.t_load)
        sf.addRow("Ramp rate (°C/min):", self.ramp_rate)
        sf.addRow("Hold time (process):", self.hold_time)
        sf.addRow("Cool rate (0 = pull):", self.cool_rate)
        sf.addRow("Unload temperature:", self.t_unload)
        left_layout.addWidget(sched_box)

        # Refresh / status
        self.refresh_btn = QPushButton("Update Profiles")
        self.refresh_btn.setProperty("class", "primary")
        self.refresh_btn.clicked.connect(self._refresh_plots)
        left_layout.addWidget(self.refresh_btn)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 10px;")
        left_layout.addWidget(self.status_label)
        left_layout.addStretch()

        # Right: plots
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)

        self.plot_tabs = QTabWidget()
        self.fig_T, self.ax_T = plt.subplots(figsize=(6, 3.5), facecolor=COLORS["bg_secondary"])
        self.canvas_T = FigureCanvasQTAgg(self.fig_T)
        self.fig_flow, self.ax_flow = plt.subplots(figsize=(6, 3.5), facecolor=COLORS["bg_secondary"])
        self.canvas_flow = FigureCanvasQTAgg(self.fig_flow)
        self.fig_sched, self.ax_sched = plt.subplots(figsize=(6, 3.5), facecolor=COLORS["bg_secondary"])
        self.canvas_sched = FigureCanvasQTAgg(self.fig_sched)

        self.plot_tabs.addTab(self.canvas_T, "Temperature Profile")
        self.plot_tabs.addTab(self.canvas_flow, "Gas Flow Profile")
        self.plot_tabs.addTab(self.canvas_sched, "Thermal Schedule")
        right_layout.addWidget(self.plot_tabs)

        # Stats
        self.stats_label = QLabel("Flat zone: — | ΔT across boat: — | Pe: —")
        self.stats_label.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 10px; padding: 4px;")
        right_layout.addWidget(self.stats_label)

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([360, 800])
        root.addWidget(splitter)

        # Connect all spinboxes to auto-refresh
        for w in (self.tube_len, self.tube_id, self.n_slots, self.slot_pitch,
                  self.boat_start, self.t_zone1, self.t_zone2, self.t_zone3,
                  self.end_drop_inlet, self.end_drop_load, self.end_decay,
                  self.tc_correction, self.o2_flow, self.n2_flow,
                  self.bubbler_temp, self.t_load, self.ramp_rate,
                  self.hold_time, self.cool_rate, self.t_unload):
            if hasattr(w, "valueChanged"):
                w.valueChanged.connect(self._on_param_change)

    def _dspin(self, lo, hi, val, suffix="", step=1.0, decimals=1):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setValue(val)
        s.setSuffix(suffix)
        s.setSingleStep(step)
        s.setDecimals(decimals)
        return s

    def _spin(self, lo, hi, val):
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setValue(val)
        return s

    def _on_param_change(self):
        self._sync_objects()
        self.config_changed.emit()
        self.autosave_config()

    def _sync_objects(self):
        """Sync widget values → engine objects."""
        self.geometry = FurnaceGeometry(
            tube_length_mm=self.tube_len.value(),
            tube_id_mm=self.tube_id.value(),
            n_slots=self.n_slots.value(),
            slot_pitch_mm=self.slot_pitch.value(),
            boat_start_mm=self.boat_start.value(),
        )
        self.setpoint = FurnaceSetpoint(
            zone_setpoints_C=[self.t_zone1.value(), self.t_zone2.value(), self.t_zone3.value()],
            end_drop_inlet_C=self.end_drop_inlet.value(),
            end_drop_load_C=self.end_drop_load.value(),
            end_decay_mm=self.end_decay.value(),
            tc_to_gas_correction_C=self.tc_correction.value(),
        )
        self.bubbler = BubblerConfig(water_temp_C=self.bubbler_temp.value())
        P_steam = steam_partial_pressure_atm(self.bubbler)
        self.flow_config = FlowConfig(
            o2_flow_slm=self.o2_flow.value(),
            n2_flow_slm=self.n2_flow.value(),
            steam_partial_pressure=P_steam,
            tube_id_mm=self.tube_id.value(),
            tube_length_mm=self.tube_len.value(),
            process_temp_C=self.t_zone2.value(),
            model=("axial_dispersion" if self.flow_model_combo.currentText() == "Axial Dispersion"
                   else "plug_flow"),
        )
        self.schedule = ThermalSchedule(
            T_load_C=self.t_load.value(),
            T_process_C=self.t_zone2.value(),
            ramp_rate_C_per_min=self.ramp_rate.value(),
            hold_time_min=self.hold_time.value(),
            cool_rate_C_per_min=self.cool_rate.value(),
            T_unload_C=self.t_unload.value(),
        )

    def _load_preset(self, preset_name: str):
        if preset_name not in FURNACE_PRESETS:
            return
        p = FURNACE_PRESETS[preset_name]
        self.tube_len.setValue(p.tube_length_mm)
        self.tube_id.setValue(p.tube_id_mm)
        self.n_slots.setValue(p.n_slots)
        self.slot_pitch.setValue(p.slot_pitch_mm)
        self.boat_start.setValue(p.boat_start_mm)
        self._sync_objects()
        self._refresh_plots()

    def _refresh_plots(self):
        self._sync_objects()
        self._plot_temperature()
        self._plot_flow()
        self._plot_schedule()
        self._update_stats()

    def _plot_temperature(self):
        ax = self.ax_T
        ax.clear()
        ax.set_facecolor(COLORS["bg_card"])
        self.fig_T.set_facecolor(COLORS["bg_secondary"])

        z, T = temperature_profile_full_tube(self.geometry, self.setpoint)
        pos_mm, T_boat = temperature_profile_boat(self.geometry, self.setpoint)

        ax.plot(z, T, color=COLORS["accent_blue"], linewidth=2, label="Tube profile")
        ax.scatter(pos_mm, T_boat, color=COLORS["accent_orange"], s=30, zorder=5, label="Wafer slots")

        # Flat zone shading
        z_lo, z_hi = flat_zone_range(self.geometry, self.setpoint, tolerance_C=2.0)
        if z_hi > z_lo:
            ax.axvspan(z_lo, z_hi, alpha=0.12, color=COLORS["accent_green"], label=f"±2 °C flat zone")

        ax.set_xlabel("Axial position (mm)", color=COLORS["text_secondary"])
        ax.set_ylabel(r"Gas temperature ($^\circ$C)", color=COLORS["text_secondary"])
        ax.set_title("Furnace Temperature Profile", color=COLORS["text_primary"])
        ax.tick_params(colors=COLORS["text_secondary"])
        ax.legend(fontsize=9, facecolor=COLORS["bg_card"], labelcolor=COLORS["text_primary"]).set_draggable(True)
        ax.minorticks_on()
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        self.fig_T.tight_layout()
        self.canvas_T.draw()

    def _plot_flow(self):
        # clf() destroys any previously-created twinx axes; prevents curves accumulating
        # across repeated calls when parameters change.
        self.fig_flow.clf()
        self.fig_flow.set_facecolor(COLORS["bg_secondary"])
        ax = self.fig_flow.add_subplot(111)
        self.ax_flow = ax
        ax.set_facecolor(COLORS["bg_card"])
        for sp in ax.spines.values():
            sp.set_color(COLORS["border"])

        # Full axial temperature profile drives both concentration and velocity
        z_mm, T_C = temperature_profile_full_tube(self.geometry, self.setpoint)
        T_K = T_C + 273.15

        # Oxidant mole fraction at inlet (constant along tube for Pe >> 1, no consumption)
        is_wet = self.flow_config.steam_partial_pressure > 0
        total_slm = self.flow_config.o2_flow_slm + self.flow_config.n2_flow_slm
        if is_wet:
            x_ox = min(self.flow_config.steam_partial_pressure / self.flow_config.tube_pressure_atm, 1.0)
            ox_label = r"H$_2$O (steam)"
            color = COLORS["ox_wet"]
        else:
            x_ox = (self.flow_config.o2_flow_slm / total_slm) if total_slm > 0 else 0.0
            ox_label = r"O$_2$"
            color = COLORS["ox_dry"]

        # Number density: n(z) = x_ox * P / (k_B * T(z))  [ideal gas, n ∝ 1/T]
        P_Pa = self.flow_config.tube_pressure_atm * 101325.0
        k_B = 1.380649e-23  # J/K
        n_cm3 = x_ox * P_Pa / (k_B * T_K) / 1e6   # molecules/cm³

        # Gas velocity: v(z) ∝ T(z) at constant P and mole flow
        T_proc_K = self.flow_config.process_temp_C + 273.15
        v_mean = gas_velocity_cms(self.flow_config)  # at process T
        v_z = v_mean * (T_K / T_proc_K)             # cm/s at each z

        # Primary axis — concentration
        line1, = ax.plot(z_mm, n_cm3 / 1e16, color=color, linewidth=2,
                         label=fr"[{ox_label}] ($\times 10^{{16}}$ cm$^{{-3}}$)")
        ax.set_ylabel(r"Oxidant concentration ($\times 10^{16}$ cm$^{-3}$)", color=color)
        ax.tick_params(axis="y", colors=color)
        ax.tick_params(axis="x", colors=COLORS["text_secondary"])

        # Secondary axis — velocity (fresh twinx on fresh axes — no accumulation)
        ax2 = ax.twinx()
        for sp in ax2.spines.values():
            sp.set_color(COLORS["border"])
        line2, = ax2.plot(z_mm, v_z, color=COLORS["accent_teal"], linewidth=1.5,
                          linestyle="--", label="Gas velocity (cm/s)")
        ax2.set_ylabel("Gas velocity (cm/s)", color=COLORS["accent_teal"])
        ax2.tick_params(axis="y", colors=COLORS["accent_teal"])

        # Highlight wafer boat region
        z0 = self.boat_start.value()
        z1 = z0 + (self.n_slots.value() - 1) * self.slot_pitch.value()
        ax.axvspan(z0, z1, alpha=0.08, color=COLORS["accent_orange"])
        ax.axvline(z0, color=COLORS["accent_orange"], linewidth=0.8, alpha=0.7, label="Wafer boat")
        ax.axvline(z1, color=COLORS["accent_orange"], linewidth=0.8, alpha=0.7)

        # Stats for title
        fr = oxidant_profile(self.flow_config)
        Pe = fr.peclet_number
        n_inlet = n_cm3[0]
        n_mid = n_cm3[len(n_cm3) // 2]
        drop_pct = 100.0 * (n_inlet - n_mid) / n_inlet if n_inlet > 0 else 0.0

        ax.set_xlabel("Axial position (mm)", color=COLORS["text_secondary"])
        ax.set_title(
            fr"Gas Flow  |  Pe = {Pe:.0f}  |  $\bar{{v}}$ = {v_mean:.1f} cm/s  |  "
            fr"$\Delta$[{ox_label}] inlet$\to$center: $-${drop_pct:.0f}% (thermal expansion)",
            color=COLORS["text_primary"], fontsize=9,
        )
        lines = [line1, line2]
        ax.legend(lines, [l.get_label() for l in lines],
                  fontsize=9, facecolor=COLORS["bg_card"], labelcolor=COLORS["text_primary"]).set_draggable(True)
        ax.minorticks_on()
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        self.fig_flow.tight_layout()
        self.canvas_flow.draw()

    def _plot_schedule(self):
        from src.engines.simulation.time_stepper import build_temperature_profile
        ax = self.ax_sched
        ax.clear()
        ax.set_facecolor(COLORS["bg_card"])
        self.fig_sched.set_facecolor(COLORS["bg_secondary"])

        t, T, t_ramp, t_cool = build_temperature_profile(self.schedule)
        ax.plot(t, T, color=COLORS["accent_teal"], linewidth=2)
        ax.axvline(t_ramp, color=COLORS["accent_orange"], linestyle="--", alpha=0.7, label="End ramp")
        ax.axvline(t_ramp + self.schedule.hold_time_min, color=COLORS["accent_red"],
                   linestyle="--", alpha=0.7, label="End hold")

        ax.set_xlabel("Time (min)", color=COLORS["text_secondary"])
        ax.set_ylabel(r"Temperature ($^\circ$C)", color=COLORS["text_secondary"])
        ax.set_title("Thermal Cycle Schedule", color=COLORS["text_primary"])
        ax.tick_params(colors=COLORS["text_secondary"])
        ax.legend(fontsize=9, facecolor=COLORS["bg_card"], labelcolor=COLORS["text_primary"]).set_draggable(True)
        ax.minorticks_on()
        ax.grid(True, which="major", alpha=0.25, color=COLORS["border"])
        ax.grid(True, which="minor", alpha=0.07, color=COLORS["border"])
        self.fig_sched.tight_layout()
        self.canvas_sched.draw()

    def _update_stats(self):
        uni = uniformity_across_boat(self.geometry, self.setpoint)
        z_lo, z_hi = flat_zone_range(self.geometry, self.setpoint)
        Pe = peclet_number(self.flow_config)
        shock = thermal_shock_assessment(self.schedule)
        cond = condensation_risk(self.bubbler)
        P_steam = steam_partial_pressure_atm(self.bubbler)

        stats_parts = [
            f"Flat zone: {z_lo:.0f}–{z_hi:.0f} mm",
            f"ΔT boat: {uni.get('ptv_C', 0):.1f} °C (PNU {uni.get('pnu_pct', 0):.2f}%)",
            f"Pe = {Pe:.1f}",
            f"P_steam = {P_steam:.3f} atm",
        ]
        self.stats_label.setText("   |   ".join(stats_parts))

        # Thermal shock warning
        warnings = shock["recommendations"]
        color = COLORS["accent_orange"] if shock["ramp_risk"] or shock["cool_risk"] else COLORS["text_secondary"]
        self.status_label.setStyleSheet(f"color: {color}; font-size: 10px;")
        warn_text = warnings[0] if warnings else ""
        if cond["condensation_risk"]:
            warn_text += f"\n⚠ Condensation risk: transport line at {cond['transport_temp_C']:.0f} °C < dew point {cond['dew_point_C']:.0f} °C"
        self.status_label.setText(warn_text)

    # ------------------------------------------------------------------
    # Furnace configuration persistence
    # ------------------------------------------------------------------

    def get_config(self) -> dict:
        """Serialize all furnace parameters to a plain dict."""
        return {
            "preset": self.preset_combo.currentText(),
            "tube_length_mm": self.tube_len.value(),
            "tube_id_mm": self.tube_id.value(),
            "n_slots": self.n_slots.value(),
            "slot_pitch_mm": self.slot_pitch.value(),
            "boat_start_mm": self.boat_start.value(),
            "zone1_C": self.t_zone1.value(),
            "zone2_C": self.t_zone2.value(),
            "zone3_C": self.t_zone3.value(),
            "end_drop_inlet_C": self.end_drop_inlet.value(),
            "end_drop_load_C": self.end_drop_load.value(),
            "end_decay_mm": self.end_decay.value(),
            "tc_to_gas_correction_C": self.tc_correction.value(),
            "o2_flow_slm": self.o2_flow.value(),
            "n2_flow_slm": self.n2_flow.value(),
            "bubbler_temp_C": self.bubbler_temp.value(),
            "flow_model": self.flow_model_combo.currentText(),
            "t_load_C": self.t_load.value(),
            "ramp_rate_C_per_min": self.ramp_rate.value(),
            "hold_time_min": self.hold_time.value(),
            "cool_rate_C_per_min": self.cool_rate.value(),
            "t_unload_C": self.t_unload.value(),
        }

    def export_data(self) -> dict | None:
        """Gather everything for File → Export Results… (manual export only —
        the furnace panel updates continuously, so it has no auto-save toggle)."""
        summary = {
            "Zone 1 / 2 / 3 (°C)": f"{self.t_zone1.value():.0f} / {self.t_zone2.value():.0f} / {self.t_zone3.value():.0f}",
            "Tube length (mm)": self.tube_len.value(),
            "Boat slots": self.n_slots.value(),
            "O2 flow (slm)": self.o2_flow.value(),
            "N2 flow (slm)": self.n2_flow.value(),
            "Ramp / Cool rate (°C/min)": f"{self.ramp_rate.value():.1f} / {self.cool_rate.value():.1f}",
        }
        figures = {
            "temperature_profile": self.fig_T,
            "gas_flow_profile": self.fig_flow,
            "thermal_schedule": self.fig_sched,
        }
        return dict(summary=summary, data=self.get_config(), recipe=self.get_config(),
                    figures=figures)

    def load_config(self, cfg: dict):
        """Restore all furnace parameters from a dict."""
        if "preset" in cfg:
            idx = self.preset_combo.findText(cfg["preset"])
            if idx >= 0:
                self.preset_combo.blockSignals(True)
                self.preset_combo.setCurrentIndex(idx)
                self.preset_combo.blockSignals(False)
        if "tube_length_mm"     in cfg: self.tube_len.setValue(cfg["tube_length_mm"])
        if "tube_id_mm"         in cfg: self.tube_id.setValue(cfg["tube_id_mm"])
        if "n_slots"            in cfg: self.n_slots.setValue(int(cfg["n_slots"]))
        if "slot_pitch_mm"      in cfg: self.slot_pitch.setValue(cfg["slot_pitch_mm"])
        if "boat_start_mm"      in cfg: self.boat_start.setValue(cfg["boat_start_mm"])
        if "zone1_C"            in cfg: self.t_zone1.setValue(cfg["zone1_C"])
        if "zone2_C"            in cfg: self.t_zone2.setValue(cfg["zone2_C"])
        if "zone3_C"            in cfg: self.t_zone3.setValue(cfg["zone3_C"])
        if "end_drop_inlet_C"   in cfg: self.end_drop_inlet.setValue(cfg["end_drop_inlet_C"])
        if "end_drop_load_C"    in cfg: self.end_drop_load.setValue(cfg["end_drop_load_C"])
        if "end_decay_mm"       in cfg: self.end_decay.setValue(cfg["end_decay_mm"])
        if "tc_to_gas_correction_C" in cfg: self.tc_correction.setValue(cfg["tc_to_gas_correction_C"])
        if "o2_flow_slm"        in cfg: self.o2_flow.setValue(cfg["o2_flow_slm"])
        if "n2_flow_slm"        in cfg: self.n2_flow.setValue(cfg["n2_flow_slm"])
        if "bubbler_temp_C"     in cfg: self.bubbler_temp.setValue(cfg["bubbler_temp_C"])
        if "flow_model"         in cfg:
            idx = self.flow_model_combo.findText(cfg["flow_model"])
            if idx >= 0: self.flow_model_combo.setCurrentIndex(idx)
        if "t_load_C"           in cfg: self.t_load.setValue(cfg["t_load_C"])
        if "ramp_rate_C_per_min" in cfg: self.ramp_rate.setValue(cfg["ramp_rate_C_per_min"])
        if "hold_time_min"      in cfg: self.hold_time.setValue(cfg["hold_time_min"])
        if "cool_rate_C_per_min" in cfg: self.cool_rate.setValue(cfg["cool_rate_C_per_min"])
        if "t_unload_C"         in cfg: self.t_unload.setValue(cfg["t_unload_C"])
        self._sync_objects()
        self._refresh_plots()

    def autosave_config(self):
        """Save current config to the last-used config file silently."""
        path = self._autosave_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.get_config(), f, indent=2)
        except OSError:
            pass  # non-critical; don't alert the user

    def autoload_config(self) -> bool:
        """Load last-used config if it exists. Returns True if loaded."""
        path = self._autosave_path()
        if not os.path.isfile(path):
            return False
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            self.load_config(cfg)
            return True
        except (OSError, json.JSONDecodeError):
            return False

    @staticmethod
    def _autosave_path() -> str:
        base = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))))
        return os.path.join(base, "src", "data", "furnace_configs", "last_config.json")

    # ------------------------------------------------------------------
    # Public accessors for other panels
    def get_geometry(self) -> FurnaceGeometry:
        self._sync_objects()
        return self.geometry

    def get_setpoint(self) -> FurnaceSetpoint:
        self._sync_objects()
        return self.setpoint

    def get_flow_config(self) -> FlowConfig:
        self._sync_objects()
        return self.flow_config

    def get_schedule(self) -> ThermalSchedule:
        self._sync_objects()
        return self.schedule

    def get_bubbler(self) -> BubblerConfig:
        self._sync_objects()
        return self.bubbler
