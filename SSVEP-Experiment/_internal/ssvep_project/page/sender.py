import json
import math
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, Slot
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QHeaderView, QTableWidgetItem, QVBoxLayout, QWidget

from core.code_transport import CodeTransport, SendDestination
from page.ssvep import FREQUENCY_DECIMALS


METHODS = {
    "panda": "本地 MuJoCo Panda",
    "udp": "UDP",
    "tcp": "TCP 客户端",
    "serial": "串口",
}
DEFAULT_MAPPINGS = (("10", "LEFT"), ("12", "RIGHT"), ("13.25", "HOME"))


class SenderPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        ui_path = Path(__file__).resolve().parents[1] / "ui" / "sender.ui"
        self.ui = QUiLoader().load(str(ui_path), self)
        self.setWindowTitle(self.ui.windowTitle())
        self.resize(self.ui.size())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)

        self._sending = False
        self._latest_frequency = None
        self._destination = None
        self._transport = None
        self._panda = None

        self._settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "SSVEP", "PandaSender")
        table = self.ui.actionTable
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._restore_configuration()
        self.ui.addActionButton.clicked.connect(self._add_row)
        self.ui.removeActionButton.clicked.connect(self._remove_row)
        self.ui.testSendButton.clicked.connect(self._test_send)
        self.ui.applyButton.clicked.connect(self._apply_configuration)
        self.ui.sendButton.clicked.connect(self._toggle_sending)
        self.ui.viewerButton.clicked.connect(self._toggle_viewer)
        self.ui.methodCombo.currentIndexChanged.connect(self._update_method_controls)
        table.currentCellChanged.connect(self._update_row_controls)
        self._update_method_controls()
        self._update_row_controls()

    def _load_rows(self, key, column_count):
        try:
            rows = json.loads(self._settings.value(key, "null"))
        except (TypeError, ValueError):
            return None
        if isinstance(rows, list) and all(
            isinstance(row, list) and len(row) == column_count
            and all(isinstance(value, str) for value in row)
            for row in rows
        ):
            return rows
        return None

    def _restore_configuration(self):
        legacy_rows = self._load_rows("mappings", 5)
        self._legacy_actions = {}
        migrated = []
        for index, row in enumerate(legacy_rows or (), start=1):
            code = f"PANDA_{index:02d}"
            migrated.append((row[0], code))
            self._legacy_actions[code] = row[1:]
        rows = self._load_rows("code_mappings", 2)
        if rows is None:
            rows = migrated if legacy_rows is not None else DEFAULT_MAPPINGS
        try:
            self._mappings = self._parse_mappings(rows)
        except ValueError:
            rows = DEFAULT_MAPPINGS
            self._mappings = self._parse_mappings(rows)
        for row in rows:
            self._write_row(row)

        for method, label in METHODS.items():
            self.ui.methodCombo.addItem(label, method)
        index = self.ui.methodCombo.findData(self._settings.value("method", "panda", type=str))
        self.ui.methodCombo.setCurrentIndex(max(0, index))
        self.ui.hostEdit.setText(self._settings.value("host", "127.0.0.1", type=str))
        self.ui.portSpin.setValue(self._settings.value("port", 5000, type=int))
        self.ui.serialPortEdit.setText(self._settings.value("serial_port", "", type=str))
        self.ui.baudSpin.setValue(self._settings.value("baud", 115200, type=int))

    def _write_row(self, values):
        table = self.ui.actionTable
        row = table.rowCount()
        table.insertRow(row)
        for column, value in enumerate(values):
            table.setItem(row, column, QTableWidgetItem(value))

    def _add_row(self):
        self._write_row(("", ""))
        table = self.ui.actionTable
        table.setCurrentCell(table.rowCount() - 1, 0)
        table.editItem(table.currentItem())

    def _remove_row(self):
        row = self.ui.actionTable.currentRow()
        if row >= 0:
            self.ui.actionTable.removeRow(row)
        self._update_row_controls()

    def _update_row_controls(self):
        selected = self.ui.actionTable.currentRow() >= 0
        self.ui.removeActionButton.setEnabled(selected)
        self.ui.testSendButton.setEnabled(selected)

    def _update_method_controls(self):
        method = self.ui.methodCombo.currentData()
        self.ui.networkSettings.setVisible(method in ("udp", "tcp"))
        self.ui.serialSettings.setVisible(method == "serial")
        self.ui.viewerButton.setVisible(method == "panda")

    def _row_values(self, index):
        table = self.ui.actionTable
        return tuple(table.item(index, column).text().strip() for column in range(table.columnCount()))

    @staticmethod
    def _parse_row(index, values):
        frequency_text, code = values
        try:
            frequency = round(float(frequency_text), FREQUENCY_DECIMALS)
        except ValueError:
            frequency = 0
        if not math.isfinite(frequency) or frequency <= 0:
            raise ValueError(f"第 {index + 1} 行的频率须为正数。")
        if not code or "\r" in code or "\n" in code:
            raise ValueError(f"第 {index + 1} 行须填写单行代号。")
        return frequency, code

    def _parse_mappings(self, rows):
        mappings = {}
        for index, row in enumerate(rows):
            frequency, code = self._parse_row(index, row)
            if frequency in mappings:
                raise ValueError(f"第 {index + 1} 行的 {frequency:g} Hz 已映射，请保留一条。")
            mappings[frequency] = code
        return mappings

    def _read_destination(self):
        method = self.ui.methodCombo.currentData()
        if method in ("tcp", "udp"):
            host = self.ui.hostEdit.text().strip()
            if not host:
                raise ValueError("请填写发送目标地址。")
            return SendDestination(method, host, self.ui.portSpin.value())
        if method == "serial":
            port = self.ui.serialPortEdit.text().strip()
            if not port:
                raise ValueError("请填写串口名称。")
            return SendDestination(method, port, self.ui.baudSpin.value())
        return SendDestination("panda")

    def _apply_configuration(self):
        rows = [self._row_values(index) for index in range(self.ui.actionTable.rowCount())]
        try:
            mappings = self._parse_mappings(rows)
            destination = self._read_destination()
        except ValueError as error:
            self.ui.statusLabel.setText(str(error))
            return False

        if destination != self._destination:
            self._close_transport()
            if self._panda is not None and destination.method != "panda":
                self._panda.close()
        self._mappings = mappings
        self._destination = destination
        self._settings.setValue("code_mappings", json.dumps(rows, ensure_ascii=False))
        self._settings.setValue("method", destination.method)
        self._settings.setValue("host", self.ui.hostEdit.text().strip())
        self._settings.setValue("port", self.ui.portSpin.value())
        self._settings.setValue("serial_port", self.ui.serialPortEdit.text().strip())
        self._settings.setValue("baud", self.ui.baudSpin.value())
        self._settings.sync()
        status = f"已应用 {len(mappings)} 条映射 · {METHODS[destination.method]}。"
        if self._settings.status() != QSettings.Status.NoError:
            status += "配置未能保存到本机。"
        self.ui.statusLabel.setText(status)
        return True

    @Slot(float)
    def receive_recognition(self, value):
        frequency = round(value, FREQUENCY_DECIMALS)
        if not math.isfinite(frequency) or frequency <= 0 or frequency == self._latest_frequency:
            return
        self._latest_frequency = frequency
        self.ui.frequencyLabel.setText(f"已确认频率 {frequency:g} Hz")
        if self._sending:
            self._send_latest()

    def _toggle_sending(self):
        if self._sending:
            self._stop_sending()
            return
        if not self._apply_configuration():
            return
        if not self._mappings:
            self.ui.statusLabel.setText("请先添加至少一条频率与代号的映射。")
            return
        self._sending = True
        self.ui.sendButton.setText("停止发送")
        self._send_latest()

    def _send_latest(self):
        frequency = self._latest_frequency
        if frequency is None:
            self.ui.statusLabel.setText("等待模型发送稳定识别结果。")
            return
        code = self._mappings.get(frequency)
        if code is None:
            self.ui.statusLabel.setText(f"{frequency:g} Hz 暂无对应代号。")
            return
        self._send_code(code, self._destination)

    def _test_send(self):
        row = self.ui.actionTable.currentRow()
        if row < 0:
            return
        try:
            _, code = self._parse_row(row, self._row_values(row))
            destination = self._destination if self._sending else self._read_destination()
        except ValueError as error:
            self.ui.statusLabel.setText(str(error))
            return
        self._send_code(code, destination)

    def _send_code(self, code, destination):
        if destination.method == "panda":
            try:
                name = self._get_panda().receive(code)
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                self.ui.statusLabel.setText(f"本地发送失败（{error}）")
                return
            self.ui.codeLabel.setText(f"最近发送代号 {code}")
            self.ui.statusLabel.setText(f"Panda 已接收 {code}，开始{name}。")
            return

        if self._transport is None or self._transport.destination != destination:
            self._close_transport()
            self._transport = CodeTransport(destination, self)
            self._transport.submitted.connect(self._show_submitted)
            self._transport.status_changed.connect(self.ui.statusLabel.setText)
        self._transport.send(code)

    def _show_submitted(self, code):
        self.ui.codeLabel.setText(f"最近发送代号 {code}")
        self.ui.statusLabel.setText(f"{METHODS[self._transport.destination.method]} 已提交代号 {code}。")

    def _get_panda(self):
        if self._panda is None:
            from mujoco_arm.receiver import PandaCodeReceiver

            self._panda = PandaCodeReceiver(self._legacy_actions, self)
            self._panda.viewer_changed.connect(self._set_viewer_button)
        return self._panda

    def _toggle_viewer(self):
        try:
            self._get_panda().toggle_viewer()
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            self.ui.statusLabel.setText(f"无法打开仿真窗口（{error}）")

    def _set_viewer_button(self, opened):
        self.ui.viewerButton.setText("关闭仿真窗口" if opened else "打开仿真窗口")

    def _close_transport(self):
        if self._transport is not None:
            # Pending data belongs to the previous destination.
            self._transport.close()
            self._transport.deleteLater()
            self._transport = None

    def _stop_sending(self):
        self._sending = False
        self.ui.sendButton.setText("开始发送")
        self._close_transport()
        if self._panda is not None:
            self._panda.hold()
        self.ui.statusLabel.setText("已停止发送。")

    def closeEvent(self, event):
        self._stop_sending()
        if self._panda is not None:
            self._panda.close()
        super().closeEvent(event)

