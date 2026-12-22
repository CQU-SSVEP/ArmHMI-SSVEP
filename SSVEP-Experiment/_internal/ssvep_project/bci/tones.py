"""Create a short tapered tone without opening an audio device."""
import wave

import numpy as np


def duration(path):
    """Length of a WAV file in seconds. Raises ValueError if Windows could not play it."""
    try:
        with wave.open(str(path), "rb") as sound:
            return sound.getnframes() / sound.getframerate()
    except (OSError, EOFError, wave.Error, ZeroDivisionError) as exc:
        raise ValueError(f"无法读取提示音 {path}：{exc}") from exc


def tone_file(directory, filename, tone_hz):
    path = directory / filename
    if not path.exists():
        rate = 24000
        t = np.arange(int(rate * .18)) / rate
        tone = np.sin(2 * np.pi * tone_hz * t) * np.hanning(len(t))
        pcm = (tone * 6500).astype("<i2").tobytes()
        with wave.open(str(path), "wb") as output:
            output.setparams((1, 2, rate, 0, "NONE", ""))
            output.writeframes(pcm)
    return {"kind": "sound", "file": path.name}
