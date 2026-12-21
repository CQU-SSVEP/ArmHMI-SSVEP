"""The first screen: plans to open, this computer's devices and the latest experiments. Read only."""
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLineEdit, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .storage.history import STATUS
from .style import INK, MUTED, RED, button, divider, elastic, label, link, panel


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


class HomePage(QWidget):
    open_requested = Signal(str)
    new_requested = Signal()
    browse_requested = Signal()
    history_requested = Signal()
    devices_requested = Signal()

    def __init__(self):
        super().__init__()
        self.paths = []
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 6, 6, 6)
        row.setSpacing(6)

        box, _, head, body = panel("实验方案")
        head.addStretch()
        head.addWidget(link("新建方案…", self.new_requested.emit))
        head.addWidget(link("打开其他方案…", self.browse_requested.emit))
        self.plans = table(["名称", "范式", "试次", "解码算法", "位置", "修改时间"])
        header = self.plans.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 120), (2, 96), (3, 110), (4, 72), (5, 132)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.plans.setColumnWidth(column, width)
        self.plans.cellDoubleClicked.connect(lambda r, _: self.open_row(r))
        self.plans.itemSelectionChanged.connect(self.selection_changed)
        body.addWidget(self.plans, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(9, 7, 9, 8)
        hint = elastic(label("双击或选中后打开。方案就是一个 JSON 文件，也可以用文本编辑器或 AI 直接修改。", 12, MUTED))
        foot.addWidget(hint, 1)
        self.open_button = button("打开方案", lambda: self.open_row(self.plans.currentRow()), True)
        self.open_button.setEnabled(False)
        foot.addWidget(self.open_button)
        body.addLayout(foot)
        row.addWidget(box, 1)

        side = QVBoxLayout()
        side.setSpacing(6)
        box, _, head, body = panel("本机设备")
        head.addStretch()
        head.addWidget(link("设置…", self.devices_requested.emit))
        self.devices = QFormLayout()
        self.devices.setContentsMargins(12, 10, 12, 10)
        self.devices.setHorizontalSpacing(16)
        self.devices.setVerticalSpacing(7)
        body.addLayout(self.devices)
        box.setFixedWidth(372)
        side.addWidget(box)
        box, _, head, body = panel("最近实验")
        head.addStretch()
        head.addWidget(link("全部记录…", self.history_requested.emit))
        self.records = table(["时间", "方案", "被试", "结果"])
        self.records.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.records.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.records.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 88), (2, 64), (3, 92)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.records.setColumnWidth(column, width)
        self.records.cellDoubleClicked.connect(lambda *_: self.history_requested.emit())
        body.addWidget(self.records, 1)
        box.setFixedWidth(372)
        side.addWidget(box, 1)
        row.addLayout(side)

    def open_row(self, row):
        if 0 <= row < len(self.paths):
            self.open_requested.emit(self.paths[row])

    def selection_changed(self):
        self.open_button.setEnabled(self.plans.currentRow() >= 0 and bool(self.plans.selectedItems()))

    def set_plans(self, rows):
        """rows: (path, name, paradigm, trials, algorithm, place, modified, problem)."""
        self.plans.setRowCount(0)
        self.paths = []
        for path, *values, problem in rows:
            number = len(self.paths)
            fill(self.plans, number, values, problem or path)
            if problem:
                for column in range(self.plans.columnCount()):
                    self.plans.item(number, column).setForeground(Qt.GlobalColor.darkRed)
            self.paths.append(path)
        self.selection_changed()

    def select_plan(self, path):
        if path in self.paths:
            self.plans.selectRow(self.paths.index(path))

    def set_devices(self, rows):
        while self.devices.rowCount():
            self.devices.removeRow(0)
        for name, value, warn in rows:
            text = label(value, 13, RED if warn else INK)
            text.setWordWrap(True)
            self.devices.addRow(label(name, 13, MUTED), text)

    def set_records(self, recordings):
        self.records.setRowCount(0)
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


def modified(path):
    try:
        return datetime.fromtimestamp(Path(path).stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return "—"


class NewPlanDialog(QDialog):
    """Copy a template under a new name. The copy is an ordinary JSON file in the plan library."""

    def __init__(self, templates, parent=None):
        super().__init__(parent)
        self.setWindowTitle("新建方案")
        self.setMinimumWidth(440)
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(12)
        main.addWidget(label("新建方案", 16, INK, True))
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.template = QComboBox()
        for name, path in templates:
            self.template.addItem(name, path)
        self.name = QLineEdit()
        self.name.setPlaceholderText("例如 SSVEP 四目标 · 预实验")
        form.addRow("从模板开始", self.template)
        form.addRow("方案名称", self.name)
        main.addLayout(form)
        note = label("新方案保存为方案库中的 JSON 文件。之后可在方案页修改，也可以直接编辑这个文件。", 12, MUTED)
        note.setWordWrap(True)
        main.addWidget(note)
        main.addWidget(divider())
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button("创建", self.accept, True))
        main.addLayout(footer)
        self.name.setFocus()
