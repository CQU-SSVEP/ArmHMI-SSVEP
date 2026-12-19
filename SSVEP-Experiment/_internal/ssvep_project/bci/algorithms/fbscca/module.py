from bci.algorithms.cca import CcaAlgorithm


def create(config, info):
    return CcaAlgorithm("fbscca", config, info)
