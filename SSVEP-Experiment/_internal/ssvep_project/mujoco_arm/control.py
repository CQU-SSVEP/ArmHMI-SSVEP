from dataclasses import dataclass
import math

import mujoco
import numpy as np
from numpy.typing import ArrayLike, NDArray


@dataclass(frozen=True)
class _JointMove:
    start_time: float
    duration: float
    start: NDArray[np.float64]
    target: NDArray[np.float64]


class PandaController:
    """Position control for the Menagerie Panda. Joint angles use radians and gripper widths use metres."""

    JOINT_NAMES = tuple(f"joint{number}" for number in range(1, 8))

    def __init__(self, model: mujoco.MjModel, data: mujoco.MjData):
        self.model = model
        self.data = data
        joints = [model.joint(name).id for name in self.JOINT_NAMES]
        self._arm_positions = model.jnt_qposadr[joints]
        self._arm_actuators = [model.actuator(f"actuator{number}").id for number in range(1, 8)]
        joint_limits = model.jnt_range[joints]
        actuator_limits = model.actuator_ctrlrange[self._arm_actuators]
        self._lower = np.maximum(joint_limits[:, 0], actuator_limits[:, 0])
        self._upper = np.minimum(joint_limits[:, 1], actuator_limits[:, 1])

        fingers = [model.joint(name).id for name in ("finger_joint1", "finger_joint2")]
        self._finger_positions = model.jnt_qposadr[fingers]
        self._width_min, self._width_max = model.jnt_range[fingers].sum(axis=0)
        self._gripper_id = model.actuator("actuator8").id
        self._gripper_ctrl_min, self._gripper_ctrl_max = model.actuator_ctrlrange[self._gripper_id]
        self._home_key = model.key("home").id
        self._move: _JointMove | None = None

    @property
    def home_joints(self):
        return self.model.key_qpos[self._home_key, self._arm_positions]

    @property
    def joint_angles(self):
        return self.data.qpos[self._arm_positions]

    @property
    def gripper_width(self):
        return float(self.data.qpos[self._finger_positions].sum())

    def reset_home(self):
        """Reset the simulated joints and controls to the model's home keyframe."""
        self._move = None
        mujoco.mj_resetDataKeyframe(self.model, self.data, self._home_key)
        mujoco.mj_forward(self.model, self.data)

    def validate_joint_target(self, angles: ArrayLike):
        target = np.asarray(angles, dtype=np.float64)
        if target.shape != (len(self.JOINT_NAMES),) or not np.isfinite(target).all():
            raise ValueError("Supply seven finite joint angles in radians.")
        out_of_range = np.flatnonzero((target < self._lower) | (target > self._upper))
        if out_of_range.size:
            index = out_of_range[0]
            low, high = np.rad2deg([self._lower[index], self._upper[index]])
            raise ValueError(f"{self.JOINT_NAMES[index]} is outside its range of {low:.2f} to {high:.2f} degrees.")
        return target

    def set_joint_target(self, angles: ArrayLike):
        """Send a position target immediately and cancel any active trajectory."""
        self.data.ctrl[self._arm_actuators] = self.validate_joint_target(angles)
        self._move = None

    def move_joints(self, angles: ArrayLike, duration: float):
        """Interpolate to a seven-joint target over the given simulation time in seconds."""
        target = self.validate_joint_target(angles).copy()
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("Motion duration must be positive and finite.")
        start = np.clip(self.data.ctrl[self._arm_actuators], self._lower, self._upper)
        self._move = _JointMove(self.data.time, duration, start, target)

    def validate_gripper_width(self, width: float):
        if not math.isfinite(width) or not self._width_min <= width <= self._width_max:
            raise ValueError(f"Gripper width must be between {self._width_min:.3f} and {self._width_max:.3f} m.")

    def set_gripper_width(self, width: float):
        """Set the target separation between the two fingers."""
        self.validate_gripper_width(width)
        fraction = (width - self._width_min) / (self._width_max - self._width_min)
        self.data.ctrl[self._gripper_id] = self._gripper_ctrl_min + fraction * (
            self._gripper_ctrl_max - self._gripper_ctrl_min
        )

    def hold_position(self):
        """Cancel the motion and hold the measured joint angles and gripper width."""
        self.set_joint_target(np.clip(self.joint_angles, self._lower, self._upper))
        self.set_gripper_width(float(np.clip(self.gripper_width, self._width_min, self._width_max)))

    def update(self):
        """Update the joint setpoint before calling mj_step."""
        move = self._move
        if move is None:
            return
        progress = min(1.0, max(0.0, (self.data.time - move.start_time) / move.duration))
        weight = progress**3 * (10.0 + progress * (-15.0 + 6.0 * progress))
        self.data.ctrl[self._arm_actuators] = move.start + (move.target - move.start) * weight
        if progress == 1.0:
            self._move = None
