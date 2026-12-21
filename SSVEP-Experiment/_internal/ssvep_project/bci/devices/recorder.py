"""Check that Recorder is forwarding data. Frames are counted and dropped, never recorded.

The frame layout follows core.eeg_sources.RecorderStream: float32 per channel plus one uint32 trigger word.
"""
import numpy as np
from PySide6.QtCore import QElapsedTimer, QObject, QTimer, Signal
from PySide6.QtNetwork import QAbstractSocket, QTcpSocket


class RecorderCheck(QObject):
    """Connect, listen for a few seconds, then report once through finished(dict)."""
    finished = Signal(dict)

    def __init__(self, host, port, channels, rate, seconds=3.0, parent=None):
        super().__init__(parent)
        self.host, self.port, self.rate, self.seconds = host, port, rate, seconds
        self.frame = np.dtype([("eeg", "<f4", (channels,)), ("trigger", "<u4")])
        self.pending = bytearray()
        self.frames = self.triggers = 0
        self.reported = False
        self.clock = QElapsedTimer()
        self.socket = QTcpSocket(self)
        self.socket.connected.connect(self.listen)
        self.socket.readyRead.connect(self.receive)
        self.socket.errorOccurred.connect(self.failed)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.timeout)

    def start(self):
        self.timer.start(3000)
        self.socket.connectToHost(self.host, self.port)

    def listen(self):
        self.clock.start()
        self.timer.start(round(self.seconds * 1000))

    def receive(self):
        self.pending.extend(bytes(self.socket.readAll()))
        size = len(self.pending) // self.frame.itemsize * self.frame.itemsize
        if size:
            frames = np.frombuffer(bytes(self.pending[:size]), dtype=self.frame)
            self.frames += len(frames)
            self.triggers += int(np.count_nonzero(frames["trigger"]))
            del self.pending[:size]

    def timeout(self):
        if not self.clock.isValid():
            self.report(False, "连接超时。请确认 Recorder 已打开，地址和端口正确。")
            return
        self.receive()
        self.summarize()

    def summarize(self):
        if not self.frames:
            self.report(False, f"已连接，但 {self.seconds:g} 秒内没有收到数据。"
                               "请在 Recorder 中开始采集并开启实时数据转发。")
            return
        measured = self.frames * 1000 / max(1, self.clock.elapsed())
        text = f"正在发送数据：约 {measured:.0f} 个采样点/秒，收到 {self.triggers} 个事件码。"
        if abs(measured - self.rate) > .15 * self.rate:
            text += f"与设置的 {self.rate} Hz 相差较大，请核对通道数和采样率。"
        self.report(True, text, rate=round(measured, 1))

    def failed(self, error):
        if error == QAbstractSocket.SocketError.RemoteHostClosedError and self.clock.isValid():
            self.receive()
            self.summarize()
            return
        self.report(False, f"无法连接 Recorder（{self.socket.errorString()}）。请确认已开启实时数据转发。")

    def report(self, ok, message, **data):
        if self.reported:
            return
        self.reported = True
        self.timer.stop()
        self.socket.abort()
        self.finished.emit(dict(ok=ok, message=message, frames=self.frames, triggers=self.triggers, **data))
