#!/usr/bin/env python3
"""
TCR Furnace Modeler — entry point.

Usage:
    python main.py
"""
import sys
import os

# Ensure src/ is importable from project root
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt, qInstallMessageHandler, QtMsgType


def _qt_message_handler(msg_type, context, message):
    # Qt6 on Windows emits a spurious warning when QSS pixel font sizes are
    # converted to point sizes internally. Suppress it; font rendering is fine.
    if "Point size <= 0" in message:
        return
    if msg_type in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        print(f"Qt: {message}", file=sys.stderr)

from src.ui.theme import apply_theme
from src.ui.main_window import MainWindow
from src.config import APP_NAME


def main():
    qInstallMessageHandler(_qt_message_handler)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion("1.2.0")
    app.setOrganizationName("UCSB ECE Teaching Cleanroom")

    apply_theme(app)

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
