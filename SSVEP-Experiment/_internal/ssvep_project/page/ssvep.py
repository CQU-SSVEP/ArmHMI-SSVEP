import math
import time
from itertools import count
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRect, QSignalBlocker, Qt, QTimer, Slot
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame,
    QLabel, QLayout, QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from core.ssvep_block import SSVEPBlock


FREQUENCY_DECIMALS = 2


class BlockPropertiesDialog(QDialog):
    def __init__(self, block, parent):
        super().__init__(parent)
        self.block = block
        self.setWindowTitle(f"{block.name}的属性")
        form = QFormLayout(self)

        self.name_edit = QLineEdit(block.name)
        form.addRow("名称", self.name_edit)

        self.frequency = QDoubleSpinBox()
        self.frequency.setDecimals(FREQUENCY_DECIMALS)
        self.frequency.setRange(0.01, 1000.0)
        self.frequency.setValue(block.frequency)
        form.addRow("频率 (Hz)", self.frequency)

        self.show_frequency_check = QCheckBox()
        self.show_frequency_check.setChecked(block.show_frequency)
        form.addRow("显示频率", self.show_frequency_check)

        self.phase_degrees = QDoubleSpinBox()
        self.phase_degrees.setRange(-360.0, 360.0)
        self.phase_degrees.setValue(math.degrees(block.phase))
        form.addRow("初始相位 (°)", self.phase_degrees)

        self.contrast = QDoubleSpinBox()
        self.contrast.setRange(0.0, 1.0)
        self.contrast.setSingleStep(0.05)
        self.contrast.setValue(block.contrast)
        form.addRow("对比度", self.contrast)

        self.side_length = QSpinBox()
        self.side_length.setRange(1, 4096)
        self.side_length.setValue(block.width())
        form.addRow("边长 (px)", self.side_length)

        self.color_button = QPushButton()
        self.show_color(block.default_color)
        self.color_button.clicked.connect(self.choose_color)
        form.addRow("静止颜色", self.color_button)

        buttons = QDialogButtonBox()
        save = buttons.addButton("确定", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setDefault(True)
        buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def show_color(self, color):
        self.pending_color = color
        swatch = QPixmap(16, 16)
        swatch.fill(color)
        self.color_button.setIcon(QIcon(swatch))
        self.color_button.setText(color.name())

    def choose_color(self):
        color = QColorDialog.getColor(self.pending_color, self, "选择静止颜色")
        if color.isValid():
            self.show_color(color)

    def accept(self):
        self.block.name = self.name_edit.text().strip() or self.block.name
        self.block.frequency = self.frequency.value()
        self.block.show_frequency = self.show_frequency_check.isChecked()
        self.block.phase = math.radians(self.phase_degrees.value())
        self.block.contrast = self.contrast.value()
        size = self.side_length.value()
        self.block.setFixedSize(size, size)
        self.block.default_color = self.pending_color
        self.block.reset()
        super().accept()


class SSVEPPage(QWidget):
    BLOCK_SPACING = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        ui_path = Path(__file__).resolve().parent.parent / "ui" / "ssvep.ui"
        self.ui = QUiLoader().load(str(ui_path), self)
        self.setWindowTitle(self.ui.windowTitle())
        self.resize(self.ui.size())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)

        self.blocks = []
        self.name_edits = {}
        self._new_block_show_frequency = self.ui.showFrequencyCheckBox.isChecked()
        self.canvas = self.ui.stimulusContainer
        self.drag_offset = None
        self._recognized_frequency = None
        self._stimulus_started_at = None
        self._frame_interval = 1.0 / 60.0
        self._stimulus_timer = QTimer(self)
        self._stimulus_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._stimulus_timer.setSingleShot(True)
        self._stimulus_timer.timeout.connect(self._render_stimulus_frame)

        self.ui.addBlockButton.clicked.connect(self.add_block)
        self.ui.stimulusButton.clicked.connect(self.toggle_stimulus)
        self.ui.showFrequencyCheckBox.stateChanged.connect(self._set_all_frequency_visibility)
        stop_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        stop_shortcut.activated.connect(self.stop_stimulus)

    def add_block(self):
        if self._stimulus_started_at is not None:
            return
        number = len(self.blocks) + 1
        item = QFrame(self.canvas)
        item.setObjectName("stimulusItem")
        block = SSVEPBlock(parent=item, name=f"刺激块 {number}", show_frequency=self._new_block_show_frequency)
        block.setCursor(Qt.CursorShape.OpenHandCursor)
        block.setToolTip("左键拖动，右键编辑属性")
        block.installEventFilter(self)

        frequency_label = QLabel(item)
        frequency_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        size_policy = frequency_label.sizePolicy()
        size_policy.setRetainSizeWhenHidden(True)
        frequency_label.setSizePolicy(size_policy)

        def show_frequency(frequency):
            frequency_label.setText(f"{frequency:.{FREQUENCY_DECIMALS}f} Hz")

        block.frequency_changed.connect(show_frequency)
        show_frequency(block.frequency)
        frequency_label.setVisible(block.show_frequency)
        block.show_frequency_changed.connect(frequency_label.setVisible)
        block.show_frequency_changed.connect(self._sync_frequency_checkbox)

        name_edit = QLineEdit(block.name, item)
        name_edit.setAccessibleName("刺激块名称")
        name_edit.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        name_edit.editingFinished.connect(lambda: self._commit_block_name(block))
        self.name_edits[block] = name_edit
        layout = QVBoxLayout(item)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        layout.addWidget(frequency_label)
        layout.addWidget(block, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(name_edit)
        layout.activate()
        item.move(self.find_open_position(item))
        self.blocks.append(block)
        self._sync_frequency_checkbox()
        self._update_recognition_outline(block)
        item.show()
        self.update_canvas_size()
        self.ui.stimulusButton.setEnabled(True)
        QTimer.singleShot(0, lambda: self.ui.blockScrollArea.ensureWidgetVisible(name_edit))

    def _set_all_frequency_visibility(self, state):
        visible = state != Qt.CheckState.Unchecked.value
        self._new_block_show_frequency = visible
        with QSignalBlocker(self.ui.showFrequencyCheckBox):
            for block in self.blocks:
                block.show_frequency = visible
        self._sync_frequency_checkbox()

    def _sync_frequency_checkbox(self):
        checkbox = self.ui.showFrequencyCheckBox
        if checkbox.signalsBlocked():
            return
        states = {block.show_frequency for block in self.blocks} or {self._new_block_show_frequency}
        if states == {True}:
            state = Qt.CheckState.Checked
        elif states == {False}:
            state = Qt.CheckState.Unchecked
        else:
            state = Qt.CheckState.PartiallyChecked
        with QSignalBlocker(checkbox):
            checkbox.setCheckState(state)

    @Slot(float)
    def set_recognized_frequency(self, frequency):
        if frequency is None:
            return
        frequency = round(frequency, FREQUENCY_DECIMALS)
        if frequency == self._recognized_frequency:
            return
        self._recognized_frequency = frequency
        for block in self.blocks:
            self._update_recognition_outline(block)

    def _update_recognition_outline(self, block):
        item = block.parentWidget()
        recognized = round(block.frequency, FREQUENCY_DECIMALS) == self._recognized_frequency
        if recognized != bool(item.property("recognized")):
            item.setProperty("recognized", recognized)
            item.style().unpolish(item)
            item.style().polish(item)
            item.update()

    def _commit_block_name(self, block):
        name_edit = self.name_edits[block]
        block.name = name_edit.text().strip() or block.name
        if name_edit.text() != block.name:
            name_edit.setText(block.name)

    def toggle_stimulus(self):
        if self._stimulus_started_at is None:
            self.start_stimulus()
        else:
            self.stop_stimulus()

    def start_stimulus(self):
        if not self.blocks or self._stimulus_started_at is not None:
            return
        screen = self.screen()
        refresh_rate = screen.refreshRate() if screen else 60.0
        if not math.isfinite(refresh_rate) or refresh_rate <= 0:
            refresh_rate = 60.0

        frequency_limit = refresh_rate / 2.0
        for block in self.blocks:
            self._commit_block_name(block)
            if block.frequency >= frequency_limit:
                QMessageBox.warning(
                    self, "刺激频率超出范围",
                    f"{block.name}设为 {block.frequency:g} Hz。当前屏幕刷新率为 {refresh_rate:.2f} Hz，"
                    f"请将刺激频率设为低于 {frequency_limit:.2f} Hz。",
                )
                return

        self.drag_offset = None
        self.ui.addBlockButton.setEnabled(False)
        self.ui.stimulusButton.setText("停止刺激 (Esc)")
        for block in self.blocks:
            block.unsetCursor()
            self.name_edits[block].setReadOnly(True)

        self._frame_interval = 1.0 / refresh_rate
        self._stimulus_started_at = time.perf_counter()
        self._render_stimulus_frame()

    def stop_stimulus(self):
        if self._stimulus_started_at is None:
            return
        self._stimulus_timer.stop()
        self._stimulus_started_at = None
        self.ui.addBlockButton.setEnabled(True)
        self.ui.stimulusButton.setText("开始刺激")
        for block in self.blocks:
            block.reset()
            block.setCursor(Qt.CursorShape.OpenHandCursor)
            self.name_edits[block].setReadOnly(False)

    def _render_stimulus_frame(self):
        if self._stimulus_started_at is None:
            return
        elapsed = time.perf_counter() - self._stimulus_started_at
        for block in self.blocks:
            block.set_stimulus_frame(elapsed)

        next_frame = math.floor(elapsed / self._frame_interval) + 1
        deadline = self._stimulus_started_at + next_frame * self._frame_interval
        delay_ms = math.ceil((deadline - time.perf_counter()) * 1000)
        self._stimulus_timer.start(max(1, delay_ms))

    def hideEvent(self, event):
        self.stop_stimulus()
        super().hideEvent(event)

    def find_open_position(self, item):
        spacing = self.BLOCK_SPACING
        step_x = item.width() + spacing
        step_y = item.height() + spacing
        width = self.ui.blockScrollArea.viewport().width()
        columns = max(1, min(3, (width - spacing) // step_x))
        occupied = [
            block.parentWidget().geometry().adjusted(-spacing, -spacing, spacing, spacing)
            for block in self.blocks
        ]
        for index in count():
            row, column = divmod(index, columns)
            position = QPoint(spacing + column * step_x, spacing + row * step_y)
            area = QRect(position, item.size())
            if not any(area.intersects(rect) for rect in occupied):
                return position

    def update_canvas_size(self):
        bounds = self.canvas.childrenRect()
        self.canvas.setMinimumSize(bounds.right() + 1, bounds.bottom() + 1)

    def eventFilter(self, watched, event):
        if isinstance(watched, SSVEPBlock) and self._stimulus_started_at is None:
            event_type = event.type()
            item = watched.parentWidget()
            if event_type == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self.drag_offset = item.mapFromGlobal(event.globalPosition().toPoint())
                item.raise_()
                watched.setCursor(Qt.CursorShape.ClosedHandCursor)
                return True
            if event_type == QEvent.Type.MouseMove and self.drag_offset is not None:
                if event.buttons() & Qt.MouseButton.LeftButton:
                    position = self.canvas.mapFromGlobal(event.globalPosition().toPoint())
                    position -= self.drag_offset
                    max_x = max(0, self.canvas.width() - item.width())
                    max_y = max(0, self.canvas.height() - item.height())
                    item.move(max(0, min(position.x(), max_x)), max(0, min(position.y(), max_y)))
                    return True
            if event_type == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                self.drag_offset = None
                watched.setCursor(Qt.CursorShape.OpenHandCursor)
                self.update_canvas_size()
                return True
            if event_type == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.RightButton:
                self.edit_block(watched)
                return True
        return super().eventFilter(watched, event)

    def edit_block(self, block):
        self._commit_block_name(block)
        dialog = BlockPropertiesDialog(block, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.name_edits[block].setText(block.name)
            block.parentWidget().layout().activate()
            self._update_recognition_outline(block)
            self.update_canvas_size()
        dialog.deleteLater()

