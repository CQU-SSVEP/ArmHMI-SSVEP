"""Keep the offscreen application alive until both independent windows are gone."""
import unittest

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication


class QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance()
        if cls.app is None:
            cls.app = QApplication([])
            cls.addClassCleanup(cls.app.shutdown)
            cls.addClassCleanup(cls.dispose_windows)

    @classmethod
    def dispose_windows(cls):
        # These tests drive tick() manually, so there is no exec() to release widgets.
        for widget in cls.app.topLevelWidgets():
            if widget.parent() is None:
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
