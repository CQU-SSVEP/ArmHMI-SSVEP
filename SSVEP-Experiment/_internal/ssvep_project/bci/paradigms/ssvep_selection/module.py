"""Cued SSVEP replay with a single latched selection per trial."""
from bci.components import CuedParadigm
from bci.modules import Paradigm, SignalInfo


def create(config: dict, info: SignalInfo) -> Paradigm:
    return CuedParadigm(config, info.rate)
