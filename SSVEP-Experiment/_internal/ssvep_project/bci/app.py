"""Experiment console. Home lists plans; the plan page sets one up and test-runs a single trial;
the run page carries a whole experiment. Never imports the legacy sender or its QSettings."""
from copy import deepcopy
from functools import partial
import json
import re
import shutil
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QFileSystemWatcher, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLineEdit, QMainWindow,
    QMenu, QMessageBox, QPushButton, QSizePolicy, QSpinBox, QStackedWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import analysis as stats
from .analysis_plots import percent
from .analysis_view import AnalysisPage, person_tip
from .arm import OUTPUTS, ArmOutput, simulation_ready
from .components import NAMES
from .device_ui import MODES, DeviceSettings, StartDialog, describe_screen, find_screen
from .devices.recorder import RecorderCheck
from .tones import duration, tone_file
from .modules import ROOT, Registry
from .event_ui import MarkerEditor, RunMonitor, table
from .transfer_ui import ExportDialog, locate_files
from .markers import AUTOMATIC, marker_table
from .presentation import Participant, check_refresh
from .session import HISTORY_LIMIT, Session, preflight
from .module_editor import FieldEditor, groups, show_check
from .history import History
from .home import TEMPLATES, HomePage, Task, when
from .local import read_local, remember_plan, save_local
from .plan_editor import ComponentEditor, PlanEditor, source_name
from .stimuli import by_frequency, entries, target_text
from .stimulus_editor import StimulusEditor
from .plots import LiveDisplay, Scores, Waveform
from .run_view import RunView
from .devices.sources import source_kind
from .storage.history import STATUS, recordings
from .values import Values, compact
from .style import (BLUE, CENTER, CSS, INK, MUTED, RED, Check, WheelGuard, button, divider, elastic, icon, label,
                    link, panel, scroll)
from .plans import (BUILTIN_PLANS, DEFAULT_PLAN, SAMPLES, SCHEDULE, fit_signal, generated, plan_file, read_plan,
                    save_plan, schedule, select_algorithm, set_schedule, set_sources, sources, trial_items,
                    uses_confirmation, validate)

CAPTION = 106
GAP = "\u00a0"  # keeps a number and its unit on one line
LOW_SPACE = 5  # GB
PAGES = {"home": 0, "plan": 1, "run": 2, "analysis": 3}
ARM_MODULE = "arm_command"
PLAN_HINT = "“试跑”检查一个试次，“开始实验”运行全部试次。数据都会自动保存到实验记录"


def safe_name(text):
    return re.sub(r'[\\/:*?"<>|]', "_", text).strip() or "新任务"


def find_manual(root=ROOT):
    """Beside the program after installation, in docs/manual in a source checkout."""
    places = [folder / name for folder in root.parents[:4] for name in ("使用手册.pdf", "docs/manual/使用手册.pdf")]
    return next((path for path in places if path.is_file()), None)


def free_path(path):
    number = 2
    while path.exists():
        path = path.with_name(f"{path.stem.rsplit(' (', 1)[0]} ({number}){path.suffix}")
        number += 1
    return path


class Console(QMainWindow):
    """One window, four pages. Plans are JSON files; this window is one way to edit them."""
    def __init__(self, plan, output, headless=False, fast=False, plan_path=None, page="plan"):
        super().__init__()
        self.plan, self.output = plan, output
        self.headless, self.fast = headless, fast
        self.session = None
        self.mode = None  # "trial" or "experiment" for the latest session
        self.run_over = False
        self.page = None
        self.monitor = None
        self.sound_until = 0
        self.registry = Registry()
        self.local = read_local(output)
        self.arm = ArmOutput("off" if headless else self.local["arm"]["output"])
        self.sending_arm = False
        self.recorder_result = self.recorder_check = None
        self.from_template = self.page = ""
        self.analysis_from = "home"
        self.plan_path = self.disk_plan = None
        self.pending_reload = False
        self.dirty = False
        self.show_participant = False
        self.setWindowIcon(icon("wave", BLUE))
        self.setMinimumSize(960, 560)
        available = self.screen().availableGeometry()
        self.resize(1280 if headless else min(1280, available.width()-24),
                    800 if headless else min(800, available.height()-48))
        self.setStyleSheet(CSS)
        self.library = self.output / "plans"
        self.participant = Participant()
        self.participant.pause_requested.connect(self.pause_display)
        self.participant.rated.connect(self.rate_fatigue)
        self.wheel_guard = WheelGuard(self)
        self.window_events = []
        self.live_display = LiveDisplay(self)
        self.loading = True
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.bars = QStackedWidget()
        self.bars.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.pages = QStackedWidget()
        layout.addWidget(self.bars)
        layout.addWidget(self.pages, 1)
        layout.addWidget(self.build_status())

        self.bars.addWidget(self.build_home_bar())
        self.home = HomePage(self.registry, read_plan)
        self.home.open_requested.connect(self.open_from_home)
        self.home.start_requested.connect(self.start_from_home)
        self.home.analysis_requested.connect(lambda name: self.open_analysis(plan=name))
        self.home.template_requested.connect(self.new_from_template)
        self.home.browse_requested.connect(self.browse_plan)
        self.home.history_requested.connect(self.open_history)
        self.pages.addWidget(self.home)

        self.bars.addWidget(self.build_plan_bar())
        plan_page = QWidget()
        body = QHBoxLayout(plan_page)
        body.setContentsMargins(6, 6, 6, 6)
        body.setSpacing(6)
        body.addWidget(self.build_settings())
        body.addLayout(self.build_workspace(), 1)
        self.pages.addWidget(plan_page)

        self.bars.addWidget(self.build_run_bar())
        self.run_view = RunView(self.live_display)
        self.pages.addWidget(self.run_view)
        self.bars.addWidget(self.build_analysis_bar())
        self.analysis = AnalysisPage(self.registry)
        self.analysis.exportable.connect(self.csv_button.setEnabled)
        self.pages.addWidget(self.analysis)

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.watcher = QFileSystemWatcher(self)
        # Editors often replace the file; wait until the new one is in place.
        self.watcher.fileChanged.connect(lambda name: QTimer.singleShot(200, partial(self.reload_from_disk, name)))
        self.save_key = QShortcut(QKeySequence.StandardKey.Save, self)
        self.save_key.activated.connect(self.save_shortcut)
        self.load(plan, plan_path)
        self.show_page(page)
        if self.registry.errors:
            self.show_message("  ".join(self.registry.errors), error=True)

    # Layout

    def bar(self):
        bar = QWidget()
        bar.setObjectName("bar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(6, 6, 6, 6)
        row.setSpacing(6)
        return bar, row

    def menu_button(self, menu):
        more = QPushButton("更多")
        more.setObjectName("menu")
        more.setMenu(menu)
        return more

    def build_home_bar(self):
        bar, row = self.bar()
        row.addSpacing(6)
        row.addWidget(label("脑机实验平台", 15, INK, True))
        row.addStretch()
        analyse = button("数据分析", self.open_analysis, symbol="chart")
        analyse.setToolTip("正确率、频谱、波形，或用保存的信号重新解码")
        row.addWidget(analyse)
        settings = button("系统设置…", self.open_devices, symbol="settings")
        settings.setToolTip("被试屏幕、机械臂和 Recorder。只需设置一次")
        row.addWidget(settings)
        self.manual_button = button("使用手册", self.open_manual, symbol="book")
        self.manual_button.setVisible(find_manual() is not None)
        row.addWidget(self.manual_button)
        return bar

    def build_analysis_bar(self):
        bar, row = self.bar()
        self.analysis_back = button("首页", self.leave_analysis)
        row.addWidget(self.analysis_back)
        row.addSpacing(6)
        row.addWidget(divider(vertical=True))
        row.addSpacing(6)
        row.addWidget(label("数据分析", 14, INK, True))
        row.addStretch()
        self.csv_button = button("导出 CSV…", self.export_csv)
        self.csv_button.setToolTip("把当前页的数据保存为表格，可用 Excel 打开")
        self.csv_button.setEnabled(False)
        row.addWidget(self.csv_button)
        return bar

    def build_plan_bar(self):
        bar, row = self.bar()
        self.home_button = button("首页", self.go_home)
        self.home_button.setToolTip("回到首页：实验任务、系统状态和最近实验")
        row.addWidget(self.home_button)
        row.addSpacing(6)
        row.addWidget(divider(vertical=True))
        row.addSpacing(6)
        self.title = label("", 14, INK, True)
        row.addWidget(self.title)
        row.addSpacing(8)
        self.place = elastic(label("", 12, MUTED))
        row.addWidget(self.place, 1)
        self.button = button("试跑", self.toggle, symbol="play")
        self.button.setToolTip("运行试次列表中的一项，检查流程、刺激和解码。也会保存记录")
        self.button.setMinimumWidth(96)
        row.addWidget(self.button)
        self.start_button = button("开始实验…", self.start_dialog, True, "play")
        self.start_button.setToolTip("按试次安排运行全部试次")
        row.addWidget(self.start_button)
        menu = QMenu(self)
        self.save_action = menu.addAction("保存", self.save)
        self.save_as_action = menu.addAction("另存为…", self.save_as)
        self.edit_file_action = menu.addAction("用文本编辑器打开任务文件", self.edit_file)
        self.reveal_action = menu.addAction("打开任务所在文件夹", self.reveal)
        menu.addSeparator()
        self.check_action = menu.addAction("实验前检查", self.check_plan)
        self.export_action = menu.addAction("导出任务到其他电脑…", self.export_plan)
        menu.addSeparator()
        self.history_action = menu.addAction("实验记录", self.open_history)
        self.monitor_action = menu.addAction("运行监测", self.show_monitor)
        self.more = self.menu_button(menu)
        row.addWidget(self.more)
        return bar

    def build_run_bar(self):
        bar, row = self.bar()
        row.addSpacing(6)
        self.run_title = elastic(label("", 14, INK, True))
        row.addWidget(self.run_title, 1)
        self.pause_button = button("暂停", self.toggle_pause, symbol="pause")
        self.pause_button.setToolTip("刺激中暂停会作废当前试次，继续时从这个试次开头重做（Esc）")
        self.abort_button = button("中止", self.abort, symbol="stop")
        self.abort_button.setToolTip("结束本场实验。已记录的数据会保存")
        menu = QMenu(self)
        self.marker_menu = menu.addMenu("添加标记")
        menu.addAction("运行监测", self.show_monitor)
        self.run_more = self.menu_button(menu)
        self.back_button = button("返回任务", self.back_to_plan)
        self.records_button = button("实验记录", self.open_history)
        self.next_button = button("下一名被试…", self.start_dialog, True, "play")
        for control in (self.pause_button, self.abort_button, self.run_more,
                        self.back_button, self.records_button, self.next_button):
            row.addWidget(control)
        return bar

    def name_combo(self, combo, title):
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setAccessibleName(title)
        combo.currentTextChanged.connect(combo.setToolTip)
        combo.installEventFilter(self.wheel_guard)

    def begin(self, key, title):
        """A section that can be hidden as a whole. Returns its header row."""
        group = QWidget()
        column = QVBoxLayout(group)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self.form_layout.addWidget(group)
        self.groups[key] = group
        self.sheet = column
        head = QWidget()
        head.setObjectName("section")
        head.setFixedHeight(24)
        row = QHBoxLayout(head)
        row.setContentsMargins(9, 0, 5, 0)
        row.addWidget(label(title, 12, MUTED, True))
        row.addStretch()
        self.sheet.addWidget(head)
        return row

    def setting(self, name, control, layout=None, indent=12, about=""):
        """One name and value line. Hide the returned widget to hide the line."""
        line = QWidget()
        line.caption = label(name)
        row = QHBoxLayout(line)
        row.setContentsMargins(indent, 1, 8, 1)
        row.setSpacing(6)
        row.addStrut(24)
        width = CAPTION + 12 - indent
        caption = line.caption
        caption.setFixedWidth(width)
        caption.ensurePolished()
        short = caption.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, width)
        caption.setText(short)
        caption.setToolTip(about or (name if short != name else ""))
        row.addWidget(caption)
        row.addWidget(control, 1)
        (self.sheet if layout is None else layout).addWidget(line)
        return line

    def check_line(self, check, indent=12):
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(indent, 0, 8, 0)
        row.addWidget(check)
        self.sheet.addWidget(line)
        return line

    def inline(self, value, action):
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(elastic(value), 1)
        row.addWidget(action)
        return box

    def build_settings(self):
        box, _, head, body = panel("任务设置")
        box.setFixedWidth(296)
        head.addStretch()
        self.unsaved = label("已修改", 12, MUTED)
        self.save_button = link("保存", self.save)
        head.addWidget(self.unsaved)
        head.addWidget(self.save_button)
        self.form = QWidget()
        self.form.setObjectName("sheet")
        self.form_layout = QVBoxLayout(self.form)
        self.form_layout.setContentsMargins(0, 0, 0, 6)
        self.form_layout.setSpacing(2)
        self.fields, self.blocks, self.groups, self.lines = {}, {}, {}, {}

        self.begin("plan", "任务")
        self.name_edit = QLineEdit()
        self.name_edit.setAccessibleName("任务名称")
        self.name_edit.textEdited.connect(self.rename)
        self.name_edit.editingFinished.connect(lambda: self.name_edit.setText(self.plan["name"]))
        self.setting("名称", self.name_edit)

        head = self.begin("data", "数据")
        self.list_button = link("试次列表…", self.edit)
        self.list_button.setToolTip("编辑试次列表、信号文件和模拟信号")
        head.addWidget(self.list_button)
        self.files = QComboBox()
        self.name_combo(self.files, "信号文件")
        self.trial = QSpinBox()
        self.trial.setAccessibleName("试次")
        self.trial.lineEdit().setTextMargins(4, 0, 0, 0)
        self.file_line = self.setting("信号文件", self.files)
        self.trial_line = self.setting("试次", self.trial, about="使用信号文件中的第几个试次")
        self.sample = QComboBox()
        self.name_combo(self.sample, "试跑试次")
        self.sample.currentIndexChanged.connect(lambda: self.loading or self.describe_signal())
        self.sample_line = self.setting("试跑哪一项", self.sample, about="点击“试跑”时运行试次列表中的哪一项")

        self.begin("schedule", "试次安排")
        self.per_block = label("")
        self.setting("每组试次", self.per_block, about="每组按试次列表进行一遍")
        self.blocks_spin = QSpinBox()
        self.blocks_spin.setRange(1, 999)
        self.blocks_spin.setAccessibleName("组数")
        self.blocks_spin.lineEdit().setTextMargins(4, 0, 0, 0)
        self.blocks_spin.valueChanged.connect(lambda value: self.set_plan_schedule(blocks=value))
        self.setting("组数", self.blocks_spin)
        self.shuffle = Check("每组内随机顺序")
        self.shuffle.toggled.connect(lambda on: self.set_plan_schedule(shuffle=on))
        self.shuffle_line = self.check_line(self.shuffle)
        self.block_rest = FieldEditor("block_rest_s", dict(type="float", label="组间休息 / s", default=0,
                                                           min=0, max=3600),
                                      about="每组结束后的休息时长，0 表示不休息")
        self.block_rest.edited.connect(lambda value: self.set_plan_schedule(block_rest_s=value))
        self.block_rest.failed.connect(partial(self.show_message, error=True))
        self.block_rest_line = self.setting("组间休息 / s", self.block_rest, about=self.block_rest.hint)
        self.total = label("", 13, MUTED)
        self.setting("合计", self.total)

        self.begin("flow", "试次流程")
        self.paradigms = QComboBox()
        self.name_combo(self.paradigms, "范式")
        for (kind, key), spec in self.registry.entries.items():
            if kind == "paradigms":
                self.paradigms.addItem(spec["name"], key)
        self.paradigms.addItem("连续解码（无试次）", None)
        self.paradigms.activated.connect(self.choose_paradigm)
        self.setting("范式", self.paradigms)
        self.steps = label("")
        self.steps_line = self.setting("准备步骤", self.inline(self.steps, link("编辑…", self.edit_steps)),
                                       about="提示目标之前依次显示的文字、注视点或提示音")
        self.shown = label("")
        self.shown_line = self.setting("刺激目标", self.inline(self.shown, link("编辑…", self.edit_stimuli)),
                                       about="被试看到的每个目标或类别：名称、图标、频率、动画、提示音等")
        self.add_fields("paradigms")
        self.marker_info = label("")
        self.markers_line = self.setting("事件标记", self.inline(self.marker_info, link("编辑…", self.edit_markers)),
                                         about="写入记录的事件编码")
        self.flicker = Check("试跑时开启闪烁")
        self.flicker.setToolTip("只影响试跑。正式实验在开始前另行确认")
        self.flicker_line = self.check_line(self.flicker)

        self.begin("algorithm", "解码算法")
        self.algorithms = QComboBox()
        self.name_combo(self.algorithms, "解码算法")
        for (kind, key), spec in self.registry.entries.items():
            if kind == "algorithms":
                self.algorithms.addItem(spec["name"], key)
        self.algorithms.addItem("不解码，只回放", None)
        self.setting("算法", self.algorithms)
        self.timing = {}
        self.timing_lines = []
        for key, name, low, about in (("window_s", "窗长 / s", .1, "每次解码使用最近多少秒信号"),
                                      ("step_s", "步长 / s", .001, "每隔多少秒解码一次")):
            field = dict(type="float", label=name, default=self.plan[key], min=low, max=120)
            editor = FieldEditor(key, field, about=about)
            editor.edited.connect(partial(self.set_timing, key))
            editor.failed.connect(partial(self.show_message, error=True))
            self.timing[key] = editor
            self.timing_lines.append(self.setting(name, editor, about=editor.hint))
        self.add_fields("algorithms")

        self.begin("feedback", "反馈")
        self.checks = []
        for (kind, key), spec in sorted(self.registry.entries.items(), reverse=True):
            if kind == "feedback":
                check = Check(spec["name"])
                check.setProperty("module", key)
                self.checks.append(check)
                self.check_line(check)
                self.add_fields(kind, key)
        self.sheet = self.form_layout
        self.form_layout.addStretch()
        body.addWidget(scroll(self.form, "sheet"), 1)

        for control in self.form.findChildren(QComboBox) + self.form.findChildren(QAbstractSpinBox):
            control.installEventFilter(self.wheel_guard)
        self.files.activated.connect(self.choose_file)
        for control in (self.files, self.algorithms):
            control.currentIndexChanged.connect(self.changed)
        self.trial.valueChanged.connect(self.changed)
        for check in self.checks:
            check.toggled.connect(self.changed)
        return box

    def add_fields(self, kind, only=None):
        """Build the declared fields once. Choosing a module shows its own block."""
        indent = 34 if kind == "feedback" else 12  # under the text of its check box
        for (group, key), spec in self.registry.entries.items():
            if group != kind or only not in (None, key) or not spec.get("parameters"):
                continue
            block = QWidget()
            column = QVBoxLayout(block)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(2)
            for name, field in spec["parameters"].items():
                editor = FieldEditor(name, field, ROOT / kind / key)
                editor.edited.connect(partial(self.set_parameter, kind, key, name))
                editor.failed.connect(partial(self.show_message, error=True))
                self.fields[kind, key, name] = editor
                if field["type"] == "bool":
                    editor.layout().setContentsMargins(indent, 0, 8, 0)
                    column.addWidget(editor)
                    self.lines[kind, key, name] = editor
                else:
                    self.lines[kind, key, name] = self.setting(editor.name, editor, column, indent, editor.hint)
            self.blocks[kind, key] = block
            self.sheet.addWidget(block)

    def build_workspace(self):
        column = QVBoxLayout()
        column.setSpacing(6)
        box, _, head, body = panel("信号")
        head.setSpacing(12)
        self.signal_info = elastic(label("", 12, MUTED))
        head.addWidget(self.signal_info, 1)
        self.state = label("", bold=True)
        head.addWidget(self.state)
        self.clock = label("", 12, MUTED)
        head.addWidget(self.clock)
        self.wave = Waveform(self.live_display)
        head.insertWidget(2, self.live_display.button())
        body.addWidget(self.wave, 1)
        column.addWidget(box, 5)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.build_windows(), 10)
        row.addWidget(self.build_scores(), 12)
        row.addWidget(self.build_decision(), 8)
        column.addLayout(row, 3)
        return column

    def build_windows(self):
        box, _, head, body = panel("每窗结果")
        box.setMinimumSize(258, 206)
        head.addStretch()
        self.window_hint = label("点击一行可查看该窗", 12, MUTED)
        head.addWidget(self.window_hint)
        self.results = table(["窗", "时间 / s", "频率 / Hz", "得分"])
        self.results.setObjectName("plain")
        self.results.setEditTriggers(self.results.EditTrigger.NoEditTriggers)
        self.results.verticalHeader().setDefaultSectionSize(25)
        self.results.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.results.setColumnWidth(0, 38)
        self.results.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.results.setColumnWidth(1, 98)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.prediction_header = self.results.horizontalHeaderItem(2)
        self.results.currentCellChanged.connect(lambda row, *_: self.show_window(row))
        body.addWidget(self.results)
        return box

    def build_scores(self):
        box, self.output_title, head, body = panel("候选频率得分")
        head.addStretch()
        self.window_number = label("", 12, MUTED)
        head.addWidget(self.window_number)
        self.targets = Scores()
        self.values = Values()
        body.addWidget(self.targets, 1)
        body.addWidget(self.values, 1)
        return box

    def build_decision(self):
        box, self.decision_title, _, body = panel("判定结果")
        content = QVBoxLayout()
        content.setContentsMargins(12, 8, 12, 8)
        content.setSpacing(3)
        body.addLayout(content)
        readout = QHBoxLayout()
        readout.setSpacing(5)
        self.answer = label("—", 26, INK, True)
        self.unit = label("Hz", 15, MUTED)
        readout.addWidget(self.answer, 0, Qt.AlignmentFlag.AlignBaseline)
        readout.addWidget(self.unit, 0, Qt.AlignmentFlag.AlignBaseline)
        readout.addStretch()
        content.addLayout(readout)
        self.outcome = label("", 12, MUTED)
        self.outcome.setWordWrap(True)
        content.addWidget(self.outcome)
        content.addSpacing(5)
        self.target, self.rules, self.result_info = label("", 12), label("", 12), label("", 12)
        self.facts = {}
        for key, name, value in (("target", "提示目标", self.target), ("rules", "确认条件", self.rules),
                                 ("feedback", "反馈", self.result_info)):
            value.setWordWrap(True)
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            caption = label(name, 12, MUTED)
            caption.setFixedWidth(56)
            row.addWidget(caption, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(value, 1)
            content.addWidget(line)
            self.facts[key] = line
        content.addStretch()
        self.rating_bar = QWidget()
        rating = QVBoxLayout(self.rating_bar)
        rating.setContentsMargins(0, 0, 0, 0)
        rating.setSpacing(3)
        rating.addWidget(label("疲劳程度（1 不疲劳，5 非常疲劳）", 12, MUTED))
        scores = QHBoxLayout()
        scores.setSpacing(4)
        for value in range(1, 6):
            choice = button(str(value), lambda checked=False, v=value: self.rate_fatigue(v))
            choice.setStyleSheet("padding:3px 0;")
            scores.addWidget(choice)
        rating.addLayout(scores)
        content.addWidget(self.rating_bar)
        return box

    def build_status(self):
        bar = QWidget()
        bar.setObjectName("status")
        bar.setFixedHeight(25)
        row = QHBoxLayout(bar)
        row.setContentsMargins(10, 0, 10, 0)
        self.path = elastic(label("", 12, MUTED))
        row.addWidget(self.path, 1)
        self.destination = label("", 12, MUTED)
        row.addWidget(self.destination)
        return bar

    def show_message(self, text, tip="", error=False):
        self.path.setText(text)
        self.path.setToolTip(tip)
        self.path.setStyleSheet(f"font-size:12px;color:{RED if error else MUTED};")

    # Pages

    @property
    def running(self):
        return self.session is not None and not self.session.done

    @property
    def builtin(self):
        return self.plan_path in BUILTIN_PLANS

    def show_page(self, name):
        came_from, self.page = self.page, name
        self.bars.setCurrentIndex(PAGES[name])
        self.pages.setCurrentIndex(PAGES[name])
        if name == "home":
            self.refresh_home(came_from in ("plan", "run"))
            (self.home.plans if self.home.tasks else self.home.create).setFocus()
            self.show_message("双击任务可修改设置。当前信号来自文件回放或模拟，实时采集尚未接入")
        elif name == "analysis":
            self.show_message("只读取实验记录，不会修改。数据来自 " + str(self.analysis.root), str(self.analysis.root))
        elif name == "plan" and not self.running and self.session is None:
            self.show_message(PLAN_HINT)
        self.update_title()

    def update_title(self):
        if self.page == "home":
            self.setWindowTitle("脑机实验平台")
        elif self.page == "analysis":
            self.setWindowTitle("数据分析 - 脑机实验平台")
        else:
            self.setWindowTitle(f"{self.plan['name']}{' *' if self.dirty else ''} - 脑机实验平台")

    def go_home(self):
        if not self.running and self.leave_ok():
            self.analysis.cancel()
            self.show_page("home")

    def leave_analysis(self):
        """Back to where it was opened, so that a task being edited is still there."""
        if self.analysis_from == "home":
            self.go_home()
        else:
            self.analysis.cancel()
            self.show_page(self.analysis_from)

    def leave_ok(self, closing=False):
        """Save unsaved work or give it up, before the home page, which shows saved tasks only, or before closing."""
        if not self.dirty:
            return True
        box = QMessageBox(QMessageBox.Icon.Question, "未保存的任务", f"“{self.plan['name']}”有未保存的修改。", parent=self)
        save = box.addButton("保存", QMessageBox.ButtonRole.AcceptRole)
        leave = box.addButton("不保存", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is save:
            if self.page == "analysis":
                self.analysis.cancel()
                self.show_page("plan")  # saving may ask for a name there
            self.save()
            return not self.dirty
        if box.clickedButton() is not leave:
            return False
        if closing:
            return True
        try:
            if self.plan_path and self.disk_plan is not None:
                self.load(self.disk_plan, self.plan_path)
            else:
                self.load(read_plan(), DEFAULT_PLAN)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.show_message(str(exc), error=True)
        return True

    def back_to_plan(self):
        self.run_over = False
        self.controls(False)
        self.show_page("plan")

    def refresh_home(self, choose_open=False):
        """choose_open: select the task that was just open, else the selection stays."""
        records, tasks, seen = recordings(self.output), [], set()
        runs = {}
        for record in records:
            if not stats.is_test(record):
                runs.setdefault(record.name, []).append(record)
        library = [*sorted(self.library.glob("*.json")), *sorted(self.library.glob("*/experiment.json"))]
        for path in [*library, *map(Path, self.local["recent_plans"])]:
            key = path.resolve()
            if key not in seen and path.is_file():
                seen.add(key)
                try:
                    tasks.append(self.describe_task(str(key), read_plan(path, allow_missing=True), runs))
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    tasks.append(Task(str(key), path.stem, problem=f"无法读取：{exc}"))
        # The task in use comes first: latest experiment, then the ones never run in file order.
        latest = {name: max(r.date for r in found) for name, found in runs.items()}
        tasks.sort(key=lambda task: latest.get(task.name, ""), reverse=True)
        self.home.set_tasks(tasks, str(self.plan_path) if choose_open and self.plan_path else None)
        self.refresh_status()
        self.home.set_records(records[:30])

    def describe_task(self, path, plan, runs):
        timing, count = schedule(plan), len(trial_items(plan, self.registry))
        algorithm = (plan["algorithm"] or {}).get("id")
        spec = self.registry.entries.get(("algorithms", algorithm), {})
        trials = f"{count} 个" + (f" × {timing['blocks']} 组" if timing["blocks"] > 1 else "")
        order = "，随机顺序" if timing["shuffle"] and count > 1 else ""
        facts = [("试次", trials + order), ("解码算法", self.module_name("algorithms", algorithm, "不解码"))]
        if self.uses_arm(plan):
            facts.append(("结果发往", OUTPUTS[self.local["arm"]["output"]]))
        found = runs.get(plan["name"], [])
        complete = [record for record in found if record.status == "complete"]
        items = []
        for record in complete:
            try:
                items += stats.trials(record, self.registry, ends={})  # the times are not shown here
            except (OSError, ValueError, KeyError, TypeError):
                pass  # a damaged record is still listed under the latest experiments
        summary = stats.summarize(items)
        bars = [(name, one.accuracy, person_tip(name, one)) for name, one in
                ((name, stats.summarize(group)) for name, group in stats.by_subject(items).items())
                if one.accuracy is not None]
        decodes = bool(algorithm) and spec.get("output") != "channels"
        return Task(path, plan["name"], self.module_name("paradigms", (plan["paradigm"] or {}).get("id"), "连续解码"),
                    trials, f"{len({record.subject for record in complete})} 人",
                    percent(summary.accuracy) if summary.accuracy is not None or decodes else "不解码",
                    when(max(record.date for record in found)) if found else "还没做过", len(found),
                    plan=plan, facts=facts, bars=bars, mean=summary.accuracy,
                    empty="完成正式实验后，这里显示各被试的正确率" if decodes else "这个任务不判定目标，没有正确率")

    def module_name(self, kind, key, empty):
        if not key:
            return empty
        return self.registry.entries.get((kind, key), {}).get("name", key)

    def refresh_status(self):
        """What this computer would use for an experiment now."""
        show, display = self.home.set_status, self.local["display"]
        screens = QApplication.screens()
        screen = find_screen(display["screen"])
        if display["mode"] == "off":
            show("screen", "none", "不显示", "在系统设置中选择")
        else:
            number = f"显示器 {screens.index(screen) + 1} · " if len(screens) > 1 else ""
            size = screen.size()
            show("screen", "ok", number + MODES[display["mode"]],
                 f"{size.width()} × {size.height()} · {screen.refreshRate():.0f} Hz", screen.name())
        arm = self.local["arm"]["output"]
        if arm == "off":
            show("arm", "none", "不发送", "在系统设置中选择")
        elif arm == "simulation" and not simulation_ready():
            show("arm", "warn", "仿真机械臂不可用", "没有安装 mujoco，不会发送")
        else:
            show("arm", "ok", OUTPUTS[arm].split("（")[0], "可以使用")
        recorder, check = self.local["recorder"], self.recorder_result
        address = f"{recorder['host']}:{recorder['port']}"
        if self.recorder_check:
            show("recorder", "none", "正在检查…", address)
        elif check is None:
            show("recorder", "none", "还没有检查", address, "检查 Recorder 是否在转发数据", "现在检查", self.check_recorder)
        else:
            show("recorder", "ok" if check["ok"] else "warn", "正在发送数据" if check["ok"] else "没有收到数据",
                 address, check["message"], "重新检查", self.check_recorder)
        try:
            free = shutil.disk_usage(self.output if self.output.exists() else self.output.anchor).free / 1e9
        except OSError as exc:
            show("data", "warn", "无法读取数据文件夹", str(self.output), str(exc))
        else:
            space = f"{free:.0f} GB" if free >= 10 else f"{free:.1f} GB"
            show("data", "ok" if free >= LOW_SPACE else "warn", ("可用空间 " if free >= LOW_SPACE else "空间不足，剩余 ") + space,
                 str(self.output), str(self.output), "打开", self.open_output)

    def check_recorder(self):
        """Listen for a few seconds. Nothing is sent to Recorder."""
        if self.recorder_check:
            return
        used = dict(self.local["recorder"])
        self.recorder_check = RecorderCheck(used["host"], used["port"], used["channels"], used["rate"], parent=self)

        def finished(result):
            self.recorder_check.deleteLater()
            self.recorder_check = None
            if used == self.local["recorder"]:  # not after the address was changed
                self.recorder_result = result
            self.refresh_status()

        self.recorder_check.finished.connect(finished)
        self.recorder_check.start()
        self.refresh_status()

    def open_output(self):
        self.output.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output)))

    def open_manual(self):
        path = find_manual()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_devices(self):
        dialog = DeviceSettings(self.local, self)
        if dialog.exec():
            settings = dialog.values()
            try:
                save_local(self.output, settings)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "无法保存系统设置", str(exc))
                dialog.deleteLater()
                return
            if settings["arm"]["output"] != self.arm.target and not self.headless:
                self.arm.close()
                self.arm = ArmOutput(settings["arm"]["output"])
            if settings["recorder"] != self.local["recorder"]:
                self.recorder_result = None
            self.local = settings
            self.recorder_result = dialog.last_check or self.recorder_result
            self.show_message("系统设置已保存在本机")
            self.refresh_destination(self.current_plan())
            self.refresh_settings(self.current_plan())
            if self.page == "home":
                self.refresh_home()
        dialog.deleteLater()

    def remember(self, path):
        """Remember plans outside the library so Home can list them."""
        if path in BUILTIN_PLANS or path.parent == self.library or path.parent.parent == self.library:
            return
        remember_plan(self.local, path)
        try:
            save_local(self.output, self.local)
        except (OSError, ValueError):
            pass

    def take_from_home(self, key):
        path = Path(key)
        if self.plan_path and path == self.plan_path:
            return True
        return self.discard_ok() and self.open_path(path)

    def open_from_home(self, key):
        if self.take_from_home(key):
            self.show_page("plan")

    def start_from_home(self, key):
        """Confirm and run a task without passing through its settings. A failed start shows them."""
        if self.take_from_home(key) and self.start_dialog() and self.page == "home":
            reason = self.path.text()
            self.show_page("plan")
            self.show_message(reason, reason, error=True)

    def browse_plan(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开实验任务", str(self.library), "实验任务 (*.json)")
        if path:
            self.open_from_home(str(Path(path).resolve()))

    def new_from_template(self, index):
        """Open a copy without a file. The first save puts it into the library under its name."""
        _, _, path, name = TEMPLATES[index]
        if not self.discard_ok():
            return
        try:
            plan = read_plan(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法打开模板", str(exc))
            return
        plan["name"] = name
        self.load(plan, dirty=True)
        self.from_template = name
        self.run_over = False
        self.controls(False)
        self.show_page("plan")
        self.name_edit.setFocus()
        self.name_edit.selectAll()
        self.show_message("先起名字，再修改设置。点“试跑”检查一个试次，没有问题再保存")

    def load_draft(self, draft):
        """A replay from the records becomes an unsaved plan."""
        self.load(draft, dirty=True)
        self.run_over = False
        self.controls(False)
        self.show_page("plan")

    # Plan and settings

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
        # Screen order is only for display. Append new selections after the plan's outputs.
        configured = {entry["id"] for entry in p["feedback"]}
        p["feedback"] = [entry for entry in p["feedback"] if entry["id"] in enabled]
        p["feedback"].extend({"id": k, "config": {}} for k in enabled if k not in configured)
        for kind, spec, entry in groups(p, self.registry):
            key = kind, spec["id"]
            if key in self.module_edits:
                entry["config"] = deepcopy(self.module_edits[key])
        return p

    def trial_plan(self):
        """The one trial that 试跑 runs: the chosen list item, once, without blocks."""
        p = self.current_plan()
        items = trial_items(p, self.registry)
        set_sources(p, [items[max(0, self.sample.currentIndex())] if len(items) > 1 else items[0]])
        p.pop("schedule", None)
        return p

    def remember_parameters(self, plan):
        for kind, spec, entry in groups(plan, self.registry):
            key = kind, spec["id"]
            if "config" in entry:
                self.module_edits[key] = entry["config"]
            else:
                self.module_edits.pop(key, None)

    def set_parameter(self, kind, name, key, value):
        self.module_edits.setdefault((kind, name), {})[key] = value
        self.changed()

    def set_timing(self, key, value):
        self.plan[key] = value
        self.changed()

    def set_plan_schedule(self, **values):
        if self.loading:
            return
        set_schedule(self.plan, **values)
        self.touched()

    def rename(self, text):
        if text.strip():
            self.plan["name"] = text.strip()
            self.touched()

    def touched(self):
        """A change that leaves the last trial run valid, such as the name or the blocks."""
        self.dirty = True
        self.refresh_settings(self.current_plan())
        self.refresh_header()

    def editors(self):
        return (*self.timing.values(), self.block_rest, *self.fields.values())

    def ready(self):
        """Read what is on screen, also text whose field still has the focus. Stop at an invalid entry."""
        shown = [editor for editor in self.editors() if editor.isVisibleTo(self.form)]
        for editor in shown:
            editor.commit()
        for editor in shown:
            if editor.error:
                QMessageBox.warning(self, "请检查设置", editor.error)
                editor.control.setFocus()
                return False
        return True

    def load(self, plan, path=None, dirty=False, *, keep_drafts=False):
        """Show a plan. Edits on this page pass keep_drafts and stay with the same file."""
        validate(plan, self.registry)
        files = sources(plan)
        first = files[0]
        if not keep_drafts and path is None and first.get("file") and Path(first["file"]).parent == SAMPLES:
            path = DEFAULT_PLAN if plan == read_plan() else None
        same = keep_drafts or (path is not None and Path(path).resolve() == self.plan_path)
        self.loading = True
        self.plan = deepcopy(plan)
        if not keep_drafts:
            self.module_edits = {}
            self.paradigm_drafts = {}
            self.from_template = ""
            self.plan_path = Path(path).resolve() if path else None
            self.disk_plan = deepcopy(plan) if path else None
        if not same:
            self.flicker.setChecked(False)
        self.remember_parameters(self.plan)
        for editor in self.editors():
            editor.mark("")
        self.files.clear()
        maximum = max(9999, first["trial"])
        if source_kind(first) == "simulated":
            self.files.addItem(f"模拟信号 · {first['channels']} 通道" if generated(plan) else source_name(first), first)
            if self.shows_frequencies(plan):
                for file in sorted(SAMPLES.glob("target_*.mat")):
                    self.files.addItem(file.stem, str(file))
        else:
            source = Path(first["file"])
            for file in sorted(set(source.parent.glob("target_*.mat")) | {source}):
                self.files.addItem(file.stem, str(file))
            self.files.setCurrentIndex(self.files.findData(str(source)))
            if source.parent == SAMPLES:
                maximum = 15
        self.file_index = self.files.currentIndex()
        self.files.addItem("选择其他文件…", None)
        self.trial.setRange(1, maximum)
        self.trial.setValue(first["trial"])
        if not same:
            self.sample.clear()
        self.restore_algorithm()
        selected = {item["id"] for item in plan["feedback"]}
        for check in self.checks:
            check.setChecked(check.property("module") in selected)
        self.name_edit.setText(self.plan["name"])
        self.loading = False
        self.dirty = dirty
        self.watch()
        self.invalidate()

    def watch(self):
        if self.watcher.files():
            self.watcher.removePaths(self.watcher.files())
        if self.plan_path and self.plan_path.is_file() and not self.builtin:
            self.watcher.addPath(str(self.plan_path))

    def reload_from_disk(self, name):
        """Someone changed the plan file in an editor or by script. Never during a run."""
        if self.plan_path is None or Path(name).resolve() != self.plan_path:
            return
        if self.plan_path.is_file() and str(self.plan_path) not in self.watcher.files():
            self.watcher.addPath(str(self.plan_path))  # replaced files leave the watch list
        if self.running:
            self.pending_reload = True
            return
        try:
            plan = read_plan(self.plan_path, allow_missing=True)
        except (OSError, ValueError) as exc:
            self.show_message(f"任务文件已在外部修改，但暂时无法读取：{exc}", error=True)
            return
        if plan == self.disk_plan:
            return
        self.disk_plan = deepcopy(plan)
        if self.dirty and QMessageBox.question(
                self, "任务文件已修改", "任务文件已在其他程序中修改。载入新版本会放弃界面上未保存的修改，要载入吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.load(plan, self.plan_path)
        except (ValueError, KeyError, TypeError) as exc:
            self.show_message(f"任务文件的修改有误，未载入：{exc}", error=True)
            return
        self.show_message(f"已载入外部修改：{self.plan_path.name}", str(self.plan_path))

    def shows_frequencies(self, plan):
        """Built-in SSVEP files suit continuous decoding and frequency targets, not other paradigms."""
        paradigm = plan["paradigm"]
        return not paradigm or self.registry.requires_frequencies("paradigms", paradigm["id"])

    def item_name(self, plan, item):
        if generated(plan) or "stimulus" in item:
            return item["stimulus"]
        return f"{source_name(item)} · 试次 {item['trial']}"

    def refresh_samples(self, plan):
        """The trials 试跑 can choose from. Repeats of a generated list look the same, so each appears once."""
        items = trial_items(plan, self.registry)
        if generated(plan):
            items = items[:len(entries(plan))]
        names = [f"{number}.  {self.item_name(plan, item)}" for number, item in enumerate(items, 1)]
        if names == [self.sample.itemText(i) for i in range(self.sample.count())]:
            return
        chosen = self.sample.currentIndex()
        self.sample.blockSignals(True)
        self.sample.clear()
        self.sample.addItems(names)
        self.sample.setCurrentIndex(chosen if 0 <= chosen < len(names) else 0)
        self.sample.blockSignals(False)

    def restore_algorithm(self):
        alg = self.plan["algorithm"]
        index = self.algorithms.findData(alg["id"]) if alg else self.algorithms.count() - 1
        self.algorithms.setCurrentIndex(index)

    def choose_file(self):
        """The last entry of the file list opens a dialog. Cancelling keeps the previous file."""
        if self.files.currentData() is not None:
            return
        self.files.blockSignals(True)
        self.files.setCurrentIndex(self.file_index)
        self.files.blockSignals(False)
        start = SAMPLES if self.simulated else Path(self.files.currentData()).parent
        path, _ = QFileDialog.getOpenFileName(self, "选择信号文件", str(start), "信号文件 (*.mat *.h5 *.hdf5)")
        if not path or not self.ready():
            return
        plan = self.current_plan()
        set_sources(plan, [dict(file=str(Path(path).resolve()), trial=1)])
        try:
            self.load(plan, dirty=True, keep_drafts=True)
        except ValueError as exc:
            QMessageBox.warning(self, "无法使用此文件", str(exc))

    def choose_paradigm(self):
        key = self.paradigms.currentData()
        current = (self.plan["paradigm"] or {}).get("id")
        if key == current:
            return
        if key is None and (len(sources(self.plan)) > 1 or schedule(self.plan) != SCHEDULE):
            self.paradigms.setCurrentIndex(self.paradigms.findData(current))
            QMessageBox.information(self, "暂不能切换", "连续解码只运行一个试次。请先把试次列表减到一项，"
                                                       "组数设为 1，并取消随机顺序。")
            return
        plan = self.current_plan()
        if current:
            self.paradigm_drafts[current] = deepcopy(plan)
        draft = deepcopy(self.paradigm_drafts.get(key))
        entry = draft["paradigm"] if draft else {"id": key, "config": {}} if key else None
        declared = self.registry.entries.get(("paradigms", key), {}).get("stimuli")
        if declared:
            plan["paradigm"] = entry
            if draft and self.simulated and source_kind(sources(draft)[0]) == "file":
                # Coming back to a paradigm whose recordings the other one could not use.
                set_sources(plan, sources(draft))
                plan["algorithm"], plan["feedback"] = draft["algorithm"], draft["feedback"]
            files = source_kind(sources(plan)[0]) == "file"
            if not entries(plan) and not (files and self.registry.requires_frequencies("paradigms", key)):
                entry.setdefault("config", {})["stimuli"] = deepcopy(declared["default"])
            note = fit_signal(plan, self.registry)
            if note or sources(plan) != sources(self.current_plan()):
                self.load(plan, dirty=True, keep_drafts=True)
                self.show_message(note or PLAN_HINT)
                return
        self.plan["paradigm"] = entry
        if entry and self.registry.entries["paradigms", key].get("parameters"):
            self.module_edits.setdefault(("paradigms", key), deepcopy(entry.get("config", {})))
        self.changed()

    def changed(self):
        if self.loading or self.files.currentData() is None:
            return
        self.dirty = True
        self.file_index = self.files.currentIndex()
        if self.simulated and self.registry.requires_frequencies("algorithms", self.algorithms.currentData()):
            # Returning from a file to simulation. The new selection triggers changed() again.
            self.restore_algorithm()
            return
        self.invalidate()

    def discard_ok(self):
        return not self.dirty or QMessageBox.question(
            self, "未保存的任务", "切换任务将放弃当前更改，继续吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def open_path(self, path):
        try:
            path = plan_file(path)
            plan = read_plan(path, allow_missing=True)
            changed = locate_files(plan, self.registry, self)
            if changed is None:
                return False
            self.load(plan, path, dirty=changed)
            self.remember(path)
            if changed:
                self.show_message("已重新指定文件，确认无误后请保存任务")
            return True
        except (ValueError, KeyError, OSError, TypeError) as exc:
            QMessageBox.warning(self, "无法打开任务", str(exc))
            return False

    def edit(self):
        if not self.ready():
            return
        plan = self.current_plan()
        dialog = PlanEditor(plan, self)
        if dialog.exec() and dialog.plan != plan:
            self.load(dialog.plan, dirty=True, keep_drafts=True)
        dialog.deleteLater()

    def edit_steps(self):
        if not self.ready() or not self.plan["paradigm"]:
            return
        key = "paradigms", self.plan["paradigm"]["id"]
        config = deepcopy(self.current_plan()["paradigm"].get("config", {}))
        dialog = ComponentEditor(config, self)
        if dialog.exec() and dialog.config != config:
            self.plan["paradigm"]["config"] = deepcopy(dialog.config)
            if self.registry.entries[key].get("parameters"):
                self.module_edits[key] = deepcopy(dialog.config)
            self.changed()
        dialog.deleteLater()

    def edit_stimuli(self):
        if not self.ready():
            return
        plan = self.current_plan()
        refresh = find_screen(self.local["display"]["screen"]).refreshRate()
        try:
            dialog = StimulusEditor(plan, self.registry, refresh, self)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "无法编辑", str(exc))
            return
        if dialog.exec() and dialog.plan != plan:
            self.load(dialog.plan, dirty=True, keep_drafts=True)
            if dialog.note:
                self.show_message(dialog.note)
        dialog.deleteLater()

    def edit_markers(self):
        markers = marker_table(self.plan, self.registry)
        dialog = MarkerEditor(markers, self)
        if dialog.exec() and dialog.markers != markers:
            self.plan["markers"] = dialog.markers
            self.changed()
        dialog.deleteLater()

    def check_plan(self):
        if not self.ready():
            return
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

    def save_to(self, path, name=None):
        if path.resolve() in BUILTIN_PLANS:
            raise ValueError("请另存为新文件，保留内置任务")
        plan = self.current_plan()
        plan["name"] = name or plan["name"]
        validate(plan, self.registry)
        save_plan(plan, path)
        self.load(read_plan(path), path)
        self.remember(self.plan_path)
        self.show_message(f"任务已保存：{path.name}", str(path))

    def save(self):
        """Update the plan's own file. A built-in or new plan asks for a file name first."""
        if not self.ready():
            return
        if self.plan_path and not self.builtin:
            try:
                self.save_to(self.plan_path)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "保存失败", str(exc))
            return
        if not self.from_template:
            self.save_as()
            return
        name = self.current_plan()["name"].strip()
        if not name or name == self.from_template:
            self.name_edit.setFocus()
            self.name_edit.selectAll()
            self.show_message("请先给任务起个名字，再保存", error=True)
            return
        try:
            self.library.mkdir(parents=True, exist_ok=True)
            self.save_to(free_path(self.library / f"{safe_name(name)}.json"))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))

    def save_as(self):
        if not self.ready():
            return
        try:
            self.library.mkdir(parents=True, exist_ok=True)
            start = free_path(self.library / f"{safe_name(self.plan['name'])}.json")
            path, _ = QFileDialog.getSaveFileName(self, "保存实验任务", str(start), "实验任务 (*.json)")
            if path:
                path = Path(path).resolve()
                # A new file name is the new plan name unless the name was already changed here.
                self.save_to(path, path.stem if self.builtin or self.plan_path is None else None)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))

    def save_shortcut(self):
        if self.page == "plan" and not self.running:
            self.save()

    def edit_file(self):
        if self.plan_path and not self.builtin:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.plan_path)))
            self.show_message("任务文件保存后，这里会自动载入修改", str(self.plan_path))

    def reveal(self):
        if self.plan_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.plan_path.parent)))

    def export_plan(self):
        if not self.ready():
            return
        dialog = ExportDialog(self.current_plan(), self)
        if dialog.exec():
            self.show_message(f"任务已导出：{dialog.path.parent}", str(dialog.path))
        dialog.deleteLater()

    def open_history(self, directory=None):
        """directory: a run to show first, "" for the list, else the run that has just ended."""
        ended = self.session.directory if self.session and self.session.done and directory != "" else None
        current = Path(directory) if directory else ended
        dialog = History(self.output, self, selected=current)
        dialog.exec()
        dialog.deleteLater()
        if self.page == "home":
            self.refresh_home()

    def open_analysis(self, selected=None, root=None, plan=None):
        """selected: a run directory, or plan: a name to start with. Reading many recordings can take a moment."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.analysis.open(root or self.output, selected or None, plan)
        finally:
            QApplication.restoreOverrideCursor()
        if self.page != "analysis":
            self.analysis_from = self.page
            self.analysis_back.setText({"plan": "返回任务", "run": "返回实验"}.get(self.page, "首页"))
        self.show_page("analysis")

    def export_csv(self):
        paths = self.analysis.export()
        if paths:
            self.show_message(f"已导出 {'、'.join(p.name for p in paths)} 到 {paths[0].parent}", str(paths[0].parent))

    # What is on screen

    def controls(self, active):
        trial = active and self.mode == "trial"
        self.button.setText(" 停止试跑" if trial else " 试跑")
        self.button.setIcon(icon("stop" if trial else "play", INK))
        self.button.setEnabled(not active or trial)
        self.start_button.setEnabled(not active)
        self.home_button.setEnabled(not active)
        self.form.setEnabled(not active)
        for action in (self.save_action, self.save_as_action, self.check_action, self.export_action,
                       self.history_action):
            action.setEnabled(not active)
        self.monitor_action.setVisible(self.session is not None)
        experiment = active and self.mode == "experiment"
        for control in (self.pause_button, self.abort_button, self.run_more):
            control.setVisible(experiment)
        for control in (self.back_button, self.records_button, self.next_button):
            control.setVisible(self.run_over and not active)
        self.marker_menu.menuAction().setVisible(bool(self.marker_menu.actions()))
        # A row follows the newest window during a run. It can be chosen once the run has ended.
        self.results.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, active)
        self.window_hint.setVisible(not active and bool(self.window_events))
        self.rating_bar.hide()
        self.refresh_header()

    def refresh_header(self):
        self.title.setText(self.plan["name"])
        if self.plan_path is None:
            place = "从模板新建，尚未保存" if self.from_template else "未保存的任务"
        elif self.builtin:
            place = "内置任务，修改后会另存为新文件"
        else:
            place = str(self.plan_path)
        self.place.setText(place)
        self.place.setToolTip(str(self.plan_path or ""))
        for control in (self.unsaved, self.save_button):
            control.setVisible(self.dirty and not self.running)
        self.edit_file_action.setEnabled(self.plan_path is not None and not self.builtin)
        self.reveal_action.setEnabled(self.plan_path is not None)
        self.update_title()

    def refresh_destination(self, plan):
        if not self.arm.active:  # always off in headless runs
            text = "离线回放，不向外设发送"
        elif self.uses_arm(plan):
            text = "离线回放，机械臂指令发往" + self.arm.describe()
        else:
            text = "离线回放，本任务不发机械臂指令"
        self.destination.setText(text)

    def uses_arm(self, plan):
        return any(entry["id"] == ARM_MODULE for entry in plan["feedback"])

    def uses_participant(self, plan):
        """A paradigm is what the participant follows, so every paradigm opens the subject screen."""
        return bool(plan["paradigm"]) and self.local["display"]["mode"] != "off"

    def can_flicker(self, plan):
        """Only targets with a frequency flicker."""
        if not self.uses_participant(plan):
            return False
        spec = self.registry.entries["paradigms", plan["paradigm"]["id"]]
        return spec.get("requires_frequencies", False) or "hz" in spec.get("stimuli", {}).get("fields", ())

    def clear_result(self):
        self.answer.setText("—")
        self.answer.setToolTip("")
        self.unit.hide()
        self.values.set_value(None)
        self.window_events = []
        self.window_total = 0
        self.results.setRowCount(0)
        self.wave.window = None
        for item in (self.clock, self.window_number, self.outcome, self.result_info, self.target):
            item.clear()
        self.result_info.setToolTip("")
        self.facts["target"].hide()
        self.facts["feedback"].hide()

    def describe_signal(self):
        s = self.session
        parts = []
        if s:
            item = s.sources[s.index]
            parts += [source_name(item), item["stimulus"] if "stimulus" in item else f"试次 {item['trial']}"]
            if self.mode == "experiment":
                parts.append(f"第 {s.index+1} / {len(s.trials)} 个试次")
            if s.attempt > 1:
                parts.append(f"第 {s.attempt} 次执行")
            total, shown = len(s.info.channels), s.trace.shape[1]
            parts.append(f"{total} 通道" + (f"（显示前 {shown} 个）" if shown < total else ""))
            parts.append(f"{s.rate:g} Hz")
        else:
            plan = self.current_plan()
            items = trial_items(plan, self.registry)
            index = max(0, self.sample.currentIndex()) if len(items) > 1 else 0
            item = items[min(index, len(items) - 1)]
            parts += [source_name(item), item["stimulus"] if "stimulus" in item else f"试次 {item['trial']}"]
            if len(items) > 1:
                parts.append(f"试跑列表第 {index+1} 项")
        self.signal_info.setText("   ".join(parts))

    def refresh_settings(self, plan):
        """Show the chosen modules and their values. An unfinished invalid entry stays as typed."""
        chosen = {(kind, spec["id"]): entry.get("config", {}) for kind, spec, entry in groups(plan, self.registry)}
        for key, block in self.blocks.items():
            block.setVisible(key in chosen)
        for (kind, name, key), editor in self.fields.items():
            if not editor.error:
                editor.set_value(chosen.get((kind, name), {}).get(key, editor.field["default"]))
        for key, editor in self.timing.items():
            if not editor.error:
                editor.set_value(plan[key])
        for line in self.timing_lines:
            line.setVisible(bool(plan["algorithm"]))
        items = trial_items(plan, self.registry)
        listed = not generated(plan)  # otherwise the trials follow from the stimulus list
        self.list_button.setVisible(listed)
        self.file_line.setVisible(len(sources(plan)) == 1)
        self.trial_line.setVisible(len(sources(plan)) == 1 and listed)
        self.refresh_samples(plan)
        self.sample_line.setVisible(self.sample.count() > 1)
        paradigm = plan["paradigm"]
        timing = schedule(plan)
        self.groups["schedule"].setVisible(bool(paradigm))
        chosen_stimuli = entries(plan)
        self.per_block.setText(f"{len(items)} 个" if listed else
                               f"{len(items)} 个（{len(chosen_stimuli)} × {len(items)//len(chosen_stimuli)} 次）")
        self.per_block.setToolTip("\n".join(f"{i}. {self.item_name(plan, item)}" for i, item in enumerate(items, 1)))
        for control, value in ((self.blocks_spin, timing["blocks"]), (self.shuffle, timing["shuffle"])):
            control.blockSignals(True)
            control.setValue(value) if control is self.blocks_spin else control.setChecked(value)
            control.blockSignals(False)
        if not self.block_rest.error:
            self.block_rest.set_value(timing["block_rest_s"])
        self.block_rest_line.setVisible(timing["blocks"] > 1)
        self.shuffle_line.setVisible(len(items) > 1)
        order = "，每组随机顺序" if timing["shuffle"] and len(items) > 1 else ""
        self.total.setText(f"{len(items) * timing['blocks']} 个试次{order}")
        self.paradigms.setCurrentIndex(self.paradigms.findData(paradigm["id"]) if paradigm
                                       else self.paradigms.count() - 1)
        before = (paradigm or {}).get("config", {}).get("before") or []
        self.steps.setText(f"{len(before)} 步" if before else "无")
        self.steps_line.setVisible(bool(paradigm))
        name = (paradigm or {}).get("id")
        declared = self.registry.entries.get(("paradigms", name), {}).get("stimuli")
        self.shown_line.setVisible(bool(declared))
        if declared:
            self.shown_line.caption.setText(declared["label"])
            names = "、".join(item["name"] for item in chosen_stimuli)
            self.shown.setText(f"{len(chosen_stimuli)} 个" if names else "按信号文件")
            self.shown.setToolTip(names or "目标和频率与信号文件一致")
        # These two set the trials of a generated list. A recording already has its own length and order.
        for key in ("active_s", "repeats"):
            if ("paradigms", name, key) in self.lines:
                self.lines["paradigms", name, key].setVisible(not listed)
        if ("paradigms", name, "phase_step_deg") in self.lines:
            self.lines["paradigms", name, "phase_step_deg"].setVisible(not chosen_stimuli)
        markers = marker_table(plan, self.registry)
        self.marker_info.setText(f"{len(markers)} 个编码" if markers else "未设置")
        self.flicker_line.setVisible(self.can_flicker(plan))

    def invalidate(self):
        """Settings changed, so the previous result no longer applies."""
        from core.eeg_sources import NAKANISHI_FREQUENCIES
        self.session = None
        key = self.algorithms.currentData()
        self.output_type = self.registry.entries.get(("algorithms", key), {}).get("output")
        paradigm = (self.plan["paradigm"] or {}).get("id")
        self.frequency_mode = self.output_type == "frequency" or (
            not key and self.registry.requires_frequencies("paradigms", paradigm))
        for combo, kind in ((self.algorithms, "algorithms"), (self.paradigms, "paradigms")):
            for i in range(combo.count()):
                key = combo.itemData(i)
                needs_grid = (self.registry.requires_frequencies(kind, key)
                              and not self.registry.entries[kind, key].get("stimuli"))
                combo.model().item(i).setEnabled(not self.simulated or not needs_grid)
        for box in self.checks:
            box.setVisible(self.registry.feedback_enabled(box.property("module"), self.output_type, self.simulated))
        plan = self.current_plan()
        self.refresh_settings(plan)
        channels = self.output_type == "channels"
        self.targets.setVisible(self.frequency_mode)
        self.values.setVisible(not self.frequency_mode)
        self.output_title.setText("候选频率得分" if self.frequency_mode else "各通道输出" if channels else "当前输出")
        self.decision_title.setText("幅值最大的通道" if channels else "判定结果")
        self.results.setColumnHidden(3, channels)
        self.prediction_header.setText("频率 / Hz" if self.frequency_mode else "最大值" if channels else "预测")
        self.clear_result()
        self.marker_menu.clear()
        self.controls(False)
        builtin_file = not self.simulated and Path(self.files.currentData()).parent == SAMPLES
        algorithm = plan["algorithm"]
        confirm = uses_confirmation(algorithm)
        config = algorithm.get("config", {}) if confirm else {}
        self.targets.threshold = config.get("threshold", .4) if confirm else None
        shown = tuple(item["hz"] for item in entries(plan) if "hz" in item)
        self.targets.reset((shown or (NAKANISHI_FREQUENCIES if builtin_file else ())) if self.frequency_mode else ())
        self.facts["rules"].setVisible(confirm)
        if confirm:
            self.rules.setText(f"连续 {config.get('confirmations', 3)} 窗{'同频' if self.frequency_mode else '命中'}\n"
                               f"每窗得分{GAP}≥{GAP}{config.get('threshold', .4):.3g}")
        self.outcome.setText("试跑后显示" if algorithm else "当前设置只回放信号")
        self.wave.session = None
        self.wave.update()
        self.state.setText("未开始")
        self.describe_signal()
        self.refresh_destination(plan)
        self.show_message(PLAN_HINT)
        if self.monitor is not None:
            self.monitor.close()
            self.monitor.deleteLater()
            self.monitor = None

    # Participant screen

    def pause_display(self):
        s = self.session
        if s and not s.done:
            if self.mode == "trial":
                self.stop()
            elif not s.paused:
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
        mode = self.local["display"]["mode"]
        self.display_screen = find_screen(self.local["display"]["screen"])
        self.show_participant = s.paradigm is not None and mode != "off"
        self.captured = set()
        self.announced = 0  # execution whose own cue sound has played
        flicker = bool(requested and self.show_participant and not self.headless and self.can_flicker(s.plan))
        view.prepare(s.stimuli, s.paradigm, flicker, still=self.headless)
        if flicker and s.info.frequencies:
            check_refresh(s.info.frequencies, self.display_screen.refreshRate())
        for stimulus in s.stimuli:
            if isinstance(stimulus.sound, str) and stimulus.sound:
                duration(stimulus.sound)

    def present(self):
        s, view = self.session, self.participant
        selected = by_frequency(s.stimuli, self.targets.selected)
        if s.phase == "component":
            step = s.component
            if step.kind == "text":
                view.present("text", step.text)
            else:
                view.present("fixation")
        elif s.phase == "cue" and (s.target is not None or hasattr(s.paradigm, "draw")):
            view.present("cue")
        elif s.phase == "running" and s.position < s.total and (view.moving or s.position >= s.onset):
            view.present("stimulus")
        elif s.phase == "feedback" and selected is not None:
            view.present("feedback", selected)
        elif s.phase == "rating":
            view.present("rating")
        elif s.phase in ("rest", "block_rest"):
            view.present("text", "请休息")
        else:
            view.present("fixation")
        if self.headless:
            key = s.component.kind if s.phase == "component" else s.phase
            if key == "running" and view.scene != "stimulus":
                return
            if key not in self.captured:
                if not view.grab().save(str(s.directory / f"subject-{key}.png")):
                    raise OSError("被试画面保存失败")
                self.captured.add(key)

    # Running

    def show_monitor(self):
        if self.session is None:
            return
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
        """试跑: one trial of the plan, or stop the one that is running."""
        if self.running:
            self.stop()
            return
        if not self.ready():
            return
        plan = self.trial_plan()
        self.start("trial", plan, flicker=self.flicker.isChecked() and self.can_flicker(plan))

    def start_experiment(self, subject="", flicker=False):
        """Run every trial without the confirmation dialog, for scripts and tests."""
        if not self.running and self.ready():
            self.start("experiment", self.current_plan(), subject, flicker)

    def run_headless(self):
        """Batch runs use the whole plan. A plan of one trial keeps the detailed single-trial view."""
        plan = self.current_plan()
        count = len(trial_items(plan, self.registry)) * schedule(plan)["blocks"]
        self.start("trial" if count == 1 else "experiment", plan)

    def start_dialog(self):
        if self.running or not self.ready():
            return
        plan = self.current_plan()
        try:
            validate(plan, self.registry)
        except ValueError as exc:
            QMessageBox.warning(self, "请检查任务", str(exc))
            return
        dialog = StartDialog(self.experiment_facts(plan), self.can_flicker(plan), self)
        accepted = dialog.exec()
        subject, flicker = dialog.subject.text().strip(), dialog.flicker.isChecked()
        dialog.deleteLater()
        if accepted:
            self.start("experiment", plan, subject, flicker)
        return bool(accepted)

    def experiment_facts(self, plan):
        items, timing = trial_items(plan, self.registry), schedule(plan)
        count = len(items) * timing["blocks"]
        order = "每组随机顺序" if timing["shuffle"] and len(items) > 1 else "按列表顺序"
        trials = (f"{len(items)} 个 × {timing['blocks']} 组 = {count} 个，{order}" if timing["blocks"] > 1
                  else f"{count} 个，{order}")
        facts = [("任务", plan["name"] + ("（有未保存的修改，记录中会保存本次设置）" if self.dirty else "")),
                 ("试次", trials)]
        if timing["blocks"] > 1 and timing["block_rest_s"]:
            facts.append(("组间休息", f"{timing['block_rest_s']:g} 秒"))
        simulated = any(source_kind(item) == "simulated" for item in items)
        facts.append(("数据", "模拟信号" if simulated else "文件回放（实时采集尚未接入）"))
        if plan["paradigm"]:
            facts.append(("被试屏幕", describe_screen(self.local) if self.uses_participant(plan) else "不显示"))
        if self.uses_arm(plan):
            facts.append(("机械臂", self.arm.describe() if self.arm.active else "不发送，只记录指令"))
        facts.append(("保存到", str(self.output)))
        return facts

    def run_facts(self, s, plan):
        simulated = any(source_kind(item) == "simulated" for item in s.sources)
        facts = dict(data=("模拟信号" if simulated else "文件回放") + f"，{len(s.info.channels)} 通道 {s.rate:g}{GAP}Hz",
                     recorder="未接入，本次使用回放数据")
        if s.paradigm:
            state = ("，闪烁" if self.participant.flicker else "，不闪烁") if self.can_flicker(plan) else ""
            facts["display"] = describe_screen(self.local) + state if self.show_participant else "不显示"
        if self.uses_arm(plan):
            facts["arm"] = "发往" + self.arm.describe() if self.sending_arm else "只记录指令，不发送"
        return facts

    def start(self, mode, plan, subject="", flicker=False):
        self.run_over = False
        self.mode = mode
        try:
            self.session = None
            self.show_participant = False
            self.invalidate()
            devices = {"arm": self.arm.target} if self.arm.active and self.uses_arm(plan) else None
            self.sending_arm = bool(devices)
            if devices:
                self.arm.prepare()
            s = self.session = Session(plan, self.output, self.registry, subject,
                                       clock_mode="fast" if self.fast else "realtime",
                                       devices=devices, purpose=mode,
                                       dispatch=self.dispatch if self.sending_arm else None)
            own = {stimulus.name for stimulus in s.stimuli if stimulus.code is not None}
            for name, item in s.markers.items():
                if name not in AUTOMATIC and name not in own:
                    self.marker_menu.addAction(f"{item['code']}  ·  {item['label']}",
                                               lambda checked=False, key=name: self.add_marker(key))
            self.setup_display(flicker)
            self.wave.session = s
            self.started_at = time.perf_counter()
            if mode == "experiment":
                self.run_title.setText(plan["name"] + (f"{GAP*3}·{GAP*3}被试 {subject}" if subject else ""))
                self.run_view.reset_title()
                self.run_view.start(s, self.run_facts(s, plan))
                self.show_page("run")
            self.controls(True)
            self.show_message(f"正在记录：{s.directory.name}", str(s.directory))
            if s.warnings:
                if self.headless:
                    print("；".join(s.warnings), file=sys.stderr)
                self.show_message("；".join(s.warnings), "\n".join(s.warnings))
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
                view.open_on(self.display_screen, self.local["display"]["mode"])
                if self.headless:
                    view.resize(960, 680)
            view.execution, view.target = s.execution, s.target
        self.wave.update()
        self.values.names = s.info.channels if self.output_type == "channels" else ()
        self.targets.reset(s.info.frequencies)
        self.pause_button.setText(" 暂停")
        self.pause_button.setIcon(icon("pause", INK))
        self.marker_menu.menuAction().setVisible(bool(self.marker_menu.actions()))
        self.outcome.setText("等待首个完整窗口" if s.algorithm else "当前设置只回放信号")
        self.start_time = time.perf_counter()
        self.next_console_draw = self.start_time
        if self.show_participant:
            view.onset = self.start_time + (s.cue + s.onset) / s.rate
            view.end = self.start_time + (s.cue + s.total) / s.rate
        self.update_phase()
        self.timer.start(2 if self.fast else 16)

    def update_phase(self):
        s = self.session
        target = s.labels.get("target_hz") if self.frequency_mode else None
        cue = s.phase == "cue"
        self.targets.cue = target if cue else None
        self.targets.update()
        self.describe_signal()
        named = "target" in s.labels
        self.facts["target"].setVisible(named or target is not None)
        if named or target is not None:
            number = "" if named or s.target is None else f"，{s.stimuli[s.target].name}{GAP}号"
            self.target.setText(target_text(s.labels) + number)
        self.play_cue_sound()
        self.rating_bar.setVisible(s.phase == "rating")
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
        elif s.phase == "block_rest":
            text = f"组间休息   {(s.block_rest_end-s.clock)/s.rate:.1f} s"
        elif s.phase == "feedback":
            text = "已确认"
        elif s.algorithm or not s.paradigm:
            text = "解码中" if s.algorithm else "回放中"
        else:
            text = f"{s.active_name}   {max(0, s.total-s.position)/s.rate:.1f} s"
        self.state.setText(text)
        if self.mode == "experiment":
            self.run_view.refresh(time.perf_counter() - self.started_at)
        if self.show_participant:
            self.present()

    def toggle_pause(self):
        if self.session and not self.session.done:
            self.operate("resume" if self.session.paused else "pause")

    def abort(self):
        if not self.running:
            return
        if self.headless or QMessageBox.question(
                self, "中止实验", "中止后不再进行剩余试次，已记录的数据会保存。确定中止吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.stop()

    def operate(self, action):
        s = self.session
        if not s or s.done:
            return
        try:
            self.timer.stop()
            self.stop_sound()
            getattr(s, action)()
            if s.done:
                self.stop()
            elif s.paused:
                self.participant.dismiss()
                if self.sending_arm:
                    self.arm.hold()
                self.rating_bar.hide()
                self.pause_button.setText(" 继续")
                self.pause_button.setIcon(icon("play", INK))
                self.marker_menu.menuAction().setVisible(False)
                self.state.setText("已暂停")
                note = ("当前位置接着取窗" if not s.paradigm else
                        "进入下一个试次" if s.resume_next else "从本试次开头重做，本次已作废")
                self.outcome.setText(f"数据已保存。继续后{note}")
                self.run_view.show_paused(f"继续后{note}")
            else:
                self.start_attempt()
        except Exception as exc:
            self.stop(exc)

    def tick(self):
        s = self.session
        if not s or s.paused or s.done:
            return
        try:
            if self.show_participant and self.participant.error:
                raise ValueError(f"被试画面绘制失败：{self.participant.error}")
            if self.show_participant and self.participant.flicker and self.participant.screen() != self.display_screen:
                self.operate("pause")
                self.show_message("被试屏幕已变化，刺激已暂停。请结束实验后在系统设置中重新选择显示器。", error=True)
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
                if event["event"] == "output":
                    self.show_output(event)
            if s.execution != execution:
                self.start_attempt()
                return
            if self.show_participant and self.participant.moving and s.phase == "running":
                # The operator waveform can yield to the stimulus. Never throttle
                # the sample clock, inference, cue transitions or decision feedback.
                now = time.perf_counter()
                if self.participant.scene == "stimulus" and now < self.next_console_draw:
                    return
                self.next_console_draw = now + .1
            self.clock.setText(f"{s.position/s.rate:.2f} / {s.total/s.rate:.2f} s")
            self.wave.update()
            if s.done:
                self.stop()
            else:
                self.update_phase()
        except Exception as exc:
            self.stop(exc)

    def show_prediction(self, event):
        s = self.session
        self.window_total += 1
        self.window_events.append(event)
        if len(self.window_events) > HISTORY_LIMIT:
            self.window_events.pop(0)
            self.results.removeRow(0)
        value, score, decision = event["value"], event["score"], event["decision"]
        channels = self.output_type == "channels" and isinstance(value, list) and bool(value)
        span = f"{event['start']/s.rate:.2f} – {event['end']/s.rate:.2f}"
        tip = f"样本 [{event['start']}, {event['end']})，推理 {event['inference_ms']:.1f} ms\n输出 {value}"
        row = self.results.rowCount()
        self.results.insertRow(row)
        for col, text in enumerate((str(self.window_total), span, compact(max(value) if channels else value),
                                    "—" if score is None else f"{score:.3f}")):
            cell = QTableWidgetItem(text)
            cell.setTextAlignment(CENTER)
            cell.setToolTip(tip)
            self.results.setItem(row, col, cell)
        self.results.setCurrentCell(row, 0)
        self.results.scrollToBottom()
        progress = f"已解码 {self.window_total} 窗"
        if "streak" in event["details"]:
            progress += f"，连续命中 {event['details']['streak']} 窗"
        self.outcome.setText(progress)
        if decision is None:
            return
        if channels and decision == value:
            index = max(range(len(value)), key=lambda i: abs(value[i]))
            answer = s.info.channels[index] if index < len(s.info.channels) else f"维度 {index+1}"
            self.outcome.setText(f"第 {self.window_total} 窗，输出 {compact(value[index])}")
        else:
            answer = compact(decision)
            self.outcome.setText(f"第 {self.window_total} 窗确认，信号时间 {event['end']/s.rate:.3f}{GAP}s")
        self.unit.setVisible(self.frequency_mode)
        self.answer.setText(answer if len(answer) <= 10 else answer[:9] + "…")
        self.answer.setToolTip(str(decision))
        self.state.setText("已确认")

    def show_window(self, row):
        """Link the three views: the chosen row, its scores and its stretch of signal."""
        if not 0 <= row < len(self.window_events):
            return
        event = self.window_events[row]
        if self.frequency_mode:
            self.targets.set_scores(event["details"].get("scores", []))
        else:
            self.values.set_value(event["value"])
        self.window_number.setText(f"第 {self.window_total - len(self.window_events) + row + 1} 窗")
        self.wave.window = event
        self.wave.update()

    def apply_feedback(self, payload):
        self.facts["feedback"].show()
        kind = payload["kind"]
        if kind == "text":
            self.result_info.setText(payload["text"])
            self.result_info.setToolTip(payload["text"])
            return
        if kind == "arm":
            if not self.sending_arm:
                command = payload["command"]
                self.result_info.setText(f"机械臂指令 {command}（未发送）" if command else "此结果没有对应的机械臂指令")
            return
        if kind == "highlight":
            self.targets.selected = payload["frequency"]
            self.targets.update()
        elif kind == "sound":
            self.play_sound(payload)
        self.result_info.setText("、".join(c.text() for c in self.checks if c.isChecked() and not c.isHidden()))

    def dispatch(self, payload):
        """The session calls this as soon as a preview is made, so the record keeps the move with its trial.
        Only the platform moves the arm, and only when the device settings allow it."""
        if payload["kind"] != "arm":
            return None
        status, detail = self.arm.send(payload["command"])
        return status, dict(command=payload["command"], detail=detail)

    def show_output(self, event):
        command, status, detail = event["command"], event["status"], event["detail"]
        text = {"sent": f"机械臂 {command} · {detail}", "no_command": "此结果没有对应的机械臂指令"}.get(
            status, f"机械臂指令 {command} 未执行：{detail}")
        self.result_info.setText(text)
        if status == "failed":
            # Unattended runs keep going. The warning stays on screen and in the record.
            self.show_message(text, error=True)
            if self.mode == "experiment":
                self.run_view.show_fact("arm", text, warn=True)

    def play_cue_sound(self):
        """The target's own sound, once per attempt, when its cue or its period without a cue starts."""
        s = self.session
        if s.phase not in ("cue", "running") or self.announced == s.execution:
            return
        self.announced = s.execution
        sound = s.stimuli[s.target].sound if s.target is not None else ""
        if isinstance(sound, str):
            if sound:
                self.play_sound(dict(file=sound), duration(sound))
        else:
            self.play_sound(tone_file(s.directory, f"cue-{sound:g}Hz.wav", sound))

    def play_sound(self, payload, seconds=.18):
        if not self.headless and sys.platform == "win32":
            import winsound
            winsound.PlaySound(str(self.session.directory / payload["file"]),
                               winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            self.sound_until = time.perf_counter() + seconds

    def stop_sound(self):
        if time.perf_counter() < self.sound_until:
            import winsound
            winsound.PlaySound(None, 0)
        self.sound_until = 0

    def stop(self, error=None):
        self.timer.stop()
        self.participant.dismiss()
        s = self.session
        if self.sending_arm and (error or not (s and s.done)):
            self.arm.hold()  # an early stop freezes the arm; a finished run lets its last move complete
        self.stop_sound()
        if s and not s.done:
            try:
                s.finish("failed" if error else "stopped", str(error) if error else None)
            except Exception as exc:
                error = exc
        if s and self.show_participant:
            try:
                s.record.save("presentation.json",
                              self.participant.report(self.local["display"]["mode"], self.headless))
            except OSError as exc:
                error = error or exc
        # A run that failed before the run page took it over reports on the plan page only.
        experiment = self.mode == "experiment" and s is not None and self.run_view.session is s
        if self.mode == "experiment" and not experiment and self.page == "run":
            self.show_page("plan")  # the run page still shows the previous run
        self.run_over = experiment
        self.controls(False)
        if self.monitor is not None:
            self.monitor.refresh()
        if experiment:
            self.run_view.finish(s.summary, error)
        if error:
            self.state.setText("运行失败")
            self.show_message(str(error), str(error), error=True)
            if self.headless:
                print(repr(error))
                QApplication.exit(1)
            self.after_run()
            return
        self.targets.cue = None
        self.targets.update()
        complete = s.summary["status"] == "complete"
        self.state.setText(("试跑完成" if self.mode == "trial" else "实验完成") if complete else "已停止")
        if s.last_decision is None:
            self.unit.hide()
            self.answer.setText("未确认" if s.algorithm else "未解码")
            if s.algorithm:
                self.outcome.setText(f"共解码 {self.window_total} 窗，未达到确认条件" if self.window_total
                                     else "停止前没有完整的解码窗")
        self.show_message(f"已保存到实验记录。有效试次 {s.summary['valid_trials']} / {len(s.trials)}，"
                          f"共 {s.summary['samples']:,} 个采样点、{s.summary['windows']} 次解码、"
                          f"{s.summary['feedback']} 次反馈", str(s.directory))
        self.centralWidget().layout().activate()
        if self.fast:
            # Flush child layouts before capturing a batch run's single rendered frame.
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        if not self.grab().save(str(s.directory / "preview.png")):
            self.show_message(f"预览图保存失败，记录目录 {s.directory}", error=True)
            if self.headless:
                print(self.path.text())
                QApplication.exit(1)
            return
        if self.headless:
            print(json.dumps(dict(directory=str(s.directory), **s.summary), ensure_ascii=False))
            QApplication.exit(0)
        self.after_run()

    def after_run(self):
        if self.pending_reload and self.plan_path:
            self.pending_reload = False
            QTimer.singleShot(0, partial(self.reload_from_disk, str(self.plan_path)))

    def closeEvent(self, event):
        if self.running:
            if (self.mode == "experiment" and not self.headless and QMessageBox.question(
                    self, "实验正在进行", "关闭窗口会中止实验，已记录的数据会保存。确定关闭吗？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes):
                event.ignore()
                return
            self.stop()
        if not self.headless and not self.leave_ok(closing=True):
            event.ignore()
            return
        self.analysis.close_worker()
        self.arm.close()
        event.accept()
