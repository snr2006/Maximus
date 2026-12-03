/* Local replay metrics only; no chat data, storage, or extra animation loop. */
(() => {
  'use strict';
  const badge = document.getElementById('replay-status') || document.createElement('div');
  badge.id = 'replay-status'; badge.setAttribute('role', 'status');
  if (!badge.isConnected) document.querySelector('.replay-panel')?.appendChild(badge);
  const empty = document.getElementById('replay-empty'), timeline = document.getElementById('replay-timeline');
  let controller = null, timer = null, active = true;
  let previous = '';
  const chart = document.getElementById('divergence-chart'), panel = document.querySelector('.replay-panel');
  const line = document.getElementById('divergence-line'), glow = document.getElementById('divergence-glow');
  const samples = []; let series = '', lastPoint = '', lastSequence = -1;
  function trace(state) {
    const id = state ? `${state.run_id}:${state.timeline}` : '';
    if (series !== id || !state) { samples.length = 0; lastPoint = ''; series = id; lastSequence = -1; }
    const point = state ? `${state.decision_timestamp}:${state.divergence_delta}` : '';
    if (state && state.sequence > lastSequence && state.state !== 'predicted' && state.divergence_delta !== null && point !== lastPoint) {
      samples.push(state.drift); if (samples.length > 48) samples.shift(); lastPoint = point;
    }
    if (state) lastSequence = Math.max(lastSequence, state.sequence);
    if (!chart) return;
    chart.hidden = !samples.length;
    const color = state?.drift > .5 ? 'critical' : state?.drift > .15 ? 'divergent' : 'aligned';
    if (panel) panel.dataset.state = state ? color : 'idle';
    const tier = window.__MAXIMUS_HUD_METRICS__?.lod_tier || 0;
    const count = Math.min(samples.length,[48,30,16][tier]);
    const points = Array.from({length:count}, (_,i) => {
      const t = i/Math.max(1,count-1);
      return [t*480,44-samples[Math.round(t*(samples.length-1))]*36];
    });
    glow?.setAttribute('visibility',tier===2?'hidden':'visible');
    let d = points.length ? `M${points[0][0]} ${points[0][1]}` : '';
    if (points.length === 1) d += ` H480`;
    for (let i = 1; i < points.length; i++) {
      const mid = (points[i - 1][0] + points[i][0]) / 2;
      d += ` C${mid} ${points[i - 1][1]} ${mid} ${points[i][1]} ${points[i][0]} ${points[i][1]}`;
    }
    line?.setAttribute('d', d); glow?.setAttribute('d', d);
    document.getElementById('divergence-caption').textContent = `${samples.length} recent outcome${samples.length === 1 ? '' : 's'} · normalized error`;
  }
  function number(value, signed = false) {
    if (!Number.isFinite(value)) return typeof value === 'string' ? value : 'Pending';
    const formatted = Math.abs(value) >= 1e6 || (value !== 0 && Math.abs(value) < .001) ? value.toExponential(2) : value.toFixed(3);
    return (signed && value > 0 ? '+' : '') + formatted;
  }
  function show(state) {
    state = window.MaximusTelemetry.replay(state);
    const delta = state?.divergence_delta;
    const drift = Number.isFinite(state?.drift) ? Math.max(0, Math.min(1, state.drift)) : 0;
    const valid = state && ['predicted', 'scored', 'complete'].includes(state.state);
    const signature = JSON.stringify(valid ? [state.run_id, state.decision_timestamp, state.timeline, state.state, state.predicted, state.actual, delta, drift] : null);
    if (signature !== previous) {
      previous = signature; badge.replaceChildren(); badge.hidden = !valid;
      if (empty) empty.hidden = valid;
      if (timeline) timeline.textContent = valid ? `${state.timeline === 'baseline' ? 'Baseline' : 'Nexus scenario'} · ${state.state === 'predicted' ? 'Awaiting outcome' : state.state === 'complete' ? 'Complete' : 'Outcome scored'}` : 'Historical replay';
      if (valid) {
        for (const [label, value] of [['Predicted', number(state.predicted)], ['Historical', number(state.actual)], ['Divergence Δ', number(delta, true)]]) {
          const metric = document.createElement('div'), name = document.createElement('small'), result = document.createElement('strong');
          metric.className = 'replay-metric'; name.textContent = label; result.textContent = value; result.title = value;
          metric.append(name, result); badge.append(metric);
        }
      }
      trace(state);
    }
    window.dispatchEvent(new CustomEvent('maximus-replay', {detail: {drift: valid ? drift : 0,
      running: valid && state.state !== 'complete', total: state?.agent_count || 0, completed: state?.agent_count || 0, active: 0}}));
  }
  async function watch() {
    if (!active || document.hidden || controller) return;
    const current = new AbortController(); controller = current;
    let reader;
    try {
      const response = await fetch('/api/replay', {headers: {'X-Maximus-Token': token}, signal: current.signal});
      if (!response.ok || !response.body) { show(null); return; }
      reader = response.body.getReader(); const decoder = new TextDecoder();
      let buffer = '';
      while (!current.signal.aborted) {
        const {value, done} = await reader.read(); if (done) break;
        if (value.byteLength > window.MaximusTelemetry.maxBytes) throw new Error('Oversized replay telemetry');
        buffer += decoder.decode(value, {stream: true});
        if (!window.MaximusTelemetry.withinBudget(buffer)) throw new Error('Oversized replay telemetry');
        const records = buffer.split('\n\n'); buffer = records.pop();
        for (const record of records) {
          if (record.startsWith('data: ') && !current.signal.aborted) show(JSON.parse(record.slice(6)));
        }
      }
    } catch (_) { if (!current.signal.aborted) show(null); }
    finally {
      if (reader) { try { await reader.cancel(); } catch (_) {} reader.releaseLock(); }
      if (controller === current) {
        controller = null;
        if (active && !document.hidden) timer = setTimeout(watch, 1000);
      }
    }
  }
  function stop() {
    clearTimeout(timer); controller?.abort(); controller = null; show(null);
  }
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); else watch(); });
  window.addEventListener('pagehide', () => { active = false; stop(); });
  window.addEventListener('pageshow', () => { active = true; watch(); });
  watch();
})();
