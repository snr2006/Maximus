"""Match microphone frames against the local synthesized waveform in bounded RAM."""
from array import array
from collections import deque
from functools import lru_cache
import math
import logging
import threading
import time


@lru_cache(maxsize=1)
def _numpy():
    try:
        import numpy
        return numpy
    except ImportError:
        return None


class PlaybackReference:
    rate = 4000

    def __init__(self):
        self.samples = array('f')
        self.source_frames = 0
        self.lock = threading.Lock()
        self.start_ns = None
        self.gains = deque(maxlen=100)
        self.delays = deque(maxlen=35)
        self.recent = array('f')
        self.available = _numpy() is not None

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
        return mic_energy <= max(width * (.006 ** 2), far_energy * (2.2 * gain) ** 2)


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
    def __init__(self):
        self.condition = threading.Condition()
        self.current = self.job = self.thread = None
        self.closed = False

    def begin(self, text, voice):
        if _numpy() is None:
            return None
        with self.condition:
            if self.closed:
                return None
            reference = PlaybackReference()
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
