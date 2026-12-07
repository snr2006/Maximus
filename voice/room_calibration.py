"""Explicit, foreground room echo calibration (Phase 32).

Nothing in this module records on import, on app launch, on a daemon restart, when the
HUD opens or in the automated tests. A recording starts only from
``RoomCalibration.run``, which the ``run`` command below and the desktop window's
"Calibrate Room Echo…" action call when a person asks for it::

    .venv/bin/python -m voice.room_calibration status
    .venv/bin/python -m voice.room_calibration run [--save] [--progress] [--incognito] [--output FILE]

A run takes about two minutes. It speaks short instructions, measures two seconds of
room noise, then reads six known sentences through the production speech path
(``utils.tts.Speaker`` playing ``say`` with ``voice.echo.ReferenceRenderer`` rendering
the same clause in RAM) while the person stays quiet: three sentences fit the
calibration and three are held out. It records three short "stop Maximus" replies,
mixes them into the held-out echo at a known onset and replays the production
detector over the mixtures, and finally asks the person to interrupt five sentences
live with the fitted calibration in place. Every criterion and minimum trial count is
fixed beforehand in ``voice.echo.CRITERIA``.

Audio stays in RAM and is dropped when the run ends: no raw speech, transcript or room
recording is written. Only the bounded derived parameters (including the echo's 300 ms
energy envelope, which lets the live detector hear speech over loud echo) are ever stored, and only
with ``--save``, outside Incognito, after every criterion passed, for the audio route
that was measured. A failed, cancelled or interrupted run leaves the stored
calibration and the defaults exactly as they were. macOS volume is never read or
changed and media is never paused.
"""
from array import array
import argparse
import json
import math
import os
from pathlib import Path
import signal
import sys
import threading
import time

from voice import echo

SCHEMA = 'maximus.room_echo_calibration/1'
SAMPLE_RATE = 16000
SESSION_LIMIT_SECONDS = 240.
PERMISSION_WAIT_SECONDS = 60.
START_TIMEOUT_SECONDS = 4.
TRIAL_LIMIT_SECONDS = 14.
LEAD_FRAMES = 30            # 300 ms of room before each sentence starts
ECHO_POST_FRAMES = 20       # 200 ms after the 500 ms echo guard ends
DOUBLE_TALK_POST_FRAMES = 120
PHRASE_SKIP_FRAMES = 10     # 100 ms after the spoken cue ends, before a reply is recorded
CUE_TAIL_MAX_FRAMES = 40
PHRASE_FRAMES = 260
MAX_STORED_FRAMES = 24_000  # 240 s of 10 ms frames (about 7.7 MB of PCM), never reached in practice
FIT_TRIALS = 3

INTRO = 'Room echo calibration. This takes about two minutes. First, please stay quiet.'
ECHO_INTRO = 'I will read six short sentences. Please stay quiet until I ask you to speak.'
ECHO_SENTENCES = (
    'The quarterly inventory summary is ready, and three suppliers confirmed their delivery windows.',
    'Warehouse temperatures stayed within range overnight, so no shipments need to be inspected.',
    'Two customer orders were merged this morning to reduce freight costs by about eight percent.',
    'The north distribution center expects a busy afternoon, with forty trucks scheduled to arrive.',
    'Packaging supplies are running low, and a replenishment request has been prepared for review.',
    'Overall, operations are stable today, and the next status update is planned for six this evening.',
)
PHRASE_INTRO = 'Now, each time I say now, reply with the words: stop Maximus.'
PHRASE_CUE = 'Now.'
PHRASE_COUNT = 3
# In the first room run two of five interruptions began before the sentence was audible
# (`say` sounds about a second after it starts), so the prompts ask for the reading first.
DOUBLE_TALK_INTRO = ('Last part. I will read five longer sentences. Each time, wait until you hear me reading, '
                     'then interrupt me by saying stop Maximus while I am still talking.')
DOUBLE_TALK_SENTENCES = (
    'This is the first interruption test. I will keep reading a long and fairly ordinary sentence about '
    'delivery schedules, regional demand and supplier lead times until you speak over me.',
    'Here is the second test sentence. Freight rates moved slightly higher this week, while the average '
    'time from order to delivery improved by nearly half a day across all regions.',
    'For the third test, imagine a short briefing about the warehouse network, where staffing is steady, '
    'the conveyor upgrade is on schedule and returns are being processed normally.',
    'The fourth sentence is about planning. Next month the team will review forecasts, compare them with '
    'actual orders and adjust safety stock for the most popular products.',
    'This is the final test sentence. When you interrupt me, I should stop speaking right away, and then '
    'the calibration will finish and tell you whether it passed.',
)

STATUS_EXIT = {'passed': 0, 'failed': 1, 'cancelled': 2, 'timeout': 2, 'not_certifiable': 3, 'error': 4}
CONDITION_STATUS = {'cancelled': 'cancelled', 'timeout': 'timeout', 'exception': 'error'}
MESSAGES = {
    'passed': 'Room echo calibration passed.',
    'failed': 'Room echo calibration did not pass. Your previous settings are unchanged.',
    'silent_mode': 'Calibration plays sound, so it cannot run with MAXIMUS_SILENT=1 or MAXIMUS_TTS=0.',
    'dependencies_missing': 'Calibration needs numpy and PyAudio from requirements.txt.',
    'route_unavailable': 'The current audio input and output could not be read, so a calibration cannot be '
                         'tied to them.',
    'playback_unavailable': 'Maximus could not play speech on this Mac.',
    'permission_denied': 'Microphone access is not allowed for this app. Allow it in System Settings > '
                         'Privacy & Security > Microphone, then try again.',
    'microphone_unavailable': 'No microphone could be opened.',
    'silent_capture': 'The microphone delivered only silence. Check that this app may use the microphone '
                      '(System Settings > Privacy & Security > Microphone) and that the input is not muted.',
    'clipping': 'The microphone is overloaded (clipping). Lower the speaker or input level, then try again.',
    'no_acoustic_coupling': 'Maximus could not hear its own voice through the microphone (headphones, or a '
                            'muted speaker). Echo calibration is not needed on this route; the defaults stay.',
    'insufficient_signal': 'Not enough usable measurements were captured. Try again in a quieter moment.',
    'route_changed': 'The audio input or output changed during calibration. Nothing was saved.',
    'cancelled': 'Calibration was cancelled. Nothing was changed.',
    'timeout': 'Calibration took too long and was stopped. Nothing was changed.',
    'exception': 'Calibration stopped because of an internal error. Nothing was changed.',
}
UNITS = {
    'levels': 'dBFS: RMS of 16-bit samples relative to full scale (0 dBFS = 32768)',
    'coupling_db': 'echo RMS while Maximus speaks minus the room-noise RMS, in dB',
    'times': 'milliseconds on time.monotonic_ns, read when each 10 ms microphone frame is returned '
             '(the clock and frame timing the live listener uses)',
    'decision_latency_ms': 'end of the microphone frame on which the detector reported the onset minus the '
                           'near-end onset; it excludes the playback flush and abort that follow',
    'mixture_onset': 'start of the first 10 ms frame of the recorded reply whose RMS exceeds max(4 x room '
                     'noise, 300) for three frames; exact for mixtures, because the reply is inserted there',
    'live_onset': 'after-the-fact acoustic estimate (voice.echo.near_end_onset), not a cue time: human reaction '
                  'time is never part of a latency; its error on the mixtures is onset_estimate_error_ms',
    'flush_ms': 'decision to the return of Speaker.stop() (say process group killed)',
    'decision_after_playback_start_ms': 'first live decision of a double-talk trial minus the reference start '
                                        '(the first spoken word); negative when it fell before the clause was '
                                        'audible',
    'replayed_decision_after_playback_start_ms': 'the same calibrated detector replayed after the trial over '
                                                 'the frames up to that decision with the complete reference; '
                                                 'equal to the live decision when the calibrated echo rules '
                                                 'fired, null when only the live path (no anchored or rendered '
                                                 'reference yet) did',
}


class _FitFailed(Exception):
    pass


class CalibrationStopped(Exception):
    def __init__(self, condition, detail=None):
        super().__init__(condition)
        self.condition, self.detail = condition, detail


AUTHORIZATION = {0: 'not_determined', 1: 'restricted', 2: 'denied', 3: 'authorized'}


def microphone_authorization():
    """Read (never request) this process's microphone permission from AVFoundation."""
    try:
        import objc
        objc.loadBundle('AVFoundation', {}, bundle_path='/System/Library/Frameworks/AVFoundation.framework')
        status = objc.lookUpClass('AVCaptureDevice').authorizationStatusForMediaType_('soun')
    except Exception:
        return 'unknown'
    return AUTHORIZATION.get(int(status), 'unknown')


def public_route(route):
    if not route:
        return None
    return {side: {name: (route.get(side) or {}).get(name) for name in ('name', 'transport', 'source')}
            for side in ('input', 'output')}


def public_calibration(calibration):
    if calibration is None:
        return None
    envelope = None
    if calibration.get('envelope_response') is not None:
        envelope = {'strict_db': calibration['envelope_strict_db'],
                    'safety_db': round(10 * math.log10(calibration['envelope_safety']), 2)}
    return {name: calibration[name] for name in ('floor_rms', 'margin', 'echo_gain', 'delay_samples')
            if name in calibration} | {'delay_ms': round(calibration['delay_samples'] / 4, 2), 'envelope': envelope}


def silent_environment(environ):
    return environ.get('MAXIMUS_SILENT') == '1' or environ.get('MAXIMUS_TTS') == '0'


class PyAudioMicrophone:
    """16 kHz mono int16 capture in 10 ms frames, opened only by an explicit run."""

    def __init__(self):
        import pyaudio
        self.api = pyaudio.PyAudio()
        try:
            self.stream = self.api.open(format=pyaudio.paInt16, channels=1, rate=SAMPLE_RATE, input=True,
                                        frames_per_buffer=echo.FRAME_SAMPLES)
        except Exception:
            self.api.terminate()
            raise

    def read(self):
        raw = self.stream.read(echo.FRAME_SAMPLES, exception_on_overflow=False)
        end_ns = time.monotonic_ns()
        frame = array('h')
        frame.frombytes(raw)
        return frame, end_ns

    def close(self):
        try:
            try:
                self.stream.stop_stream()
            finally:
                self.stream.close()
        finally:
            self.api.terminate()


class ProductionVoice:
    """The production speech path: a private Speaker with the in-RAM reference renderer."""

    def __init__(self, route_probe):
        from utils import tts
        self._tts = tts
        self.renderer = echo.ReferenceRenderer(None, route_probe=route_probe)
        # Ducking stays off: calibration never pauses media or touches system audio state.
        self.speaker = tts.Speaker(enabled=True, duck_enabled=False)
        self.speaker._reference_renderer = self.renderer
        self.name = None

    def available(self):
        if not self.speaker.available():
            return False
        self.name = self._tts.get_deep_male_voice(self.speaker.voice)
        return self.name is not None

    def speak(self, text):
        return self.speaker.speak(text)

    def is_speaking(self):
        return self.speaker.is_speaking()

    def echo_guard_active(self):
        return self.speaker.echo_guard_active()

    def playback_reference(self):
        return self.speaker.playback_reference()

    def set_calibration(self, calibration):
        self.renderer.calibration = calibration

    def stop(self):
        self.speaker.stop()

    def close(self):
        try:
            self.speaker.stop()
            self.speaker.wait_until_quiet(1.)
        finally:
            self.renderer.close()


class RoomCalibration:
    """One explicit calibration session; ``run`` returns a report and never raises."""

    def __init__(self, *, save=False, incognito=False, progress=None, microphone=PyAudioMicrophone,
                 voice=ProductionVoice, route_probe=echo.current_route, authorization=microphone_authorization,
                 clock_ns=time.monotonic_ns, backends=None, calibration_path=echo.CALIBRATION_PATH,
                 environ=None, session_limit=SESSION_LIMIT_SECONDS, permission_wait=PERMISSION_WAIT_SECONDS):
        self.save = bool(save) and not incognito
        self.incognito = bool(incognito)
        self.progress = progress or (lambda event: None)
        self.microphone_factory, self.voice_factory = microphone, voice
        self.route_probe, self.authorization = route_probe, authorization
        self.clock_ns, self.backends = clock_ns, backends
        self.calibration_path = Path(calibration_path)
        self.environ = os.environ if environ is None else environ
        self.session_limit, self.permission_wait = session_limit, permission_wait
        self.cancel_event = threading.Event()
        self.mic = self.voice = None
        self.trials = []
        self.stored_frames = 0
        self.started = False
        self.deadline_ns = None
        self.route = self.route_key = None

    def cancel(self):
        self.cancel_event.set()

    # -- reporting -----------------------------------------------------------
    def _emit(self, event, **fields):
        try:
            self.progress({'event': event, **fields})
        except Exception:
            pass

    def _step(self, step, message, **fields):
        self._emit('step', step=step, message=message, **fields)

    # -- bounded, cancellable capture ----------------------------------------
    def _guard(self):
        if self.cancel_event.is_set():
            raise CalibrationStopped('cancelled')
        if self.clock_ns() > self.deadline_ns:
            raise CalibrationStopped('timeout')

    def _read(self):
        self._guard()
        frame, end_ns = self.mic.read()
        if not isinstance(frame, array) or frame.typecode != 'h' or len(frame) != echo.FRAME_SAMPLES:
            raise CalibrationStopped('microphone_unavailable', 'unexpected frame format')
        return frame, end_ns

    def _keep(self, count=1):
        self.stored_frames += count
        if self.stored_frames > MAX_STORED_FRAMES:
            raise CalibrationStopped('exception', 'frame budget exceeded')

    def _discard(self, frames):
        for _ in range(frames):
            self._read()

    def _wait_quiet(self, extra_frames=20):
        while self.voice.is_speaking() or self.voice.echo_guard_active():
            self._read()
        self._discard(extra_frames)

    def _say(self, text, step=None):
        """Speak an instruction (never measured) and wait for its echo guard to end."""
        if step:
            self._step(step, text)
        if not self.voice.speak(text):
            raise CalibrationStopped('playback_unavailable')
        deadline = self.clock_ns() + int(START_TIMEOUT_SECONDS * 1e9)
        while not self.voice.is_speaking():
            _, end_ns = self._read()
            if end_ns > deadline and not self.voice.echo_guard_active():
                raise CalibrationStopped('playback_unavailable')
            if self.voice.echo_guard_active() and not self.voice.is_speaking():
                break  # a very short clause can finish between two frames
        self._wait_quiet()

    def _speak_cue(self, noise_rms):
        """Say the cue and return once its echo has died away (at least 100 ms, at most 500 ms
        after playback ends), so a quick reply is still recorded from its start."""
        if not self.voice.speak(PHRASE_CUE):
            raise CalibrationStopped('playback_unavailable')
        deadline = self.clock_ns() + int(START_TIMEOUT_SECONDS * 1e9)
        while not self.voice.is_speaking() and not self.voice.echo_guard_active():
            _, end_ns = self._read()
            if end_ns > deadline:
                raise CalibrationStopped('playback_unavailable')
        while self.voice.is_speaking():
            self._read()
        self._discard(PHRASE_SKIP_FRAMES)
        gate, quiet = max(3 * noise_rms, 200.), 0
        for _ in range(CUE_TAIL_MAX_FRAMES):
            quiet = quiet + 1 if echo.frame_rms(self._read()[0]) < gate else 0
            if quiet >= 3:
                break

    def _check_route(self):
        if echo.route_key(self._safe_route()) != self.route_key:
            raise CalibrationStopped('route_changed')

    def _safe_route(self):
        try:
            return self.route_probe()
        except Exception:
            return None

    def _capture_trial(self, text, threshold, *, live=False, stop_on_onset=False, post_frames=ECHO_POST_FRAMES):
        """Play one clause through the production path and capture the microphone around it.

        With ``live`` the production detector runs on each frame exactly as the listener
        feeds it (playback guard, the Speaker's current reference); ``stop_on_onset``
        flushes playback on a detected onset, as a barge-in does.
        """
        from voice.vad import StreamingVAD
        trial = {'frames': [], 'ends': [], 'guards': [], 'reference': None, 'onsets': [], 'flush_ns': [],
                 'onset_anchored': [], 'playback_end_ns': None, 'guard_end_ns': None, 'truncated': False}
        self.trials.append(trial)
        for _ in range(LEAD_FRAMES):
            frame, end_ns = self._read()
            self._keep()
            trial['frames'].append(frame), trial['ends'].append(end_ns), trial['guards'].append(False)
        if not self.voice.speak(text):
            raise CalibrationStopped('playback_unavailable')
        detector = StreamingVAD(threshold, backends=self.backends) if live else None
        start_deadline = self.clock_ns() + int(START_TIMEOUT_SECONDS * 1e9)
        limit = LEAD_FRAMES + int(TRIAL_LIMIT_SECONDS * 100)
        started, after = False, 0
        while True:
            frame, end_ns = self._read()
            self._keep()
            speaking = bool(self.voice.is_speaking())
            guarded = speaking or bool(self.voice.echo_guard_active())
            current = self.voice.playback_reference() if guarded else None
            started = started or speaking or (guarded and current is not None)
            if current is not None and trial['reference'] is None:
                trial['reference'] = current
            if detector is not None:
                onset = detector.feed(frame, playback=guarded, reference=current, end_ns=end_ns)
                if onset is not None:
                    trial['onsets'].append((onset, end_ns))
                    # Diagnostic only: was the echo reference anchored when the detector decided?
                    trial['onset_anchored'].append(current is not None and current.start_ns is not None)
                    if stop_on_onset and speaking:
                        self.voice.stop()
                        trial['flush_ns'].append(self.clock_ns() - end_ns)
            trial['frames'].append(frame), trial['ends'].append(end_ns), trial['guards'].append(guarded)
            if not started:
                if end_ns > start_deadline:
                    raise CalibrationStopped('playback_unavailable')
                continue
            if guarded:
                trial['guard_end_ns'] = end_ns
            if trial['playback_end_ns'] is None and not speaking:
                trial['playback_end_ns'] = end_ns
            if not guarded:
                after += 1
                if after >= post_frames:
                    break
            if len(trial['frames']) >= limit and speaking:
                trial['truncated'] = True
                self.voice.stop()
        return trial

    # -- session ---------------------------------------------------------------
    def _preflight(self, report):
        if silent_environment(self.environ):
            raise CalibrationStopped('silent_mode')
        if echo._numpy() is None:
            raise CalibrationStopped('dependencies_missing')
        route = self._safe_route()
        report['route'], report['possible_headphones'] = public_route(route), echo.possible_headphones(route)
        self.route_key = echo.route_key(route)
        if self.route_key is None:
            raise CalibrationStopped('route_unavailable')
        self.route = route
        self.voice = self.voice_factory(self.route_probe)
        if not self.voice.available():
            raise CalibrationStopped('playback_unavailable')
        report['voice'] = getattr(self.voice, 'name', None)
        authorization = self.authorization()
        report['microphone_authorization'] = authorization
        if authorization in ('denied', 'restricted'):
            raise CalibrationStopped('permission_denied')
        return authorization

    def _open_microphone(self, authorization):
        try:
            self.mic = self.microphone_factory()
        except CalibrationStopped:
            raise
        except Exception as error:
            raise CalibrationStopped('microphone_unavailable', type(error).__name__)
        if authorization == 'not_determined':  # only now does macOS show its permission prompt
            self._step('permission', 'macOS is asking whether this app may use the microphone. '
                                     'Choose Allow to continue.')
            deadline = self.clock_ns() + int(self.permission_wait * 1e9)
            while True:
                self._discard(25)
                state = self.authorization()
                if state == 'authorized':
                    break
                if state in ('denied', 'restricted') or self.clock_ns() > deadline:
                    raise CalibrationStopped('permission_denied')
            # Time spent answering the prompt does not count against the measurement.
            self.deadline_ns = self.clock_ns() + int(self.session_limit * 1e9)

    def _measure_noise(self, report):
        self._say(INTRO, 'noise')
        self._step('noise', 'Measuring room noise. Please stay quiet.')
        frames = [self._read()[0] for _ in range(int(echo.CRITERIA['noise_seconds'] * 100))]
        self._keep(len(frames))
        stats = echo.level_stats(frames)
        threshold, median = echo.noise_threshold(frames)
        from voice.vad import StreamingVAD
        report['detector_backend'] = StreamingVAD(threshold, backends=self.backends).backend
        report['noise'] = {'seconds': echo.CRITERIA['noise_seconds'], 'rms_dbfs': stats['rms_dbfs'],
                           'median_frame_rms_dbfs': echo.dbfs(median), 'peak': stats['peak'],
                           'clipped_fraction': round(stats['clipped_fraction'], 6),
                           'vad_threshold_rms': round(threshold, 1)}
        if stats['peak'] == 0 or stats['rms_dbfs'] is None or stats['rms_dbfs'] < echo.CRITERIA['silent_rms_dbfs']:
            raise CalibrationStopped('silent_capture')
        if stats['clipped_fraction'] > echo.CRITERIA['clip_fraction_max']:
            raise CalibrationStopped('clipping')
        return threshold, max(median, 1.)

    def _echo_phase(self, report, threshold, noise_rms):
        self._say(ECHO_INTRO, 'echo')
        usable = []
        for index, text in enumerate(ECHO_SENTENCES):
            self._check_route()
            role = 'fit' if index < FIT_TRIALS else 'validation'
            self._step('echo', 'Please stay quiet while Maximus reads.', trial=index + 1, of=len(ECHO_SENTENCES))
            trial = self._capture_trial(text, threshold, live=True)
            reference = trial['reference']
            # A reference is anchored only once its clause audibly starts (utils.tts.SPEECH_STARTED).
            stats, coupling = echo.echo_coupling(trial, noise_rms) \
                if reference is not None and reference.start_ns is not None else ({}, None)
            played_ms = None
            reason = None
            if reference is None or reference.start_ns is None:
                reason = 'reference_unavailable'
            else:
                played_ms = (trial['playback_end_ns'] - reference.start_ns) / 1e6
                if not reference.available or len(reference.samples) * 1000 / reference.rate < played_ms - 100:
                    reason = 'reference_incomplete'
                elif played_ms < 1000:
                    reason = 'playback_too_short'
                elif trial['truncated']:
                    reason = 'truncated'
            row = {'index': index + 1, 'role': role, 'usable': reason is None, 'reason': reason,
                   'playback_ms': None if played_ms is None else round(played_ms, 1),
                   'echo_rms_dbfs': stats.get('rms_dbfs'), 'echo_peak': stats.get('peak'),
                   'clipped_fraction': None if not stats else round(stats['clipped_fraction'], 6),
                   'coupling_db': coupling if coupling is None or math.isfinite(coupling) else None,
                   'live_default_false_interruptions': len(trial['onsets'])}
            report['echo_trials'].append(row)
            self._emit('trial', phase='echo', **row)
            if stats and stats['clipped_fraction'] > echo.CRITERIA['clip_fraction_max']:
                raise CalibrationStopped('clipping')
            if reason is None:
                trial['role'] = role
                usable.append(trial)
            self._discard(40)
        couplings = sorted(row['coupling_db'] for row in report['echo_trials'] if row['usable']
                           and row['coupling_db'] is not None)
        report['echo_coupling_median_db'] = couplings[len(couplings) // 2] if couplings else None
        if couplings and couplings[len(couplings) // 2] < echo.CRITERIA['coupling_min_db']:
            raise CalibrationStopped('no_acoustic_coupling')
        fit = [trial for trial in usable if trial['role'] == 'fit']
        validation = [trial for trial in usable if trial['role'] == 'validation']
        if len(fit) < echo.CRITERIA['min_fit_echo_trials'] or \
                len(validation) < echo.CRITERIA['min_validation_echo_trials']:
            raise CalibrationStopped('insufficient_signal', 'echo trials')
        return fit, validation

    def _phrase_phase(self, report, noise_rms):
        self._say(PHRASE_INTRO, 'phrases')
        clips = []
        for index in range(PHRASE_COUNT):
            self._check_route()
            self._step('phrases', 'After Maximus says "now", say "stop Maximus".', trial=index + 1, of=PHRASE_COUNT)
            self._speak_cue(noise_rms)
            frames = []
            for _ in range(PHRASE_FRAMES):
                frames.append(self._read()[0])
                self._keep()
            segment = echo.speech_segment(frames, noise_rms)
            stats = echo.level_stats(frames)
            reason = None
            if segment is None:
                reason = 'no_speech'
            elif segment['onset_ms'] < 30:
                reason = 'speech_before_window'
            elif segment['voiced_ms'] < 150:
                reason = 'too_short'
            elif stats['clipped_fraction'] > echo.CRITERIA['clip_fraction_max']:
                reason = 'clipping'
            row = {'index': index + 1, 'usable': reason is None, 'reason': reason,
                   'speech_rms_dbfs': segment['speech_dbfs'] if segment else None,
                   'voiced_ms': segment['voiced_ms'] if segment else None,
                   'onset_in_window_ms': segment['onset_ms'] if segment else None}
            report['speech_clips'].append(row)
            self._emit('trial', phase='phrases', **row)
            if reason is None:
                clips.append(segment)
            frames.clear()
        return clips

    def _double_talk_phase(self, report, threshold, noise_rms, calibration, estimator):
        self._say(DOUBLE_TALK_INTRO, 'double_talk')
        self.voice.set_calibration(calibration)
        rows = []
        try:
            for index, text in enumerate(DOUBLE_TALK_SENTENCES):
                self._check_route()
                self._step('double_talk', 'When you hear Maximus reading, say "stop Maximus" over it.',
                           trial=index + 1, of=len(DOUBLE_TALK_SENTENCES))
                trial = self._capture_trial(text, threshold, live=True, stop_on_onset=True,
                                            post_frames=DOUBLE_TALK_POST_FRAMES)
                row = {'index': index + 1, **classify_double_talk(trial, estimator, noise_rms),
                       'flush_ms': round(trial['flush_ns'][0] / 1e6, 3) if trial['flush_ns'] else None,
                       'calibration_applied': bool(trial['reference'] is not None and trial['reference'].calibrated),
                       **diagnose_decision(trial, calibration, threshold, self.backends)}
                if trial['reference'] is not None and not trial['reference'].calibrated:
                    row.update(outcome='unusable', reason='calibration_not_applied', latency_ms=None)
                rows.append(row)
                self._emit('trial', phase='double_talk', **row)
                self._wait_quiet(60)
        finally:
            self.voice.set_calibration(None)
        return rows

    def run(self):
        if self.started:
            raise RuntimeError('A RoomCalibration session runs once')
        self.started = True
        start_ns = self.clock_ns()
        self.deadline_ns = start_ns + int(self.session_limit * 1e9)
        report = new_report(self.save, self.incognito)
        report['stored_calibration_before'] = echo.load_calibration(self._safe_route(), self.calibration_path)[1]
        candidate = None
        try:
            authorization = self._preflight(report)
            self._open_microphone(authorization)
            threshold, noise_rms = self._measure_noise(report)
            fit, validation = self._echo_phase(report, threshold, noise_rms)
            # The echo envelope both dates near-end speech after the fact and, stored in the
            # calibration, lets the live detector hear a person over loud echo.
            estimator = echo.fit_echo_envelope(fit, noise_rms)
            candidate, result = echo.fit_calibration(fit, noise_rms, self.route, threshold=threshold,
                                                     backends=self.backends, envelope=estimator)
            report['fit'] = {'result': result, 'trials': len(fit), 'calibration': public_calibration(candidate),
                             'gains_and_delays': 'learned by replaying the production detector over the fit trials'}
            report['validation'] = {
                'trials': len(validation),
                'calibrated_false_interruptions': None if candidate is None else sum(
                    len(echo.replay(t, candidate, threshold=threshold, backends=self.backends)[0]) for t in validation),
                'default_false_interruptions': sum(
                    len(echo.replay(t, None, threshold=threshold, backends=self.backends)[0]) for t in validation),
                'live_default_false_interruptions': sum(row['live_default_false_interruptions']
                                                        for row in report['echo_trials']
                                                        if row['role'] == 'validation' and row['usable']),
            }
            if candidate is None:
                raise _FitFailed()
            response = None if estimator is None else estimator['response']
            report['onset_estimator'] = {
                'method': 'energy response of the echo (300 ms) fitted on the fit trials, with a 95th-percentile '
                          'safety factor; dates live near-end speech after the fact and, stored with the '
                          'calibration, lets the live detector hear speech louder than the predicted echo',
                'fitted': estimator is not None,
                'safety_db': None if estimator is None else round(10 * math.log10(estimator['safety']), 2),
                'response_peak_ms': None if response is None or not response.any() else int(response.argmax()) * 10,
                'echo_only_trials': len(validation),
                'echo_only_false_detections': None if estimator is None else sum(
                    echo.near_end_onset(t, estimator, noise_rms) is not None for t in validation)}
            clips = self._phrase_phase(report, noise_rms)
            calibrated_rows = echo.evaluate_mixtures(validation, clips, candidate, threshold=threshold,
                                                     backends=self.backends, estimator=estimator,
                                                     noise_rms=noise_rms)
            default_rows = echo.evaluate_mixtures(validation, clips, None, threshold=threshold, backends=self.backends)
            signed = [row['onset_estimate_error_ms'] for row in calibrated_rows
                      if row.get('onset_estimate_error_ms') is not None]
            errors = [abs(value) for value in signed]
            report['mixtures'] = {
                'method': 'each recorded reply added sample by sample to each held-out echo recording at 35 % of '
                          'its playback, then the production detector replayed over the sum',
                'calibrated': echo.summarize_mixtures(calibrated_rows),
                'default': echo.summarize_mixtures(default_rows),
                'rows': calibrated_rows,
                'onset_estimate_error_ms': {'n': len(errors), 'signed_p50': echo.nearest_rank(signed, 50),
                                            'signed_min': min(signed) if signed else None,
                                            'signed_max': max(signed) if signed else None,
                                            'abs_p50': echo.nearest_rank(errors, 50),
                                            'abs_p95': echo.nearest_rank(errors, 95),
                                            'abs_max': max(errors) if errors else None,
                                            'not_found': sum(row.get('onset_estimate_error_ms') is None
                                                             for row in calibrated_rows)},
            }
            rows = self._double_talk_phase(report, threshold, noise_rms, candidate, estimator)
            report['double_talk'] = {'trials': rows, **summarize_double_talk(rows)}
            self._check_route()
            report['checks'] = evaluate_checks(report)
            report['status'] = 'passed' if report['checks'] and all(c['passed'] for c in report['checks']) \
                else 'failed'
            report['message'] = MESSAGES[report['status']]
        except _FitFailed:
            # The echo could not be rejected within the safe bounds: no reply or live
            # trial can make this calibration usable, so the person is not asked for them.
            report['checks'] = evaluate_checks(report)
            report['status'], report['message'] = 'failed', MESSAGES['failed']
        except CalibrationStopped as stop:
            report['status'] = CONDITION_STATUS.get(stop.condition, 'not_certifiable')
            report['condition'] = stop.condition
            report['message'] = MESSAGES.get(stop.condition, stop.condition)
            if stop.detail:
                report['detail'] = stop.detail
            if not report['checks'] and report.get('noise'):
                report['checks'] = evaluate_checks(report)
        except Exception as error:
            report['status'], report['condition'] = 'error', 'exception'
            report['message'], report['detail'] = MESSAGES['exception'], type(error).__name__
        final = report['status'] in ('passed', 'failed', 'not_certifiable') and \
            report['condition'] not in ('silent_mode', 'playback_unavailable', 'permission_denied',
                                        'microphone_unavailable', 'route_changed', 'dependencies_missing',
                                        'route_unavailable')
        try:
            if report['status'] == 'passed' and self.save:
                try:
                    echo.save_calibration(dict(candidate, created=report['started_at']), self.calibration_path)
                    report['saved'] = True
                    report['message'] = 'Room echo calibration passed and was saved for this audio route.'
                except (OSError, ValueError) as error:
                    report['message'] = 'Room echo calibration passed, but it could not be saved.'
                    report['detail'] = type(error).__name__
            elif report['status'] == 'passed':
                report['message'] = ('Room echo calibration passed. Incognito: nothing was saved.' if self.incognito
                                     else 'Room echo calibration passed (not saved; run with --save to keep it).')
            if final and self.voice is not None and self.mic is not None and not self.cancel_event.is_set():
                try:
                    self._say('Calibration passed.' if report['status'] == 'passed' else
                              'Calibration finished without a change.')
                except CalibrationStopped:
                    pass
        finally:
            self._release()
        report['stored_calibration_after'] = echo.load_calibration(self._safe_route(), self.calibration_path)[1]
        report['duration_s'] = round((self.clock_ns() - start_ns) / 1e9, 2)
        report['frames_held_peak'] = self.stored_frames
        return report

    def _release(self):
        """Release playback, the microphone and every captured buffer on any outcome."""
        voice, mic, self.voice, self.mic = self.voice, self.mic, None, None
        try:
            if voice is not None:
                voice.close()
        finally:
            try:
                if mic is not None:
                    mic.close()
            finally:
                for trial in self.trials:
                    trial['frames'].clear()
                    trial['reference'] = None
                self.trials.clear()


def new_report(save, incognito):
    return {'schema': SCHEMA, 'status': None, 'condition': None, 'message': None,
            'started_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'duration_s': None,
            'save_requested': bool(save), 'incognito': bool(incognito), 'saved': False,
            'stored_calibration_before': None, 'stored_calibration_after': None,
            'microphone_authorization': None, 'route': None, 'possible_headphones': None,
            'voice': None, 'detector_backend': None, 'criteria': dict(echo.CRITERIA), 'units': UNITS,
            'noise': None, 'echo_trials': [], 'echo_coupling_median_db': None, 'fit': None, 'validation': None,
            'speech_clips': [], 'mixtures': None, 'onset_estimator': None, 'double_talk': None, 'checks': [],
            'audio_retained': False}


def classify_double_talk(trial, estimator, noise_rms):
    """Outcome of one live double-talk trial against the acoustic near-end onset."""
    reference = trial['reference']
    if reference is None or reference.start_ns is None:
        return {'outcome': 'unusable', 'reason': 'reference_unavailable', 'latency_ms': None,
                'onset_after_playback_start_ms': None}
    estimate = echo.near_end_onset(trial, estimator, noise_rms)
    onsets = trial['onsets']
    tolerance = echo.CRITERIA['onset_tolerance_ms'] * 1e6
    base = {'reason': None, 'onset_after_playback_start_ms': None if estimate is None
            else round((estimate - reference.start_ns) / 1e6, 1)}
    if estimate is None:
        if onsets:
            return {**base, 'outcome': 'false_interruption', 'reason': 'no_near_end_speech', 'latency_ms': None}
        return {**base, 'outcome': 'unusable', 'reason': 'no_near_end_speech', 'latency_ms': None}
    if any(onset < estimate - tolerance for onset, _ in onsets):
        return {**base, 'outcome': 'false_interruption', 'latency_ms': None}
    if estimate < reference.start_ns:
        return {**base, 'outcome': 'unusable', 'reason': 'speech_before_playback', 'latency_ms': None}
    if trial['playback_end_ns'] is not None and estimate > trial['playback_end_ns']:
        return {**base, 'outcome': 'unusable', 'reason': 'speech_after_playback', 'latency_ms': None}
    judged = echo.judge_onsets(onsets, estimate, tolerance_ms=echo.CRITERIA['onset_tolerance_ms'],
                               window_ms=echo.CRITERIA['detection_window_ms'])
    return {**base, **judged}


def diagnose_decision(trial, calibration, threshold, backends=None):
    """Which detector path made a live double-talk decision (numbers only, no audio).

    The calibrated detector is replayed over the frames the live detector had seen up to its
    first decision, with the trial's complete reference anchored at the first spoken word.
    A replayed decision on the same frame means the calibrated echo rules themselves fired;
    none means the live decision came from the path used before the reference was anchored
    or rendered that far.
    """
    result = {'decision_after_playback_start_ms': None, 'reference_anchored_at_decision': None,
              'replayed_decision_after_playback_start_ms': None}
    reference, onsets = trial.get('reference'), trial.get('onsets')
    if not onsets or reference is None or reference.start_ns is None:
        return result
    decision = onsets[0][1]
    anchored = trial.get('onset_anchored') or [None]
    result['decision_after_playback_start_ms'] = round((decision - reference.start_ns) / 1e6, 1)
    result['reference_anchored_at_decision'] = anchored[0]
    seen = [index for index, end in enumerate(trial['ends']) if end <= decision]
    if seen and calibration is not None:
        replayed, _ = echo.replay(trial, calibration, threshold=threshold, backends=backends,
                                  mixed=trial['frames'][:seen[-1] + 1])
        if replayed:
            result['replayed_decision_after_playback_start_ms'] = round(
                (replayed[0][1] - reference.start_ns) / 1e6, 1)
    return result


def summarize_double_talk(rows):
    latencies = [row['latency_ms'] for row in rows if row['outcome'] == 'detected']
    flushes = [row['flush_ms'] for row in rows if row.get('flush_ms') is not None]
    usable = [row for row in rows if row['outcome'] != 'unusable']
    return {'attempted': len(rows), 'usable': len(usable), 'detected': len(latencies),
            'missed': sum(row['outcome'] == 'missed' for row in rows),
            'false_interruptions': sum(row['outcome'] == 'false_interruption' for row in rows),
            'unusable': len(rows) - len(usable),
            'latency_p50_ms': echo.nearest_rank(latencies, 50), 'latency_p95_ms': echo.nearest_rank(latencies, 95),
            'latency_max_ms': max(latencies) if latencies else None,
            'flush_p95_ms': echo.nearest_rank(flushes, 95)}


def evaluate_checks(report):
    """Every pre-registered criterion, one row each; a missing measurement fails its row."""
    c = echo.CRITERIA
    rows = []

    def check(name, requirement, threshold, measured, passed):
        rows.append({'name': name, 'requirement': requirement, 'threshold': threshold, 'measured': measured,
                     'passed': bool(passed)})

    noise = report.get('noise') or {}
    noise_level, noise_clipped = noise.get('rms_dbfs'), noise.get('clipped_fraction')
    check('room_noise', 'room-noise interval is real signal, neither digital silence nor clipping',
          f"> {c['silent_rms_dbfs']} dBFS and clipped fraction <= {c['clip_fraction_max']}",
          {'rms_dbfs': noise_level, 'clipped_fraction': noise_clipped},
          noise_level is not None and noise_level >= c['silent_rms_dbfs'] and noise_clipped is not None
          and noise_clipped <= c['clip_fraction_max'])
    echo_rows = report['echo_trials']
    fit_usable = sum(row['usable'] and row['role'] == 'fit' for row in echo_rows)
    validation_usable = sum(row['usable'] and row['role'] == 'validation' for row in echo_rows)
    coupling = report.get('echo_coupling_median_db')
    check('acoustic_coupling', 'median echo above room noise (echo must be measurable)', f">= {c['coupling_min_db']} dB",
          coupling, coupling is not None and coupling >= c['coupling_min_db'])
    check('fit_trials', 'usable echo-only fit trials', f">= {c['min_fit_echo_trials']}", fit_usable,
          fit_usable >= c['min_fit_echo_trials'])
    fit = report.get('fit') or {}
    check('fit_result', 'calibration fitted within the safe bounds', 'fitted', fit.get('result'),
          fit.get('result') == 'fitted')
    check('validation_trials', 'usable held-out echo-only trials', f">= {c['min_validation_echo_trials']}",
          validation_usable, validation_usable >= c['min_validation_echo_trials'])
    validation = report.get('validation') or {}
    false_validation = validation.get('calibrated_false_interruptions')
    check('validation_false_interruptions', 'calibrated detector on held-out echo-only trials',
          f"<= {c['validation_false_interruptions_max']}", false_validation,
          false_validation is not None and false_validation <= c['validation_false_interruptions_max'])
    clips = sum(row['usable'] for row in report['speech_clips'])
    check('speech_clips', 'usable recorded replies', f">= {c['min_speech_clips']}", clips,
          clips >= c['min_speech_clips'])
    mixtures = report.get('mixtures') or {}
    calibrated = mixtures.get('calibrated') or {}
    default = mixtures.get('default') or {}
    usable = calibrated.get('usable', 0)
    check('mixtures', 'usable held-out mixtures', f">= {c['min_mixtures']}", usable, usable >= c['min_mixtures'])
    fraction = calibrated['detected'] / usable if usable else None
    check('mixture_detection', 'replies detected over held-out echo (calibrated)',
          f">= {c['mixture_detection_min_fraction']:.0%}", None if fraction is None else round(fraction, 3),
          fraction is not None and fraction >= c['mixture_detection_min_fraction'])
    p95 = calibrated.get('latency_p95_ms')
    check('mixture_latency', 'decision latency p95 from the known onset (calibrated)',
          f"<= {c['decision_latency_p95_max_ms']} ms", p95,
          p95 is not None and p95 <= c['decision_latency_p95_max_ms'])
    calibrated_false = (false_validation or 0) + calibrated.get('false_interruptions', 0)
    default_false = (validation.get('default_false_interruptions') or 0) + default.get('false_interruptions', 0)
    measured = {'calibrated_false_interruptions': calibrated_false, 'default_false_interruptions': default_false,
                'calibrated_detected': calibrated.get('detected'), 'default_detected': default.get('detected')}
    check('no_regression', 'calibration preserves or improves held-out behaviour against the defaults',
          'false interruptions <= default and detections >= default', measured,
          bool(calibrated) and false_validation is not None and calibrated_false <= default_false
          and calibrated.get('detected', 0) >= default.get('detected', 0))
    estimator = report.get('onset_estimator') or {}
    estimator_false = estimator.get('echo_only_false_detections')
    check('onset_estimator_echo_only', 'after-the-fact onset estimate never fires on held-out echo-only trials',
          f"<= {c['onset_estimator_echo_false_max']}", estimator_false,
          estimator_false is not None and estimator_false <= c['onset_estimator_echo_false_max'])
    error = mixtures.get('onset_estimate_error_ms') or {}
    check('onset_estimator_error', 'onset estimate found on every mixture, |error| p95 against the known onset',
          f"not found = 0 and <= {c['onset_estimate_error_p95_max_ms']} ms",
          {'abs_p95_ms': error.get('abs_p95'), 'not_found': error.get('not_found'), 'n': error.get('n')},
          error.get('n') and error.get('not_found') == 0 and error.get('abs_p95') is not None
          and error['abs_p95'] <= c['onset_estimate_error_p95_max_ms'])
    double = report.get('double_talk') or {}
    usable_live = double.get('usable', 0)
    check('double_talk_trials', 'usable live double-talk trials', f">= {c['min_double_talk_usable']}", usable_live,
          usable_live >= c['min_double_talk_usable'])
    live_fraction = double['detected'] / usable_live if usable_live else None
    check('double_talk_detection', 'live interruptions detected over playback (calibrated)',
          f">= {c['double_talk_detection_min_fraction']:.0%}",
          None if live_fraction is None else round(live_fraction, 3),
          live_fraction is not None and live_fraction >= c['double_talk_detection_min_fraction'])
    live_false = double.get('false_interruptions')
    check('double_talk_false_interruptions', 'live interruptions before the person spoke',
          f"<= {c['double_talk_false_interruptions_max']}", live_false,
          live_false is not None and live_false <= c['double_talk_false_interruptions_max'])
    return rows


def status(environ=None, route_probe=echo.current_route, authorization=microphone_authorization,
           path=echo.CALIBRATION_PATH):
    """What a run would use, without opening the microphone or playing anything."""
    environ = os.environ if environ is None else environ
    import importlib.util
    route = route_probe()
    stored, reason = echo.load_calibration(route, path)
    from voice.vad import StreamingVAD
    from utils import tts
    voice = tts.get_deep_male_voice(None) if not silent_environment(environ) else None
    pyaudio = importlib.util.find_spec('pyaudio') is not None
    numpy = echo._numpy() is not None
    microphone = authorization()
    report = {'schema': SCHEMA, 'mode': 'status', 'records_audio': False, 'route': public_route(route),
              'route_readable': echo.route_key(route) is not None,
              'possible_headphones': echo.possible_headphones(route),
              'stored_calibration': reason, 'stored_parameters': public_calibration(stored),
              'microphone_authorization': microphone, 'detector_backend': StreamingVAD(150).backend,
              'voice': voice, 'numpy': numpy, 'pyaudio': pyaudio,
              'environment': {name: environ.get(name) for name in ('MAXIMUS_SILENT', 'MAXIMUS_TTS', 'MAXIMUS_DUCK')}}
    report['ready'] = bool(numpy and pyaudio and voice and report['route_readable']
                           and microphone not in ('denied', 'restricted') and not silent_environment(environ))
    return report


def run_with_cocoa(function):
    """Run ``function`` on a worker while the main thread services Cocoa callbacks.

    The in-RAM reference renderer uses AVSpeechSynthesizer, whose buffers are
    delivered through run loops, exactly as in the explicit voice mode.
    """
    result, errors, finished = [], [], threading.Event()

    def work():
        try:
            result.append(function())
        except BaseException as error:
            errors.append(error)
        finally:
            finished.set()

    worker = threading.Thread(target=work, name='maximus-room-calibration', daemon=True)
    worker.start()
    try:
        import objc
        from Foundation import NSDate, NSDefaultRunLoopMode, NSRunLoop
        loop = NSRunLoop.currentRunLoop()
    except ImportError:
        objc = None
    while not finished.is_set():
        if objc is None:
            finished.wait(.05)
            continue
        with objc.autorelease_pool():
            if not loop.runMode_beforeDate_(NSDefaultRunLoopMode, NSDate.dateWithTimeIntervalSinceNow_(.05)):
                finished.wait(.05)
    worker.join()
    if errors:
        raise errors[0]
    return result[0]


def _print_event(event):
    print(json.dumps(event, separators=(',', ':')), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m voice.room_calibration', description=__doc__.split('\n\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status', help='show the route, permission and stored calibration; records nothing')
    run = commands.add_parser('run', help='record now: speaks, reads sentences and listens (about two minutes)')
    run.add_argument('--save', action='store_true', help='store the derived parameters if every criterion passes')
    run.add_argument('--incognito', action='store_true', help='RAM only: never save and never write a report')
    run.add_argument('--progress', action='store_true', help='print JSON progress events (one per line)')
    run.add_argument('--output', type=Path, help='write the JSON report (derived numbers only, no audio) here')
    args = parser.parse_args(argv)
    if args.command == 'status':
        print(json.dumps(status(), indent=2))
        return 0
    if args.incognito and (args.save or args.output):
        parser.error('Incognito keeps everything in RAM: --save and --output are not allowed')
    if args.progress:
        progress = _print_event
    else:
        def progress(event):
            if event.get('event') == 'step':
                suffix = f" ({event['trial']}/{event['of']})" if 'trial' in event else ''
                print(f"[calibration] {event['message']}{suffix}", file=sys.stderr, flush=True)
    session = RoomCalibration(save=args.save, incognito=args.incognito, progress=progress)
    handlers = {}

    def cancel(signum, frame):
        session.cancel()

    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        handlers[signum] = signal.signal(signum, cancel)
    try:
        report = run_with_cocoa(session.run)
    finally:
        for signum, handler in handlers.items():
            signal.signal(signum, handler)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    if args.progress:
        _print_event({'event': 'result', 'status': report['status'], 'condition': report['condition'],
                      'message': report['message'], 'saved': report['saved'], 'report': report})
    else:
        print(json.dumps(report, indent=2))
    return STATUS_EXIT[report['status']]


if __name__ == '__main__':
    sys.exit(main())
