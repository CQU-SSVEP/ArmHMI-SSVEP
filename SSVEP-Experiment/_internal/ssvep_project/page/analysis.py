from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QColorDialog, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QLayout, QPushButton, QSpinBox, QVBoxLayout, QWidget,QFileDialog
)

import mne
from mne.preprocessing import ICA
from mne.time_frequency import tfr_morlet
import matplotlib.pyplot as plt

class AnalysisPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        ui_path = Path(__file__).resolve().parent.parent / "ui" / "analysis.ui"
        self.ui = QUiLoader().load(str(ui_path), self)

        self.ui.openfileButton.clicked.connect(self.openfile)
        self.ui.showButton.clicked.connect(self.show_out)

        self.eeg_figure = None

    def openfile(self):
        file_path,_ = QFileDialog.getOpenFileName(self, "选择数据文件")

        match Path(file_path).suffix.lower():
            case ".set":
                self.raw = mne.io.read_raw_eeglab(file_path, preload=True)
            case ".gdf":
                self.raw = mne.io.read_raw_gdf(file_path, preload=True)


    def show_out(self):
        # self.raw.plot(duration=5, n_channels=32, clipping=None,block=True)
        with mne.viz.use_browser_backend("matplotlib"):
            figure = self.raw.plot(show=False, duration=5, n_channels=8)

        if self.eeg_figure is not None:
            old_canvas = self.eeg_figure.canvas
            self.plot_layout.removeWidget(old_canvas)
            old_canvas.hide()
            plt.close(self.eeg_figure)
            old_canvas.deleteLater()

        self.eeg_figure = figure
        canvas = figure.canvas
        self.plot_layout.addWidget(canvas)
        canvas.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

