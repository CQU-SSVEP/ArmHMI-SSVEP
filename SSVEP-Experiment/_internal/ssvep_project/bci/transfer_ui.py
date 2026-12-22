"""Local plan transfer. The target machine supplies the Python modules."""
from pathlib import Path

from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QMessageBox, QVBoxLayout,
)

from .plans import SAMPLES
from .portable import export_plan, files
from .style import Check, INK, MUTED, button, label


def locate_files(plan, registry, parent):
    """Update only the caller's draft. A single selection repairs all uses of a file."""
    replacements = {}
    for ref in files(plan, registry):
        if ref.path.is_file():
            continue
        # Empty defaults resolve to a directory, not a file shared by multiple fields.
        key = ref.label if ref.path.is_dir() else ref.path
        if key not in replacements:
            title = f"找不到 {ref.label} · {ref.path.name}，请重新选择"
            pattern = "信号文件 (*.mat *.h5 *.hdf5)" if ref.folder == "signals" else "所有文件 (*)"
            path, _ = QFileDialog.getOpenFileName(parent, title, str(ref.path.parent), pattern)
            if not path:
                return None
            replacements[key] = path
        ref.set(replacements[key])
    return bool(replacements)


class ExportDialog(QDialog):
    def __init__(self, plan, parent):
        super().__init__(parent)
        self.plan = plan
        self.registry = parent.registry
        self.setWindowTitle("导出任务到其他电脑")
        self.setMinimumWidth(510)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)
        layout.addWidget(label("导出任务到其他电脑", 16, INK, True))
        steps = label("把导出的目录复制到另一台电脑，再用首页的“打开已有文件…”选择其中的 experiment.json。", 13, MUTED)
        steps.setWordWrap(True)
        layout.addWidget(steps)
        panel = QFrame()
        panel.setObjectName("panel")
        form = QFormLayout(panel)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(10)
        self.name = QLineEdit(plan["name"])
        form.addRow("新目录名", self.name)
        folder = QHBoxLayout()
        self.parent_dir = QLineEdit(str(parent.library))
        self.parent_dir.setCursorPosition(0)
        folder.addWidget(self.parent_dir)
        folder.addWidget(button("浏览", self.browse))
        form.addRow("保存位置", folder)
        layout.addWidget(panel)
        resources = set()
        external = set()
        for ref in files(plan, self.registry):
            if ref.folder != "signals":
                resources.add((ref.folder, ref.path))
            elif ref.path.parent != SAMPLES:
                external.add(ref.path)
        summary = label(f"任务配置   ·   版本信息   ·   {len(resources)} 个模型或素材文件", 14, INK, True)
        summary.setToolTip("\n".join(sorted(str(path) for _, path in resources)))
        layout.addWidget(summary)
        self.include = Check(f"一同复制外部信号文件（{len(external)} 个）")
        self.include.setToolTip("\n".join(sorted(map(str, external))))
        layout.addWidget(self.include)
        if external:
            tip = "默认仅保留文件名，在目标电脑重新选择信号。仅携带允许转移的数据。"
        else:
            self.include.hide()
            tip = "模拟信号按参数生成，内置样本使用目标电脑上的副本。"
        for line in (tip, "请在目标电脑预装所需模块。导出不包含代码、运行记录目录或本机设置。"):
            detail = label(line, 13, MUTED)
            detail.setWordWrap(True)
            layout.addWidget(detail)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(button("取消", self.reject))
        actions.addWidget(button("导出", self.export, True))
        layout.addLayout(actions)

    def browse(self):
        path = QFileDialog.getExistingDirectory(self, "选择保存位置", self.parent_dir.text())
        if path:
            self.parent_dir.setText(path)

    def export(self):
        name = self.name.text().strip()
        folder = self.parent_dir.text().strip()
        try:
            if not name or name in (".", "..") or Path(name).name != name or not Path(folder).is_absolute():
                raise ValueError("请填写新目录名并选择保存位置")
            self.path = export_plan(self.plan, Path(folder) / name, self.registry,
                                    include_signals=self.include.isChecked())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法导出任务", str(exc))
            return
        self.accept()
