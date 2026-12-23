"""Charts of the statistics page. They draw finished numbers and know nothing about recordings."""
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from .plots import LEFT, RIGHT, polyline, tick_step
from .style import BLUE, CENTER, GRID, INK, LINE, MUTED, SELECTED, text_font

LIGHT, DARK = QColor("#e8eff6"), QColor(BLUE)


def percent(value):
    """One decimal only when it says something: 85 %, but 57.5 %."""
    return "—" if value is None else f"{100 * value:.1f}".removesuffix(".0") + "%"


class Chart(QWidget):
    """Shared empty state, and a tooltip for the mark under the pointer."""

    def __init__(self, name):
        super().__init__()
        self.setMinimumSize(260, 180)
        self.setMouseTracking(True)
        self.setAccessibleName(name)
        self.empty = ""
        self.marks = []

    def clear(self, reason=""):
        self.empty, self.marks = reason, []
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(text_font(12))
        self.marks = []
        if self.empty:
            p.setPen(QColor(MUTED))
            p.drawText(self.rect().adjusted(16, 0, -16, 0), CENTER | Qt.TextFlag.TextWordWrap, self.empty)
        else:
            self.draw(p)
        p.end()

    def hint(self, position):
        return next((text for area, text in self.marks if area.contains(position)), "")

    def mouseMoveEvent(self, event):
        text = self.hint(event.position())
        if text:
            QToolTip.showText(event.globalPosition().toPoint(), text, self)
        else:
            QToolTip.hideText()


def levels(p, area, places, width):
    """Percent lines behind the bars."""
    for share in places:
        y = area.bottom() - area.height() * share
        p.setPen(QPen(QColor(LINE if share == 0 else GRID), 1))
        p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(0, y - 9, width - 6, 18), RIGHT, f"{share:.0%}")


class Bars(Chart):
    """Accuracy of each participant with the mean of all trials."""

    def set_data(self, rows, mean):
        """rows: (name, share or None, tooltip)."""
        self.rows, self.mean = rows, mean
        self.clear()

    def draw(self, p):
        area = QRectF(44, 14, max(1, self.width() - 44 - 74), max(1, self.height() - 14 - 28))
        levels(p, area, (0, .25, .5, .75, 1), 44)
        if self.mean is not None:
            y = area.bottom() - area.height() * self.mean
            p.setPen(QPen(QColor(MUTED), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right() + 4, y))
            p.setPen(QColor(INK))
            p.drawText(QRectF(area.right() + 8, y - 9, 66, 18), LEFT, f"平均 {percent(self.mean)}")
        slot = area.width() / len(self.rows)
        width = min(28., slot * .62)
        metrics = p.fontMetrics()
        skip = int(np.ceil((max(metrics.horizontalAdvance(name[:8]) for name, *_ in self.rows) + 6) / slot))
        labelled = len(self.rows) <= 12 and slot > 34
        for i, (name, share, tip) in enumerate(self.rows):
            x = area.left() + (i + .5) * slot
            if share is not None:
                height = area.height() * share
                bar = QRectF(x - width / 2, area.bottom() - height, width, height)
                path = QPainterPath()
                round_ = min(4., height)
                path.addRoundedRect(bar.adjusted(0, 0, 0, round_), round_, round_)
                p.save()
                p.setClipRect(QRectF(area.left(), area.top() - 1, area.width(), area.height() + 1))
                p.fillPath(path, DARK)
                p.restore()
                if labelled:
                    p.setPen(QColor(INK))
                    box = QRectF(x - 24, bar.top() - 17, 48, 16)
                    p.fillRect(box.adjusted(8, 1, -8, 0), QColor("white"))
                    p.drawText(box, CENTER, percent(share))
            if i % skip == 0:
                p.setPen(QColor(MUTED))
                p.drawText(QRectF(x - slot * skip / 2, area.bottom() + 5, slot * skip, 18), CENTER,
                           metrics.elidedText(name, Qt.TextElideMode.ElideRight, int(slot * skip - 4)))
            self.marks.append((QRectF(x - slot / 2, 0, slot, self.height()), tip))


class Matrix(Chart):
    """Targets in rows, answers in columns. Darker means a larger share of that target's trials."""

    def set_data(self, rows, columns, counts):
        self.rows, self.columns, self.counts = rows, columns, counts
        self.clear()

    def draw(self, p):
        metrics = p.fontMetrics()

        def short(names, limit):
            return [metrics.elidedText(n.replace("  ", " "), Qt.TextElideMode.ElideRight, limit) for n in names]

        side = short(self.rows, 96)
        left = 30 + max(metrics.horizontalAdvance(n) for n in side)
        top = 44
        cell_h = min(44., (self.height() - top - 8) / len(self.rows))
        cell_w = min(88., (self.width() - left - 10) / len(self.columns))
        head = short(self.columns, max(8, int(cell_w) - 4))
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(left, 4, cell_w * len(self.columns), 18), CENTER, "判定")
        p.save()
        p.translate(12, top + cell_h * len(self.rows) / 2)
        p.rotate(-90)
        p.drawText(QRectF(-60, -9, 120, 18), CENTER, "目标")
        p.restore()
        # Names give way where cells are too narrow. The tooltip always has them.
        across = cell_w >= 34 or all(metrics.horizontalAdvance(n) <= cell_w for n in head)
        for j, name in enumerate(head):
            if across:
                p.drawText(QRectF(left + j * cell_w, top - 20, cell_w, 18), CENTER, name)
        for i, name in enumerate(side):
            y = top + i * cell_h
            if cell_h >= 13:
                p.setPen(QColor(MUTED))
                p.drawText(QRectF(20, y, left - 28, cell_h), RIGHT, name)
            total = self.counts[i].sum()
            for j, count in enumerate(self.counts[i]):
                share = count / total if total else 0
                area = QRectF(left + j * cell_w, y, cell_w, cell_h)
                color = QColor("#f5f5f5") if not count else QColor(
                    *(round(a + (b - a) * share) for a, b in zip(LIGHT.getRgb()[:3], DARK.getRgb()[:3])))
                p.fillRect(area.adjusted(1, 1, -1, -1), color)
                if self.columns[j] == self.rows[i]:
                    p.setPen(QPen(QColor(INK), 1))
                    p.drawRect(area.adjusted(1.5, 1.5, -1.5, -1.5))
                if count and cell_h >= 14 and cell_w >= 20:
                    p.setPen(QColor("white" if share > .5 else INK))
                    p.drawText(area, CENTER, str(count))
                self.marks.append((area, f"目标 {self.rows[i]}，判定 {self.columns[j]}：{count} / {total}（{percent(share)}）"))


class SpectrumPlot(Chart):
    """Amplitude over frequency, with the target frequency and its multiples marked."""

    def set_data(self, frequencies, amplitude, lines, unit, low, high):
        """lines: (frequency, label)."""
        keep = (frequencies >= low) & (frequencies <= high)
        self.x, self.y = frequencies[keep], amplitude[keep]
        self.lines, self.unit, self.low, self.high = lines, unit, low, high
        self.clear("" if keep.sum() > 1 else "这个频率范围内没有数据")

    def draw(self, p):
        area = QRectF(66, 40, max(1, self.width() - 66 - 18), max(1, self.height() - 40 - 40))
        top = float(self.y.max()) * 1.08 or 1.

        def at(hz):
            return area.left() + area.width() * (hz - self.low) / (self.high - self.low)

        step = tick_step(top, max(1, area.height() // 40))
        digits = 0 if step >= 1 else int(np.ceil(-np.log10(step) - 1e-9))
        for i in range(int(top / step + 1e-9) + 1):
            y = area.bottom() - area.height() * i * step / top
            p.setPen(QPen(QColor(LINE if i == 0 else GRID), 1))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, y - 9, area.left() - 6, 18), RIGHT, f"{i * step:.{digits}f}")
        step = tick_step(self.high - self.low, max(2, area.width() // 60))
        for i in range(int(np.ceil(self.low / step - 1e-9)), int(self.high / step + 1e-9) + 1):
            p.drawText(QRectF(at(i * step) - 30, area.bottom() + 4, 60, 18), CENTER, f"{i * step:g}")
        p.drawText(QRectF(area.left(), area.bottom() + 20, area.width(), 18), CENTER, "频率 / Hz")
        p.drawText(QRectF(6, 4, 240, 18), LEFT, f"幅值 / {self.unit}" if self.unit else "幅值")
        metrics = p.fontMetrics()
        for hz, text in self.lines:
            if self.low <= hz <= self.high:
                x = at(hz)
                p.fillRect(QRectF(x - 6, area.top(), 12, area.height()), QColor(SELECTED))
                width = metrics.horizontalAdvance(text) + 4
                p.setPen(QColor(BLUE))
                p.drawText(QRectF(min(max(x - width / 2, area.left()), self.width() - width), area.top() - 19, width, 18), CENTER, text)
        p.save()
        p.setClipRect(area)
        p.setPen(QPen(QColor(INK), 1.3))
        xs = area.left() + area.width() * (self.x - self.low) / (self.high - self.low)
        p.drawPolyline(polyline(xs, area.bottom() - area.height() * self.y / top))
        p.restore()
        self.marks = [(area, "")]

    def hint(self, position):
        if not self.marks or not self.marks[0][0].contains(position):
            return ""
        area = self.marks[0][0]
        hz = self.low + (self.high - self.low) * (position.x() - area.left()) / area.width()
        i = int(np.argmin(np.abs(self.x - hz)))
        return f"{self.x[i]:.2f} Hz，{self.y[i]:.4g} {self.unit}".strip()
