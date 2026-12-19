"""复用准备组件和目标提示，按方案决定确认后是否继续取窗。"""
from bci.components import CuedParadigm
from bci.modules import Paradigm, SignalInfo


class Trial(CuedParadigm):
    def __init__(self, config, rate):
        super().__init__(config, rate)
        self.full_trial = config.get("full_trial", False)

    def after_decision(self, decision):
        return "running" if self.full_trial else "feedback"


def create(config: dict, info: SignalInfo) -> Paradigm:
    return Trial(config, info.rate)
