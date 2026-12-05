"""Match microphone frames against the local synthesized waveform in bounded RAM.

Phase 32 adds an explicit room calibration: a few bounded parameters derived from
measured room noise and speaker echo (never audio) that an explicit voice session
can seed into each clause's reference. Without a valid calibration for the current
audio route, every reference keeps the original defaults.
"""
from array import array
from collections import deque
from functools import lru_cache
import json
import math
import logging
import os
from pathlib import Path
import struct
import tempfile
import threading
import time

# Defaults used by every reference without a calibration (unchanged since Phase 26).
DEFAULT_FLOOR_RMS = .006
DEFAULT_MARGIN = 2.2
CALIBRATION_VERSION = 1
CALIBRATION_PATH = Path(__file__).resolve().parents[1] / 'data' / 'voice_calibration.json'
MAX_CALIBRATION_BYTES = 8192
# Safe bounds for every derived parameter. A raised floor or margin can only make the
# detector more conservative within these limits; it can never disable interruption.
BOUNDS = {'floor_rms': (.006, .02), 'margin': (2.2, 3.5), 'echo_gain': (.001, 4.),
          'delay_samples': (0, 2400)}
MARGINS = (2.2, 2.6, 3.0, 3.5)
PRIOR_GAINS, PRIOR_DELAYS = 8, 5
# Optional echo-envelope model fitted by a calibration run (see fit_echo_envelope). The live
# detector treats a 10 ms slice as the person speaking when it is louder than the echo that
# the reference's last 300 ms predicts, by the fitted safety factor plus ENVELOPE_STRICT_DB.
ENVELOPE_TAPS = 30  # 300 ms of 10 ms frames: output delay plus the room's reverberant tail
ENVELOPE_STRICT_DB = (3., 4.5, 6., 9.)  # searched from the most sensitive; the fit trials decide
ENVELOPE_BOUNDS = {'envelope_safety': (1., 1000.), 'envelope_strict_db': (3., 9.)}
# The envelope's total power gain must agree with the coherent echo gain within 20 dB either way,
# so a stored model can never predict (almost) no echo for a route that has one.
ENVELOPE_GAIN_AGREEMENT = 100.
# Written before any room was measured, from AGENTS.md (onset to flush and abort under
# 100 ms) and the existing recorded-echo regression (zero false onsets on own playback).
CRITERIA = {
    'noise_seconds': 2.0,
    'min_fit_echo_trials': 3, 'min_validation_echo_trials': 3,
    'validation_false_interruptions_max': 0,
    'min_speech_clips': 2, 'min_mixtures': 4, 'mixture_detection_min_fraction': 1.0,
    'decision_latency_p95_max_ms': 97.0,  # 100 ms minus the Phase 31 local abort p95 (2.88 ms)
    'min_double_talk_usable': 4, 'double_talk_detection_min_fraction': .8,
    'double_talk_false_interruptions_max': 0,
    'coupling_min_db': 6.0, 'clip_fraction_max': .001, 'silent_rms_dbfs': -90.0,
    'onset_tolerance_ms': 30.0, 'detection_window_ms': 1000.0,
    # The live double-talk outcomes depend on the after-the-fact onset estimate, so it
    # must itself be shown sound on the same room: no detection on held-out echo-only
    # trials and a bounded error on the mixtures, where the onset is known.
    'onset_estimator_echo_false_max': 0, 'onset_estimate_error_p95_max_ms': 50.0,
}


@lru_cache(maxsize=1)
def _numpy():
    try:
        import numpy
        return numpy
    except ImportError:
        return None


class PlaybackReference:
    rate = 4000

    def __init__(self, calibration=None):
        self.samples = array('f')
        self.source_frames = 0
        self.lock = threading.Lock()
        self.start_ns = None
        self.gains = deque(maxlen=100)
        self.delays = deque(maxlen=35)
        self.recent = array('f')
        self.available = _numpy() is not None
        self.complete = False  # set once the renderer has delivered the whole clause
        self.floor, self.margin = DEFAULT_FLOOR_RMS, DEFAULT_MARGIN
        self.calibrated = calibration is not None
        self.envelope = None
        if calibration is not None:
            # A validated room calibration replaces the per-clause learning phase with
            # measured priors; live coherent matches still outnumber them within a clause.
            self.floor, self.margin = calibration['floor_rms'], calibration['margin']
            self.gains.extend([calibration['echo_gain']] * PRIOR_GAINS)
            self.delays.extend([int(calibration['delay_samples'])] * PRIOR_DELAYS)
            self.envelope = envelope_model(calibration)

    def near_end(self, power, end_ns):
        """With a calibrated envelope: is a 10 ms microphone slice ending at ``end_ns`` louder
        than this clause's predicted echo? None without a model or a rendered reference.

        ``power`` is the slice's mean square in 16-bit units. The prediction is the fitted
        energy response applied to the reference's power over the preceding 300 ms, plus the
        calibrated room noise, times the fitted safety factor and the strict margin.
        """
        model = self.envelope
        np = _numpy()
        if model is None or np is None or self.start_ns is None or not self.available:
            return None
        index = (end_ns - self.start_ns) // FRAME_NS
        if index < 0:
            return None
        width = self.rate // 100
        taps = len(model['response'])
        low = max(0, index - taps)  # reference frames low .. index - 1 can still echo now
        with self.lock:
            rendered = len(self.samples) // width
            if not self.complete and index > rendered:
                return None  # not rendered this far yet: never predict silence for unseen audio
            samples = np.frombuffer(self.samples[low * width:min(index, rendered) * width],
                                    dtype=np.float32).astype(np.float64)
        powers = np.zeros(taps)  # powers[k]: reference frame index - 1 - k, as in _envelope_rows
        count = len(samples) // width
        if count:
            frames = np.mean(samples[:count * width].reshape(count, width) ** 2, axis=1)
            powers[index - 1 - (low + np.arange(count))] = frames
        expected = (float(powers @ model['response']) + model['noise_power']) * model['safety']
        return power >= model['strict'] * expected

    def append(self, pcm, sample_rate):
        """Append normalized mono samples. Each clause can retain up to 90 seconds."""
        np = _numpy()
        if np is None or not len(pcm):
            return
        with self.lock:
            end = self.source_frames + len(pcm)
            stop = min(math.ceil(end * self.rate / sample_rate), self.rate * 90)
            if stop > len(self.samples):
                positions = np.arange(len(self.samples), stop) * (sample_rate / self.rate) - self.source_frames
                selected = np.clip(positions.astype(int), 0, len(pcm) - 1)
                self.samples.frombytes(np.asarray(pcm, dtype=np.float32)[selected].tobytes())
            self.source_frames = end

    def echoes(self, frame, end_ns):
        """Return True for playback, False for near-end evidence, None without a reference."""
        np = _numpy()
        if np is None or self.start_ns is None:
            return None
        at = int((end_ns - self.start_ns) * self.rate / 1e9)
        here = np.asarray(frame, dtype=np.float32)[::4] / 32768.
        self.recent.frombytes(here.tobytes())
        if len(self.recent) > 240:
            del self.recent[:-240]
        mic = np.frombuffer(self.recent, dtype=np.float32)
        width = len(mic)
        start = max(0, at - width - 2400)
        with self.lock:
            if not self.available or at > len(self.samples) + 2400:
                return None
            window = np.frombuffer(self.samples[start:max(0, at + 640)], dtype=np.float32)
        if len(window) < width or width < 80:
            return None
        mic_energy = float(mic @ mic)
        if mic_energy < 1e-8:
            return True
        # Normalized correlation tolerates gain, sample offsets and phase inversion.
        energy = np.concatenate(([0.], np.cumsum(window * window, dtype=np.float64)))
        norms = np.maximum(energy[width:] - energy[:-width], 1e-10)
        dots = np.correlate(window, mic, 'valid')
        correlations = np.abs(dots) / np.sqrt(norms * mic_energy)
        peak = int(np.argmax(correlations))
        coherence = float(correlations[peak])
        offset = at - (start + peak + width)
        if coherence >= .42:
            self.delays.append(offset)
            self.gains.append(math.sqrt(mic_energy / norms[peak]))
            return True
        delay = sorted(self.delays)[len(self.delays)//2] if self.delays else 0
        predicted = at - delay - width - start
        lower, upper = max(0, predicted - 240), min(len(norms), predicted + 241)
        local = norms[lower:upper] if upper > lower else norms
        far_energy = float(np.max(local))
        if not self.gains:
            # While learning the acoustic path, a quiet reference permits immediate interruption.
            return far_energy / width > .00009
        gain = sorted(self.gains)[int(.8 * (len(self.gains) - 1))]
        return mic_energy <= max(width * (self.floor ** 2), far_energy * (self.margin * gain) ** 2)


@lru_cache(maxsize=1)
def _native():
    """Load the system AVFAudio framework through the desktop's existing PyObjC bridge."""
    import ctypes
    import ctypes.util
    import objc
    import Foundation
    objc.loadBundle('AVFAudio', {}, bundle_path='/System/Library/Frameworks/AVFAudio.framework')
    objc.registerMetaDataForSelector(b'AVSpeechSynthesizer', b'writeUtterance:toBufferCallback:',
        {'arguments': {3: {'callable': {'retval': {'type': b'v'},
         'arguments': {0: {'type': b'^v'}, 1: {'type': b'@'}}}}}})
    library = ctypes.CDLL(ctypes.util.find_library('objc'))
    library.sel_registerName.argtypes = [ctypes.c_char_p]
    library.sel_registerName.restype = ctypes.c_void_p
    channel = library.sel_registerName(b'floatChannelData')
    get_channels = ctypes.CFUNCTYPE(ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
                                    ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', library))
    return (objc, Foundation, objc.lookUpClass('AVSpeechSynthesizer'), objc.lookUpClass('AVSpeechUtterance'),
            objc.lookUpClass('AVSpeechSynthesisVoice'), get_channels, channel)


class ReferenceRenderer:
    """One replaceable in-memory render job. Audio is never sent to an output device."""
    def __init__(self, calibration=None, route_probe=None):
        self.condition = threading.Condition()
        self.current = self.job = self.thread = None
        self.closed = False
        self.calibration = calibration
        self.route_probe = route_probe
        self.route_mismatch = False

    def clause_calibration(self):
        """The calibration for the next clause, or None after an incompatible route change."""
        calibration = self.calibration
        if calibration is None:
            return None
        if self.route_probe is not None:
            try:
                key = route_key(self.route_probe())
            except Exception:
                key = None
            if key != calibration['route_key']:
                if not self.route_mismatch:
                    logging.getLogger(__name__).info('Audio route changed; room echo calibration not applied')
                self.route_mismatch = True
                return None
        self.route_mismatch = False
        return calibration

    def begin(self, text, voice):
        if _numpy() is None:
            return None
        calibration = self.clause_calibration()
        with self.condition:
            if self.closed:
                return None
            reference = PlaybackReference(calibration)
            self.current = reference
            self.job = (text, voice, reference)
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, name='maximus-echo-reference', daemon=True)
                try:
                    self.thread.start()
                except RuntimeError:
                    self.current = self.job = self.thread = None
                    return None
            self.condition.notify()
            return reference

    def finish(self, reference):
        with self.condition:
            if self.current is reference:
                self.current = self.job = None

    def _run(self):
        while True:
            with self.condition:
                if not self.condition.wait_for(lambda: self.closed or self.job is not None, timeout=2) or self.closed:
                    self.thread = None
                    return
                text, voice, reference = self.job
                self.job = None
            try:
                self._render(text, voice, reference)
            except Exception as error:
                # Optional native synthesis failure selects the energy reference for this clause.
                reference.available = False
                logging.getLogger(__name__).debug('Playback reference unavailable (%s)', type(error).__name__)

    def _render(self, text, name, reference):
        objc, foundation, synth_class, utterance_class, voices, get_channels, selector = _native()
        np = _numpy()
        with objc.autorelease_pool():
            voice = next((v for v in voices.speechVoices() if v.name() == name.split(' (')[0]), None)
            if voice is None:
                reference.available = False
                return
            utterance = utterance_class.speechUtteranceWithString_(text)
            utterance.setVoice_(voice)
            synth = synth_class.alloc().init()
            done = threading.Event()
            def receive(buffer):
                count = buffer.frameLength()
                if not count:
                    done.set()
                elif self.current is reference and reference.available:
                    if buffer.format().commonFormat() != 1:
                        reference.available = False
                        return
                    channels = get_channels(objc.pyobjc_id(buffer), selector)
                    if channels:
                        reference.append(np.ctypeslib.as_array(channels[0], shape=(count,)), buffer.format().sampleRate())
            synth.writeUtterance_toBufferCallback_(utterance, receive)
            deadline = time.monotonic() + 8
            loop = foundation.NSRunLoop.currentRunLoop()
            while not done.is_set() and self.current is reference and time.monotonic() < deadline:
                loop.runUntilDate_(foundation.NSDate.dateWithTimeIntervalSinceNow_(.015))
            if not done.is_set():
                synth.stopSpeakingAtBoundary_(0)
            reference.complete = done.is_set()
            if not reference.samples:
                reference.available = False

    def close(self):
        with self.condition:
            self.current = self.job = None
            self.closed = True
            thread = self.thread
            self.condition.notify()
        if thread and thread is not threading.current_thread():
            thread.join(1)


# ---------------------------------------------------------------------------
# Phase 32: room calibration model, audio route, persistence and analysis.
# ---------------------------------------------------------------------------
FRAME_SAMPLES, FRAME_NS = 160, 10_000_000


def _fourcc(code):
    return struct.unpack('>I', code.encode('latin1'))[0]


def _fourcc_text(value):
    if value is None:
        return None
    text = struct.pack('>I', value).decode('latin1')
    return text if text.isprintable() else str(value)


@lru_cache(maxsize=1)
def _core_audio():
    import ctypes
    import ctypes.util

    class Address(ctypes.Structure):
        _fields_ = [('selector', ctypes.c_uint32), ('scope', ctypes.c_uint32), ('element', ctypes.c_uint32)]

    audio = ctypes.CDLL(ctypes.util.find_library('CoreAudio'))
    foundation = ctypes.CDLL(ctypes.util.find_library('CoreFoundation'))
    audio.AudioObjectGetPropertyData.argtypes = [ctypes.c_uint32, ctypes.POINTER(Address), ctypes.c_uint32,
                                                 ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    audio.AudioObjectGetPropertyData.restype = ctypes.c_int32
    foundation.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    foundation.CFStringGetCString.restype = ctypes.c_bool
    foundation.CFRelease.argtypes = [ctypes.c_void_p]
    return ctypes, audio, foundation, Address


def current_route():
    """Read (never change) the default input and output devices; None when unavailable."""
    try:
        ctypes, audio, foundation, Address = _core_audio()
    except (OSError, AttributeError, TypeError):
        return None

    def number(device, selector, scope='glob'):
        value, size = ctypes.c_uint32(), ctypes.c_uint32(4)
        address = Address(_fourcc(selector), _fourcc(scope), 0)
        status = audio.AudioObjectGetPropertyData(device, ctypes.byref(address), 0, None,
                                                  ctypes.byref(size), ctypes.byref(value))
        return value.value if status == 0 else None

    def text(device, selector):
        ref, size = ctypes.c_void_p(), ctypes.c_uint32(ctypes.sizeof(ctypes.c_void_p))
        address = Address(_fourcc(selector), _fourcc('glob'), 0)
        status = audio.AudioObjectGetPropertyData(device, ctypes.byref(address), 0, None,
                                                  ctypes.byref(size), ctypes.byref(ref))
        if status or not ref.value:
            return None
        try:
            buffer = ctypes.create_string_buffer(256)
            ok = foundation.CFStringGetCString(ref, buffer, 256, 0x08000100)
            return buffer.value.decode('utf-8', 'replace') if ok else None
        finally:
            foundation.CFRelease(ref)

    route = {}
    for side, selector, scope in (('input', 'dIn ', 'inpt'), ('output', 'dOut', 'outp')):
        device = number(1, selector)
        if not device:
            return None
        route[side] = {'uid': text(device, 'uid '), 'name': text(device, 'lnam'),
                       'transport': _fourcc_text(number(device, 'tran')),
                       'source': _fourcc_text(number(device, 'ssrc', scope))}
    return route


def route_key(route):
    """Stable identity of an audio route: device UIDs and selected data sources."""
    if not route:
        return None
    try:
        return '|'.join(str(route[side].get(name) or '-') for side in ('input', 'output')
                        for name in ('uid', 'source'))
    except (KeyError, AttributeError, TypeError):
        return None


def possible_headphones(route):
    output = (route or {}).get('output') or {}
    return output.get('source') == 'hdpn' or output.get('transport') == 'blue'


def validate_calibration(data):
    """Return a normalized copy of a derived-parameter calibration, or None."""
    if not isinstance(data, dict) or data.get('version') != CALIBRATION_VERSION:
        return None
    result = {'version': CALIBRATION_VERSION}
    for name, (low, high) in BOUNDS.items():
        value = data.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or not low <= value <= high:
            return None
        result[name] = float(value)
    result['delay_samples'] = int(round(result['delay_samples']))
    key = data.get('route_key')
    if not isinstance(key, str) or not 0 < len(key) <= 1024:
        return None
    result['route_key'] = key
    created = data.get('created')
    if isinstance(created, str) and len(created) <= 40:
        result['created'] = created
    noise = data.get('noise_dbfs')
    if isinstance(noise, (int, float)) and not isinstance(noise, bool) and math.isfinite(noise) and -200 < noise <= 0:
        result['noise_dbfs'] = round(float(noise), 2)
    if not _validate_envelope(data, result):
        return None
    return result


def _validate_envelope(data, result):
    """Copy a calibration's optional envelope model into ``result``; False if it is unsafe."""
    names = ('envelope_response', *ENVELOPE_BOUNDS)
    if not any(name in data for name in names):
        return True
    response = data.get('envelope_response')
    if not isinstance(response, list) or len(response) != ENVELOPE_TAPS or 'noise_dbfs' not in result:
        return False
    values = []
    for value in response:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            return False
        values.append(float(value))
    coherent = (result['echo_gain'] * 32768) ** 2
    if not coherent / ENVELOPE_GAIN_AGREEMENT <= sum(values) <= coherent * ENVELOPE_GAIN_AGREEMENT:
        return False
    for name, (low, high) in ENVELOPE_BOUNDS.items():
        value = data.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or not low <= value <= high:
            return False
        result[name] = float(value)
    result['envelope_response'] = values
    return True


def envelope_model(calibration):
    """The live detector's echo-envelope model from a validated calibration, or None."""
    response = (calibration or {}).get('envelope_response')
    np = _numpy()
    if response is None or np is None or calibration.get('noise_dbfs') is None:
        return None
    return {'response': np.asarray(response, dtype=np.float64), 'safety': calibration['envelope_safety'],
            'strict': 10 ** (calibration['envelope_strict_db'] / 10),
            'noise_power': (10 ** (calibration['noise_dbfs'] / 20) * 32768) ** 2}


def load_calibration(route, path=CALIBRATION_PATH):
    """Return (calibration, reason) for the given current route (never applied without one).

    reason is applied, none, invalid, unreadable, route_unavailable or route_changed.
    """
    try:
        with open(path, 'rb') as handle:
            raw = handle.read(MAX_CALIBRATION_BYTES + 1)
    except FileNotFoundError:
        return None, 'none'
    except OSError:
        return None, 'unreadable'
    try:
        data = json.loads(raw) if len(raw) <= MAX_CALIBRATION_BYTES else None
    except ValueError:
        data = None
    calibration = validate_calibration(data)
    if calibration is None:
        return None, 'invalid'
    key = route_key(route)
    if key is None:
        return None, 'route_unavailable'
    if key != calibration['route_key']:
        return None, 'route_changed'
    return calibration, 'applied'


def save_calibration(calibration, path=CALIBRATION_PATH):
    """Atomically replace the stored calibration with a validated one (mode 0600)."""
    valid = validate_calibration(calibration)
    if valid is None:
        raise ValueError('Refusing to store an invalid room calibration')
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix='.voice_calibration.', suffix='.tmp', dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump(valid, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return valid


def dbfs(rms):
    """RMS in dB relative to int16 full scale; None for digital silence."""
    return round(20 * math.log10(rms / 32768), 2) if rms > 0 else None


def level_stats(frames):
    np = _numpy()
    data = np.frombuffer(b''.join(frame.tobytes() for frame in frames), dtype=np.int16).astype(np.float64)
    if not len(data):
        return {'samples': 0, 'rms': 0., 'rms_dbfs': None, 'peak': 0, 'clipped_fraction': 0.}
    rms = math.sqrt(float(np.mean(data * data)))
    return {'samples': int(len(data)), 'rms': rms, 'rms_dbfs': dbfs(rms), 'peak': int(np.max(np.abs(data))),
            'clipped_fraction': float(np.mean(np.abs(data) >= 32700))}


def frame_rms(frame):
    np = _numpy()
    data = np.frombuffer(frame.tobytes(), dtype=np.int16).astype(np.float64)
    return math.sqrt(float(np.mean(data * data))) if len(data) else 0.


def noise_threshold(noise_frames):
    """The StreamingVAD threshold the live listener derives from its noise interval."""
    levels = sorted(frame_rms(frame) for frame in noise_frames)
    median = levels[len(levels) // 2] if levels else 0.
    return max(150., median * 3.5), median


def clone_reference(reference, calibration):
    copy = PlaybackReference(calibration)
    with reference.lock:
        copy.samples = array('f', reference.samples)
    copy.source_frames = reference.source_frames
    copy.start_ns = reference.start_ns
    copy.available = reference.available
    copy.complete = reference.complete
    return copy


def replay(trial, calibration, *, threshold, backends=None, mixed=None):
    """Run the production detector offline over a captured trial.

    Returns ([(onset_ns, decision_ns)], reference). ``decision_ns`` is the end of the
    frame on which the detector reported the onset, i.e. when an interruption would fire.
    """
    from voice.vad import StreamingVAD
    reference = clone_reference(trial['reference'], calibration)
    detector = StreamingVAD(threshold, backends=backends)
    onsets = []
    frames = mixed if mixed is not None else trial['frames']
    guards = trial.get('guards')
    for index, (frame, end_ns) in enumerate(zip(frames, trial['ends'])):
        # Live captures record the listener's own guard state per frame.
        guarded = guards[index] if guards is not None else end_ns <= trial['guard_end_ns']
        onset = detector.feed(frame, playback=guarded, reference=reference if guarded else None, end_ns=end_ns)
        if onset is not None:
            onsets.append((onset, end_ns))
    return onsets, reference


def nearest_rank(values, q):
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[max(0, min(len(ordered), math.ceil(q / 100 * len(ordered))) - 1)]


def echo_coupling(trial, noise_rms):
    """Echo level while Maximus speaks, relative to room noise (dB)."""
    playing = [frame for frame, end in zip(trial['frames'], trial['ends'])
               if trial['reference'].start_ns <= end <= trial['playback_end_ns']]
    stats = level_stats(playing)
    coupling = None
    if stats['rms'] > 0 and noise_rms > 0:
        coupling = round(20 * math.log10(stats['rms'] / noise_rms), 2)
    elif stats['rms'] > 0:
        coupling = math.inf
    return stats, coupling


def fit_calibration(fit_trials, noise_rms, route, *, threshold, backends=None, envelope=None):
    """Derive bounded parameters from echo-only trials; returns (calibration, reason).

    With ``envelope`` (``fit_echo_envelope`` on the same trials) the calibration also carries
    the echo-envelope model for the live detector, at the most sensitive strict margin that
    still raises no interruption on any fit trial; without one that passes, it carries none.
    """
    gains, delays = [], []
    for trial in fit_trials:
        _, reference = replay(trial, None, threshold=threshold, backends=backends)
        gains.extend(reference.gains)
        delays.extend(reference.delays)
    if len(gains) < 10 or not delays:
        return None, 'insufficient_alignment'
    low, high = BOUNDS['echo_gain']
    gain = min(high, max(low, nearest_rank(gains, 80)))
    delay = min(BOUNDS['delay_samples'][1], max(0, sorted(delays)[len(delays) // 2]))
    floor = min(BOUNDS['floor_rms'][1], max(BOUNDS['floor_rms'][0], 4 * noise_rms / 32768))
    for margin in MARGINS:
        candidate = {'version': CALIBRATION_VERSION, 'floor_rms': floor, 'margin': margin, 'echo_gain': gain,
                     'delay_samples': int(delay), 'route_key': route_key(route) or 'unknown',
                     'created': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                     'noise_dbfs': dbfs(noise_rms) if noise_rms > 0 else -199.}
        candidate = validate_calibration(candidate)
        if candidate is None:
            return None, 'out_of_bounds'
        if not any(replay(trial, candidate, threshold=threshold, backends=backends)[0] for trial in fit_trials):
            return _with_envelope(candidate, envelope, fit_trials, threshold, backends), 'fitted'
    return None, 'echo_not_rejected'


def _with_envelope(candidate, envelope, fit_trials, threshold, backends):
    """Add the envelope model at the most sensitive strict margin that stays silent on the fit trials."""
    if envelope is None or candidate.get('noise_dbfs') is None:
        return candidate
    for strict_db in ENVELOPE_STRICT_DB:
        trial_candidate = validate_calibration({
            **candidate, 'envelope_response': [float(f'{value:.6g}') for value in envelope['response']],
            'envelope_safety': float(f"{envelope['safety']:.6g}"), 'envelope_strict_db': strict_db})
        if trial_candidate is None:
            return candidate  # outside the safe bounds: keep the coherence-only calibration
        if not any(replay(trial, trial_candidate, threshold=threshold, backends=backends)[0] for trial in fit_trials):
            return trial_candidate
    return candidate


def speech_segment(frames, noise_rms, *, lead=2, max_frames=120):
    """Locate near-end speech in a clip recorded without playback (energy onset)."""
    gate = max(4 * noise_rms, 300.)
    levels = [frame_rms(frame) for frame in frames]
    for index in range(len(levels) - 2):
        if min(levels[index:index + 3]) >= gate:
            start = max(0, index - lead)
            segment = frames[start:index + max_frames]
            voiced = [frame for frame, level in zip(segment, levels[start:]) if level >= gate]
            return {'frames': segment, 'lead': index - start, 'onset_ms': index * 10,
                    'speech_dbfs': level_stats(voiced)['rms_dbfs'], 'voiced_ms': 10 * len(voiced)}
    return None


def mix_frames(frames, segment, at):
    np = _numpy()
    mixed = list(frames)
    for offset, extra in enumerate(segment):
        index = at + offset
        if index >= len(mixed):
            break
        total = np.frombuffer(mixed[index].tobytes(), dtype=np.int16).astype(np.int32) + \
            np.frombuffer(extra.tobytes(), dtype=np.int16).astype(np.int32)
        frame = array('h')
        frame.frombytes(np.clip(total, -32768, 32767).astype(np.int16).tobytes())
        mixed[index] = frame
    return mixed


def judge_onsets(onsets, true_onset_ns, *, tolerance_ms, window_ms):
    """Classify detector output around a known near-end onset."""
    early = [onset for onset, _ in onsets if onset < true_onset_ns - tolerance_ms * 1e6]
    if early:
        return {'outcome': 'false_interruption', 'latency_ms': None}
    for onset, decision in onsets:
        if decision <= true_onset_ns + window_ms * 1e6:
            return {'outcome': 'detected', 'latency_ms': round((decision - true_onset_ns) / 1e6, 2)}
    return {'outcome': 'missed', 'latency_ms': None}


def evaluate_mixtures(trials, clips, calibration, *, threshold, backends=None, position=.35, estimator=None,
                      noise_rms=None):
    """Mix each recorded phrase into each held-out echo trial at a known onset and replay.

    With an ``estimator`` (``fit_echo_envelope``), each row also reports how far the
    after-the-fact onset estimate used for live double-talk lands from the known onset.
    """
    rows = []
    for trial_index, trial in enumerate(trials):
        playing = [index for index, end in enumerate(trial['ends'])
                   if trial['reference'].start_ns <= end <= trial['playback_end_ns']]
        if len(playing) < 20:
            continue
        at = playing[int(position * len(playing))]
        for clip_index, clip in enumerate(clips):
            mixed = mix_frames(trial['frames'], clip['frames'], at)
            true_onset = trial['ends'][at + clip['lead']] - FRAME_NS if at + clip['lead'] < len(trial['ends']) else None
            if true_onset is None:
                continue
            onsets, _ = replay(trial, calibration, threshold=threshold, backends=backends, mixed=mixed)
            row = {'echo_trial': trial_index, 'speech_clip': clip_index,
                   **judge_onsets(onsets, true_onset, tolerance_ms=CRITERIA['onset_tolerance_ms'],
                                  window_ms=CRITERIA['detection_window_ms'])}
            if estimator is not None:
                estimate = near_end_onset({**trial, 'frames': mixed}, estimator, noise_rms)
                row['onset_estimate_error_ms'] = None if estimate is None else round((estimate - true_onset) / 1e6, 2)
            rows.append(row)
    return rows


def summarize_mixtures(rows):
    latencies = [row['latency_ms'] for row in rows if row['outcome'] == 'detected']
    return {'usable': len(rows), 'detected': len(latencies),
            'missed': sum(row['outcome'] == 'missed' for row in rows),
            'false_interruptions': sum(row['outcome'] == 'false_interruption' for row in rows),
            'latency_p50_ms': nearest_rank(latencies, 50), 'latency_p95_ms': nearest_rank(latencies, 95),
            'latency_max_ms': max(latencies) if latencies else None}


def _reference_powers(reference):
    """Mean power of each 10 ms frame of the in-RAM reference (40 samples at 4 kHz)."""
    np = _numpy()
    samples = np.frombuffer(reference.samples, dtype=np.float32).astype(np.float64)
    width = PlaybackReference.rate // 100
    count = len(samples) // width
    return np.mean(samples[:count * width].reshape(count, width) ** 2, axis=1) if count else np.zeros(0)


def _envelope_rows(trial, taps):
    """For each microphone frame: its power and the preceding reference frame powers."""
    np = _numpy()
    reference = trial['reference']
    powers = _reference_powers(reference)
    if trial.get('playback_end_ns') is not None:
        # Nothing was played after a flush: the reference beyond it produced no echo.
        played = max(0, -(-(trial['playback_end_ns'] - reference.start_ns) // FRAME_NS))
        powers = powers.copy()
        powers[played:] = 0.
    padded = np.concatenate((np.zeros(taps), powers, np.zeros(taps)))
    rows, mic = [], []
    for frame, end_ns in zip(trial['frames'], trial['ends']):
        # Reference frames whose playback had ended by this microphone frame's end;
        # row[k] is the power of the reference frame k frames before the newest one.
        index = (end_ns - reference.start_ns) // FRAME_NS
        if index < 0 or index > len(powers) + taps:
            rows.append(np.zeros(taps))
        else:
            rows.append(padded[index:index + taps][::-1])
        data = np.frombuffer(frame.tobytes(), dtype=np.int16).astype(np.float64)
        mic.append(float(np.mean(data * data)) if len(data) else 0.)
    return np.array(rows), np.array(mic)


def fit_echo_envelope(trials, noise_rms, *, taps=ENVELOPE_TAPS):
    """Fit, on echo-only trials, how microphone power follows the reference's power.

    The result is a non-negative 300 ms energy response (output delay and room tail)
    plus a safety factor: the 95th percentile of measured over predicted power on the
    same trials. A calibration session uses it to date near-end speech after the fact,
    and ``fit_calibration`` stores it (derived numbers only, never audio) so the live
    detector can hear a person over loud echo (``PlaybackReference.near_end``).
    """
    np = _numpy()
    blocks = [_envelope_rows(trial, taps) for trial in trials if trial.get('reference') is not None]
    if not blocks:
        return None
    rows = np.vstack([block[0] for block in blocks])
    mic = np.concatenate([block[1] for block in blocks])
    noise = noise_rms ** 2
    active = rows.sum(axis=1) > 0
    if active.sum() < taps * 2:
        return None
    response, *_ = np.linalg.lstsq(rows[active], np.maximum(mic[active] - noise, 0.), rcond=None)
    response = np.clip(response, 0., None)
    predicted = rows @ response + noise
    loud = predicted > 4 * noise
    if not loud.any():
        return None
    safety = max(1., float(nearest_rank((mic[loud] / predicted[loud]).tolist(), 95)))
    return {'response': response, 'noise_power': noise, 'safety': safety, 'taps': taps}


def near_end_onset(trial, model, noise_rms, *, strict_db=3., extend_db=1., run=3):
    """Estimate when a person started speaking over playback (non-causal, after the fact).

    ``model`` comes from ``fit_echo_envelope``. The expected microphone power of each
    frame is the fitted energy response applied to the reference's recent power plus
    room noise, times the fitted safety factor. Near-end speech is the first run of
    ``run`` frames at least ``strict_db`` above that expectation and 12 dB above the
    room noise, extended back over the contiguous preceding frames still ``extend_db``
    above it and 6 dB above the noise. The extension biases the estimate early rather
    than late: a late estimate would understate latency and could label a correct
    detection as premature. Its error is measured on the mixtures, where the onset is
    known, and its false detections on held-out echo-only trials, where nobody speaks.
    """
    if model is None or trial.get('reference') is None or trial['reference'].start_ns is None:
        return None
    np = _numpy()
    rows, mic = _envelope_rows(trial, model['taps'])
    expected = (rows @ model['response'] + model['noise_power']) * model['safety']
    levels = np.sqrt(mic)
    strict, extend, streak = 10 ** (strict_db / 10), 10 ** (extend_db / 10), 0
    for index in range(len(mic)):
        streak = streak + 1 if mic[index] >= strict * expected[index] and \
            levels[index] >= max(4 * noise_rms, 300.) else 0
        if streak >= run:
            first = index - run + 1
            while first > 0 and mic[first - 1] >= extend * expected[first - 1] and \
                    levels[first - 1] >= max(2 * noise_rms, 150.):
                first -= 1
            return trial['ends'][first] - FRAME_NS
    return None
