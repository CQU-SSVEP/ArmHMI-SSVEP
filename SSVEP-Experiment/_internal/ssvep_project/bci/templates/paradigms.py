"""复用准备组件和目标提示，按方案决定确认后是否继续取窗，并自己画提示画面。"""
from bci.components import CuedParadigm
from bci.drawing import write
from bci.modules import Paradigm, SignalInfo


class Trial(CuedParadigm):
    def __init__(self, config, rate):
        super().__init__(config, rate)
        self.full_trial = config.get("full_trial", True)

    def after_decision(self, decision):
        return "running" if self.full_trial else "feedback"

    def draw(self, painter, rect, scene):
        """画被试屏幕的一帧。返回 False 时用平台默认画面，整个方法删掉则全部用默认画面。

        scene.phase 是 "cue"（提示）、"stimulus"（刺激）或 "feedback"（反馈），
        scene.elapsed 是这一幕已过的秒数，scene.stimuli[scene.target] 是本试次的目标。
        """
        if scene.phase != "cue" or scene.target is None:
            return False
        write(painter, rect, f"请准备\n{scene.stimuli[scene.target].name}", rect.height() * .1)


def create(config: dict, info: SignalInfo) -> Paradigm:
    return Trial(config, info.rate)
