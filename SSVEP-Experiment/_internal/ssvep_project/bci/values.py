"""Read-only operator preview for non-frequency predictions."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from .style import BLUE, CENTER, INK, MUTED, PAPER, text_font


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
        self.setMinimumSize(250, 140)
        self.names = ()
        self.set_value(None)

    def set_value(self, value):
        self.value = value
        self.setToolTip("" if value is None else str(value))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        value = self.value
        if not isinstance(value, list) or not value:
            p.setFont(text_font(13 if value is None else 26))
            p.setPen(QColor(MUTED if value is None else INK))
            p.drawText(self.rect(), CENTER | Qt.TextFlag.TextWordWrap,
                       "开始后显示算法输出" if value is None else compact(value))
            p.end()
            return
        p.setFont(text_font(12))
        p.translate(10, 6)
        w, h = self.width() - 20, self.height() - 12
        limit = min(len(value), max(1, h // 20))
        numeric = all(isinstance(x, (int, float)) for x in value)
        scale = (max(map(abs, value)) or 1) if numeric else 1
        foot = 22 if limit < len(value) else 0
        row = min(34, (h - foot) / limit)
        for i, x in enumerate(value[:limit]):
            y = (i + .5) * row
            name = self.names[i] if i < len(self.names) else f"维度 {i+1}"
            p.setPen(QColor(INK))
            p.drawText(QRectF(0, y-10, 62, 20), Qt.AlignmentFlag.AlignVCenter, name)
            p.drawText(QRectF(w-64, y-10, 64, 20),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, compact(x))
            if numeric:
                p.fillRect(QRectF(68, y-5, w-140, 10), QColor(PAPER))
                p.fillRect(QRectF(68, y-5, (w-140)*abs(x)/scale, 10), QColor(BLUE))
        if foot:
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, h-20, w, 20), CENTER, f"前 {limit} / {len(value)} 维，悬停查看全部")
        p.end()
