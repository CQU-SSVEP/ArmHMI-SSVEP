from contextlib import nullcontext
import re
import time

import numpy as np
from PySide6.QtCore import QObject, QTimer, Qt, Signal

from .simulate import PandaSimulation


DEFAULT_ACTIONS = {
    "LEFT": ("左摆", "25, -15, 15, -110, 8, 105, -25", "2.5", "80"),
    "RIGHT": ("右摆", "-25, 17, -15, -78, -8, 75, -65", "2.5", "30"),
    "HOME": ("回到初始位", "0, 0, 0, -90, 0, 90, -45", "2.5", "80"),
}


class PandaCodeReceiver(QObject):
    viewer_changed = Signal(bool)

    def __init__(self, legacy_actions=None, parent=None):
        super().__init__(parent)
        self._actions = DEFAULT_ACTIONS | (legacy_actions or {})
        self._simulation = None
        self._viewer = None
        self._last_tick = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

    def _get_simulation(self):
        if self._simulation is None:
            self._simulation = PandaSimulation(scripted=False)
        return self._simulation

    def receive(self, code):
        action = self._actions.get(code.upper())
        if action is None:
            raise ValueError(f"Panda 接收端暂无代号 {code} 对应的动作。")
        name, angle_text, seconds, width_text = action
        angles = np.deg2rad([float(token) for token in re.split(r"[,，\s]+", angle_text) if token])
        width = float(width_text) / 1000 if width_text else None
        controller = self._get_simulation().controller
        if width is not None:
            controller.validate_gripper_width(width)
        with self._viewer_lock():
            controller.move_joints(angles, float(seconds))
            if width is not None:
                controller.set_gripper_width(width)
        self._start_timer()
        return name or code

    def _start_timer(self):
        if not self._timer.isActive():
            self._last_tick = time.perf_counter()
            self._timer.start()

    def _viewer_lock(self):
        if self._viewer is not None and self._viewer.is_running():
            return self._viewer.lock()
        return nullcontext()

    def toggle_viewer(self):
        if self._viewer is not None and self._viewer.is_running():
            self._close_viewer()
            return
        self._viewer = self._get_simulation().open_viewer()
        self.viewer_changed.emit(True)
        self._start_timer()

    def _close_viewer(self):
        if self._viewer is not None:
            self._viewer.close()
            self._viewer = None
            self.viewer_changed.emit(False)

    def _tick(self):
        now = time.perf_counter()
        with self._viewer_lock():
            self._simulation.advance(now - self._last_tick)
        self._last_tick = now
        if self._viewer is not None:
            if self._viewer.is_running():
                self._viewer.sync()
            else:
                self._close_viewer()

    def hold(self):
        if self._simulation is not None:
            with self._viewer_lock():
                self._simulation.controller.hold_position()

    def close(self):
        self._timer.stop()
        self.hold()
        self._close_viewer()
