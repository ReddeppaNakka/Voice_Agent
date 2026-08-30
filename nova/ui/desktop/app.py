"""Desktop UI entry point.

PySide6 is an optional dependency; nothing Qt-related is imported until
:func:`launch_ui` runs, so this module is always importable.
"""
from __future__ import annotations

import sys
from typing import Any

MISSING_PYSIDE_MESSAGE = "The desktop UI needs PySide6: pip install nova[ui]  (or pip install PySide6)"


def pyside_available() -> bool:
    """Return ``True`` when PySide6 can be imported."""
    try:
        import PySide6  # noqa: F401
    except ImportError:
        return False
    return True


def launch_ui(container: Any, argv: list[str] | None = None) -> int:
    """Start the Qt event loop for ``container``. Returns the process exit code.

    Prints a friendly hint and returns ``1`` when PySide6 is not installed.
    """
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print(MISSING_PYSIDE_MESSAGE)
        return 1

    from nova.ui.desktop.main_window import MainWindow
    from nova.ui.themes import qss_for

    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("NOVA")
    app.setOrganizationName("NOVA")
    app.setStyleSheet(qss_for(container.config.ui.theme))
    window = MainWindow(container)
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    window.show()
    try:
        return int(app.exec())
    finally:
        try:
            container.close()
        except Exception:  # noqa: BLE001 - best-effort shutdown
            pass


__all__ = ["launch_ui", "pyside_available", "MISSING_PYSIDE_MESSAGE"]
