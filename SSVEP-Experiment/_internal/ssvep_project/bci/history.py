"""Read-only history browser. Opening a recording never runs its modules."""
import json
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QSizePolicy, QSpinBox, QStackedWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .event_ui import table
from .storage.history import EventLog, STATUS, read_object, recordings
from .stimuli import target_text
from .style import BLUE, CENTER, GRID, INK, LINE, MUTED, button, label
from .values import compact

PAGE = 100
ERRORS = (RuntimeError, OverflowError, ValueError, TypeError, KeyError, IndexError, OSError, AttributeError)
CATEGORIES = [("prediction", "预测窗口"), ("markers", "事件标记"), ("feedback", "反馈"), ("all", "全部事件")]
NAMES = {"marker": "本次标记", "source_marker": "原记录标记", "annotation": "备注",
         "prediction": "预测", "feedback": "反馈", "late_prediction": "迟到结果",
         "trial_start": "执行开始", "trial_end": "执行结束", "prediction_error": "推理失败",
         "pause": "暂停", "resume": "恢复", "redo": "重做", "skip": "跳过", "invalid": "无效",
         "phase": "阶段", "component": "组件", "rating": "评分"}


def fill(view, headers, rows, stretch):
    view.blockSignals(True)
    view.setEditTriggers(view.EditTrigger.NoEditTriggers)
    view.horizontalHeader().setMinimumSectionSize(68)
    view.setStyleSheet("QTableWidget::item { padding: 0 10px; }")
    view.setCurrentCell(-1, -1)
    view.clearContents()
    view.setColumnCount(len(headers))
    view.setHorizontalHeaderLabels(headers)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    view.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    view.setRowCount(len(rows))
    for r, data in enumerate(rows):
        for c, value in enumerate(data):
            text = str(value) if value is not None else "—"
            cell = QTableWidgetItem(text[:60] + "…" if len(text) > 60 else text)
            cell.setTextAlignment(CENTER)
            cell.setToolTip(text)
            view.setItem(r, c, cell)
    if rows:
        view.setCurrentCell(0, 0)
        view.scrollToTop()
    view.blockSignals(False)


def details(parent, title, data):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(680, 540)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(22, 20, 22, 18)
    layout.addWidget(label(title, 15, INK, True))
    content = QPlainTextEdit()
    content.setReadOnly(True)
    content.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))
    layout.addWidget(content)
    layout.addWidget(button("完成", dialog.accept, True), 0, Qt.AlignmentFlag.AlignRight)
    dialog.exec()
    dialog.deleteLater()


def span(row, event):
    if "start" in event and "end" in event:
        return f"[{row['start'] + event['start']}, {row['start'] + event['end']})"
    return "—"


def event_cells(row, kind, i, e):
    stamp = f"{e.get('elapsed_s', 0):.3f} s"
    if kind == "prediction":
        return [i, span(row, e), stamp, compact(e.get("value")), compact(e.get("score")),
                compact(e.get("decision")), e.get("inference_ms")]
    if kind == "markers":
        return [e.get("sample"), stamp, e.get("code"), e.get("label") or e.get("name"),
                compact(e.get("value")), NAMES[e["event"]], e.get("source_execution")]
    if kind == "feedback":
        end = e.get("window_end")
        result = e.get("payload") or {}
        return [e.get("sample"), stamp, row["start"] + end if end is not None else None,
                e.get("module"), e.get("error") or result.get("text") or result.get("kind"), e.get("status")]
    return [e.get("seq", i), e.get("sample"), stamp, NAMES.get(e["event"], e["event"]),
            e.get("label") or e.get("module") or e.get("phase") or e.get("error") or
            e.get("status") or compact(e.get("value"))]


class Plot(QWidget):
    """Display a bounded signal segment or sampled prediction series."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(88)
        self.values = []
        self.empty = ""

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


class History(QDialog):
    def __init__(self, root, parent=None, selected=None):
        super().__init__(parent)
        self.setWindowTitle("实验记录")
        screen = self.screen().availableGeometry()
        self.resize(min(1110, screen.width()-32), min(774, screen.height()-48))
        self.root = Path(root)
        self.draft = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 16, 22, 16)
        layout.setSpacing(10)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages)
        self.build_list(self.page())
        self.build_review(self.page())
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)
        self.query.returnPressed.connect(self.open_run)
        self.refresh()
        if selected:
            for i, record in enumerate(self.visible):
                if record.directory == selected:
                    self.sessions.setCurrentCell(i, 0)
                    self.open_run()
                    break

    def page(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.pages.addWidget(widget)
        return layout

    def build_list(self, layout):
        header = QHBoxLayout()
        header.addWidget(label("实验记录", 16, INK, True))
        self.count = label("", 13, MUTED)
        header.addWidget(self.count)
        header.addStretch()
        header.addWidget(button("选择目录", self.choose, symbol="folder"))
        header.addWidget(button("刷新", self.refresh))
        layout.addLayout(header)
        filters = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("搜索方案、被试、日期、算法或记录编号")
        self.query.setClearButtonEnabled(True)
        filters.addWidget(self.query, 1)
        self.state = QComboBox()
        self.state.addItem("全部状态", None)
        for key in ("complete", "stopped", "failed", "incomplete"):
            self.state.addItem(STATUS[key], key)
        filters.addWidget(self.state)
        layout.addLayout(filters)
        self.sessions = table([])
        self.sessions.verticalHeader().setDefaultSectionSize(40)
        self.sessions.doubleClicked.connect(self.open_run)
        self.sessions.itemSelectionChanged.connect(self.select_run)
        layout.addWidget(self.sessions, 1)
        self.query.textChanged.connect(self.filter_runs)
        self.state.currentIndexChanged.connect(self.filter_runs)
        footer = QHBoxLayout()
        self.hint = label("", 13, MUTED)
        self.hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.hint, 1)
        self.folder = button("打开目录", self.open_folder)
        footer.addWidget(self.folder)
        self.review = button("查看记录", self.open_run, True)
        footer.addWidget(self.review)
        layout.addLayout(footer)

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "选择记录根目录或单次记录", str(self.root))
        if folder:
            self.root = Path(folder)
            self.query.clear()
            self.state.setCurrentIndex(0)
            self.refresh()

    def refresh(self):
        try:
            self.runs = recordings(self.root)
        except OSError as exc:
            self.runs = []
            QMessageBox.warning(self, "无法读取目录", str(exc))
        self.filter_runs()

    def filter_runs(self):
        self.visible = [r for r in self.runs if r.matches(self.query.text(), self.state.currentData())]
        rows = []
        for r in self.visible:
            info = r.summary
            rows.append([r.date or "—", r.subject, r.name, r.algorithm, STATUS.get(r.status, "未知"),
                         f"{info.get('valid_trials', '—')} / {info.get('planned', '—')}",
                         info.get("windows"), r.snapshot.get("version")])
        fill(self.sessions, ["记录时间", "被试", "实验方案", "算法", "状态", "有效 / 计划", "预测窗", "平台"], rows, 2)
        self.count.setText(f"  {len(rows)} / {len(self.runs)} 场")
        self.select_run()

    def select_run(self):
        i = self.sessions.currentRow()
        enabled = 0 <= i < len(self.visible)
        self.review.setEnabled(enabled)
        self.folder.setEnabled(enabled)
        if enabled:
            record = self.visible[i]
            self.hint.setText(" · ".join(record.issues) or record.directory.name)
            self.hint.setToolTip(str(record.directory))
        else:
            self.hint.setText("没有匹配的记录" if self.runs else "暂无记录。可选择其他输出目录或单次记录目录。")
            self.hint.setToolTip(str(self.root))

    def open_folder(self):
        record = self.visible[self.sessions.currentRow()]
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(record.directory)))

    def build_review(self, layout):
        header = QHBoxLayout()
        header.addWidget(button("返回列表", lambda: self.pages.setCurrentIndex(0)))
        self.title = label("", 15, INK, True)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.title, 1)
        header.addWidget(button("运行信息", self.show_info))
        header.addWidget(button("打开目录", self.open_folder, symbol="folder"))
        layout.addLayout(header)
        self.meta = label("", 13, MUTED)
        self.meta.setWordWrap(True)
        layout.addWidget(self.meta)
        self.attempts = table([])
        self.attempts.setMinimumHeight(88)
        self.attempts.itemSelectionChanged.connect(self.select_attempt)
        layout.addWidget(self.attempts, 5)
        actions = QHBoxLayout()
        self.category = QComboBox()
        self.category.currentIndexChanged.connect(self.first_page)
        actions.addWidget(self.category)
        self.pager = QSpinBox()
        self.pager.setPrefix("页 ")
        self.pager.valueChanged.connect(self.show_events)
        actions.addWidget(self.pager)
        actions.addStretch()
        self.event_info = button("事件详情", self.show_event)
        actions.addWidget(self.event_info)
        layout.addLayout(actions)
        self.events = table([])
        self.events.setMinimumHeight(88)
        self.events.itemSelectionChanged.connect(self.draw)
        self.events.doubleClicked.connect(self.show_event)
        layout.addWidget(self.events, 6)
        graph = QHBoxLayout()
        self.channel = QComboBox()
        self.channel.currentIndexChanged.connect(self.draw)
        graph.addWidget(self.channel)
        self.interval = label("", 13, MUTED)
        self.interval.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        graph.addWidget(self.interval, 1)
        graph.addWidget(button("整段波形", self.overview))
        layout.addLayout(graph)
        self.plot = Plot()
        layout.addWidget(self.plot, 5)
        footer = QHBoxLayout()
        self.message = label("", 13, MUTED)
        self.message.setWordWrap(True)
        footer.addWidget(self.message, 1)
        self.raw = button("仅载入信号", lambda: self.prepare(True))
        self.replay = button("载入回放", lambda: self.prepare(False), True)
        self.replay.setToolTip("将所选执行和原方案载入控制台。开始后另存新记录。")
        footer.addWidget(self.raw)
        footer.addWidget(self.replay)
        layout.addLayout(footer)

    def open_run(self):
        if self.sessions.currentRow() < 0:
            return
        self.record = r = self.visible[self.sessions.currentRow()]
        self.title.setText(str(r.name))
        self.title.setToolTip(str(r.directory))
        self.log = None
        self.signal = False
        notes = list(r.issues)
        try:
            self.log = EventLog(r.directory)
            if self.log.bad_lines:
                notes.append(f"跳过 {self.log.bad_lines} 行损坏事件")
        except OSError:
            notes.append("无法读取事件")
        try:
            r.inspect_signal()
            self.signal = True
        except ERRORS as exc:
            notes.append(f"无法载入信号 · {exc}")
        self.notes = "   ".join(notes)
        stats = r.summary
        source_marks = stats.get("source_markers")
        extra = f"  +  {source_marks} 条历史标记" if source_marks else ""
        clock = "加速回放" if r.snapshot.get("clock") == "fast" else "离线回放"
        self.meta.setText(f"{r.date}    ·    {clock}    ·    被试 {r.subject}    ·    {r.algorithm}    ·    "
                          f"{STATUS.get(r.status, '未知')}    ·    有效 {stats.get('valid_trials', '—')} / "
                          f"{stats.get('planned', '—')}    ·    {stats.get('windows', '—')} 窗    ·    "
                          f"{stats.get('feedback', '—')} 次反馈    ·    {stats.get('markers', '—')} 条标记{extra}")
        self.performance = {}
        try:
            self.performance = read_object(r.directory / "performance.json")
            mean = self.performance["inference"]["mean_ms"]
            self.meta.setToolTip(f"推理均值 {mean} ms    ·    超步长 {self.performance['over_budget']} 窗"
                                 f"    ·    峰值积压 {self.performance['peak_backlog']} 窗")
        except ERRORS:
            self.meta.setToolTip("")
        rows = []
        for row in r.attempts:
            state = STATUS.get(str(row.get("status")), "未知") + (" · 无效" if row.get("invalid") else "")
            rows.append([row.get("execution"), row.get("trial"), row.get("attempt"), target_text(row),
                         state, compact(row.get("decision")), row.get("windows"), row.get("fatigue"),
                         f"[{row.get('start')}, {row.get('end')})"])
        fill(self.attempts, ["执行", "试次", "尝试", "目标", "状态", "判定", "窗口", "疲劳评分", "原始样本区间"], rows, 8)
        for col, keys in [(3, ("target_hz", "target")), (7, ("fatigue",))]:
            self.attempts.setColumnHidden(col, not any(key in row for row in r.attempts for key in keys))
        self.pages.setCurrentIndex(1)
        self.select_attempt()

    def select_attempt(self):
        i = self.attempts.currentRow()
        self.row = row = self.record.attempts[i] if i >= 0 else {}
        available = self.signal and bool(row) and row["end"] > row["start"]
        reason = self.record.replay_issue(row) if self.signal else ""
        self.raw.setEnabled(self.signal and not self.record.replay_issue(row, signal_only=True))
        self.replay.setEnabled(self.signal and not reason)
        self.message.setText(self.notes or reason or "选择执行和事件查看波形。载入后需手动开始，结果另存。")
        self.category.blockSignals(True)
        self.category.clear()
        self.trend_index = None
        self.offsets = {}
        for key, name in CATEGORIES:
            offsets = self.log.offsets.get((row.get("execution"), key), ()) if self.log else ()
            self.offsets[key] = offsets
            if offsets:
                self.category.addItem(f"{name}  ·  {len(offsets)}", key)
        self.category.blockSignals(False)
        self.channel.blockSignals(True)
        self.channel.clear()
        if available:
            for index, name in enumerate(self.record.channels):
                self.channel.addItem(f"信号  ·  {name}", index)
        if self.offsets["prediction"]:
            try:
                head = next(self.log.read(self.offsets["prediction"][:1])).get("value")
            except ERRORS:
                head = None
            if isinstance(head, list) and all(isinstance(x, (int, float)) for x in head):
                for j in range(len(head)):
                    self.channel.addItem(f"输出  ·  第 {j+1} 维", -j-1)
            elif isinstance(head, (int, float)):
                self.channel.addItem("输出  ·  预测值", -1)
        self.channel.blockSignals(False)
        self.first_page()

    def first_page(self):
        n = len(self.offsets.get(self.category.currentData(), ()))
        pages = max(1, (n+PAGE-1)//PAGE)
        self.pager.blockSignals(True)
        self.pager.setRange(1, pages)
        self.pager.setValue(1)
        self.pager.setSuffix(f" / {pages}")
        self.pager.setVisible(pages > 1)
        self.pager.blockSignals(False)
        self.show_events()

    def show_events(self):
        key = self.category.currentData()
        start = (self.pager.value()-1) * PAGE
        offsets = self.offsets.get(key, ())[start:start+PAGE]
        headers, stretch = {
            "prediction": (["窗", "输入样本区间", "运行耗时", "预测值", "得分", "判定", "推理 / ms"], 1),
            "markers": (["采样点", "运行耗时", "编码", "事件含义", "值", "来源", "原执行"], 3),
            "feedback": (["采样点", "运行耗时", "输入窗末端", "反馈模块", "预览内容", "状态"], 4),
        }.get(key, (["序号", "采样点", "运行耗时", "事件", "内容"], 4))
        try:
            self.items = list(self.log.read(offsets)) if offsets else []
        except ERRORS:
            self.items = []
            self.message.setText("事件文件已更改或无法读取，请返回列表刷新。")
        rows = [event_cells(self.row, key, start+i, e) for i, e in enumerate(self.items, 1)]
        fill(self.events, headers, rows, stretch)
        self.draw()

    def show_event(self):
        i = self.events.currentRow()
        if i >= 0:
            details(self, "事件详情", self.items[i])

    def overview(self):
        self.events.setCurrentCell(-1, -1)
        if (self.channel.currentData() or 0) < 0:
            self.channel.setCurrentIndex(0)
        self.draw()

    def draw(self):
        plot = self.plot
        i = self.events.currentRow()
        event = self.items[i] if i >= 0 else None
        self.event_info.setEnabled(event is not None)
        r = self.record
        index = self.channel.currentData()
        plot.values, plot.cursor = [], None
        plot.empty = "此执行没有可查看的信号"
        self.interval.setText("")
        try:
            if index is not None and index >= 0:
                left, right, cursor, values = r.waveform(self.row, index, event)
                plot.values = values
                plot.first, plot.last = f"{left/r.rate:.3f} s", f"{right/r.rate:.3f} s"
                if cursor is not None and right > left:
                    plot.cursor = (cursor-left)/(right-left)
                sampled = "   ·   抽样预览" if right - left > len(values) else ""
                self.interval.setText(f"原始样本 [{left}, {right})   ·   {r.rate:g} Hz   ·   {r.unit}{sampled}")
            elif index is not None:
                offsets = self.offsets["prediction"]
                n = len(offsets)
                if index != self.trend_index:
                    positions = np.linspace(0, n - 1, min(n, 2400), dtype=int)
                    for e in self.log.read(offsets[j] for j in positions):
                        value = e["value"]
                        plot.values.append(float(value[-index-1] if isinstance(value, list) else value))
                    self.trend_index, self.trend = index, plot.values
                plot.values = self.trend
                plot.first, plot.last = "第 1 窗", f"第 {n} 窗"
                if event and self.category.currentData() == "prediction":
                    plot.cursor = ((self.pager.value()-1)*PAGE+i) / max(1, len(offsets)-1)
                sampled = "   ·   抽样预览" if n > len(plot.values) else ""
                self.interval.setText(f"本次执行   ·   共 {n} 个预测窗口{sampled}")
            if not np.isfinite(plot.values).all():
                raise ValueError("存在非有限数值")
        except ERRORS as exc:
            plot.values = []
            plot.empty = f"无法显示 · {exc}"
        plot.update()

    def show_info(self):
        r = self.record
        info = {"记录编号": r.directory.name, "状态": STATUS.get(r.status), "错误": r.summary.get("error")}
        if self.performance:
            info["运行性能"] = self.performance
        info["本次执行"] = self.row
        info["方案快照"] = r.snapshot
        details(self, "运行信息", info)

    def prepare(self, signal_only):
        try:
            draft = self.record.replay_plan(self.row, signal_only=signal_only)
            parent = self.parent()
            if parent and not parent.discard_ok():
                return
            if parent:
                parent.load_draft(draft)
            self.draft = draft
            self.accept()
        except ERRORS as exc:
            QMessageBox.warning(self, "无法载入，仍可只查看记录", f"{exc}\n请尝试“仅载入信号”。")
