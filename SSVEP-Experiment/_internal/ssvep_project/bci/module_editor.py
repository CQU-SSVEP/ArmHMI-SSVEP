"""Inline editors for the fields declared by the selected offline modules."""
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget,
)

from .parameters import check_value
from .style import GREEN, INK, MUTED, RED, Check, button, label


def groups(plan, registry):
    """Selected modules that declare parameters, in plan order."""
    for kind, entries in (("paradigms", [plan["paradigm"]]), ("algorithms", [plan["algorithm"]]),
                          ("feedback", plan["feedback"])):
        for entry in entries:
            if entry:
                spec = registry.entries[kind, entry["id"]]
                if spec.get("parameters"):
                    yield kind, spec, entry


class FieldEditor(QWidget):
    """One declared field. edited carries valid new values, an invalid entry stays visible in red."""
    edited = Signal(object)
    failed = Signal(str)

    def __init__(self, key, field, folder=None, about=""):
        super().__init__()
        self.field, self.folder = field, folder
        self.name = field.get("label", key)
        self.error = ""
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        kind = field["type"]
        if kind == "bool":
            self.control = Check(self.name)
            self.control.toggled.connect(self.commit)
        elif kind == "choice":
            self.control = QComboBox()
            self.control.addItems(field["choices"])
            self.control.currentIndexChanged.connect(self.commit)
        else:
            self.control = QLineEdit()
            self.control.editingFinished.connect(self.commit)
        self.control.setObjectName(key)
        self.control.setAccessibleName(self.name)
        row.addWidget(self.control, 1)
        if kind == "file":
            row.addWidget(button("浏览", self.browse))
        limits = [f"{word} {field[bound]}" for bound, word in (("min", "最小"), ("max", "最大")) if bound in field]
        about = about or field.get("help") or self.name
        self.hint = "，".join([about, f"默认 {field['default']}", *limits])
        self.set_value(field["default"])

    def set_value(self, value):
        self.value = value
        self.mark("")
        blocked = self.control.blockSignals(True)
        if self.field["type"] == "bool":
            self.control.setChecked(value)
        elif self.field["type"] == "choice":
            self.control.setCurrentText(value)
        else:
            self.control.setText(str(value))
            self.control.setCursorPosition(0)
        self.control.blockSignals(blocked)

    def mark(self, error):
        self.error = error
        self.control.setStyleSheet(f"border-color:{RED};" if error else "")
        self.control.setToolTip(error or self.hint)

    def read(self):
        kind = self.field["type"]
        if kind == "bool":
            return self.control.isChecked()
        if kind == "choice":
            return self.control.currentText()
        if kind not in ("int", "float"):
            return self.control.text()
        try:
            return (int if kind == "int" else float)(self.control.text())
        except ValueError:
            raise ValueError(f"{self.name}：请输入{'整数' if kind == 'int' else '数值'}") from None

    def commit(self):
        try:
            value = self.read()
            check_value(self.name, self.field, value)
        except ValueError as exc:
            self.mark(str(exc))
            self.failed.emit(self.error)
            return
        if value == self.value:
            self.set_value(self.value)
        else:
            self.set_value(value)
            self.edited.emit(value)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择模块文件", str(self.folder))
        if path:
            file = Path(path)
            self.control.setText((file.relative_to(self.folder) if file.is_relative_to(self.folder)
                                  else file).as_posix())
            self.commit()


def show_check(report, parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle("实验前检查")
    dialog.setMinimumWidth(490)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 22, 24, 20)
    layout.setSpacing(14)
    notes = report["warnings"]
    heading, color = ("检查通过，有变更", "#a44b23") if notes else ("检查通过", GREEN)
    layout.addWidget(label(heading, 16, color, True))
    layout.addWidget(label(f"{report['trials']} 个试次   ·   {report['channels']} 通道   ·   "
                           f"{report['rate']:g} Hz", 15, INK, True))
    layout.addWidget(label(f"窗长 {report['width']} 点   ·   步长 {report['step']} 点", 13, MUTED))
    panel = QFrame()
    panel.setObjectName("panel")
    rows = QFormLayout(panel)
    rows.setContentsMargins(16, 14, 16, 14)
    rows.setSpacing(10)
    for key, version in report["modules"].items():
        kind, name = key.split("/")
        title = {"algorithms": "算法", "paradigms": "范式", "feedback": "反馈"}[kind]
        detail = f"{parent.registry.entries[kind, name]['name']}   ·   v{version}"
        if kind == "algorithms":
            detail += "   ·   " + ("会话内复用" if report["reuse_algorithm"] else "每次执行新建")
        rows.addRow(label(title, 13, MUTED), label(detail))
    if report["modules"]:
        layout.addWidget(panel)
    info = report["provenance"]
    identity = label(f"方案 {info['revision'][:12]}   ·   平台 v{info['platform']}   ·   "
                     f"{len(info['files'])} 个模型或素材文件", 13, INK, True)
    identity.setToolTip("\n".join(f"{k} · {v['name']} · {v['sha256']}" for k, v in info["files"].items()))
    layout.addWidget(identity)
    if notes:
        detail = label("\n".join(notes), 13, color)
        detail.setWordWrap(True)
        layout.addWidget(detail)
    layout.addWidget(label("已检查信号、文件和模块初始化。未推理、未发送、未创建记录。", 13, MUTED))
    layout.addWidget(button("完成", dialog.accept, True), 0, Qt.AlignmentFlag.AlignRight)
    dialog.exec()
    dialog.deleteLater()
