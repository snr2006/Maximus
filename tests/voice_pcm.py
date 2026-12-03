"""A short synthetic vowel with moving formants and a specified 10 ms frame RMS."""
from array import array
import math


def voiced_frame(index, level):
    if not level:
        return array('h', [0]) * 160
    waveform = []
    for sample in range(160):
        t = (index * 160 + sample) / 16000
        phase = 2 * math.pi * 140 * t + 6 * math.sin(2 * math.pi * 4 * t)
        mix = (1 + math.sin(2 * math.pi * 5 * t)) / 2
        vowel_a = math.sin(4 * phase) + math.sin(11 * phase)
        vowel_b = math.sin(6 * phase) + .9 * math.sin(17 * phase)
        waveform.append(math.sin(phase) + mix * vowel_a + (1 - mix) * vowel_b)
    rms = math.sqrt(sum(value * value for value in waveform) / len(waveform))
    return array('h', (round(value * level / rms) for value in waveform))
