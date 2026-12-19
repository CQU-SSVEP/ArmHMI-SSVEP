"""把决策映射成一段确认音。播放由界面控制。"""
from bci.modules import Feedback, SignalInfo
from bci.tones import tone_file


def create(config: dict, info: SignalInfo) -> Feedback:
    tone_hz = config.get("tone_hz", 880)
    filename = __package__.split(".")[-1] + ".wav"

    def preview(decision, directory):
        return tone_file(directory, filename, tone_hz)

    return preview
