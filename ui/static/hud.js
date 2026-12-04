/* Decorative WebGL core with the existing Canvas fallback and pointer controls.
   No chat, IPC, storage, or network access. One bounded render loop per page. */
(() => {
  'use strict';
  const canvas = document.getElementById('hud-core');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const container = canvas.parentElement;
  if (!ctx) return; // The CSS monogram remains available without canvas.
  canvas.previousElementSibling.hidden = true;
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const points = Array.from({length: 256}, (_, i) => {
    const y = 1 - 2 * i / 255, r = Math.sqrt(1 - y * y), a = i * 2.399963;
    return [r * Math.cos(a), y, r * Math.sin(a)];
  });
  let angle = 0, tilt = .25, frame = 0, last = 0, drag = null, visible = true;
  let cyan, emerald, scene = null, attempted = false, elapsed = 0, drift = 0;
  let focused = document.hasFocus(), pageActive = true;
  let swarm = {total: 0, completed: 0, active: 0}, replaySwarm = swarm;
  let smoothedDrift = 0, tier = 0, high = 0, low = 0, stage = 'idle', replayActive = false;
  let nextDue = 0, sampleStart = 0, sampleFrames = 0, energy = 0, lastRAF = 0, displayInterval = 16.67;
  const budget = [256,160,96];
  const metrics = window.__MAXIMUS_HUD_METRICS__ = {fps:0, callback_fps:0, frame_time_ms:0, frame_interval_ms:0,
    lod_tier:0, active_particles:256, active_stage:'idle', rendered_frames:0};
  // Bounded frame telemetry. The frame path only stores into these preallocated typed arrays;
  // snapshot() allocates, and only probes and tests call it. WKWebView exposes no presentation
  // timestamp, so callbacks, draws and CPU time are reported as what they are and nothing more.
  const STAGE_NAMES = ['idle','listening','thinking','speaking','swarm_active','replay_active'];
  const STAGE_INDEX = {idle:0, listening:1, thinking:2, speaking:3, swarm_active:4, replay_active:5};
  const INTERVAL_EDGES = [8.5,12.5,15.5,18,20,25,33.4,41.7,50,67,100,200], CPU_EDGES = [1,2,4,8,12,15.5,20];
  const NI = INTERVAL_EDGES.length+1, NC = CPU_EDGES.length+1, RING = 512, PERIOD_60 = 1000/60;
  const SOURCES = Object.freeze({
    callbacks:'requestAnimationFrame invocations and their timestamps (opportunities WebKit delivered)',
    draws:'draw() submissions by this render loop', cpu_ms:'performance.now() around draw(): JavaScript ' +
    'submission work, not GPU or presentation time', presentation:'unavailable: WKWebView exposes no presentation timestamp'});
  const tel = {callbacks:new Uint32Array(6), draws:new Uint32Array(6), skips:new Uint32Array(6),
    missed:new Uint32Array(6), late:new Uint32Array(6), stalls:new Uint32Array(6), fallback:new Uint32Array(6),
    cpuSum:new Float64Array(6), cpuMax:new Float64Array(6), callbackHist:new Uint32Array(6*NI),
    drawHist:new Uint32Array(6*NI), cpuHist:new Uint32Array(6*NC), ring:new Float64Array(RING),
    ringStage:new Uint8Array(RING), ringCpu:new Float32Array(RING), head:0, size:0, syncs:0, hiddenSyncs:0};
  let stageIndex = 0, sampleCallbacks = 0;
  function bin(edges, value) { let i = 0; while (i < edges.length && value >= edges[i]) i++; return i; }
  const stages = {graph_rag:'thinking', swarm:'swarm_active', replay:'replay_active', synthesis:'thinking',
    thinking:'thinking', listening:'listening', speaking:'speaking', idle:'idle',
    swarm_active:'swarm_active', replay_active:'replay_active'};
  // A coalescing ring holds at most one outstanding item for each signal.
  const slots = new Array(4), ring = new Uint8Array(4), queued = new Uint8Array(4);
  let head = 0, pending = 0;
  function enqueue(kind, value) {
    slots[kind] = value;
    if (!queued[kind]) { ring[(head+pending)%4] = kind; queued[kind] = 1; pending++; }
    if (!frame && active()) frame = requestAnimationFrame(animate);
  }
  function consume() {
    let changed = false;
    while (pending) {
      const kind = ring[head]; head = (head+1)%4; pending--; queued[kind] = 0;
      const value = slots[kind]; slots[kind] = undefined;
      if (kind === 0) {
        const next = window.MaximusTelemetry.swarm(value) || {total:0,completed:0,active:0};
        if (JSON.stringify(next) === JSON.stringify(swarm)) continue;
        swarm = next; changed = true;
        container.dataset.completedAgents = String(swarm.completed);
        container.dataset.agentCount = '256';
        const label = document.getElementById('particle-caption');
        if (label) label.textContent = swarm.total ? `${swarm.completed}/${swarm.total} analyzed · ${swarm.aligned||0} aligned` : '256 agent positions · Ready';
      } else if (kind === 1) {
        const total = Number.isInteger(value?.total) ? Math.max(0,Math.min(256,value.total)) : 0;
        const nextDrift = Number.isFinite(value?.drift) ? Math.max(0,Math.min(1,value.drift)) : 0;
        if (total===replaySwarm.total && nextDrift===drift && replayActive===(value?.running===true)) continue;
        changed = true; replaySwarm = {total,completed:total,active:0};
        replayActive = value?.running === true;
        drift = nextDrift;
        container.dataset.replayDrift = String(drift);
      } else if (kind === 2) {
        const next = Object.hasOwn(stages,value) ? stages[value] : 'idle';
        changed ||= stage!==next; stage = next;
      } else {
        const next = Number.isFinite(value) ? Math.max(0,Math.min(1,value)) : 0;
        changed ||= energy!==next; energy = next;
      }
    }
    metrics.active_stage = stage !== 'idle' ? stage : swarm.total && swarm.completed<swarm.total
      && swarm.state==='running' ? 'swarm_active' : replayActive ? 'replay_active' : 'idle';
    stageIndex = STAGE_INDEX[metrics.active_stage] ?? 0;
    return changed;
  }
  function adjust(work) {
    metrics.frame_time_ms += (work>15.5?.45:.15)*(work-metrics.frame_time_ms);
    high = metrics.frame_time_ms > 15.5 ? high+1 : 0;
    low = metrics.frame_time_ms < 13 ? low+1 : 0;
    const next = high>=4 ? Math.min(2,tier+1) : low>=36 ? Math.max(0,tier-1) : tier;
    if (next !== tier) {
      tier = next; high = low = 0; metrics.lod_tier = tier; metrics.active_particles = budget[tier];
      scene?.setLOD?.(tier);
    }
  }
  const active = () => pageActive && focused && visible && !document.hidden;
  function fallback() {
    if (scene) scene.dispose();
    scene = null;
    container.dataset.coreMode = 'fallback';
  }
  function resizeScene() {
    if (scene) scene.resize(container.clientWidth || 80, container.clientHeight || 80);
  }
  function initialize() {
    if (attempted || !active()) return;
    attempted = true;
    try {
      scene = window.createMaximusCore?.(container) || null;
      if (!scene) { fallback(); return; }
      scene.canvas.addEventListener('webglcontextlost', event => {
        // Stay in the local fallback after a GPU loss; no retry/context churn.
        event.preventDefault(); fallback(); sync();
      });
      resizeScene();
      ctx.clearRect(0, 0, 160, 160);
      container.dataset.coreMode = 'webgl';
    } catch (_) { fallback(); }
  }
  function palette() {
    const style = getComputedStyle(canvas);
    cyan = style.getPropertyValue('--accent').trim();
    emerald = style.getPropertyValue('--emerald').trim();
  }
  function project([x, y, z], radius) {
    const rx = x * Math.cos(angle) + z * Math.sin(angle);
    const rz = z * Math.cos(angle) - x * Math.sin(angle);
    const ry = y * Math.cos(tilt) - rz * Math.sin(tilt);
    const depth = y * Math.sin(tilt) + rz * Math.cos(tilt);
    const scale = 3 / (3 - depth * .3);
    return [80 + rx * radius * scale, 80 + ry * radius * scale, depth];
  }
  function draw(delta = 1 / 30) {
    smoothedDrift += (drift - smoothedDrift) * (motion.matches ? 1 : 1 - Math.exp(-7 * delta));
    if (scene) {
      try {
        scene.render(elapsed, delta, tilt + energy*.06, angle, smoothedDrift, swarm.total ? swarm : replaySwarm);
        return;
      } catch (_) { fallback(); }
    }
    ctx.clearRect(0, 0, 160, 160);
    for (let ring = 0; ring < 2; ring++) {
      ctx.beginPath(); ctx.strokeStyle = drift > .5 ? '#ff9966' : ring ? emerald : cyan; ctx.globalAlpha = .55;
      for (let i = 0; i <= 100; i++) {
        const a = i * Math.PI / 50;
        const p = project([Math.cos(a), Math.sin(a) * (ring ? -.35 : .4), Math.sin(a) * .9], ring ? 65 : 57);
        if (i) ctx.lineTo(p[0], p[1]); else ctx.moveTo(p[0], p[1]);
      }
      ctx.stroke();
    }
    points.map(p => project(p, 40)).sort((a, b) => a[2] - b[2]).forEach(([x, y, z], i) => {
      ctx.globalAlpha = .3 + (z + 1) * .32;
      ctx.fillStyle = i % 3 ? cyan : emerald;
      ctx.beginPath(); ctx.arc(x, y, .65 + (z + 1) * .32, 0, 2 * Math.PI); ctx.fill();
    });
    ctx.globalAlpha = .9; ctx.strokeStyle = emerald;
    ctx.beginPath(); ctx.moveTo(80, 61); ctx.lineTo(95, 82); ctx.lineTo(80, 98); ctx.lineTo(65, 82); ctx.closePath(); ctx.stroke();
    ctx.globalAlpha = 1;
  }
  function animate(time) {
    frame = 0;
    if (!active()) return;
    const changed = consume();
    // Reduced motion keeps the still image drawn by sync(); counters and
    // accessible telemetry continue to update without submitting GPU frames.
    if (motion.matches) return;
    if (!scene) { if (changed) { draw(1); tel.fallback[stageIndex]++; } return; }
    const fps = metrics.active_stage === 'idle' ? 30 : 60;
    if (container.dataset.frameBudget !== String(fps)) container.dataset.frameBudget = String(fps);
    const interval = 1000/fps, s = stageIndex;
    tel.callbacks[s]++;
    if (sampleStart) sampleCallbacks++;
    if (lastRAF) {
      const opening = time-lastRAF;
      displayInterval += .18*(Math.min(50,opening)-displayInterval);
      tel.callbackHist[s*NI+bin(INTERVAL_EDGES,opening)]++;
      if (opening > 25) tel.late[s]++;
      if (opening > 50) tel.stalls[s]++;
      const lost = Math.round(opening/PERIOD_60)-1;
      if (lost > 0) tel.missed[s] += lost;
    }
    lastRAF = time;
    // At native 60 Hz every display callback is a frame opportunity. An
    // additional timer threshold would discard legitimate early refreshes.
    if ((fps === 60 && displayInterval >= 13) || !nextDue || time >= nextDue-1) {
      const hadLast = last !== 0, gap = hadLast ? time-last : interval, delta = Math.min(gap/1000,.064);
      nextDue = nextDue ? nextDue+interval : time+interval;
      if (nextDue <= time) nextDue = time+interval;
      const start = performance.now();
      elapsed += delta;
      if (!drag) angle += delta*.48;
      last = time; draw(delta); metrics.rendered_frames++;
      const cpu = performance.now()-start;
      metrics.frame_interval_ms += .15*(gap-metrics.frame_interval_ms);
      tel.draws[s]++; tel.cpuSum[s] += cpu; if (cpu > tel.cpuMax[s]) tel.cpuMax[s] = cpu;
      tel.cpuHist[s*NC+bin(CPU_EDGES,cpu)]++;
      if (hadLast) tel.drawHist[s*NI+bin(INTERVAL_EDGES,gap)]++;
      tel.ring[tel.head] = time; tel.ringStage[tel.head] = s; tel.ringCpu[tel.head] = cpu;
      tel.head = (tel.head+1)%RING; if (tel.size < RING) tel.size++;
      // CPU submission time and excess presentation delay estimate display work;
      // waiting normally for the next refresh is outside the rendering budget.
      adjust(Math.max(cpu, gap>interval+4 ? gap : 0));
      if (!sampleStart) { sampleStart = time; sampleFrames = sampleCallbacks = 0; }
      else { sampleFrames++; }
      if (time-sampleStart >= 500) {
        metrics.fps = Math.round(10000*sampleFrames/(time-sampleStart))/10;
        metrics.callback_fps = Math.round(10000*sampleCallbacks/(time-sampleStart))/10;
        sampleStart = time; sampleFrames = sampleCallbacks = 0;
      }
    } else tel.skips[s]++;
    if (scene) frame = requestAnimationFrame(animate);
  }
  function sync() {
    cancelAnimationFrame(frame); frame = 0; last = nextDue = sampleStart = lastRAF = sampleCallbacks = 0;
    metrics.fps = metrics.callback_fps = 0; tel.syncs++; if (document.hidden) tel.hiddenSyncs++;
    if (active()) {
      initialize(); resizeScene(); draw();
      if (!motion.matches && scene) frame = requestAnimationFrame(animate);
    }
  }
  canvas.addEventListener('pointerdown', event => {
    drag = {x: event.clientX, y: event.clientY}; canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener('pointermove', event => {
    if (!drag) return;
    angle += (event.clientX - drag.x) * .025; tilt += (event.clientY - drag.y) * .025;
    drag = {x: event.clientX, y: event.clientY};
    if (!scene || motion.matches) draw();
  });
  for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) canvas.addEventListener(event, () => { drag = null; });
  motion.addEventListener('change', sync);
  window.addEventListener('maximus-swarm', e => enqueue(0,e.detail));
  window.addEventListener('maximus-replay', e => enqueue(1,e.detail));
  window.addEventListener('maximus-stage', e => enqueue(2,e.detail?.stage));
  window.addEventListener('maximus-voice-energy', e => enqueue(3,e.detail?.energy));
  document.addEventListener('visibilitychange', sync);
  window.addEventListener('blur', () => { focused = false; drag = null; sync(); });
  window.addEventListener('focus', () => { focused = true; sync(); });
  window.addEventListener('pagehide', event => {
    pageActive = false; slots.fill(undefined); queued.fill(0); pending = head = 0; stage = 'idle'; energy = 0; sync();
    if (!event.persisted) {
      fallback(); resizeObserver?.disconnect(); themeObserver.disconnect(); intersectionObserver?.disconnect();
    }
  });
  window.addEventListener('pageshow', () => { pageActive = true; focused = document.hasFocus(); sync(); });
  window.addEventListener('resize', sync);
  const resizeObserver = 'ResizeObserver' in window ? new ResizeObserver(sync) : null;
  resizeObserver?.observe(container);
  const themeObserver = new MutationObserver(() => { palette(); if (active()) draw(); });
  themeObserver.observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});
  const intersectionObserver = 'IntersectionObserver' in window ? new IntersectionObserver(entries => { visible = entries[0].isIntersecting; sync(); }) : null;
  intersectionObserver?.observe(canvas);
  function snapshot(options) {
    const stages = {};
    for (let i = 0; i < 6; i++) stages[STAGE_NAMES[i]] = {callbacks:tel.callbacks[i], draws:tel.draws[i],
      deliberate_skips:tel.skips[i], missed_vs_60hz:tel.missed[i], late_callbacks_25ms:tel.late[i],
      stalls_50ms:tel.stalls[i], fallback_draws:tel.fallback[i], cpu_total_ms:tel.cpuSum[i], cpu_max_ms:tel.cpuMax[i],
      callback_interval_hist:Array.from(tel.callbackHist.subarray(i*NI,(i+1)*NI)),
      draw_interval_hist:Array.from(tel.drawHist.subarray(i*NI,(i+1)*NI)),
      cpu_hist:Array.from(tel.cpuHist.subarray(i*NC,(i+1)*NC))};
    const out = {schema:'maximus.hud_telemetry/1', at:performance.now(), stage:metrics.active_stage,
      mode:container.dataset.coreMode || 'canvas', reduced_motion:motion.matches, active:active(),
      frame_budget:Number(container.dataset.frameBudget) || 0, lod_tier:metrics.lod_tier, syncs:tel.syncs,
      hidden_syncs:tel.hiddenSyncs, ring_capacity:RING, sources:SOURCES,
      edges:{interval_ms:INTERVAL_EDGES.slice(), cpu_ms:CPU_EDGES.slice()}, stages};
    if (options && options.draws) {
      const times = [], names = [], cpu = [];
      for (let k = tel.size; k > 0; k--) {
        const j = (tel.head-k+RING)%RING;
        times.push(tel.ring[j]); names.push(STAGE_NAMES[tel.ringStage[j]]); cpu.push(tel.ringCpu[j]);
      }
      out.draws = {times, stages:names, cpu_ms:cpu};
    }
    return out;
  }
  function resetTelemetry() {
    for (const value of Object.values(tel)) if (ArrayBuffer.isView(value)) value.fill(0);
    tel.head = tel.size = tel.syncs = tel.hiddenSyncs = 0;
  }
  window.__MAXIMUS_HUD_TELEMETRY__ = Object.freeze({snapshot, reset:resetTelemetry});
  palette(); draw();
  // Give the chat handlers and initial session request first access to the UI thread.
  setTimeout(sync, 0);
})();
