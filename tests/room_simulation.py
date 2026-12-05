"""A deterministic simulated room for the room echo calibration tests.

Everything is generated PCM on a virtual clock: no microphone, speaker, `say`,
quiet room or person is involved. The simulated speaker plays a speech-like
waveform whose in-RAM reference is exact; the simulated microphone hears room
noise, the playback delayed and attenuated (optionally with a reverberant tail,
distortion or clipping) and a simulated person's replies.
"""
from array import array
import math

import numpy as np

from voice import echo

RATE = 16000
FRAME = 160
FRAME_NS = 10_000_000
START_NS = 5_000_000_000


class VirtualClock:
    def __init__(self, start_ns=START_NS):
        self.ns = start_ns

    def __call__(self):
        return self.ns


def voice_waveform(seconds, *, pitch=140., seed=0, syllable_hz=4.):
    """Speech-like float waveform (RMS about .1): voiced harmonics in syllables with short gaps."""
    t = np.arange(int(seconds * RATE)) / RATE
    rng = np.random.default_rng(seed)
    wobble = 6 * np.sin(2 * np.pi * 3.1 * t + rng.uniform(0, 6))
    phase = 2 * np.pi * pitch * t + wobble
    mix = (1 + np.sin(2 * np.pi * 1.7 * t + rng.uniform(0, 6))) / 2
    wave = np.sin(phase) + mix * (np.sin(4 * phase) + np.sin(11 * phase)) + \
        (1 - mix) * (np.sin(6 * phase) + .9 * np.sin(17 * phase))
    envelope = np.clip(np.sin(np.pi * syllable_hz * t) ** 2 * 1.6, 0, 1)
    envelope *= (np.sin(np.pi * syllable_hz * t / 7) ** 2 > .03)  # a pause between "words"
    wave = wave * envelope
    rms = math.sqrt(float(np.mean(wave * wave))) or 1.
    return (wave / rms * .1).astype(np.float32)


def reply_waveform(seconds=.7, level=2500., seed=1):
    """A person's short reply at a given microphone RMS, with a 20 ms onset ramp."""
    wave = voice_waveform(seconds, pitch=112., seed=seed, syllable_hz=3.)
    ramp = np.minimum(1., np.arange(len(wave)) / (.02 * RATE))
    wave = wave * ramp
    return wave / .1 * level


class Person:
    """Replies after the cue and talks over each double-talk sentence, unless told otherwise."""

    def __init__(self, *, reply_level=2500., reaction_ms=350., interrupt_ms=700., replies=True,
                 interrupts=True, talks_during_echo=False):
        self.reply_level, self.reaction_ms, self.interrupt_ms = reply_level, reaction_ms, interrupt_ms
        self.replies, self.interrupts, self.talks_during_echo = replies, interrupts, talks_during_echo

    def heard(self, room, text, start_ns, end_ns):
        from voice import room_calibration as rc
        if text == rc.PHRASE_CUE and self.replies:
            room.add_speech(end_ns + int(self.reaction_ms * 1e6), self.reply_level, seed=len(room.speech) + 3)
        elif text in rc.DOUBLE_TALK_SENTENCES and self.interrupts:
            room.add_speech(start_ns + int(self.interrupt_ms * 1e6), self.reply_level, seed=len(room.speech) + 3)
        elif text in rc.ECHO_SENTENCES and self.talks_during_echo:
            room.add_speech(start_ns + int(600e6), self.reply_level, seed=len(room.speech) + 3)


class Room:
    def __init__(self, clock, *, noise_rms=40., echo_gain=.3, delay_ms=40., reverb=.0, distortion=.0,
                 silent=False, person=None, seed=7):
        self.clock = clock
        self.noise_rms, self.echo_gain, self.delay_ns = noise_rms, echo_gain, int(delay_ms * 1e6)
        self.reverb, self.distortion, self.silent = reverb, distortion, silent
        self.person = person or Person()
        self.rng = np.random.default_rng(seed)
        self.playback = []  # (waveform, start_ns, stop_ns)
        self.speech = []    # (waveform, start_ns)
        self.frames_read = 0

    def play(self, waveform, start_ns):
        self.playback.append([waveform, start_ns, start_ns + int(len(waveform) / RATE * 1e9)])

    def stop_playback(self, at_ns):
        for item in self.playback:
            item[2] = min(item[2], at_ns)

    def add_speech(self, start_ns, level, seed=1):
        self.speech.append((reply_waveform(level=level, seed=seed), start_ns))

    def _source(self, waveform, start_ns, stop_ns, times):
        index = np.round((times - start_ns) / 1e9 * RATE).astype(np.int64)
        valid = (index >= 0) & (index < len(waveform)) & (times < stop_ns)
        out = np.zeros(len(times))
        out[valid] = waveform[index[valid]]
        return out

    def read(self):
        start = self.clock.ns
        self.clock.ns += FRAME_NS
        self.frames_read += 1
        times = start + np.arange(FRAME) * (1e9 / RATE)
        signal = self.rng.normal(0, self.noise_rms, FRAME)
        for waveform, begin, stop in self.playback:
            if times[0] - self.delay_ns > stop + 2e9:
                continue
            direct = self._source(waveform, begin, stop, times - self.delay_ns)
            if self.reverb:
                direct = direct + self.reverb * self._source(waveform, begin, stop, times - self.delay_ns - 45e6) \
                    + self.reverb * .5 * self._source(waveform, begin, stop, times - self.delay_ns - 110e6)
            if self.distortion:
                direct = np.tanh(direct * (1 + self.distortion * 8)) / (1 + self.distortion * 8) * 1.0
            signal += self.echo_gain * 32768 * direct
        for waveform, begin in self.speech:
            signal += self._source(waveform, begin, math.inf, times)
        if self.silent:
            signal[:] = 0
        frame = array('h')
        frame.frombytes(np.clip(np.round(signal), -32768, 32767).astype(np.int16).tobytes())
        return frame, self.clock.ns


# Measured in the first physical room runs on this MacBook Air (December 5, 2026): room noise
# about -48 dBFS, own echo about -28 dBFS with a 46 ms path, "stop Maximus" about -24 dBFS.
LOUD_ROOM = {'noise_rms': 125., 'echo_gain': .4, 'reverb': .4, 'delay_ms': 46.}
LOUD_REPLY = 2060.


def detector_trial(*, seed=0, seconds=3.5, reply_at=None, reply_level=LOUD_REPLY, calibration=None, backends=(),
                   **room_options):
    """One clause played into a simulated room and fed to the production detector.

    A reply may start ``reply_at`` seconds into the clause. Returns ``(trial, onsets,
    true_onset_ns, threshold, noise_rms)``: ``trial`` is shaped like a calibration capture
    (usable by ``echo.fit_echo_envelope`` and ``echo.fit_calibration``), ``onsets`` are the
    detector's ``(onset_ns, decision_ns)`` with ``calibration``, and the true onset is the
    first of three 10 ms frames of the reply alone at the calibration's speech gate.
    """
    from voice.vad import StreamingVAD
    clock = VirtualClock()
    room = Room(clock, person=Person(replies=False, interrupts=False), seed=seed + 11, **room_options)
    threshold, noise_rms = echo.noise_threshold([room.read()[0] for _ in range(200)])
    waveform = voice_waveform(seconds, seed=seed)
    start = clock.ns + 200_000_000
    reference = echo.PlaybackReference(calibration)
    reference.append(waveform, RATE)
    reference.start_ns, reference.complete = start, True
    room.play(waveform, start)
    true_onset = None
    if reply_at is not None:
        begin = start + int(reply_at * 1e9)
        reply = reply_waveform(level=reply_level, seed=seed + 3)
        room.speech.append((reply, begin))
        gate = max(4 * noise_rms, 300.)
        levels = [math.sqrt(float(np.mean(reply[i:i + FRAME] ** 2))) for i in range(0, len(reply) - FRAME, FRAME)]
        first = next(i for i in range(len(levels) - 2) if min(levels[i:i + 3]) >= gate)
        true_onset = begin + first * FRAME_NS
    end_audio = start + int(seconds * 1e9)
    detector = StreamingVAD(threshold, backends=backends)
    trial = {'frames': [], 'ends': [], 'guards': [], 'reference': reference, 'onsets': [], 'flush_ns': [],
             'playback_end_ns': None, 'guard_end_ns': None, 'truncated': False}
    while clock.ns < end_audio + 500_000_000:
        frame, end_ns = room.read()
        guarded = start - 50_000_000 <= clock.ns and end_ns <= end_audio + 300_000_000
        onset = detector.feed(frame, playback=guarded, reference=reference if guarded else None, end_ns=end_ns)
        if onset is not None:
            trial['onsets'].append((onset, end_ns))
        trial['frames'].append(frame), trial['ends'].append(end_ns), trial['guards'].append(guarded)
        if guarded:
            trial['guard_end_ns'] = end_ns
        if trial['playback_end_ns'] is None and end_ns >= end_audio:
            trial['playback_end_ns'] = end_ns
    return trial, trial['onsets'], true_onset, threshold, noise_rms


def fit_room(*, trials=3, seed=100, backends=(), **room_options):
    """Fit a calibration (with its echo envelope) from simulated echo-only clauses."""
    made = [detector_trial(seed=seed + index, backends=backends, **room_options) for index in range(trials)]
    _, _, _, threshold, noise_rms = made[0]
    fit = [item[0] for item in made]
    envelope = echo.fit_echo_envelope(fit, noise_rms)
    return echo.fit_calibration(fit, noise_rms, ROUTE, threshold=threshold, backends=backends, envelope=envelope)


class FakeMicrophone:
    instances = []

    def __init__(self, room, fail_after=None):
        self.room, self.fail_after, self.closed, self.reads = room, fail_after, False, 0
        FakeMicrophone.instances.append(self)

    def read(self):
        if self.closed:
            raise RuntimeError('read after close')
        self.reads += 1
        if self.fail_after is not None and self.reads > self.fail_after:
            raise RuntimeError('simulated device failure')
        return self.room.read()

    def close(self):
        self.closed = True


class FakeVoice:
    """The Speaker contract the calibration uses, with an exact in-RAM reference.

    ``launch_ms`` models `say` launching and loading its voice before any audio (about
    1,000 ms on a MacBook Air). ``anchor`` says when the reference's ``start_ns`` is set:
    ``'audio'`` when the clause starts sounding (the Speaker's contract), ``'launch'`` at
    process launch (the defect found by the first physical run) or ``None`` (never).
    """

    def __init__(self, room, clock, *, seconds=1.6, available=True, reference=True, launch_ms=0., anchor='audio'):
        self.room, self.clock, self.seconds = room, clock, seconds
        self._available, self._reference = available, reference
        self.launch_ns, self.anchor = int(launch_ms * 1e6), anchor
        self.calibration = None
        self.current = None
        self.end_ns = None
        self._pending = None
        self.spoken, self.stops, self.closed = [], 0, False
        self.name = 'Simulated'

    def available(self):
        return self._available

    def speak(self, text):
        from voice import room_calibration as rc
        if self.closed:
            return False
        seconds = .4 if text == rc.PHRASE_CUE else self.seconds
        waveform = voice_waveform(seconds, seed=len(self.spoken))
        launched = self.clock.ns
        start = launched + self.launch_ns
        reference = echo.PlaybackReference(self.calibration)
        reference.append(waveform, RATE)
        reference.complete = True
        self._pending = None
        if self.anchor == 'launch':
            reference.start_ns = launched
        elif self.anchor == 'audio':
            self._pending = (reference, start)
        self.current = reference if self._reference else None
        self.end_ns = start + int(seconds * 1e9)
        self.room.play(waveform, start)
        self.spoken.append(text)
        self.room.person.heard(self.room, text, start, self.end_ns)
        self._anchor()
        return True

    def _anchor(self):
        if self._pending is not None and self.clock.ns >= self._pending[1]:
            self._pending[0].start_ns = self._pending[1]
            self._pending = None

    def is_speaking(self):
        self._anchor()
        return self.end_ns is not None and self.clock.ns < self.end_ns

    def echo_guard_active(self):
        return self.end_ns is not None and self.clock.ns < self.end_ns + 500_000_000

    def playback_reference(self):
        self._anchor()
        return self.current if self.echo_guard_active() else None

    def set_calibration(self, calibration):
        self.calibration = calibration

    def stop(self):
        self.stops += 1
        if self.end_ns is not None and self.clock.ns < self.end_ns:
            self.end_ns = self.clock.ns
            self.room.stop_playback(self.clock.ns)

    def close(self):
        self.stop()
        self.closed = True


ROUTE = {'input': {'uid': 'BuiltInMicrophoneDevice', 'name': 'MacBook Air Microphone', 'transport': 'bltn',
                   'source': 'imic'},
         'output': {'uid': 'BuiltInSpeakerDevice', 'name': 'MacBook Air Speakers', 'transport': 'bltn',
                    'source': 'ispk'}}
HEADPHONES = {'input': dict(ROUTE['input']),
              'output': {'uid': 'BuiltInHeadphoneOutputDevice', 'name': 'External Headphones',
                         'transport': 'bltn', 'source': 'hdpn'}}


def session(tmp, *, room_options=None, person=None, voice_options=None, route=ROUTE, routes=None,
            authorization='authorized', mic_options=None, **options):
    """Build a RoomCalibration wired to a fresh simulated room; returns (calibration, room, parts)."""
    from voice.room_calibration import RoomCalibration
    clock = VirtualClock()
    room = Room(clock, person=person, **(room_options or {}))
    parts = {'clock': clock, 'room': room, 'voices': [], 'mics': [], 'events': []}

    def microphone():
        mic = FakeMicrophone(room, **(mic_options or {}))
        parts['mics'].append(mic)
        return mic

    def voice(route_probe):
        made = FakeVoice(room, clock, **(voice_options or {}))
        parts['voices'].append(made)
        return made

    sequence = iter(routes) if routes is not None else None
    last = [route]

    def route_probe():
        if sequence is not None:
            last[0] = next(sequence, last[0])
        return last[0]

    states = iter(authorization) if isinstance(authorization, (list, tuple)) else None
    final = [authorization if states is None else None]

    def authorize():
        if states is not None:
            final[0] = next(states, final[0])
        return final[0]

    options.setdefault('environ', {})
    options.setdefault('calibration_path', tmp / 'voice_calibration.json')
    options.setdefault('backends', ())
    calibration = RoomCalibration(microphone=microphone, voice=voice, route_probe=route_probe,
                                  authorization=authorize, clock_ns=clock, progress=parts['events'].append,
                                  **options)
    return calibration, room, parts
