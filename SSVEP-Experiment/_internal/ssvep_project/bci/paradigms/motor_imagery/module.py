"""Cue one class, then let the participant imagine it. The picture is this module's own draw()."""
from bci.components import CuedParadigm
from bci.drawing import fixation, single
from bci.modules import Paradigm, SignalInfo


class Imagery(CuedParadigm):
    def __init__(self, config, rate):
        super().__init__(config, rate)
        self.show_name = config["show_name"]
        self.cross = config["during"] == "注视十字"

    def after_decision(self, decision):
        # An online decoder may answer several times. The imagery period always runs to its end.
        return "running"

    def draw(self, painter, rect, scene):
        if scene.target is None or (scene.phase == "stimulus" and self.cross):
            fixation(painter, rect)
        else:
            single(painter, rect, scene.stimuli[scene.target], scene, self.show_name)


def create(config: dict, info: SignalInfo) -> Paradigm:
    return Imagery(config, info.rate)
