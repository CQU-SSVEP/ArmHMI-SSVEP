"""Operator plots. They only read a session and never advance it."""
from functools import partial

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QActionGroup, QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMenu, QPushButton, QWidget
from shiboken6 import Shiboken

from .display_filter import NOTE, PRESETS, DisplayFilter, LiveFilter
from .style import BLUE, CENTER, GRID, INK, LINE, MUTED, SELECTED, WINDOW, text_font

LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def polyline(xs, ys):
    """Fill the points from NumPy. A Python loop over every sample would delay the sample clock."""
    line = QPolygonF()
    line.resize(len(xs))
    points = np.frombuffer(Shiboken.VoidPtr(line.data(), len(xs) * 16, True), dtype=np.float64)
    points[::2] = xs
    points[1::2] = ys
    return line


def tick_step(span, count):
    """Round 1, 2 or 5 spacing with at most count intervals."""
    rough = max(span, 1e-9) / max(count, 1)
    base = 10. ** np.floor(np.log10(rough))
    return next(base * k for k in (1, 2, 5, 10) if base * k >= rough * .999)


class LiveDisplay(QObject):
    """How a running signal is drawn. The plan page and the run page share one, so a choice carries over."""
    changed = Signal()
    SPANS = (10, 5, 2)  # seconds, at most what a session keeps for display
    GAINS = (.5, 1, 2, 4, 8)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.filter = DisplayFilter()
        self.seconds, self.gain = self.SPANS[0], 1

    def set(self, **values):
        for name, value in values.items():
            setattr(self, name, value)
        self.changed.emit()

    def step(self, name, choices, by):
        place = choices.index(getattr(self, name)) + by
        if 0 <= place < len(choices):
            self.set(**{name: choices[place]})

    def text(self):
        low, high = self.filter.low, self.filter.high
        band = next((name for name, *band in PRESETS if band == [low, high]), f"{low or 0:g}～{high or '∞'} Hz")
        parts = [band] if low or high else []
        return "，".join(parts + ["去 50 Hz"] * self.filter.notch)

    def button(self):
        """A menu that names the active filter, so that a filtered picture is never taken for the raw signal."""
        control = QPushButton()
        control.setObjectName("link")
        control.setProperty("menu", "true")
        control.setAutoDefault(False)
        control.setToolTip(NOTE + "。\n实时滤波后的波形会比信号晚几十毫秒。\n在波形上滚动可改变时间范围，按住 Ctrl 滚动可改变幅度。")
        menu = QMenu(control)
        checks = []

        def choices(title, items, current, choose):
            menu.addSeparator()
            menu.addAction(title).setEnabled(False)
            group = QActionGroup(menu)
            for name, value in items:
                action = menu.addAction("    " + name)
                action.setCheckable(True)
                group.addAction(action)
                action.triggered.connect(partial(choose, value))
                checks.append((action, current, value))

        choices("滤波", [(name, (low, high)) for name, low, high in PRESETS],
                lambda: (self.filter.low, self.filter.high),
                lambda band, _=None: self.set(filter=DisplayFilter(*band, self.filter.notch)))
        notch = menu.addAction("    去 50 Hz 工频")
        notch.setCheckable(True)
        notch.triggered.connect(lambda on: self.set(filter=DisplayFilter(self.filter.low, self.filter.high, on)))
        checks.append((notch, lambda: self.filter.notch, True))
        choices("时间范围", [(f"最近 {n} 秒", n) for n in self.SPANS], lambda: self.seconds,
                lambda n, _=None: self.set(seconds=n))
        choices("幅度", [("自动" if n == 1 else f"自动 × {n:g}", n) for n in self.GAINS], lambda: self.gain,
                lambda n, _=None: self.set(gain=n))
        control.setMenu(menu)

        def show():
            for action, current, value in checks:
                action.setChecked(current() == value)
            active = self.text()
            control.setText(f"显示：{active}" if active else "显示")

        self.changed.connect(show)
        show()
        return control


class Waveform(QWidget):
    """Every channel on one time axis and one gain, like a paper EEG record."""
    def __init__(self, display=None):
        super().__init__()
        self.setMinimumHeight(150)
        self.display = display or LiveDisplay(self)
        self.display.changed.connect(self.update)
        self.live = None
        self.session = None
        self.window = None
        self.hint = "点击“试跑”，这里会显示各通道信号"

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.session
        if not s or not s.position:
            p.setPen(QColor(MUTED))
            text = (self.hint if not s else
                    "信号开始前已停止" if s.done else "正在准备，信号即将开始")
            p.drawText(self.rect(), CENTER, text)
            p.end()
            return
        p.setFont(text_font(12))
        metrics = p.fontMetrics()
        names = s.info.channels[:s.trace.shape[1]]
        margin = min(96, 18 + max(metrics.horizontalAdvance(name) for name in names))
        plot = QRectF(margin, 22, max(1, self.width() - margin - 20), max(1, self.height() - 22 - 26))
        span = max(1, min(s.total, s.trace_limit, round(self.display.seconds * s.rate)))
        first = max(0, s.position - span)

        def at(sample):
            return plot.left() + plot.width() * (sample - first) / span

        if self.window:
            area = QRectF(QPointF(at(self.window["start"]), plot.top()),
                          QPointF(at(self.window["end"]), plot.bottom())) & plot
            p.fillRect(area, QColor(WINDOW))
            if area.width() > 115:
                p.setPen(QColor(MUTED))
                p.drawText(QRectF(area.left(), 2, area.width() - 6, 18), RIGHT, "解码窗")
        self.draw_time(p, plot, first / s.rate, span / s.rate)
        self.draw_traces(p, plot, s, first, span, names)
        p.setPen(QPen(QColor(LINE), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(plot)
        if s.onset and s.onset >= first:
            self.draw_mark(p, plot, at(s.onset), "刺激开始" if s.info.frequencies else "起点", Qt.PenStyle.DashLine)
        end = s.last_decision_end
        if end is not None and end >= first and not isinstance(s.last_decision, list):
            unit = " Hz" if isinstance(s.last_decision, float) and s.info.frequencies else ""
            answer = f"{s.last_decision:g}" if isinstance(s.last_decision, (int, float)) else str(s.last_decision)
            self.draw_mark(p, plot, at(end), f"确认 {answer[:16]}{unit}", Qt.PenStyle.SolidLine)
        p.end()

    def filtered(self, s):
        """The session's preview, or a filtered copy that only this picture uses."""
        if not self.display.filter:
            self.live = None
            return s.trace
        key = (s.execution, self.display.filter)
        fresh = s.position - self.live_position if self.live and self.live_key == key and self.live_session is s else -1
        if not 0 <= fresh < len(s.trace):
            self.live, self.live_key, self.live_session = LiveFilter(self.display.filter, s.rate, s.trace[0]), key, s
            self.live_trace = self.live(s.trace)
        elif fresh:
            self.live_trace = np.concatenate([self.live_trace, self.live(s.trace[-fresh:])])[-s.trace_limit:]
        self.live_position = s.position
        return self.live_trace

    def wheelEvent(self, event):
        turn = event.angleDelta().y()
        if not self.session or not turn:
            event.ignore()
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.display.step("gain", self.display.GAINS, 1 if turn > 0 else -1)
        else:
            self.display.step("seconds", self.display.SPANS, 1 if turn > 0 else -1)

    def draw_time(self, p, plot, start, duration):
        step = tick_step(duration, max(2, plot.width() // 90))
        digits = 0 if step >= 1 else int(np.ceil(-np.log10(step) - 1e-9))
        for i in range(int(np.ceil(start / step - 1e-9)), int((start + duration) / step + 1e-9) + 1):
            x = plot.left() + plot.width() * (i * step - start) / duration
            p.setPen(QPen(QColor(GRID), 1))
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(x - 30, plot.bottom() + 4, 60, 18), CENTER, f"{i * step:.{digits}f}")
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(4, plot.bottom() + 4, plot.left() - 22, 18), LEFT, "秒")

    def draw_traces(self, p, plot, s, first, span, names):
        try:
            trace = self.filtered(s)[-span:]
        except ValueError as exc:  # this band does not exist at the signal's sampling rate
            p.setPen(QColor(MUTED))
            p.drawText(plot, CENTER, f"无法按所选范围滤波显示 · {exc}")
            return
        stride = max(1, int(len(trace) // max(1, 2 * plot.width())))
        # Keep the same samples selected while the view scrolls, otherwise the curve shimmers.
        offset = -(s.position - len(trace)) % stride
        data = trace[offset::stride].astype(float)
        row = plot.height() / len(names)
        p.setPen(QColor(INK))
        skip = int(np.ceil(13 / row))
        for i, name in enumerate(names):
            if i % skip == 0:
                box = QRectF(6, plot.top() + (i + .5) * row - 9, plot.left() - 14, 18)
                p.drawText(box, RIGHT, p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, int(box.width())))
        if not len(data):
            return
        data -= data.mean(axis=0)
        reach = np.ptp(data, axis=0)
        # One gain for all channels. The median keeps a single noisy electrode from flattening the rest.
        gain = self.display.gain * row / (1.2 * np.median(reach) or reach.max() or 1.)
        xs = (np.arange(len(data)) * stride + s.position - len(trace) + offset - first) * plot.width() / span + plot.left()
        p.save()
        p.setClipRect(plot)
        p.setPen(QPen(QColor(INK), 1))
        for i in range(len(names)):
            p.drawPolyline(polyline(xs, plot.top() + (i + .5) * row - data[:, i] * gain))
        p.restore()

    def draw_mark(self, p, plot, x, text, style):
        p.setPen(QPen(QColor(BLUE), 1.4, style))
        p.drawLine(QPointF(x, 4), QPointF(x, plot.bottom()))
        width = p.fontMetrics().horizontalAdvance(text)
        p.setPen(QColor(BLUE))
        left = x + 5 if x + 9 + width < self.width() else x - 5 - width
        p.drawText(QRectF(left, 2, width + 2, 18), LEFT, text)


class Scores(QWidget):
    """One stem per candidate frequency. The dashed line is the score needed to confirm."""
    def __init__(self):
        super().__init__()
        self.setMinimumSize(250, 140)
        self.threshold = None
        self.reset()

    def reset(self, frequencies=()):
        self.frequencies = frequencies
        self.scores = []
        self.selected = self.cue = None
        self.top = .6
        self.grow(self.threshold or 0)  # the score to reach is always in view
        self.update()

    def set_scores(self, scores):
        self.scores = scores
        self.grow(max(scores, default=0))
        self.update()

    def grow(self, value):
        """The axis only grows, so stems from different windows stay comparable."""
        while value > self.top * .95:
            self.top = round(self.top + max(.2, self.top // 1), 1)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.frequencies:
            p.setPen(QColor(MUTED))
            p.drawText(self.rect(), CENTER, "开始后显示每个候选频率的得分")
            p.end()
            return
        p.setFont(text_font(12))
        plot = QRectF(40, 24, max(1, self.width() - 52), max(1, self.height() - 24 - 42))
        low = min([0., *self.scores])

        def level(value):
            return plot.bottom() - plot.height() * (value - low) / (self.top - low)

        step = tick_step(self.top - low, max(1, plot.height() // 30))
        digits = 0 if step >= 1 else int(np.ceil(-np.log10(step) - 1e-9))
        for i in range(int(np.ceil(low / step)), int(self.top / step + 1e-9) + 1):
            y = level(i * step)
            p.setPen(QPen(QColor(LINE if i == 0 else GRID), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, y - 9, plot.left() - 6, 18), RIGHT, f"{i * step:.{digits}f}")
        order = sorted(range(len(self.frequencies)), key=self.frequencies.__getitem__)
        slot = plot.width() / len(order)
        widest = max(p.fontMetrics().horizontalAdvance(f"{hz:g}") for hz in self.frequencies) + 5
        skip = int(np.ceil(widest / slot))
        best = max(range(len(self.scores)), key=self.scores.__getitem__, default=None)
        marked = [place for place, i in enumerate(order) if self.frequencies[i] in (self.selected, self.cue)]
        for place, i in enumerate(order):
            hz = self.frequencies[i]
            x = plot.left() + (place + .5) * slot
            chosen, cued = self.selected == hz, self.cue == hz
            if cued:
                p.fillRect(QRectF(x - slot / 2, plot.top() - 20, slot, plot.height() + 41), QColor(SELECTED))
                p.setPen(QColor(BLUE))
                p.drawText(QRectF(x - 30, plot.top() - 20, 60, 18), CENTER, "提示")
            if i < len(self.scores):
                color = QColor(BLUE if chosen else INK if i == best else "#8a8a8a")
                p.setPen(QPen(color, 2.4 if chosen else 1.2))
                p.drawLine(QPointF(x, level(0)), QPointF(x, level(self.scores[i])))
                p.setBrush(color if chosen or i == best else QColor("white"))
                p.drawEllipse(QPointF(x, level(self.scores[i])), 3.4, 3.4)
            # Crowded labels give way to the cued or confirmed one.
            if place in marked or (place % skip == 0 and all(abs(place - other) >= skip for other in marked)):
                p.setFont(text_font(12, chosen))
                p.setPen(QColor(BLUE if chosen or cued else INK))
                p.drawText(QRectF(x - 30, plot.bottom() + 3, 60, 18), CENTER, f"{hz:g}")
        p.setFont(text_font(12))
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(plot.left(), plot.bottom() + 20, plot.width(), 18), CENTER, "候选频率 / Hz")
        if self.threshold is not None and low <= self.threshold <= self.top:
            y = level(self.threshold)
            p.setPen(QPen(QColor(MUTED), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            if self.cue is None:
                p.drawLine(QPointF(plot.left(), 12), QPointF(plot.left() + 18, 12))
                p.drawText(QRectF(plot.left() + 24, 3, 200, 18), LEFT, f"确认所需得分 {self.threshold:g}")
        p.end()
