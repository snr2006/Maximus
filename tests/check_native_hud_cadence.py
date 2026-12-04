"""Measure the production HUD in a temporary, nonactivating WKWebView panel, stage by stage.

What each number is, and where it comes from:
  callback_fps      requestAnimationFrame callbacks the probe's own loop received: the opportunities WebKit delivered
  hud_callback_fps  the same count from the HUD's own telemetry (ui/static/hud.js)
  rendered_fps      HUD draw() submissions. This is JavaScript submission, not physical presentation
  intervals_ms      spacing of consecutive draws, from their requestAnimationFrame timestamps
  cpu_*_ms          performance.now() around draw(): JavaScript submission work only
  display_link_hz   NSScreen CADisplayLink callbacks on this probe's main run loop (native display timing)
WKWebView exposes no presentation timestamp, so physical presentation is reported as unavailable.

The surface is an isolated panel, not the installed application window. Power source, Low Power Mode,
display capability, visibility and occlusion are sampled throughout; a window during which any of them
changed is invalid and the whole sampling is retried. Verdicts come from tests/probe_support.classify_hud
with the tolerances fixed in HUD_CRITERIA before any comparison.

Exit status: 0 verified pass or power/display-limited result, 2 observed performance failure, 3 unavailable.

    .venv/bin/python tests/check_native_hud_cadence.py [--live-pack] [--assets DIR] [--attempts 2] [--output FILE]
"""
from array import array
import argparse
import asyncio
from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voice.vad import StreamingVAD
from tests.probe_support import HUD_CRITERIA, classify_hud, percentile, power_state, window_validity
from tests.voice_pcm import voiced_frame

ASSETS = ('vendor/three-runtime.js', 'vendor/three-r125.min.js', 'telemetry.js', 'hud-scene.js', 'hud.js', 'chat.css')
STAGES = ('listening', 'thinking', 'speaking', 'swarm_active', 'replay_active', 'idle')
WARM_MS, WINDOW_MS = 450, 4000
INSTRUMENTATION = {
    'callback_fps': 'probe requestAnimationFrame loop in the page (delivered opportunities)',
    'hud_callback_fps': 'window.__MAXIMUS_HUD_TELEMETRY__ callbacks counter',
    'rendered_fps': 'HUD draw() submissions (JavaScript submission, not presentation)',
    'intervals_ms': 'requestAnimationFrame timestamps of consecutive HUD draws',
    'cpu_ms': 'performance.now() around draw() (JavaScript only)',
    'display_link_hz': 'NSScreen CADisplayLink callbacks on the probe main run loop',
    'presentation': 'unavailable: WKWebView exposes no presentation timestamp',
    'power': 'NSProcessInfo.isLowPowerModeEnabled plus pmset -g ps / pmset -g (read-only)',
}

MEASURE_JS = """
window.nativeRows=[];window.nativeDone=false;
const stages=%(stages)s, WARM=%(warm)d, WINDOW=%(window)d;
let step=0,phase='wait',start=0,wall=0,count=0,gaps=[],last=0,telemetry=0,before=null;
function emit(now){
  const t=window.__MAXIMUS_HUD_TELEMETRY__, stage=stages[step], after=t.snapshot({draws:true});
  const a=before.stages[stage], b=after.stages[stage], ms=now-start, times=[], cpu=[];
  after.draws.times.forEach((x,i)=>{ if(x>start && x<=now && after.draws.stages[i]===stage){times.push(x);cpu.push(after.draws.cpu_ms[i]);} });
  const intervals=[]; for(let i=1;i<times.length;i++) intervals.push(Math.round((times[i]-times[i-1])*1000)/1000);
  const sorted=v=>v.slice().sort((p,q)=>p-q), p95=v=>v.length?sorted(v)[Math.max(0,Math.ceil(v.length*.95)-1)]:null;
  const draws=b.draws-a.draws;
  nativeRows.push({stage, observed_stage:after.stage, window_ms:ms, wall_start_ms:wall, wall_end_ms:Date.now(),
    callbacks:count, callback_fps:count*1000/ms, probe_callback_p95_ms:p95(gaps), probe_callback_max_ms:gaps.length?Math.max(...gaps):null,
    hud_callbacks:b.callbacks-a.callbacks, hud_callback_fps:(b.callbacks-a.callbacks)*1000/ms,
    draws, rendered_fps:draws*1000/ms, deliberate_skips:b.deliberate_skips-a.deliberate_skips,
    missed_vs_60hz:b.missed_vs_60hz-a.missed_vs_60hz, late_callbacks_25ms:b.late_callbacks_25ms-a.late_callbacks_25ms,
    stalls_50ms:b.stalls_50ms-a.stalls_50ms, fallback_draws:b.fallback_draws-a.fallback_draws,
    cpu_mean_ms:draws?(b.cpu_total_ms-a.cpu_total_ms)/draws:null, cpu_p95_ms:p95(cpu), cpu_max_ms:cpu.length?Math.max(...cpu):null,
    intervals_ms:intervals, ring_draws:times.length, lod:after.lod_tier, mode:after.mode, frame_budget:after.frame_budget,
    reduced_motion:after.reduced_motion});
}
function signals(now){
  const idle=stages[step]==='idle';
  window.dispatchEvent(new CustomEvent('maximus-swarm',{detail:idle?{state:'idle',total:0,completed:0,active:0}
    :{state:'running',total:256,completed:Math.floor(now/25)%%255,active:1}}));
  window.dispatchEvent(new CustomEvent('maximus-voice-energy',{detail:{energy:idle?0:.5}}));
  window.dispatchEvent(new CustomEvent('maximus-replay',{detail:idle?{total:0,drift:0,running:false}:{total:256,drift:(Math.sin(now/500)+1)/2}}));
}
function measure(now){
  const t=window.__MAXIMUS_HUD_TELEMETRY__, core=document.querySelector('#hud-core').parentElement;
  if(!t || core.dataset.coreMode!=='webgl'){requestAnimationFrame(measure);return;}
  if(phase==='wait'){
    window.dispatchEvent(new Event('focus')); signals(now);
    window.dispatchEvent(new CustomEvent('maximus-stage',{detail:{stage:stages[step]}}));
    phase='warm'; start=now;
  } else if(phase==='warm' && now-start>=WARM){
    phase='window'; start=last=now; wall=Date.now(); count=0; gaps=[]; before=t.snapshot();
  } else if(phase==='window'){
    count++; gaps.push(now-last); last=now;
    if(now-start>=WINDOW){
      emit(now); step++; phase='wait';
      if(step===stages.length){window.nativeDone=true;return;}
    }
  }
  if(now-telemetry>=200){telemetry=now; signals(now);}
  requestAnimationFrame(measure);
}
setTimeout(()=>{window.dispatchEvent(new Event('focus'));requestAnimationFrame(measure);},350);
"""


_LINK_TARGET = []


def _link_target_class():
    """One Objective-C class per process; a second definition under the same name is refused."""
    if not _LINK_TARGET:
        import Foundation

        class MaximusHudProbeDisplayLinkTarget(Foundation.NSObject):
            def tick_(self, link):
                self.store.append((time.time() * 1000, link.timestamp() * 1000))

        _LINK_TARGET.append(MaximusHudProbeDisplayLinkTarget)
    return _LINK_TARGET[0]


def asset_hashes(root):
    return {name: hashlib.sha256((Path(root) / name).read_bytes()).hexdigest() for name in ASSETS}


def sample(temp, assets_root, timeout=60):
    import AppKit
    import Foundation
    import WebKit
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    app.finishLaunching()
    info = Foundation.NSProcessInfo.processInfo()
    rect = Foundation.NSMakeRect(25, 25, 170, 170)
    config = WebKit.WKWebViewConfiguration.alloc().init()
    config.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
    view = WebKit.WKWebView.alloc().initWithFrame_configuration_(rect, config)
    panel = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        rect, AppKit.NSWindowStyleMaskNonactivatingPanel | AppKit.NSWindowStyleMaskBorderless,
        AppKit.NSBackingStoreBuffered, False)
    panel.setReleasedWhenClosed_(False)
    panel.setHidesOnDeactivate_(False)
    panel.setLevel_(AppKit.NSFloatingWindowLevel)
    panel.setCanHide_(False)
    panel.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces)
    panel.setContentView_(view)
    assets = Path(assets_root)
    scripts = ''.join(f'<script src="{(assets / name).as_uri()}"></script>' for name in ASSETS[:-1])
    page = Path(temp) / 'native.html'
    page.write_text(f'<meta charset="UTF-8"><link rel="stylesheet" href="{(assets / "chat.css").as_uri()}">'
                    '<div class="core-orb"><span class="core-fallback">M</span>'
                    '<canvas width="160" height="160" id="hud-core"></canvas></div>' + scripts +
                    '<script>' + MEASURE_JS % {'stages': json.dumps(list(STAGES)), 'warm': WARM_MS,
                                               'window': WINDOW_MS} + '</script>')
    panel.orderFrontRegardless()
    # Read access covers only the temporary page and the asset directory under test.
    readable = os.path.commonpath([str(Path(temp).resolve()), str(assets.resolve())])
    view.loadFileURL_allowingReadAccessToURL_(Foundation.NSURL.fileURLWithPath_(str(page.resolve())),
                                              Foundation.NSURL.fileURLWithPath_(readable))
    link_times = []
    target = _link_target_class().alloc().init()
    target.store = link_times
    link = None
    screen = panel.screen() or AppKit.NSScreen.mainScreen()
    if hasattr(screen, 'displayLinkWithTarget_selector_'):
        link = screen.displayLinkWithTarget_selector_(target, b'tick:')
        link.addToRunLoop_forMode_(Foundation.NSRunLoop.currentRunLoop(), Foundation.NSRunLoopCommonModes)
    latest_power, halt = {'value': power_state()}, threading.Event()

    def power_loop():
        while not halt.wait(2):
            latest_power['value'] = power_state()

    def voice():
        detector = StreamingVAD()
        frames = [voiced_frame(i, 1000) for i in range(32)] + [array('h', [0]) * 160] * 18
        index = 0
        while not halt.wait(.01):
            detector.feed(frames[index], generating=True)
            index = (index + 1) % len(frames)

    workers = [threading.Thread(target=power_loop, name='native-hud-power', daemon=True),
               threading.Thread(target=voice, name='native-hud-synthetic-pcm')]
    for worker in workers:
        worker.start()

    def pump(seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            event = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
                AppKit.NSEventMaskAny, Foundation.NSDate.dateWithTimeIntervalSinceNow_(.015),
                Foundation.NSDefaultRunLoopMode, True)
            if event is not None:
                app.sendEvent_(event)
            app.updateWindows()

    samples, state = [], None
    first_screen = panel.screen() or AppKit.NSScreen.mainScreen()
    conditions = {
        'low_power_mode': bool(info.isLowPowerModeEnabled()),
        'power': latest_power['value'],
        'power_source': latest_power['value'].get('source'),
        'display_max_hz': int(first_screen.maximumFramesPerSecond()),
        'display_refresh_interval_ms': round(first_screen.minimumRefreshInterval() * 1000, 3),
        'display_name': str(first_screen.localizedName()),
        'display_id': int(first_screen.deviceDescription()['NSScreenNumber']),
        'surface': 'temporary nonactivating NSPanel with a nonpersistent WKWebView (not the installed app window)',
        'display_link': link is not None,
    }
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            answer = []
            view.evaluateJavaScript_completionHandler_(
                "JSON.stringify({done:window.nativeDone===true,rows:window.nativeRows||[],hidden:document.hidden,"
                "mode:document.querySelector('#hud-core')?.parentElement.dataset.coreMode})",
                lambda value, error: answer.append(value))
            while not answer and time.monotonic() < deadline:
                pump(.005)
            current = panel.screen() or AppKit.NSScreen.mainScreen()
            occluded = not (panel.occlusionState() & AppKit.NSWindowOcclusionStateVisible)
            parsed = json.loads(answer[0]) if answer and answer[0] else {}
            samples.append({'at_ms': time.time() * 1000, 'low_power_mode': bool(info.isLowPowerModeEnabled()),
                            'power_source': latest_power['value'].get('source'),
                            'display_max_hz': int(current.maximumFramesPerSecond()),
                            'display_id': int(current.deviceDescription()['NSScreenNumber']),
                            'visible': bool(panel.isVisible()) and not occluded, 'hidden': parsed.get('hidden')})
            if parsed:
                state = parsed
                if parsed.get('done'):
                    break
            pump(.2)
        else:
            return {'error': f'native frame sampling timed out (state={state}, visible={panel.isVisible()}, '
                             f'screens={len(AppKit.NSScreen.screens())})', 'conditions': conditions}
    finally:
        halt.set()
        for worker in workers:
            worker.join(2)
        if link is not None:
            link.invalidate()
        view.stopLoading()
        panel.orderOut_(None)
        panel.close()
    rows = state['rows']
    for row in rows:
        validity = window_validity(samples, row['wall_start_ms'], row['wall_end_ms'])
        mismatch = row['observed_stage'] != row['stage']
        row['valid'] = validity['valid'] and not mismatch
        row['changed'] = validity['changed'] + (['stage_mismatch'] if mismatch else [])
        row['condition_samples'] = validity['samples']
        ticks = [stamp for wall, stamp in link_times if row['wall_start_ms'] <= wall <= row['wall_end_ms']]
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        row['display_link_hz'] = len(ticks) * 1000 / row['window_ms'] if link is not None else None
        row['display_link_p95_ms'] = percentile(gaps, 95) if gaps else None
        row['interval_p95_ms'] = percentile(row['intervals_ms'], 95)
        row['interval_max_ms'] = max(row['intervals_ms']) if row['intervals_ms'] else None
        row['long_gaps_33ms'] = sum(1 for value in row['intervals_ms'] if value > HUD_CRITERIA['long_gap_ms'])
    conditions['changed_during_run'] = sorted({key for row in rows for key in row['changed']})
    return {'conditions': conditions, 'stages': rows, 'condition_samples': len(samples)}


def run(temp, assets_root, attempts=2, workload=None):
    report = {'schema': 'maximus.native_hud_cadence/2', 'source': 'native_wkwebview',
              'instrumentation': INSTRUMENTATION, 'criteria': HUD_CRITERIA,
              'assets': {'root': str(assets_root), 'sha256': asset_hashes(assets_root)},
              'workload': workload or {'kind': 'synthetic', 'events_hz': 5, 'synthetic_vad_thread': True},
              'attempts': []}
    try:
        import AppKit  # noqa: F401  (the GUI framework is the precondition)
    except ImportError as error:
        report.update(error=f'AppKit unavailable: {error}', conditions={}, stages=[])
        report['verdict'] = classify_hud(report)
        return report
    for _ in range(max(1, attempts)):
        measured = sample(temp, assets_root)
        verdict = classify_hud(measured)
        report['attempts'].append({'verdict': verdict['verdict'], 'reason': verdict['reason'],
                                   'changed': measured.get('conditions', {}).get('changed_during_run')})
        report.update(measured)
        if verdict['reason'] != 'conditions_changed_during_sampling':
            break
    report['verdict'] = classify_hud(report)
    return report


def measure_during_inference(temp, assets_root, attempts):
    from concurrent.futures import ThreadPoolExecutor
    from core.swarm import SwarmOrchestrator
    from models.runtime import inspect_ollama_runtime
    from scripts.benchmark_live_pack import MIN_FREE_PERCENT, local_server
    from tests.probe_support import memory_state
    shared = inspect_ollama_runtime()
    memory = memory_state()
    if not shared['loaded'] and memory['free_percent'] is not None and memory['free_percent'] < MIN_FREE_PERCENT:
        raise RuntimeError(f"Free memory {memory['free_percent']}% is below the {MIN_FREE_PERCENT}% guard for a model load")
    first_ballot, stop, ended = threading.Event(), threading.Event(), {}

    def progress(state):
        if state['completed'] > 0:
            first_ballot.set()

    def infer():
        try:
            return asyncio.run(SwarmOrchestrator().run_pack(
                'Assess the effect of a one-day delivery delay on six synthetic shipments.',
                'supply_chain', run_seed=50, on_update=progress, cancelled=stop.is_set))
        finally:
            ended['wall_ms'] = time.time() * 1000

    with local_server(temp) as server, ThreadPoolExecutor(max_workers=1) as pool:
        started = time.monotonic()
        future = pool.submit(infer)
        try:
            if not first_ballot.wait(90):
                raise RuntimeError('Local industry pack did not return its first ballot')
            workload = {'kind': 'live_pack', 'events_hz': 5, 'synthetic_vad_thread': True,
                        'server': {'owned': server.owned, 'port': server.port, 'version': server.version},
                        'model_loaded_before': [item.get('name') for item in shared['loaded']],
                        'memory_before': memory, 'first_ballot_s': round(time.monotonic() - started, 2)}
            report = run(temp, assets_root, attempts, workload)
            workload['inference_ended_wall_ms'] = ended.get('wall_ms')
            for row in report.get('stages', []):
                row['under_inference'] = not ended or ended['wall_ms'] >= row['wall_end_ms']
            workload['memory_after'] = memory_state()
            return report
        finally:
            stop.set()
            with suppress(asyncio.CancelledError, Exception):
                future.result(8)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--live-pack', action='store_true', help='sample while a local 14B industry pack is running')
    parser.add_argument('--assets', default=str(ROOT / 'ui/static'), help='directory holding the HUD assets to load')
    parser.add_argument('--attempts', type=int, default=2)
    parser.add_argument('--output')
    args = parser.parse_args(argv)
    (ROOT / 'build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / 'build', prefix='native-hud-') as temp:
        if args.live_pack:
            report = measure_during_inference(temp, args.assets, args.attempts)
        else:
            report = run(temp, args.assets, args.attempts)
    text = json.dumps(report)
    if args.output:
        Path(args.output).write_text(text + '\n')
    print(text, flush=True)
    return {'verified_normal_power_pass': 0, 'power_or_display_limited': 0,
            'observed_performance_failure': 2}.get(report['verdict']['verdict'], 3)


if __name__ == '__main__':
    raise SystemExit(main())
