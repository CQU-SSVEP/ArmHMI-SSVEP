"""Offline experiment console; never imports the legacy sender or its QSettings."""
from copy import deepcopy
import json
import sys
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QFileDialog, QLineEdit, QMainWindow, QMenu, QMessageBox, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from .components import NAMES
from .tones import tone_file
from .modules import Registry
from .event_ui import RunMonitor
from .transfer_ui import ExportDialog, locate_files
from .markers import AUTOMATIC
from .presentation import DisplaySettings, Participant, check_refresh
from .session import Session, preflight
from .module_editor import ModuleEditor, groups, show_check
from .history import History
from .plan_editor import PlanEditor, source_name
from .devices.sources import source_kind
from .values import Values, compact
from .style import (BLUE, CENTER, CSS, GREEN, INK, MUTED, PAPER, Switch, button, divider,
                    icon, label, scroll, tool)
from .plans import (BUILTIN_PLANS, DEFAULT_PLAN, SAMPLES, plan_file, read_plan, save_plan,
                    select_algorithm, sources, uses_confirmation, validate)


def heading(layout, title):
    row = QHBoxLayout()
    row.addWidget(label(title, 17, INK, True))
    row.addStretch()
    layout.addLayout(row)
    return row


class Targets(QWidget):
    """The operator's grid stays static even when the participant grid is modulated."""
    def __init__(self):
        super().__init__()
        self.setMinimumSize(354, 234)
        self.reset()

    def reset(self, frequencies=()):
        self.frequencies = frequencies
        self.scores = []
        self.selected = self.cue = None
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.frequencies:
            p.setPen(QColor(MUTED))
            p.drawText(self.rect(), CENTER, "点击开始回放，查看候选目标")
            return
        rows = (len(self.frequencies) + 3) // 4
        gap = 9
        w = (self.width() + gap) / 4
        h = (self.height() + gap) / rows
        for i, hz in enumerate(self.frequencies):
            r = QRectF(i % 4*w + 1, i // 4*h + 1, w-gap-2, h-gap-2)
            hit = self.selected == hz
            prompt = self.cue == hz
            color = BLUE if prompt else GREEN if hit else INK
            p.setBrush(QColor("#e7f2ff" if prompt else "#e6f7ef" if hit else PAPER))
            p.setPen(QPen(QColor("#0b7cef" if prompt else "#28a66a"), 1.5) if hit or prompt else Qt.PenStyle.NoPen)
            p.drawRoundedRect(r, 11, 11)
            score = self.scores[i] if i < len(self.scores) else None
            detail = "提示目标" if prompt else f"{score:.3f}" if score is not None else ""
            font = QFont("Segoe UI")
            font.setPixelSize(11)
            p.setFont(font)
            p.setPen(QColor(color if hit or prompt else "#83858d"))
            p.drawText(r.adjusted(9, 5, 0, 0), Qt.AlignmentFlag.AlignTop, f"{i+1:02d}")
            if hit:
                x, y = r.right()-15, r.top()+13
                p.setPen(QPen(QColor(GREEN), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(x-4, y), QPointF(x-1, y+3))
                p.drawLine(QPointF(x-1, y+3), QPointF(x+5, y-4))
            font.setPixelSize(23 if h >= 94 else 20)
            font.setWeight(QFont.Weight.DemiBold)
            p.setFont(font)
            p.setPen(QColor(color))
            offset = -7 if detail else 2
            p.drawText(r.translated(0, offset), CENTER, f"{hz:g}")
            if detail:
                font.setPixelSize(13)
                font.setWeight(QFont.Weight.Normal)
                p.setFont(font)
                p.setPen(QColor(color if hit or prompt else MUTED))
                p.drawText(r.translated(0, 15), CENTER, detail)
            if score is not None:
                track = QRectF(r.left()+11, r.bottom()-9, r.width()-22, 3)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#c8ebda" if hit else "#e4e5ea"))
                p.drawRoundedRect(track, 1.5, 1.5)
                track.setWidth(track.width() * max(0, min(score, 1)))
                p.setBrush(QColor("#20a467" if hit else "#83b7f5"))
                p.drawRoundedRect(track, 1.5, 1.5)
        p.end()


class Waveform(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(88)
        self.session = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.session
        w, h = self.width(), self.height()-22
        span = min(s.total, s.trace_limit) if s else 1
        first = max(0, s.position - span) if s else 0
        duration = span / s.rate if s else 4.0
        p.setPen(QColor("#ececf0"))
        p.setFont(QFont("Segoe UI", 9))
        for j in range(5):
            p.drawLine(0, j*h//4, w, j*h//4)
        tick = max(1, round(duration / 8))
        for j in range(0, int(duration)+1, tick):
            x = int(w*j/duration)
            p.drawLine(x, 0, x, h)
            p.save()
            p.setPen(QColor(MUTED))
            stamp = j + (first / s.rate if s else 0)
            text = f"{stamp:.1f} s" if first else f"{j} s"
            p.drawText(min(x+3, w-p.fontMetrics().horizontalAdvance(text)), h+17, text)
            p.restore()
        if not s or not s.position:
            p.fillRect(QRectF(w/2 - 106, h/2 - 18, 212, 36), QColor("white"))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, 0, w, h), CENTER, "开始实验后显示回放波形")
            p.end()
            return
        if s.windows:
            win = s.windows[-1]
            p.fillRect(QRectF(w * (win["start"]-first)/span, 0, w*s.width/span, h),
                       QColor(27, 103, 238, 17))
        stride = max(1, len(s.trace) // max(1, 2 * w))
        data = s.trace[::stride].astype(float, copy=False)
        ys = (data - np.mean(data)) / max(np.ptp(data), 1.e-12)
        path = QPainterPath()
        for i, value in enumerate(ys):
            point = QPointF(i*stride*w/span, h*(.5 - .70*value))
            if i:
                path.lineTo(point)
            else:
                path.moveTo(point)
        p.setPen(QPen(QColor("#1274e6"), 1.3))
        p.drawPath(path)
        if s.last_decision_end is not None and s.last_decision_end >= first:
            x = int(w*(s.last_decision_end-first)/span)
            p.setPen(QPen(QColor(GREEN), 1.5))
            p.drawLine(x, 0, x, h)

class Console(QMainWindow):
    def __init__(self, plan, output, headless=False, fast=False, plan_path=None):
        super().__init__()
        self.plan, self.output = plan, output
        self.headless, self.fast = headless, fast
        self.session = None
        self.sound_until = 0
        self.registry = Registry()
        self.setWindowTitle("脑机实验平台 · 离线回放")
        self.setWindowIcon(icon("wave", BLUE))
        self.setMinimumSize(900, 560)
        available = self.screen().availableGeometry()
        self.resize(1216 if headless else min(1216, available.width()-24),
                    768 if headless else min(768, available.height()-48))
        self.setStyleSheet(CSS)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.library = self.output / "plans"
        self.display_mode = "window"
        self.display_screen = QApplication.primaryScreen()
        self.enable_flicker = False
        self.participant = Participant()
        self.participant.pause_requested.connect(self.pause_display)
        self.participant.rated.connect(self.rate_fatigue)
        self.sidebar = self.build_sidebar()
        layout.addWidget(self.sidebar)
        layout.addWidget(divider(vertical=True))
        layout.addWidget(self.build_workspace(), 1)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.inputs = [self.files, self.trial, self.algorithms, *self.checks, self.chooser, self.display_button,
                       self.new, self.edit_button, self.open_button, self.save_button, self.export_button,
                       self.subject,
                       self.parameters_button, self.check_button, self.history]
        self.loading = True
        for control in (self.files, self.algorithms):
            control.currentIndexChanged.connect(self.changed)
        self.trial.valueChanged.connect(self.changed)
        for check in self.checks:
            check.toggled.connect(self.changed)
        self.chooser.activated.connect(self.switch_plan)
        for file in (*BUILTIN_PLANS, *sorted(self.library.glob("*.json")),
                     *sorted(self.library.glob("*/experiment.json"))):
            self.chooser.addItem(file.parent.name if file.name == "experiment.json" else file.stem, str(file))
            try:
                self.chooser.setItemText(self.chooser.count()-1, read_plan(file, allow_missing=True)["name"])
            except (OSError, ValueError):
                pass
        self.load(plan, plan_path)
        if self.registry.errors:
            self.path.setText("  ".join(self.registry.errors))

    def build_sidebar(self):
        sidebar = QWidget()
        sidebar.setObjectName("rail")
        sidebar.setFixedWidth(276)
        column = QVBoxLayout(sidebar)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        brand = QHBoxLayout()
        self.brand = brand
        brand.setContentsMargins(22, 23, 18, 20)
        brand.setSpacing(10)
        mark = QLabel()
        mark.setFixedSize(32, 32)
        mark.setStyleSheet("background:#0878ef;border-radius:9px;")
        mark.setAlignment(CENTER)
        mark.setPixmap(icon("wave", "#ffffff").pixmap(QSize(25, 25), self.devicePixelRatioF()))
        brand.addWidget(mark)
        brand.addWidget(label("脑机实验平台", 18, INK, True))
        brand.addStretch()
        column.addLayout(brand)

        form = QWidget()
        form.setObjectName("settings")
        c = QVBoxLayout(form)
        self.form_layout = c
        c.setContentsMargins(20, 6, 20, 15)
        c.setSpacing(7)
        column.addWidget(scroll(form, "rail"), 1)
        actions = QHBoxLayout()
        actions.setSpacing(1)
        actions.addWidget(label("实验方案", 13, MUTED, True))
        actions.addStretch()
        self.new = tool("plus", "新建方案", lambda: self.edit(True))
        self.open_button = tool("folder", "打开方案", self.open_plan)
        self.save_button = tool("save", "另存为", self.save_as)
        self.export_button = tool("export", "导出方案目录", self.export_plan)
        for control in (self.new, self.open_button, self.save_button, self.export_button):
            actions.addWidget(control)
        c.addLayout(actions)
        self.chooser = QComboBox()
        c.addWidget(self.chooser)
        self.edit_button = button("编辑方案", self.edit)
        self.parameters_button = button("模块参数", self.edit_parameters)
        options = QHBoxLayout()
        for control in (self.edit_button, self.parameters_button):
            control.setObjectName("panelAction")
            options.addWidget(control, 1)
        c.addLayout(options)
        c.addSpacing(10)
        c.addWidget(label("被试编号", 13, MUTED, True))
        self.subject = QLineEdit()
        self.subject.setPlaceholderText("选填")
        c.addWidget(self.subject)
        c.addSpacing(12)
        c.addWidget(divider())
        c.addSpacing(8)
        self.files = QComboBox()
        self.trial = QSpinBox()
        self.trial.setFixedWidth(88)
        self.quick = [label("数据源", 13, MUTED, True), self.files,
                      label("试次", 14), self.trial]
        c.addWidget(self.quick[0])
        c.addWidget(self.files)
        trial = QHBoxLayout()
        trial.addWidget(self.quick[2])
        trial.addStretch()
        trial.addWidget(self.trial)
        c.addLayout(trial)
        self.plan_info = label("", 13, MUTED)
        self.plan_info.setWordWrap(True)
        c.addWidget(self.plan_info)
        c.addSpacing(9)
        c.addWidget(label("解码算法", 13, MUTED, True))
        self.algorithms = QComboBox()
        for (kind, key), spec in self.registry.entries.items():
            if kind == "algorithms":
                self.algorithms.addItem(spec["name"], key)
        self.algorithms.addItem("关闭", None)
        c.addWidget(self.algorithms)
        for combo, title in ((self.chooser, "实验方案"), (self.files, "数据源"),
                             (self.algorithms, "解码算法")):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setAccessibleName(title)
            combo.currentTextChanged.connect(combo.setToolTip)
        self.trial.setAccessibleName("试次")
        self.subject.setAccessibleName("被试编号")
        c.addSpacing(12)
        c.addWidget(divider())
        c.addSpacing(8)
        c.addWidget(label("反馈方式", 13, MUTED, True))
        self.checks = []
        for (kind, key), spec in sorted(self.registry.entries.items(), reverse=True):
            if kind == "feedback":
                check = Switch(spec["name"])
                check.setProperty("module", key)
                self.checks.append(check)
                c.addWidget(check)
        c.addStretch()
        self.display_button = button("  被试屏幕", self.configure_display, symbol="screen")
        self.display_button.setObjectName("display")
        self.display_button.setIconSize(QSize(19, 19))
        self.display_button.setMinimumHeight(40)
        display = QHBoxLayout(self.display_button)
        display.setContentsMargins(0, 0, 4, 0)
        display.setSpacing(4)
        display.addStretch()
        self.screen_name = label("", 13, MUTED)
        chevron = QLabel()
        chevron.setPixmap(icon("next").pixmap(QSize(14, 14), self.devicePixelRatioF()))
        for item in (self.screen_name, chevron):
            item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            display.addWidget(item)
        dock = QVBoxLayout()
        dock.setContentsMargins(16, 0, 16, 14)
        dock.setSpacing(8)
        dock.addWidget(divider())
        dock.addWidget(self.display_button)
        column.addLayout(dock)
        return sidebar

    def resizeEvent(self, event):
        if hasattr(self, "footer"):
            short = self.height() < 640
            margin = 18 if self.width() < 1000 else 30
            self.sidebar.setFixedWidth(244 if self.width() < 1000 else 276)
            self.form_layout.setSpacing(3 if self.height() < 690 else 7)
            self.brand.setContentsMargins(22, 11 if short else 23, 18, 10 if short else 20)
            self.header.setContentsMargins(margin, 10 if short else 20, margin, 9 if short else 18)
            self.content.setContentsMargins(margin, 10 if short else 20, margin, 6 if short else 10)
            self.content.setSpacing(12 if short else 18)
            self.footer.setContentsMargins(margin, 5 if short else 9, margin-7, 5 if short else 10)
        super().resizeEvent(event)

    def build_workspace(self):
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        top = QHBoxLayout()
        self.header = top
        top.setContentsMargins(30, 20, 30, 18)
        top.setSpacing(8)
        title = QVBoxLayout()
        title.setSpacing(4)
        self.title = label("", 24, INK, True)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.addWidget(self.title)
        self.progress = label("", 13, MUTED)
        self.progress.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.addWidget(self.progress)
        top.addLayout(title, 1)
        self.pause_button = button("暂停", lambda: self.operate("resume" if self.session.paused else "pause"),
                                   symbol="pause")
        self.redo_button = button("重做", lambda: self.operate("redo"), symbol="retry")
        self.more = tool("more", "其他操作", lambda: None)
        self.more.setFixedSize(34, 34)
        self.more.setIconSize(QSize(22, 22))
        menu = QMenu(self)
        self.invalid_action = menu.addAction("标记本次无效", lambda: self.operate("mark_invalid"))
        self.skip_action = menu.addAction("跳过当前试次", lambda: self.operate("skip"))
        self.marker_menu = menu.addMenu("添加标记")
        self.more.setMenu(menu)
        self.check_button = button("实验前检查", self.check_plan, symbol="check")
        top.addWidget(self.check_button)
        self.button = button("开始实验", self.toggle, True, "play")
        self.button.setMinimumSize(124, 38)
        for control in (self.pause_button, self.redo_button, self.more, self.button):
            top.addWidget(control)
        layout.addLayout(top)
        layout.addWidget(divider())

        canvas = QWidget()
        canvas.setObjectName("canvas")
        content = QVBoxLayout(canvas)
        self.content = content
        content.setContentsMargins(30, 20, 30, 10)
        content.setSpacing(18)
        center = QHBoxLayout()
        center.setSpacing(24)
        body = QVBoxLayout()
        body.setSpacing(12)
        title = heading(body, "候选目标")
        self.output_title = title.itemAt(0).widget()
        self.output_detail = label("", 13, MUTED)
        title.addWidget(self.output_detail)
        self.targets = Targets()
        self.values = Values()
        body.addWidget(self.targets, 1)
        body.addWidget(self.values, 1)
        self.note = label("", 13, MUTED)
        self.note.setMinimumHeight(24)
        body.addWidget(self.note)
        self.rating_bar = QWidget()
        scores = QHBoxLayout(self.rating_bar)
        scores.setContentsMargins(0, 0, 0, 0)
        scores.setSpacing(6)
        scores.addWidget(label("疲劳评分", 13, MUTED))
        for value in range(1, 6):
            scores.addWidget(button(str(value), lambda checked=False, v=value: self.rate_fatigue(v)))
        body.addWidget(self.rating_bar)
        center.addLayout(body, 5)
        center.addWidget(divider(vertical=True))
        center.addLayout(self.build_results(), 3)
        content.addLayout(center, 3)
        content.addWidget(divider())
        signals = QVBoxLayout()
        signals.setSpacing(12)
        header = heading(signals, "信号波形")
        self.meta = label("", 13, MUTED)
        header.insertSpacing(1, 12)
        header.insertWidget(2, self.meta)
        self.clock = label("0.00 s", 14, INK, True)
        header.addWidget(self.clock)
        signals.addLayout(header)
        self.wave = Waveform()
        signals.addWidget(self.wave, 1)
        content.addLayout(signals, 2)
        layout.addWidget(scroll(canvas), 1)
        layout.addWidget(divider())
        footer = QHBoxLayout()
        self.footer = footer
        footer.setContentsMargins(30, 9, 23, 10)
        footer.setSpacing(8)
        self.path = label("", 13, MUTED)
        self.path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.path, 1)
        self.monitor = None
        self.monitor_button = button("运行监测", self.show_monitor)
        self.monitor_button.setObjectName("link")
        footer.addWidget(self.monitor_button)
        self.history = button("实验记录", self.open_history, symbol="history")
        self.folder = button("打开目录", self.open_folder, symbol="folder")
        self.folder.setToolTip("打开记录目录")
        for control, name in ((self.history, "history"), (self.folder, "folder")):
            control.setObjectName("link")
            control.setIcon(icon(name, BLUE))
            control.setEnabled(False)
            footer.addWidget(control)
        layout.addLayout(footer)
        return container

    def build_results(self):
        metrics = QVBoxLayout()
        metrics.setSpacing(8)
        status = heading(metrics, "解码结果")
        self.state = label("等待回放", 13, MUTED)
        status.addWidget(self.state)
        metrics.addSpacing(2)
        readout = QHBoxLayout()
        readout.setSpacing(7)
        self.answer = label("—")
        self.answer.setStyleSheet('font:600 39px "Segoe UI"; color:#1d1d20;')
        self.unit = label("Hz", 18, MUTED)
        self.unit.setContentsMargins(0, 11, 0, 0)
        readout.addWidget(self.answer, 0, Qt.AlignmentFlag.AlignBaseline)
        readout.addWidget(self.unit, 0, Qt.AlignmentFlag.AlignBaseline)
        readout.addStretch()
        metrics.addLayout(readout)
        self.rules = label("", 13, MUTED)
        self.rules.setWordWrap(True)
        metrics.addWidget(self.rules)
        metrics.addSpacing(6)
        table = QGridLayout()
        table.setContentsMargins(0, 0, 0, 0)
        table.setHorizontalSpacing(9)
        table.setVerticalSpacing(6)
        self.cells = []
        for i in range(5):
            values = ["窗", "时间 / s", "频率 / Hz", "得分"] if i == 0 else [""]*4
            items = []
            for j, value in enumerate(values):
                item = label(value, 12 if not i else 14, MUTED if not i else INK)
                item.setMinimumHeight(20)
                item.setAlignment(Qt.AlignmentFlag.AlignVCenter |
                                  (Qt.AlignmentFlag.AlignLeft if j < 2 else Qt.AlignmentFlag.AlignRight))
                table.addWidget(item, 0 if i == 0 else i+1, j)
                items.append(item)
            if i:
                self.cells.append(items)
            else:
                self.prediction_header = items[2]
        table.addWidget(divider(), 1, 0, 1, 4)
        table.setColumnStretch(0, 1)
        table.setColumnStretch(1, 5)
        table.setColumnStretch(2, 3)
        table.setColumnStretch(3, 3)
        metrics.addLayout(table)
        metrics.addStretch()
        self.outcome = label("", 13, MUTED)
        self.outcome.setWordWrap(True)
        self.result_info = label("", 13, MUTED)
        self.result_info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        metrics.addWidget(self.result_info)
        metrics.addWidget(self.outcome)
        return metrics

    @property
    def simulated(self):
        return isinstance(self.files.currentData(), dict)

    def current_plan(self):
        p = deepcopy(self.plan)
        if len(sources(p)) == 1:
            item = sources(p)[0]
            selected = self.files.currentData()
            if self.simulated:
                item.update(selected)
            else:
                if source_kind(item) == "simulated":
                    item.clear()
                item["file"] = selected
            item["trial"] = self.trial.value()
        p["algorithm"] = select_algorithm(p, self.algorithms.currentData())
        enabled = [c.property("module") for c in self.checks if c.isChecked() and not c.isHidden()]
        # Sidebar order is only for display. Append new selections after the plan's outputs.
        configured = {entry["id"] for entry in p["feedback"]}
        p["feedback"] = [entry for entry in p["feedback"] if entry["id"] in enabled]
        p["feedback"].extend({"id": k, "config": {}} for k in enabled if k not in configured)
        for kind, _, spec, entry in groups(p, self.registry):
            key = kind, spec["id"]
            if key in self.module_edits:
                entry["config"] = deepcopy(self.module_edits[key])
        return p

    def remember_parameters(self, plan):
        for kind, _, spec, entry in groups(plan, self.registry):
            key = kind, spec["id"]
            if "config" in entry:
                self.module_edits[key] = entry["config"]
            else:
                self.module_edits.pop(key, None)

    def load(self, plan, path=None, dirty=False, *, keep_drafts=False):
        validate(plan, self.registry)
        files = sources(plan)
        first = files[0]
        self.loading = True
        self.plan = deepcopy(plan)
        if not keep_drafts:
            self.module_edits = {}
        self.remember_parameters(self.plan)
        self.files.clear()
        maximum = max(9999, first["trial"])
        if source_kind(first) == "simulated":
            self.files.addItem(source_name(first), first)
            for file in sorted(SAMPLES.glob("target_*.mat")):
                self.files.addItem(file.name, str(file))
        else:
            source = Path(first["file"])
            for file in sorted(set(source.parent.glob("target_*.mat")) | {source}):
                self.files.addItem(file.name, str(file))
            self.files.setCurrentIndex(self.files.findData(str(source)))
            if source.parent == SAMPLES:
                maximum = 15
        self.trial.setRange(1, maximum)
        self.trial.setValue(first["trial"])
        self.restore_algorithm()
        selected = {item["id"] for item in plan["feedback"]}
        for check in self.checks:
            check.setChecked(check.property("module") in selected)
        if path is None and first.get("file") and Path(first["file"]).parent == SAMPLES:
            path = DEFAULT_PLAN if plan == read_plan() else None
        key = str(path) if path else ""
        if hasattr(self, "plan_index"):
            self.chooser.setItemText(self.plan_index, self.chooser.itemText(self.plan_index).removesuffix("  *"))
        draft = self.chooser.findData("")
        if draft >= 0:
            self.chooser.removeItem(draft)
        i = self.chooser.findData(key)
        if i < 0:
            i = self.chooser.count()
            self.chooser.addItem(plan["name"], key)
        self.plan_index = i
        self.chooser.setCurrentIndex(i)
        if path:
            self.chooser.setItemData(i, str(path), Qt.ItemDataRole.ToolTipRole)
        self.loading = False
        self.dirty = dirty
        self.invalidate()

    def restore_algorithm(self):
        alg = self.plan["algorithm"]
        index = self.algorithms.findData(alg["id"]) if alg else self.algorithms.count() - 1
        self.algorithms.setCurrentIndex(index)

    def changed(self):
        if self.loading:
            return
        self.dirty = True
        if self.simulated and self.registry.requires_frequencies("algorithms", self.algorithms.currentData()):
            # Returning from a file to simulation. The new selection triggers changed() again.
            self.restore_algorithm()
            return
        self.invalidate()

    def discard_ok(self):
        return not self.dirty or QMessageBox.question(
            self, "未保存的方案", "切换方案将放弃当前更改，继续吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def switch_plan(self, i):
        self.chooser.setCurrentIndex(self.plan_index)
        if i != self.plan_index and self.discard_ok():
            path = self.chooser.itemData(i)
            self.open_path(Path(path) if path else DEFAULT_PLAN)

    def open_path(self, path):
        try:
            path = plan_file(path)
            plan = read_plan(path, allow_missing=True)
            changed = locate_files(plan, self.registry, self)
            if changed is not None:
                self.load(plan, path, dirty=changed)
                if changed:
                    self.path.setText("已重新定位文件。请检查方案并导出到新目录。")
        except (ValueError, KeyError, OSError, TypeError) as exc:
            QMessageBox.warning(self, "无法打开方案", str(exc))

    def open_plan(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开实验方案", str(self.library), "实验方案 (*.json)")
        if path and self.discard_ok():
            self.open_path(Path(path))

    def edit(self, new=False):
        plan = self.current_plan()
        if new:
            plan["name"] = "新建实验方案"
        dialog = PlanEditor(plan, self)
        if dialog.exec() and (not new or self.discard_ok()):
            self.load(dialog.plan, dirty=True, keep_drafts=not new)
        dialog.deleteLater()

    def edit_parameters(self):
        plan = self.current_plan()
        dialog = ModuleEditor(plan, self.registry, self)
        if dialog.exec() and dialog.plan != plan:
            # Keep the source selector and the drafts of other modules intact.
            self.remember_parameters(dialog.plan)
            self.changed()
        dialog.deleteLater()

    def check_plan(self):
        try:
            plan = self.current_plan()
            changed = locate_files(plan, self.registry, self)
            if changed is None:
                return
            if changed:
                self.load(plan, dirty=True, keep_drafts=True)
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                report = preflight(plan, self.registry)
            finally:
                QApplication.restoreOverrideCursor()
        except Exception as exc:
            QMessageBox.warning(self, "检查未通过", str(exc))
            return
        show_check(report, self)

    def save_to(self, path):
        if path.resolve() in BUILTIN_PLANS:
            raise ValueError("请另存为新文件，保留内置方案")
        plan = self.current_plan()
        validate(plan, self.registry)
        save_plan(plan, path)
        self.load(read_plan(path), path)
        self.path.setText(f"方案已保存   /   {path.name}")

    def save_as(self):
        try:
            self.library.mkdir(parents=True, exist_ok=True)
            path, _ = QFileDialog.getSaveFileName(self, "保存实验方案", str(self.library),
                                                  "实验方案 (*.json)")
            if path:
                self.save_to(Path(path))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))

    def export_plan(self):
        dialog = ExportDialog(self.current_plan(), self)
        if dialog.exec():
            path = dialog.path
            if path.parent.parent == self.library:
                self.chooser.addItem(f"{dialog.plan['name']}  ·  {path.parent.name}", str(path))
            self.path.setText(f"方案已导出   /   {path.parent.name} / experiment.json")
            self.path.setToolTip(str(path))
        dialog.deleteLater()

    def open_history(self):
        current = self.session.directory if self.session and self.session.done else None
        dialog = History(self.output, self, selected=current)
        dialog.exec()
        dialog.deleteLater()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.session.directory)))

    def controls(self, active):
        single = len(sources(self.plan)) == 1
        for control in self.quick:
            control.setVisible(single)
        self.plan_info.setVisible(not single)
        if not active:
            self.progress.setText(("模拟信号" if self.simulated else "文件回放") + "   ·   外设发送已关闭")
        self.button.setObjectName("stop" if active else "primary")
        self.button.setIcon(icon("stop", "#c32428") if active else icon("play", "white"))
        self.button.style().unpolish(self.button)
        self.button.style().polish(self.button)
        for control in (self.pause_button, self.redo_button, self.more):
            control.setVisible(active)
        for control in self.inputs:
            control.setEnabled(not active)
        self.check_button.setVisible(not active)
        self.parameters_button.setEnabled(not active and any(groups(self.current_plan(), self.registry)))
        self.display_button.setEnabled(not active and not self.simulated and bool(self.plan["paradigm"]))
        self.rating_bar.hide()
        self.note.show()
        if not active and not single:
            cfg = self.plan["paradigm"].get("config", {})
            self.plan_info.setText(f"{len(sources(self.plan))} 个试次  ·  提示 {cfg.get('cue_s', 0):g} s"
                                   f"  ·  休息 {cfg.get('rest_s', 0):g} s")

    def clear_result(self):
        self.answer.setText("—")
        self.unit.setVisible(self.frequency_mode and self.algorithms.currentData() is not None)
        self.values.set_value(None)
        self.answer.setToolTip("")
        self.result_info.clear()
        self.result_info.setToolTip("")
        self.clock.setText("0.00 s")
        self.note.setText("编号对应被试屏幕，数值下方显示当前窗得分。" if self.frequency_mode else "等待信号窗口")
        self.outcome.setText("等待首个完整窗口")
        for row in self.cells:
            for cell in row:
                cell.clear()
                cell.setToolTip("")

    def invalidate(self):
        from core.eeg_sources import NAKANISHI_FREQUENCIES
        key = self.algorithms.currentData()
        self.output_type = self.registry.entries.get(("algorithms", key), {}).get("output")
        paradigm = (self.plan["paradigm"] or {}).get("id")
        self.frequency_mode = self.output_type == "frequency" or (
            not key and self.registry.requires_frequencies("paradigms", paradigm))
        for i in range(self.algorithms.count()):
            needs_grid = self.registry.requires_frequencies("algorithms", self.algorithms.itemData(i))
            self.algorithms.model().item(i).setEnabled(not self.simulated or not needs_grid)
        for box in self.checks:
            box.setVisible(self.registry.feedback_enabled(box.property("module"), self.output_type, self.simulated))
        self.targets.setVisible(self.frequency_mode)
        self.values.setVisible(not self.frequency_mode)
        self.output_title.setText("候选目标" if self.frequency_mode else
                                  "各通道输出" if self.output_type == "channels" else "当前预测")
        self.output_detail.setText("频率 / Hz" if self.frequency_mode else
                                   "相对幅值" if self.output_type == "channels" else "")
        self.prediction_header.setText("频率 / Hz" if self.frequency_mode else
                                       "最大值" if self.output_type == "channels" else "预测")
        self.enable_flicker = False
        self.display_label()
        self.clear_result()
        self.controls(False)
        self.chooser.setItemText(self.plan_index, self.plan["name"] + ("  *" if self.dirty else ""))
        self.title.setText(self.plan["name"])
        self.title.setToolTip(self.plan["name"])
        builtin_file = not self.simulated and Path(self.files.currentData()).parent == SAMPLES
        self.targets.reset(NAKANISHI_FREQUENCIES if self.frequency_mode and builtin_file else ())
        self.wave.session = None
        self.wave.update()
        self.state.setText("等待回放")
        algorithm = self.current_plan()["algorithm"]
        self.rules.setVisible(uses_confirmation(algorithm))
        if uses_confirmation(algorithm):
            config = algorithm.get("config", {})
            criterion = "同频" if self.frequency_mode else "命中"
            self.rules.setText(f"连续 {config.get('confirmations', 3)} 窗{criterion}   ·   每窗得分 ≥ "
                               f"{config.get('threshold', .4):.3g}")
        source = self.files.currentData()
        prefix = f"{source['rate']} Hz   ·   " if self.simulated else ""
        self.meta.setText(prefix + f"窗长 {self.plan['window_s']:g} s   ·   步长 {self.plan['step_s']:g} s")
        self.path.setToolTip("")
        self.path.setText("方案已修改，点击“另存为”保存" if self.dirty else "记录将在回放时自动保存")
        self.folder.setEnabled(False)
        self.monitor_button.setEnabled(False)
        if self.monitor is not None:
            self.monitor.close()
            self.monitor.deleteLater()
            self.monitor = None
        self.button.setText("开始实验")

    def display_label(self):
        mode = {"window": "窗口", "fullscreen": "全屏", "off": "仅操作台"}[self.display_mode]
        enabled = self.enable_flicker or (self.session and not self.session.done and self.participant.flicker)
        self.screen_name.setText(mode + (" · 闪烁" if enabled else ""))
        self.display_button.setAccessibleName("被试屏幕 " + self.screen_name.text())

    def configure_display(self):
        dialog = DisplaySettings(self, self.display_mode, self.display_screen, self.enable_flicker)
        if dialog.exec():
            self.display_mode = dialog.mode.currentData()
            self.display_screen = dialog.screen.currentData()
            self.enable_flicker = dialog.flicker.isChecked() and not self.headless
            self.display_label()
        dialog.deleteLater()

    def pause_display(self):
        if self.session and not self.session.paused and not self.session.done:
            self.operate("pause")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.pause_display()
        elif (self.session and self.session.phase == "rating" and not event.isAutoRepeat()
              and event.text() in ("1", "2", "3", "4", "5")):
            self.rate_fatigue(int(event.text()))
        else:
            super().keyPressEvent(event)

    def rate_fatigue(self, value):
        if self.session and self.session.phase == "rating":
            self.session.rate_fatigue(value)
            self.tick()

    def setup_display(self, requested):
        view, s = self.participant, self.session
        self.show_participant = bool(s.paradigm and s.info.frequencies) and self.display_mode != "off"
        view.frames.clear()
        self.captured = set()
        view.flicker = bool(requested and self.show_participant and not self.headless)
        if self.show_participant:
            if self.display_screen not in QApplication.screens():
                raise ValueError("显示器已变更，请重新选择被试屏幕")
            view.frequencies = s.info.frequencies
            view.columns = getattr(s.paradigm, "columns", 4)
            view.contrast = getattr(s.paradigm, "contrast", .6)
            view.phase_step = getattr(s.paradigm, "phase_step_deg", 0)
            if view.flicker:
                check_refresh(view.frequencies, self.display_screen.refreshRate())
        self.display_label()

    def show_monitor(self):
        if self.monitor is None:
            self.monitor = RunMonitor(self.session, self)
        self.monitor.show()
        self.monitor.raise_()

    def add_marker(self, name):
        try:
            self.session.mark(name)
        except Exception as exc:
            self.stop(exc)

    def toggle(self):
        if self.session and not self.session.done:
            self.stop()
            return
        try:
            self.session = None
            self.show_participant = False
            requested = self.enable_flicker
            self.invalidate()
            s = self.session = Session(self.current_plan(), self.output, self.registry, self.subject.text().strip(),
                                       clock_mode="fast" if self.fast else "realtime")
            self.monitor_button.setEnabled(True)
            self.marker_menu.clear()
            for name, item in s.markers.items():
                if name not in AUTOMATIC:
                    self.marker_menu.addAction(f"{item['code']}  ·  {item['label']}",
                                               lambda checked=False, key=name: self.add_marker(key))
            self.marker_menu.menuAction().setVisible(bool(self.marker_menu.actions()))
            self.setup_display(requested)
            self.controls(True)
            self.wave.session = s
            self.path.setText(f"记录   /   {s.directory.name}")
            if s.warnings:
                if self.headless:
                    print("；".join(s.warnings), file=sys.stderr)
                self.path.setText("   ·   ".join(s.warnings))
                self.path.setToolTip("\n".join(s.warnings))
            self.button.setText("结束实验")
            self.meta.setText(f"通道 1 / {len(s.info.channels)}   ·   {s.rate:g} Hz   ·   "
                              f"窗长 {s.width/s.rate:g} s   ·   步长 {s.step/s.rate:g} s")
            self.start_attempt()
        except Exception as exc:
            self.stop(exc)

    def start_attempt(self):
        self.clear_result()
        s = self.session
        self.last_component = None
        if self.show_participant:
            view = self.participant
            view.present("blank")
            if not view.isVisible():
                view.open_on(self.display_screen, self.display_mode)
                if self.headless:
                    view.resize(960, 680)
            view.execution = s.execution
        self.wave.update()
        self.values.names = s.info.channels if self.output_type == "channels" else ()
        self.targets.reset(s.info.frequencies)
        self.pause_button.setText("暂停")
        self.pause_button.setIcon(icon("pause", INK))
        self.redo_button.setEnabled(bool(s.paradigm))
        self.more.setEnabled(True)
        self.invalid_action.setEnabled(True)
        self.skip_action.setEnabled(bool(s.paradigm))
        if not s.algorithm:
            self.outcome.setText("仅回放原始信号")
        self.start_time = time.perf_counter()
        self.next_console_draw = self.start_time
        if self.show_participant:
            view.onset = self.start_time + (s.cue + s.onset) / s.rate
            view.end = self.start_time + (s.cue + s.total) / s.rate
        self.update_phase()
        self.timer.start(2 if self.fast else 16)

    def update_phase(self):
        s = self.session
        target = s.source.annotations.get("target_hz") if self.frequency_mode else None
        cue = s.phase == "cue"
        self.targets.cue = target if cue else None
        self.targets.update()
        mode = "模拟信号" if self.simulated else "文件回放"
        info = f"{mode}  ·  试次 {s.index+1}/{len(s.trials)}  ·  第 {s.attempt} 次执行"
        if target is not None:
            info += f"    ·    目标 {target:g} Hz"
        self.progress.setText(info + ("    ·    无效" if s.invalid else ""))
        self.rating_bar.setVisible(s.phase == "rating")
        self.note.setVisible(s.phase != "rating")
        if s.phase == "component":
            step = s.component
            text = f"{NAMES[step.kind]}   {(step.end-s.clock)/s.rate:.1f} s"
            if step != self.last_component:
                self.last_component = step
                if step.kind == "tone":
                    self.play_sound(tone_file(s.directory, "prompt.wav", 440))
        elif s.phase == "rating":
            text = f"评分   {(s.rating_end-s.clock)/s.rate:.1f} s"
        elif cue:
            text = f"提示   {(s.cue-s.clock)/s.rate:.1f} s"
        elif s.phase == "rest":
            text = f"休息   {(s.rest_end-s.clock)/s.rate:.1f} s"
        elif s.phase == "feedback":
            text = "已确认"
        else:
            text = "解码中" if s.algorithm else "回放中"
        self.state.setText(text)
        if self.show_participant:
            self.present()

    def present(self):
        s, view = self.session, self.participant
        if s.phase == "component":
            step = s.component
            if step.kind == "text":
                view.present("text", step.text)
            else:
                view.present("fixation")
        elif s.phase == "cue" and self.targets.cue is not None:
            view.present("cue", self.targets.cue)
        elif s.phase == "running" and s.position < s.total and (view.flicker or s.position >= s.onset):
            view.present("grid")
        elif s.phase == "feedback" and self.targets.selected is not None:
            view.present("feedback", self.targets.selected)
        elif s.phase == "rating":
            view.present("rating")
        elif s.phase == "rest":
            view.present("text", "请休息")
        else:
            view.present("fixation")
        if self.headless:
            key = s.component.kind if s.phase == "component" else s.phase
            if key == "running" and view.scene != "grid":
                return
            if key not in self.captured:
                if not view.grab().save(str(s.directory / f"subject-{key}.png")):
                    raise OSError("被试画面保存失败")
                self.captured.add(key)

    def operate(self, action):
        s = self.session
        if not s or s.done:
            return
        try:
            if action == "mark_invalid":
                s.mark_invalid()
                self.invalid_action.setEnabled(False)
                self.update_phase()
                return
            self.timer.stop()
            self.stop_sound()
            getattr(s, action)()
            if s.done:
                self.stop()
            elif s.paused:
                self.participant.dismiss()
                self.rating_bar.hide()
                self.note.show()
                self.pause_button.setText("继续")
                self.pause_button.setIcon(icon("play", INK))
                self.redo_button.setEnabled(False)
                self.more.setEnabled(False)
                self.state.setText("已暂停")
                self.targets.reset(s.info.frequencies)
                self.values.set_value(None)
                self.result_info.setText("本次执行已中断，已保存原始数据")
                self.outcome.setText("继续时从本试次开头重做" if s.paradigm else "继续时从新样本重新取窗")
            else:
                self.start_attempt()
        except Exception as exc:
            self.stop(exc)

    def tick(self):
        s = self.session
        if not s or s.paused or s.done:
            return
        try:
            if self.show_participant and self.participant.flicker and self.participant.screen() != self.display_screen:
                self.operate("pause")
                self.path.setText("被试屏幕已变化，已暂停刺激。请结束后重新选择显示器。")
                return
            if self.fast:
                cursor = s.next_tick()
            else:
                cursor = int((time.perf_counter() - self.start_time) * s.rate)
            execution = s.execution
            for event in s.advance(cursor):
                if event["event"] == "prediction":
                    self.show_prediction(event)
                if event["event"] == "feedback":
                    self.apply_feedback(event["payload"])
            if s.execution != execution:
                self.start_attempt()
                return
            if self.show_participant and self.participant.flicker and s.phase == "running":
                # The operator waveform can yield to the stimulus. Never throttle
                # the sample clock, inference, cue transitions or decision feedback.
                now = time.perf_counter()
                if self.participant.scene == "grid" and now < self.next_console_draw:
                    return
                self.next_console_draw = now + .1
            self.clock.setText(f"{s.position/s.rate:.2f}  /  {s.total/s.rate:.2f} s")
            self.wave.update()
            if s.done:
                self.stop()
            else:
                self.update_phase()
        except Exception as exc:
            self.stop(exc)

    def show_prediction(self, event):
        s = self.session
        if self.frequency_mode:
            self.targets.scores = event["details"].get("scores", [])
            self.targets.update()
        else:
            self.values.set_value(event["value"])
        recent = s.windows[-len(self.cells):]
        for i, (row, prediction) in enumerate(zip(self.cells, recent), s.window_count-len(recent)+1):
            interval = f"{prediction['start']/s.rate:.2f} – {prediction['end']/s.rate:.2f}"
            score = prediction["score"]
            value = prediction["value"]
            text = compact(value)
            if self.output_type == "channels" and isinstance(value, list) and value:
                text = compact(max(value))
            for cell, col in zip(row, (str(i), interval, text, f"{score:.3f}" if score is not None else "—")):
                cell.setText(col[:10] + "…" if cell is row[2] and len(col) > 10 else col)
            row[2].setToolTip(str(value))
        progress = f"已解码 {s.window_count} 窗"
        if "streak" in event["details"]:
            progress += f"   ·   连续命中 {event['details']['streak']} 窗"
        self.outcome.setText(progress)
        self.note.setText(f"样本区间  [{event['start']}, {event['end']})   ·   推理耗时 {event['inference_ms']:.1f} ms")
        if event["decision"] is not None:
            answer = compact(event["decision"])
            self.answer.setText(answer if len(answer) <= 9 else answer[:8] + "…")
            self.answer.setToolTip(str(event["decision"]))
            self.state.setText("已确认")
            self.outcome.setText(f"第 {s.window_count} 窗确认   ·   信号时间 {event['end']/s.rate:.3f} s")

    def apply_feedback(self, payload):
        if payload["kind"] == "text":
            self.result_info.setText(payload["text"])
            self.result_info.setToolTip(payload["text"])
            return
        if payload["kind"] == "highlight":
            self.targets.selected = payload["frequency"]
            self.targets.update()
        elif payload["kind"] == "sound":
            self.play_sound(payload)
        enabled = [box.text() for box in self.checks if box.isChecked() and not box.isHidden()]
        self.result_info.setText("反馈预览    " + "   /   ".join(enabled))

    def play_sound(self, payload):
        if not self.headless and sys.platform == "win32":
            import winsound
            winsound.PlaySound(str(self.session.directory / payload["file"]),
                               winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            self.sound_until = time.perf_counter() + .18

    def stop_sound(self):
        if time.perf_counter() < self.sound_until:
            import winsound
            winsound.PlaySound(None, 0)
        self.sound_until = 0

    def stop(self, error=None):
        self.timer.stop()
        self.participant.dismiss()
        s = self.session
        self.stop_sound()
        if s and not s.done:
            try:
                s.finish("failed" if error else "stopped", str(error) if error else None)
            except Exception as exc:
                error = exc
        self.display_label()
        if s and self.show_participant:
            try:
                s.record.save("presentation.json", self.participant.report(self.display_mode, self.headless))
            except OSError as exc:
                error = error or exc
        self.controls(False)
        self.button.setText("再次回放")
        if self.monitor is not None:
            self.monitor.refresh()
        if error:
            self.state.setText("回放失败")
            self.path.setText(str(error))
            self.folder.setEnabled(s is not None)
            if self.headless:
                print(repr(error))
                QApplication.exit(1)
            return
        self.folder.setEnabled(True)
        complete = s.summary["status"] == "complete"
        self.state.setText("回放完成" if complete else "已停止")
        if s.last_decision is None:
            self.unit.hide()
            self.answer.setText("未确认" if s.algorithm else "解码关闭")
        self.path.setText(f"有效试次 {s.summary['valid_trials']} / {len(s.trials)}   ·   "
                          f"{len(s.attempts)} 次执行   ·   {s.summary['samples']:,} 个采样点   ·   "
                          f"{s.summary['windows']} 次推理   ·   {s.summary['feedback']} 次反馈")
        self.centralWidget().layout().activate()
        if self.fast:
            # Flush child layouts before capturing a batch run's single rendered frame.
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        if not self.grab().save(str(s.directory / "preview.png")):
            self.path.setText(f"预览图保存失败，记录目录 {s.directory}")
            if self.headless:
                print(self.path.text())
                QApplication.exit(1)
            return
        if self.headless:
            print(json.dumps(dict(directory=str(s.directory), **s.summary), ensure_ascii=False))
            QApplication.exit(0)

    def closeEvent(self, event):
        if self.session and not self.session.done:
            self.stop()
        event.accept()
