import argparse
import math
from pathlib import Path
import time

import mujoco
import numpy as np

if __package__:
    from .control import PandaController
else:
    from control import PandaController


SCENE_PATH = Path(__file__).resolve().parent / "models" / "franka_emika_panda" / "scene.xml"
SETTLE_SECONDS = 0.7
VIEWER_FRAME_SECONDS = 1 / 60


class PandaSimulation:
    def __init__(self, seconds: float = 2.5, angles_degrees=None, gripper_width=None, *, scripted=True):
        self.model = mujoco.MjModel.from_xml_path(str(SCENE_PATH))
        self.data = mujoco.MjData(self.model)
        self.controller = PandaController(self.model, self.data)
        self.controller.reset_home()
        self._seconds = seconds
        self._pending_seconds = 0.0
        home = self.controller.home_joints
        if not scripted:
            self._moves = iter(())
        elif angles_degrees is not None or gripper_width is not None:
            target = home if angles_degrees is None else np.deg2rad(angles_degrees)
            self._moves = iter(((target, gripper_width),))
        else:
            self._moves = iter((
                (home + np.deg2rad([25, -15, 15, -20, 8, 15, 20]), 0.080),
                (home + np.deg2rad([-25, 17, -15, 12, -8, -15, -20]), 0.030),
                (home, 0.080),
            ))
        self.finished = False
        self._next_move_at = 0.0
        self._start_next_move()

    def _start_next_move(self):
        move = next(self._moves, None)
        if move is None:
            self.finished = True
            return
        angles, width = move
        self.controller.move_joints(angles, self._seconds)
        if width is not None:
            self.controller.set_gripper_width(width)
        self._next_move_at = self.data.time + self._seconds + SETTLE_SECONDS

    def step(self):
        if not self.finished and self.data.time >= self._next_move_at:
            self._start_next_move()
        self.controller.update()
        mujoco.mj_step(self.model, self.data)

    def advance(self, elapsed: float):
        """Advance fixed physics steps for a frame of wall-clock time."""
        timestep = self.model.opt.timestep
        self._pending_seconds += min(max(elapsed, 0.0), 0.1)
        steps = int(self._pending_seconds / timestep)
        for _ in range(steps):
            self.step()
        self._pending_seconds -= steps * timestep

    def open_viewer(self):
        from mujoco import viewer

        window = viewer.launch_passive(self.model, self.data)
        with window.lock():
            window.cam.lookat[:] = (0.2, 0.0, 0.45)
            window.cam.distance = 2.0
        return window


def run_viewer(simulation: PandaSimulation):
    with simulation.open_viewer() as window:
        previous_frame = time.perf_counter()
        while window.is_running():
            frame_start = time.perf_counter()
            with window.lock():
                simulation.advance(frame_start - previous_frame)
            previous_frame = frame_start
            window.sync()
            remaining = VIEWER_FRAME_SECONDS - (time.perf_counter() - frame_start)
            if remaining > 0:
                time.sleep(remaining)


def main():
    parser = argparse.ArgumentParser(description="Run a Franka Emika Panda simulation in MuJoCo.")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--viewer", dest="viewer", action="store_true", help="Open the interactive MuJoCo viewer.")
    display.add_argument("--headless", dest="viewer", action="store_false", help="Run the simulation without a window.")
    parser.set_defaults(viewer=not __package__)
    parser.add_argument("--seconds", type=float, default=2.5, help="Simulated seconds per movement.")
    parser.add_argument("--joints-deg", type=float, nargs=7, metavar="DEG", help="Target angles for joints 1–7.")
    parser.add_argument("--gripper-width", type=float, metavar="M", help="Target opening in metres (0–0.08).")
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error("--seconds must be positive and finite.")
    try:
        simulation = PandaSimulation(args.seconds, args.joints_deg, args.gripper_width)
    except ValueError as error:
        parser.error(str(error))

    if args.viewer:
        run_viewer(simulation)
    else:
        while not simulation.finished:
            simulation.step()

    print(f"Simulation time: {simulation.data.time:.2f} s")
    print("Joint angles (deg):", np.round(np.rad2deg(simulation.controller.joint_angles), 2))
    print(f"Gripper opening: {simulation.controller.gripper_width:.3f} m")


if __name__ == "__main__":
    main()
