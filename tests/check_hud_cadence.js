/* Phase 31: the shipped HUD loop and its bounded telemetry under simulated 30/60/120 Hz displays.
   A fake clock drives requestAnimationFrame; nothing here can stand in for native acceptance. */
'use strict';
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const root = require('node:path').resolve(__dirname, '..');
const sources = ['telemetry.js', 'hud.js'].map(file => fs.readFileSync(root + '/ui/static/' + file, 'utf8'));

function load({webgl = true, reduced = false} = {}) {
  const env = {clock: 0, tick: 0, work: .4, seq: 0, callbacks: new Map(), listeners: {}, doc: {}, hidden: false,
    timers: 0, lod: []};
  const scene = {canvas: {addEventListener() {}}, dispose() {}, resize() {}, setLOD(t) { env.lod.push(t); },
    render() { env.clock += env.work; }};
  const drawing = new Proxy({}, {get: () => () => {}, set: () => true});
  const orb = {dataset: {}, clientWidth: 160, clientHeight: 160};
  const canvas = {parentElement: orb, previousElementSibling: {}, getContext: () => drawing, addEventListener() {}};
  const window = {addEventListener: (k, f) => { env.listeners[k] = f; },
    matchMedia: () => ({matches: reduced, addEventListener() {}}),
    createMaximusCore: () => (webgl ? scene : null)};
  const document = {get hidden() { return env.hidden; }, documentElement: {}, hasFocus: () => true,
    addEventListener: (k, f) => { env.doc[k] = f; }, getElementById: key => (key === 'hud-core' ? canvas : null)};
  const context = {window, document, performance: {now: () => env.clock},
    requestAnimationFrame: f => { env.callbacks.set(++env.seq, f); return env.seq; },
    cancelAnimationFrame: id => env.callbacks.delete(id), setTimeout: f => { env.timers++; f(); },
    getComputedStyle: () => ({getPropertyValue: () => '#fff'}), MutationObserver: class { observe() {} disconnect() {} }};
  for (const source of sources) vm.runInNewContext(source, context);
  env.orb = orb;
  env.metrics = window.__MAXIMUS_HUD_METRICS__;
  env.telemetry = window.__MAXIMUS_HUD_TELEMETRY__;
  env.timersAtLoad = env.timers;
  env.stage = stage => env.listeners['maximus-stage']({detail: {stage}});
  env.frames = (hz, count) => {
    for (let i = 0; i < count; i++) {
      env.tick += 1000 / hz; env.clock = env.tick;
      const pending = [...env.callbacks.values()]; env.callbacks.clear();
      for (const f of pending) f(env.tick);
    }
  };
  env.gap = ms => { env.tick += ms; env.clock = env.tick; const pending = [...env.callbacks.values()];
    env.callbacks.clear(); for (const f of pending) f(env.tick); };
  env.snap = options => JSON.parse(JSON.stringify(env.telemetry.snapshot(options)));
  return env;
}
const ACTIVE = ['listening', 'thinking', 'speaking', 'swarm_active', 'replay_active'];
const bin = (edges, value) => { let i = 0; while (i < edges.length && value >= edges[i]) i++; return i; };

// 60 Hz: every delivered opportunity is drawn in every active stage, with no missed or late callbacks.
{
  const hud = load();
  for (const name of ACTIVE) { hud.stage(name); hud.frames(60, 120); }
  const snap = hud.snap();
  const sixty = bin(snap.edges.interval_ms, 1000 / 60);
  for (const name of ACTIVE) {
    const s = snap.stages[name];
    assert.ok(s.callbacks >= 119 && s.callbacks <= 120, `${name} callbacks ${s.callbacks}`);
    assert.equal(s.draws, s.callbacks, name);
    assert.equal(s.deliberate_skips + s.missed_vs_60hz + s.late_callbacks_25ms + s.stalls_50ms, 0, name);
    assert.equal(s.draw_interval_hist[sixty], s.draw_interval_hist.reduce((a, b) => a + b, 0), name);
  }
  assert.equal(hud.metrics.fps, 60); assert.equal(hud.metrics.callback_fps, 60);
  assert.equal(hud.orb.dataset.frameBudget, '60');
  assert.equal(snap.sources.presentation.startsWith('unavailable'), true);
  // Deliberate idle cadence stays at 30 FPS on a 60 Hz display.
  hud.stage('idle'); hud.frames(60, 120);
  const idle = hud.snap().stages.idle;
  assert.equal(hud.orb.dataset.frameBudget, '30');
  assert.ok(Math.abs(idle.draws - 60) <= 1 && Math.abs(idle.deliberate_skips - 60) <= 1, JSON.stringify(idle));
}
// 120 Hz: the 60 FPS budget is respected; half the opportunities are deliberately skipped, none missed.
{
  const hud = load();
  hud.stage('thinking'); hud.frames(120, 240);
  const s = hud.snap().stages.thinking;
  assert.equal(s.callbacks, 240); assert.equal(s.missed_vs_60hz, 0); assert.equal(s.late_callbacks_25ms, 0);
  assert.ok(s.draws >= 118 && s.draws <= 126, `120 Hz draws ${s.draws}`);
  assert.equal(s.draws + s.deliberate_skips, s.callbacks);
}
// 30 Hz delivered (Low Power Mode): every callback is drawn, nothing is invented with timers.
{
  const hud = load();
  hud.stage('speaking'); hud.frames(30, 120);
  const s = hud.snap().stages.speaking;
  assert.equal(s.draws, s.callbacks); assert.equal(s.missed_vs_60hz, s.callbacks - 1);  // the first callback has no predecessor
  assert.equal(s.stalls_50ms, 0); assert.equal(hud.timers, hud.timersAtLoad);
  assert.ok(hud.metrics.callback_fps >= 29.9 && hud.metrics.callback_fps <= 30.1);
}
// Slow renderer: CPU submission time is recorded and the LOD responds.
{
  const hud = load();
  hud.stage('swarm_active'); hud.work = 18; hud.frames(60, 40);
  const s = hud.snap().stages.swarm_active;
  assert.ok(s.cpu_max_ms >= 18); assert.ok(s.cpu_hist[bin(hud.snap().edges.cpu_ms, 18)] >= 30);
  assert.equal(hud.metrics.lod_tier, 2);
}
// Dropped opportunities: one 100 ms gap is one stall, one late callback and five missed 60 Hz frames.
{
  const hud = load();
  hud.stage('replay_active'); hud.frames(60, 30); hud.gap(100); hud.frames(60, 30);
  const s = hud.snap().stages.replay_active;
  assert.equal(s.stalls_50ms, 1); assert.equal(s.late_callbacks_25ms, 1); assert.equal(s.missed_vs_60hz, 5);
}
// Visibility: a hidden page schedules nothing, and the hidden time is never counted as a gap.
{
  const hud = load();
  hud.stage('listening'); hud.frames(60, 30);
  hud.hidden = true; hud.doc.visibilitychange();
  assert.equal(hud.callbacks.size, 0);
  hud.tick += 2000; hud.clock = hud.tick;
  hud.hidden = false; hud.doc.visibilitychange(); hud.frames(60, 30);
  const snap = hud.snap();
  assert.equal(snap.stages.listening.stalls_50ms, 0); assert.ok(snap.hidden_syncs >= 1);
}
// Reduced motion: no animation frames and no draws are submitted.
{
  const hud = load({reduced: true});
  hud.stage('thinking'); hud.frames(60, 30);
  const snap = hud.snap();
  assert.equal(snap.reduced_motion, true); assert.equal(snap.stages.thinking.draws, 0);
  assert.equal(snap.stages.thinking.callbacks, 0);
}
// Fallback rendering: without WebGL the canvas fallback draws on changes only.
{
  const hud = load({webgl: false});
  hud.stage('speaking'); hud.frames(60, 5);
  const snap = hud.snap();
  assert.equal(snap.mode, 'fallback'); assert.ok(snap.stages.speaking.fallback_draws >= 1);
  assert.equal(snap.stages.speaking.draws, 0);
}
// Stage transitions are attributed draw by draw, and storage stays bounded.
{
  const hud = load();
  hud.stage('listening'); hud.frames(60, 30); hud.stage('speaking'); hud.frames(60, 30);
  const ring = hud.snap({draws: true}).draws;
  assert.deepEqual(ring.stages.slice(-30), Array(30).fill('speaking'));
  assert.ok(ring.stages.slice(0, -30).every(name => name === 'listening'));
  hud.frames(60, 10000);
  const big = hud.snap({draws: true});
  assert.equal(big.ring_capacity, 512); assert.equal(big.draws.times.length, 512);
  assert.ok(big.draws.times.every((t, i, all) => i === 0 || t > all[i - 1]));
  assert.equal(big.stages.speaking.draw_interval_hist.length, big.edges.interval_ms.length + 1);
  assert.equal(big.stages.speaking.cpu_hist.length, big.edges.cpu_ms.length + 1);
  hud.telemetry.reset();
  assert.equal(hud.snap({draws: true}).draws.times.length, 0);
}
console.log('HUD cadence telemetry: all scenarios passed (simulated 30/60/120 Hz; scheduling only, not native acceptance).');
