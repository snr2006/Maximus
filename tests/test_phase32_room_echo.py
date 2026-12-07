"""Phase 32: explicit room echo calibration, without a microphone, speaker or person.

Every session here runs in ``tests.room_simulation``: generated PCM on a virtual
clock, a simulated speaker with an exact in-RAM reference, and temporary storage.
Nothing records, plays, opens a production database or touches system volume.
"""
from array import array
import contextlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import runpy
import signal
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np

import room_simulation as rs
from voice import echo
from voice import room_calibration as rc

ROOT = Path(__file__).resolve().parents[1]
CALIBRATION = {'version': 1, 'floor_rms': .008, 'margin': 2.6, 'echo_gain': .25, 'delay_samples': 160,
               'route_key': echo.route_key(rs.ROUTE), 'created': '2026-12-05T00:00:00Z', 'noise_dbfs': -58.2}


class TempCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.path = self.tmp / 'voice_calibration.json'

    def run_session(self, **options):
        session, room, parts = rs.session(self.tmp, **options)
        report = session.run()
        return report, session, room, parts

    def assert_released(self, session, parts):
        self.assertTrue(all(mic.closed for mic in parts['mics']))
        self.assertTrue(all(voice.closed for voice in parts['voices']))
        self.assertEqual(session.trials, [])
        self.assertIsNone(session.mic)
        self.assertIsNone(session.voice)

    def check(self, report, name):
        return next(row for row in report['checks'] if row['name'] == name)


class CalibrationModelTests(TempCase):
    def test_defaults_are_unchanged_without_a_calibration(self):
        reference = echo.PlaybackReference()
        self.assertEqual((reference.floor, reference.margin), (.006, 2.2))
        self.assertEqual((len(reference.gains), len(reference.delays)), (0, 0))
        self.assertFalse(reference.calibrated)

    def test_calibration_seeds_bounded_priors_never_below_the_defaults(self):
        reference = echo.PlaybackReference(echo.validate_calibration(CALIBRATION))
        self.assertTrue(reference.calibrated)
        self.assertEqual((reference.floor, reference.margin), (.008, 2.6))
        self.assertEqual(list(reference.gains), [.25] * echo.PRIOR_GAINS)
        self.assertEqual(list(reference.delays), [160] * echo.PRIOR_DELAYS)
        self.assertEqual(echo.BOUNDS['floor_rms'][0], echo.DEFAULT_FLOOR_RMS)
        self.assertEqual(echo.BOUNDS['margin'][0], echo.DEFAULT_MARGIN)

    def test_validation_rejects_weakened_or_malformed_parameters(self):
        self.assertIsNotNone(echo.validate_calibration(CALIBRATION))
        for change in ({'margin': 2.0}, {'floor_rms': .005}, {'floor_rms': .5}, {'echo_gain': math.nan},
                       {'echo_gain': math.inf}, {'margin': True}, {'delay_samples': 9999}, {'version': 2},
                       {'route_key': ''}, {'route_key': 'x' * 2000}, {'route_key': None}):
            with self.subTest(change=change):
                self.assertIsNone(echo.validate_calibration({**CALIBRATION, **change}))
        self.assertIsNone(echo.validate_calibration(['not', 'a', 'dict']))
        missing = dict(CALIBRATION)
        del missing['echo_gain']
        self.assertIsNone(echo.validate_calibration(missing))

    def test_store_is_atomic_private_and_route_bound(self):
        saved = echo.save_calibration(CALIBRATION, self.path)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(sorted(json.loads(self.path.read_text())), sorted(saved))
        self.assertEqual([p.name for p in self.tmp.iterdir()], ['voice_calibration.json'])
        self.assertEqual(echo.load_calibration(rs.ROUTE, self.path), (saved, 'applied'))
        self.assertEqual(echo.load_calibration(rs.HEADPHONES, self.path), (None, 'route_changed'))
        self.assertEqual(echo.load_calibration(None, self.path), (None, 'route_unavailable'))
        self.assertEqual(echo.load_calibration(rs.ROUTE, self.tmp / 'absent.json'), (None, 'none'))
        self.path.write_text('{broken')
        self.assertEqual(echo.load_calibration(rs.ROUTE, self.path), (None, 'invalid'))
        self.path.write_text(json.dumps({**CALIBRATION, 'pad': 'x' * 9000}))
        self.assertEqual(echo.load_calibration(rs.ROUTE, self.path), (None, 'invalid'))

    def test_refused_store_keeps_the_previous_calibration_bytes(self):
        echo.save_calibration(CALIBRATION, self.path)
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            echo.save_calibration({**CALIBRATION, 'margin': 1.0}, self.path)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([p.name for p in self.tmp.iterdir()], ['voice_calibration.json'])

    def test_route_identity_and_headphone_hint(self):
        self.assertEqual(echo.route_key(rs.ROUTE),
                         'BuiltInMicrophoneDevice|imic|BuiltInSpeakerDevice|ispk')
        self.assertIsNone(echo.route_key(None))
        self.assertTrue(echo.possible_headphones(rs.HEADPHONES))
        self.assertFalse(echo.possible_headphones(rs.ROUTE))

    def test_renderer_applies_a_calibration_only_on_its_measured_route(self):
        routes = [rs.ROUTE]
        with patch.object(echo.ReferenceRenderer, '_render', lambda *args: None):
            renderer = echo.ReferenceRenderer(echo.validate_calibration(CALIBRATION), route_probe=lambda: routes[0])
            self.addCleanup(renderer.close)
            first = renderer.begin('A sentence for the test.', 'Tom')
            self.assertTrue(first.calibrated)
            self.assertEqual(list(first.gains), [.25] * echo.PRIOR_GAINS)
            routes[0] = rs.HEADPHONES
            second = renderer.begin('Another sentence here.', 'Tom')
            self.assertFalse(second.calibrated)
            self.assertEqual((second.floor, second.margin, len(second.gains)), (.006, 2.2, 0))
            self.assertTrue(renderer.route_mismatch)
            routes[0] = None
            self.assertFalse(renderer.begin('Third sentence here.', 'Tom').calibrated)
            plain = echo.ReferenceRenderer()
            self.addCleanup(plain.close)
            self.assertFalse(plain.begin('No calibration here.', 'Tom').calibrated)

    def test_enable_playback_reference_carries_the_calibration_into_the_speaker_path(self):
        from utils import tts
        previous = tts._speaker._reference_renderer
        tts._speaker._reference_renderer = None
        self.addCleanup(setattr, tts._speaker, '_reference_renderer', previous)
        probe = lambda: rs.ROUTE
        calibration = echo.validate_calibration(CALIBRATION)
        with patch.dict(os.environ, {'MAXIMUS_SILENT': '0'}), \
                patch.object(echo.ReferenceRenderer, '_render', lambda *args: None):
            accessor = tts.enable_playback_reference(calibration, route_probe=probe)
            renderer = tts._speaker._reference_renderer
            self.addCleanup(renderer.close)
            self.assertEqual(accessor, tts._speaker.playback_reference)
            self.assertIs(renderer.calibration, calibration)
            self.assertIs(renderer.route_probe, probe)
            self.assertTrue(renderer.begin('Clause for the live path.', 'Tom').calibrated)
        with patch.dict(os.environ, {'MAXIMUS_SILENT': '1'}):
            tts._speaker._reference_renderer = None
            tts.enable_playback_reference(calibration, route_probe=probe)
            self.assertIsNone(tts._speaker._reference_renderer)

    def test_explicit_voice_session_reads_the_calibration_and_hands_it_to_playback(self):
        from app import main
        calibration = echo.validate_calibration(CALIBRATION)
        saved = (main._speech_queue, main._voice_listener, main._ipc_server)
        self.addCleanup(lambda: setattr(main, '_speech_queue', saved[0]) or
                        setattr(main, '_voice_listener', saved[1]) or setattr(main, '_ipc_server', saved[2]))
        route = MagicMock(return_value=rs.ROUTE)
        with patch.object(main, 'MaximusAssistant'), patch.object(main, 'start_session_retention'), \
                patch.object(main, 'set_state'), patch.object(main, '_banner'), \
                patch.object(main, 'resolve_whisper_repo', return_value='repo'), \
                patch('utils.memory.ensure_default_session', return_value='session'), \
                patch('voice.stt.VoiceListener') as listener, patch.object(main, 'TextIpcServer'), \
                patch.object(main, 'start_watchlist'), patch.object(main, '_idle_watcher'), \
                patch.object(main, '_serve_voice_responses'), \
                patch('voice.echo.current_route', route), \
                patch('voice.echo.load_calibration', return_value=(calibration, 'applied')) as load, \
                patch.object(main.tts, 'enable_playback_reference', return_value='accessor') as enable, \
                patch('builtins.print'):
            main.start_voice()
        load.assert_called_once_with(rs.ROUTE)
        enable.assert_called_once_with(calibration, route_probe=route)
        self.assertEqual(listener.call_args.kwargs['playback_reference'], 'accessor')


class AnalysisTests(TempCase):
    def test_levels_are_reported_in_dbfs(self):
        sine = array('h', (round(32767 * math.sin(2 * math.pi * 500 * i / 16000)) for i in range(16000)))
        stats = echo.level_stats([sine[i:i + 160] for i in range(0, 16000, 160)])
        self.assertAlmostEqual(stats['rms_dbfs'], -3.01, delta=.02)
        self.assertGreater(stats['clipped_fraction'], 0)
        silent = echo.level_stats([array('h', [0]) * 160])
        self.assertIsNone(silent['rms_dbfs'])
        self.assertEqual(silent['clipped_fraction'], 0.)
        self.assertEqual(echo.dbfs(32768), 0.)

    def test_latency_is_measured_from_the_onset_to_the_decision_frame(self):
        onset = 10_000_000_000
        judge = lambda onsets: echo.judge_onsets(onsets, onset, tolerance_ms=30, window_ms=1000)
        self.assertEqual(judge([(onset + 20_000_000, onset + 60_000_000)]),
                         {'outcome': 'detected', 'latency_ms': 60.0})
        self.assertEqual(judge([(onset - 20_000_000, onset + 10_000_000)])['outcome'], 'detected')
        self.assertEqual(judge([(onset - 40_000_000, onset - 10_000_000)]),
                         {'outcome': 'false_interruption', 'latency_ms': None})
        self.assertEqual(judge([]), {'outcome': 'missed', 'latency_ms': None})
        self.assertEqual(judge([(onset + 1_200_000_000, onset + 1_210_000_000)])['outcome'], 'missed')

    def test_missing_measurements_fail_but_observed_zero_passes(self):
        empty = echo.summarize_mixtures([])
        self.assertEqual((empty['usable'], empty['false_interruptions']), (0, 0))
        self.assertIsNone(empty['latency_p95_ms'])
        report = rc.new_report(False, False)
        rows = {row['name']: row for row in rc.evaluate_checks(report)}
        self.assertTrue(all(not row['passed'] for row in rows.values()))
        self.assertIsNone(rows['validation_false_interruptions']['measured'])
        report['validation'] = {'calibrated_false_interruptions': 0, 'default_false_interruptions': 0}
        rows = {row['name']: row for row in rc.evaluate_checks(report)}
        self.assertEqual(rows['validation_false_interruptions']['measured'], 0)
        self.assertTrue(rows['validation_false_interruptions']['passed'])

    def test_nearest_rank_percentiles(self):
        self.assertEqual(echo.nearest_rank([5, 1, 4, 2, 3], 50), 3)
        self.assertEqual(echo.nearest_rank([5, 1, 4, 2, 3], 95), 5)
        self.assertIsNone(echo.nearest_rank([], 95))

    def test_double_talk_outcomes_distinguish_missed_unusable_and_premature(self):
        clock = rs.VirtualClock()
        room = rs.Room(clock, person=rs.Person(interrupts=False))
        voice = rs.FakeVoice(room, clock)

        def capture(speech_at=None):
            frames, ends, guards = [], [], []
            voice.speak(rc.DOUBLE_TALK_SENTENCES[0])
            reference = voice.current
            if speech_at is not None:
                room.add_speech(reference.start_ns + int(speech_at * 1e9), 2500)
            while voice.echo_guard_active():
                frame, end = room.read()
                frames.append(frame), ends.append(end), guards.append(True)
            return {'frames': frames, 'ends': ends, 'guards': guards, 'reference': reference,
                    'playback_end_ns': voice.end_ns, 'guard_end_ns': ends[-1], 'onsets': []}

        fit = [capture() for _ in range(3)]
        model = echo.fit_echo_envelope(fit, 40.)
        self.assertIsNotNone(model)
        quiet = capture()
        self.assertEqual(rc.classify_double_talk(quiet, model, 40.)['outcome'], 'unusable')
        quiet['onsets'] = [(quiet['ends'][50], quiet['ends'][52])]
        self.assertEqual(rc.classify_double_talk(quiet, model, 40.)['outcome'], 'false_interruption')
        spoken = capture(speech_at=.5)
        missed = rc.classify_double_talk(spoken, model, 40.)
        self.assertEqual(missed['outcome'], 'missed')
        self.assertAlmostEqual(missed['onset_after_playback_start_ms'], 630, delta=40)
        estimate = spoken['reference'].start_ns + int(missed['onset_after_playback_start_ms'] * 1e6)
        spoken['onsets'] = [(estimate + 10_000_000, estimate + 70_000_000)]
        self.assertEqual(rc.classify_double_talk(spoken, model, 40.),
                         {**missed, 'outcome': 'detected', 'latency_ms': 70.0})
        spoken['onsets'] = [(estimate - 300_000_000, estimate - 290_000_000)]
        self.assertEqual(rc.classify_double_talk(spoken, model, 40.)['outcome'], 'false_interruption')
        self.assertEqual(rc.classify_double_talk({**spoken, 'reference': None}, model, 40.)['reason'],
                         'reference_unavailable')

    def test_a_live_decision_is_attributed_to_the_echo_rules_or_the_unanchored_path(self):
        # Room run 3 had two live interruptions with no near-end speech anywhere in the trial;
        # its report could not say which detector path decided. The diagnosis replays the
        # calibrated detector over the frames seen up to the live decision (numbers only).
        calibration, result = rs.fit_room(**rs.LOUD_ROOM)
        self.assertEqual(result, 'fitted')
        spoken, onsets, _, threshold, _ = rs.detector_trial(seed=40, reply_at=1., calibration=calibration,
                                                            **rs.LOUD_ROOM)
        self.assertTrue(onsets)
        spoken['onset_anchored'] = [True]
        diagnosis = rc.diagnose_decision(spoken, calibration, threshold)
        start = spoken['reference'].start_ns
        self.assertEqual(diagnosis, {
            'decision_after_playback_start_ms': round((onsets[0][1] - start) / 1e6, 1),
            'reference_anchored_at_decision': True,
            'replayed_decision_after_playback_start_ms': round((onsets[0][1] - start) / 1e6, 1)})
        quiet, quiet_onsets, _, threshold, _ = rs.detector_trial(seed=41, calibration=calibration, **rs.LOUD_ROOM)
        self.assertEqual(quiet_onsets, [])
        decision = quiet['ends'][120]
        quiet['onsets'], quiet['onset_anchored'] = [(decision - 20_000_000, decision)], [False]
        diagnosis = rc.diagnose_decision(quiet, calibration, threshold)
        self.assertEqual(diagnosis['decision_after_playback_start_ms'], round((decision - quiet['reference'].start_ns)
                                                                              / 1e6, 1))
        self.assertIs(diagnosis['reference_anchored_at_decision'], False)
        self.assertIsNone(diagnosis['replayed_decision_after_playback_start_ms'])
        none = {'decision_after_playback_start_ms': None, 'reference_anchored_at_decision': None,
                'replayed_decision_after_playback_start_ms': None}
        self.assertEqual(rc.diagnose_decision({**quiet, 'onsets': []}, calibration, threshold), none)
        self.assertEqual(rc.diagnose_decision({**quiet, 'reference': None}, calibration, threshold), none)
        self.assertIsNone(rc.diagnose_decision(quiet, None, threshold)['replayed_decision_after_playback_start_ms'])


class SessionOutcomeTests(TempCase):
    def test_quiet_room_passes_and_stores_only_derived_parameters(self):
        report, session, room, parts = self.run_session(save=True)
        self.assertEqual(report['status'], 'passed', report['checks'])
        self.assertTrue(report['saved'])
        self.assertEqual((report['stored_calibration_before'], report['stored_calibration_after']),
                         ('none', 'applied'))
        stored = json.loads(self.path.read_text())
        # Derived numbers only: the bounded parameters and the 300 ms echo-energy envelope.
        self.assertLessEqual(set(stored), {'version', 'floor_rms', 'margin', 'echo_gain', 'delay_samples',
                                           'route_key', 'created', 'noise_dbfs', 'envelope_response',
                                           'envelope_safety', 'envelope_strict_db'})
        self.assertEqual(len(stored['envelope_response']), echo.ENVELOPE_TAPS)
        self.assertEqual(echo.validate_calibration(stored), stored)
        self.assertEqual(stored['route_key'], echo.route_key(rs.ROUTE))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual([p.name for p in self.tmp.iterdir()], ['voice_calibration.json'])
        self.assertEqual(len(report['checks']), 16)
        self.assertTrue(all(row['passed'] for row in report['checks']))
        self.assertEqual(report['echo_trials'][0]['role'], 'fit')
        self.assertEqual(report['echo_trials'][-1]['role'], 'validation')
        self.assertEqual(sum(row['role'] == 'validation' for row in report['echo_trials']), 3)
        self.assert_released(session, parts)

    def test_delayed_attenuated_echo_is_measured_in_the_fitted_parameters(self):
        report, *_ = self.run_session(room_options={'delay_ms': 80., 'echo_gain': .15})
        fitted = report['fit']['calibration']
        self.assertAlmostEqual(fitted['delay_ms'], 80., delta=2.5)
        self.assertAlmostEqual(fitted['echo_gain'], .15, delta=.02)
        self.assertGreater(report['echo_coupling_median_db'], 15)

    def test_room_noise_sets_floor_and_detector_threshold_within_bounds(self):
        report, *_ = self.run_session(room_options={'noise_rms': 120.})
        self.assertAlmostEqual(report['noise']['rms_dbfs'], 20 * math.log10(120 / 32768), delta=.5)
        self.assertAlmostEqual(report['noise']['vad_threshold_rms'], 420, delta=25)
        floor = report['fit']['calibration']['floor_rms']
        self.assertAlmostEqual(floor, 4 * 120 / 32768, delta=.0008)
        low, high = echo.BOUNDS['floor_rms']
        self.assertTrue(low <= floor <= high)

    def test_reverberant_tail_keeps_the_onset_estimate_sound(self):
        report, *_ = self.run_session(room_options={'reverb': .4})
        self.assertTrue(self.check(report, 'onset_estimator_echo_only')['passed'])
        self.assertTrue(self.check(report, 'onset_estimator_error')['passed'])
        self.assertGreaterEqual(report['onset_estimator']['safety_db'], 0)
        self.assertEqual(report['onset_estimator']['echo_only_false_detections'], 0)

    def test_calibration_improves_held_out_detection_over_the_defaults(self):
        report, *_ = self.run_session(room_options={'reverb': .2})
        mixtures = report['mixtures']
        self.assertGreater(mixtures['calibrated']['detected'], mixtures['default']['detected'])
        self.assertTrue(self.check(report, 'no_regression')['passed'])
        self.assertEqual(report['validation']['calibrated_false_interruptions'], 0)

    def test_calibration_preserves_held_out_behaviour_in_a_quiet_room(self):
        report, *_ = self.run_session()
        measured = self.check(report, 'no_regression')['measured']
        self.assertEqual(measured['calibrated_false_interruptions'], measured['default_false_interruptions'])
        self.assertGreaterEqual(measured['calibrated_detected'], measured['default_detected'])

    def test_clipping_is_not_certifiable_and_stores_nothing(self):
        report, session, room, parts = self.run_session(room_options={'echo_gain': 6.}, save=True)
        self.assertEqual((report['status'], report['condition']), ('not_certifiable', 'clipping'))
        self.assertFalse(self.path.exists())
        self.assert_released(session, parts)

    def test_silent_microphone_cannot_certify_echo_rejection(self):
        report, session, room, parts = self.run_session(room_options={'silent': True}, save=True)
        self.assertEqual((report['status'], report['condition']), ('not_certifiable', 'silent_capture'))
        self.assertIn('Privacy & Security > Microphone', report['message'])
        self.assertEqual(report['echo_trials'], [])
        self.assertFalse(any(row['passed'] for row in report['checks']))
        self.assertFalse(self.path.exists())

    def test_headphones_without_acoustic_coupling_keep_the_defaults(self):
        echo.save_calibration(CALIBRATION, self.path)
        before = self.path.read_bytes()
        report, session, room, parts = self.run_session(room_options={'echo_gain': 0.}, route=rs.HEADPHONES,
                                                        save=True)
        self.assertEqual((report['status'], report['condition']), ('not_certifiable', 'no_acoustic_coupling'))
        self.assertTrue(report['possible_headphones'])
        self.assertLess(report['echo_coupling_median_db'], echo.CRITERIA['coupling_min_db'])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(report['stored_calibration_before'], 'route_changed')

    def test_missing_reference_is_insufficient_signal(self):
        report, *_ = self.run_session(voice_options={'reference': False}, save=True)
        self.assertEqual((report['status'], report['condition']), ('not_certifiable', 'insufficient_signal'))
        self.assertEqual({row['reason'] for row in report['echo_trials']}, {'reference_unavailable'})
        self.assertFalse(self.path.exists())

    def test_a_one_second_launch_gap_still_calibrates_when_the_reference_starts_with_the_audio(self):
        # First physical run, December 5, 2026: `say` sounded about 1,000 ms after launch.
        report, session, room, parts = self.run_session(voice_options={'launch_ms': 1000.}, save=True)
        self.assertEqual(report['status'], 'passed', report['checks'])
        self.assertTrue(report['saved'])
        for row in report['echo_trials']:
            self.assertTrue(row['usable'], row)
            self.assertAlmostEqual(row['playback_ms'], 1600., delta=20.)
        self.assertAlmostEqual(report['fit']['calibration']['delay_ms'], 40., delta=2.5)
        self.assert_released(session, parts)

    def test_a_reference_anchored_at_launch_is_never_certified(self):
        # The defect the physical run exposed: the reference started one second before the audio.
        report, session, room, parts = self.run_session(voice_options={'launch_ms': 1000., 'anchor': 'launch'},
                                                        save=True)
        self.assertEqual((report['status'], report['condition']), ('not_certifiable', 'insufficient_signal'))
        self.assertEqual({row['reason'] for row in report['echo_trials']}, {'reference_incomplete'})
        self.assertFalse(self.path.exists())
        self.assert_released(session, parts)

    def test_a_reference_that_never_starts_is_unavailable_not_an_error(self):
        report, session, room, parts = self.run_session(voice_options={'anchor': None}, save=True)
        self.assertEqual((report['status'], report['condition']), ('not_certifiable', 'insufficient_signal'))
        self.assertEqual({row['reason'] for row in report['echo_trials']}, {'reference_unavailable'})
        self.assertFalse(self.path.exists())
        self.assert_released(session, parts)

    def test_no_replies_and_no_interruptions_fail_without_storing(self):
        echo.save_calibration(CALIBRATION, self.path)
        before = self.path.read_bytes()
        report, *_ = self.run_session(person=rs.Person(replies=False, interrupts=False), save=True)
        self.assertEqual(report['status'], 'failed')
        self.assertFalse(report['saved'])
        self.assertEqual({row['reason'] for row in report['speech_clips']}, {'no_speech'})
        self.assertEqual(report['double_talk']['usable'], 0)
        self.assertEqual(report['double_talk']['unusable'], 5)
        self.assertFalse(self.check(report, 'double_talk_trials')['passed'])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(report['stored_calibration_after'], 'applied')

    def test_independent_near_end_speech_during_echo_trials_is_never_stored(self):
        report, *_ = self.run_session(person=rs.Person(talks_during_echo=True), save=True)
        self.assertGreater(sum(row['live_default_false_interruptions'] for row in report['echo_trials']), 0)
        self.assertNotEqual(report['status'], 'passed')
        self.assertFalse(self.path.exists())

    @contextlib.contextmanager
    def detector_returning(self, verdict):
        """Every playback slice is echo (True) or near-end (False), whatever the room."""
        original = echo.PlaybackReference.echoes

        def echoes(reference, frame, end_ns):
            original(reference, frame, end_ns)  # the path is still learned
            return verdict
        with patch.object(echo.PlaybackReference, 'echoes', echoes), \
                patch.object(echo.PlaybackReference, 'near_end', return_value=not verdict):
            yield

    def test_a_detector_that_suppresses_every_interruption_fails(self):
        with self.detector_returning(True):
            report, *_ = self.run_session(save=True)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(report['validation']['calibrated_false_interruptions'], 0)
        self.assertFalse(self.check(report, 'mixture_detection')['passed'])
        self.assertFalse(self.check(report, 'double_talk_detection')['passed'])
        self.assertEqual(report['double_talk']['detected'], 0)
        self.assertFalse(self.path.exists())

    def test_a_detector_that_accepts_its_own_playback_fails_echo_only(self):
        with self.detector_returning(False):
            report, *_ = self.run_session(save=True)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(report['fit']['result'], 'echo_not_rejected')
        self.assertGreater(sum(row['live_default_false_interruptions'] for row in report['echo_trials']), 0)
        self.assertFalse(self.check(report, 'fit_result')['passed'])
        self.assertIsNone(report['double_talk'])
        self.assertFalse(self.path.exists())

    def test_live_double_talk_reports_units_and_timing_origins(self):
        report, *_ = self.run_session()
        double = report['double_talk']
        self.assertEqual(double['attempted'], 5)
        self.assertEqual(double['usable'], double['detected'] + double['missed'] + double['false_interruptions'])
        for row in double['trials']:
            if row['outcome'] == 'detected':
                self.assertGreaterEqual(row['latency_ms'], 0)
                self.assertTrue(row['calibration_applied'])
        self.assertIn('decision_latency_ms', report['units'])
        self.assertIn('human reaction time is never part of a latency', report['units']['live_onset'])
        self.assertEqual(report['criteria'], echo.CRITERIA)


class EchoEnvelopeTests(TempCase):
    """Hearing "stop Maximus" over loud own echo, the failure of the first physical room run.

    There the reply was only about 4 dB louder than the echo, so it still correlated with
    the reference and the coherence rule called it echo until a pause in the reading.
    A calibration now also stores the echo's 300 ms energy envelope; the live detector
    treats a slice as the person when it is louder than the echo the reference predicts.
    """

    def calibration(self, **changes):
        taps = [0.] * echo.ENVELOPE_TAPS
        taps[4] = (CALIBRATION['echo_gain'] * 32768) ** 2  # all the echo energy 40-50 ms later
        return {**CALIBRATION, 'envelope_response': taps, 'envelope_safety': 1.5, 'envelope_strict_db': 3.,
                **changes}

    def sweep(self, calibration, backends=()):
        outcomes, latencies = [], []
        for index in range(12):
            _, onsets, true_onset, *_ = rs.detector_trial(seed=index % 3, reply_at=.3 + .25 * index,
                                                          calibration=calibration, backends=backends,
                                                          **rs.LOUD_ROOM)
            judged = echo.judge_onsets(onsets, true_onset, tolerance_ms=echo.CRITERIA['onset_tolerance_ms'],
                                       window_ms=echo.CRITERIA['detection_window_ms'])
            outcomes.append(judged['outcome'])
            if judged['outcome'] == 'detected':
                latencies.append(judged['latency_ms'])
        return outcomes, latencies

    def test_an_envelope_round_trips_and_older_calibrations_stay_valid(self):
        saved = echo.save_calibration(self.calibration(), self.path)
        self.assertEqual(echo.load_calibration(rs.ROUTE, self.path), (saved, 'applied'))
        self.assertEqual((saved['envelope_strict_db'], saved['envelope_safety']), (3., 1.5))
        self.assertIsNotNone(echo.PlaybackReference(saved).envelope)
        older = echo.validate_calibration(CALIBRATION)
        self.assertNotIn('envelope_response', older)
        self.assertIsNone(echo.envelope_model(older))
        self.assertIsNone(echo.PlaybackReference(older).envelope)
        self.assertIsNone(echo.PlaybackReference(older).near_end(1e9, 0))

    def test_tampered_or_degenerate_envelopes_are_refused(self):
        taps = self.calibration()['envelope_response']
        for change in ({'envelope_response': taps[:-1]}, {'envelope_response': taps + [0.]},
                       {'envelope_response': [-1.] + taps[1:]}, {'envelope_response': [math.nan] + taps[1:]},
                       {'envelope_response': [True] + taps[1:]}, {'envelope_response': 'loud'},
                       {'envelope_response': [value / 1000 for value in taps]},  # predicts almost no echo
                       {'envelope_response': [value * 1000 for value in taps]},
                       {'envelope_strict_db': 2.9}, {'envelope_strict_db': 9.1}, {'envelope_strict_db': None},
                       {'envelope_safety': .5}, {'envelope_safety': math.inf}, {'noise_dbfs': None}):
            with self.subTest(change=str(change)[:60]):
                self.assertIsNone(echo.validate_calibration(self.calibration(**change)))
        partial = {**CALIBRATION, 'envelope_strict_db': 3.}
        self.assertIsNone(echo.validate_calibration(partial))

    def test_a_slice_is_near_end_only_when_louder_than_the_predicted_echo(self):
        reference = echo.PlaybackReference(echo.validate_calibration(self.calibration()))
        self.assertIsNone(reference.near_end(1e9, 0))  # never before the clause audibly starts
        start = 1_000_000_000
        reference.start_ns = start
        silence, voice = np.zeros(8000), np.full(8000, .1)  # 16 kHz: 500 ms silent, then power .01
        reference.append(np.concatenate((silence, voice)).astype(np.float32), 16000)
        at = lambda ms: start + int(ms * 1e6)
        self.assertIsNone(reference.near_end(1e9, at(1200)))  # beyond the rendered reference
        # Over the silent start only room noise is expected: (-58.2 dBFS)^2 x 1.5 x 3 dB.
        expected = (10 ** (-58.2 / 20) * 32768) ** 2 * 1.5 * 10 ** .3
        self.assertTrue(reference.near_end(expected * 1.05, at(300)))
        self.assertFalse(reference.near_end(expected * .95, at(300)))
        # 200 ms into the voice, the echo of the frame 50 ms earlier is expected.
        expected = ((.25 * 32768) ** 2 * .01 + (10 ** (-58.2 / 20) * 32768) ** 2) * 1.5 * 10 ** .3
        self.assertTrue(reference.near_end(expected * 1.05, at(700)))
        self.assertFalse(reference.near_end(expected * .95, at(700)))
        self.assertFalse(reference.near_end((.25 * 32768) ** 2 * .01, at(700)))  # the echo itself
        reference.complete = True  # after the clause, its echo dies away within the 300 ms response
        self.assertTrue(reference.near_end(expected * .95, at(1400)))

    def test_stop_over_loud_echo_is_decided_within_the_criterion_after_calibration(self):
        calibration, result = rs.fit_room(**rs.LOUD_ROOM)
        self.assertEqual(result, 'fitted')
        self.assertIn(calibration['envelope_strict_db'], echo.ENVELOPE_STRICT_DB)
        held_out = [len(rs.detector_trial(seed=seed, calibration=calibration, **rs.LOUD_ROOM)[1])
                    for seed in range(20, 26)]
        self.assertEqual(held_out, [0] * 6)  # echo-only clauses the fit never saw
        outcomes, latencies = self.sweep(calibration)
        self.assertEqual(outcomes, ['detected'] * 12)
        self.assertLessEqual(echo.nearest_rank(latencies, 95), echo.CRITERIA['decision_latency_p95_max_ms'])
        # Without the envelope the reply is missed over most of the reading, as in the room.
        plain = {name: value for name, value in calibration.items() if not name.startswith('envelope_')}
        for fallback in (None, plain):
            outcomes, _ = self.sweep(fallback)
            self.assertGreaterEqual(outcomes.count('missed'), 6)
            self.assertEqual(outcomes.count('false_interruption'), 0)

    @unittest.skipUnless(importlib.util.find_spec('webrtcvad'), 'webrtcvad is not installed')
    def test_the_production_webrtc_detector_also_hears_stop_over_loud_echo(self):
        calibration, _ = rs.fit_room(backends=None, **rs.LOUD_ROOM)
        held_out = [len(rs.detector_trial(seed=seed, calibration=calibration, backends=None, **rs.LOUD_ROOM)[1])
                    for seed in range(20, 26)]
        self.assertEqual(held_out, [0] * 6)
        outcomes, latencies = self.sweep(calibration, backends=None)
        self.assertEqual(outcomes, ['detected'] * 12)
        self.assertLessEqual(echo.nearest_rank(latencies, 95), echo.CRITERIA['decision_latency_p95_max_ms'])

    def test_the_strict_margin_rises_until_the_fit_trials_stay_silent(self):
        made = [rs.detector_trial(seed=100 + index, **rs.LOUD_ROOM) for index in range(3)]
        fit, threshold, noise_rms = [item[0] for item in made], made[0][3], made[0][4]
        envelope = echo.fit_echo_envelope(fit, noise_rms)
        fitted = lambda db: echo.fit_calibration(
            fit, noise_rms, rs.ROUTE, threshold=threshold, backends=(),
            envelope={**envelope, 'response': envelope['response'] * 10 ** (-db / 10)})[0]
        underestimated = fitted(4)  # an envelope 4 dB low would interrupt at 3 dB
        self.assertGreater(underestimated['envelope_strict_db'], 3.)
        self.assertFalse(any(echo.replay(trial, underestimated, threshold=threshold, backends=())[0]
                             for trial in fit))
        for db in (12, 30):  # never silent, or beyond the coherent gain: coherence rule only
            with self.subTest(db=db):
                self.assertNotIn('envelope_response', fitted(db))

    def test_a_loud_room_session_hears_stop_over_its_own_echo(self):
        report, *_ = self.run_session(room_options=rs.LOUD_ROOM, person=rs.Person(reply_level=rs.LOUD_REPLY),
                                      voice_options={'launch_ms': 1000., 'seconds': 5.}, save=True)
        self.assertEqual(report['status'], 'passed', [row for row in report['checks'] if not row['passed']])
        self.assertIsNotNone(report['fit']['calibration']['envelope'])
        self.assertEqual(sum(row['live_default_false_interruptions'] for row in report['echo_trials']), 0)
        self.assertEqual(report['validation']['calibrated_false_interruptions'], 0)
        double = report['double_talk']
        self.assertEqual((double['usable'], double['detected'], double['false_interruptions']), (5, 5, 0))
        self.assertLessEqual(double['latency_p95_ms'], echo.CRITERIA['decision_latency_p95_max_ms'])
        for row in double['trials']:
            self.assertIs(row['reference_anchored_at_decision'], True)
            self.assertGreater(row['decision_after_playback_start_ms'], 0)
            self.assertEqual(row['replayed_decision_after_playback_start_ms'], row['decision_after_playback_start_ms'])
        self.assertIn('replayed_decision_after_playback_start_ms', report['units'])
        self.assertIn('envelope_response', json.loads(self.path.read_text()))


class LifecycleTests(TempCase):
    def test_construction_and_status_never_record_or_play(self):
        made = []
        session = rc.RoomCalibration(microphone=lambda: made.append('mic'), voice=lambda probe: made.append('voice'),
                                     calibration_path=self.path)
        self.assertEqual(made, [])
        self.assertFalse(session.started)
        with patch('pyaudio.PyAudio', side_effect=AssertionError('microphone opened')), \
                patch('utils.tts.get_deep_male_voice', return_value='Tom'):
            status = rc.status(environ={}, route_probe=lambda: rs.ROUTE, authorization=lambda: 'authorized',
                               path=self.path)
        self.assertFalse(status['records_audio'])
        self.assertEqual(status['stored_calibration'], 'none')
        self.assertFalse(self.path.exists())

    def test_cancel_before_start_releases_immediately(self):
        session, room, parts = rs.session(self.tmp, save=True)
        session.cancel()
        report = session.run()
        self.assertEqual((report['status'], report['condition']), ('cancelled', 'cancelled'))
        self.assertLessEqual(room.frames_read, 1)
        self.assert_released(session, parts)
        self.assertFalse(self.path.exists())

    def test_cancel_during_echo_trials_releases_devices_and_buffers(self):
        session, room, parts = rs.session(self.tmp, save=True)
        original = session.progress

        def progress(event):
            original(event)
            if event.get('event') == 'trial':
                session.cancel()

        session.progress = progress
        report = session.run()
        self.assertEqual(report['status'], 'cancelled')
        self.assertEqual(len(report['echo_trials']), 1)
        self.assertGreater(parts['voices'][0].stops, 0)
        self.assert_released(session, parts)
        self.assertFalse(self.path.exists())
        self.assertFalse(report['audio_retained'])

    def test_session_limit_times_out_and_cleans_up(self):
        report, session, room, parts = self.run_session(session_limit=12., save=True)
        self.assertEqual((report['status'], report['condition']), ('timeout', 'timeout'))
        self.assert_released(session, parts)
        self.assertFalse(self.path.exists())

    def test_denied_permission_never_opens_the_microphone(self):
        report, session, room, parts = self.run_session(authorization='denied')
        self.assertEqual((report['status'], report['condition']), ('not_certifiable', 'permission_denied'))
        self.assertEqual(parts['mics'], [])
        self.assertTrue(parts['voices'][0].closed)

    def test_permission_prompt_waits_for_the_answer(self):
        report, session, room, parts = self.run_session(authorization=['not_determined', 'not_determined',
                                                                       'not_determined', 'authorized'])
        self.assertEqual(report['status'], 'passed')
        self.assertIn('permission', [event.get('step') for event in parts['events']])
        report, session, room, parts = self.run_session(authorization=['not_determined', 'not_determined',
                                                                       'denied'])
        self.assertEqual(report['condition'], 'permission_denied')
        self.assert_released(session, parts)

    def test_unavailable_microphone_is_reported(self):
        session, room, parts = rs.session(self.tmp)
        session.microphone_factory = MagicMock(side_effect=OSError('no input device'))
        report = session.run()
        self.assertEqual((report['condition'], report['detail']), ('microphone_unavailable', 'OSError'))
        self.assertTrue(parts['voices'][0].closed)

    def test_route_change_stops_the_session_without_storing(self):
        routes = [rs.ROUTE] * 6 + [rs.HEADPHONES]
        report, session, room, parts = self.run_session(routes=routes, save=True)
        self.assertEqual((report['status'], report['condition']), ('not_certifiable', 'route_changed'))
        self.assertFalse(self.path.exists())
        self.assert_released(session, parts)

    def test_unreadable_route_is_never_certified(self):
        report, *_ = self.run_session(route=None, save=True)
        self.assertEqual(report['condition'], 'route_unavailable')
        self.assertFalse(self.path.exists())

    def test_device_exception_is_contained_and_cleaned_up(self):
        report, session, room, parts = self.run_session(mic_options={'fail_after': 700}, save=True)
        self.assertEqual((report['status'], report['condition'], report['detail']),
                         ('error', 'exception', 'RuntimeError'))
        self.assert_released(session, parts)
        self.assertFalse(self.path.exists())

    def test_repeated_runs_need_new_sessions_and_replace_atomically(self):
        report, session, *_ = self.run_session(save=True)
        self.assertTrue(report['saved'])
        with self.assertRaises(RuntimeError):
            session.run()
        first = json.loads(self.path.read_text())
        report, *_ = self.run_session(save=True, room_options={'echo_gain': .2})
        self.assertTrue(report['saved'])
        second = json.loads(self.path.read_text())
        self.assertLess(second['echo_gain'], first['echo_gain'] - .05)
        self.assertEqual([p.name for p in self.tmp.iterdir()], ['voice_calibration.json'])

    def test_silent_service_flags_refuse_before_any_device(self):
        for environ in ({'MAXIMUS_SILENT': '1'}, {'MAXIMUS_TTS': '0'}):
            with self.subTest(environ=environ):
                report, session, room, parts = self.run_session(environ=environ, save=True)
                self.assertEqual(report['condition'], 'silent_mode')
                self.assertEqual((parts['mics'], parts['voices']), ([], []))

    def test_incognito_keeps_everything_in_ram(self):
        report, *_ = self.run_session(save=True, incognito=True)
        self.assertEqual(report['status'], 'passed')
        self.assertFalse(report['saved'])
        self.assertIn('Incognito', report['message'])
        self.assertEqual(list(self.tmp.iterdir()), [])
        for argv in (['run', '--incognito', '--save'], ['run', '--incognito', '--output', str(self.tmp / 'r.json')]):
            with self.subTest(argv=argv), patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
                rc.main(argv)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_report_holds_no_audio_and_bounded_buffers(self):
        report, *_ = self.run_session()
        text = json.dumps(report)
        self.assertLess(len(text), 64 * 1024)
        self.assertNotIn('"frames"', text)
        self.assertFalse(report['audio_retained'])
        self.assertLessEqual(report['frames_held_peak'], rc.MAX_STORED_FRAMES)

    def test_no_database_real_store_volume_or_osascript(self):
        real = echo.CALIBRATION_PATH
        existed = real.exists()
        with patch('sqlite3.connect', side_effect=AssertionError('database opened')), \
                patch('utils.processes.Popen', side_effect=AssertionError('process started')), \
                patch('subprocess.Popen', side_effect=AssertionError('process started')):
            report, *_ = self.run_session(save=True)
        self.assertEqual(report['status'], 'passed')
        self.assertEqual(real.exists(), existed)
        for path in (ROOT / 'voice' / 'room_calibration.py', ROOT / 'app' / 'desktop_calibration.py'):
            source = path.read_text().lower()
            for word in ('osascript', 'set volume', 'output volume', 'agent_credibility'):
                self.assertNotIn(word, source)

    def test_production_voice_uses_a_private_speaker_without_ducking(self):
        with patch('utils.tts.Speaker') as speaker, patch.object(rc.echo, 'ReferenceRenderer') as renderer:
            voice = rc.ProductionVoice(lambda: rs.ROUTE)
            speaker.assert_called_once_with(enabled=True, duck_enabled=False)
            renderer.assert_called_once()
            self.assertIs(speaker.return_value._reference_renderer, renderer.return_value)
            voice.set_calibration(CALIBRATION)
            self.assertIs(renderer.return_value.calibration, CALIBRATION)
            voice.close()
            speaker.return_value.stop.assert_called()
            renderer.return_value.close.assert_called_once_with()


class SpeakerAnchorTests(unittest.TestCase):
    """The playback reference starts when `say` starts sounding, never at process launch.

    The children below only print terminal output and sleep: no audio, no native `say`.
    """

    class Renderer:
        def __init__(self):
            self.references = []

        def begin(self, text, voice):
            reference = echo.PlaybackReference()
            self.references.append(reference)
            return reference

        def finish(self, reference):
            pass

    def speak(self, source, *, renderer=True, on_progress=None):
        from utils import tts
        launched, calls = [], []
        original = tts.subprocess.Popen

        def launch(args, **kwargs):
            calls.append((list(args), kwargs))
            launched.append(time.monotonic_ns())
            return original([sys.executable, '-c', source], **kwargs)

        speaker = tts.Speaker(voice='Daniel', enabled=True, duck_enabled=False)
        fake = self.Renderer() if renderer else None
        speaker._reference_renderer = fake
        with patch.object(tts.Speaker, 'available', return_value=True), \
                patch.object(tts, 'get_deep_male_voice', return_value='Daniel'), \
                patch.object(tts.subprocess, 'Popen', side_effect=launch):
            try:
                self.assertTrue(speaker.speak('One two three.', on_progress=on_progress))
                self.assertTrue(speaker.wait_until_quiet(5))
            finally:
                speaker.stop()
        return fake, launched, calls

    def test_reference_starts_at_the_first_spoken_word_not_at_launch(self):
        source = ("import sys,time; sys.stdout.write('\\rOne two three.'); sys.stdout.flush(); time.sleep(.4); "
                  "sys.stdout.write('\\r\\x1b[1mOne\\x1b[0m two three.'); sys.stdout.flush(); time.sleep(.2)")
        fake, launched, calls = self.speak(source)
        args, kwargs = calls[0]
        self.assertIn('--interactive=bold', args)  # even without a progress callback
        self.assertEqual(args[-2:], ['--', 'One two three.'])
        reference = fake.references[0]
        self.assertIsNotNone(reference.start_ns)
        self.assertGreaterEqual(reference.start_ns - launched[0], 380_000_000)

    def test_a_highlight_split_across_reads_still_starts_the_reference(self):
        source = ("import sys,time; sys.stdout.write('\\rOne two. \\x1b['); sys.stdout.flush(); time.sleep(.3); "
                  "sys.stdout.write('1mOne\\x1b[0m'); sys.stdout.flush(); time.sleep(.1)")
        fake, launched, _ = self.speak(source)
        self.assertGreaterEqual(fake.references[0].start_ns - launched[0], 280_000_000)

    def test_without_a_highlight_the_reference_never_starts(self):
        source = "import sys,time; sys.stdout.write('\\rOne two three.'); sys.stdout.flush(); time.sleep(.2)"
        fake, _, _ = self.speak(source)
        self.assertIsNone(fake.references[0].start_ns)  # the detector falls back to playback level

    def test_plain_speech_without_reference_or_progress_is_unchanged(self):
        from utils import tts
        fake, _, calls = self.speak("import time; time.sleep(.05)", renderer=False)
        args, kwargs = calls[0]
        self.assertNotIn('--interactive=bold', args)
        self.assertIs(kwargs['stdout'], tts.subprocess.DEVNULL)


class CommandLineTests(TempCase):
    def test_a_command_is_required_and_status_never_runs_a_session(self):
        with patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
            rc.main([])
        with patch.object(rc, 'status', return_value={'schema': rc.SCHEMA}), \
                patch.object(rc, 'RoomCalibration', side_effect=AssertionError('recording started')), \
                patch('sys.stdout', io.StringIO()) as out:
            self.assertEqual(rc.main(['status']), 0)
        self.assertEqual(json.loads(out.getvalue()), {'schema': rc.SCHEMA})

    def test_run_command_maps_status_to_exit_code_and_restores_signals(self):
        before = signal.getsignal(signal.SIGINT)
        session = MagicMock()
        session.run.return_value = {**rc.new_report(True, False), 'status': 'failed', 'message': 'm'}
        with patch.object(rc, 'RoomCalibration', return_value=session) as factory, \
                patch('sys.stdout', io.StringIO()) as out:
            code = rc.main(['run', '--save', '--progress'])
        self.assertEqual(code, rc.STATUS_EXIT['failed'])
        factory.assert_called_once()
        self.assertTrue(factory.call_args.kwargs['save'])
        last = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual((last['event'], last['status']), ('result', 'failed'))
        self.assertEqual(signal.getsignal(signal.SIGINT), before)

    def test_recorded_echo_probe_runs_the_room_only_when_asked(self):
        script = str(ROOT / 'tests' / 'check_recorded_echo.py')
        with patch('voice.room_calibration.main', return_value=0) as room_main, \
                patch.object(sys, 'argv', [script, '--room', '--save', '--output', str(self.tmp / 'r.json')]), \
                self.assertRaises(SystemExit) as stop:
            runpy.run_path(script, run_name='__main__')
        self.assertEqual(stop.exception.code, 0)
        room_main.assert_called_once_with(['run', '--save', '--output', str(self.tmp / 'r.json')])
        with patch('voice.room_calibration.main') as room_main, patch('sys.stderr', io.StringIO()), \
                patch.object(sys, 'argv', [script, '--native', '--save']), self.assertRaises(SystemExit):
            runpy.run_path(script, run_name='__main__')
        room_main.assert_not_called()


class FakeProcess:
    def __init__(self, lines, pid=4242, code=0):
        self.stdout = io.BytesIO(b''.join(json.dumps(line).encode() + b'\n' for line in lines))
        self.pid, self.code, self.done = pid, code, threading.Event()

    def poll(self):
        return self.code if self.done.is_set() else None

    def wait(self, timeout=None):
        self.done.set()
        return self.code


class DesktopLauncherTests(TempCase):
    def setUp(self):
        super().setUp()
        (self.tmp / '.venv' / 'bin').mkdir(parents=True)
        (self.tmp / '.venv' / 'bin' / 'python').write_text('')
        self.events = []

    def launcher(self, process, environ=None):
        from app.desktop_calibration import EchoCalibrationLauncher
        popen = MagicMock(return_value=process)
        launcher = EchoCalibrationLauncher(self.tmp, self.events.append, popen=popen,
                                           environ=environ or {'MAXIMUS_SILENT': '1', 'MAXIMUS_TTS': '0',
                                                               'MAXIMUS_DUCK': '0', 'HOME': '/Users/test',
                                                               'PYTHONHOME': '/frozen', 'DYLD_LIBRARY_PATH': '/x'})
        return launcher, popen

    def wait_for_result(self):
        for thread in threading.enumerate():
            if thread.name == 'maximus-echo-calibration':
                thread.join(2)

    def test_child_alone_loses_the_silent_flags(self):
        from app.desktop_calibration import child_environment
        parent = {'MAXIMUS_SILENT': '1', 'MAXIMUS_TTS': '0', 'MAXIMUS_DUCK': '0', 'HOME': '/h',
                  'PYTHONPATH': '/frozen', '_PYI_APPLICATION_HOME_DIR': '/x', 'DYLD_LIBRARY_PATH': '/y'}
        child = child_environment(parent)
        self.assertEqual(child, {'MAXIMUS_DUCK': '0', 'HOME': '/h'})
        self.assertEqual(parent['MAXIMUS_SILENT'], '1')

    def test_start_relays_short_progress_and_allows_one_session(self):
        process = FakeProcess([{'event': 'step', 'step': 'noise', 'message': 'Please stay quiet.'},
                               {'event': 'trial', 'phase': 'echo', 'index': 1, 'usable': True,
                                'coupling_db': 27.5},
                               {'event': 'result', 'status': 'passed', 'condition': None, 'message': 'ok',
                                'saved': True, 'report': {'large': 'x' * 5000}}])
        process.wait = lambda timeout=None: (process.done.wait(2), process.code)[1]
        launcher, popen = self.launcher(process)
        self.assertTrue(launcher.start(incognito=False))
        self.assertFalse(launcher.start(incognito=False))
        process.done.set()
        self.wait_for_result()
        command = popen.call_args.args[0]
        self.assertEqual(command[1:], ['-m', 'voice.room_calibration', 'run', '--progress', '--save'])
        options = popen.call_args.kwargs
        self.assertNotIn('MAXIMUS_SILENT', options['env'])
        self.assertNotIn('PYTHONHOME', options['env'])
        self.assertTrue(options['start_new_session'])
        self.assertEqual(self.events[0]['step'], 'starting')
        self.assertEqual(sum(event.get('step') == 'busy' for event in self.events), 1)
        relayed = [event for event in self.events[1:] if event.get('step') != 'busy']
        self.assertEqual([event['event'] for event in relayed], ['step', 'trial', 'result'])
        self.assertNotIn('report', relayed[-1])
        self.assertNotIn('coupling_db', relayed[1])
        self.assertFalse(launcher.running())

    def test_incognito_start_never_asks_the_child_to_save(self):
        process = FakeProcess([{'event': 'result', 'status': 'cancelled', 'message': 'c', 'saved': False}])
        launcher, popen = self.launcher(process)
        launcher.start(incognito=True)
        self.wait_for_result()
        command = popen.call_args.args[0]
        self.assertIn('--incognito', command)
        self.assertNotIn('--save', command)

    def test_cancel_interrupts_the_child_process_group(self):
        process = FakeProcess([])
        process.wait = lambda timeout=None: (process.done.wait(2), process.code)[1]
        launcher, popen = self.launcher(process)
        launcher.start()
        with patch('os.killpg') as kill, patch('threading.Timer') as timer:
            self.assertTrue(launcher.cancel())
        kill.assert_called_once_with(4242, signal.SIGINT)
        timer.return_value.start.assert_called_once_with()
        process.done.set()
        self.wait_for_result()
        self.assertEqual(self.events[-1]['status'], 'error')
        self.assertIn('Nothing was changed', self.events[-1]['message'])
        self.assertFalse(launcher.cancel())

    def test_missing_interpreter_is_reported_without_a_process(self):
        (self.tmp / '.venv' / 'bin' / 'python').unlink()
        launcher, popen = self.launcher(FakeProcess([]))
        self.assertFalse(launcher.start())
        popen.assert_not_called()
        self.assertEqual(self.events[-1]['condition'], 'interpreter_missing')

    def test_preflight_runs_only_the_status_command(self):
        launcher, popen = self.launcher(FakeProcess([]))
        completed = MagicMock(returncode=0, stdout=json.dumps({'mode': 'status', 'records_audio': False}).encode())
        with patch('app.desktop_calibration.subprocess.run', return_value=completed) as run:
            report = launcher.preflight()
        self.assertEqual(run.call_args.args[0][1:], ['-m', 'voice.room_calibration', 'status'])
        self.assertNotIn('MAXIMUS_SILENT', run.call_args.kwargs['env'])
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['parent_environment']['MAXIMUS_SILENT'], '1')
        popen.assert_not_called()

    def test_window_bridge_accepts_only_an_explicit_boolean_request(self):
        from app import desktop
        links = desktop.DesktopLinks()
        self.assertFalse(links.start_echo_calibration(False))
        self.assertFalse(links.cancel_echo_calibration())
        links._calibration = MagicMock()
        links._calibration.start.return_value = True
        self.assertFalse(links.start_echo_calibration('yes'))
        self.assertTrue(links.start_echo_calibration(True))
        links._calibration.start.assert_called_once_with(incognito=True)
        self.assertNotIn('innerHTML', desktop.CALIBRATION_CHROME)
        self.assertIn('incognito-toggle', desktop.CALIBRATION_CHROME)
        self.assertIn('textContent', desktop.CALIBRATION_CHROME)

    def test_bundle_declares_the_microphone_purpose_and_stays_silent(self):
        script = (ROOT / 'scripts' / 'build_desktop_app.sh').read_text()
        self.assertIn('"NSMicrophoneUsageDescription"', script)
        self.assertIn('--exclude-module pyaudio', script)
        source = (ROOT / 'app' / 'desktop.py').read_text()
        self.assertIn('os.environ.update(MAXIMUS_SILENT="1", MAXIMUS_TTS="0", MAXIMUS_DUCK="0")', source)
        self.assertNotIn('import pyaudio', source)


if __name__ == '__main__':
    unittest.main()
