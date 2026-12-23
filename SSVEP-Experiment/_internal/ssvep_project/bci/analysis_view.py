"""Statistics of saved recordings: accuracy, spectrum, waveforms and decoding again. Never writes to a recording."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QMessageBox,
    QProgressBar, QPushButton, QSizePolicy, QStackedWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import analysis as stats
from .analysis_plots import Bars, Matrix, SpectrumPlot, percent
from .home import table
from .module_editor import FieldEditor
from .modules import ROOT
from .signal_view import ERRORS, SignalView
from .storage.history import STATUS, recordings
from .stimuli import target_text
from .style import CENTER, INK, MUTED, RED, Check, button, elastic, icon, label, link, panel

TABS = ("正确率", "频谱", "波形", "重新解码")
ACCURACY, SPECTRUM, WAVES, DECODE = range(4)
EVERY = "all"
UNSCORED = "所选记录没有可以比较的目标和判定结果，无法计算正确率。\n可以查看频谱和波形。"


class Cancelled(Exception):
    pass


def decimal(value, unit=""):
    return "—" if value is None else f"{value:.2f}{unit}" if value < 10 else f"{value:.1f}{unit}"


def person(record):
    return "试跑" if stats.is_test(record) else record.subject


def person_tip(name, one):
    return f"被试 {name}：正确 {one.correct}，错误 {one.wrong}，未判定 {one.undecided}，正确率 {percent(one.accuracy)}"


def center_numbers(target, words):
    for column in range(words, target.columnCount()):
        target.horizontalHeaderItem(column).setTextAlignment(CENTER)


def add_row(target, texts, words, bold=False):
    """The first columns hold words, the others hold numbers."""
    row = target.rowCount()
    target.insertRow(row)
    for column, text in enumerate(texts):
        cell = QTableWidgetItem(str(text))
        if column >= words:
            cell.setTextAlignment(CENTER)
        font = cell.font()
        font.setBold(bold)
        cell.setFont(font)
        target.setItem(row, column, cell)


def spin(value, low, high, unit, name, step=1., decimals=1):
    box = QDoubleSpinBox()
    box.setDecimals(decimals)
    box.setRange(low, high)
    box.setSingleStep(step)
    box.setValue(value)
    box.setSuffix(unit)
    box.setKeyboardTracking(False)
    box.setAccessibleName(name)
    return box


class Seconds(QDoubleSpinBox):
    """As exact as a task file, without trailing zeros."""

    def __init__(self, value, low, name, step):
        super().__init__()
        self.setDecimals(6)
        self.setRange(low, 3600)
        self.setSingleStep(step)
        self.setValue(value)
        self.setSuffix(" s")
        self.setKeyboardTracking(False)
        self.setAccessibleName(name)

    def textFromValue(self, value):
        return f"{value:.6f}".rstrip("0").rstrip(".")


class AnalysisPage(QWidget):
    exportable = Signal(bool)

    def __init__(self, registry):
        super().__init__()
        self.registry = registry
        self.records, self.shown, self.cache, self.results = [], [], {}, {}
        self.root = self.spectrum = self.job = None
        self.used = ""
        self.stop = Event()
        self.worker = None
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.poll)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 6, 6, 6)
        row.setSpacing(6)
        row.addWidget(self.build_choice(), 3)
        row.addWidget(self.build_tabs(), 7)

    # Layout

    def build_choice(self):
        box, _, head, body = panel("选择数据")
        box.setMinimumWidth(236)
        box.setMaximumWidth(336)
        head.addStretch()
        head.addWidget(link("全选", lambda: self.check_all(True)))
        head.addWidget(link("全不选", lambda: self.check_all(False)))
        line = QHBoxLayout()
        line.setContentsMargins(10, 9, 10, 9)
        line.setSpacing(10)
        line.addWidget(label("任务", 13, MUTED))
        self.plan = QComboBox()
        self.plan.setAccessibleName("任务")
        self.plan.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.plan.currentIndexChanged.connect(self.pick_plan)
        line.addWidget(self.plan, 1)
        body.addLayout(line)
        self.sessions = table(["被试", "时间", "正确率"])
        header = self.sessions.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 96), (2, 78)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.sessions.setColumnWidth(column, width)
        self.sessions.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.sessions.itemChanged.connect(self.checked_changed)
        self.sessions.currentCellChanged.connect(self.pick_session)
        body.addWidget(self.sessions, 1)
        self.chosen = elastic(label("", 12, MUTED))
        self.chosen.setContentsMargins(10, 7, 10, 7)
        body.addWidget(self.chosen)
        return box

    def build_tabs(self):
        box = QWidget()
        box.setObjectName("sheet")
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        head = QWidget()
        head.setObjectName("head")
        head.setFixedHeight(29)
        row = QHBoxLayout(head)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.tabs = []
        for i, name in enumerate(TABS):
            tab = QPushButton(name)
            tab.setObjectName("tab")
            tab.setCheckable(True)
            tab.setAutoExclusive(True)
            tab.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
            tab.clicked.connect(lambda _, i=i: self.show_tab(i))
            row.addWidget(tab)
            self.tabs.append(tab)
        row.addStretch()
        column.addWidget(head)
        self.pages = QStackedWidget()
        for build in (self.build_accuracy, self.build_spectrum, self.build_waves, self.build_decode):
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(14, 12, 14, 12)
            layout.setSpacing(10)
            build(layout)
            self.pages.addWidget(page)
        column.addWidget(self.pages, 1)
        self.tabs[0].setChecked(True)
        return box

    def build_accuracy(self, column):
        row = QHBoxLayout()
        row.setSpacing(44)
        self.facts = {}
        for key, name, tip in (
                ("accuracy", "正确率", "判定正确的试次 ÷ 全部有效试次。没有给出判定的试次算作没有识别出来"),
                ("trials", "有效试次", "已完成且没有标为无效的试次"),
                ("seconds", "平均判定用时", "从刺激开始到给出判定。没有判定的试次按整个试次计算"),
                ("itr", "信息传输率 (ITR)", "按目标个数、正确率和平均判定用时计算（Wolpaw 公式），不含提示和休息时间")):
            part = QVBoxLayout()
            part.setSpacing(1)
            caption, value = label(name, 12, MUTED), label("—", 21, INK, True)
            caption.setToolTip(tip)
            value.setToolTip(tip)
            part.addWidget(caption)
            part.addWidget(value)
            row.addLayout(part)
            self.facts[key] = value
        row.addStretch()
        column.addLayout(row)
        self.scored = QStackedWidget()
        column.addWidget(self.scored, 1)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        self.scored.addWidget(content)
        self.unscored = label("", 13, MUTED)
        self.unscored.setAlignment(CENTER)
        self.scored.addWidget(self.unscored)
        charts = QHBoxLayout()
        charts.setSpacing(24)
        self.bars, self.matrix = Bars("各被试正确率"), Matrix("混淆矩阵")
        for name, chart in (("各被试正确率", self.bars), ("混淆矩阵", self.matrix)):
            part = QVBoxLayout()
            part.setSpacing(6)
            part.addWidget(label(name, 13, INK, True))
            part.addWidget(chart, 1)
            charts.addLayout(part, 1)
        body.addLayout(charts, 3)
        self.people = table(["被试", "场次", "试次", "正确", "错误", "未判定", "正确率", "平均用时", "ITR"])
        center_numbers(self.people, 1)
        self.people.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.people.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.people.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        body.addWidget(self.people, 2)

    def build_spectrum(self, column):
        row = QHBoxLayout()
        row.setSpacing(8)
        self.target, self.electrode = QComboBox(), QComboBox()
        for name, control in (("目标", self.target), ("通道", self.electrode)):
            control.setAccessibleName(name)
            control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            row.addWidget(label(name, 13, MUTED))
            row.addWidget(control)
        self.average = Check("先平均试次")
        self.average.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.average.setChecked(True)
        self.average.setToolTip("先平均同一场记录里同一目标的试次，再计算频谱，与刺激同步的响应会更清楚")
        row.addWidget(self.average)
        row.addStretch()
        row.addWidget(label("频率范围", 13, MUTED))
        self.from_hz = spin(3, 0, 500, " Hz", "频率下限", decimals=0)
        self.to_hz = spin(45, 1, 1000, " Hz", "频率上限", decimals=0)
        for box in (self.from_hz, self.to_hz):
            box.setFixedWidth(82)
        row.addWidget(self.from_hz)
        row.addWidget(label("～", 13, MUTED))
        row.addWidget(self.to_hz)
        column.addLayout(row)
        self.curve = SpectrumPlot("频谱")
        column.addWidget(self.curve, 1)
        self.curve_note = label("", 12, MUTED)
        self.curve_note.setWordWrap(True)
        column.addWidget(self.curve_note)
        self.target.currentIndexChanged.connect(self.compute_spectrum)
        self.average.toggled.connect(self.compute_spectrum)
        self.electrode.currentIndexChanged.connect(self.draw_spectrum)
        self.from_hz.valueChanged.connect(self.draw_spectrum)
        self.to_hz.valueChanged.connect(self.draw_spectrum)

    def build_waves(self, column):
        row = QHBoxLayout()
        row.setSpacing(8)
        self.wave_session, self.execution = QComboBox(), QComboBox()
        for name, control in (("记录", self.wave_session), ("试次", self.execution)):
            control.setAccessibleName(name)
            control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            row.addWidget(label(name, 13, MUTED))
            row.addWidget(control)
        self.previous = button("上一个", lambda: self.step_execution(-1))
        self.following = button("下一个", lambda: self.step_execution(1))
        row.addWidget(self.previous)
        row.addWidget(self.following)
        row.addStretch()
        column.addLayout(row)
        self.view = SignalView(everything=True)
        column.addWidget(self.view, 1)
        hint = label("0 秒是刺激开始的时刻。滚轮缩放时间，Ctrl + 滚轮缩放幅度，拖动平移，双击显示整段。"
                     "滤波只改变显示，不改变数据。", 12, MUTED)
        hint.setWordWrap(True)
        column.addWidget(hint)
        self.wave_session.currentIndexChanged.connect(self.list_executions)
        self.execution.currentIndexChanged.connect(self.show_execution)

    def build_decode(self, column):
        row = QHBoxLayout()
        row.setSpacing(20)
        side = QWidget()
        side.setFixedWidth(272)
        form = QVBoxLayout(side)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(10)
        self.form = QFormLayout()
        self.form.setHorizontalSpacing(12)
        self.form.setVerticalSpacing(8)
        self.algorithm = QComboBox()
        self.algorithm.setAccessibleName("解码算法")
        self.algorithm.currentIndexChanged.connect(self.list_parameters)
        self.window_s = Seconds(2, .001, "窗长", .25)
        self.step_s = Seconds(.25, .001, "步长", .05)
        self.form.addRow("解码算法", self.algorithm)
        self.form.addRow("窗长", self.window_s)
        self.form.addRow("步长", self.step_s)
        self.fields = []
        form.addLayout(self.form)
        self.run_button = button("重新解码", self.decode, True, "play")
        form.addWidget(self.run_button)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.hide()
        form.addWidget(self.progress)
        self.decode_note = label("", 12, MUTED)
        self.decode_note.setWordWrap(True)
        form.addWidget(self.decode_note)
        form.addStretch()
        row.addWidget(side)
        right = QVBoxLayout()
        right.setSpacing(6)
        self.decode_title = elastic(label("", 13, INK, True))
        right.addWidget(self.decode_title)
        self.comparison = table(["被试", "时间", "原正确率", "新正确率", "原用时", "新用时", "原 ITR", "新 ITR"])
        center_numbers(self.comparison, 2)
        self.comparison.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.comparison.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.comparison.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.comparison.setColumnWidth(1, 100)
        right.addWidget(self.comparison, 1)
        right.addWidget(label("用时从刺激开始到给出判定。ITR 的单位是 bits/min。在同一批数据上反复挑参数会高估正确率，请用新数据验证。", 12, MUTED))
        row.addLayout(right, 1)
        column.addLayout(row)

    # Choosing recordings

    def open(self, root, selected=None, plan=None):
        """Read the recordings under root. selected is a run directory to start with, plan a name."""
        self.cancel()
        self.root = Path(root)
        try:
            self.records = [r for r in recordings(self.root) if r.attempts]
        except OSError as exc:
            self.records = []
            QMessageBox.warning(self, "无法读取目录", str(exc))
        self.cache.clear()
        names = list(dict.fromkeys(r.name for r in self.records))
        chosen = next((r for r in self.records if r.directory == selected), None)
        keep = chosen.name if chosen else plan or self.plan.currentText()
        self.plan.blockSignals(True)
        self.plan.clear()
        self.plan.addItems(names)
        self.plan.setCurrentIndex(max(0, names.index(keep) if keep in names else 0) if names else -1)
        self.plan.setEnabled(bool(names))
        self.plan.blockSignals(False)
        self.pick_plan(selected=chosen)

    def pick_plan(self, _=None, selected=None):
        self.cancel()
        self.results.clear()
        self.used = ""
        name = self.plan.currentText()
        self.shown = [r for r in self.records if r.name == name]
        formal = [r for r in self.shown if r.status == "complete" and not stats.is_test(r)]
        include = {r.directory for r in formal or self.shown}
        if selected is not None:
            include.add(selected.directory)
        self.sessions.blockSignals(True)
        self.sessions.setRowCount(0)
        for i, r in enumerate(self.shown):
            self.sessions.insertRow(i)
            share = stats.summarize(self.trials(r)).accuracy
            texts = [person(r), r.date[5:16], percent(share) if share is not None else "不解码"]
            if r.status != "complete":
                texts[2] = STATUS.get(r.status, "未知")
            for column, text in enumerate(texts):
                cell = QTableWidgetItem(text)
                cell.setToolTip(f"{r.date}  被试 {r.subject}  {STATUS.get(r.status, '未知')}\n{r.directory}")
                if column == 0:
                    cell.setFlags(cell.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    cell.setCheckState(Qt.CheckState.Checked if r.directory in include else Qt.CheckState.Unchecked)
                self.sessions.setItem(i, column, cell)
        self.sessions.blockSignals(False)
        self.wave_session.blockSignals(True)
        self.wave_session.clear()
        for r in self.shown:
            self.wave_session.addItem(f"{person(r)}  ·  {r.date[5:16]}")
        self.wave_session.blockSignals(False)
        row = self.shown.index(selected) if selected is not None else 0
        if self.shown:
            self.sessions.setCurrentCell(row, 0)
            self.wave_session.setCurrentIndex(row)
        self.list_algorithms()
        self.checked_changed()
        self.list_executions()

    def trials(self, record):
        if record.directory not in self.cache:
            try:
                self.cache[record.directory] = stats.trials(record, self.registry)
            except ERRORS:
                self.cache[record.directory] = []
        return self.cache[record.directory]

    @property
    def checked(self):
        return [r for i, r in enumerate(self.shown)
                if self.sessions.item(i, 0) and self.sessions.item(i, 0).checkState() == Qt.CheckState.Checked]

    def check_all(self, on):
        self.sessions.blockSignals(True)
        for i in range(self.sessions.rowCount()):
            self.sessions.item(i, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.sessions.blockSignals(False)
        self.checked_changed()

    def checked_changed(self, _=None):
        chosen = self.checked
        self.chosen.setText(f"统计勾选的 {len(chosen)} 场，共 {len(self.shown)} 场" if self.shown else
                            "还没有实验记录。试跑或完成一次实验后再来查看")
        self.items = [t for r in chosen for t in self.trials(r)]
        self.list_targets()
        self.show_tab(self.pages.currentIndex())

    def pick_session(self, row, *_):
        if 0 <= row < self.wave_session.count():
            self.wave_session.setCurrentIndex(row)

    def show_tab(self, index):
        self.pages.setCurrentIndex(index)
        self.tabs[index].setChecked(True)
        if index == ACCURACY:
            self.show_accuracy()
        elif index == SPECTRUM:
            self.compute_spectrum()
        elif index == DECODE:
            self.show_comparison()
        self.offer_export()

    def offer_export(self):
        self.exportable.emit({ACCURACY: bool(self.items), SPECTRUM: self.spectrum is not None,
                              WAVES: False, DECODE: bool(self.results)}[self.pages.currentIndex()])

    # Accuracy

    def show_accuracy(self):
        s = stats.summarize(self.items)
        self.facts["accuracy"].setText(percent(s.accuracy))
        self.facts["trials"].setText(str(s.trials))
        self.facts["seconds"].setText(decimal(s.seconds, " s"))
        self.facts["itr"].setText(decimal(s.itr, " bits/min"))
        self.scored.setCurrentIndex(s.accuracy is None)
        self.unscored.setText(UNSCORED if self.items else "请在左侧勾选要统计的记录" if self.shown else "还没有实验记录")
        self.people.setRowCount(0)
        if s.accuracy is None:
            return
        rows = []
        for name, group in stats.by_subject(self.items).items():
            one = stats.summarize(group)
            rows.append((name, one.accuracy, person_tip(name, one)))
            add_row(self.people, [name, len({t.record.directory for t in group}), one.trials, one.correct, one.wrong,
                                  one.undecided, percent(one.accuracy), decimal(one.seconds, " s"), decimal(one.itr)], 1)
        self.bars.set_data(rows, s.accuracy)
        self.matrix.set_data(*stats.confusion(self.items))

    # Spectrum

    def list_targets(self):
        """Keep the chosen target and electrode while recordings are added or removed."""
        found = {}
        for t in self.items:
            if t.target != "—":
                found.setdefault(t.target, t.row.get("target_hz"))
        order = sorted(found, key=lambda name: (found[name] is None, found[name] or 0, name))
        channels = ()
        try:
            channels = stats.signal_info(self.items[0].record).channels if self.items else ()
        except ERRORS:
            pass
        for control, entries in ((self.target, [*((n, n) for n in order), ("全部试次", EVERY)]),
                                 (self.electrode, [("全部通道平均", None), *((n, n) for n in channels)])):
            if [control.itemText(i) for i in range(control.count())] == [name for name, _ in entries]:
                continue
            keep = control.currentText()
            control.blockSignals(True)
            control.clear()
            for name, data in entries:
                control.addItem(name, data)
            control.setCurrentIndex(max(0, control.findText(keep)))
            control.blockSignals(False)

    def compute_spectrum(self, _=None):
        if self.pages.currentIndex() != SPECTRUM:
            self.spectrum = None
            return
        target = self.target.currentData()
        items = [t for t in self.items if target in (EVERY, t.target)]
        hz = items[0].row.get("target_hz") if items and target != EVERY else None
        self.average.setVisible(hz is not None)
        try:
            self.spectrum = stats.spectrum(items, hz, average=hz is not None and self.average.isChecked())
            self.spectrum_records = len({t.record.directory for t in items})
            self.spectrum_trials = len(items)
        except ERRORS as exc:
            self.spectrum = None
            self.curve.clear(str(exc))
            self.curve_note.clear()
        self.offer_export()
        self.draw_spectrum()

    def draw_spectrum(self, _=None):
        s = self.spectrum
        if s is None:
            return
        low, high = self.from_hz.value(), self.to_hz.value()
        if high <= low:
            self.curve.clear("频率上限应高于下限")
            return
        name = self.electrode.currentData()
        if name is not None and name not in s.channels:
            self.curve.clear(f"这个目标的试次没有通道 {name}")
            self.curve_note.clear()
            return
        index = None if name is None else s.channels.index(name)
        lines = []
        for f, ratios in s.lines:
            ratio = ratios[-1 if index is None else index]
            lines.append((f, f"{f:g} Hz" + (f"  {ratio:.1f} dB" if ratio is not None else "")))
        self.curve.set_data(s.frequencies, s.amplitude(index), lines, s.unit, low, high)
        note = f"{self.spectrum_records} 场记录，{self.spectrum_trials} 个试次，每段{'只取前' if s.shortened else ''} {s.seconds:.2f} s，分辨率 {1 / s.seconds:.2f} Hz。"
        if lines:
            note += "蓝色竖条是刺激频率及其倍频，dB 是它与两侧频率相比的信噪比，越高响应越明显。"
        self.curve_note.setText(note)

    # Waveforms

    def list_executions(self, _=None):
        row = self.wave_session.currentIndex()
        self.execution.blockSignals(True)
        self.execution.clear()
        self.wave_rows, self.wave_record, problem = [], None, "没有可以查看的信号"
        if 0 <= row < len(self.shown):
            self.sessions.setCurrentCell(row, 0)
            record = self.shown[row]
            try:
                record.inspect_signal()
                self.wave_record = record
                self.wave_rows = [r for r in record.attempts if r["end"] > r["start"]]
            except ERRORS as exc:
                problem = f"无法读取信号 · {exc}"
        results = {t.row["execution"]: t for t in self.trials(self.wave_record)} if self.wave_record else {}
        for r in self.wave_rows:
            text = f"{r['execution']}"
            if target_text(r) != "—":
                text += f"  ·  目标 {target_text(r)}"
            t = results.get(r["execution"])
            text += f"  ·  {stats.RESULTS[t.outcome]}" if t and t.outcome else \
                "" if t else f"  ·  {STATUS.get(str(r.get('status')), '未知') if not r.get('invalid') else '无效'}"
            self.execution.addItem(text)
        self.execution.blockSignals(False)
        self.view.set_channels(self.wave_record.channels if self.wave_record else ())
        if self.wave_rows:
            self.show_execution()
        else:
            self.view.show_nothing(problem)
            self.previous.setEnabled(False)
            self.following.setEnabled(False)

    def step_execution(self, by):
        self.execution.setCurrentIndex(self.execution.currentIndex() + by)

    def show_execution(self, _=None):
        i = self.execution.currentIndex()
        if 0 <= i < len(self.wave_rows):
            self.previous.setEnabled(i > 0)
            self.following.setEnabled(i + 1 < len(self.wave_rows))
            self.view.show_execution(self.wave_record, self.wave_rows[i])

    # Decoding again

    def list_algorithms(self):
        """Offer what can name a target of these recordings, starting from the settings used in the experiment."""
        plan, frequencies = {}, ()
        if self.shown:
            plan = self.shown[0].plan
            frequencies = (self.shown[0].snapshot.get("signal") or {}).get("frequencies") or ()
        self.algorithm.blockSignals(True)
        self.algorithm.clear()
        for (kind, key), spec in self.registry.entries.items():
            if kind == "algorithms" and spec.get("output") != "channels" and (
                    frequencies or not spec.get("requires_frequencies")):
                self.algorithm.addItem(spec["name"], key)
        saved = plan.get("algorithm") or {}
        self.algorithm.setCurrentIndex(max(0, self.algorithm.findData(saved.get("id"))) if self.algorithm.count() else -1)
        self.algorithm.blockSignals(False)
        for box, key in ((self.window_s, "window_s"), (self.step_s, "step_s")):
            if isinstance(plan.get(key), (int, float)):
                box.setValue(plan[key])
        self.saved = saved
        self.list_parameters()

    def list_parameters(self, _=None):
        for field in self.fields:
            self.form.removeRow(field)
        self.fields = []
        key = self.algorithm.currentData()
        if key is not None:
            for name, field in self.registry.entries["algorithms", key].get("parameters", {}).items():
                editor = FieldEditor(name, field, ROOT / "algorithms" / key)
                value = (self.saved.get("config") or {}).get(name) if self.saved.get("id") == key else None
                if value is not None:
                    editor.set_value(value)
                if field["type"] == "bool":
                    self.form.addRow(editor)
                else:
                    self.form.addRow(editor.name, editor)
                self.fields.append(editor)
        self.show_comparison()

    @property
    def busy(self):
        return self.job is not None

    def decode(self):
        if self.busy:
            self.stop.set()
            self.run_button.setEnabled(False)
            return
        for field in self.fields:
            field.commit()
            if field.error:
                self.note(field.error, True)
                return
        key = self.algorithm.currentData()
        # Settings that the module does not declare stay as they were in the experiment.
        config = deepcopy(self.saved.get("config") or {}) if self.saved.get("id") == key else {}
        entry = dict(id=key, config={**config, **{field.control.objectName(): field.value for field in self.fields}})
        window, step, records = self.window_s.value(), self.step_s.value(), self.checked
        self.results.clear()
        self.failures = []
        self.used = "，".join([self.algorithm.currentText(), f"窗长 {window:g} s", f"步长 {step:g} s",
                               *(f"{f.name} {f.value}" for f in self.fields)])
        self.done = 0
        self.stop = stop = Event()

        def tick():
            if stop.is_set():
                raise Cancelled
            self.done += 1

        def work():
            for record in records:
                try:
                    self.results[record.directory] = stats.decode(record, entry, window, step, self.registry, tick)
                except Cancelled:
                    return
                except Exception as exc:  # a student's module can raise anything
                    self.failures.append(f"被试 {person(record)}：{exc}")

        self.progress.setRange(0, max(1, sum(len(stats.valid_rows(r)) for r in records)))
        self.progress.setValue(0)
        self.worker = self.worker or ThreadPoolExecutor(max_workers=1)
        self.job = self.worker.submit(work)
        self.timer.start()
        self.show_comparison()

    def poll(self):
        self.progress.setValue(self.done)
        if self.job.done():
            job, self.job = self.job, None
            self.timer.stop()
            stopped = self.stop.is_set()
            self.show_comparison()
            try:
                job.result()
            except Exception as exc:
                self.failures.append(str(exc))
            if self.failures:
                self.note("\n".join(self.failures[:4]), True)
            elif stopped:
                self.note("已停止，只列出已经算完的记录。")
            self.offer_export()

    def cancel(self):
        """Stop work in progress. The page is about to show something else or close."""
        self.stop.set()
        if self.job is not None:
            self.timer.stop()
            self.job.result()
            self.job = None

    def close_worker(self):
        self.cancel()
        if self.worker:
            self.worker.shutdown()
            self.worker = None

    def note(self, text, error=False):
        self.decode_note.setText(text)
        self.decode_note.setStyleSheet(f"font-size:12px;color:{RED if error else MUTED};")

    def decoded(self, record):
        rows, ends = self.results[record.directory]
        return stats.trials(record, self.registry, rows, ends)

    def show_comparison(self):
        chosen = self.checked
        possible = self.algorithm.count() > 0
        for control in (self.algorithm, self.window_s, self.step_s, *self.fields):
            control.setEnabled(possible and not self.busy)
        self.sessions.setEnabled(not self.busy)
        self.plan.setEnabled(bool(self.records) and not self.busy)
        self.run_button.setText(" 停止" if self.busy else f" 重新解码 {len(chosen)} 场")
        self.run_button.setIcon(icon("stop" if self.busy else "play", "white"))
        self.run_button.setEnabled(possible and bool(chosen))
        self.progress.setVisible(self.busy)
        self.note("用保存的信号重新计算，结果只显示在这里，不改动原始记录。" if possible else
                  "这些记录没有刺激频率，现有的算法都需要频率，无法重新解码。")
        self.decode_title.setText(f"新结果：{self.used}" if self.used else "原结果与新结果")
        self.comparison.setRowCount(0)
        before, after, complete = [], [], bool(chosen)
        for r in chosen:
            old = self.trials(r)
            before += old
            new = None
            if r.directory in self.results and not self.busy:
                new = self.decoded(r)
                after += new
            else:
                complete = False
            self.compare(person(r), r.date[5:16], old, new)
        if len(chosen) > 1:
            self.compare("合计", "", before, after if complete else None, True)

    def compare(self, name, date, old, new, bold=False):
        old = stats.summarize(old)
        new = stats.summarize(new) if new is not None else None
        texts = [name, date]
        for show, key in ((percent, "accuracy"), (lambda v: decimal(v, " s"), "seconds"), (decimal, "itr")):
            texts += [show(getattr(old, key)), show(getattr(new, key)) if new else "—"]
        add_row(self.comparison, texts, 2, bold)

    # Export

    def export(self):
        """Save what the current page shows. Two tables get two files next to each other."""
        index = self.pages.currentIndex()
        name = self.plan.currentText()
        if index == SPECTRUM:
            tables = {f"{name}-频谱": self.spectrum_table()}
        elif index == DECODE:
            items = [t for r in self.checked if r.directory in self.results for t in self.decoded(r)]
            tables = {f"{name}-重新解码-试次": stats.trial_table(items), f"{name}-重新解码-汇总": stats.subject_table(items)}
        else:
            tables = {f"{name}-试次": stats.trial_table(self.items), f"{name}-汇总": stats.subject_table(self.items)}
        for sign in '\\/:*?"<>|':
            tables = {key.replace(sign, "_"): value for key, value in tables.items()}
        folder = QFileDialog.getExistingDirectory(self, "导出到文件夹：" + "、".join(f"{key}.csv" for key in tables), str(self.root))
        if not folder:
            return []
        paths = [Path(folder) / f"{key}.csv" for key in tables]
        existing = [p.name for p in paths if p.exists()]
        if existing and QMessageBox.question(self, "覆盖已有文件？", "\n".join(existing)) != QMessageBox.StandardButton.Yes:
            return []
        try:
            for path, content in zip(paths, tables.values()):
                stats.write_csv(path, *content)
        except OSError as exc:
            QMessageBox.warning(self, "无法导出", f"{exc}\n如果文件正在 Excel 中打开，请先关闭。")
            return []
        return paths

    def spectrum_table(self):
        s = self.spectrum
        head = ["目标", "频率_Hz", "全部通道平均", *s.channels]
        mean = s.amplitude()
        each = [s.amplitude(i) for i in range(len(s.channels))]
        return head, [[self.target.currentText(), round(float(f), 4), float(f"{mean[i]:.6g}"), *(float(f"{y[i]:.6g}") for y in each)]
                      for i, f in enumerate(s.frequencies)]
