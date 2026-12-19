"""Feedback renders a preview. Only the interactive UI may play the file."""
from bci.tones import tone_file


def create(config, info):
    def cue(decision, directory):
        return tone_file(directory, "cue.wav", config.get("tone_hz", 660))
    return cue
