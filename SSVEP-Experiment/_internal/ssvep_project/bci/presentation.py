"""Local participant display. The window receives scenes, never EEG or prediction scores."""
from math import ceil, isfinite, radians, sin, tau
from time import perf_counter

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFormLayout, QHBoxLayout, QWidget,
)

from .style import INK, MUTED, Switch, button, divider, label

CENTER = Qt.AlignmentFlag.AlignCenter
BACKGROUND = "#101927"
TEXT = "#eaf1fa"
BLUE = "#6ab7ff"
GREEN = "#65e4be"


def luminance(frequency, contrast, elapsed, phase_deg=0):
    """Same sinusoid as core.ssvep_block, evaluated at draw time."""
    return round(127.5 * (1 + contrast * sin(tau * frequency * elapsed + radians(phase_deg))))


def check_refresh(frequencies, refresh):
    if not frequencies or not isfinite(refresh) or not all(0 < f < refresh / 2 for f in frequencies):
        raise ValueError("请检查目标频率，屏幕刷新率须高于最高刺激频率的两倍")


class DisplaySettings(QDialog):
    def __init__(self, parent, mode, screen, flicker):
        super().__init__(parent)
        self.setWindowTitle("被试屏幕")
        self.setMinimumWidth(412)
        form = QFormLayout(self)
        form.setContentsMargins(22, 20, 22, 20)
        form.setVerticalSpacing(14)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.addRow(label("被试屏幕", 21, INK, True))
        self.screen = QComboBox()
        for i, item in enumerate(QApplication.screens(), 1):
            size = item.size()
            self.screen.addItem(f"{i}   {item.name()}   ·   {size.width()} × {size.height()}   "
                                f"·   {item.refreshRate():g} Hz", item)
            if item is screen:
                self.screen.setCurrentIndex(i - 1)
        self.mode = QComboBox()
        self.mode.addItem("窗口", "window")
        self.mode.addItem("全屏", "fullscreen")
        self.mode.addItem("仅操作台", "off")
        self.mode.setCurrentIndex(self.mode.findData(mode))
        self.flicker = Switch("仅下次实验开启 SSVEP 闪烁")
        self.flicker.setChecked(flicker)
        self.mode.currentIndexChanged.connect(self.update_mode)
        self.update_mode()
        form.addRow("显示器", self.screen)
        form.addRow("显示方式", self.mode)
        form.addRow(divider())
        form.addRow(self.flicker)
        form.addRow(label("默认静态预览。开启闪烁前请确认现场已准备好。\n按 Esc 暂停并退出被试画面。设置仅在本机生效。", 13, MUTED))
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button("应用设置", self.accept, True))
        form.addRow(footer)

    def update_mode(self):
        enabled = self.mode.currentData() != "off"
        self.screen.setEnabled(enabled)
        self.flicker.setEnabled(enabled)
        if not enabled:
            self.flicker.setChecked(False)


class Participant(QWidget):
    pause_requested = Signal()
    rated = Signal(int)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("被试画面   ·   Esc 暂停")
        self.setMinimumSize(360, 260)
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.frame_timer = QTimer(self)
        self.frame_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.frame_timer.setSingleShot(True)
        self.frame_timer.timeout.connect(self.request_frame)
        self.deadline = 0
        self.scene = "blank"
        self.detail = None
        self.flicker = False
        self.frames = []
        self.execution = 0
        self.refresh = 60
        self.monitor = {}
        self.frequencies = ()
        self.columns = 4
        self.contrast = .6
        self.phase_step = 0
        self.onset = self.end = 0

    def open_on(self, screen, mode):
        self.winId()
        self.windowHandle().setScreen(screen)
        geo = screen.availableGeometry()
        self.resize(min(900, int(geo.width() * .8)), min(640, int(geo.height() * .8)))
        self.move(geo.center() - self.rect().center())
        self.refresh = screen.refreshRate()
        self.monitor = dict(number=QApplication.screens().index(screen) + 1, name=screen.name(),
                            logical_size=[screen.size().width(), screen.size().height()])
        if mode == "fullscreen":
            self.showFullScreen()
        else:
            self.showNormal()
        self.activateWindow()

    def present(self, scene, detail=None):
        if (scene, detail) == (self.scene, self.detail):
            return
        self.frame_timer.stop()
        self.scene, self.detail = scene, detail
        self.setCursor(Qt.CursorShape.PointingHandCursor if scene == "rating" else Qt.CursorShape.BlankCursor)
        self.update()

    def request_frame(self):
        # A platform timer can wake slightly early. Wait for the same deadline
        # rather than scheduling a second paint within that refresh period.
        remaining = self.deadline - perf_counter()
        if remaining > 0:
            self.frame_timer.start(ceil(1000 * remaining))
        else:
            self.update()

    def dismiss(self):
        self.present("blank")
        self.hide()

    def report(self, mode, headless):
        intervals = [b - a for (i, a), (j, b) in zip(self.frames, self.frames[1:]) if i == j]
        return dict(mode=mode, screen=self.monitor, headless=headless, flicker=self.flicker,
                    refresh_hz=self.refresh, columns=self.columns, contrast=self.contrast,
                    phase_step_deg=self.phase_step,
                    draw_count=len(self.frames), max_interval_ms=round(max(intervals, default=0)*1000, 3),
                    long_intervals=sum(dt * self.refresh > 1.5 for dt in intervals),
                    draw_columns=["execution", "seconds_from_onset"], draws=self.frames)

    def closeEvent(self, event):
        self.present("blank")
        self.pause_requested.emit()
        event.accept()

    def keyPressEvent(self, event):
        if event.isAutoRepeat():
            return
        if event.key() == Qt.Key.Key_Escape:
            self.pause_requested.emit()
        elif self.scene == "rating" and event.text() in ("1", "2", "3", "4", "5"):
            self.rated.emit(int(event.text()))
        else:
            super().keyPressEvent(event)

    def choices(self):
        size = min(self.width() / 7, self.height() / 5)
        for i in range(5):
            yield QRectF(self.width()/2 + (i-2)*size*1.17 - size/2,
                         self.height()*.52 - size/2, size, size)

    def mousePressEvent(self, event):
        if self.scene == "rating" and event.button() == Qt.MouseButton.LeftButton:
            for i, rect in enumerate(self.choices(), 1):
                if rect.contains(event.position()):
                    self.rated.emit(i)
                    return

    def write(self, painter, rect, message, size, color=TEXT):
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(max(11, round(size)))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(rect, CENTER | Qt.TextFlag.TextWrapAnywhere, message)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(BACKGROUND))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        unit = min(w / 1.5, h)
        if self.scene == "rating":
            self.write(p, QRectF(0, h*.18, w, h*.16), "现在感觉有多疲劳？", unit*.058)
            choices = list(self.choices())
            for i, r in enumerate(choices, 1):
                p.setPen(QPen(QColor("#445a73"), 2))
                p.setBrush(QColor("#20334b"))
                p.drawRoundedRect(r, 12, 12)
                self.write(p, r, str(i), unit*.069)
            for r, msg in ((choices[0], "不疲劳"), (choices[-1], "非常疲劳")):
                self.write(p, r.translated(0, r.height()*.9), msg, unit*.032, BLUE)
            self.write(p, QRectF(0, h*.82, w, h*.08), "按数字键 1 – 5 或点击选择", unit*.03, "#a0b5ce")
        elif self.scene == "text":
            self.write(p, QRectF(w*.09, h*.08, w*.82, h*.84), self.detail, unit*.062)
        elif self.scene == "fixation":
            r = int(unit*.035)
            p.setPen(QPen(QColor(TEXT), max(2, unit*.006)))
            p.drawLine(w//2 - r, h//2, w//2 + r, h//2)
            p.drawLine(w//2, h//2 - r, w//2, h//2 + r)
        elif self.scene in ("cue", "grid", "feedback"):
            self.draw_targets(p)
        p.end()

    def draw_targets(self, p):
        now = perf_counter()
        animated = self.scene == "grid" and self.flicker
        elapsed = now - self.onset
        if animated:
            if now >= self.end:
                return
            if elapsed < 0:
                self.deadline = self.onset
                self.frame_timer.start(ceil(-1000 * elapsed))
                return
            # The timer requests repaints. A missed deadline never shifts the next cycle.
            self.frames.append((self.execution, round(elapsed, 6)))
            deadline = (int(elapsed * self.refresh) + 1) / self.refresh
            self.deadline = min(self.end, self.onset + deadline)
            self.frame_timer.start(max(1, ceil(1000 * (self.deadline - now))))
        w, h = self.width(), self.height()
        cols = min(self.columns, len(self.frequencies))
        rows = ceil(len(self.frequencies) / cols)
        dx, dy = w*.92/cols, h*.84/rows
        size = min(dx, dy)*.76
        if self.scene != "grid":
            title, color = ("请注视蓝框目标", BLUE) if self.scene == "cue" else ("已选中", GREEN)
            self.write(p, QRectF(0, h*.018, w, h*.08), title, min(h, w/1.5)*.038, color)
        for i, frequency in enumerate(self.frequencies):
            x = w*.04 + (i % cols + .5)*dx
            y = h*.11 + (i // cols + .5)*dy
            rect = QRectF(x-size/2, y-size/2, size, size)
            selected = self.scene != "grid" and frequency == self.detail
            if animated:
                level = luminance(frequency, self.contrast, elapsed, i * self.phase_step)
                fill = QColor(level, level, level)
            elif selected:
                fill = QColor(BLUE if self.scene == "cue" else GREEN)
            else:
                fill = QColor("#99a9bd" if self.scene == "grid" else "#384b64")
            if selected:
                gap = size*.055
                p.setPen(QPen(fill, max(2, size*.026)))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(rect.adjusted(-gap, -gap, gap, gap))
            p.fillRect(rect, fill)
            ink = "#101927" if selected or self.scene == "grid" else "#d0dbea"
            self.write(p, rect, f"{i+1:02d}", size*.29, ink)
