from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
import json
import math
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QSignalBlocker, QTimer, Signal
from PySide6.QtNetwork import QAbstractSocket, QTcpSocket


NAKANISHI_FREQUENCIES = (9.25, 11.25, 13.25, 9.75, 11.75, 13.75, 10.25, 12.25, 14.25, 10.75, 12.75, 14.75)


@dataclass(frozen=True)
class LocalRecording:
    sample_rate: float
    channel_names: tuple[str, ...]
    sample_count: int
    unit: str
    read_samples: Callable[[int, int, int | None, int, int], np.ndarray]
    close: Callable[[], None] = lambda: None
    target_count: int = 1
    trial_count: int = 1
    candidate_frequencies: tuple[float, ...] = ()
    stimulus_onset: int = 0

    def read_channel(self, start, stop, channel, target, trial):
        return self.read_samples(start, stop, channel, target, trial)[:, 0]


def _channel_slice(channel):
    if channel is None:
        return slice(None)
    return slice(channel, None if channel == -1 else channel + 1)


def channel_names(count, names=()):
    return tuple(
        names[index].strip() if index < len(names) and names[index].strip() else f"CH {index + 1}"
        for index in range(count)
    )


def _sample_rate(value):
    rate = float(np.asarray(value).item())
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError("文件缺少有效的采样率。")
    return rate


def _recorded_frequencies(value):
    try:
        values = json.loads(value) if isinstance(value, (str, bytes)) else value
        if isinstance(values, dict):
            values = values.values()
        frequencies = tuple(float(frequency) for frequency in values)
    except (ValueError, TypeError, OverflowError):
        return ()
    if any(not math.isfinite(frequency) or frequency <= 0 for frequency in frequencies):
        return ()
    return tuple(dict.fromkeys(frequencies))


def _open_hdf5(path):
    import h5py

    file = h5py.File(path, "r")
    try:
        eeg = file.get("raw_eeg")
        if not isinstance(eeg, h5py.Dataset) or eeg.ndim != 2 or not all(eeg.shape) or eeg.dtype.kind not in "fiu":
            raise ValueError("HDF5 会话没有有效的 raw_eeg 样本。")
        metadata = file.get("metadata", file).attrs
        rate = _sample_rate(metadata.get("srate", 0))
        names = metadata.get("channel_names", "")
        if isinstance(names, bytes):
            names = names.decode("utf-8", errors="replace")
        channels = channel_names(eeg.shape[1], str(names).split(","))
        frequencies = _recorded_frequencies(metadata.get("frequencies", ()))

        def read_samples(start, stop, channel, _target, _trial):
            return eeg[start:stop, _channel_slice(channel)]

        return LocalRecording(rate, channels, eeg.shape[0], "µV", read_samples, file.close,
                              candidate_frequencies=frequencies)
    except Exception:
        file.close()
        raise


def _open_mat(path):
    from scipy.io import loadmat

    data = loadmat(path, variable_names=("eeg", "sampling_rate_hz"))
    eeg = data.get("eeg")
    if eeg is None or eeg.ndim not in (3, 4) or not all(eeg.shape) or eeg.dtype.kind not in "fiu":
        raise ValueError("MAT 文件需要项目约定的 eeg 数组（目标 × 通道 × 采样点 × 试次，或省略目标维）。")
    if eeg.ndim == 3:
        eeg = eeg[np.newaxis, ...]
    targets, channels, samples, trials = eeg.shape
    default_rate = 256 if eeg.shape == (12, 8, 1114, 15) else 0
    rate = _sample_rate(data.get("sampling_rate_hz", default_rate))
    is_nakanishi = rate == 256 and targets in (1, 12) and (channels, samples, trials) == (8, 1114, 15)

    def read_samples(start, stop, channel, target, trial):
        return eeg[target, _channel_slice(channel), start:stop, trial].T

    return LocalRecording(rate, channel_names(channels), samples, "原始单位", read_samples,
                          target_count=targets, trial_count=trials,
                          candidate_frequencies=NAKANISHI_FREQUENCIES if is_nakanishi else (),
                          stimulus_onset=38 if is_nakanishi else 0)


def open_recording(path):
    path = Path(path)
    extension = path.suffix.lower()
    if extension in {".h5", ".hdf5"}:
        return _open_hdf5(path)
    if extension == ".mat":
        return _open_mat(path)

    from mne import io

    readers = {
        ".set": io.read_raw_eeglab, ".gdf": io.read_raw_gdf, ".edf": io.read_raw_edf,
        ".bdf": io.read_raw_bdf, ".fif": io.read_raw_fif,
    }
    if extension not in readers:
        raise ValueError(f"不支持此文件格式（{extension or '无扩展名'}）。")
    raw = readers[extension](path, preload=False, verbose="ERROR")
    try:
        names = tuple(name for name, kind in zip(raw.ch_names, raw.get_channel_types()) if kind == "eeg")
        if not names or not raw.n_times:
            raise ValueError("文件中没有可播放的 EEG 样本。")
        rate = _sample_rate(raw.info["sfreq"])

        def read_samples(start, stop, channel, _target, _trial):
            return raw.get_data(picks=list(names[_channel_slice(channel)]), start=start, stop=stop, units="uV").T

        return LocalRecording(rate, names, raw.n_times, "µV", read_samples, raw.close)
    except Exception:
        raw.close()
        raise


class RecorderStream(QObject):
    """读取 Recorder TCP 转发，每帧包含 EEG float32 和一个 uint32 触发字。"""

    connected = Signal()
    failed = Signal(str)

    def __init__(self, channels, sample_rate, window_seconds, parent=None):
        super().__init__(parent)
        self.sample_rate = sample_rate
        self.sample_count = 0
        self._window_samples = max(1, round(sample_rate * window_seconds))
        self._frame = np.dtype([("eeg", "<f4", (channels,)), ("trigger", "<u4")])
        self._pending = bytearray()
        self._chunks = deque()
        self._running = False

        self._socket = QTcpSocket(self)
        self._socket.setReadBufferSize(65536)
        self._socket.connected.connect(self.connected)
        self._socket.readyRead.connect(self._receive)
        self._socket.errorOccurred.connect(self._socket_error)
        self._socket.disconnected.connect(self._disconnected)

        self._watchdog = QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.setInterval(5000)
        self._watchdog.timeout.connect(self._timeout)

    def start(self, host, port):
        self._running = True
        self._watchdog.start()
        self._socket.connectToHost(host, port)

    def stop(self):
        self._running = False
        self._watchdog.stop()
        with QSignalBlocker(self._socket):
            self._socket.abort()

    def read_recent_channel(self, channel):
        return self.read_recent_samples(channel)[:, 0]

    def read_recent_samples(self, channel=None):
        if not self._chunks:
            count = self._frame["eeg"].shape[0] if channel is None else 1
            return np.empty((0, count), dtype=np.float32)
        selection = _channel_slice(channel)
        values = np.concatenate([samples[:, selection] for _, samples in self._chunks])
        return values[-self._window_samples:]

    def _receive(self):
        self._pending.extend(bytes(self._socket.readAll()))
        limit = len(self._pending) // self._frame.itemsize * self._frame.itemsize
        if not limit:
            return

        frames = np.frombuffer(self._pending[:limit], dtype=self._frame)
        samples = frames["eeg"] * np.float32(0.001)  # nV → µV
        del self._pending[:limit]
        self.sample_count += len(samples)
        self._chunks.append((self.sample_count, samples))
        first_sample = self.sample_count - self._window_samples
        while self._chunks[0][0] <= first_sample:
            self._chunks.popleft()
        self._watchdog.start()

    def _fail(self, message):
        if self._running:
            self.stop()
            self.failed.emit(message)

    def _timeout(self):
        if self._socket.state() == QAbstractSocket.SocketState.ConnectedState:
            self._fail("Recorder 连续 5 秒没有转发 EEG 样本。请检查设备和实时数据转发设置。")
        else:
            self._fail("连接 Recorder 超时。请检查地址、端口和实时数据转发设置。")

    def _socket_error(self, error):
        if error != QAbstractSocket.SocketError.RemoteHostClosedError:
            self._fail(f"Recorder 连接失败（{self._socket.errorString()}）。")

    def _disconnected(self):
        self._fail("Recorder 已断开连接。")
