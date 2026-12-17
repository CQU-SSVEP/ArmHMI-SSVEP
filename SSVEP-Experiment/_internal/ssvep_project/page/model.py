import math
from pathlib import Path
import re

from numpy.linalg import LinAlgError
from PySide6.QtCore import QTimer, Signal
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QHeaderView, QTableWidgetItem, QVBoxLayout, QWidget

from core.ssvep_decoder import Decoder


DEFAULT_FREQUENCIES = (7.5, 8.57, 10.0, 12.0, 15.0, 17.0)


class ModelPage(QWidget):
    recognition_changed = Signal(float)

    def __init__(self, loader, open_loader, parent=None):
        super().__init__(parent)
        self._loader = loader
        ui_path = Path(__file__).resolve().parents[1] / "ui" / "model.ui"
        self.ui = QUiLoader().load(str(ui_path), self)
        self.setWindowTitle(self.ui.windowTitle())
        self.resize(self.ui.size())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.ui.sourceLayout.setStretchFactor(self.ui.sourceLabel, 1)
        self.ui.scoresTable.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.ui.scoresTable.verticalHeader().hide()

        self._source = None
        self._decoder = None
        self._load_requested = False
        self._continuous = False
        self._last_window = None
        self._playback_revision = 0
        self._confirmed_frequency = None
        self._reset_candidate()
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._poll)

        self.ui.openLoaderButton.clicked.connect(open_loader)
        self.ui.loadModelButton.clicked.connect(self._load_model)
        self.ui.decodeButton.clicked.connect(self._decode)
        self.ui.continuousButton.clicked.connect(self._toggle_continuous)
        self.ui.algorithmCombo.currentIndexChanged.connect(self._settings_changed)
        self.ui.frequenciesEdit.textChanged.connect(self._settings_changed)
        self.ui.windowSpin.valueChanged.connect(self._settings_changed)
        self.ui.thresholdSpin.valueChanged.connect(self._settings_changed)
        self.ui.stableCountSpin.valueChanged.connect(self._stability_changed)
        self._refresh_input()
        self._update_controls()

    @staticmethod
    def _suggested_frequencies(info):
        return info.frequencies if info is not None and info.frequencies else DEFAULT_FREQUENCIES

    def _refresh_input(self):
        info = self._loader.decoding_input()
        source = info.source if info is not None else None
        revision = info.playback_revision if info is not None else 0
        self.ui.sourceLabel.setText(info.description if info is not None else "尚未加载 EEG 数据")
        frequencies = self._suggested_frequencies(info)
        self.ui.frequenciesEdit.setPlaceholderText(", ".join(f"{frequency:g}" for frequency in frequencies))
        if source is not self._source:
            self._source = source
            if info is not None and self._load_requested:
                self._bind_decoder(info)
            else:
                self._clear_decoder()
                if info is None:
                    status = "连续解码已开启，等待数据源。" if self._continuous else "请在数据加载器中选择 EEG 数据。"
                else:
                    status = "数据源已就绪，可加载模型。"
                self.ui.statusLabel.setText(status)
                self._update_controls()
        elif revision != self._playback_revision:
            self._reset_candidate()
        self._playback_revision = revision
        return info

    def _settings_changed(self):
        if self._load_requested:
            self._load_requested = False
            self._clear_decoder()
            self.ui.statusLabel.setText("解码配置已修改，请重新加载模型。")
            self._update_controls()

    def _stability_changed(self):
        self._reset_candidate()
        if self._continuous:
            self.ui.statusLabel.setText("等待新的识别窗口。")

    def _reset_candidate(self):
        self._candidate_frequency = None
        self._candidate_count = 0

    def _clear_decoder(self):
        self._decoder = None
        self._last_window = None
        self._clear_result()

    def _update_controls(self):
        self.ui.loadModelButton.setEnabled(self._source is not None)
        loaded = self._decoder is not None
        self.ui.decodeButton.setEnabled(loaded and not self._continuous)
        self.ui.continuousButton.setEnabled(loaded or self._continuous)
        self.ui.continuousButton.setText("停止连续解码" if self._continuous else "开始连续解码")

    def _load_model(self):
        info = self._refresh_input()
        if info is not None:
            self._load_requested = True
            self._bind_decoder(info)

    def _bind_decoder(self, info):
        self._clear_decoder()
        try:
            text = self.ui.frequenciesEdit.text().strip()
            if text:
                frequencies = tuple(float(part) for part in re.split(r"[,，、;；\s]+", text) if part)
            else:
                frequencies = self._suggested_frequencies(info)
            if (not frequencies or len(set(frequencies)) != len(frequencies)
                    or any(not math.isfinite(frequency) or frequency <= 0 for frequency in frequencies)):
                raise ValueError("候选频率须为互不重复的正数。")
            algorithm = self.ui.algorithmCombo.currentText()
            highest = max(frequencies)
            options = {
                "decoder_type": algorithm.lower(),
                "window_sec": self.ui.windowSpin.value(),
                "confidence_threshold": self.ui.thresholdSpin.value(),
                "n_harmonics": 2,
                "enable_bandpass": highest < 0.9 * info.sample_rate / 2,
                "bandpass_low": min(3.0, min(frequencies) * 0.5),
                "bandpass_high": max(40.0, highest * 1.1),
                "bandpass_order": 4,
                "enable_notch": all(abs(frequency - 50.0) >= 2 for frequency in frequencies),
                "notch_freq": 50.0,
                "notch_bw": 2.0,
            }
            self._decoder = Decoder(frequencies, info.sample_rate, options)
        except ValueError as error:
            status = f"当前数据源无法加载模型（{error}）"
        else:
            status = f"已加载 {algorithm} · {info.sample_rate:g} Hz"
        self.ui.statusLabel.setText(status)
        self._update_controls()

    def _toggle_continuous(self):
        if self._continuous:
            self._stop_continuous()
            return
        self._refresh_input()
        if self._decoder is None:
            return
        self._continuous = True
        self._last_window = None
        self._reset_candidate()
        self._update_controls()
        self._decode(follow=True)

    def _stop_continuous(self):
        self._continuous = False
        self._last_window = None
        self._reset_candidate()
        self._update_controls()
        self.ui.statusLabel.setText("已停止连续解码。")

    def _poll(self):
        if self._continuous:
            self._decode(follow=True)
        else:
            self._refresh_input()

    def _decode(self, follow=False):
        self._refresh_input()
        decoder = self._decoder
        if decoder is None:
            return
        try:
            window = self._loader.decoding_window(decoder.samples, follow=follow, previous=self._last_window if follow else None)
            if window is None or (window[1] is not None and len(window[1]) < decoder.samples):
                self._last_window = None
                self._clear_result()
                seconds = decoder.samples / decoder.rate
                self.ui.statusLabel.setText(f"等待至少 {seconds:g} 秒有效样本。请继续采集或回放，或缩短解码窗口。")
                return
            self._last_window, data = window
            if data is None:
                return
            result = decoder.classify(data)
        except (OSError, ValueError, RuntimeError, IndexError, LinAlgError) as error:
            self._clear_result()
            self.ui.statusLabel.setText(f"解码失败（{error}）")
            return

        if result is None:
            self._clear_result()
            self.ui.statusLabel.setText("当前窗口包含无效样本，无法解码。")
            return
        index, score, scores = result
        table = self.ui.scoresTable
        table.setRowCount(len(scores))
        for row, (frequency, candidate_score) in enumerate(zip(decoder.frequencies, scores)):
            table.setItem(row, 0, QTableWidgetItem(f"{frequency:g}"))
            table.setItem(row, 1, QTableWidgetItem(f"{candidate_score:.3f}"))
        frequency = decoder.frequencies[index] if index is not None else None
        if frequency is None:
            self.ui.resultLabel.setText(f"未识别 · 最高分数 {score:.3f}")
        else:
            self.ui.resultLabel.setText(f"识别频率 {frequency:g} Hz · 相关分数 {score:.3f}")
        if follow:
            self._confirm_if_stable(frequency)
        else:
            self.ui.statusLabel.setText("已解码当前窗口。请使用连续解码确认并发送结果。")

    def _confirm_if_stable(self, frequency):
        if frequency is None or frequency == self._confirmed_frequency:
            self._reset_candidate()
            self.ui.statusLabel.setText("连续解码中")
            return
        if frequency != self._candidate_frequency:
            self._candidate_frequency = frequency
            self._candidate_count = 0
        self._candidate_count += 1
        required = self.ui.stableCountSpin.value()
        if self._candidate_count < required:
            self.ui.statusLabel.setText(f"等待稳定 · {frequency:g} Hz 连续 {self._candidate_count}/{required} 次")
            return
        self._confirmed_frequency = frequency
        self._reset_candidate()
        self.ui.confirmedLabel.setText(f"已发送 {frequency:g} Hz")
        self.ui.statusLabel.setText("连续解码中")
        self.recognition_changed.emit(frequency)

    def _clear_result(self):
        self.ui.resultLabel.setText("识别结果 —")
        self.ui.scoresTable.setRowCount(0)
        self._reset_candidate()

    def showEvent(self, event):
        self._refresh_input()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        if not self._continuous:
            self._timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        if self._continuous:
            self._stop_continuous()
        self._timer.stop()
        super().closeEvent(event)
