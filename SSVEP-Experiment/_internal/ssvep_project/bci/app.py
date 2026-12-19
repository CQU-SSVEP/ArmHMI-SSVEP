"""Offline SSVEP console; never imports the legacy sender or its QSettings."""
from copy import deepcopy
import json
import sys
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QFileDialog, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from .components import NAMES
from .tones import tone_file
from .modules import Registry
from .presentation import DisplaySettings, Participant, check_refresh
from .session import Session
from .plan_editor import PlanEditor, button, show_history
from .plans import (BUILTIN_PLANS, DEFAULT_PLAN, read_plan, save_plan, select_algorithm,
                    sources, uses_confirmation, validate)

INK = "#132b47"
MUTED = "#546c86"
BLUE = "#215ed5"
TEAL = "#007b67"
CENTER = Qt.AlignmentFlag.AlignCenter

CSS = """
QWidget {font: 14px "Microsoft YaHei UI"; color: #132b47;}
QMainWindow, QWidget#root {background: #eff4fa;}
QFrame#panel {background: white; border: 1px solid #d9e3ee; border-radius: 12px;}
QLabel {background: transparent;}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {background: #f8fafd; padding: 5px 9px; border: 1px solid #cad7e5;
    border-radius: 5px; min-height: 24px; font-size: 14px;}
QComboBox:disabled, QSpinBox:disabled {color: #546c86;}
QComboBox QAbstractItemView {background: white; selection-background-color: #d3e5ff;
    selection-color: #132b47; padding: 3px;}
QCheckBox {spacing: 6px; font-size: 13px;}
QCheckBox:disabled {color: #63788e;}
QPushButton {background: #215ed5; border: none; color:white; padding: 9px 22px;
    font-weight: 600; border-radius: 6px;}
QPushButton:hover {background: #194cb0;}
QPushButton#secondary {background: #e7effb; color:#194b95; padding: 9px 15px;}
QPushButton#secondary:hover {background:#d5e5ff;}
QPushButton:disabled, QPushButton#secondary:disabled {background:#f1f4f8; color:#899cb1;}
QMenu {background:white; padding:5px;}
QMenu::item {padding:8px 24px;}
QMenu::item:selected {background:#e7effb;}
QPushButton#folder {background:transparent; padding: 4px; color:#215ed5;}
QPushButton#folder:disabled {color:#8798ab;}
"""


def label(text, size=14, color=INK, bold=False):
    item = QLabel(text)
    item.setStyleSheet(f"font-size:{size}px;color:{color};font-weight:{600 if bold else 400};")
    return item


def panel():
    box = QFrame()
    box.setObjectName("panel")
    layout = QVBoxLayout(box)
    layout.setContentsMargins(20, 15, 20, 16)
    layout.setSpacing(10)
    return box, layout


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
        self.setMinimumSize(420, 226)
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
        cols = 4
        rows = (len(self.frequencies) + cols - 1) // cols
        w, h = (self.width() + 10) / cols, (self.height() + 10) / rows
        for i, hz in enumerate(self.frequencies):
            r = QRectF((i % cols) * w + 1, (i // cols) * h + 1, w - 12, h - 12)
            hit = self.selected == hz
            prompt = self.cue == hz
            p.setPen(QPen(QColor(BLUE if prompt else TEAL if hit else "#dde6f0"), 2 if prompt else 1))
            p.setBrush(QColor("#ddebff" if prompt else TEAL if hit else "#f6f9fd"))
            p.drawRoundedRect(r, 7, 7)
            p.setFont(QFont("Segoe UI", 17, QFont.Weight.DemiBold))
            p.setPen(QColor("white" if hit else INK))
            p.drawText(r.adjusted(0, -11, 0, -11), CENTER, f"{hz:g}")
            p.setFont(QFont("Microsoft YaHei UI", 9))
            p.setPen(QColor("#e0fff4" if hit else MUTED))
            score = self.scores[i] if i < len(self.scores) else None
            caption = "提示目标" if prompt else "已选中" if hit else "Hz"
            if score is not None:
                caption += f"   ·   {score:.3f}"
            p.drawText(r.adjusted(0, 15, 0, 15), CENTER, caption)
            if score is not None:
                p.fillRect(QRectF(r.left()+9, r.bottom()-6, (w-30)*score, 3),
                           QColor("#8fffd6" if hit else "#7ba5e8"))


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
        duration = s.total / s.rate if s else 4.0
        p.setPen(QColor("#e0e9f3"))
        p.setFont(QFont("Segoe UI", 9))
        for j in range(5):
            p.drawLine(0, j*h//4, w, j*h//4)
        for j in range(int(duration)+1):
            x = int(w*j/duration)
            p.drawLine(x, 0, x, h)
            p.save()
            p.setPen(QColor(MUTED))
            p.drawText(min(x+3, w-23), h+17, f"{j} s")
            p.restore()
        if not s or not s.position:
            return
        if s.windows:
            win = s.windows[-1]
            p.fillRect(QRectF(w * win["start"]/s.total, 0, w*s.width/s.total, h),
                       QColor(27, 103, 238, 17))
        data = s.replay.samples[:s.position, 0]
        ys = (data - np.mean(data)) / max(np.ptp(data), 1.e-12)
        path = QPainterPath()
        for i, value in enumerate(ys):
            point = QPointF(i*w/s.total, h*(.5 - .70*value))
            if i:
                path.lineTo(point)
            else:
                path.moveTo(point)
        p.setPen(QPen(QColor("#346dca"), 1.25))
        p.drawPath(path)
        if s.last_decision is not None:
            x = int(w*s.windows[-1]["end"]/s.total)
            p.setPen(QPen(QColor(TEAL), 2))
            p.drawLine(x, 0, x, h)

class Console(QMainWindow):
    def __init__(self, plan, output, headless=False, fast=False, plan_path=None):
        super().__init__()
        self.plan, self.output = plan, output
        self.headless, self.fast = headless, fast
        self.session = None
        self.sound_until = 0
        self.registry = Registry()
        self.setWindowTitle("实验平台  ·  SSVEP 离线闭环")
        self.resize(1160, 820)
        self.setStyleSheet(CSS)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(24, 18, 24, 12)
        layout.setSpacing(13)
        top = QHBoxLayout()
        top.addWidget(label("SSVEP 离线闭环", 25, INK, True))
        top.addSpacing(12)
        top.addWidget(label("脑机接口实验平台", 15, MUTED))
        top.addStretch()
        self.display_mode = "window"
        self.display_screen = QApplication.primaryScreen()
        self.enable_flicker = False
        self.participant = Participant()
        self.participant.pause_requested.connect(self.pause_display)
        self.participant.rated.connect(self.rate_fatigue)
        self.display_button = button("被试屏幕  ·  窗口", self.configure_display)
        top.addWidget(self.display_button)
        top.addSpacing(12)
        top.addWidget(label("●   文件回放    /    外设发送已关闭", 14, TEAL, True))
        layout.addLayout(top)

        controls, c = panel()
        self.library = self.output / "plans"
        self.chooser = QComboBox()
        self.chooser.setMinimumWidth(205)
        self.chooser.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.new = button("新建", lambda: self.edit(True))
        self.edit_button = button("编辑方案", self.edit)
        self.open_button = button("打开", self.open_plan)
        self.save_button = button("另存为", self.save_as)
        self.subject = QLineEdit()
        self.subject.setPlaceholderText("被试编号（可选）")
        self.subject.setMaximumWidth(190)
        names = QHBoxLayout()
        names.addWidget(label("实验方案", 14, INK, True))
        names.addWidget(self.chooser, 1)
        for control in (self.edit_button, self.new, self.open_button, self.save_button):
            names.addWidget(control)
        names.addSpacing(22)
        names.addWidget(self.subject)
        c.addLayout(names)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.files = QComboBox()
        self.trial = QSpinBox()
        self.algorithms = QComboBox()
        for (kind, key), spec in self.registry.entries.items():
            if kind == "algorithms":
                self.algorithms.addItem(spec["name"], key)
        self.algorithms.addItem("关闭", None)
        self.button = QPushButton("开始实验")
        self.button.setMinimumWidth(126)
        self.button.clicked.connect(self.toggle)
        self.quick = [label("样本", 14, MUTED), self.files, label("试次", 14, MUTED), self.trial]
        for i, control in enumerate(self.quick):
            row.addWidget(control, 3 if i == 1 else 0)
        self.progress = label("", 15, BLUE, True)
        row.addWidget(self.progress, 3)
        row.addWidget(label("解码", 14, MUTED))
        row.addWidget(self.algorithms, 1)
        self.pause_button = button("暂停", lambda: self.operate("resume" if self.session.paused else "pause"))
        self.redo_button = button("重做", lambda: self.operate("redo"))
        self.more = button("其他操作  ", lambda: None)
        menu = QMenu(self)
        self.invalid_action = menu.addAction("标记本次无效", lambda: self.operate("mark_invalid"))
        self.skip_action = menu.addAction("跳过当前试次", lambda: self.operate("skip"))
        self.more.setMenu(menu)
        for control in (self.pause_button, self.redo_button, self.more, self.button):
            row.addWidget(control)
        c.addLayout(row)
        layout.addWidget(controls)

        center = QHBoxLayout()
        center.setSpacing(14)
        left, body = panel()
        title = heading(body, "候选目标   /   Hz")
        self.checks = []
        for (kind, key), spec in sorted(self.registry.entries.items(), reverse=True):
            if kind == "feedback":
                check = QCheckBox(spec["name"])
                check.setProperty("module", key)
                self.checks.append(check)
                title.addWidget(check)
        self.targets = Targets()
        body.addWidget(self.targets, 1)
        self.note = label("目标下方显示本窗相关得分，确认后锁定选择。", 13, MUTED)
        body.addWidget(self.note)
        self.rating_bar = QWidget()
        scores = QHBoxLayout(self.rating_bar)
        scores.setContentsMargins(0, 0, 0, 0)
        scores.addWidget(label("疲劳评分   不疲劳", 13, MUTED))
        for value in range(1, 6):
            scores.addWidget(button(str(value), lambda checked=False, v=value: self.rate_fatigue(v)))
        scores.addWidget(label("非常疲劳", 13, MUTED))
        body.addWidget(self.rating_bar)
        center.addWidget(left, 3)
        right, metrics = panel()
        status = heading(metrics, "解码结果")
        self.state = label("等待回放", 14, TEAL, True)
        self.state.setMinimumWidth(90)
        self.state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        status.addWidget(self.state)
        self.answer = label("—", 33, TEAL, True)
        metrics.addWidget(self.answer)
        self.rules = label("", 14, MUTED)
        metrics.addWidget(self.rules)
        table = QGridLayout()
        table.setHorizontalSpacing(8)
        table.setVerticalSpacing(6)
        self.cells = []
        for i in range(5):
            values = ["窗", "区间 / s", "频率 / Hz", "得分"] if i == 0 else [""]*4
            items = []
            for j, value in enumerate(values):
                item = label(value, 13 if not i else 14, MUTED if not i else INK, bool(i))
                item.setAlignment(CENTER)
                table.addWidget(item, i, j)
                items.append(item)
            if i:
                self.cells.append(items)
        metrics.addLayout(table)
        metrics.addStretch()
        self.result_info = label("", 14, TEAL, True)
        metrics.addWidget(self.result_info)
        self.outcome = label("等待首个完整窗口", 14, BLUE)
        metrics.addWidget(self.outcome)
        center.addWidget(right, 2)
        layout.addLayout(center, 2)

        strip, signals = panel()
        header = heading(signals, "回放信号")
        self.meta = label(f"窗长 {plan['window_s']:g} s   ·   步长 {plan['step_s']:g} s", 13, MUTED)
        header.addWidget(self.meta)
        header.addSpacing(18)
        self.clock = label("0.00 s", 14, BLUE, True)
        header.addWidget(self.clock)
        self.wave = Waveform()
        signals.addWidget(self.wave, 1)
        layout.addWidget(strip, 1)
        bottom = QHBoxLayout()
        self.path = label("记录将在回放时自动保存", 13, MUTED)
        self.folder = QPushButton("打开记录目录")
        self.folder.setObjectName("folder")
        self.folder.setEnabled(False)
        self.folder.clicked.connect(self.open_folder)
        bottom.addWidget(self.path, 1)
        self.history = button("试次记录", lambda: show_history(self.session, self))
        self.history.setEnabled(False)
        bottom.addWidget(self.history)
        bottom.addWidget(self.folder)
        layout.addLayout(bottom)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.inputs = [self.files, self.trial, self.algorithms, *self.checks, self.chooser, self.display_button,
                       self.new, self.edit_button, self.open_button, self.save_button, self.subject]
        self.loading = True
        for control in (self.files, self.algorithms):
            control.currentIndexChanged.connect(self.changed)
        self.trial.valueChanged.connect(self.changed)
        for check in self.checks:
            check.toggled.connect(self.changed)
        self.chooser.activated.connect(self.switch_plan)
        for file in (*BUILTIN_PLANS, *sorted(self.library.glob("*.json"))):
            self.chooser.addItem(file.stem, str(file))
            try:
                self.chooser.setItemText(self.chooser.count()-1, read_plan(file)["name"])
            except (OSError, ValueError):
                pass
        self.load(plan, plan_path)
        if self.registry.errors:
            self.path.setText("  ".join(self.registry.errors))

    def current_plan(self):
        p = deepcopy(self.plan)
        if len(sources(p)) == 1:
            sources(p)[0].update(file=self.files.currentData(), trial=self.trial.value())
        p["algorithm"] = select_algorithm(p, self.algorithms.currentData())
        configs = {entry["id"]: entry for entry in p["feedback"]}
        enabled = [check.property("module") for check in self.checks if check.isChecked()]
        p["feedback"] = [configs.get(k, {"id": k, "config": {}}) for k in enabled]
        return p

    def load(self, plan, path=None, dirty=False):
        validate(plan, self.registry)
        files = sources(plan)
        first = files[0]
        source = Path(first["file"])
        self.loading = True
        self.plan = deepcopy(plan)
        self.files.clear()
        for file in sorted(set(source.parent.glob("target_*.mat")) | {source}):
            self.files.addItem(file.name, str(file))
        self.files.setCurrentIndex(self.files.findData(str(source)))
        self.trial.setRange(1, 9999 if source.suffix.lower() in {".h5", ".hdf5"} else 15)
        self.trial.setValue(first["trial"])
        alg = plan["algorithm"]
        self.algorithms.setCurrentIndex(self.algorithms.findData(alg["id"]) if alg else self.algorithms.count()-1)
        selected = {item["id"] for item in plan["feedback"]}
        for check in self.checks:
            check.setChecked(check.property("module") in selected)
        if path is None and plan == read_plan():
            path = DEFAULT_PLAN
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
        self.loading = False
        self.dirty = dirty
        self.invalidate()

    def changed(self):
        if not self.loading:
            self.dirty = True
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
            self.load(read_plan(path), path)
        except (ValueError, KeyError, OSError, TypeError) as exc:
            QMessageBox.warning(self, "无法打开方案", str(exc))

    def open_plan(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开实验方案", str(self.library), "实验方案 (*.json)")
        if path and self.discard_ok():
            self.open_path(Path(path))

    def edit(self, new=False):
        plan = read_plan() if new else self.current_plan()
        if new:
            plan["name"] = "新建 SSVEP 方案"
        dialog = PlanEditor(plan, self)
        if dialog.exec() and (not new or self.discard_ok()):
            self.load(dialog.plan, dirty=True)
        dialog.deleteLater()

    def save_to(self, path):
        if path.resolve() in BUILTIN_PLANS:
            raise ValueError("请另存为新文件，保留内置方案")
        plan = self.current_plan()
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

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.session.directory)))

    def controls(self, active):
        single = len(sources(self.plan)) == 1
        for control in self.quick:
            control.setVisible(single and not active)
        self.progress.setVisible(not single or active)
        for control in (self.pause_button, self.redo_button, self.more):
            control.setVisible(active)
        for control in self.inputs:
            control.setEnabled(not active)
        self.display_button.setEnabled(not active and bool(self.plan["paradigm"]))
        self.rating_bar.hide()
        self.note.show()
        if not active and not single:
            cfg = self.plan["paradigm"].get("config", {})
            self.progress.setText(f"{len(sources(self.plan))} 个试次    ·    提示 {cfg.get('cue_s', 0):g} s"
                                  f"    ·    休息 {cfg.get('rest_s', 0):g} s")

    def clear_result(self):
        self.answer.setText("—")
        self.result_info.clear()
        self.clock.setText("0.00 s")
        self.note.setText("目标下方显示本窗相关得分，确认后锁定选择。")
        self.outcome.setText("等待首个完整窗口")
        for row in self.cells:
            for cell in row:
                cell.clear()

    def invalidate(self):
        from core.eeg_sources import NAKANISHI_FREQUENCIES
        self.enable_flicker = False
        self.display_label()
        self.clear_result()
        self.controls(False)
        self.chooser.setItemText(self.plan_index, self.plan["name"] + ("  *" if self.dirty else ""))
        self.targets.reset(NAKANISHI_FREQUENCIES)
        self.wave.session = None
        self.wave.update()
        self.state.setText("等待回放")
        algorithm = select_algorithm(self.plan, self.algorithms.currentData())
        self.rules.setVisible(uses_confirmation(algorithm))
        if uses_confirmation(algorithm):
            config = algorithm.get("config", {})
            self.rules.setText(f"连续 {config.get('confirmations', 3)} 窗同频   ·   每窗得分 ≥ "
                               f"{config.get('threshold', .4):.3g}")
        self.meta.setText(f"窗长 {self.plan['window_s']:g} s   ·   步长 {self.plan['step_s']:g} s")
        self.path.setText("方案已修改，点击“另存为”保存" if self.dirty else "记录将在回放时自动保存")
        self.folder.setEnabled(False)
        self.history.setEnabled(False)
        self.button.setText("开始实验")

    def display_label(self):
        mode = {"window": "窗口", "fullscreen": "全屏", "off": "仅操作台"}[self.display_mode]
        enabled = self.enable_flicker or (self.session and not self.session.done and self.participant.flicker)
        self.display_button.setText(f"被试屏幕  ·  {mode}" + ("  /  闪烁" if enabled else ""))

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
        self.show_participant = bool(s.paradigm) and self.display_mode != "off"
        view.frames.clear()
        self.captured = set()
        view.flicker = bool(requested and self.show_participant and not self.headless)
        if self.show_participant:
            if self.display_screen not in QApplication.screens():
                raise ValueError("显示器已变更，请重新选择被试屏幕")
            view.frequencies = s.replay.info.frequencies
            if not view.frequencies:
                raise ValueError("信号缺少候选频率，请改用仅操作台回放")
            view.columns = getattr(s.paradigm, "columns", 4)
            view.contrast = getattr(s.paradigm, "contrast", .6)
            view.phase_step = getattr(s.paradigm, "phase_step_deg", 0)
            if view.flicker:
                check_refresh(view.frequencies, self.display_screen.refreshRate())
        self.display_label()

    def toggle(self):
        if self.session and not self.session.done:
            self.stop()
            return
        try:
            self.session = None
            self.show_participant = False
            requested = self.enable_flicker
            self.invalidate()
            s = self.session = Session(self.current_plan(), self.output, self.registry, self.subject.text().strip())
            self.setup_display(requested)
            self.controls(True)
            self.wave.session = s
            self.path.setText(f"记录   /   {s.directory.name}")
            self.button.setText("结束实验")
            self.meta.setText(f"通道 1 / {len(s.replay.info.channels)}   ·   {s.rate:g} Hz   ·   "
                              f"窗长 {s.width/s.rate:g} s   ·   步长 {s.step/s.rate:g} s   ·   浅蓝为最近一窗")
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
        self.targets.reset(s.replay.info.frequencies)
        self.pause_button.setText("暂停")
        self.redo_button.setEnabled(bool(s.paradigm))
        self.more.setEnabled(True)
        self.invalid_action.setEnabled(True)
        self.skip_action.setEnabled(bool(s.paradigm))
        if not s.algorithm:
            self.outcome.setText("仅回放原始信号")
        self.start_time = time.perf_counter()
        self.next_console_draw = self.start_time
        if self.show_participant:
            view.onset = self.start_time + (s.cue + s.replay.onset) / s.rate
            view.end = self.start_time + (s.cue + s.total) / s.rate
        self.update_phase()
        self.timer.start(2 if self.fast else 16)

    def update_phase(self):
        s = self.session
        target = s.replay.target_hz
        cue = s.phase == "cue"
        self.targets.cue = target if cue else None
        self.targets.update()
        info = f"试次 {s.index+1} / {len(s.trials)}    ·    第 {s.attempt} 次执行"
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
        elif s.phase == "cue" and s.replay.target_hz is not None:
            view.present("cue", s.replay.target_hz)
        elif s.phase == "running" and s.position < s.total and (view.flicker or s.position >= s.replay.onset):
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
                self.redo_button.setEnabled(False)
                self.more.setEnabled(False)
                self.state.setText("已暂停")
                self.targets.reset(s.replay.info.frequencies)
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
        self.targets.scores = event["details"].get("scores", [])
        self.targets.update()
        recent = s.windows[-len(self.cells):]
        for i, (row, prediction) in enumerate(zip(self.cells, recent), len(s.windows)-len(recent)+1):
            interval = f"{prediction['start']/s.rate:.2f} – {prediction['end']/s.rate:.2f}"
            score = prediction["score"]
            value = prediction["value"]
            text = f"{value:g}" if isinstance(value, (int, float)) else "—"
            for cell, col in zip(row, (str(i), interval, text, f"{score:.3f}" if score is not None else "—")):
                cell.setText(col)
        progress = f"已解码 {len(s.windows)} 窗"
        if "streak" in event["details"]:
            progress += f"   ·   连续命中 {event['details']['streak']} 窗"
        self.outcome.setText(progress)
        self.note.setText(f"本次执行内   [{event['start']}, {event['end']})   ·   推理耗时 {event['inference_ms']:.1f} ms")
        if event["decision"] is not None:
            self.answer.setText(f"{event['decision']} Hz")
            self.state.setText("已确认")
            self.outcome.setText(f"第 {len(s.windows)} 窗确认   ·   信号时间 {event['end']/s.rate:.3f} s")

    def apply_feedback(self, payload):
        if payload["kind"] == "highlight":
            self.targets.selected = payload["frequency"]
            self.targets.update()
        elif payload["kind"] == "sound":
            self.play_sound(payload)
        enabled = [box.text() for box in self.checks if box.isChecked()]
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
        if s and not s.done:
            self.stop_sound()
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
        if error:
            self.state.setText("回放失败")
            self.path.setText(str(error))
            if self.headless:
                print(repr(error))
                QApplication.exit(1)
            return
        self.folder.setEnabled(True)
        self.history.setEnabled(True)
        complete = s.summary["status"] == "complete"
        self.state.setText("回放完成" if complete else "已停止")
        if s.last_decision is None:
            self.answer.setText("未确认" if s.algorithm else "解码关闭")
        self.path.setText(f"有效试次 {s.summary['valid_trials']} / {len(s.trials)}    ·    "
                          f"{len(s.attempts)} 次执行    ·    {s.summary['samples']} 个采样点    ·    "
                          f"{s.summary['windows']} 次推理    ·    {s.summary['feedback']} 次反馈预览")
        self.centralWidget().layout().activate()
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
