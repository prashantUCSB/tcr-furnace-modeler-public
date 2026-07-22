"""
Main application window for TCR Furnace Modeler.

Layout:
  Menu bar → File | Tools | Help
  Tab bar  → Furnace Setup | Oxidation | Diffusion | Comparison
  Status bar (bottom)

Furnace panel feeds geometry/setpoint to Oxidation and Diffusion panels.
"""
from __future__ import annotations

import sys
import os
import json
from PyQt6.QtWidgets import (
    QMainWindow, QTabWidget, QStatusBar, QMenuBar, QMenu,
    QFileDialog, QMessageBox, QWidget, QDialog, QVBoxLayout,
    QTextEdit, QPushButton, QLabel, QApplication, QProgressBar,
)
from PyQt6.QtGui import QAction, QKeySequence, QFont
from PyQt6.QtCore import Qt, QTimer

from src.config import APP_NAME, APP_VERSION, APP_AUTHOR, RECIPES_DIR
from src.ui.panels.furnace_panel import FurnacePanel
from src.ui.panels.oxidation_panel import OxidationPanel
from src.ui.panels.diffusion_panel import DiffusionPanel
from src.ui.panels.designer_panel import ExperimentDesignerPanel
from src.utils.recipe_manager import save_recipe, load_recipe, list_recipes
from src.ui.theme import COLORS


class MainWindow(QMainWindow):
    """Top-level application window."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.resize(1400, 900)
        self.setMinimumSize(1100, 700)

        self._build_menu()
        self._build_tabs()
        self._build_status_bar()
        self._connect_panels()

        self.status_bar.showMessage(
            f"Ready  —  {APP_NAME} v{APP_VERSION}  |  {APP_AUTHOR}", 0
        )

    # ------------------------------------------------------------------
    def _build_menu(self):
        mb = self.menuBar()

        # File menu
        file_menu = mb.addMenu("&File")

        act_save_furnace = QAction("Save Furnace Config…", self)
        act_save_furnace.setToolTip("Save all furnace parameters to a named JSON file")
        act_save_furnace.triggered.connect(self._save_furnace_config)
        file_menu.addAction(act_save_furnace)

        act_load_furnace = QAction("Load Furnace Config…", self)
        act_load_furnace.setToolTip("Load furnace parameters from a previously saved JSON file")
        act_load_furnace.triggered.connect(self._load_furnace_config)
        file_menu.addAction(act_load_furnace)

        file_menu.addSeparator()

        act_save_ox = QAction("Save Oxidation Recipe…", self)
        act_save_ox.setShortcut(QKeySequence("Ctrl+S"))
        act_save_ox.triggered.connect(self._save_oxidation_recipe)
        file_menu.addAction(act_save_ox)

        act_save_diff = QAction("Save Diffusion Recipe…", self)
        act_save_diff.setShortcut(QKeySequence("Ctrl+Shift+S"))
        act_save_diff.triggered.connect(self._save_diffusion_recipe)
        file_menu.addAction(act_save_diff)

        file_menu.addSeparator()

        act_load = QAction("Load Recipe…", self)
        act_load.setShortcut(QKeySequence("Ctrl+O"))
        act_load.triggered.connect(self._load_recipe)
        file_menu.addAction(act_load)

        file_menu.addSeparator()

        act_export = QAction("Export Results…", self)
        act_export.setShortcut(QKeySequence("Ctrl+E"))
        act_export.setToolTip(
            "Save the active tab's last result as a timestamped folder under "
            "exports/ — summary.csv, data.json, recipe.json, and all plot PNGs."
        )
        act_export.triggered.connect(self._export_results)
        file_menu.addAction(act_export)

        file_menu.addSeparator()

        act_quit = QAction("Exit", self)
        act_quit.setShortcut(QKeySequence("Ctrl+Q"))
        act_quit.triggered.connect(self.close)
        file_menu.addAction(act_quit)

        # Tools menu
        tools_menu = mb.addMenu("&Tools")

        act_import_meas = QAction("Import Measurement Data…", self)
        act_import_meas.triggered.connect(self._import_measurements)
        tools_menu.addAction(act_import_meas)

        act_compare = QAction("Compare Two Recipes…", self)
        act_compare.triggered.connect(lambda: self.tabs.setCurrentIndex(3))
        tools_menu.addAction(act_compare)

        tools_menu.addSeparator()

        act_fit = QAction("Fit Model to Measurements…", self)
        act_fit.triggered.connect(self._fit_model)
        tools_menu.addAction(act_fit)

        tools_menu.addSeparator()

        act_autosave_all = QAction("Auto-save All Calculations", self)
        act_autosave_all.setCheckable(True)
        act_autosave_all.setToolTip(
            "Bulk on/off switch for the 'Auto-save results' checkbox in the\n"
            "Oxidation and Diffusion panels. Each panel's checkbox can still\n"
            "be toggled individually afterwards."
        )
        act_autosave_all.toggled.connect(self._set_autosave_all)
        tools_menu.addAction(act_autosave_all)

        # Help menu
        help_menu = mb.addMenu("&Help")

        act_guide = QAction("User Guide", self)
        act_guide.setShortcut(QKeySequence("F1"))
        act_guide.triggered.connect(self._show_user_guide)
        help_menu.addAction(act_guide)

        act_phys = QAction("Physics Reference", self)
        act_phys.triggered.connect(self._show_physics_ref)
        help_menu.addAction(act_phys)

        help_menu.addSeparator()

        act_about = QAction("About", self)
        act_about.triggered.connect(self._show_about)
        help_menu.addAction(act_about)

    def _build_tabs(self):
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(True)  # drag tabs to reorder

        self.furnace_panel = FurnacePanel()
        self.oxidation_panel = OxidationPanel()
        self.diffusion_panel = DiffusionPanel()
        self.designer_panel = ExperimentDesignerPanel()

        self.tabs.addTab(self.furnace_panel, "⚙  Furnace Setup")
        self.tabs.addTab(self.oxidation_panel, "🔥  Oxidation")
        self.tabs.addTab(self.diffusion_panel, "⚗  Diffusion / Doping")
        self.tabs.addTab(self.designer_panel, "🧪  Experiment Designer")

        self.setCentralWidget(self.tabs)

    def _build_status_bar(self):
        self.status_bar = QStatusBar()
        self.status_bar.setFont(QFont("Segoe UI", 9))

        self._prog_label = QLabel("")
        self._prog_label.setFixedWidth(190)
        self._prog_label.setVisible(False)

        self._progress_bar = QProgressBar()
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setFixedWidth(220)
        self._progress_bar.setFixedHeight(18)
        self._progress_bar.setTextVisible(True)
        self._progress_bar.setFormat("%p%")
        self._progress_bar.setVisible(False)

        self._cancel_btn = QPushButton("✕  Cancel")
        self._cancel_btn.setFixedWidth(88)
        self._cancel_btn.setFixedHeight(24)
        self._cancel_btn.setToolTip("Cancel current calculation")
        self._cancel_btn.setVisible(False)
        self._cancel_btn.clicked.connect(self._on_cancel)

        self.status_bar.addPermanentWidget(self._prog_label)
        self.status_bar.addPermanentWidget(self._progress_bar)
        self.status_bar.addPermanentWidget(self._cancel_btn)
        self.setStatusBar(self.status_bar)
        self._computing_panel = None

    def _connect_panels(self):
        # When furnace config changes, propagate to oxidation and diffusion panels
        def _on_furnace_change():
            g = self.furnace_panel.get_geometry()
            s = self.furnace_panel.get_setpoint()
            f = self.furnace_panel.get_flow_config()
            sch = self.furnace_panel.get_schedule()
            self.oxidation_panel.update_furnace_config(g, s, f, sch)
            self.diffusion_panel.update_furnace_config(g, s, f, sch)
            self.designer_panel.update_furnace_config(g, s, f, sch)
            self.status_bar.showMessage("Furnace config updated", 3000)

        self.furnace_panel.config_changed.connect(_on_furnace_change)
        _on_furnace_change()  # initial sync

        # Status updates from calculation panels
        self.oxidation_panel.result_ready.connect(
            lambda r: self.status_bar.showMessage(
                f"Oxidation: {r.thickness_A:.1f} Å  |  {r.model.value}", 6000
            )
        )
        self.diffusion_panel.result_ready.connect(
            lambda r: self.status_bar.showMessage(
                f"Diffusion: Rsh = {r.sheet_resistance_ohm_sq:.2f} Ω/sq  "
                f"x_j = {r.junction_depth_um:.3f} μm", 6000
            )
        )

        # Progress bar wiring — each panel signals start / progress / finish
        for panel, label in [
            (self.oxidation_panel, "Oxidation…"),
            (self.diffusion_panel, "Diffusion…"),
            (self.designer_panel,  "Experiment Designer…"),
        ]:
            panel.computation_started.connect(
                lambda lbl=label, p=panel: self._on_computation_started(lbl, p))
            panel.computation_finished.connect(self._on_computation_finished)
            panel.progress_updated.connect(self._progress_bar.setValue)

        # Auto-save confirmations (Oxidation / Diffusion only — the two panels
        # with a discrete "Calculate" action and an auto-save checkbox)
        self.oxidation_panel.export_saved.connect(self._on_export_saved)
        self.diffusion_panel.export_saved.connect(self._on_export_saved)

    def _on_export_saved(self, info: str):
        """info is either a folder path (success) or 'Auto-save failed: …'."""
        if info.startswith("Auto-save failed"):
            self.status_bar.showMessage(info, 6000)
        else:
            self.status_bar.showMessage(f"Auto-saved to: {info}", 5000)

    # ------------------------------------------------------------------
    # Progress bar helpers

    def _on_computation_started(self, label: str, panel):
        self._computing_panel = panel
        self._prog_label.setText(label)
        self._prog_label.setVisible(True)
        self._progress_bar.setValue(0)
        self._progress_bar.setVisible(True)
        self._cancel_btn.setVisible(True)

    def _on_computation_finished(self):
        self._computing_panel = None
        self._prog_label.setVisible(False)
        self._progress_bar.setVisible(False)
        self._cancel_btn.setVisible(False)

    def _on_cancel(self):
        if self._computing_panel is not None:
            self._computing_panel.cancel_calculation()

    # ------------------------------------------------------------------
    # Menu handlers

    def _save_furnace_config(self):
        """Save all furnace parameters to a user-chosen JSON file."""
        import os
        default_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
            "src", "data", "furnace_configs",
        )
        os.makedirs(default_dir, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Furnace Config", default_dir,
            "JSON Config (*.json);;All Files (*)",
        )
        if not path:
            return
        if not path.endswith(".json"):
            path += ".json"
        cfg = self.furnace_panel.get_config()
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
            self.status_bar.showMessage(f"Furnace config saved: {os.path.basename(path)}", 4000)
        except OSError as e:
            QMessageBox.critical(self, "Save Error", str(e))

    def _load_furnace_config(self):
        """Load furnace parameters from a previously saved JSON file."""
        import os
        default_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
            "src", "data", "furnace_configs",
        )
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Furnace Config", default_dir,
            "JSON Config (*.json);;All Files (*)",
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            self.furnace_panel.load_config(cfg)
            self.status_bar.showMessage(
                f"Furnace config loaded: {os.path.basename(path)}", 4000)
        except (OSError, json.JSONDecodeError) as e:
            QMessageBox.critical(self, "Load Error", str(e))

    def _save_oxidation_recipe(self):
        recipe = self.oxidation_panel.get_recipe()
        from PyQt6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "Save Recipe", "Recipe name:")
        if ok and name:
            path = save_recipe(name, recipe, category="oxidation")
            self.status_bar.showMessage(f"Saved: {path}", 4000)

    def _save_diffusion_recipe(self):
        recipe = self.diffusion_panel.get_recipe()
        from PyQt6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "Save Recipe", "Recipe name:")
        if ok and name:
            path = save_recipe(name, recipe, category="diffusion")
            self.status_bar.showMessage(f"Saved: {path}", 4000)

    def _load_recipe(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Recipe", RECIPES_DIR, "JSON Files (*.json)"
        )
        if not path:
            return
        try:
            data = load_recipe(path)
            params = data.get("parameters", {})
            cat = data.get("category", "")
            if cat == "oxidation":
                self.oxidation_panel.load_recipe(params)
                self.tabs.setCurrentIndex(1)
            elif cat == "diffusion":
                self.diffusion_panel.load_recipe(params)
                self.tabs.setCurrentIndex(2)
            self.status_bar.showMessage(f"Loaded: {data.get('name', path)}", 4000)
        except Exception as e:
            QMessageBox.critical(self, "Load Error", str(e))

    def _set_autosave_all(self, checked: bool):
        self.oxidation_panel.autosave_cb.setChecked(checked)
        self.diffusion_panel.autosave_cb.setChecked(checked)
        self.status_bar.showMessage(
            f"Auto-save {'enabled' if checked else 'disabled'} for Oxidation and Diffusion", 4000
        )

    def _export_results(self):
        """Export the active tab's last result: summary.csv + data.json +
        recipe.json + all plot PNGs into one timestamped folder under exports/."""
        idx = self.tabs.currentIndex()
        panel = self.tabs.currentWidget()
        process_type = {
            0: "furnace", 1: "oxidation", 2: "diffusion", 3: "experiment_design",
        }.get(idx, "export")

        if not hasattr(panel, "export_data"):
            QMessageBox.information(self, "Export Results",
                                     "This tab does not support exporting.")
            return

        export_dict = panel.export_data()
        if export_dict is None:
            QMessageBox.information(
                self, "Export Results",
                "Nothing to export yet — run a calculation on this tab first."
            )
            return

        from src.ui.export_manager import export_all
        try:
            folder = export_all(process_type, **export_dict)
        except OSError as e:
            QMessageBox.critical(self, "Export Error", str(e))
            return

        self.status_bar.showMessage(f"Exported to: {folder}", 6000)
        reply = QMessageBox.question(
            self, "Export Complete", f"Saved to:\n{folder}\n\nOpen the folder now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                os.startfile(str(folder))  # Windows — this app's target platform
            except (AttributeError, OSError):
                pass  # non-Windows or restricted environment — path is already shown above

    def _import_measurements(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import Measurements", "", "CSV Files (*.csv);;All Files (*)"
        )
        if path:
            self.status_bar.showMessage(f"Imported: {path}", 4000)

    def _fit_model(self):
        QMessageBox.information(
            self, "Fit Model",
            "Model fitting: import measurement data via Tools → Import Measurement Data, "
            "then re-run the calculation. Fitted parameters will appear in the results."
        )

    def _show_user_guide(self):
        guide_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                                  "docs", "USER_GUIDE.md")
        self._show_markdown_dialog("User Guide", guide_path)

    def _show_physics_ref(self):
        guide_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                                  "docs", "PROMPT_ENGINEERING.md")
        self._show_markdown_dialog("Physics Reference", guide_path)

    def _show_markdown_dialog(self, title: str, path: str):
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(800, 600)
        layout = QVBoxLayout(dlg)
        text_edit = QTextEdit()
        text_edit.setReadOnly(True)
        try:
            with open(path, "r", encoding="utf-8") as f:
                text_edit.setMarkdown(f.read())
        except FileNotFoundError:
            text_edit.setPlainText(f"[File not found: {path}]")
        layout.addWidget(text_edit)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(dlg.accept)
        layout.addWidget(close_btn)
        dlg.exec()

    def _show_about(self):
        QMessageBox.about(
            self, f"About {APP_NAME}",
            f"<b>{APP_NAME}</b><br>"
            f"Version {APP_VERSION}<br><br>"
            f"{APP_AUTHOR}<br><br>"
            "Comprehensive oxide growth and dopant diffusion simulator<br>"
            "for horizontal tube furnaces with solid planar diffusion sources.<br><br>"
            "Physics models:<br>"
            "• Deal-Grove (1965) — oxide growth<br>"
            "• Massoud et al. (1985) — thin oxide correction<br>"
            "• Fair (1975) — concentration-dependent diffusivity<br>"
            "• Tsai (1978) — boron diffusion model<br>"
            "• Saint-Gobain PH-1000N / BN-975/1000 source models<br><br>"
            "Built with Python 3, PyQt6, NumPy, SciPy, Matplotlib."
        )
