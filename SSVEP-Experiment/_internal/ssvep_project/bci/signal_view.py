"""A zoomable view of one recorded execution. Filtering and scaling change the picture, never the data."""
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QHBoxLayout, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from .display_filter import NOTE, PRESETS, DisplayFilter
from .plots import LEFT, RIGHT, polyline, tick_step
from .style import BLUE, CENTER, GRID, INK, LINE, MUTED, SELECTED, Check, button, elastic, icon, label, text_font

ALL = "all"
CUSTOM = "custom"
SHORTEST = 16  # samples
ZOOM = 1.3
ERRORS = (RuntimeError, OverflowError, ValueError, TypeError, KeyError, IndexError, OSError)
GESTURES = "滚轮缩放时间，Ctrl + 滚轮缩放幅度，拖动平移，双击显示整段"


class Trend(QWidget):
    """One value per prediction window."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(88)
        self.values = []
        self.empty = ""
        self.cursor = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("white"))
        p.setPen(QColor(LINE))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.setPen(QColor(MUTED))
        if not len(self.values):
            p.drawText(self.rect(), CENTER, self.empty)
            return
        w, h = self.width() - 96, self.height() - 42
        ys = np.asarray(self.values, dtype=float)
        low, high = float(ys.min()), float(ys.max())
        p.drawText(10, 19, f"{high:.6g}")
        p.drawText(10, h + 15, f"{low:.6g}")
        p.drawText(75, h + 34, self.first)
        p.drawText(75 + w - p.fontMetrics().horizontalAdvance(self.last), h + 34, self.last)
        p.setPen(QColor(GRID))
        for step in (0, .5, 1):
            p.drawLine(75, int(13+h*step), 75+w, int(13+h*step))
        path = QPainterPath()
        for i, value in enumerate(ys):
            x = 75 + w * i / max(len(ys)-1, 1)
            y = 13 + h * ((high-value)/(high-low) if high > low else .5)
            (path.lineTo if i else path.moveTo)(QPointF(x, y))
        p.setPen(QColor(BLUE))
        p.drawPath(path)
        if len(ys) == 1:
            p.drawEllipse(path.currentPosition(), 3, 3)
        if self.cursor is not None:
            x = int(75 + w*self.cursor)
            p.setPen(QColor(INK))
            p.drawLine(x, 8, x, h+18)


class SignalPlot(QWidget):
    """Draws samples it is given and turns the mouse and keyboard into view requests."""
    zoomed = Signal(float, float)  # factor, fraction of the width that stays in place
    moved = Signal(float)  # fraction of the width
    scaled = Signal(float)
    whole = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(88)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("波形")
        self.setAccessibleDescription(GESTURES)
        self.drag = None
        self.clear("")

    def clear(self, reason):
        self.at, self.traces, self.names, self.empty = np.empty(0), np.empty((0, 0)), (), reason
        self.start = self.stop = self.origin = 0
        self.rate, self.gain, self.unit = 1., 1., ""
        self.cursor = self.span = self.onset = None
        self.update()

    @property
    def values(self):
        """What is drawn: one row of numbers for a single channel, otherwise [samples, channels]."""
        return self.traces[:, 0] if self.traces.shape[1] == 1 else self.traces

    def area(self):
        self.setFont(text_font(12))
        widest = max((self.fontMetrics().horizontalAdvance(n) for n in self.names), default=0)
        one = len(self.names) == 1
        left, right = (76, 14) if one else (min(110, 18 + widest), 100)  # several channels need room for a scale bar
        return QRectF(left, 8, max(1, self.width() - left - right), max(1, self.height() - 8 - 24))

    def x(self, area, sample):
        return area.left() + area.width() * (sample - self.start) / (self.stop - self.start)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("white"))
        area = self.area()
        p.setFont(self.font())
        if not len(self.traces):
            p.setPen(QColor(MUTED))
            p.drawText(self.rect(), CENTER, self.empty)
        else:
            if self.span:
                left, right = (min(max(self.x(area, s), area.left()), area.right()) for s in self.span)
                if (left, right) != (area.left(), area.right()):
                    p.fillRect(QRectF(left, area.top(), right - left, area.height()), QColor(SELECTED))
            self.draw_time(p, area)
            (self.draw_one if len(self.names) == 1 else self.draw_all)(p, area)
            for sample, color, style in ((self.onset, BLUE, Qt.PenStyle.DashLine), (self.cursor, INK, Qt.PenStyle.SolidLine)):
                if sample is not None and self.start <= sample <= self.stop:
                    p.setPen(QPen(QColor(color), 1.2, style))
                    p.drawLine(QPointF(self.x(area, sample), area.top()), QPointF(self.x(area, sample), area.bottom()))
        p.setPen(QColor(BLUE if self.hasFocus() else LINE))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()

    def draw_time(self, p, area):
        first, last = ((s - self.origin) / self.rate for s in (self.start, self.stop))
        step = tick_step(last - first, max(2, area.width() // 90))
        digits = 0 if step >= 1 else int(np.ceil(-np.log10(step) - 1e-9))
        for i in range(int(np.ceil(first / step - 1e-9)), int(np.floor(last / step + 1e-9)) + 1):
            x = area.left() + area.width() * (i * step - first) / (last - first)
            p.setPen(QPen(QColor(GRID), 1))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(x - 34, area.bottom() + 3, 68, 18), CENTER, f"{i * step:.{digits}f}")
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(8, area.bottom() + 3, 40, 18), LEFT, "秒")

    def lines(self, p, area, levels):
        xs = self.x(area, self.at)
        p.save()
        p.setClipRect(area)
        p.setPen(QPen(QColor(BLUE if len(self.names) == 1 else INK), 1))
        for ys in levels:
            if len(xs) == 1:
                p.drawEllipse(QPointF(xs[0], ys[0]), 3, 3)
            p.drawPolyline(polyline(xs, ys))
        p.restore()

    def draw_one(self, p, area):
        """One channel with its own values on the axis."""
        ys = self.traces[:, 0].astype(float)
        low, high = float(ys.min()), float(ys.max())
        middle, reach = (low + high) / 2, ((high - low) or 1.) * 1.08 / self.gain
        bottom = middle - reach / 2
        step = tick_step(reach, max(1, area.height() // 34))
        digits = 0 if step >= 1 else int(np.ceil(-np.log10(step) - 1e-9))
        for i in range(int(np.ceil(bottom / step - 1e-9)), int(np.floor((bottom + reach) / step + 1e-9)) + 1):
            y = area.bottom() - area.height() * (i * step - bottom) / reach
            p.setPen(QPen(QColor(GRID), 1))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(2, y - 9, area.left() - 8, 18), RIGHT, f"{i * step:.{digits}f}")
        self.lines(p, area, [area.bottom() - area.height() * (ys - bottom) / reach])

    def draw_all(self, p, area):
        """Every channel around its own mean, on one gain, with a scale bar."""
        data = self.traces - self.traces.mean(axis=0)
        reach = np.ptp(data, axis=0)
        row = area.height() / len(self.names)
        gain = self.gain * row / (1.2 * np.median(reach) or reach.max() or 1.)
        skip = int(np.ceil(13 / row))
        p.setPen(QColor(INK))
        for i, name in enumerate(self.names):
            if i % skip == 0:
                box = QRectF(6, area.top() + (i + .5) * row - 9, area.left() - 14, 18)
                p.drawText(box, RIGHT, p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, int(box.width())))
        self.lines(p, area, [area.top() + (i + .5) * row - data[:, i] * gain for i in range(len(self.names))])
        size = tick_step(60 / gain, 2)
        text = f"{size:g} {self.unit}".strip()
        height = size * gain
        x, y = area.right() + 8, area.bottom() - 4
        p.setPen(QPen(QColor(INK), 2))
        p.drawLine(QPointF(x, y), QPointF(x, y - height))
        text = p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 84)
        p.drawText(QRectF(x + 6, y - height / 2 - 9, 86, 18), LEFT, text)

    def wheelEvent(self, event):
        turn = event.angleDelta().y() / 120
        if not len(self.traces) or not turn:
            event.ignore()
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.scaled.emit(ZOOM ** turn)
        else:
            area = self.area()
            place = (event.position().x() - area.left()) / area.width()
            self.zoomed.emit(ZOOM ** -turn, min(1., max(0., place)))
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and len(self.traces):
            self.drag = event.position().x()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            x = event.position().x()
            self.moved.emit((self.drag - x) / self.area().width())
            self.drag = x

    def mouseReleaseEvent(self, event):
        self.drag = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.whole.emit()

    def keyPressEvent(self, event):
        key, control = event.key(), event.modifiers() & Qt.KeyboardModifier.ControlModifier
        larger = {Qt.Key.Key_Plus: True, Qt.Key.Key_Equal: True, Qt.Key.Key_Minus: False}.get(key)
        if larger is not None and control:
            self.scaled.emit(ZOOM if larger else 1 / ZOOM)
        elif larger is not None:
            self.zoomed.emit(1 / ZOOM if larger else ZOOM, .5)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.moved.emit(.2 if key == Qt.Key.Key_Right else -.2)
        elif key == Qt.Key.Key_Home:
            self.whole.emit()
        else:
            super().keyPressEvent(event)


def tool(symbol, tip, callback):
    b = QPushButton()
    b.setObjectName("secondary")
    b.setIcon(icon(symbol, INK))
    b.setFixedWidth(30)
    b.setAutoDefault(False)
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.clicked.connect(callback)
    return b


class SignalView(QWidget):
    """The plot with its channel, filter and zoom controls."""
    channel_changed = Signal()

    def __init__(self, everything=False, on_whole=None):
        """everything: start with all channels instead of the first. on_whole replaces the plain full view."""
        super().__init__()
        self.everything = everything
        on_whole = on_whole or self.whole
        self.record = self.row = None
        self.left = self.right = 0
        self.wanted = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.channel = QComboBox()
        self.channel.setAccessibleName("通道")
        self.channel.currentIndexChanged.connect(self.pick_channel)
        bar.addWidget(self.channel)
        self.band = QComboBox()
        self.band.setAccessibleName("显示滤波")
        for name, low, high in PRESETS:
            self.band.addItem(name, (low, high))
        self.band.addItem("自定义…", CUSTOM)
        self.band.setToolTip(NOTE)
        self.band.currentIndexChanged.connect(self.pick_band)
        bar.addWidget(self.band)
        self.low, self.high = QDoubleSpinBox(), QDoubleSpinBox()
        for box, name, value in ((self.low, "下限", 1), (self.high, "上限", 40)):
            box.setRange(.1, 2000)
            box.setDecimals(1)
            box.setValue(value)
            box.setSuffix(" Hz")
            box.setFixedWidth(84)
            box.setKeyboardTracking(False)
            box.setAccessibleName("滤波" + name)
            box.setToolTip(name)
            box.valueChanged.connect(self.reload)
            box.hide()
            bar.addWidget(box)
        self.notch = Check("去 50 Hz")
        self.notch.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.notch.setToolTip("去除 50 Hz 工频干扰。" + NOTE)
        self.notch.toggled.connect(self.reload)
        bar.addWidget(self.notch)
        bar.addSpacing(10)
        self.interval = elastic(label("", 13, MUTED))
        bar.addWidget(self.interval, 1)
        self.tools = [tool("shrink", "缩小时间（滚轮向下）", lambda: self.zoom(ZOOM)),
                      tool("enlarge", "放大时间（滚轮向上）", lambda: self.zoom(1 / ZOOM)),
                      tool("shorter", "减小幅度（Ctrl + 滚轮向下）", lambda: self.scale(1 / ZOOM)),
                      tool("taller", "增大幅度（Ctrl + 滚轮向上）", lambda: self.scale(ZOOM)),
                      button("整段波形", on_whole)]
        for control in self.tools:
            bar.addWidget(control)
        self.whole_button = self.tools[-1]
        self.whole_button.setToolTip("显示本次执行的全部信号，恢复自动幅度")
        column.addLayout(bar)
        self.plot, self.trend = SignalPlot(), Trend()
        self.plot.setToolTip(GESTURES)
        self.plot.zoomed.connect(self.zoom)
        self.plot.moved.connect(self.move_view)
        self.plot.scaled.connect(self.scale)
        self.plot.whole.connect(on_whole)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.plot)
        self.stack.addWidget(self.trend)
        column.addWidget(self.stack, 1)

    # Content

    def set_channels(self, names, extra=()):
        """extra: (name, negative number) entries that the owner draws itself."""
        self.channel.blockSignals(True)
        self.channel.clear()
        if len(names) > 1:
            self.channel.addItem("全部通道", ALL)
        for i, name in enumerate(names):
            self.channel.addItem(str(name), i)
        for name, data in extra:
            self.channel.addItem(name, data)
        first = ALL if self.everything and len(names) > 1 else 0 if names else None
        for data in (self.wanted, first):
            place = self.channel.findData(data) if data is not None else -1
            if place >= 0:
                self.channel.setCurrentIndex(place)
                break
        self.channel.setEnabled(self.channel.count() > 0)
        self.channel.blockSignals(False)

    @property
    def index(self):
        """A channel number, ALL, a negative number for the owner's entries, or None."""
        return self.channel.currentData()

    @property
    def shows_signal(self):
        return self.index == ALL or (self.index is not None and self.index >= 0)

    def pick_channel(self):
        self.wanted = self.index
        if self.row and self.shows_signal:
            self.reload()  # keep the view while comparing channels
        else:
            self.channel_changed.emit()

    def show_execution(self, record, row, span=None, cursor=None, view=None):
        """span and cursor are raw samples to point out. view is the range to start with."""
        self.record, self.row = record, row
        self.stack.setCurrentWidget(self.plot)
        self.span, self.cursor = span, cursor
        self.left, self.right = view or (row["start"], row["end"])
        self.gain = 1.
        self.reload()

    def show_nothing(self, reason):
        self.record = self.row = None
        self.stack.setCurrentWidget(self.plot)
        self.plot.clear(reason)
        self.interval.setText("")
        self.enable(False)

    def show_trend(self, values, first, last, cursor, text):
        self.record = self.row = None
        self.stack.setCurrentWidget(self.trend)
        t = self.trend
        t.values, t.first, t.last, t.cursor = values, first, last, cursor
        self.interval.setText(text)
        self.enable(False)
        t.update()

    def enable(self, on):
        for control in (self.band, self.low, self.high, self.notch, *self.tools[:-1]):
            control.setEnabled(on)

    # View

    def display(self):
        band = self.band.currentData()
        low, high = (self.low.value(), self.high.value()) if band == CUSTOM else band
        return DisplayFilter(low, high, self.notch.isChecked())

    def pick_band(self):
        for box in (self.low, self.high):
            box.setVisible(self.band.currentData() == CUSTOM)
        self.reload()

    def zoom(self, factor, place=.5):
        if not self.row:
            return
        start, stop = self.row["start"], self.row["end"]
        width = self.right - self.left
        new = min(stop - start, max(min(SHORTEST, stop - start), round(width * factor)))
        if new == width and factor < 1 and width > SHORTEST:
            new -= 1
        self.place_view(round(self.left + (width - new) * place), new)

    def move_view(self, share):
        if self.row:
            width = self.right - self.left
            self.offset = getattr(self, "offset", 0.) + share * width
            step = int(self.offset)  # keep what is left of a slow drag
            self.offset -= step
            if step:
                self.place_view(self.left + step, width)

    def place_view(self, left, width):
        left = min(max(left, self.row["start"]), self.row["end"] - width)
        if (left, left + width) != (self.left, self.right):
            self.left, self.right = left, left + width
            self.reload()

    def scale(self, factor):
        if self.row:
            self.gain = min(200., max(.05, self.gain * factor))
            self.plot.gain = self.gain
            self.plot.update()

    def whole(self):
        if self.row:
            self.left, self.right, self.gain = self.row["start"], self.row["end"], 1.
            self.reload()

    def reload(self):
        if not self.row or not self.shows_signal:
            return
        self.enable(True)
        r, row, plot = self.record, self.row, self.plot
        channels = list(range(len(r.channels))) if self.index == ALL else [self.index]
        try:
            at, values = r.segment(row, self.left, self.right, channels, display=self.display())
            if not np.isfinite(values).all():
                raise ValueError("存在非有限数值")
        except ERRORS as exc:
            plot.clear(f"无法显示 · {exc}")
            self.interval.setText("")
            return
        plot.at, plot.traces, plot.names = at, values, [r.channels[i] for i in channels]
        plot.start, plot.stop, plot.rate, plot.unit = self.left, self.right, r.rate, r.unit
        plot.origin = row["start"] + row.get("onset", 0)
        plot.onset = plot.origin if row.get("onset", 0) else None
        plot.gain, plot.cursor, plot.span = self.gain, self.cursor, self.span
        sampled = "   ·   抽样预览" if self.right - self.left > len(at) else ""
        self.interval.setText(f"原始样本 [{self.left}, {self.right})   ·   {r.rate:g} Hz   ·   {r.unit}{sampled}")
        plot.update()
