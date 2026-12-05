"""Frame-aligned, local-only streaming voice activity detection at 16 kHz."""
import array
import math
import os
import time


def _silero():
    model_file = os.environ.get('MAXIMUS_SILERO_ONNX')
    if model_file:
        import numpy as np
        import onnxruntime as ort
        settings = ort.SessionOptions()
        settings.intra_op_num_threads = settings.inter_op_num_threads = 1
        session = ort.InferenceSession(model_file, sess_options=settings, providers=['CPUExecutionProvider'])
        if {item.name for item in session.get_inputs()} != {'input', 'sr', 'state'}:
            raise ValueError('Expected a Silero streaming ONNX model with recurrent state')
        state = np.zeros((2, 1, 128), dtype=np.float32)
        context = np.zeros(64, dtype=np.float32)
        rate = np.array(16000, dtype=np.int64)
        def infer(frame):
            nonlocal state, context
            samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32) / 32768.
            audio = np.concatenate((context, samples))
            output, state = session.run(None, {'input': audio[None, :], 'sr': rate, 'state': state})
            context = samples[-64:]
            return float(output.item())
        return infer
    from silero_vad import load_silero_vad
    import torch
    model = load_silero_vad()  # The installed wheel supplies local weights.
    model.reset_states()
    def infer(frame):
        with torch.inference_mode():
            samples = torch.tensor(frame.tolist(), dtype=torch.float32).div_(32768.)
            return float(model(samples, 16000).item())
    return infer


def _webrtc():
    import webrtcvad
    detector = webrtcvad.Vad(2)
    return lambda frame: float(detector.is_speech(frame.tobytes(), 16000))


class StreamingVAD:
    """Each detector owns its PCM remainder, recurrent state and playback baseline."""

    def __init__(self, threshold=150, *, backends=None):
        self.backend, self.frame_size, self.infer = 'energy_zcr', 160, None
        candidates = (('silero', 512, _silero), ('webrtc', 480, _webrtc)) if backends is None else backends
        for name, size, factory in candidates:
            try:
                detector = factory()
            except (ImportError, OSError, RuntimeError, ValueError):
                continue
            self.backend, self.frame_size, self.infer = name, size, detector
            break
        self.buffer = array.array('h')
        self.floor = self.noise = max(1., threshold)
        self.playback_level = None
        self.first_ns = None
        self.speech = self.signalled = False
        self.count = 0

    def feed(self, samples, *, playback=False, generating=False, end_ns=None, reference=None):
        """Return the start timestamp of the first qualifying speech frame, once per onset."""
        if not isinstance(samples, array.array) or samples.typecode != 'h':
            raise ValueError('Expected 16-bit mono PCM samples')
        end_ns = time.monotonic_ns() if end_ns is None else end_ns
        self.buffer.extend(samples)
        onset = None
        while len(self.buffer) >= self.frame_size:
            start_ns = end_ns - len(self.buffer) * 62500
            frame = self.buffer[:self.frame_size]
            del self.buffer[:self.frame_size]
            rms = math.sqrt(sum(x*x for x in frame) / len(frame))
            threshold = max(self.floor, self.noise)
            if self.infer is None:
                crossings = sum((a < 0) != (b < 0) for a, b in zip(frame, frame[1:]))
                self.speech = rms >= threshold and crossings < .52 * len(frame)
            else:
                self.speech = self.infer(frame) >= .5
            echo = reference.echoes(frame, start_ns + len(frame)*62500) if playback and reference else None
            if not playback:
                self.playback_level = None
                if not self.speech:
                    self.noise = .97*self.noise + .03*min(rms*2.5, 4000)
            # Neural inference uses its native 30–32 ms frame. Compare the
            # echo envelope in consecutive ~10 ms slices so isolated peaks
            # in adjacent classifier frames cannot combine into a barge-in.
            slices = len(frame) // 160 if playback else 1
            for index in range(slices):
                left = index * len(frame) // slices
                right = (index + 1) * len(frame) // slices
                level = rms if slices == 1 else math.sqrt(sum(x*x for x in frame[left:right]) / (right-left))
                if playback:
                    if self.playback_level is None and level >= threshold:
                        self.playback_level = level
                    excess = level >= max(threshold * 2, (self.playback_level or 0) * 2.5)
                    if not excess and level >= threshold:
                        self.playback_level = .96 * (self.playback_level or level) + .04 * level
                    # A calibrated echo envelope recognises a person talking over loud echo that
                    # still correlates with the reference; without one this is the coherence rule.
                    louder = reference.near_end(level * level, start_ns + right * 62500) \
                        if echo is not None and level >= threshold * 2 else None
                    qualifies = self.speech and (excess if echo is None
                                                 else (not echo or louder is True) and level >= threshold*2)
                else:
                    qualifies = self.speech and generating and level >= threshold
                if qualifies:
                    if self.count == 0:
                        self.first_ns = start_ns + left * 62500
                    self.count += 1
                    if self.count >= (2 if playback else 1) and not self.signalled:
                        if onset is None:
                            onset = self.first_ns
                        self.signalled = True
                else:
                    self.count = 0
                    self.signalled = False
        return onset
