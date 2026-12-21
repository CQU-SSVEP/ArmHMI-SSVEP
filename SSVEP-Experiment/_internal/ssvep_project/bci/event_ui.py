"""Offline marker editor and a non-modal view of bounded session statistics."""
from time import perf_counter

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
    QMessageBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .markers import AUTOMATIC, validate_markers
from .style import INK, MUTED, button, label


def table(columns):
    view = QTableWidget(0, len(columns))
    view.setHorizontalHeaderLabels(columns)
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(32)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    view.setShowGrid(False)
    view.setAlternatingRowColors(True)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    return view


class MarkerEditor(QDialog):
    def __init__(self, markers, parent=None):
        super().__init__(parent)
        self.setWindowTitle("事件标记")
        self.resize(592, 554)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        layout.addWidget(label("事件标记", 16, INK, True))
        layout.addWidget(label("双击编辑，编码留空即停用。自定义事件可在运行时从“更多 → 添加标记”记录。", 13, MUTED))
        self.rows = table(["事件名", "编码", "含义"])
        self.rows.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.rows.setColumnWidth(1, 92)
        layout.addWidget(self.rows)
        for name in dict.fromkeys([*AUTOMATIC, *markers]):
            item = markers.get(name, {})
            self.add(name, str(item.get("code", "")), item.get("label", AUTOMATIC.get(name, "")))
        actions = QHBoxLayout()
        actions.addWidget(button("自定义事件", self.custom, symbol="plus"))
        actions.addStretch()
        actions.addWidget(button("取消", self.reject))
        actions.addWidget(button("应用", self.apply, True))
        layout.addLayout(actions)

    def add(self, name, code, meaning):
        row = self.rows.rowCount()
        self.rows.insertRow(row)
        for col, text in enumerate((name, code, meaning)):
            cell = QTableWidgetItem(text)
            if col == 0 and name in AUTOMATIC:
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.rows.setItem(row, col, cell)

    def custom(self):
        self.add("", "", "")
        cell = self.rows.item(self.rows.rowCount()-1, 0)
        self.rows.setCurrentItem(cell)
        self.rows.editItem(cell)

    def apply(self):
        result = {}
        try:
            for row in range(self.rows.rowCount()):
                name, code, meaning = (self.rows.item(row, col).text().strip() for col in range(3))
                if not code:
                    continue
                if not code.isdecimal():
                    raise ValueError(f"第 {row+1} 行的编码应为非负整数")
                if name in result or (row >= len(AUTOMATIC) and name in AUTOMATIC):
                    raise ValueError(f"事件名 {name} 重复")
                result[name] = dict(code=int(code), label=meaning)
            validate_markers(result)
        except ValueError as exc:
            QMessageBox.warning(self, "请检查编码表", str(exc))
            return
        self.markers = result
        self.accept()


class RunMonitor(QDialog):
    def __init__(self, session, parent):
        super().__init__(parent)
        self.session = session
        self.setWindowTitle("运行监测")
        self.resize(756, 550)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        header = QHBoxLayout()
        header.addWidget(label("运行监测", 16, INK, True))
        header.addStretch()
        clock = "加速回放" if session.performance.clock == "fast" else "原速回放"
        header.addWidget(label(f"{clock}   ·   步长 {session.performance.budget_ms:g} ms", 13, MUTED))
        layout.addLayout(header)
        panel = QFrame()
        panel.setObjectName("panel")
        grid = QGridLayout(panel)
        grid.setContentsMargins(16, 12, 16, 12)
        self.metrics = []
        for col, title in enumerate(("推理", "提交至接收", "提交至反馈预览")):
            grid.addWidget(label(title + "  /  ms", 13, MUTED), 0, col)
            self.metrics.append(label("", 15, INK, True))
            grid.addWidget(self.metrics[-1], 1, col)
        layout.addWidget(panel)
        self.status = label("")
        layout.addWidget(self.status)
        self.delays = label("", 13, MUTED)
        layout.addWidget(self.delays)
        self.heading = label("", 15, INK, True)
        layout.addWidget(self.heading)
        self.events = table(["执行号", "采样点", "编码", "含义", "值", "来源"])
        for col, width in ((0, 76), (1, 106), (2, 66), (5, 84)):
            self.events.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.events.setColumnWidth(col, width)
        self.events.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.events)
        layout.addWidget(label("仅软件计时。超步长指从提交到接收超过一个步长，含线程和界面等待。", 13, MUTED))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.last_seq = None

    def showEvent(self, event):
        self.timer.start(400)
        self.refresh()

    def hideEvent(self, event):
        self.timer.stop()

    def refresh(self):
        s = self.session
        perf = s.performance
        for widget, metric in zip(self.metrics, (perf.inference, perf.turnaround, perf.feedback)):
            numbers = metric.report()
            widget.setText(f"平均 {numbers['mean_ms']:.1f}   峰值 {numbers['max_ms']:.1f}"
                           if metric.count else "—")
        pending = f"   ·   等待 {(perf_counter()-s.submitted)*1000:.0f} ms" if s.pending else ""
        self.status.setText(f"积压 {perf.backlog} 窗   ·   峰值 {perf.peak_backlog} 窗   ·   "
                            f"超步长 {perf.over_budget} 次   ·   迟到 {perf.late} 次{pending}")
        self.delays.setText(f"提交时最大信号滞后 {perf.dispatch_lag.peak:.1f} ms   ·   "
                            f"反馈超步长 {perf.feedback_over_budget} 次")
        self.heading.setText(f"最近标记   ·   本次 {s.marker_count}   ·   原记录 {s.source_marker_count}")
        if s.recent_markers and self.last_seq != s.recent_markers[-1]["seq"]:
            self.last_seq = s.recent_markers[-1]["seq"]
            self.events.setRowCount(len(s.recent_markers))
            for row, event in enumerate(reversed(s.recent_markers)):
                origin = "原记录" if event["origin"] == "recording" else "本次"
                detail = event.get("value")
                cells = (event["execution"], event["sample"], event["code"], event["label"],
                         "—" if detail is None else detail, origin)
                for col, value in enumerate(cells):
                    cell = QTableWidgetItem(str(value))
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    cell.setToolTip(f"{event['name']}   ·   {event['elapsed_s']:.3f} s   ·   {value}")
                    self.events.setItem(row, col, cell)
        if s.done:
            self.timer.stop()
