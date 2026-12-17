import math

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame


class SSVEPBlock(QFrame):
    """保存单个刺激块的参数并绘制当前颜色，相位单位为弧度。"""

    frequency_changed = Signal(float)
    show_frequency_changed = Signal(bool)

    def __init__(
        self, frequency=10.0, phase=0.0, contrast=0.5, size=150, parent=None, *, name="刺激块", show_frequency=True
    ):
        super().__init__(parent)
        self.name = name
        self._frequency = frequency
        self._show_frequency = bool(show_frequency)
        self.phase = phase
        self.contrast = contrast
        self.default_color = QColor("#808080")
        self.color = QColor(self.default_color)
        self.setFixedSize(size, size)

    @property
    def frequency(self):
        return self._frequency

    @frequency.setter
    def frequency(self, value):
        if value != self._frequency:
            self._frequency = value
            self.frequency_changed.emit(value)

    @property
    def show_frequency(self):
        return self._show_frequency

    @show_frequency.setter
    def show_frequency(self, value):
        visible = bool(value)
        if visible != self._show_frequency:
            self._show_frequency = visible
            self.show_frequency_changed.emit(visible)

    def set_color(self, color):
        color = QColor(color)
        if not color.isValid():
            raise ValueError("无效的刺激块颜色")
        if self.color != color:
            self.color = color
            self.update()

    def set_gray(self, gray):
        level = max(0, min(255, round(gray)))
        self.set_color(QColor(level, level, level))

    def set_stimulus_frame(self, elapsed):
        wave = math.sin(math.tau * self.frequency * elapsed + self.phase)
        self.set_gray(127.5 * (1.0 + self.contrast * wave))

    def reset(self):
        self.set_color(self.default_color)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.color)
        radius = min(12.0, self.width() / 4.0)
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        painter.end()
