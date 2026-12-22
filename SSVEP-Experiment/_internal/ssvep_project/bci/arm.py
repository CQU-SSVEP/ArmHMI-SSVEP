"""Where arm commands go. Feedback modules only name a command; this platform service sends it.

Only the local MuJoCo simulation is supported. A physical arm needs its own reviewed adapter.
"""
from importlib.util import find_spec

OUTPUTS = {"off": "不发送", "simulation": "仿真机械臂（MuJoCo）"}
SIMULATION_ACTIONS = ("LEFT", "RIGHT", "HOME")


def simulation_ready():
    """The simulation needs the optional mujoco package, which the base environment does not include."""
    return find_spec("mujoco") is not None


def simulated_arm():
    from mujoco_arm.receiver import PandaCodeReceiver
    return PandaCodeReceiver()


class ArmOutput:
    """One output per console. The simulation is created on first use and kept until the console closes."""

    def __init__(self, target="off", factory=simulated_arm):
        self.target = target
        self.factory = factory
        self.receiver = None

    @property
    def active(self):
        return self.target != "off"

    def describe(self):
        return OUTPUTS[self.target]

    def prepare(self, show=True):
        """Load the model before the first trial so a move never waits for it."""
        if not self.active:
            return
        if self.target == "simulation" and self.factory is simulated_arm and not simulation_ready():
            raise RuntimeError("仿真机械臂需要 mujoco。请安装后重启，或在系统设置中选择“不发送”")
        if self.receiver is None:
            self.receiver = self.factory()
        viewer = getattr(self.receiver, "_viewer", None)
        if show and hasattr(self.receiver, "toggle_viewer") and (viewer is None or not viewer.is_running()):
            self.receiver.toggle_viewer()

    def send(self, command):
        """Return (status, detail) for the record. Never raises for an unknown command."""
        if not self.active:
            return "not_sent", "系统设置中未开启机械臂输出"
        if command is None:
            return "no_command", "此结果没有对应指令"
        try:
            self.prepare(show=False)
            return "sent", self.receiver.receive(command)
        except Exception as exc:  # An unattended run keeps going; the record and the screen say what failed.
            return "failed", str(exc) or type(exc).__name__

    def hold(self):
        """Stop where the arm is, for a pause or the end of a run."""
        if self.receiver is not None:
            self.receiver.hold()

    def close(self):
        if self.receiver is not None:
            self.receiver.close()
            self.receiver = None
