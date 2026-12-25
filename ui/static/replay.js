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
  // chat.css bounds the panel so the conversation keeps its space; past that the panel scrolls inside itself. Bring an
  // opened drawer to the top of the panel instead of leaving its body below the panel's edge.
  panel?.querySelectorAll?.(':scope > details')?.forEach(drawer => drawer.addEventListener('toggle', () => {
    if (!drawer.open) return;
    const edge = panel.getBoundingClientRect(), box = drawer.getBoundingClientRect();
    if (box.bottom > edge.bottom && box.top > edge.top) panel.scrollTop += box.top - edge.top - 8;
  }));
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

/* The Advanced row: opens and closes the monitor, and says what a closed monitor would hide. It only reads the panels,
   so closing never stops a run or clears a field. Every page load starts closed; only the ids of viewed alerts are kept. */
(() => {
  'use strict';
  const button = document.getElementById('advanced');
  if (!button) return;
  const $ = id => document.getElementById(id), panel = $('advanced-panel'), status = $('advanced-status'), main = document.querySelector('main');
  const NAMES = {calibration: 'Calibration', watchlist: 'Watchlist', reliability: 'Persona Reliability', stress: 'Stress Test', lead: 'Lead Persona'};
  const ENDED = {result: 'finished', complete: 'finished', partial: 'finished (partial)', cancelled: 'cancelled'};
  const FAILED = '[data-kind="error"], .is-error, .watch-item[data-state="unavailable"], dl[data-state="corrupt"], dl[data-state="unavailable"]';
  // The service sends every stored briefing again on each load, so "new" needs the viewed ones (opaque ids, no content).
  const VIEWED = 'maximus.viewedAlerts';
  let seen = new Set();
  try { seen = new Set(JSON.parse(localStorage.getItem(VIEWED)) || []); } catch (_) { /* unreadable: all count as new */ }
  let replaying = false, reopen = false, last = '';
  function refresh() {
    const items = [];
    const briefings = [...document.querySelectorAll('#watch-briefings [data-trigger]')].map(node => node.dataset.trigger);
    let fresh = briefings.filter(id => !seen.has(id)).length;
    if (fresh && !panel.hidden && $('watchlist-drawer').open) {
      // shortcut: the newest 500 viewed ids, raise it if one person ever keeps more briefings than that.
      seen = new Set([...seen, ...briefings.reverse()].slice(-500)); fresh = 0;
      try { localStorage.setItem(VIEWED, JSON.stringify([...seen])); } catch (_) { /* they count as new next time */ }
    }
    if (fresh) items.push([`${fresh} new watchlist alert${fresh === 1 ? '' : 's'}`]);
    for (const key of ['stress', 'lead']) {
      const word = $(key + '-cancel').hidden ? ENDED[$(key + '-drawer').dataset.panel] : 'running';
      if (word) items.push([`${NAMES[key]} ${word}`]);
    }
    if (replaying) items.push(['Live replay']);
    for (const [key, name] of Object.entries(NAMES)) {
      const drawer = $(key + '-drawer');
      // Stress Test and Lead Persona keep panel="error" after the message was replaced; their message line decides.
      const broken = ['unavailable', 'failed'].includes(drawer.dataset.panel) || (key === 'reliability' && drawer.dataset.panel === 'error');
      if (broken || drawer.querySelector(FAILED)) items.push([name + ' error', 'error']);
    }
    const text = JSON.stringify(items);
    if (text === last) return;                             // a live region is only touched when its words change
    last = text;
    status.replaceChildren(...items.map(([words, kind]) => {
      const item = document.createElement('span'); item.textContent = words; if (kind) item.dataset.kind = kind; return item;
    }));
  }
  function show(open) { panel.hidden = !open; button.setAttribute('aria-expanded', String(open)); refresh(); }
  button.addEventListener('click', () => { reopen = false; show(panel.hidden); });
  new MutationObserver(refresh).observe(panel, {subtree: true, childList: true, attributes: true,
    attributeFilter: ['data-panel', 'data-kind', 'data-state', 'hidden', 'open']});
  // A pack review or result takes the monitor's room, and gives it back afterwards.
  let packOpen = main.classList.contains('pack-open');
  new MutationObserver(() => {
    if (packOpen === main.classList.contains('pack-open')) return;
    packOpen = !packOpen;
    if (packOpen) { reopen = !panel.hidden; show(false); } else if (reopen) { reopen = false; show(true); }
  }).observe(main, {attributes: true, attributeFilter: ['class']});
  window.addEventListener('maximus-replay', event => { replaying = event.detail?.running === true; refresh(); });
  window.addEventListener('pageshow', event => { if (event.persisted) show(false); });
  refresh();
})();

/* Calibration & Reliability drawer: published held-out evaluation reports only.
   Fetched when opened, rendered as text, never stored; cleared and silenced in Incognito. */
(() => {
  'use strict';
  const drawer = document.getElementById('calibration-drawer');
  if (!drawer) return;
  const picker = document.getElementById('calibration-report'), state = document.getElementById('calibration-state');
  const detail = document.getElementById('calibration-detail');
  const DISCLAIMER = 'These results apply only to the historical dataset and evaluation window shown. They do not establish reliability on other datasets or future outcomes.';
  const MAX_LIST_CHARS = 2 * 1024 * 1024, MAX_REPORT_CHARS = 4 * 1024 * 1024, MAX_ROWS = 64;
  const ID = /^[0-9a-f]{64}$/;
  let generation = 0, controller = null, privateFlag = false;
  const privateMode = () => privateFlag || (typeof incognito !== 'undefined' && incognito === true);
  const token = () => document.querySelector('meta[name="maximus-token"]')?.content || '';

  function cancel() {
    generation += 1;
    if (controller) controller.abort();
    controller = null;
    return generation;
  }
  function clear() { picker.replaceChildren(); picker.disabled = true; detail.replaceChildren(); }
  function say(text, kind = 'status') { state.textContent = text; state.dataset.kind = text ? kind : ''; }
  function enterPrivate() {
    cancel(); clear();
    say('Hidden in Incognito Mode. Evaluation reports are not loaded while Incognito is on.');
  }
  async function fetchJSON(url, limit, signal) {
    const response = await fetch(url, {headers: {'X-Maximus-Token': token()}, cache: 'no-store',
      credentials: 'same-origin', signal});
    if (!response.ok) throw new Error('HTTP ' + response.status);
    if (Number(response.headers.get('content-length') || 0) > limit) throw new Error('Too large');
    const text = await response.text();
    if (text.length > limit) throw new Error('Too large');
    return JSON.parse(text);
  }
  const current = ticket => ticket === generation && !privateMode() && drawer.open;

  async function loadList() {
    if (privateMode()) return enterPrivate();
    const ticket = cancel(), request = controller = new AbortController();
    clear(); say('Loading reports…');
    let list;
    try {
      list = await fetchJSON('/api/evaluation/reports', MAX_LIST_CHARS, request.signal);
      if (!Array.isArray(list)) throw new Error('Unexpected listing');
    } catch (error) {
      if (current(ticket)) say('Could not load reports. Make sure Maximus is running, then reopen this drawer.', 'error');
      return;
    }
    if (!current(ticket)) return;
    const reports = list.filter(item => item && ID.test(item.report_id)).slice(0, 200);
    if (!reports.length) return say('No evaluation reports have been published yet.');
    for (const item of reports) {
      const option = document.createElement('option');
      option.value = item.report_id;
      option.textContent = `${item.task || 'unknown task'} · ${item.pack?.name || 'reference agents'} · `
        + `${item.dataset_version || 'unversioned'} · ${(item.evaluation_last_decision || '').slice(0, 10) || 'no window'}`;
      picker.append(option);
    }
    picker.disabled = false; picker.value = reports[0].report_id;
    loadDetail(reports[0].report_id);
  }

  async function loadDetail(id) {
    if (privateMode()) return enterPrivate();
    if (!ID.test(id)) return;
    const ticket = cancel(), request = controller = new AbortController();
    detail.replaceChildren(); say('Loading report…');
    let report;
    try {
      report = await fetchJSON('/api/evaluation/reports/' + id, MAX_REPORT_CHARS, request.signal);
      if (!report || report.report_sha256 !== id) throw new Error('Unexpected report');
    } catch (error) {
      if (current(ticket) && picker.value === id) say('Could not load this report. Choose it again to retry.', 'error');
      return;
    }
    // A late response for an older selection never repaints a newer one.
    if (!current(ticket) || picker.value !== id) return;
    try { render(report); } catch (error) { detail.replaceChildren(); return say('This report could not be displayed.', 'error'); }
    say(`Report ${id.slice(0, 12)}… · ${report.parameters?.mode || 'unknown task'}`);
  }

  const number = value => typeof value === 'number' && Number.isFinite(value);
  const format = value => !number(value) ? 'Unavailable'
    : Number.isInteger(value) ? String(value) : String(Number(value.toPrecision(4)));
  const textOf = value => value === null || value === undefined || value === '' ? 'Unavailable' : String(value);
  function node(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (className) item.className = className;
    return item;
  }
  function table(className, caption, headings, rows) {
    const result = node('table', undefined, className), head = node('thead'), body = node('tbody'), line = node('tr');
    result.append(node('caption', caption));
    headings.forEach(label => { const cell = node('th', label); cell.scope = 'col'; line.append(cell); });
    head.append(line);
    for (const row of rows.slice(0, MAX_ROWS)) {
      const tr = node('tr');
      row.forEach(([value, metric], index) => {
        const cell = node(index ? 'td' : 'th', value);
        if (!index) cell.scope = 'row';
        if (metric) cell.dataset.metric = metric;
        tr.append(cell);
      });
      body.append(tr);
    }
    result.append(head, body);
    return result;
  }
  function facts(caption, pairs) {
    const list = node('dl', undefined, 'calibration-facts');
    list.setAttribute('aria-label', caption);
    for (const [label, value, metric] of pairs) {
      const term = node('dt', label), description = node('dd', value);
      if (metric) description.dataset.metric = metric;
      list.append(term, description);
    }
    return list;
  }

  function render(report) {
    const dataset = report.dataset || {}, parameters = report.parameters || {};
    const aggregate = report.aggregate || {}, metrics = aggregate.metrics || {};
    const folds = Array.isArray(report.folds) ? report.folds : [];
    const task = parameters.mode;
    const windows = folds.map(fold => fold?.evaluation || {});
    const firsts = windows.map(item => item.first_decision).filter(value => typeof value === 'string').sort();
    const lasts = windows.map(item => item.last_decision).filter(value => typeof value === 'string').sort();
    const heldOut = windows.reduce((total, item) => total + (number(item.rows) ? item.rows : 0), 0);
    const parts = [node('p', DISCLAIMER, 'calibration-disclaimer')];
    parts.push(facts('Evaluation scope', [
      ['Task', textOf(task)],
      ['Pack', parameters.pack ? `${textOf(parameters.pack.name)} (${textOf(parameters.pack.id)})` : 'Reference agents'],
      ['Personas', format(parameters.agent_count)], ['Seed', format(parameters.seed)],
      ['Dataset version', textOf(dataset.dataset_version)], ['Dataset SHA-256', textOf(dataset.sha256)],
      ['Dataset rows', format(dataset.rows)],
      ['Dataset range', `${textOf(dataset.first_decision)} → ${textOf(dataset.last_decision)}`],
      ['Held-out rows', format(folds.length ? heldOut : null), 'held_out_rows'],
      ['Labeled held-out ticks', format(metrics.labeled_ticks), 'labeled_ticks'],
      ['Evaluation window', firsts.length ? `${firsts[0]} → ${lasts[lasts.length - 1]}` : 'Unavailable'],
      ['Folds', format(parameters.folds)], ['Calibration', textOf(report.method?.calibration)],
      ['Features', Array.isArray(dataset.feature_columns) ? dataset.feature_columns.map(String).join(', ') : 'Unavailable'],
      ['Signal', textOf(parameters.signal_field)],
    ]));
    if (task === 'classification') {
      parts.push(facts('Held-out metrics', [
        ['Accuracy', format(metrics.accuracy), 'accuracy'], ['Brier score', format(metrics.brier_score), 'brier_score'],
        ['ECE (raw)', format(metrics.ece_raw), 'ece_raw'], ['ECE (calibrated)', format(metrics.ece_calibrated), 'ece_calibrated'],
        ['MCE (raw)', format(metrics.mce_raw), 'mce_raw'], ['MCE (calibrated)', format(metrics.mce_calibrated), 'mce_calibrated'],
        ['Coverage', format(metrics.coverage), 'coverage'],
      ]));
      for (const [key, label] of [['reliability_raw', 'Reliability: raw confidence'], ['reliability_calibrated', 'Reliability: calibrated confidence']]) {
        const bins = Array.isArray(metrics[key]) ? metrics[key] : [];
        parts.push(table('reliability', label, ['Confidence bin', 'Count', 'Mean confidence', 'Observed frequency'],
          bins.map(bin => [[`${format(bin?.lower)}–${format(bin?.upper)}`], [format(bin?.count)],
            [format(bin?.mean_predicted)], [format(bin?.observed_accuracy)]])));
      }
    } else {
      parts.push(facts('Held-out metrics', [
        ['MAE', format(metrics.mae), 'mae'], ['RMSE', format(metrics.rmse), 'rmse'], ['Bias', format(metrics.bias), 'bias'],
        ['Coverage', format(metrics.coverage), 'coverage'],
      ]));
      const levels = Array.isArray(metrics.conformal) ? metrics.conformal : [];
      parts.push(table('coverage', 'Split-conformal prediction intervals', ['Nominal coverage', 'Empirical coverage', 'Interval width'],
        levels.map(level => [[format(level?.nominal)], [format(level?.empirical_coverage)], [format(level?.mean_width)]])));
    }
    const baselines = aggregate.baselines || {}, skills = aggregate.skill || {}, rows = [];
    for (const name of Object.keys(baselines).slice(0, 16)) {
      const result = baselines[name] || {};
      const shown = Object.keys(result).filter(key => key !== 'ticks').map(key => `${key} ${format(result[key])}`).join(' · ');
      for (const [key, value] of Object.entries(skills[name] || {})) {
        rows.push([[name], [format(result.ticks)], [shown || 'Unavailable'], [key], [format(value), `skill.${name}.${key}`]]);
      }
    }
    const comparison = table('baselines', 'Swarm skill against baselines', ['Baseline', 'Ticks', 'Baseline result', 'Skill metric', 'Skill'], rows);
    parts.push(comparison, node('p', 'Skill is 1 − swarm/baseline for MAE, RMSE and Brier score, and swarm minus baseline '
      + 'for accuracy_difference: positive values mean the swarm did better than that baseline in this window. '
      + 'Unavailable means the value is undefined, for example a zero baseline error.', 'calibration-note'));
    detail.replaceChildren(...parts);
  }

  drawer.addEventListener('toggle', () => {
    if (!drawer.open) { cancel(); if (state.textContent.startsWith('Loading')) say(''); return; }
    loadList();
  });
  picker.addEventListener('change', () => loadDetail(picker.value));
  window.addEventListener('maximus-mode', event => {
    privateFlag = event?.detail?.incognito === true;
    if (privateFlag) return enterPrivate();
    if (drawer.open) loadList(); else { cancel(); clear(); say(''); }
  });
  window.addEventListener('pagehide', () => cancel());
})();
