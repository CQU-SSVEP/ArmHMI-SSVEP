"""Read-only operator preview for non-frequency predictions."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QWidget

from .style import BLUE, CENTER, INK, MUTED, PAPER


def compact(value):
    if value is None:
        return "—"
    if isinstance(value, list):
        return f"{len(value)} 维"
    if isinstance(value, (float, int)):
        return f"{value:.4g}"
    return str(value)


class Values(QWidget):
    """Bar length represents relative magnitude. The tooltip preserves signed values."""
    def __init__(self):
        super().__init__()
        self.setMinimumSize(354, 234)
        self.names = ()
        self.set_value(None)

    def set_value(self, value):
        self.value = value
        self.setToolTip("" if value is None else str(value))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        value = self.value
        if not isinstance(value, list) or not value:
            p.setPen(QColor(MUTED if value is None else INK))
            p.setFont(QFont("Segoe UI", 11 if value is None else 19))
            p.drawText(self.rect(), CENTER | Qt.TextFlag.TextWordWrap,
                       "等待算法输出" if value is None else compact(value))
            return
        limit = min(len(value), max(1, h // 34))
        numeric = all(isinstance(x, (int, float)) for x in value)
        scale = (max(map(abs, value)) or 1) if numeric else 1
        row = (h - (24 if limit < len(value) else 0)) / limit
        p.setFont(QFont("Segoe UI", 11))
        for i, x in enumerate(value[:limit]):
            y = (i + .5) * row
            name = self.names[i] if i < len(self.names) else f"维度 {i+1}"
            p.setPen(QColor(INK))
            p.drawText(QRectF(0, y-14, 74, 28), Qt.AlignmentFlag.AlignVCenter, name)
            p.drawText(QRectF(w-94, y-14, 94, 28),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, compact(x))
            if numeric:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(PAPER))
                p.drawRoundedRect(QRectF(76, y-5, w-174, 10), 5, 5)
                p.setBrush(QColor(BLUE))
                p.drawRoundedRect(QRectF(76, y-5, (w-174)*abs(x)/scale, 10), 5, 5)
        if limit < len(value):
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, h-24, w, 24), CENTER, f"前 {limit} / {len(value)} 维   ·   悬停查看全部")
