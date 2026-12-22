"""Edit what the participant sees, one row per target or class, beside a preview drawn by the paradigm itself."""
from copy import deepcopy
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QIntValidator, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLineEdit,
    QMessageBox, QTableWidget, QVBoxLayout, QWidget,
)

from .drawing import BACKGROUND, Scene, paint, symbol, write
from .modules import SignalInfo
from .plan_editor import decimal, whole
from .plans import fit_signal, signal_labels
from .stimuli import FIELDS, ICON, ICONS, LIMIT, MAX_HZ, entries, read_stimuli, validate_stimuli
from .style import INK, MUTED, RED, Check, WheelGuard, button, divider, label

WIDTHS = {"image": 132, "hz": 92, "phase_deg": 84, "motion": 46, "sound": 118, "code": 62}
TONES = ((440, "低音 440 Hz"), (880, "高音 880 Hz"))
CUE_SECONDS, SHOW_SECONDS = 1.2, 3.2


def icon_of(image):
    """A small dark-on-white version for the list. Unreadable files get no icon."""
    pixmap = QPixmap(40, 40)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    try:
        symbol(p, QRectF(2, 2, 36, 36), image, INK)
    except ValueError:
        pass
    p.end()
    return QIcon(pixmap)


class Preview(QWidget):
    """The same picture as the participant's screen. Flicker plays only when asked for."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(300, 230)
        self.stimuli, self.paradigm, self.target, self.problem = (), None, None, ""
        self.flicker = False
        self.started = perf_counter()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(16)

    def show_plan(self, stimuli, paradigm, target, problem=""):
        if target != self.target:
            self.started = perf_counter()
        self.stimuli, self.paradigm, self.target, self.problem = stimuli, paradigm, target, problem
        self.update()

    def scene(self):
        elapsed = perf_counter() - self.started
        if any(s.hz is not None for s in self.stimuli):
            return Scene("stimulus" if self.flicker else "cue", elapsed, self.stimuli, self.target,
                         flicker=self.flicker, moving=self.flicker)
        elapsed %= CUE_SECONDS + SHOW_SECONDS
        if elapsed < CUE_SECONDS:
            return Scene("cue", elapsed, self.stimuli, self.target, moving=True)
        return Scene("stimulus", elapsed - CUE_SECONDS, self.stimuli, self.target, moving=True)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(BACKGROUND))
        rect = QRectF(self.rect())
        if not self.problem and self.stimuli:
            try:
                paint(p, rect, self.scene(), self.paradigm)
            except Exception as exc:
                self.problem = f"无法绘制：{exc}"
        if self.problem:
            write(p, rect.adjusted(20, 20, -20, -20), self.problem, 14)
        p.end()


class FillDialog(QDialog):
    """Set how many targets there are and space their frequencies evenly."""

    def __init__(self, count, start, step, phase, parent):
        super().__init__(parent)
        self.setWindowTitle("批量填写")
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(12)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(9)
        self.count = whole(1, LIMIT, count)
        self.start = decimal(.1, MAX_HZ, start)
        self.step = decimal(.001, 20, step)
        self.phase = decimal(-360, 360, phase, 15)
        for name, control in (("目标个数", self.count), ("第一个频率 / Hz", self.start),
                              ("频率间隔 / Hz", self.step), ("相邻相位差 / °", self.phase)):
            form.addRow(name, control)
        main.addLayout(form)
        main.addWidget(label("已有的名称和图标会保留，新增的目标以编号命名。", 12, MUTED))
        main.addWidget(divider())
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button("填入", self.apply, True))
        main.addLayout(footer)

    def apply(self):
        last = self.start.value() + (self.count.value() - 1) * self.step.value()
        if last > MAX_HZ:
            QMessageBox.warning(self, "请检查频率", f"最后一个频率是 {last:g} Hz，超过 {MAX_HZ} Hz。")
            return
        self.accept()


class StimulusEditor(QDialog):
    """Works on a copy. After 应用, plan holds the list and a signal that can serve it; note says what changed."""

    def __init__(self, plan, registry, refresh=60, parent=None):
        super().__init__(parent)
        self.plan, self.registry, self.refresh_rate = deepcopy(plan), registry, refresh
        self.note = ""
        self.spec = registry.entries["paradigms", plan["paradigm"]["id"]]
        declared = self.spec["stimuli"]
        self.fields = [key for key in FIELDS if key in declared["fields"]]
        self.timed = "hz" in self.fields
        self.signals = signal_labels(plan)
        frequencies = self.signals[0][0] if self.timed else ()
        self.numbered = self.rows_of({"phase_deg": 0}, frequencies)
        self.default = self.numbered or deepcopy(declared["default"])
        config = plan["paradigm"].get("config", {})
        self.items = self.rows_of(config, frequencies) or deepcopy(declared["default"])
        self.original = deepcopy(self.items) if entries(plan) or self.numbered else None

        self.setWindowTitle(declared["label"])
        self.resize(1000, 560)
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(10)
        main.addWidget(label(declared["label"], 16, INK, True))
        main.addWidget(label("每行一个。选中一行可在右侧查看效果，画面与被试屏幕一致。", 13, MUTED))
        body = QHBoxLayout()
        body.setSpacing(14)
        self.table = QTableWidget(0, 1 + len(self.fields))
        self.table.setHorizontalHeaderLabels(["名称", *(FIELDS[key] for key in self.fields)])
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, key in enumerate(self.fields, 1):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(col, WIDTHS[key])
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.verticalHeader().setSectionsClickable(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.currentCellChanged.connect(lambda *_: self.refresh_preview())
        body.addWidget(self.table, 3)
        side = QVBoxLayout()
        self.preview = Preview()
        side.addWidget(self.preview, 1)
        self.play = Check("播放闪烁")
        self.play.setToolTip("对光敏感的人请勿开启。预览只看效果，不保证刷新时序")
        self.play.toggled.connect(self.play_flicker)
        self.play.setVisible(self.timed)
        side.addWidget(self.play)
        body.addLayout(side, 2)
        main.addLayout(body, 1)
        tools = QHBoxLayout()
        tools.addWidget(button("添加", self.append, symbol="plus"))
        if self.timed:
            tools.addWidget(button("批量填写…", self.fill))
        tools.addWidget(button("上移", lambda: self.move(-1)))
        tools.addWidget(button("下移", lambda: self.move(1)))
        tools.addWidget(button("删除", self.remove))
        tools.addStretch()
        reset = button("恢复默认", self.reset)
        reset.setToolTip("恢复为信号文件自带的目标" if self.numbered else "恢复为这个范式的默认列表")
        tools.addWidget(reset)
        main.addLayout(tools)
        self.message = label("", 13, MUTED)
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(36)
        main.addWidget(self.message)
        main.addWidget(divider())
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button("应用", self.apply, True))
        main.addLayout(footer)
        self.guard = WheelGuard(self)
        self.build(0)

    def rows_of(self, config, frequencies):
        """Plan entries with every phase written out, so the table shows what will be drawn."""
        items = deepcopy(config.get("stimuli") or
                         [dict(name=s.name, hz=s.hz) for s in read_stimuli({}, frequencies)])
        if "phase_deg" in self.fields:
            for i, item in enumerate(items):
                item.setdefault("phase_deg", i * config.get("phase_step_deg", 0))
        return items

    # Table

    def build(self, row):
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.items))
        for i, item in enumerate(self.items):
            for col, key in enumerate(["name", *self.fields]):
                control = getattr(self, key + "_field")(item)
                control.setAccessibleName(f"第 {i+1} 行 {FIELDS.get(key, '名称')}")
                box = QWidget()
                line = QHBoxLayout(box)
                line.setContentsMargins(4, 0, 4, 0)
                line.addWidget(control)
                control.installEventFilter(self.guard)
                self.table.setCellWidget(i, col, box)
        self.table.blockSignals(False)
        self.table.setCurrentCell(min(row, len(self.items) - 1), 0)
        self.changed()

    def field(self, row, key):
        """The control of one cell, for tests and scripts."""
        return self.table.cellWidget(row, ["name", *self.fields].index(key)).layout().itemAt(0).widget()

    def set(self, item, key, value):
        """An empty value removes the field, so plan files stay short."""
        if value in ("", None) or value is False:
            item.pop(key, None)
        else:
            item[key] = value
        self.table.setCurrentCell(next(i for i, other in enumerate(self.items) if other is item), 0)
        self.changed()

    def name_field(self, item):
        control = QLineEdit(item.get("name", ""))
        control.setMaxLength(40)
        control.textEdited.connect(lambda text: self.set(item, "name", text.strip()))
        return control

    def hz_field(self, item):
        control = decimal(.1, MAX_HZ, item.get("hz", 0), .5)
        control.valueChanged.connect(lambda value: self.set(item, "hz", value))
        return control

    def phase_deg_field(self, item):
        control = decimal(-360, 360, item.get("phase_deg", 0), 15)
        control.valueChanged.connect(lambda value: self.set(item, "phase_deg", value))
        return control

    def motion_field(self, item):
        control = Check("")
        control.setToolTip("想象时播放动作：内置图标做动作，GIF 播放动画，静态图片轻微缩放")
        control.setChecked(item.get("motion", False))
        control.toggled.connect(lambda on: self.set(item, "motion", on))
        return control

    def code_field(self, item):
        code = item.get("code")
        control = QLineEdit("" if code is None else str(code))
        control.setPlaceholderText("无")
        control.setToolTip("刺激开始时写入记录的编码，留空则不写")
        control.setValidator(QIntValidator(0, 65535, control))
        control.textEdited.connect(lambda text: self.set(item, "code", int(text) if text else None))
        return control

    def image_field(self, item):
        control = QComboBox()
        control.setIconSize(QSize(20, 20))
        control.addItem("无，显示名称", "")
        for key, name in ICONS.items():
            control.addItem(icon_of(ICON + key), name, ICON + key)
        return self.choice(control, item, "image", "选择图片…", "图片 (*.png *.jpg *.jpeg *.bmp *.gif *.svg *.webp)")

    def sound_field(self, item):
        control = QComboBox()
        control.addItem("无", "")
        for hz, name in TONES:
            control.addItem(name, hz)
        value = item.get("sound", "")
        if not isinstance(value, str) and control.findData(value) < 0:
            control.addItem(f"{value:g} Hz", value)
        return self.choice(control, item, "sound", "选择 WAV…", "声音 (*.wav)")

    def choice(self, control, item, key, title, pattern):
        """A list of built-in choices whose last entry opens a file dialog."""
        def show(value):
            if isinstance(value, str) and value and not value.startswith(ICON) and control.findData(value) < 0:
                control.insertItem(control.count() - 1, icon_of(value) if key == "image" else QIcon(),
                                   Path(value).name, value)
            control.setCurrentIndex(control.findData(value))
            control.setToolTip(str(value) if isinstance(value, str) and not value.startswith(ICON) else "")

        def chosen(index):
            value = control.itemData(index)
            if value is None:
                path, _ = QFileDialog.getOpenFileName(self, title.rstrip("…"), "", pattern)
                value = str(Path(path).resolve()) if path else item.get(key, "")
            show(value)
            self.set(item, key, value)
        control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        control.addItem(title, None)
        show(item.get(key, ""))
        control.activated.connect(chosen)
        return control

    # Rows

    def append(self):
        if len(self.items) >= LIMIT:
            return
        number = len(self.items) + 1
        names = {item.get("name") for item in self.items}
        while (name := f"{number:02d}" if self.timed else f"类别 {number}") in names:
            number += 1
        item = {"name": name}
        if self.timed:
            hz = max((other["hz"] for other in self.items), default=7) + 1
            item["hz"] = min(hz, MAX_HZ)
        if "phase_deg" in self.fields:
            item["phase_deg"] = 0
        codes = [other["code"] for other in self.items if other.get("code") is not None]
        if codes and len(codes) == len(self.items):
            item["code"] = max(codes) + 1
        self.items.append(item)
        self.build(len(self.items) - 1)
        self.field(len(self.items) - 1, "name").setFocus()
        self.field(len(self.items) - 1, "name").selectAll()

    def remove(self):
        row = self.table.currentRow()
        if row >= 0 and len(self.items) > 1:
            self.items.pop(row)
            self.build(row)

    def move(self, offset):
        row = self.table.currentRow()
        if row >= 0 and 0 <= row + offset < len(self.items):
            self.items.insert(row + offset, self.items.pop(row))
            self.build(row + offset)

    def reset(self):
        self.items = deepcopy(self.default)
        self.build(0)

    def fill(self):
        first = self.items[0].get("hz", 8)
        step = self.items[1]["hz"] - first if len(self.items) > 1 else 1
        phase = self.items[1].get("phase_deg", 0) - self.items[0].get("phase_deg", 0) if len(self.items) > 1 else 0
        dialog = FillDialog(len(self.items), first, step if step > 0 else 1, phase, self)
        if dialog.exec():
            self.spread(dialog.count.value(), dialog.start.value(), dialog.step.value(), dialog.phase.value())
        dialog.deleteLater()

    def spread(self, count, start, step, phase):
        items = self.items[:count]
        names = {item["name"] for item in items}
        for i in range(len(items), count):
            number = i + 1
            while f"{number:02d}" in names:
                number += 1
            names.add(f"{number:02d}")
            items.append({"name": f"{number:02d}"})
        for i, item in enumerate(items):
            item["hz"] = round(start + i * step, 3)
            item["phase_deg"] = round((i * phase) % 360, 3) if phase >= 0 else round(-((-i * phase) % 360), 3)
        self.items = items
        self.build(0)

    # Result

    def same_as_data(self):
        """Exactly the targets of the signal file need no list in the plan."""
        return bool(self.numbered) and self.items == self.numbered

    def result(self):
        """The edited plan with a matching signal, and a sentence about any change to the signal."""
        validate_stimuli(self.items)
        plan = deepcopy(self.plan)
        config = plan["paradigm"].setdefault("config", {})
        if self.same_as_data():
            config.pop("stimuli", None)
            if "phase_step_deg" in config:
                config["phase_step_deg"] = 0
            return plan, ""
        config["stimuli"] = deepcopy(self.items)
        return plan, fit_signal(plan, self.registry, self.signals)

    def changed(self):
        try:
            _, note = self.result()
            error = False
            if self.timed:
                fast = [item["hz"] for item in self.items if item["hz"] >= self.refresh_rate / 2]
                if fast:
                    note = (f"被试屏幕刷新率为 {self.refresh_rate:g} Hz，无法显示 {fast[0]:g} Hz。"
                            f"频率须低于 {self.refresh_rate/2:g} Hz。")
                    error = True
                elif not note and self.signals[0][0]:
                    note = "回放数据包含这些频率，可以直接试跑解码。"
        except ValueError as exc:
            note, error = str(exc), True
        self.message.setText(note)
        self.message.setStyleSheet(f"font-size:13px;color:{RED if error else MUTED};")
        self.refresh_preview()

    def refresh_preview(self):
        try:
            validate_stimuli(self.items)
            entry = deepcopy(self.plan["paradigm"])
            entry.setdefault("config", {})["stimuli"] = self.items
            stimuli = read_stimuli(entry["config"])
            info = SignalInfo(250, ("Oz",), "uV", tuple(s.hz for s in stimuli if s.hz is not None))
            paradigm = self.registry.create("paradigms", entry, info)
        except (ValueError, RuntimeError, TypeError) as exc:
            self.preview.show_plan((), None, None, str(exc))
            return
        self.preview.show_plan(stimuli, paradigm, max(0, self.table.currentRow()))

    def play_flicker(self, on):
        self.preview.flicker = on
        self.preview.started = perf_counter()

    def apply(self):
        try:
            if self.original is not None and self.items == self.original:
                self.reject()
                return
            self.plan, self.note = self.result()
        except ValueError as exc:
            QMessageBox.warning(self, "请检查" + self.windowTitle(), str(exc))
            return
        self.accept()
