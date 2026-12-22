"""Dialogs for the plan's lists: trials, preparation steps and simulated signals. Each edits a copy."""
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .components import NAMES, validate_presentation
from .modules import Registry
from .devices.sources import source_kind
from .plans import SAMPLES, SIMULATED_PLAN, read_plan, set_sources, sources, validate
from .style import INK, MUTED, button, divider, label


class Decimal(QDoubleSpinBox):
    """Up to three decimals, shown without trailing zeros."""
    def textFromValue(self, value):
        return super().textFromValue(value).rstrip("0").rstrip(self.locale().decimalPoint())


def decimal(low, high, value, step=.1):
    field = Decimal()
    field.setRange(low, high)
    field.setDecimals(3)
    field.setSingleStep(step)
    field.setValue(value)
    field.lineEdit().setTextMargins(4, 0, 0, 0)
    return field


def whole(low, high, value):
    field = QSpinBox()
    field.setRange(low, high)
    field.setValue(value)
    field.lineEdit().setTextMargins(4, 0, 0, 0)
    return field


def source_name(item):
    if source_kind(item) == "simulated":
        return f"模拟 · {item['channels']} 通道 · {item['duration_s']:g} s"
    return Path(item["file"]).name


class SimulationEditor(QDialog):
    def __init__(self, item, parent):
        super().__init__(parent)
        self.setWindowTitle("模拟信号")
        form = QFormLayout(self)
        form.setSpacing(14)
        self.fields = {}
        for key, name, low, high in (("channels", "通道数", 1, 128), ("rate", "采样率 / Hz", 32, 10000),
                                     ("seed", "随机种子", 0, 2**31 - 1)):
            self.fields[key] = whole(low, high, item[key])
            form.addRow(name, self.fields[key])
        self.fields["duration_s"] = decimal(.001, 3600, item["duration_s"], .5)
        form.addRow("时长 / s", self.fields["duration_s"])
        form.addRow(label("相同参数和试次编号可复现相同波形。", 13, MUTED))
        form.addRow(button("取消", self.reject), button("应用到所选试次", self.accept, True))


class ComponentEditor(QDialog):
    """The ordered steps shown before each trial's target cue. Timing and stimulus fields are on the plan page."""
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = deepcopy(config)
        self.setWindowTitle("准备步骤")
        self.resize(640, 420)
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(12)
        main.addWidget(label("准备步骤", 16, INK, True))
        main.addWidget(label("每个试次开始时依次显示，结束后进入目标提示和刺激。", 13, MUTED))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["步骤", "时长 / s", "内容"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setColumnWidth(0, 112)
        self.table.setColumnWidth(1, 130)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        main.addWidget(self.table, 1)
        for item in config.get("before", []):
            self.insert(item)
        tools = QHBoxLayout()
        for kind, name in NAMES.items():
            tools.addWidget(button(name, lambda checked=False, k=kind: self.insert({"kind": k}), symbol="plus"))
        tools.addStretch()
        tools.addWidget(button("上移", lambda: self.move(-1)))
        tools.addWidget(button("下移", lambda: self.move(1)))
        tools.addWidget(button("删除", lambda: self.table.removeRow(self.table.currentRow())))
        main.addLayout(tools)
        main.addWidget(divider())
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button("应用", self.apply, True))
        main.addLayout(footer)

    def insert(self, item, row=None):
        table = self.table
        if row is None:
            row = table.rowCount()
        table.insertRow(row)
        kind = item["kind"]
        cell = QTableWidgetItem(NAMES[kind])
        cell.setData(Qt.ItemDataRole.UserRole, kind)
        table.setItem(row, 0, cell)
        default = {"text": 1.5, "fixation": .75, "tone": .25}[kind]
        table.setCellWidget(row, 1, decimal(.2 if kind == "tone" else .1, 120, item.get("seconds", default)))
        if kind == "text":
            table.setCellWidget(row, 2, QLineEdit(item.get("text", "请注视蓝框提示的目标")))
        else:
            table.setItem(row, 2, QTableWidgetItem("中央十字" if kind == "fixation" else "440 Hz  ·  180 ms"))
        table.selectRow(row)

    def read_row(self, i):
        item = dict(kind=self.table.item(i, 0).data(Qt.ItemDataRole.UserRole),
                    seconds=self.table.cellWidget(i, 1).value())
        if item["kind"] == "text":
            item["text"] = self.table.cellWidget(i, 2).text().strip()
        return item

    def move(self, offset):
        row = self.table.currentRow()
        if row >= 0 and 0 <= row + offset < self.table.rowCount():
            item = self.read_row(row)
            self.table.removeRow(row)
            self.insert(item, row + offset)

    def apply(self):
        config = dict(self.config, before=[self.read_row(i) for i in range(self.table.rowCount())])
        if not config["before"]:
            config.pop("before")
        try:
            validate_presentation(config)
        except ValueError as exc:
            QMessageBox.warning(self, "请检查准备步骤", str(exc))
            return
        self.config = config
        self.accept()


class PlanEditor(QDialog):
    """The trial list of one block. Blocks, order and every other setting stay on the plan page."""
    def __init__(self, plan, parent=None):
        super().__init__(parent)
        self.setWindowTitle("试次列表")
        self.resize(640, 520)
        self.plan = deepcopy(plan)
        self.items = deepcopy(sources(plan))
        self.registry = getattr(parent, "registry", None) or Registry()
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(10)
        self.count = label("", 16, INK, True)
        main.addWidget(self.count)
        main.addWidget(label("每组按这个列表进行。组数和是否打乱顺序在任务页“试次安排”中设置。", 13, MUTED))
        self.listing = QListWidget()
        main.addWidget(self.listing, 1)
        tools = QHBoxLayout()
        tools.addWidget(button("上移", lambda: self.move(-1)))
        tools.addWidget(button("下移", lambda: self.move(1)))
        tools.addWidget(button("复制", self.duplicate))
        tools.addWidget(button("移除", self.remove))
        tools.addStretch()
        main.addLayout(tools)
        main.addWidget(divider())
        main.addWidget(label("数据源", 14, INK, True))
        self.file = QComboBox()
        self.file.setMinimumWidth(155)
        self.file.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for path in sorted(SAMPLES.glob("target_*.mat")):
            self.add_path(path)
        self.source_index = whole(1, max(9999, max(item["trial"] for item in self.items)), 1)
        source = QHBoxLayout()
        source.addWidget(self.file, 1)
        source.addWidget(button("浏览", self.browse))
        source.addWidget(QLabel("试次"))
        source.addWidget(self.source_index)
        main.addLayout(source)
        add = QHBoxLayout()
        self.simulate_button = button("模拟信号…", self.simulate)
        add.addWidget(self.simulate_button)
        add.addStretch()
        add.addWidget(button("替换所选", self.replace))
        add.addWidget(button("添加试次", self.append, symbol="plus"))
        main.addLayout(add)
        algorithm = (plan["algorithm"] or {}).get("id")
        paradigm = (plan["paradigm"] or {}).get("id")
        needs_grid = (self.registry.requires_frequencies("algorithms", algorithm) or
                      self.registry.requires_frequencies("paradigms", paradigm))
        self.simulate_button.setEnabled(not needs_grid)
        self.simulate_button.setToolTip("模拟信号不含候选频率。可在首页用“连续解码”模板新建任务。" if needs_grid
                                        else "配置模拟信号")
        main.addWidget(divider())
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button("应用", self.apply, True))
        main.addLayout(footer)
        self.listing.currentRowChanged.connect(self.select)
        self.refresh(0)

    def add_path(self, path):
        path = path.resolve()
        if self.file.findData(str(path)) < 0:
            self.file.addItem(path.name, str(path))
            self.file.setItemData(self.file.count()-1, str(path), Qt.ItemDataRole.ToolTipRole)
        self.file.setCurrentIndex(self.file.findData(str(path)))

    def simulate(self):
        item = self.source() if self.file.currentIndex() >= 0 else {}
        if source_kind(item) != "simulated":
            item = read_plan(SIMULATED_PLAN)["source"]
        editor = SimulationEditor(item, self)
        if editor.exec():
            values = {key: field.value() for key, field in editor.fields.items()}
            simulated = dict(kind="simulated", trial=self.source_index.value(), **values)
            row = self.listing.currentRow()
            if row < 0:
                self.items.append(simulated)
                row = len(self.items) - 1
            else:
                self.items[row] = simulated
            self.refresh(row)
        editor.deleteLater()

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择回放文件", str(SAMPLES),
                                              "实验数据 (*.mat *.h5 *.hdf5)")
        if path:
            self.add_path(Path(path))

    def refresh(self, row):
        self.count.setText(f"试次列表  ·  {len(self.items)} 项")
        self.listing.clear()
        for number, item in enumerate(self.items, 1):
            self.listing.addItem(f"{number:02d}      {source_name(item)}     ·     试次 {item['trial']}")
            self.listing.item(number-1).setToolTip(item.get("file") or f"{item['rate']} Hz · 种子 {item['seed']}")
        self.listing.setCurrentRow(min(row, len(self.items)-1))

    def select(self, row):
        if row >= 0:
            item = self.items[row]
            if source_kind(item) == "simulated":
                index = next((i for i in range(self.file.count()) if self.file.itemData(i) == item), -1)
                if index < 0:
                    index = self.file.count()
                    self.file.addItem(source_name(item), item)
                self.file.setCurrentIndex(index)
            else:
                self.add_path(Path(item["file"]))
            self.source_index.setValue(item["trial"])

    def move(self, direction):
        row = self.listing.currentRow()
        other = row + direction
        if row >= 0 and 0 <= other < len(self.items):
            self.items.insert(other, self.items.pop(row))
            self.refresh(other)

    def duplicate(self):
        row = self.listing.currentRow()
        if row >= 0:
            self.items.insert(row + 1, deepcopy(self.items[row]))
            self.refresh(row + 1)

    def remove(self):
        row = self.listing.currentRow()
        if row >= 0:
            self.items.pop(row)
            self.refresh(row)

    def source(self):
        data = self.file.currentData()
        if isinstance(data, dict):
            return dict(data, trial=self.source_index.value())
        return dict(file=data, trial=self.source_index.value())

    def replace(self):
        row = self.listing.currentRow()
        if row >= 0:
            self.items[row] = self.source()
            self.refresh(row)

    def append(self):
        self.items.append(self.source())
        self.refresh(len(self.items)-1)

    def apply(self):
        p = deepcopy(self.plan)
        set_sources(p, self.items)
        try:
            validate(p, self.registry)
        except ValueError as exc:
            QMessageBox.warning(self, "请检查试次列表", str(exc))
            return
        self.plan = p
        self.accept()
