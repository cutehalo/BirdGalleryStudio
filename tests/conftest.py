"""Shared pytest hooks to ensure clean Qt6/PySide6 teardown on Windows & macOS CI."""

from __future__ import annotations

import gc


def pytest_sessionfinish(session, exitstatus) -> None:  # noqa: ARG001
    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            app.closeAllWindows()
            app.processEvents()
            gc.collect()
            app.processEvents()
    except Exception:
        pass
