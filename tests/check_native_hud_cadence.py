"""Measure painted production HUD frames in a temporary, nonactivating WKWebView."""
from array import array
import asyncio
from contextlib import suppress
import json
from pathlib import Path
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voice.vad import StreamingVAD
from tests.voice_pcm import voiced_frame


def run(temp):
    import AppKit
    import Foundation
    import WebKit
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    app.finishLaunching()
    rect = Foundation.NSMakeRect(25, 25, 170, 170)
    config = WebKit.WKWebViewConfiguration.alloc().init()
    config.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
    view = WebKit.WKWebView.alloc().initWithFrame_configuration_(rect,config)
    panel = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        rect,AppKit.NSWindowStyleMaskNonactivatingPanel|AppKit.NSWindowStyleMaskBorderless,
        AppKit.NSBackingStoreBuffered,False)
    panel.setReleasedWhenClosed_(False)
    panel.setHidesOnDeactivate_(False)
    panel.setLevel_(AppKit.NSFloatingWindowLevel)
    panel.setCanHide_(False)
    panel.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces)
    panel.setContentView_(view)
    assets = ROOT/'ui/static'
    scripts = ''.join(f'<script src="{(assets/name).as_uri()}"></script>' for name in [
        'vendor/three-runtime.js','vendor/three-r125.min.js','telemetry.js','hud-scene.js','hud.js'])
    page = Path(temp)/'native.html'
    page.write_text(f'<meta charset="UTF-8"><link rel="stylesheet" href="{(assets/"chat.css").as_uri()}">'
                    '<div class="core-orb"><span class="core-fallback">M</span>'
                    '<canvas width="160" height="160" id="hud-core"></canvas></div>'+scripts+"""
<script>
window.nativeRows=[];
let step=0,start=0,frames=0,gaps=[],last=0,telemetry=0,warm=false;
const stages=['listening','thinking','speaking','swarm_active','replay_active'];
function measure(now) {
  if(!window.__MAXIMUS_HUD_METRICS__ || document.querySelector('#hud-core').parentElement.dataset.coreMode!=='webgl') {
    requestAnimationFrame(measure);return;
  }
  const metrics=window.__MAXIMUS_HUD_METRICS__;
  if(!start) {
    window.dispatchEvent(new Event('focus'));
    window.dispatchEvent(new CustomEvent('maximus-stage',{detail:{stage:stages[step]}}));
    start=last=now;frames=metrics.rendered_frames;gaps=[];warm=false;
  } else if (!warm && now-start>=450) {
    warm=true;start=last=now;frames=metrics.rendered_frames;gaps=[];
  } else if (warm) {
    gaps.push(now-last);last=now;
    if(now-start>=4000) {
      gaps.sort((a,b)=>a-b);
      nativeRows.push({stage:metrics.active_stage,fps:(metrics.rendered_frames-frames)*1000/(now-start),
        callback_fps:gaps.length*1000/(now-start),
        display_p95_ms:gaps[Math.ceil(gaps.length*.95)-1],lod:metrics.lod_tier});
      step++; start=0;
      if(step===stages.length) return;
    }
  }
  if(now-telemetry>=200) {
    telemetry=now;
    window.dispatchEvent(new CustomEvent('maximus-swarm',{detail:{state:'running',total:256,completed:Math.floor(now/25)%255,active:1}}));
    window.dispatchEvent(new CustomEvent('maximus-voice-energy',{detail:{energy:.5}}));
    window.dispatchEvent(new CustomEvent('maximus-replay',{detail:{total:256,drift:(Math.sin(now/500)+1)/2}}));
  }
  requestAnimationFrame(measure);
}
setTimeout(()=>{window.dispatchEvent(new Event('focus'));requestAnimationFrame(measure);},350);
</script>""")
    panel.orderFrontRegardless()
    url = Foundation.NSURL.fileURLWithPath_(str(page.resolve()))
    view.loadFileURL_allowingReadAccessToURL_(url,Foundation.NSURL.fileURLWithPath_(str(ROOT)))
    def pump():
        event = app.nextEventMatchingMask_untilDate_inMode_dequeue_(AppKit.NSEventMaskAny,
            Foundation.NSDate.dateWithTimeIntervalSinceNow_(.015), Foundation.NSDefaultRunLoopMode, True)
        if event is not None:
            app.sendEvent_(event)
        app.updateWindows()
    stop = threading.Event()
    def voice():
        detector = StreamingVAD()
        frames = [voiced_frame(i, 1000) for i in range(32)] + [array('h', [0])*160] * 18
        index = 0
        while not stop.wait(.01):
            detector.feed(frames[index],generating=True)
            index = (index + 1) % len(frames)
    worker = threading.Thread(target=voice, name='native-hud-synthetic-pcm')
    worker.start()
    rows, state = [], None
    try:
        deadline = time.monotonic()+44
        while time.monotonic()<deadline:
            answer = []
            view.evaluateJavaScript_completionHandler_(
                "JSON.stringify({rows:window.nativeRows||[],hud:window.__MAXIMUS_HUD_METRICS__,mode:document.querySelector('#hud-core')?.parentElement.dataset.coreMode,hidden:document.hidden})",
                lambda value,error: answer.append(value))
            while not answer and time.monotonic()<deadline:
                pump()
            if answer and answer[0]:
                state = json.loads(answer[0]); rows=state['rows']
                if len(rows)==5:
                    if any(row['fps']<=0 for row in rows):
                        raise RuntimeError(f'Active WebGL loop stopped: {state}')
                    return {'low_power_mode':bool(Foundation.NSProcessInfo.processInfo().isLowPowerModeEnabled()),
                            'display_max_hz':panel.screen().maximumFramesPerSecond(), 'stages':rows}
            until=time.monotonic()+.2
            while time.monotonic()<until:
                pump()
        raise RuntimeError(f'Native frame sampling timed out: {state}, panel_visible={panel.isVisible()}, '
                           f'occlusion={panel.occlusionState()}, screens={len(AppKit.NSScreen.screens())}')
    finally:
        stop.set(); worker.join(1)
        view.stopLoading(); panel.orderOut_(None); panel.close()


def measure_during_inference(temp):
    from concurrent.futures import ThreadPoolExecutor
    from core.swarm import SwarmOrchestrator
    from scripts.benchmark_live_pack import local_server
    first_ballot, stop = threading.Event(), threading.Event()
    def progress(state):
        if state['completed'] > 0:
            first_ballot.set()
    def infer():
        return asyncio.run(SwarmOrchestrator().run_pack(
            'Assess the effect of a one-day delivery delay on six synthetic shipments.',
            'supply_chain', run_seed=50, on_update=progress, cancelled=stop.is_set))
    with local_server(temp), ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(infer)
        try:
            if not first_ballot.wait(60):
                raise RuntimeError('Local industry pack did not return its first ballot')
            result = run(temp)
            if future.done():
                raise RuntimeError('Model workload ended before the HUD measurement')
            return result
        finally:
            stop.set()
            with suppress(asyncio.CancelledError):
                future.result(8)


if __name__=='__main__':
    with tempfile.TemporaryDirectory(dir=ROOT/'build',prefix='native-hud-') as temp:
        measurement = measure_during_inference(temp) if '--live-pack' in sys.argv[1:] else run(temp)
        print(json.dumps(measurement),flush=True)
