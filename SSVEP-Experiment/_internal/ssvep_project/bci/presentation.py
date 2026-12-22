"""Local participant display. The window receives scenes, never EEG or prediction scores."""
from math import ceil, isfinite
from time import perf_counter

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from .drawing import BACKGROUND, BLUE, Scene, fixation, is_animated, paint, picture, write
from .stimuli import ICON

PICTURES = ("cue", "stimulus", "feedback")


def check_refresh(frequencies, refresh):
    if not frequencies or not isfinite(refresh) or not all(0 < f < refresh / 2 for f in frequencies):
        raise ValueError("请检查目标频率，屏幕刷新率须高于最高刺激频率的两倍")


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
        self.stimuli = ()
        self.paradigm = None
        self.target = None
        self.moving = ()
        self.error = None
        self.onset = self.end = self.scene_start = 0

    def prepare(self, stimuli, paradigm, flicker=False, still=False):
        """Set what this run shows. Reads every picture once, so a broken file stops the run before it starts."""
        self.stimuli, self.paradigm = tuple(stimuli), paradigm
        self.flicker = flicker
        self.target = self.error = None
        self.frames.clear()
        for stimulus in self.stimuli:
            if stimulus.image and not stimulus.image.startswith(ICON):
                picture(stimulus.image)
        if still:
            self.moving = ()
        elif hasattr(paradigm, "draw"):
            self.moving = PICTURES
        else:
            self.moving = ("stimulus",) if flicker or any(map(is_animated, self.stimuli)) else ()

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
        self.scene_start = perf_counter()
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
                    refresh_hz=self.refresh, columns=getattr(self.paradigm, "columns", None),
                    contrast=getattr(self.paradigm, "contrast", None),
                    phase_step_deg=getattr(self.paradigm, "phase_step_deg", None),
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

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(BACKGROUND))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        unit = min(w / 1.5, h)
        if self.scene == "rating":
            write(p, QRectF(0, h*.18, w, h*.16), "现在感觉有多疲劳？", unit*.058)
            choices = list(self.choices())
            for i, r in enumerate(choices, 1):
                p.setPen(QPen(QColor("#445a73"), 2))
                p.setBrush(QColor("#20334b"))
                p.drawRoundedRect(r, 12, 12)
                write(p, r, str(i), unit*.069)
            for r, msg in ((choices[0], "不疲劳"), (choices[-1], "非常疲劳")):
                write(p, r.translated(0, r.height()*.9), msg, unit*.032, BLUE)
            write(p, QRectF(0, h*.82, w, h*.08), "按数字键 1 – 5 或点击选择", unit*.03, "#a0b5ce")
        elif self.scene == "text":
            write(p, QRectF(w*.09, h*.08, w*.82, h*.84), self.detail, unit*.062)
        elif self.scene == "fixation":
            fixation(p, QRectF(self.rect()))
        elif self.scene in PICTURES:
            self.draw_picture(p)
        p.end()

    def draw_picture(self, p):
        """One frame of a cue, a stimulus or a confirmed choice. Its time is read just before drawing."""
        now = perf_counter()
        running = self.scene == "stimulus"
        elapsed = now - (self.onset if running else self.scene_start)
        if self.scene in self.moving:
            if running and self.flicker and now >= self.end:
                return
            if elapsed < 0 and self.flicker:
                self.deadline = self.onset
                self.frame_timer.start(ceil(-1000 * elapsed))
                return
            elapsed = max(0, elapsed)
            # The timer requests repaints. A missed deadline never shifts the next cycle.
            if running:
                self.frames.append((self.execution, round(elapsed, 6)))
            self.deadline = now - elapsed + (int(elapsed * self.refresh) + 1) / self.refresh
            if running:
                self.deadline = min(self.end, self.deadline)
            if self.deadline > now:
                self.frame_timer.start(max(1, ceil(1000 * (self.deadline - now))))
        view = Scene(self.scene, max(0, elapsed), self.stimuli, self.target,
                     self.detail if self.scene == "feedback" else None, self.flicker, self.scene in self.moving)
        try:
            paint(p, QRectF(self.rect()), view, self.paradigm)
        except Exception as exc:
            # Qt would only print it. The console stops the run and shows the message.
            self.error = self.error or exc
            self.frame_timer.stop()
