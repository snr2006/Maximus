"""Silent offline replay of paired ICASSP 2022 reference/microphone WAV recordings."""
from array import array
import argparse
import json
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voice.echo import PlaybackReference, ReferenceRenderer
from voice.vad import StreamingVAD


def samples(path, folder):
    target = folder/'16k.wav'
    target.unlink(missing_ok=True)
    subprocess.run(['/usr/bin/afconvert','-f','WAVE','-d','LEI16@16000','-c','1',str(path),str(target)],
                   check=True,timeout=10)
    with wave.open(str(target)) as source:
        if (source.getframerate(),source.getnchannels(),source.getsampwidth()) != (16000,1,2):
            raise ValueError('Expected mono 16 kHz signed PCM')
        if source.getnframes() > 16000 * 90:
            raise ValueError('Recording exceeds the bounded playback window')
        audio = array('h')
        audio.frombytes(source.readframes(source.getnframes()))
        return audio


def compare(folder, work, limit=8):
    for mode in ('farend-singletalk','doubletalk'):
        microphones = sorted((folder/mode).glob('*_mic.wav'))[:limit]
        if not microphones:
            raise ValueError('Missing paired recordings for ' + mode)
        for mic in microphones:
            reference = PlaybackReference()
            playback = samples(mic.with_name(mic.name.replace('_mic.wav','_lpb.wav')), work)
            reference.append(array('f',(x / 32768 for x in playback)), 16000)
            reference.start_ns = 0
            sound = samples(mic,work)
            counts = []
            for ref in (None,reference):
                detector = StreamingVAD()
                count = 0
                for start in range(0,len(sound),160):
                    frame = sound[start:start+160]
                    onset = detector.feed(frame, playback=True, reference=ref, end_ns=(start+len(frame))*62500)
                    count += onset is not None
                counts.append(count)
            yield {'file':mic.name,'energy_only_onsets':counts[0],'reference_onsets':counts[1]}


def native_reference(work):
    """Exercise the same main run loop and background renderer as explicit voice mode."""
    from app.main import _serve_voice_responses
    from utils.tts import get_deep_male_voice

    renderer = ReferenceRenderer()
    speech = queue.Queue()
    speech.put('The local inventory report is ready for review. Several recent shipments are still in transit.')
    speech.put(None)
    result = {}

    def verify(text):
        voice = get_deep_male_voice('Daniel')
        if voice is None:
            raise RuntimeError('A local speech voice is required for the native comparison.')
        reference = renderer.begin(text, voice)
        if reference is None:
            raise RuntimeError('The native playback-reference path is unavailable.')
        path = work / 'native.wav'
        subprocess.run(['/usr/bin/say', '-v', voice, '-o', str(path), '--data-format=LEI16@16000', '--', text],
                       check=True, timeout=8)
        microphone = samples(path, work)
        deadline = time.monotonic() + 5
        while reference.available and len(reference.samples) < len(microphone) // 4 - 30:
            if time.monotonic() >= deadline:
                break
            time.sleep(.01)
        if not reference.available or len(reference.samples) < len(microphone) // 4 - 30:
            raise RuntimeError(f'Incomplete native reference ({len(reference.samples)} samples).')
        reference.start_ns = 0
        detector = StreamingVAD()
        onsets = 0
        for start in range(0, len(microphone), 160):
            frame = microphone[start:start + 160]
            end_ns = (start + len(frame)) * 62500
            onsets += detector.feed(frame, playback=True, reference=reference, end_ns=end_ns) is not None
        if onsets:
            raise AssertionError(f'Matched native playback produced {onsets} interruptions.')
        result.update(voice=voice, backend=detector.backend, reference_samples=len(reference.samples),
                      microphone_samples=len(microphone), false_onsets=onsets)

    try:
        _serve_voice_responses(speech, verify)
    finally:
        renderer.close()
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('recordings', type=Path, nargs='?')
    source.add_argument('--native', action='store_true', help='Compare two silent native syntheses on this Mac')
    parser.add_argument('--limit', type=int, default=8, help='Maximum number of paired recordings per class')
    args = parser.parse_args()
    if args.limit < 1:
        parser.error('--limit must be positive')
    with tempfile.TemporaryDirectory(dir=ROOT/'build') as tmp:
        rows = [native_reference(Path(tmp))] if args.native else compare(args.recordings, Path(tmp), args.limit)
        for row in rows:
            print(json.dumps(row), flush=True)
