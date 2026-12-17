from dataclasses import dataclass
from pathlib import Path
import time

import numpy as np
from PySide6.QtCore import QSignalBlocker, QTimer, Qt
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QFileDialog, QMessageBox, QVBoxLayout, QWidget
import pyqtgraph as pg

from core.eeg_sources import LocalRecording, RecorderStream, channel_names, open_recording


@dataclass(frozen=True)
class DecodingInput:
    source: LocalRecording | RecorderStream
    description: str
    sample_rate: float
    frequencies: tuple[float, ...] = ()
    playback_revision: int = 0


class LoaderPage(QWidget):
    WINDOW_SECONDS = 5
    TRACE_COLORS = ("#72e1c4", "#92c9ff", "#e1bcf6", "#f3cb87")
    RECORDER = 0
    FILE = 1

    def __init__(self, parent=None):
        super().__init__(parent)
        root = Path(__file__).resolve().parent.parent
        self._file_directory = root / "data"
        self.ui = QUiLoader().load(str(root / "ui" / "loader.ui"), self)
        self.setWindowTitle(self.ui.windowTitle())
        self.resize(self.ui.size())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)

        self._plot = pg.PlotWidget(background="#111b2b")
        self._plot.setMenuEnabled(False)
        self._plot.setMouseEnabled(x=False, y=False)
        self._plot.hideButtons()
        self._plot.showGrid(x=True, y=True, alpha=0.2)
        self._plot.setLabel("bottom", "时间", units="s")
        self._curves = []
        self.ui.waveformLayout.addWidget(self._plot)
        self.ui.pageLayout.setStretchFactor(self.ui.waveformScroll, 1)
        self.ui.displayLayout.setStretchFactor(self.ui.statusLabel, 1)

        self._stream = None
        self._displayed_samples = 0
        self._recording = None
        self._position = 0
        self._play_anchor = None
        self._file_replay_requested = False
        self._playback_revision = 0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

        self.ui.sourceCombo.currentIndexChanged.connect(self._select_source)
        self.ui.playButton.clicked.connect(self._play)
        self.ui.stopButton.clicked.connect(self._stop)
        self.ui.chooseFileButton.clicked.connect(self._choose_file)
        self.ui.channelCombo.currentIndexChanged.connect(self._refresh_waveform)
        self.ui.positionSlider.valueChanged.connect(self._seek)
        self.ui.loopCheckBox.toggled.connect(self._update_controls)
        self.ui.targetSpin.valueChanged.connect(self._restart_trial)
        self.ui.trialSpin.valueChanged.connect(self._restart_trial)
        self._configure_trials()
        self._select_source(self.RECORDER)

    def _show_status(self, text):
        self.ui.statusLabel.setText(text)

    def _select_source(self, index):
        self._timer.stop()
        self._play_anchor = None
        self._file_replay_requested = False
        self._playback_revision += 1
        self._disconnect_recorder()
        self.ui.sourceSettings.setCurrentIndex(index)
        self.ui.replayControls.setVisible(index == self.FILE)
        if index == self.FILE:
            self._prepare_file_display()
        else:
            self._set_channels((), "µV")
            self._show_status("请在 Recorder 中启用实时数据转发。")
        self._update_controls()

    def _set_channels(self, names, unit):
        self._channel_names = names
        self._amplitude_unit = unit
        with QSignalBlocker(self.ui.channelCombo):
            self.ui.channelCombo.clear()
            if names:
                self.ui.channelCombo.addItem("全部通道")
                self.ui.channelCombo.addItems(names)
        self.ui.channelCombo.setEnabled(bool(names))
        self._configure_traces()
        self._clear_waveform()

    def _selected_channel(self):
        index = self.ui.channelCombo.currentIndex()
        return index - 1 if index > 0 else None

    def decoding_input(self):
        if self._stream is not None:
            rate = self._stream.sample_rate
            endpoint = f"{self.ui.hostEdit.text().strip()}:{self.ui.portSpin.value()}"
            return DecodingInput(self._stream, f"Recorder {endpoint} · {len(self._channel_names)} 通道 · {rate:g} Hz", rate)
        recording = self._recording
        if self.ui.sourceCombo.currentIndex() != self.FILE or recording is None:
            return None
        description = (f"{Path(self.ui.filePathEdit.text()).name} · {len(recording.channel_names)} 通道"
                       f" · {recording.sample_rate:g} Hz")
        if recording.target_count > 1:
            description += f" · 目标 {self.ui.targetSpin.value()}"
        if recording.trial_count > 1:
            description += f" · 试次 {self.ui.trialSpin.value()}/{recording.trial_count}"
        return DecodingInput(recording, description, recording.sample_rate,
                             recording.candidate_frequencies, self._playback_revision)

    def decoding_window(self, count, *, follow=False, previous=None):
        """返回样本窗口的位置和所有 EEG 通道，重复位置只返回位置。"""
        if self._stream is not None:
            stop = self._stream.sample_count
            if stop < count:
                return None
            key = (stop,)
            if key == previous:
                return key, None
            return key, self._stream.read_recent_samples()[-count:]

        recording = self._recording
        if self.ui.sourceCombo.currentIndex() != self.FILE or recording is None:
            return None
        stop = self._position
        first_window_end = recording.stimulus_onset + count
        if not follow and self._play_anchor is None:
            stop = max(stop, first_window_end)
        if not first_window_end <= stop <= recording.sample_count:
            return None
        target = self.ui.targetSpin.value() - 1
        trial = self.ui.trialSpin.value() - 1
        key = (target, trial, stop)
        if key == previous:
            return key, None
        return key, recording.read_samples(stop - count, stop, None, target, trial)

    def _configure_traces(self):
        for curve in self._curves:
            self._plot.removeItem(curve)
        self._curves.clear()
        index = self._selected_channel()
        names = self._channel_names if index is None else self._channel_names[index:index + 1]
        count = len(names)
        self._offsets = np.arange(count - 1, -1, -1, dtype=float)
        for channel in range(count):
            color = self.TRACE_COLORS[channel % len(self.TRACE_COLORS)]
            curve = self._plot.plot(pen=pg.mkPen(color, width=1.4), connect="finite",
                                    symbolSize=5, symbolPen=None, symbolBrush=color)
            curve.setDownsampling(auto=True, method="peak")
            self._curves.append(curve)

        axis = self._plot.getAxis("left")
        if count > 1:
            axis.setTicks([list(zip(self._offsets, names))])
            self._plot.setLabel("left", "通道")
            self._plot.setYRange(-0.5, count - 0.5, padding=0)
        else:
            axis.setTicks(None)
            self._plot.setLabel("left", f"幅值（{self._amplitude_unit}）")
            self._plot.setYRange(-1, 1, padding=0)
            self._plot.enableAutoRange(y=True)
        self._plot.setMinimumHeight(max(160, count * 32 + 38))
        self.ui.waveformScroll.verticalScrollBar().setValue(0)

    def _clear_waveform(self):
        for curve in self._curves:
            curve.clear()
        self._plot.setXRange(0, self.WINDOW_SECONDS, padding=0)

    def _update_controls(self):
        play = self.ui.playButton
        stop = self.ui.stopButton
        if self.ui.sourceCombo.currentIndex() == self.RECORDER:
            active = self._stream is not None
            self.ui.recorderSettings.setEnabled(not active)
            play.setText("实时播放" if self._displayed_samples and active else "连接并播放")
            play.setEnabled(not active)
            stop.setText("断开")
            stop.setEnabled(active)
        else:
            loaded = self._recording is not None
            play.setText("暂停" if self._play_anchor is not None else "播放")
            play.setEnabled(loaded)
            stop.setText("停止")
            stop.setEnabled(self._play_anchor is not None or self._position > 0)
            self.ui.positionSlider.setEnabled(loaded)
            self.ui.loopCheckBox.setEnabled(loaded)
            self.ui.loopScopeCombo.setEnabled(loaded and self.ui.loopCheckBox.isChecked())

    def _play(self):
        if self.ui.sourceCombo.currentIndex() == self.RECORDER:
            self._connect_recorder()
        elif self._recording is not None:
            self._playback_revision += 1
            if self._play_anchor is not None:
                self._timer.stop()
                self._play_anchor = None
                self._file_replay_requested = False
                self._show_status("已暂停")
            else:
                if self._position == self._recording.sample_count and not self._loop_all_trials():
                    self._position = 0
                    self._render_file()
                self._play_anchor = (time.monotonic(), self._position)
                self._file_replay_requested = True
                self._timer.start()
                self._show_status("正在回放")
            self._update_controls()

    def _stop(self):
        self._timer.stop()
        self._play_anchor = None
        if self.ui.sourceCombo.currentIndex() == self.RECORDER:
            self._disconnect_recorder()
            self._show_status("已断开 Recorder。")
        else:
            self._position = 0
            self._file_replay_requested = False
            self._playback_revision += 1
            self._render_file()
            self._show_status("已停止回放。")
        self._update_controls()

    def _connect_recorder(self):
        if self._stream is not None:
            return
        host = self.ui.hostEdit.text().strip()
        if not host:
            self._show_status("请输入 Recorder 地址。")
            self.ui.hostEdit.setFocus()
            return
        channels = self.ui.channelsSpin.value()
        sample_rate = self.ui.sampleRateSpin.value()
        self._stream = RecorderStream(channels, sample_rate, self.WINDOW_SECONDS, self)
        self._stream.connected.connect(lambda: self._show_status("已连接 Recorder，等待 EEG 样本…"))
        self._stream.failed.connect(self._recorder_failed)
        self._displayed_samples = 0
        self._set_channels(channel_names(channels), "µV")
        self._show_status("正在连接 Recorder…")
        self._update_controls()
        self._timer.start()
        self._stream.start(host, self.ui.portSpin.value())

    def _disconnect_recorder(self):
        if self._stream is not None:
            self._stream.stop()
            self._stream.deleteLater()
            self._stream = None
            self.ui.channelCombo.setEnabled(False)

    def _recorder_failed(self, message):
        self._render_live()
        self._stop()
        self._show_status(message)

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 EEG 数据文件", str(self._file_directory),
            "EEG 文件 (*.h5 *.hdf5 *.mat *.set *.gdf *.edf *.bdf *.fif)",
        )
        if path:
            self.load_file(path)

    def load_file(self, path):
        resume_playback = self._file_replay_requested
        try:
            recording = open_recording(path)
        except (ImportError, OSError, TypeError, ValueError, RuntimeError, KeyError) as error:
            QMessageBox.warning(self, "无法打开 EEG 文件", str(error))
            return
        self._timer.stop()
        self._play_anchor = None
        self._file_replay_requested = False
        if self._recording is not None:
            self._recording.close()
        self._recording = recording
        self._position = 0
        self._file_directory = Path(path).parent
        self.ui.filePathEdit.setText(str(path))
        self.ui.filePathEdit.setToolTip(str(path))
        self._configure_trials()
        if self.ui.sourceCombo.currentIndex() == self.FILE:
            self._prepare_file_display()
            self._update_controls()
        else:
            self.ui.sourceCombo.setCurrentIndex(self.FILE)
        if resume_playback:
            self._play()

    def _configure_trials(self):
        recording = self._recording
        trial_count = recording.trial_count if recording else 1
        fields = (
            (self.ui.targetLabel, self.ui.targetSpin, recording.target_count if recording else 1),
            (self.ui.trialLabel, self.ui.trialSpin, trial_count),
        )
        for label, field, count in fields:
            label.setVisible(count > 1)
            field.setVisible(count > 1)
            with QSignalBlocker(field):
                field.setMaximum(count)
                field.setValue(1)
        self.ui.trialSpin.setSuffix(f" / {trial_count}" if trial_count > 1 else "")
        self.ui.loopScopeCombo.setVisible(trial_count > 1)

    def _prepare_file_display(self):
        recording = self._recording
        if recording is None:
            self._set_channels((), "µV")
            self._show_status("选择本地 EEG 文件后即可回放。")
        else:
            self._set_channels(recording.channel_names, recording.unit)
            self._show_status(f"{len(recording.channel_names)} 个通道 · {recording.sample_rate:g} Hz")
        self._render_file()

    def _restart_trial(self):
        self._seek(0)

    def _seek(self, value):
        if self._recording is None:
            return
        self._playback_revision += 1
        self._position = round(value * self._recording.sample_count / self.ui.positionSlider.maximum())
        if self._play_anchor is not None:
            self._play_anchor = (time.monotonic(), self._position)
        self._render_file()
        self._update_controls()

    def _loop_all_trials(self):
        return (
            self.ui.loopCheckBox.isChecked()
            and self._recording.trial_count > 1
            and self.ui.loopScopeCombo.currentIndex() == 0
        )

    def _tick(self):
        if self._stream is not None:
            if self._stream.sample_count != self._displayed_samples:
                first_read = not self._displayed_samples
                self._render_live()
                if first_read:
                    self._show_status(f"正在接收 Recorder · {self._stream.sample_rate:g} Hz")
                    self._update_controls()
            return
        if self._play_anchor is None:
            return

        started_at, start_sample = self._play_anchor
        recording = self._recording
        elapsed = time.monotonic() - started_at
        position = start_sample + int(elapsed * recording.sample_rate)
        sample_count = recording.sample_count
        looping = self.ui.loopCheckBox.isChecked()
        if looping and position > sample_count:
            self._playback_revision += 1
            elapsed_trials = (position - 1) // sample_count
            completed = elapsed_trials * sample_count
            self._play_anchor = (started_at + (completed - start_sample) / recording.sample_rate, 0)
            position -= completed
            if self._loop_all_trials():
                trial_spin = self.ui.trialSpin
                trial = (trial_spin.value() - 1 + elapsed_trials) % recording.trial_count + 1
                with QSignalBlocker(trial_spin):
                    trial_spin.setValue(trial)
        self._position = min(sample_count, position)
        self._render_file()
        if not looping and self._play_anchor is not None and self._position == sample_count:
            self._timer.stop()
            self._play_anchor = None
            end = "当前试次" if recording.trial_count > 1 else "文件"
            self._show_status(f"已播放到{end}末尾。")
            self._update_controls()

    def _refresh_waveform(self):
        self._configure_traces()
        if self._stream is not None:
            self._render_live()
        elif self.ui.sourceCombo.currentIndex() == self.FILE:
            self._render_file()

    def _render_live(self):
        stream = self._stream
        self._displayed_samples = stream.sample_count
        values = stream.read_recent_samples(self._selected_channel())
        self._draw_waveform(values, stream.sample_count, stream.sample_rate)

    def _render_file(self):
        recording = self._recording
        position = self._position
        with QSignalBlocker(self.ui.positionSlider):
            if recording is None:
                self.ui.positionSlider.setValue(0)
                self.ui.positionLabel.setText("0.0 / 0.0 s")
            else:
                progress = round(position / recording.sample_count * self.ui.positionSlider.maximum())
                self.ui.positionSlider.setValue(progress)
                self.ui.positionLabel.setText(
                    f"{position / recording.sample_rate:.1f} / {recording.sample_count / recording.sample_rate:.1f} s"
                )
        if recording is None or not position:
            self._clear_waveform()
            return

        start = max(0, position - max(1, round(recording.sample_rate * self.WINDOW_SECONDS)))
        try:
            values = recording.read_samples(
                start, position, self._selected_channel(),
                self.ui.targetSpin.value() - 1, self.ui.trialSpin.value() - 1,
            )
        except (OSError, ValueError, RuntimeError, IndexError) as error:
            self._timer.stop()
            self._play_anchor = None
            self._file_replay_requested = False
            self._show_status(f"读取波形失败（{error}）。")
            self._update_controls()
            return
        self._draw_waveform(values, position, recording.sample_rate)

    def _draw_waveform(self, values, position, rate):
        times = np.arange(position - len(values), position) / rate
        if len(values) and len(self._curves) > 1:
            values = np.asarray(values, dtype=float)
            finite = np.isfinite(values)
            low = np.nan_to_num(np.min(values, axis=0, where=finite, initial=np.inf), posinf=0)
            high = np.nan_to_num(np.max(values, axis=0, where=finite, initial=-np.inf), neginf=0)
            # 按各自的中心对齐，所有通道使用相同的幅值比例。
            scale = (high - low).max() or 1.0
            values = (values - (low + high) / 2.0) * (0.8 / scale) + self._offsets
        for curve, trace in zip(self._curves, values.T):
            curve.setData(times, trace, symbol="o" if len(trace) == 1 else None)
        right = max(self.WINDOW_SECONDS, position / rate)
        self._plot.setXRange(right - self.WINDOW_SECONDS, right, padding=0)

    def closeEvent(self, event):
        if self._recording is not None:
            self._recording.close()
            self._recording = None
            self._position = 0
            self.ui.filePathEdit.clear()
            self.ui.filePathEdit.setToolTip("")
            self._configure_trials()
        self._select_source(self.ui.sourceCombo.currentIndex())
        super().closeEvent(event)
