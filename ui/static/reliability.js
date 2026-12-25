/* Persona reliability diagnostics (Phase 29): read-only view of the live-evidence multiplier.
   Scale: reliability multiplier 0.5 to 1.5, neutral 1.0. This is separate from the legacy 0.5-neutral credibility score.
   Every server-derived string is rendered with textContent; nothing is stored in the browser; every fetch carries the
   local token. Incognito is decided before any request: it clears the panel at once, aborts in-flight requests and
   discards any response that arrives late. Nothing here writes: outcomes are resolved with scripts/resolve_outcome.py. */
(() => {
  'use strict';
  const drawer = document.getElementById('reliability-drawer');
  if (!drawer) return;
  const $ = id => document.getElementById(id);
  const stateLine = $('reliability-state'), controls = $('reliability-controls'), facts = $('reliability-facts');
  const table = $('reliability-personas'), pager = $('reliability-pager'), detail = $('reliability-detail');
  const replayInput = $('reliability-replay'), replayResult = $('reliability-replay-result');
  const packSelect = $('reliability-pack'), regimeSelect = $('reliability-regime'), sortSelect = $('reliability-sort');
  const cutoffInput = $('reliability-cutoff');
  const PAGE = 25, MAX_BODY = 512 * 1024, HEX64 = /^[0-9a-f]{64}$/, ISO = /^\d{4}-\d{2}-\d{2}T[\d:.]+(Z|[+-]\d{2}:\d{2})$/;
  let generation = 0, sessionId = null, privateFlag = false, active = true, syncTimer = null;
  let controller = null, detailController = null, replayController = null;
  let offset = 0, page = null, selected = null;

  const privateMode = () => privateFlag || (typeof incognito !== 'undefined' && incognito === true);
  const token = () => document.querySelector('meta[name="maximus-token"]')?.content || '';
  const currentSession = () => (typeof activeId !== 'undefined' && typeof activeId === 'string' && activeId) || null;
  const fresh = ticket => ticket === generation && !privateMode() && active;
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const fmt = (value, digits = 3) => finite(value) ? value.toFixed(digits) : 'Unavailable';
  function node(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined && text !== null) item.textContent = String(text);
    if (className) item.className = className;
    return item;
  }
  const say = (text, kind = 'status') => { stateLine.textContent = text; stateLine.dataset.kind = text ? kind : ''; };

  function cancel() {
    generation += 1;
    controller?.abort(); detailController?.abort(); replayController?.abort();
    controller = detailController = replayController = null;
    return generation;
  }
  function reset() {
    page = null; selected = null; offset = 0;
    table.replaceChildren(); pager.replaceChildren(); detail.replaceChildren(); facts.replaceChildren(); replayResult.replaceChildren();
  }
  function enterPrivate() {
    cancel(); reset(); replayInput.value = ''; cutoffInput.value = '';
    controls.disabled = true; drawer.dataset.panel = 'private';
    say('Hidden in Incognito Mode. Reliability diagnostics are not available, and no store is read, while Incognito is on.');
  }

  function schedule() { clearTimeout(syncTimer); syncTimer = setTimeout(sync, 0); }
  function sync() {
    if (privateMode()) return enterPrivate();
    const next = currentSession();
    if (next === sessionId && drawer.dataset.panel && !['private', 'nosession'].includes(drawer.dataset.panel)) return;
    cancel(); reset(); sessionId = next;
    if (!sessionId) { controls.disabled = true; drawer.dataset.panel = 'nosession'; return say('Start or open a chat to inspect reliability.'); }
    controls.disabled = false;
    if (drawer.open) loadPage(cancel(), 0); else { drawer.dataset.panel = 'closed'; say(''); }
  }

  async function fetchJSON(url, signal) {
    const response = await fetch(url, {headers: {'X-Maximus-Token': token()}, cache: 'no-store', credentials: 'same-origin', signal});
    const text = await response.text();
    if (text.length > MAX_BODY) throw new Error('Too large');
    let body = null;
    try { body = text ? JSON.parse(text) : null; } catch (_) { body = null; }
    if (!response.ok) {
      const error = new Error('HTTP ' + response.status);
      error.status = response.status;
      throw error;
    }
    return body;
  }
  function query(extra) {
    const params = new URLSearchParams({session_id: sessionId, pack: packSelect.value});
    const cutoff = cutoffInput.value.trim();
    if (cutoff) params.set('cutoff', cutoff);
    for (const [key, value] of Object.entries(extra || {})) if (value !== undefined && value !== '') params.set(key, String(value));
    return params.toString();
  }
  const cutoffOk = () => !cutoffInput.value.trim() || ISO.test(cutoffInput.value.trim());
  function fail(error, what) {
    if (error.status === 503) { drawer.dataset.panel = 'unavailable'; return say(`${what} unavailable: the Maximus service is not responding.`); }
    drawer.dataset.panel = 'error';
    say(error.status === 422 ? 'That request was not valid. Check the cutoff (an ISO time with a timezone).' : `${what} could not be loaded.`);
  }

  // ---- persona page
  async function loadPage(ticket, nextOffset) {
    if (privateMode()) return enterPrivate();
    if (!fresh(ticket) || !sessionId) return;
    if (!cutoffOk()) { drawer.dataset.panel = 'error'; return say('Cutoff must be an ISO time with a timezone, e.g. 2026-03-01T12:00:00Z.'); }
    controller?.abort();
    const request = controller = new AbortController(), id = sessionId;
    drawer.dataset.panel = 'loading'; say('Loading reliability…');
    try {
      const body = await fetchJSON('/api/credibility/personas?' + query({regime: regimeSelect.value, sort: sortSelect.value,
        limit: PAGE, offset: nextOffset}), request.signal);
      if (!fresh(ticket) || id !== sessionId) return;
      if (body?.private) return enterPrivate();
      page = body; offset = nextOffset; renderPage();
    } catch (error) {
      if (!fresh(ticket) || request.signal.aborted) return;
      fail(error, 'Reliability');
    } finally { if (controller === request) controller = null; }
  }
  function renderPage() {
    const body = page;
    if (!body || !Array.isArray(body.personas)) { drawer.dataset.panel = 'error'; return say('Reliability could not be read.'); }
    facts.replaceChildren();
    const add = (name, value) => facts.append(node('dt', name), node('dd', value));
    add('As of', body.cutoff || 'Unavailable');
    add('Pack', `${body.pack?.id || '?'} · version ${String(body.pack?.sha256 || '').slice(0, 12)}`);
    add('Eligible samples', `${body.eligible_samples ?? 0}${body.latest_resolution_at ? ' · latest resolution ' + body.latest_resolution_at : ''}`);
    add('Scale', 'Reliability multiplier 0.5 to 1.5; 1.0 is neutral and means no evidence or a measured average. The legacy 0.5-neutral score is separate.');
    const head = node('thead'), row = node('tr');
    for (const name of ['Persona', 'Samples', 'Multiplier', 'Evidence']) row.append(node('th', name));
    head.append(row);
    const bodyEl = node('tbody');
    for (const item of body.personas) {
      const tr = node('tr'); tr.dataset.evidence = item.evidence; tr.dataset.persona = item.persona_id;
      const cell = node('th'); const button = node('button', item.persona_id); button.type = 'button'; button.dataset.persona = item.persona_id;
      button.title = item.role || ''; button.addEventListener('click', () => loadDetail(item.persona_id)); cell.append(button);
      // No evidence is not a measured neutral: say which value a decision would actually use.
      const used = item.evidence !== 'none' ? fmt(item.multiplier)
        : item.basis === 'global' ? `${fmt(item.multiplier)} persona-wide` : '1.000 neutral';
      tr.append(cell, node('td', item.samples ?? 0), node('td', used),
        node('td', item.evidence !== 'none' ? 'measured' : item.basis === 'global' ? 'no regime evidence' : 'no evidence'));
      bodyEl.append(tr);
    }
    const captionText = body.regime ? `Regime ${body.regime}` : 'All regimes (persona-wide)';
    const caption = node('caption', `${captionText} · ${body.total} personas`);
    table.replaceChildren(caption, head, bodyEl);
    pager.replaceChildren();
    const prev = node('button', 'Previous'), next = node('button', 'Next');
    prev.type = next.type = 'button'; prev.dataset.action = 'prev'; next.dataset.action = 'next';
    prev.disabled = offset <= 0; next.disabled = body.next_offset === null || body.next_offset === undefined;
    prev.addEventListener('click', () => loadPage(cancel(), Math.max(0, offset - PAGE)));
    next.addEventListener('click', () => loadPage(cancel(), body.next_offset));
    pager.append(prev, node('span', `${offset + 1}–${Math.min(offset + PAGE, body.total)} of ${body.total}`), next);
    if (body.state === 'unavailable') { drawer.dataset.panel = 'unavailable'; say('The credibility store could not be read, so these values are not evidence. Showing neutral defaults.'); }
    else if (body.evidence === 'none') { drawer.dataset.panel = 'empty'; say('No resolved outcomes yet: every persona uses the neutral multiplier 1.0 until a decision is resolved.'); }
    else { drawer.dataset.panel = 'ready'; say(''); }
  }

  // ---- one persona: global and regime breakdown
  async function loadDetail(personaId) {
    if (privateMode()) return enterPrivate();
    const ticket = generation, id = sessionId;
    if (!fresh(ticket) || !id) return;
    detailController?.abort();
    const request = detailController = new AbortController();
    selected = personaId; detail.replaceChildren(node('p', 'Loading persona…', 'calibration-note'));
    try {
      const body = await fetchJSON(`/api/credibility/personas/${encodeURIComponent(personaId)}?` + query(), request.signal);
      if (!fresh(ticket) || id !== sessionId || selected !== personaId) return;
      if (body?.private) return enterPrivate();
      renderDetail(body);
    } catch (error) {
      if (!fresh(ticket) || request.signal.aborted) return;
      detail.replaceChildren(node('p', error.status === 503 ? 'Persona detail unavailable: the service is not responding.'
        : error.status === 404 ? 'That persona is not in this pack.' : 'Persona detail could not be loaded.', error.status === 404 ? 'calibration-note' : 'calibration-note is-error'));
    } finally { if (detailController === request) detailController = null; }
  }
  function renderDetail(body) {
    const title = node('strong', `${body.persona_id} · ${body.role || ''}`);
    const note = node('p', body.state === 'unavailable' ? 'The store could not be read; these are neutral defaults, not evidence.'
      : body.global?.evidence === 'none' ? 'No resolved outcomes for this persona at this time: multiplier 1.0 (neutral).'
      : `Persona-wide: ${body.global.samples} sample${body.global.samples === 1 ? '' : 's'}, multiplier ${fmt(body.global.multiplier)}, latest resolution ${body.global.latest_resolution_at}.`,
      body.state === 'unavailable' ? 'calibration-note is-error' : 'calibration-note');
    const head = node('thead'), row = node('tr');
    for (const name of ['Regime', 'Samples', 'Multiplier', 'Basis']) row.append(node('th', name));
    head.append(row);
    const bodyEl = node('tbody');
    for (const item of Array.isArray(body.regimes) ? body.regimes.slice(0, 8) : []) {
      const tr = node('tr'); tr.dataset.regime = item.regime; tr.dataset.evidence = item.evidence;
      tr.append(node('th', item.regime), node('td', item.samples ?? 0), node('td', fmt(item.multiplier)),
        node('td', item.evidence === 'none' ? (body.global?.evidence === 'none' ? 'no evidence' : 'no evidence: uses persona-wide') : 'measured'));
      bodyEl.append(tr);
    }
    const regimeTable = node('table'); regimeTable.append(node('caption', `Regime breakdown as of ${body.cutoff}`), head, bodyEl);
    detail.replaceChildren(title, note, regimeTable);
  }

  // ---- one decision: has it been resolved?
  async function lookupReplay(value) {
    if (privateMode()) return enterPrivate();
    const ticket = generation, id = sessionId, replayId = (value ?? replayInput.value).trim();
    if (!fresh(ticket) || !id) return;
    if (!HEX64.test(replayId)) return replayResult.replaceChildren(node('p', 'A replay ID is 64 lowercase hex characters.', 'calibration-note'));
    replayController?.abort();
    const request = replayController = new AbortController();
    replayResult.replaceChildren(node('p', 'Looking up…', 'calibration-note'));
    try {
      const body = await fetchJSON(`/api/credibility/replays/${replayId}?session_id=${encodeURIComponent(id)}`, request.signal);
      if (!fresh(ticket) || id !== sessionId) return;
      if (body?.private) return enterPrivate();
      renderReplay(body);
    } catch (error) {
      if (!fresh(ticket) || request.signal.aborted) return;
      replayResult.replaceChildren(node('p', error.status === 404 ? 'No such replay.' : error.status === 503
        ? 'Replay lookup unavailable: the service is not responding.' : 'Replay lookup failed.', error.status === 404 ? 'calibration-note' : 'calibration-note is-error'));
    } finally { if (replayController === request) replayController = null; }
  }
  const STATES = {resolved: 'Resolved', unresolved: 'Unresolved: waiting for an explicit outcome', unscorable: 'Unscorable: no forecast target was fixed',
    ineligible: 'Not eligible', corrupt: 'Failed integrity check', unavailable: 'Unavailable'};
  function renderReplay(body) {
    const list = node('dl', undefined, 'calibration-facts'); list.dataset.state = body.state;
    const add = (name, value) => { if (value !== undefined && value !== null && value !== '') list.append(node('dt', name), node('dd', value)); };
    add('State', STATES[body.state] || body.state); add('Reason', body.reason);
    add('Pack', body.pack); add('Decision cutoff', body.cutoff); add('Regime', body.regime);
    add('Outcome due', body.evaluate_at ? `${body.evaluate_at} (within ${body.window_seconds} s)` : '');
    if (body.state === 'resolved') {
      add('Resolved at', body.resolved_at); add('Scored personas', body.scored);
      const skipped = body.skipped || {};
      add('Skipped', `abstained ${skipped.abstained ?? 0} · unavailable ${skipped.unavailable ?? 0} · invalid ${skipped.invalid ?? 0}`);
    }
    const w = body.weights;
    if (w) {
      add('Credibility weights', `${w.credibility?.basis === 'history' ? 'historical' : 'prior'} ${fmt(w.credibility?.min, 2)}–${fmt(w.credibility?.max, 2)} (0.5 scale)`);
      add('Reliability multipliers', `${w.reliability?.basis === 'live_resolved' ? 'live-resolved' : 'neutral'} ${fmt(w.reliability?.min, 3)}–${fmt(w.reliability?.max, 3)} (1.0 scale) as of ${w.reliability?.cutoff || 'unknown'}`);
    }
    replayResult.replaceChildren(list);
  }

  // ---- wiring
  for (const element of [packSelect, regimeSelect, sortSelect]) element.addEventListener('change', () => { if (!privateMode() && sessionId) { selected = null; detail.replaceChildren(); loadPage(cancel(), 0); } });
  cutoffInput.addEventListener('change', () => { if (!privateMode() && sessionId) { detail.replaceChildren(); loadPage(cancel(), 0); } });
  $('reliability-refresh').addEventListener('click', () => { if (!privateMode() && sessionId) loadPage(cancel(), offset); });
  $('reliability-lookup').addEventListener('click', () => lookupReplay());
  replayInput.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); lookupReplay(); } });
  let pendingReplay = null;
  drawer.addEventListener('toggle', () => {
    if (!drawer.open) return;
    if (privateMode()) return enterPrivate();
    sessionId = currentSession();
    if (!sessionId) return sync();
    controls.disabled = false; loadPage(cancel(), 0);
    if (pendingReplay) { const wanted = pendingReplay; pendingReplay = null; lookupReplay(wanted); }
  });
  window.addEventListener('maximus-inspect-replay', event => {
    const info = event?.detail || {};
    if (privateMode() || !HEX64.test(info.replay_id || '')) return;
    if (['finance', 'defense', 'supply_chain'].includes(info.pack)) packSelect.value = info.pack;
    replayInput.value = info.replay_id;
    if (drawer.open) lookupReplay(info.replay_id); else { pendingReplay = info.replay_id; drawer.open = true; }
  });
  window.addEventListener('maximus-mode', event => { privateFlag = event?.detail?.incognito === true; if (privateFlag) enterPrivate(); else schedule(); });
  window.addEventListener('maximus-session', schedule);
  window.addEventListener('pagehide', () => { active = false; cancel(); });
  window.addEventListener('pageshow', () => { active = true; schedule(); });
  schedule();
})();
