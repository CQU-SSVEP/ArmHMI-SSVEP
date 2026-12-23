"""The first screen: the state of this computer, the tasks with their results, and new tasks from a template."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QStackedWidget,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .analysis_plots import Bars
from .drawing import BACKGROUND, BLUE as LIGHT, TEXT, Scene, paint
from .modules import SignalInfo
from .plans import DIRECTIONS_PLAN, IMAGERY_PLAN, SIMULATED_PLAN, signal_labels
from .plots import polyline
from .storage.history import STATUS
from .stimuli import read_stimuli
from .style import AMBER, CENTER, GREEN, INK, MUTED, RED, button, elastic, icon, label, link, panel

# title, what can be set, file, name of the new task until the user gives one
TEMPLATES = (("SSVEP", "设置目标个数、图标、频率和相位", DIRECTIONS_PLAN, "未命名 SSVEP 任务"),
             ("运动想象", "设置想象类别、图标、动画和声音", IMAGERY_PLAN, "未命名运动想象任务"),
             ("连续解码", "设置窗长、步长和解码算法", SIMULATED_PLAN, "未命名连续解码任务"))
STATES = {"ok": ("ok", GREEN), "warn": ("warn", AMBER), "none": ("none", MUTED)}


def table(columns):
    grid = QTableWidget(0, len(columns))
    grid.setObjectName("plain")
    grid.setHorizontalHeaderLabels(columns)
    grid.verticalHeader().hide()
    grid.verticalHeader().setDefaultSectionSize(28)
    grid.setShowGrid(False)
    grid.setAlternatingRowColors(True)
    grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    grid.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    grid.horizontalHeader().setHighlightSections(False)
    return grid


def fill(grid, row, values, tip=""):
    grid.insertRow(row)
    for column, value in enumerate(values):
        cell = QTableWidgetItem(value)
        cell.setToolTip(tip or value)
        grid.setItem(row, column, cell)


def when(date, today=None):
    """A recording's date the way people say it."""
    try:
        moment = datetime.strptime(date[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return date or "—"
    today = today or datetime.now()
    days = (today.date() - moment.date()) // timedelta(days=1)
    day = {0: "今天", 1: "昨天"}.get(days) or moment.strftime("%m-%d" if moment.year == today.year else "%Y-%m-%d")
    return f"{day} {moment:%H:%M}"


@dataclass
class Task:
    """One plan file with the results of its recordings."""
    path: str
    name: str
    kind: str = "—"
    trials: str = "—"
    people: str = "—"
    accuracy: str = "—"
    last: str = "—"
    runs: int = 0
    problem: str = ""
    plan: dict | None = None
    facts: list = field(default_factory=list)
    bars: list = field(default_factory=list)  # (participant, share, tooltip)
    mean: float | None = None
    empty: str = ""  # why there are no bars


def picture(plan, registry, size, ratio=1.):
    """What the participant sees at the start of a trial, or moving windows for a task without a screen."""
    pixmap = QPixmap(size * ratio)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(QColor(BACKGROUND))
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    area = QRectF(0, 0, size.width(), size.height())
    try:
        if plan is None:
            pass  # an unreadable file, the panel says why
        elif plan["paradigm"]:
            config = plan["paradigm"].get("config") or {}
            stimuli = read_stimuli(config, () if config.get("stimuli") else signal_labels(plan)[0][0])
            info = SignalInfo(250, ("Oz",), "uV", tuple(s.hz for s in stimuli if s.hz is not None))
            paradigm = registry.create("paradigms", plan["paradigm"], info)
            # Drawn smaller than it is laid out, because a real screen is larger than this picture.
            scale = .5
            p.scale(scale, scale)
            paint(p, QRectF(0, 0, area.width() / scale, area.height() / scale), Scene("cue", 0, stimuli, 0), paradigm)
        else:
            windows(p, area)
    except Exception:  # a student's drawing can raise anything; opening the task explains it
        p.resetTransform()
        p.fillRect(QRectF(0, 0, pixmap.width(), pixmap.height()), QColor(BACKGROUND))
    p.end()
    return pixmap


def windows(p, area):
    """Four channels with the current window and one output bar per channel."""
    right = area.width() * .8
    xs = np.linspace(area.width() * .06, right, 160)
    p.setPen(QPen(QColor(LIGHT), 1))
    p.setBrush(QColor(106, 183, 255, 60))
    p.drawRect(QRectF(area.width() * .55, area.height() * .12, right - area.width() * .55, area.height() * .76))
    p.setBrush(Qt.BrushStyle.NoBrush)
    for i in range(4):
        y = area.height() * (.23 + .18 * i)
        t = xs / area.width()
        ys = y + area.height() * .045 * (np.sin(38 * t + 2.1 * i) + .6 * np.sin(91 * t + i))
        p.setPen(QPen(QColor(TEXT), .8))
        p.drawPolyline(polyline(xs, ys))
        p.setPen(QPen(QColor(LIGHT), max(1.6, area.height() * .035)))
        left = area.width() * .85
        p.drawLine(QPointF(left, y), QPointF(left + area.width() * (.09, .05, .11, .07)[i], y))


class StatusCell(QWidget):
    """One part of this computer: whether it is fine, what it is, and a detail with at most one action."""

    def __init__(self, name):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 10, 9)
        row.setSpacing(9)
        self.mark = QLabel()
        self.mark.setFixedSize(18, 18)
        row.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setSpacing(1)
        column.addWidget(label(name, 12, MUTED))
        self.value = elastic(label("", 14, INK, True))
        column.addWidget(self.value)
        line = QHBoxLayout()
        line.setSpacing(4)
        self.detail = label("", 12, MUTED)
        line.addWidget(self.detail)
        self.action = link("", lambda: self.run())
        line.addWidget(self.action)
        line.addStretch()
        column.addLayout(line)
        row.addLayout(column, 1)
        self.state, self.run = "none", lambda: None

    def show_state(self, state, value, detail, tip="", action="", run=None):
        self.state = state
        glyph, color = STATES[state]
        self.mark.setPixmap(icon(glyph, color).pixmap(18, 18))
        self.mark.setAccessibleName({"ok": "正常", "warn": "需要注意", "none": "未使用"}[state])
        self.value.setText(value)
        metrics = self.detail.fontMetrics()
        self.detail.setText(metrics.elidedText(detail, Qt.TextElideMode.ElideMiddle, 190))
        self.setToolTip(tip or detail)
        self.action.setText(action)
        self.action.setVisible(bool(action))
        self.run = run or (lambda: None)


class TemplateButton(QPushButton):
    """The one prominent button of the page. Its list opens below it."""

    def __init__(self, text):
        super().__init__(" " + text)
        self.setObjectName("create")
        self.setIcon(icon("plus", "white"))
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("white"), 1.6))
        x, y = self.width() - 19, self.height() / 2 - 2
        p.drawPolyline([QPointF(x - 4, y), QPointF(x, y + 4), QPointF(x + 4, y)])
        p.end()


class TemplateList(QFrame):
    """Pictures and one line about each template. Arrow keys and Enter work as in a menu."""
    chosen = Signal(int)

    def __init__(self, registry, parent):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("choices")
        self.registry = registry
        column = QVBoxLayout(self)
        column.setContentsMargins(4, 4, 4, 4)
        column.setSpacing(0)
        self.items = []
        for i, (title, about, *_) in enumerate(TEMPLATES):
            item = QPushButton()
            item.setObjectName("choice")
            item.setAccessibleName(f"{title}：{about}")
            item.setAutoDefault(False)
            row = QHBoxLayout(item)
            row.setContentsMargins(8, 6, 10, 6)
            row.setSpacing(12)
            view = QLabel()
            view.setFixedSize(76, 48)
            row.addWidget(view)
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addStretch()
            text.addWidget(label(title, 14, INK, True))
            text.addWidget(label(about, 12, MUTED))
            text.addStretch()
            row.addLayout(text, 1)
            for child in item.findChildren(QLabel):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            item.clicked.connect(lambda _=False, i=i: self.choose(i))
            item.view = view
            column.addWidget(item)
            self.items.append(item)

    def choose(self, index):
        self.close()
        self.chosen.emit(index)

    def open_below(self, control, read):
        """read turns a template file into a plan. Pictures are drawn on first use."""
        for item, (_, _, path, _) in zip(self.items, TEMPLATES):
            if item.view.pixmap().isNull():
                item.view.setPixmap(picture(read(path), self.registry, item.view.size(), self.devicePixelRatioF()))
        self.adjustSize()
        self.move(control.mapToGlobal(QPoint(control.width() - self.width(), control.height() + 2)))
        self.show()
        self.items[0].setFocus()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            place = next((i for i, item in enumerate(self.items) if item.hasFocus()), 0)
            self.items[(place + (1 if key == Qt.Key.Key_Down else -1)) % len(self.items)].setFocus()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            next((item for item in self.items if item.hasFocus()), self.items[0]).click()
        else:
            super().keyPressEvent(event)


class HomePage(QWidget):
    open_requested = Signal(str)
    start_requested = Signal(str)
    analysis_requested = Signal(str)
    template_requested = Signal(int)
    browse_requested = Signal()
    history_requested = Signal(str)  # a run directory, or nothing for the list

    def __init__(self, registry, read):
        """read turns a template file into a plan."""
        super().__init__()
        self.registry, self.read = registry, read
        self.tasks, self.directories = [], []
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 6, 6, 6)
        column.setSpacing(6)
        column.addWidget(self.build_status())
        row = QHBoxLayout()
        row.setSpacing(6)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.build_tasks(), 1)
        left.addWidget(self.build_detail())
        row.addLayout(left, 7)
        row.addWidget(self.build_records(), 3)
        column.addLayout(row, 1)

    # Layout

    def build_status(self):
        box, _, head, body = panel("系统状态")
        head.addStretch()
        self.attention = label("", 12, MUTED)
        head.addWidget(self.attention)
        row = QHBoxLayout()
        row.setSpacing(0)
        self.cells = {}
        for key, name in (("screen", "被试屏幕"), ("arm", "机械臂"), ("recorder", "Recorder"), ("data", "实验数据")):
            if self.cells:
                line = QFrame()
                line.setFixedWidth(1)
                line.setObjectName("rule")
                row.addWidget(line)
            self.cells[key] = StatusCell(name)
            row.addWidget(self.cells[key], 1)
        body.addLayout(row)
        return box

    def build_tasks(self):
        box, name, head, body = panel("实验任务")
        head.parentWidget().setFixedHeight(46)
        name.setStyleSheet(f"font-size:15px;font-weight:600;color:{INK};")
        head.addStretch()
        head.addWidget(link("打开已有文件…", self.browse_requested.emit))
        head.addSpacing(6)
        self.create = TemplateButton("从模板新建")
        self.create.clicked.connect(self.show_templates)
        head.addWidget(self.create)
        self.templates = TemplateList(self.registry, self)
        self.templates.chosen.connect(self.template_requested)
        self.plans = table(["名称", "类型", "试次", "已完成被试", "平均正确率", "上次实验"])
        header = self.plans.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 112), (2, 96), (3, 80), (4, 80), (5, 100)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.plans.setColumnWidth(column, width)
        self.plans.verticalHeader().setDefaultSectionSize(32)
        self.plans.cellDoubleClicked.connect(lambda r, _: self.open_row(r))
        self.plans.itemSelectionChanged.connect(self.show_detail)
        self.list = QStackedWidget()
        self.list.addWidget(self.plans)
        nothing = QWidget()
        text = QVBoxLayout(nothing)
        text.addStretch()
        for line in (label("还没有实验任务", 16, INK, True),
                     label("点右上方的“从模板新建”，设置好并保存，就会出现在这里。", 13, MUTED)):
            line.setAlignment(CENTER)
            text.addWidget(line)
        text.addStretch()
        self.list.addWidget(nothing)
        body.addWidget(self.list, 1)
        return box

    def build_detail(self):
        self.detail, self.detail_name, head, body = panel("")
        head.addStretch()
        self.analyse = link("数据分析…", lambda: self.analysis_requested.emit(self.current.name))
        self.analyse.setToolTip("这个任务的正确率、频谱、波形和重新解码")
        head.addWidget(self.analyse)
        self.detail.setFixedHeight(236)
        row = QHBoxLayout()
        row.setContentsMargins(14, 12, 14, 10)
        row.setSpacing(16)
        side = QVBoxLayout()
        side.setSpacing(12)
        self.view = QLabel()
        self.view.setFixedSize(200, 132)
        self.view.setAccessibleName("被试看到的画面")
        side.addWidget(self.view)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.start_button = button("开始实验…", lambda: self.start_requested.emit(self.current.path), True, "play")
        self.open_button = button("修改设置", lambda: self.open_row(self.plans.currentRow()))
        actions.addWidget(self.start_button)
        actions.addWidget(self.open_button)
        side.addLayout(actions)
        side.addStretch()
        row.addLayout(side)
        middle = QVBoxLayout()
        self.facts = QFormLayout()
        self.facts.setHorizontalSpacing(12)
        self.facts.setVerticalSpacing(7)
        middle.addLayout(self.facts)
        middle.addStretch()
        row.addLayout(middle, 4)
        chart = QVBoxLayout()
        chart.setSpacing(4)
        chart.addWidget(label("各被试正确率", 13, INK))
        self.bars = Bars("各被试正确率")
        self.bars.setMinimumSize(200, 120)
        chart.addWidget(self.bars, 1)
        row.addLayout(chart, 6)
        body.addLayout(row)
        return self.detail

    def build_records(self):
        box, _, head, body = panel("最近实验")
        head.addStretch()
        head.addWidget(link("全部记录…", lambda: self.history_requested.emit("")))
        self.records = table(["时间", "任务", "被试", "结果"])
        self.records.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.records.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 92), (2, 42), (3, 96)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.records.setColumnWidth(column, width)
        self.records.setToolTip("双击查看这场实验")
        self.records.cellDoubleClicked.connect(lambda row, _: self.history_requested.emit(self.directories[row]))
        self.history = QStackedWidget()
        self.history.addWidget(self.records)
        nothing = label("还没有记录。", 13, MUTED)
        nothing.setContentsMargins(12, 10, 12, 10)
        nothing.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.history.addWidget(nothing)
        body.addWidget(self.history, 1)
        box.setMinimumWidth(300)
        box.setMaximumWidth(344)
        return box

    # Content

    def show_templates(self):
        self.templates.open_below(self.create, self.read)

    @property
    def current(self):
        row = self.plans.currentRow()
        return self.tasks[row] if 0 <= row < len(self.tasks) and self.plans.selectedItems() else None

    def open_row(self, row):
        if 0 <= row < len(self.tasks):
            self.open_requested.emit(self.tasks[row].path)

    def set_status(self, key, *values, **more):
        self.cells[key].show_state(*values, **more)
        count = sum(cell.state == "warn" for cell in self.cells.values())
        self.attention.setText(f"{count} 项需要注意" if count else "")

    def set_tasks(self, tasks, selected=None):
        """selected: a path to choose, else the row chosen before stays."""
        before = self.current.path if self.current else None
        self.plans.blockSignals(True)
        self.plans.setRowCount(0)
        self.tasks = tasks
        for number, task in enumerate(tasks):
            fill(self.plans, number, [task.name, task.kind, task.trials, task.people, task.accuracy, task.last],
                 task.problem or task.path)
            if task.problem:
                for column in range(self.plans.columnCount()):
                    self.plans.item(number, column).setForeground(QColor(RED))
        paths = [task.path for task in tasks]
        if tasks:
            self.plans.selectRow(next((paths.index(path) for path in (selected, before) if path in paths), 0))
        self.plans.blockSignals(False)
        self.list.setCurrentIndex(0 if tasks else 1)
        self.show_detail()

    def show_detail(self):
        task = self.current
        self.detail.setVisible(task is not None)
        if task is None:
            return
        self.detail_name.setText(task.name)
        usable = task.plan is not None
        self.start_button.setEnabled(usable)
        self.open_button.setEnabled(usable)
        self.analyse.setVisible(task.runs > 0)
        self.view.setPixmap(picture(task.plan, self.registry, QSize(200, 132), self.devicePixelRatioF()))
        while self.facts.rowCount():
            self.facts.removeRow(0)
        for name, value in task.facts or [("无法读取", task.problem)]:
            text = label(value, 13, INK if usable else RED)
            text.setWordWrap(True)
            self.facts.addRow(label(name, 13, MUTED), text)
        if task.bars:
            self.bars.set_data(task.bars, task.mean)
        else:
            self.bars.clear(task.empty)

    def set_records(self, recordings):
        self.records.setRowCount(0)
        self.directories = [str(record.directory) for record in recordings]
        for number, record in enumerate(recordings):
            attempts = record.attempts
            valid = sum(bool(a.get("valid")) for a in attempts)
            planned = record.summary.get("planned") or len(attempts)
            result = STATUS.get(record.status, record.status)
            if attempts:
                result += f" {valid}/{planned}"
            subject = "试跑" if record.snapshot.get("purpose") == "trial" else record.subject
            fill(self.records, number, [record.date[5:16], record.name, subject, result],
                 f"{record.date}  {record.name}  被试 {record.subject}  {result}\n{record.directory}")
            if record.status != "complete":
                self.records.item(number, 3).setForeground(QColor(RED))
        self.history.setCurrentIndex(0 if recordings else 1)
