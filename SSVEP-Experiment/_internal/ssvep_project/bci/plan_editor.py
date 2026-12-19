"""Offline plan editor. The dialog edits a copy until Apply is clicked."""
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMessageBox,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .components import NAMES, validate_presentation
from .modules import Registry
from .markers import marker_table
from .event_ui import MarkerEditor
from .devices.sources import source_kind
from .plans import SAMPLES, SIMULATED_PLAN, read_plan, set_sources, sources, uses_confirmation, validate
from .style import GREEN, INK, MUTED, button, divider, label


def decimal(low, high, value, step=.1):
    field = QDoubleSpinBox()
    field.setRange(low, high)
    field.setDecimals(3)
    field.setSingleStep(step)
    field.setValue(value)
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
            field = QSpinBox()
            field.setRange(low, high)
            field.setValue(item[key])
            form.addRow(name, field)
            self.fields[key] = field
        self.fields["duration_s"] = decimal(.001, 3600, item["duration_s"], .5)
        form.addRow("时长 / s", self.fields["duration_s"])
        form.addRow(label("相同参数和试次编号可复现相同波形。", 13, MUTED))
        form.addRow(button("取消", self.reject), button("应用到所选试次", self.accept, True))


class ComponentEditor(QDialog):
    """A small ordered list plus fixed cue, selection, rating and rest slots."""
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = deepcopy(config)
        self.setWindowTitle("组件与刺激")
        self.resize(744, 586)
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(12)
        main.addWidget(label("组件与刺激", 21, INK, True))
        main.addWidget(label("准备组件    →    目标提示    →    刺激与反馈    →    疲劳评分    →    休息", 13, MUTED))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["准备组件", "时长 / s", "内容"])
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
        self.rating = decimal(0, 120, config.get("rating_s", 0), 1)
        self.rating.setSpecialValueText("关闭")
        self.columns = QSpinBox()
        self.columns.setRange(1, 12)
        self.columns.setValue(config.get("columns", 4))
        self.contrast = decimal(0, 1, config.get("contrast", .6), .05)
        self.every = QSpinBox()
        self.every.setRange(0, 9999)
        self.every.setSpecialValueText("仅末次")
        self.every.setValue(config.get("rating_every", 1))
        self.phase_step = decimal(-360, 360, config.get("phase_step_deg", 0), 45)
        self.phase_step.setSuffix("°")
        fields = QHBoxLayout()
        fields.setSpacing(24)
        for title, items in (
            ("疲劳评分", [("作答限时 / s", self.rating), ("间隔试次", self.every)]),
            ("刺激设置", [("目标列数", self.columns), ("对比度", self.contrast), ("相邻相位差", self.phase_step)]),
        ):
            group = QFormLayout()
            group.setHorizontalSpacing(16)
            group.setVerticalSpacing(8)
            group.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            group.addRow(label(title, 15, INK, True))
            for key, field in items:
                group.addRow(key, field)
            if title == "疲劳评分":
                hint = label("限时为 0 时关闭。按 1–5 评分，超时记为未回答。启用后末次也会评分。", 12, MUTED)
                hint.setWordWrap(True)
                group.addRow(hint)
            fields.addLayout(group, 1)
        main.addLayout(fields)
        main.addWidget(divider())
        footer = QHBoxLayout()
        footer.addWidget(label("闪烁需在被试屏幕设置中单独开启。", 13, MUTED))
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button("应用设置", self.apply, True))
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
        config = dict(self.config, before=[self.read_row(i) for i in range(self.table.rowCount())],
                      rating_s=self.rating.value(), columns=self.columns.value(),
                      contrast=self.contrast.value(), rating_every=self.every.value(),
                      phase_step_deg=self.phase_step.value())
        try:
            validate_presentation(config)
        except ValueError as exc:
            QMessageBox.warning(self, "请检查组件", str(exc))
            return
        self.config = config
        self.accept()


class PlanEditor(QDialog):
    def __init__(self, plan, parent=None):
        super().__init__(parent)
        self.setWindowTitle("实验方案")
        self.resize(924, 590)
        self.plan = deepcopy(plan)
        self.items = deepcopy(sources(plan))
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(15)
        self.name = QLineEdit(plan["name"])
        row = QHBoxLayout()
        row.addWidget(label("实验方案", 21, INK, True))
        row.addSpacing(18)
        row.addWidget(label("名称", 13, MUTED))
        row.addWidget(self.name, 1)
        main.addLayout(row)
        cols = QHBoxLayout()
        cols.setSpacing(16)
        main.addLayout(cols, 1)
        a, b = QFrame(), QFrame()
        for frame, stretch in ((a, 5), (b, 3)):
            frame.setObjectName("panel")
            cols.addWidget(frame, stretch)
        left = QVBoxLayout(a)
        left.setContentsMargins(15, 14, 15, 15)
        left.setSpacing(10)
        self.count = label("", 16, INK, True)
        left.addWidget(self.count)
        self.listing = QListWidget()
        left.addWidget(self.listing, 1)
        tools = QHBoxLayout()
        tools.addWidget(button("上移", lambda: self.move(-1)))
        tools.addWidget(button("下移", lambda: self.move(1)))
        tools.addWidget(button("复制", self.duplicate))
        tools.addWidget(button("移除", self.remove))
        left.addLayout(tools)
        left.addWidget(divider())
        left.addWidget(label("数据源", 14, INK, True))
        self.file = QComboBox()
        self.file.setMinimumWidth(155)
        self.file.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for path in sorted(SAMPLES.glob("target_*.mat")):
            self.add_path(path)
        self.source_index = QSpinBox()
        self.source_index.setRange(1, max(9999, max(item["trial"] for item in self.items)))
        source = QHBoxLayout()
        source.addWidget(self.file, 1)
        source.addWidget(button("浏览", self.browse))
        source.addWidget(QLabel("试次"))
        source.addWidget(self.source_index)
        left.addLayout(source)
        add = QHBoxLayout()
        self.simulate_button = button("模拟信号…", self.simulate)
        add.addWidget(self.simulate_button)
        add.addStretch()
        add.addWidget(button("替换所选", self.replace))
        add.addWidget(button("添加试次", self.append, symbol="plus"))
        left.addLayout(add)
        self.listing.currentRowChanged.connect(self.select)
        self.refresh(0)

        options = QFormLayout(b)
        options.setContentsMargins(16, 14, 16, 12)
        options.setVerticalSpacing(8)
        options.setHorizontalSpacing(16)
        options.addRow(label("运行参数", 16, INK, True))
        options.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        cfg = (plan["paradigm"] or {}).get("config", {})
        self.config = deepcopy(cfg)
        self.registry = getattr(parent, "registry", None) or Registry()
        # Keep the v0.4 shortcut only for modules without a parameter declaration.
        key = (plan["algorithm"] or {}).get("id")
        declared = self.registry.entries.get(("algorithms", key), {}).get("parameters", {})
        self.confirmation = uses_confirmation(plan["algorithm"]) and not declared
        alg = plan["algorithm"].get("config", {}) if self.confirmation else {}
        self.active_id = (plan["paradigm"] or {}).get("id")
        self.configs = {key: deepcopy(config)
                        for (kind, key), config in getattr(parent, "module_edits", {}).items()
                        if kind == "paradigms"}
        self.marker_tables = {self.active_id: deepcopy(plan["markers"])} if "markers" in plan else {}
        self.mode = QComboBox()
        for (kind, key), spec in self.registry.entries.items():
            if kind == "paradigms":
                self.mode.addItem(spec["name"], key)
        self.mode.addItem("连续解码（单段）", None)
        self.mode.setCurrentIndex(self.mode.findData(self.active_id))
        self.cue = decimal(0, 120, cfg.get("cue_s", 0), .5)
        self.rest = decimal(0, 120, cfg.get("rest_s", 0), .5)
        self.width = decimal(.1, 120, plan["window_s"])
        self.step = decimal(.001, 120, plan["step_s"], .05)
        self.threshold = decimal(0, 1, alg.get("threshold", .4), .05)
        self.repeats = QSpinBox()
        self.repeats.setRange(1, 999)
        self.repeats.setValue(alg.get("confirmations", 3))
        self.threshold.setEnabled(self.confirmation)
        self.repeats.setEnabled(self.confirmation)
        for name, field in [("运行方式", self.mode), ("提示 / s", self.cue), ("休息 / s", self.rest),
                            ("窗长 / s", self.width), ("步长 / s", self.step)]:
            options.addRow(name, field)
        if self.confirmation:
            options.addRow("得分阈值", self.threshold)
            options.addRow("确认窗数", self.repeats)
        self.components = button("组件与刺激…", self.edit_components)
        self.components.setObjectName("panelAction")
        options.addRow(self.components)
        self.marker_button = button("事件标记…", self.edit_markers)
        self.marker_button.setObjectName("panelAction")
        options.addRow(self.marker_button)
        self.mode.currentIndexChanged.connect(self.enable_timing)
        self.enable_timing()
        footer = QHBoxLayout()
        footer.addWidget(label("应用后可在侧栏选择算法与反馈，在“模块参数”中调整配置。", 13, MUTED))
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button("应用方案", self.apply, True))
        main.addLayout(footer)

    def edit_markers(self):
        key = self.active_id
        defaults = marker_table(dict(paradigm={"id": key}), self.registry)
        editor = MarkerEditor(self.marker_tables.get(key, defaults), self)
        if editor.exec():
            self.marker_tables[key] = editor.markers
        editor.deleteLater()

    def edit_components(self):
        editor = ComponentEditor(self.config, self)
        if editor.exec():
            self.config = editor.config
        editor.deleteLater()

    def enable_timing(self):
        key = self.mode.currentData()
        if key != self.active_id:
            self.configs[self.active_id] = self.timing()
            self.active_id = key
            self.config = self.configs.get(key, {})
            self.cue.setValue(self.config.get("cue_s", 0))
            self.rest.setValue(self.config.get("rest_s", 0))
        algorithm = (self.plan["algorithm"] or {}).get("id")
        needs_grid = (self.registry.requires_frequencies("algorithms", algorithm) or
                      self.registry.requires_frequencies("paradigms", key))
        self.simulate_button.setEnabled(not needs_grid)
        hint = "模拟信号不含候选频率，可直接在主界面选择模拟方案。"
        self.simulate_button.setToolTip(hint if needs_grid else "配置模拟信号")
        self.components.setEnabled(bool(self.mode.currentData()))
        self.cue.setEnabled(bool(self.mode.currentData()))
        self.rest.setEnabled(bool(self.mode.currentData()))

    def timing(self):
        config = self.config.copy()
        for key, field in (("cue_s", self.cue), ("rest_s", self.rest)):
            if field.value() or key in config:
                config[key] = field.value()
        return config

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
        self.count.setText(f"试次顺序  ·  {len(self.items)} 项")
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
        p.update(name=self.name.text().strip(), window_s=self.width.value(), step_s=self.step.value())
        p["paradigm"] = dict(id=self.active_id, config=self.timing()) if self.active_id else None
        if self.active_id in self.marker_tables:
            p["markers"] = self.marker_tables[self.active_id]
        else:
            p.pop("markers", None)
        if self.confirmation:
            p["algorithm"].setdefault("config", {}).update(
                threshold=self.threshold.value(), confirmations=self.repeats.value())
        try:
            validate(p, self.registry)
        except ValueError as exc:
            QMessageBox.warning(self, "请检查方案", str(exc))
            return
        self.plan = p
        self.accept()


def show_history(session, parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle("试次记录")
    dialog.resize(932, min(590, 188+len(session.attempts)*40))
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 20, 24, 18)
    layout.setSpacing(14)
    heading = QHBoxLayout()
    heading.addWidget(label("试次记录", 21, INK, True))
    heading.addSpacing(8)
    heading.addWidget(label(session.plan["name"], 14, MUTED))
    heading.addStretch()
    heading.addWidget(label(f"有效 {session.summary['valid_trials']} / {len(session.trials)}"
                            f"   ·   共 {len(session.attempts)} 次执行", 13, MUTED))
    layout.addLayout(heading)
    columns = ["执行号", "计划试次", "尝试次数", "目标 / Hz", "状态", "判定", "原始样本区间"]
    if session.rating_duration:
        columns.append("疲劳评分")
    table = QTableWidget(len(session.attempts), len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.setColumnHidden(3, not any("target_hz" in row for row in session.attempts))
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(40)
    table.setShowGrid(False)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
    names = dict(interrupted="中断", replaced="重做前", skipped="跳过", complete="完成",
                 stopped="提前结束", failed="失败")
    for i, item in enumerate(session.attempts):
        state = names[item["status"]] + (" · 无效" if item["invalid"] else "")
        values = [item["execution"], item["trial"], item["attempt"], item.get("target_hz"), state,
                  item["decision"], f"  [{item['start']}, {item['end']})  "]
        if session.rating_duration:
            values.append(item.get("fatigue"))
        for j, value in enumerate(values):
            cell = QTableWidgetItem(str(value) if value is not None else "—")
            cell.setToolTip(cell.text())
            cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if j == 4:
                cell.setForeground(QColor(GREEN if item["valid"] else "#a44b23"))
            table.setItem(i, j, cell)
    layout.addWidget(table)
    footer = QHBoxLayout()
    footer.addWidget(label("样本区间含起点、不含终点。重新回放时按执行号选择记录。", 13, MUTED))
    footer.addStretch()
    footer.addWidget(button("完成", dialog.accept, True))
    layout.addLayout(footer)
    dialog.exec()
    dialog.deleteLater()
