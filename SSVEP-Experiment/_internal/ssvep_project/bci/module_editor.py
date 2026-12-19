"""Edit only the fields declared by the selected offline modules."""
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLineEdit,
    QMessageBox, QVBoxLayout, QWidget,
)

from .modules import ROOT
from .parameters import check_value
from .style import GREEN, INK, MUTED, Switch, button, label, scroll


def groups(plan, registry):
    for kind, title, entries in (("paradigms", "范式", [plan["paradigm"]]),
                                 ("algorithms", "算法", [plan["algorithm"]]),
                                 ("feedback", "反馈", plan["feedback"])):
        for entry in entries:
            if entry:
                spec = registry.entries[kind, entry["id"]]
                if spec.get("parameters"):
                    yield kind, title, spec, entry


class ModuleEditor(QDialog):
    def __init__(self, plan, registry, parent=None):
        super().__init__(parent)
        self.plan = deepcopy(plan)
        self.fields = []
        self.setWindowTitle("模块参数")
        self.resize(500, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(label("模块参数", 21, INK, True))
        layout.addWidget(label("仅修改当前方案。应用后可另存为新方案。", 13, MUTED))
        body = QWidget()
        body.setObjectName("root")
        panels = QVBoxLayout(body)
        panels.setContentsMargins(0, 0, 8, 0)
        panels.setSpacing(12)
        for kind, title, spec, entry in groups(self.plan, registry):
            panel = QFrame()
            panel.setObjectName("panel")
            form = QFormLayout(panel)
            form.setContentsMargins(16, 14, 16, 14)
            form.setSpacing(10)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.addRow(label(f"{title}  ·  {spec['name']}", 15, INK, True))
            for key, field in spec["parameters"].items():
                value = entry.get("config", {}).get(key, field["default"])
                name = field.get("label", key)
                if field["type"] == "bool":
                    widget = Switch(name)
                    widget.setChecked(value)
                    read = widget.isChecked
                    form.addRow(widget)
                elif field["type"] == "choice":
                    widget = QComboBox()
                    widget.addItems(field["choices"])
                    widget.setCurrentText(value)
                    read = widget.currentText
                    form.addRow(name, widget)
                else:
                    widget = QLineEdit(str(value))
                    read = widget.text
                    if field["type"] == "file":
                        row = QHBoxLayout()
                        row.addWidget(widget)
                        folder = ROOT / kind / entry["id"]
                        row.addWidget(button("浏览", lambda _, w=widget, d=folder: self.browse(w, d)))
                        form.addRow(name, row)
                    else:
                        form.addRow(name, widget)
                widget.setAccessibleName(name)
                widget.setObjectName(key)
                widget.setToolTip(f"{key}  ·  默认值 {field['default']}")
                self.fields.append((entry, key, field, read))
            panels.addWidget(panel)
        panels.addStretch()
        layout.addWidget(scroll(body), 1)
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button("应用参数", self.apply, True))
        layout.addLayout(footer)

    def browse(self, widget, folder):
        path, _ = QFileDialog.getOpenFileName(self, "选择模块文件", str(folder))
        if path:
            file = Path(path)
            widget.setText((file.relative_to(folder) if file.is_relative_to(folder) else file).as_posix())

    def apply(self):
        for entry, key, field, read in self.fields:
            value = read()
            try:
                if field["type"] == "int":
                    value = int(value)
                elif field["type"] == "float":
                    value = float(value)
            except ValueError:
                QMessageBox.warning(self, "请检查参数", f"{field.get('label', key)} 请输入有效的数值")
                return
            try:
                check_value(key, field, value)
            except ValueError as exc:
                QMessageBox.warning(self, "请检查参数", f"{entry['id']} · {exc}")
                return
            if value != entry.get("config", {}).get(key, field["default"]):
                entry.setdefault("config", {})[key] = value
        self.accept()


def show_check(report, parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle("实验前检查")
    dialog.setMinimumWidth(490)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 22, 24, 20)
    layout.setSpacing(14)
    notes = report["warnings"]
    heading, color = ("检查通过，有变更", "#a44b23") if notes else ("检查通过", GREEN)
    layout.addWidget(label(heading, 21, color, True))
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
