"""Dialogs for this computer's devices and for starting a whole experiment."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QSpinBox, QVBoxLayout,
)

from .arm import OUTPUTS, simulation_ready
from .devices.recorder import RecorderCheck
from .style import GREEN, INK, MUTED, RED, Check, button, divider, label

MODES = {"window": "独立窗口", "fullscreen": "全屏", "off": "不显示"}


def find_screen(name):
    """The saved screen by name, else the primary one. Screens can change between sessions."""
    return next((s for s in QApplication.screens() if s.name() == name), QApplication.primaryScreen())


def describe_screen(settings):
    mode = settings["display"]["mode"]
    if mode == "off":
        return MODES[mode]
    screens = QApplication.screens()
    screen = find_screen(settings["display"]["screen"])
    return f"{MODES[mode]} · 显示器 {screens.index(screen) + 1}" if len(screens) > 1 else MODES[mode]


def whole(low, high, value, suffix=""):
    field = QSpinBox()
    field.setRange(low, high)
    field.setValue(value)
    field.setSuffix(suffix)
    return field


class DeviceSettings(QDialog):
    """Set once per computer. Saved in local.json beside the records, never in a plan."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = deepcopy(settings)
        self.check = None
        self.last_check = None
        self.setWindowTitle("系统设置")
        self.setMinimumWidth(500)
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(10)
        main.addWidget(label("系统设置", 16, INK, True))
        main.addWidget(label("只保存在这台电脑上，不随任务迁移。", 13, MUTED))

        form = self.group(main, "被试屏幕")
        self.screen = QComboBox()
        current = find_screen(settings["display"]["screen"])
        for i, item in enumerate(QApplication.screens(), 1):
            size = item.size()
            self.screen.addItem(f"{i}   {item.name()}   ·   {size.width()} × {size.height()}   "
                                f"·   {item.refreshRate():g} Hz", item.name())
            if item is current:
                self.screen.setCurrentIndex(i - 1)
        self.mode = QComboBox()
        for key, name in MODES.items():
            self.mode.addItem(name, key)
        self.mode.setCurrentIndex(self.mode.findData(settings["display"]["mode"]))
        self.mode.currentIndexChanged.connect(lambda: self.screen.setEnabled(self.mode.currentData() != "off"))
        self.screen.setEnabled(self.mode.currentData() != "off")
        form.addRow("显示器", self.screen)
        form.addRow("显示方式", self.mode)

        form = self.group(main, "机械臂")
        self.arm = QComboBox()
        for key, name in OUTPUTS.items():
            self.arm.addItem(name, key)
        ready = simulation_ready()
        if not ready:
            self.arm.model().item(self.arm.findData("simulation")).setEnabled(False)
        self.arm.setCurrentIndex(max(0, self.arm.findData(settings["arm"]["output"] if ready else "off")))
        form.addRow("指令发往", self.arm)
        note = ("仿真画面在实验开始时打开。指令来自任务中的“机械臂指令”反馈。" if ready else
                "仿真机械臂需要 mujoco，当前环境未安装，暂时只能选“不发送”。")
        hint = label(note, 12, MUTED)
        hint.setWordWrap(True)
        form.addRow(hint)

        form = self.group(main, "Recorder 实时转发")
        recorder = settings["recorder"]
        self.host = QLineEdit(recorder["host"])
        self.port = whole(1, 65535, recorder["port"])
        self.channels = whole(1, 256, recorder["channels"])
        self.rate = whole(1, 10000, recorder["rate"], " Hz")
        form.addRow("地址", self.host)
        form.addRow("端口", self.port)
        form.addRow("通道数", self.channels)
        form.addRow("采样率", self.rate)
        self.check_button = button("检查是否在发送数据", self.check_recorder)
        check = QHBoxLayout()
        check.addWidget(self.check_button)
        check.addStretch()
        form.addRow("", check)
        self.result = label("当前版本只检查连接，实验仍使用文件回放或模拟信号。", 12, MUTED)
        self.result.setWordWrap(True)
        form.addRow(self.result)

        main.addStretch()
        main.addWidget(divider())
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button("保存", self.accept, True))
        main.addLayout(footer)

    def group(self, layout, title):
        layout.addSpacing(6)
        layout.addWidget(label(title, 14, INK, True))
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(form)
        return form

    def check_recorder(self):
        if not self.host.text().strip():
            self.show_result(dict(ok=False, message="请填写 Recorder 地址"))
            return
        self.check_button.setEnabled(False)
        self.result.setText("正在连接…")
        self.result.setStyleSheet(f"font-size:12px;color:{MUTED};")
        self.check = RecorderCheck(self.host.text().strip(), self.port.value(), self.channels.value(),
                                   self.rate.value(), parent=self)
        self.check.finished.connect(self.show_result)
        self.check.start()

    def show_result(self, result):
        self.check_button.setEnabled(True)
        self.result.setText(result["message"])
        self.result.setStyleSheet(f"font-size:12px;color:{GREEN if result['ok'] else RED};")
        self.last_check = result

    def values(self):
        settings = deepcopy(self.settings)
        settings["display"] = dict(mode=self.mode.currentData(), screen=self.screen.currentData() or "")
        settings["arm"] = dict(output=self.arm.currentData())
        settings["recorder"] = dict(host=self.host.text().strip() or "127.0.0.1", port=self.port.value(),
                                    channels=self.channels.value(), rate=self.rate.value())
        return settings


class StartDialog(QDialog):
    """Confirm what this run will use, then name the participant. Nothing starts until 开始."""

    def __init__(self, facts, flicker, parent=None):
        super().__init__(parent)
        self.setWindowTitle("开始实验")
        self.setMinimumWidth(470)
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(12)
        main.addWidget(label("开始实验", 16, INK, True))
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.subject = QLineEdit()
        self.subject.setPlaceholderText("例如 S01")
        self.subject.setAccessibleName("被试编号")
        form.addRow("被试编号", self.subject)
        for name, value in facts:
            text = label(value)
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label(name, 13, MUTED), text)
        main.addLayout(form)
        self.flicker = Check("开启闪烁刺激")
        self.flicker.setVisible(flicker)
        main.addWidget(self.flicker)
        if flicker:
            main.addWidget(label("不开启时被试屏幕只显示静态画面。开启前请确认被试可以接受闪烁。", 12, MUTED))
        main.addWidget(label("开始后按顺序自动进行。刺激中暂停会作废当前试次，继续时从这个试次开头重做。", 12, MUTED))
        main.addWidget(divider())
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        self.start = button("开始", self.accept, True, "play")
        footer.addWidget(self.start)
        main.addLayout(footer)
        self.subject.setFocus()
