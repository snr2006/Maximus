/* Counterfactual stress test (Phase 30): define a baseline and hypothetical shocks, compare the finance, defense and
   supply_chain packs, inspect a cell, and explicitly export what is shown.
   Every number on screen is a string the daemon formatted into the comparison document; nothing is computed here, so the
   export (built from the same document) always agrees with the screen. Server text is rendered with textContent only and
   nothing is stored in the browser. A session or mode change cancels any run, clears the panel and makes late responses
   harmless. In Incognito a comparison may run (its result lives in daemon RAM) but cannot be exported. */
(() => {
  'use strict';
  const drawer = document.getElementById('stress-drawer');
  if (!drawer) return;
  const $ = id => document.getElementById(id);
  const stateLine = $('stress-state'), form = $('stress-form'), controls = $('stress-controls');
  const baselineInput = $('stress-baseline'), unitsInput = $('stress-units'), signalInput = $('stress-signal');
  const cutoffInput = $('stress-cutoff'), seedInput = $('stress-seed'), modeInput = $('stress-mode');
  const shockList = $('stress-shocks'), runButton = $('stress-run'), cancelButton = $('stress-cancel');
  const exportButton = $('stress-export'), progress = $('stress-progress'), result = $('stress-result');
  const matrixBox = $('stress-matrix'), assumptions = $('stress-assumptions'), detailBox = $('stress-detail');
  const exportBox = $('stress-export-result');
  const MAX_BODY = 1024 * 1024, MAX_SHOCKS = 4, POLL_MS = 1000;
  const PACKS = [['finance', 'Finance'], ['defense', 'Defense'], ['supply_chain', 'Supply chain']];
  const OPERATIONS = [['add', 'add (metric unit)'], ['set', 'set (metric unit)'], ['scale', 'scale (ratio)'], ['percent_change', 'percent change (percent)']];
  let generation = 0, privateFlag = false, active = true, syncTimer = null, sessionId = null, sessionPrivate = false;
  let jobId = null, comparison = null, poller = null, controller = null, detailController = null;

  const privateMode = () => privateFlag || (typeof incognito !== 'undefined' && incognito === true);
  const token = () => document.querySelector('meta[name="maximus-token"]')?.content || '';
  const currentSession = () => {
    if (privateMode()) return (typeof privateId !== 'undefined' && typeof privateId === 'string' && privateId) || null;
    return (typeof activeId !== 'undefined' && typeof activeId === 'string' && activeId) || null;
  };
  const fresh = ticket => ticket === generation && active;
  function node(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined && text !== null) item.textContent = String(text);
    if (className) item.className = className;
    return item;
  }
  const say = (text, kind = 'status') => { stateLine.textContent = text; stateLine.dataset.kind = text ? kind : ''; };

  // ---- shock rows
  function shockRow(values = {}) {
    const row = node('div', null, 'stress-shock');
    row.setAttribute('role', 'group');
    const input = (label, type, value, attrs = {}) => {
      const wrap = node('label', label), field = document.createElement('input');
      field.type = type; field.value = value ?? ''; field.spellcheck = false;
      for (const [key, item] of Object.entries(attrs)) field.setAttribute(key, item);
      wrap.append(field); return [wrap, field];
    };
    const [idWrap, id] = input('Shock id', 'text', values.id, {maxlength: 32, 'data-field': 'id', placeholder: 'supplier-delay'});
    const [labelWrap, label] = input('Label', 'text', values.label, {maxlength: 80, 'data-field': 'label', placeholder: 'Supplier delay'});
    const [metricWrap, metric] = input('Metric', 'text', values.metric, {maxlength: 32, 'data-field': 'metric', placeholder: 'lead_time_days'});
    const operationWrap = node('label', 'Operation'), operation = document.createElement('select');
    operation.dataset.field = 'operation';
    for (const [value, text] of OPERATIONS) operation.append(new Option(text, value));
    operation.value = values.operation || 'add'; operationWrap.append(operation);
    const [valueWrap, value] = input('Value', 'text', values.value, {inputmode: 'decimal', 'data-field': 'value', placeholder: '10'});
    const [unitWrap, unit] = input('Unit', 'text', values.unit, {maxlength: 16, 'data-field': 'unit', placeholder: 'days'});
    const remove = node('button', 'Remove', 'stress-remove'); remove.type = 'button';
    remove.addEventListener('click', () => { row.remove(); refreshShocks(); });
    row.append(idWrap, labelWrap, metricWrap, operationWrap, valueWrap, unitWrap, remove);
    return row;
  }
  function refreshShocks() {
    const rows = shockList.querySelectorAll('.stress-shock');
    $('stress-add-shock').disabled = rows.length >= MAX_SHOCKS;
    rows.forEach((row, index) => { row.setAttribute('aria-label', 'Shock ' + (index + 1)); row.querySelector('.stress-remove').disabled = rows.length <= 1; });
  }
  function addShock(values) { if (shockList.querySelectorAll('.stress-shock').length < MAX_SHOCKS) { shockList.append(shockRow(values)); refreshShocks(); } }
  function setShocks(list) { shockList.replaceChildren(); list.forEach(addShock); refreshShocks(); }

  function sample() {
    const now = Date.now(), hour = 3600 * 1000;
    const rows = [[4.0, 100, 900], [4.2, 101, 910], [4.1, 100.5, 905], [4.4, 102, 900], [4.3, 101.5, 895], [4.5, 102, 900]].map((values, index, all) => ({
      timestamp: new Date(now - (all.length - index) * hour).toISOString().replace(/\.\d+Z$/, 'Z'),
      lead_time_days: values[0], unit_cost: values[1], capacity: values[2]}));
    baselineInput.value = JSON.stringify(rows, null, 1);
    unitsInput.value = JSON.stringify({lead_time_days: 'days', unit_cost: 'USD', capacity: 'units_wk'});
    signalInput.value = 'lead_time_days'; cutoffInput.value = ''; seedInput.value = '7'; modeInput.value = 'live_seeded';
    for (const box of form.querySelectorAll('input[name="stress-pack"]')) box.checked = true;
    setShocks([{id: 'supplier-delay', label: 'Supplier delay', metric: 'lead_time_days', operation: 'add', value: '10', unit: 'days'},
               {id: 'procurement-cost', label: 'Procurement cost +15%', metric: 'unit_cost', operation: 'percent_change', value: '15', unit: 'percent'},
               {id: 'control', label: 'No-op control', metric: 'lead_time_days', operation: 'add', value: '0', unit: 'days'}]);
    say('Sample loaded. Review it, then run the comparison.');
  }

  // ---- request
  function readRequest() {
    let observations, units;
    try { observations = JSON.parse(baselineInput.value); } catch (_) { throw new Error('Baseline observations must be a JSON array.'); }
    try { units = JSON.parse(unitsInput.value); } catch (_) { throw new Error('Units must be a JSON object such as {"price": "USD"}.'); }
    const packs = [...form.querySelectorAll('input[name="stress-pack"]:checked')].map(box => box.value);
    if (!packs.length) throw new Error('Select at least one pack.');
    const shocks = [...shockList.querySelectorAll('.stress-shock')].map(row => {
      const field = name => row.querySelector(`[data-field="${name}"]`).value.trim();
      const text = field('value');
      if (!/^-?\d+(\.\d+)?([eE][+-]?\d+)?$/.test(text)) throw new Error('Every shock value must be a plain number (no % sign: choose percent change and unit "percent").');
      return {id: field('id'), label: field('label'), changes: [{metric: field('metric'), operation: field('operation'), value: Number(text), unit: field('unit')}]};
    });
    const request = {version: 1, seed: Number(seedInput.value || 0), replay_mode: modeInput.value, packs, baseline: {observations, units}, shocks};
    if (!Number.isSafeInteger(request.seed) || request.seed < 0) throw new Error('Seed must be a whole number from 0.');
    if (cutoffInput.value.trim()) request.cutoff = cutoffInput.value.trim();
    if (signalInput.value.trim()) request.signal = signalInput.value.trim();
    return request;
  }

  async function api(method, url, body, signal) {
    const response = await fetch(url, {method, headers: Object.assign({'X-Maximus-Token': token()}, body ? {'Content-Type': 'application/json'} : {}),
      body: body ? JSON.stringify(body) : undefined, cache: 'no-store', credentials: 'same-origin', signal});
    const text = await response.text();
    if (text.length > MAX_BODY) throw new Error('Too large');
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch (_) { data = null; }
    if (!response.ok) { const error = new Error('HTTP ' + response.status); error.status = response.status; error.detail = data; throw error; }
    return data;
  }
  const base = () => '/api/stress/comparisons';
  const owner = () => `session_id=${encodeURIComponent(sessionId)}&incognito=${sessionPrivate ? 'true' : 'false'}`;

  // ---- lifecycle
  function stopPolling() { clearTimeout(poller); poller = null; }
  function clearView() {
    comparison = null; matrixBox.replaceChildren(); assumptions.replaceChildren(); detailBox.replaceChildren(); exportBox.replaceChildren();
    result.hidden = true; progress.textContent = ''; exportButton.disabled = true;
  }
  function discard() {
    // Fire-and-forget: a finished or running job of this session is cancelled and its result released.
    if (jobId && sessionId) {
      fetch(`${base()}/${jobId}?${owner()}`, {method: 'DELETE', headers: {'X-Maximus-Token': token()}, keepalive: true, credentials: 'same-origin'}).catch(() => {});
    }
    jobId = null;
  }
  function reset(keepSay) {
    generation += 1; stopPolling(); controller?.abort(); detailController?.abort(); controller = detailController = null;
    discard(); clearView(); runButton.disabled = false; cancelButton.hidden = true;
    if (!keepSay) say('');
  }
  function sync() {
    const next = currentSession(), nextPrivate = privateMode();
    if (next === sessionId && nextPrivate === sessionPrivate) return;
    reset();
    sessionId = next; sessionPrivate = nextPrivate;
    controls.disabled = !sessionId;
    drawer.dataset.panel = sessionId ? 'ready' : 'nosession';
    if (!sessionId) say('Start or open a chat to run a comparison.');
    else if (nextPrivate) say('Incognito: the comparison runs in memory only and cannot be exported.');
  }
  const schedule = () => { clearTimeout(syncTimer); syncTimer = setTimeout(sync, 0); };

  async function run() {
    if (!sessionId) return say('Start or open a chat to run a comparison.', 'error');
    let request;
    try { request = readRequest(); } catch (error) { drawer.dataset.panel = 'error'; return say(error.message, 'error'); }
    reset(true);
    const ticket = generation, ownerSession = sessionId, ownerPrivate = sessionPrivate;
    controller = new AbortController();
    runButton.disabled = true; cancelButton.hidden = false; drawer.dataset.panel = 'running'; say('Submitting comparison…');
    try {
      const job = await api('POST', base(), {session_id: ownerSession, incognito: ownerPrivate, request}, controller.signal);
      if (!fresh(ticket)) { if (job?.id) fetch(`${base()}/${job.id}?session_id=${encodeURIComponent(ownerSession)}&incognito=${ownerPrivate}`, {method: 'DELETE', headers: {'X-Maximus-Token': token()}, keepalive: true}).catch(() => {}); return; }
      jobId = job.id; say('Running the comparison in the background…'); poll(ticket);
    } catch (error) {
      if (!fresh(ticket)) return;
      failRun(error, 'The comparison could not be started');
    }
  }
  function failRun(error, what) {
    runButton.disabled = false; cancelButton.hidden = true; drawer.dataset.panel = 'error';
    const detail = error.detail && typeof error.detail.detail === 'string' ? error.detail.detail : '';
    if (error.status === 503) return say(`${what}: the Maximus service is not responding.`, 'error');
    if (error.status === 404) return say(`${what}: that result is no longer available. Run the comparison again.`, 'error');
    say(error.status === 422 ? `${what}. ${detail || 'Check the baseline, units and shocks.'}` : `${what}.`, 'error');
  }
  async function poll(ticket) {
    if (!fresh(ticket) || !jobId) return;
    try {
      const status = await api('GET', `${base()}/${jobId}?${owner()}`, null, controller?.signal);
      if (!fresh(ticket)) return;
      const done = status.progress || {};
      progress.textContent = status.state === 'complete' ? '' : `Branch ${done.branches_done ?? 0} of ${done.branches_total ?? '…'}${done.pack ? ' · ' + done.pack : ''}`;
      if (status.state === 'queued' || status.state === 'running') { poller = setTimeout(() => poll(ticket), POLL_MS); return; }
      if (status.state === 'complete') return load(ticket);
      runButton.disabled = false; cancelButton.hidden = true;
      drawer.dataset.panel = status.state === 'cancelled' ? 'cancelled' : 'error';
      say(status.state === 'cancelled' ? 'The comparison was cancelled.' : 'The comparison could not be completed.', status.state === 'cancelled' ? 'status' : 'error');
    } catch (error) { if (fresh(ticket) && error.name !== 'AbortError') failRun(error, 'The comparison status could not be read'); }
  }
  async function load(ticket) {
    try {
      const body = await api('GET', `${base()}/${jobId}/result?${owner()}`, null, controller?.signal);
      if (!fresh(ticket)) return;
      comparison = body.comparison; render(comparison);
      runButton.disabled = false; cancelButton.hidden = true; drawer.dataset.panel = 'result';
      say(sessionPrivate ? 'Comparison ready (Incognito: not exportable).' : 'Comparison ready.');
      exportButton.disabled = sessionPrivate;
    } catch (error) { if (fresh(ticket) && error.name !== 'AbortError') failRun(error, 'The comparison result could not be read'); }
  }
  async function cancel() {
    if (!jobId) return;
    const ticket = generation;
    try { await api('DELETE', `${base()}/${jobId}?${owner()}`); } catch (_) { /* a finished job simply cannot be cancelled */ }
    if (fresh(ticket)) { stopPolling(); jobId = null; runButton.disabled = false; cancelButton.hidden = true; progress.textContent = ''; drawer.dataset.panel = 'cancelled'; say('The comparison was cancelled.'); }
  }

  // ---- rendering (strings only; no arithmetic)
  function table(caption, headers) {
    const element = node('table', null, 'stress-table'), head = node('thead'), row = node('tr');
    if (caption) element.append(node('caption', caption));
    for (const label of headers) { const cell = node('th', label); cell.scope = 'col'; row.append(cell); }
    head.append(row); element.append(head); element.append(node('tbody')); return element;
  }
  const add = (element, ...cells) => { const row = node('tr'); for (const cell of cells) row.append(cell instanceof Node ? cell : node('td', cell)); element.tBodies[0].append(row); return row; };
  const packName = id => (PACKS.find(item => item[0] === id) || [id, id])[1];

  function render(doc) {
    result.hidden = false;
    // Matrix: packs down, scenarios across (the baseline first).
    const headers = ['Pack', 'Baseline support'].concat(doc.scenarios.map(item => item.label));
    const matrix = table('Support share by pack and scenario. The change is in percentage points against the same pack\'s baseline.', headers);
    for (const pack of doc.packs) {
      const row = node('tr'), head = node('th', packName(pack.id)); head.scope = 'row'; row.append(head);
      row.append(node('td', pack.baseline ? `${pack.baseline.position || 'no consensus'} · ${pack.baseline.display.support}` : 'n/a'));
      for (const scenario of doc.scenarios) {
        const cell = doc.matrix.find(item => item.pack === pack.id && item.scenario === scenario.id), td = node('td');
        const button = node('button', null, 'stress-cell'); button.type = 'button'; button.dataset.pack = pack.id; button.dataset.scenario = scenario.id;
        button.dataset.status = cell.status;
        const line = node('span', cell.display.scenario_support, 'stress-share');
        const delta = node('span', cell.status === 'failed' || cell.status === 'incomparable' ? cell.status : `${cell.display.delta_pp} pp`, 'stress-delta');
        button.append(line, delta);
        if (cell.flipped) button.append(node('span', 'consensus flipped', 'stress-flip'));
        button.setAttribute('aria-label', `${packName(pack.id)}, ${scenario.label}: support ${cell.display.scenario_support}, change ${cell.display.delta_pp} percentage points, ${cell.status}${cell.flipped ? ', consensus flipped' : ''}. Open details.`);
        button.addEventListener('click', () => openCell(pack.id, scenario.id, button));
        td.append(button); row.append(td);
      }
      matrix.tBodies[0].append(row);
    }
    matrixBox.replaceChildren(matrix);
    // Assumptions, execution source, disagreement, missing data.
    assumptions.replaceChildren();
    const facts = node('dl', null, 'calibration-facts');
    const fact = (key, value) => { facts.append(node('dt', key), node('dd', value)); };
    fact('Cutoff', doc.request.cutoff); fact('Seed', doc.request.seed); fact('Headline metric', doc.request.signal);
    fact('Execution source', doc.execution.ballot_source + (doc.execution.downgrades.length ? ' (downgraded for ' + doc.execution.downgrades.length + ' pack(s))' : ''));
    fact('Branches', `${doc.execution.baseline_runs} baseline + ${doc.execution.scenario_runs} scenario, ${doc.execution.personas_per_pack} personas per pack`);
    fact('Comparison', doc.comparison_id.slice(0, 16));
    assumptions.append(facts);
    const changes = table('Changed assumptions (each scenario starts from the same baseline)', ['Scenario', 'Metric', 'From', 'To', 'Unit', 'Operation']);
    for (const scenario of doc.scenarios) {
      if (!scenario.changed_inputs.length) continue;
      for (const item of scenario.changed_inputs) add(changes, scenario.label + (scenario.noop ? ' (no-op)' : ''), item.metric, String(item.from), String(item.to), item.unit, `${item.operation} ${item.value}`);
    }
    assumptions.append(changes);
    const disagreement = doc.material_disagreement.filter(item => item.material);
    assumptions.append(node('p', disagreement.length
      ? 'Material disagreement between packs: ' + disagreement.map(item => `${doc.scenarios.find(s => s.id === item.scenario)?.label || item.scenario} (${item.packs_flipped.length ? item.packs_flipped.map(packName).join(', ') + ' flipped; ' : ''}spread ${item.display.spread_pp} pp)`).join('; ') + '.'
      : 'No material disagreement between packs.', 'stress-note'));
    if (doc.missing.length) assumptions.append(node('p', 'Missing or partial data: ' + doc.missing.map(item => `${packName(item.pack)} / ${doc.scenarios.find(s => s.id === item.scenario)?.label || item.scenario}: ${item.status} (${item.reason})`).join('; ') + '.', 'stress-note'));
    assumptions.append(node('p', doc.notice, 'stress-notice'));
  }

  async function openCell(pack, scenario, button) {
    if (!jobId) return;
    detailController?.abort();
    const request = detailController = new AbortController(), ticket = generation;
    detailBox.replaceChildren(node('p', 'Loading details…'));
    try {
      const body = await api('GET', `${base()}/${jobId}/cells/${encodeURIComponent(pack)}/${encodeURIComponent(scenario)}?${owner()}`, null, request.signal);
      if (!fresh(ticket)) return;
      const cell = comparison.matrix.find(item => item.pack === pack && item.scenario === scenario);
      detailBox.replaceChildren();
      detailBox.append(node('h4', `${packName(pack)} · ${comparison.scenarios.find(item => item.id === scenario)?.label}`));
      detailBox.append(node('p', `Status ${cell.status}${cell.reason ? ' (' + cell.reason + ')' : ''}. ${cell.display.changed} matched personas changed position. Baseline ${cell.display.baseline_support} support, scenario ${cell.display.scenario_support}; change ${cell.display.delta_pp} pp. Participation ${cell.display.baseline_participation} to ${cell.display.scenario_participation}.`));
      const transitions = Object.entries(body.transitions);
      detailBox.append(node('p', transitions.length ? 'Position changes: ' + transitions.map(([key, count]) => `${key.replace('>', ' → ')}: ${count}`).join(', ') + '.' : 'No persona changed position.'));
      if (cell.replay_id) detailBox.append(node('p', 'Replay ' + cell.replay_id + ' (baseline ' + (cell.baseline_replay_id || 'n/a') + ')', 'stress-note'));
      if (body.changed.length) {
        const list = table(body.truncated ? `First ${body.limit} changed personas (largest weight change first)` : 'Changed personas', ['Persona', 'Role', 'Baseline', 'Scenario', 'Weight change']);
        for (const item of body.changed) add(list, item.persona_id, item.role, item.baseline, item.scenario, `${item.baseline_weight.toFixed(3)} → ${item.scenario_weight.toFixed(3)}`);
        detailBox.append(list);
      }
      detailBox.tabIndex = -1; detailBox.focus({preventScroll: false});
    } catch (error) { if (fresh(ticket) && error.name !== 'AbortError') { detailBox.replaceChildren(node('p', 'The cell details could not be loaded.', 'stress-note is-error')); } }
  }

  async function exportNow() {
    if (!jobId || sessionPrivate) return;
    const ticket = generation;
    exportButton.disabled = true; exportBox.replaceChildren(node('p', 'Exporting…'));
    try {
      const body = await api('POST', `${base()}/${jobId}/export`, {session_id: sessionId, incognito: false});
      if (!fresh(ticket)) return;
      exportBox.replaceChildren(node('p', `Exported ${body.files.join(' and ')} to ${body.location}.`), node('p', 'Reference ' + body.reference, 'stress-note'));
    } catch (error) {
      if (fresh(ticket)) exportBox.replaceChildren(node('p', error.status === 403 ? 'Export is not available in Incognito Mode.' : 'The export could not be written.', 'stress-note is-error'));
    } finally { if (fresh(ticket)) exportButton.disabled = sessionPrivate; }
  }

  // ---- wiring
  for (const [value, label] of PACKS) {
    const wrap = node('label', null, 'stress-pack'), box = document.createElement('input');
    box.type = 'checkbox'; box.name = 'stress-pack'; box.value = value; box.checked = true;
    wrap.append(box, document.createTextNode(' ' + label)); $('stress-packs').append(wrap);
  }
  $('stress-add-shock').addEventListener('click', () => addShock({}));
  $('stress-sample').addEventListener('click', sample);
  form.addEventListener('submit', event => { event.preventDefault(); run(); });
  runButton.addEventListener('click', event => { event.preventDefault(); run(); });
  cancelButton.addEventListener('click', cancel);
  exportButton.addEventListener('click', exportNow);
  drawer.addEventListener('toggle', () => { if (drawer.open) sync(); });
  window.addEventListener('maximus-mode', event => { privateFlag = event?.detail?.incognito === true; schedule(); });
  window.addEventListener('maximus-session', schedule);
  window.addEventListener('pagehide', () => { active = false; reset(); });
  window.addEventListener('pageshow', () => { active = true; schedule(); });
  setShocks([{}]);
  exportButton.disabled = true; cancelButton.hidden = true; result.hidden = true;
  schedule();
})();
