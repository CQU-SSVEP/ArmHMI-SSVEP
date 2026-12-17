from dataclasses import dataclass

from PySide6.QtCore import QIODevice, QObject, QSignalBlocker, QTimer, Signal
from PySide6.QtNetwork import QAbstractSocket, QTcpSocket, QUdpSocket
from PySide6.QtSerialPort import QSerialPort


@dataclass(frozen=True)
class SendDestination:
    method: str
    address: str = ""
    number: int = 0


class CodeTransport(QObject):
    submitted = Signal(str)
    status_changed = Signal(str)

    def __init__(self, destination: SendDestination, parent=None):
        super().__init__(parent)
        self.destination = destination
        self._pending = None
        if destination.method == "serial":
            self._device = QSerialPort(self)
            self._device.setPortName(destination.address)
            self._device.setBaudRate(destination.number)
        else:
            socket_type = QTcpSocket if destination.method == "tcp" else QUdpSocket
            self._device = socket_type(self)
            self._device.connected.connect(self._send_pending)
        self._device.errorOccurred.connect(self._device_error)

        self._connection_timer = QTimer(self)
        self._connection_timer.setSingleShot(True)
        self._connection_timer.setInterval(5000)
        self._connection_timer.timeout.connect(self._connection_timeout)

    def send(self, code):
        device = self._device
        if self.destination.method == "serial":
            if device.isOpen() or device.open(QIODevice.OpenModeFlag.WriteOnly):
                self._write(code)
            return

        state = device.state()
        if state == QAbstractSocket.SocketState.ConnectedState:
            self._write(code)
            return
        self._pending = code
        if state == QAbstractSocket.SocketState.UnconnectedState:
            self._connection_timer.start()
            self.status_changed.emit("正在连接发送目标…")
            device.connectToHost(self.destination.address, self.destination.number)

    def _write(self, code):
        payload = code.encode("utf-8")
        if self.destination.method != "udp":
            payload += b"\n"
        if self._device.write(payload) != len(payload):
            self.status_changed.emit(f"发送失败（{self._device.errorString()}）")
            return
        self.submitted.emit(code)

    def _send_pending(self):
        self._connection_timer.stop()
        code, self._pending = self._pending, None
        if code is not None:
            self._write(code)

    def _device_error(self, error):
        if self.destination.method == "serial" and error == QSerialPort.SerialPortError.NoError:
            return
        self._connection_timer.stop()
        self._pending = None
        self.status_changed.emit(f"发送失败（{self._device.errorString()}）")

    def _connection_timeout(self):
        self.close()
        self.status_changed.emit("连接发送目标超时。")

    def close(self):
        self._connection_timer.stop()
        self._pending = None
        with QSignalBlocker(self._device):
            if self.destination.method == "serial":
                self._device.close()
            else:
                self._device.abort()
