/* Watchlist & Briefings (Phase 28): approved local-file watches and replay-linked briefings.
   Every feed- or server-derived string is rendered with textContent; nothing is stored in the browser;
   all fetches carry the local token; Incognito clears the panel, aborts requests and discards late responses. */
(() => {
  'use strict';
  const drawer = document.getElementById('watchlist-drawer');
  if (!drawer) return;
  const $ = id => document.getElementById(id);
  const stateLine = $('watchlist-state'), listEl = $('watch-list'), briefingsEl = $('watch-briefings');
  const form = $('watch-form'), fields = $('watch-fields'), approve = $('watch-approve'), preview = $('watch-preview');
  const submit = $('watch-submit'), badge = $('watchlist-count');
  const PACKS = {finance: 'finance', defense: 'defense', supply_chain: 'supply chain'};
  const MAX_FRAME = Math.max(8192, window.MaximusTelemetry?.maxBytes || 0), MAX_LIST = 512 * 1024, MAX_CARDS = 20;
  const BAD_STATUS = new Set(['feed_unavailable', 'feed_redirected', 'feed_invalid', 'feed_incomplete', 'owner_missing', 'error']);

  let generation = 0, sessionId = null, privateFlag = false, active = true;
  let streamController = null, listController = null, streamTimer = null, listTimer = null, syncTimer = null;
  let watches = [], live = new Map(), cards = [], seen = new Set(), after = 0, service = 'idle', deferred = '';
  let lastSignature = '';

  const privateMode = () => privateFlag || (typeof incognito !== 'undefined' && incognito === true);
  const token = () => document.querySelector('meta[name="maximus-token"]')?.content || '';
  const currentSession = () => (typeof activeId !== 'undefined' && typeof activeId === 'string' && activeId) || null;
  const fresh = ticket => ticket === generation && !privateMode() && active;

  function node(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined && text !== null) item.textContent = String(text);
    if (className) item.className = className;
    return item;
  }
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const fmt = value => !finite(value) ? 'Unavailable' : Number.isInteger(value) ? String(value) : String(Number(value.toPrecision(6)));
  // 'status' lines describe the panel and are replaced automatically; 'notice' and 'error' lines answer a user action.
  const say = (text, kind = 'status') => { stateLine.textContent = text; stateLine.dataset.kind = text ? kind : ''; };

  function cancel() {
    generation += 1;
    streamController?.abort(); listController?.abort();
    streamController = listController = null;
    clearTimeout(streamTimer); clearTimeout(listTimer); streamTimer = listTimer = null;
    return generation;
  }
  function reset() {
    watches = []; live = new Map(); cards = []; seen = new Set(); after = 0; service = 'idle'; deferred = ''; lastSignature = '';
    listEl.replaceChildren(); briefingsEl.replaceChildren(); badge.textContent = ''; badge.hidden = true;
  }
  function clearForm() { form.reset(); updatePreview(); }
  function enterPrivate() {
    cancel(); reset(); clearForm();
    fields.disabled = true; submit.disabled = true;
    drawer.dataset.panel = 'private';
    say('Hidden in Incognito Mode. Watchlists are not available, and no feed is read, while Incognito is on.');
  }

  // ---- synchronise with the active chat session and privacy mode (coalesced into one pass per tick)
  function schedule() { clearTimeout(syncTimer); syncTimer = setTimeout(sync, 0); }
  function sync() {
    if (privateMode()) return enterPrivate();
    const next = currentSession();
    if (next === sessionId && drawer.dataset.panel && drawer.dataset.panel !== 'private') { ensureStream(); return; }
    cancel(); reset(); clearForm(); sessionId = next;
    if (!sessionId) {
      fields.disabled = true; submit.disabled = true; drawer.dataset.panel = 'nosession';
      return say('Start or open a chat to add a watch.');
    }
    fields.disabled = false; drawer.dataset.panel = 'loading'; say('Loading watches…');
    loadList(generation);
  }

  async function fetchJSON(url, limit, signal, options = {}) {
    const response = await fetch(url, Object.assign({headers: {'X-Maximus-Token': token()}, cache: 'no-store',
      credentials: 'same-origin', signal}, options));
    const text = await response.text();
    if (text.length > limit) throw new Error('Too large');
    let body = null;
    try { body = text ? JSON.parse(text) : null; } catch (_) { body = null; }
    if (!response.ok) {
      const error = new Error('HTTP ' + response.status);
      error.status = response.status;
      error.detail = typeof body?.detail === 'string' ? body.detail : Array.isArray(body?.detail) ? 'The request was not valid.' : '';
      throw error;
    }
    return body;
  }

  async function loadList(ticket) {
    if (!fresh(ticket) || !sessionId) return;
    const request = listController = new AbortController(), id = sessionId;
    try {
      const body = await fetchJSON(`/api/watches?session_id=${encodeURIComponent(id)}`, MAX_LIST, request.signal);
      if (!fresh(ticket) || id !== sessionId) return;
      if (body?.private) return enterPrivate();
      watches = Array.isArray(body?.watches) ? body.watches.filter(item => item && typeof item.id === 'string').slice(0, 16) : [];
      for (const item of watches) live.set(item.id, {state: item.state, status: item.status, pending: item.pending});
      service = service === 'unavailable' ? 'idle' : service;
      renderList(); ensureStream();
    } catch (error) {
      if (!fresh(ticket) || request.signal.aborted) return;
      service = 'unavailable'; renderList();
      say('The watch service is unavailable. Make sure Maximus is running, then reopen this panel.');
    } finally { if (listController === request) listController = null; }
  }
  const refreshList = () => { clearTimeout(listTimer); const ticket = generation; listTimer = setTimeout(() => loadList(ticket), 250); };

  // ---- rendering
  function describe(item) {
    const dynamic = live.get(item.id) || item;
    if (service === 'unavailable') return ['unavailable', 'Unavailable', 'The watch service is not responding.'];
    if (dynamic.state === 'disabled') return ['disabled', 'Disabled', dynamic.status === 'owner_missing' ? 'The owning chat no longer exists.' : 'Not polling this feed.'];
    if (BAD_STATUS.has(dynamic.status)) return ['unavailable', 'Feed unavailable', item.status_detail || 'The feed cannot be read right now.'];
    if (dynamic.pending > 0 && deferred) return ['deferred', 'Deferred', ({foreground_active: 'Waiting while you are using Maximus.',
      memory_pressure: 'Waiting for memory headroom.', outstanding_limit: 'Waiting for earlier simulations to finish.',
      queue_busy: 'Waiting for the background queue.'})[deferred] || 'Waiting for capacity.'];
    if (dynamic.pending > 0) return ['pending', 'Simulating', `${dynamic.pending} briefing${dynamic.pending === 1 ? '' : 's'} in progress.`];
    if (dynamic.status === 'catching_up' || dynamic.status === 'ingest_deferred') return ['pending', 'Catching up', item.status_detail || 'Processing recent observations.'];
    return ['active', 'Active', item.baseline ? `Baseline ${fmt(item.baseline.value)} at ${item.baseline.observed_at}` : 'Waiting for the first observation.'];
  }
  function renderList() {
    const rows = watches.map(item => {
      const [kind, label, detail] = describe(item);
      const li = node('li', undefined, 'watch-item');
      li.dataset.watch = item.id; li.dataset.state = kind;
      const head = node('div', undefined, 'watch-head');
      head.append(node('strong', item.label || item.metric), node('span', label, 'watch-chip'));
      const rule = node('div', item.rule?.text || '', 'watch-rule');
      const file = node('div', item.path || '', 'watch-path'); file.title = item.path || '';
      const meta = node('div', `${PACKS[item.pack] || item.pack} pack · seed ${item.seed} · ${item.observations ?? 0} observation${item.observations === 1 ? '' : 's'} · ${item.briefings ?? 0} briefing${item.briefings === 1 ? '' : 's'}`, 'watch-meta');
      const note = node('div', detail, 'watch-detail');
      const actions = node('div', undefined, 'watch-actions');
      const toggle = node('button', item.state === 'disabled' ? 'Enable' : 'Disable'); toggle.type = 'button';
      toggle.dataset.action = item.state === 'disabled' ? 'enable' : 'disable';
      toggle.addEventListener('click', () => change(item.id, item.state === 'disabled' ? 'active' : 'disabled'));
      const remove = node('button', 'Remove'); remove.type = 'button'; remove.dataset.action = 'remove';
      remove.addEventListener('click', () => removeWatch(item.id));
      actions.append(toggle, remove);
      li.append(head, rule, file, meta, note, actions);
      return li;
    });
    listEl.replaceChildren(...rows);
    drawer.dataset.panel = service === 'unavailable' ? 'unavailable' : watches.length ? 'watching' : 'empty';
    if (service !== 'unavailable') {
      if (!watches.length) say('No watches yet. Approve a local CSV or JSON file below to begin.');
      else if (stateLine.dataset.kind === 'status') say('');
    }
    updateBadge();
  }
  function updateBadge() {
    badge.hidden = !cards.length; badge.textContent = cards.length ? String(cards.length) : '';
    badge.title = cards.length ? `${cards.length} briefing${cards.length === 1 ? '' : 's'}` : '';
  }
  function card(event) {
    const article = node('article', undefined, 'watch-briefing');
    article.dataset.trigger = event.trigger_id; article.dataset.state = event.state; article.dataset.replay = event.replay_id || '';
    const head = node('header', undefined, 'watch-head');
    head.append(node('strong', event.label || event.metric), node('span', event.state === 'failed' ? 'Unverified' : 'Briefing', 'watch-chip'));
    const move = node('p', `${event.metric}: ${fmt(event.previous?.value)} → ${fmt(event.current?.value)} · ${event.rule?.text || ''}`, 'watch-move');
    const facts = node('dl', undefined, 'calibration-facts');
    const add = (name, value) => { facts.append(node('dt', name), node('dd', value)); };
    add('Previous', `${fmt(event.previous?.value)} · observed ${event.previous?.observed_at} · available ${event.previous?.available_at}`);
    add('Trigger', `${fmt(event.current?.value)} · observed ${event.current?.observed_at} · available ${event.current?.available_at}`);
    add('Feed', `${event.feed?.name || 'unknown'} · sha256 ${event.feed?.sha256 || 'unavailable'}`);
    add('Simulation', `${PACKS[event.pack] || event.pack} pack · seed ${event.seed} · 256 personas`);
    if (event.state === 'failed' || !event.consensus) {
      add('Result', 'The simulation could not be verified, so no consensus is shown. The trigger values above are real.');
    } else {
      const votes = Object.entries(event.consensus.weighted_votes || {}).sort((a, b) => b[1] - a[1])
        .map(([name, weight]) => `${name} ${fmt(weight)}`).join(' · ');
      add('Consensus', `${event.consensus.position} · ${finite(event.consensus.share) ? (event.consensus.share * 100).toFixed(1) + '% weighted share' : 'share unavailable'}`);
      add('Weighted votes', votes || 'Unavailable');
      add('Dissent', event.dissent
        ? `${event.dissent.persona} (${event.dissent.position}, weight ${fmt(event.dissent.weight)}): ${event.dissent.rationale}`
        : 'None: no persona with weight dissented from the consensus.');
      const weights = event.weights || {};
      add('Credibility weights', weights.basis === 'history'
        ? `Historical, ${fmt(weights.min)}–${fmt(weights.max)} as of ${weights.cutoff}`
        : `Prior ${fmt(weights.min)} (no credibility history at ${weights.cutoff})`);
      const reliability = event.reliability || {};
      add('Reliability multipliers', reliability.basis === 'live_resolved'
        ? `Live-resolved evidence, ${fmt(reliability.min)}–${fmt(reliability.max)} (1.0 is neutral)${reliability.regime ? ' · regime ' + reliability.regime : ''}`
        : 'Neutral 1.0 (no resolved outcomes were eligible)');
      add('Outcome scoring', event.forecast?.state === 'scorable'
        ? `Scorable: outcome due ${event.forecast.evaluate_at}` : 'Unscorable: no forecast horizon was set for this watch');
      const replay = node('dd', event.replay_id || 'Unavailable'); replay.className = 'watch-replay';
      facts.append(node('dt', 'Replay ID'), replay);
    }
    article.append(head, move, facts);
    if (event.replay_id && event.state !== 'failed') {
      const inspect = node('button', 'Inspect reliability'); inspect.type = 'button'; inspect.dataset.action = 'inspect';
      inspect.addEventListener('click', () => window.dispatchEvent(new CustomEvent('maximus-inspect-replay', {detail: {replay_id: event.replay_id, pack: event.pack}})));
      article.append(inspect);
    }
    return article;
  }
  function renderCards() {
    briefingsEl.replaceChildren(...cards.map(card)); updateBadge();
  }
  const validEvent = event => event && event.event === 'watch_briefing' && typeof event.trigger_id === 'string'
    && Number.isInteger(event.id) && typeof event.metric === 'string' && event.current && event.previous;

  // ---- the authenticated event stream
  function ensureStream() {
    if (streamController || streamTimer || privateMode() || !sessionId || document.hidden) return;
    if (!watches.length && !drawer.open) return;
    streamLoop(generation);
  }
  function accept(frame, ticket) {
    if (!fresh(ticket) || !frame || typeof frame !== 'object') return;
    if (frame.private) return enterPrivate();
    if (frame.state === 'unavailable') {
      service = 'unavailable'; renderList();
      return say('The watch service is unavailable. Retrying…');
    }
    const wasDown = service === 'unavailable'; service = 'ok';
    deferred = typeof frame.deferred === 'string' ? frame.deferred : '';
    const compact = Array.isArray(frame.watches) ? frame.watches.slice(0, 16) : [];
    const known = new Set(watches.map(item => item.id));
    for (const item of compact) if (item && typeof item.id === 'string') live.set(item.id, {state: item.state, status: item.status, pending: item.pending});
    const signature = JSON.stringify([compact.map(item => [item.id, item.state, item.status, item.pending]), deferred]);
    const changed = wasDown || signature !== lastSignature || compact.some(item => !known.has(item.id)) || known.size !== compact.length;
    lastSignature = signature;
    let added = false;
    for (const event of Array.isArray(frame.events) ? frame.events : []) {
      if (!validEvent(event) || seen.has(event.trigger_id)) { if (Number.isInteger(event?.id)) after = Math.max(after, event.id); continue; }
      seen.add(event.trigger_id); cards.unshift(event); after = Math.max(after, event.id); added = true;
    }
    if (Number.isInteger(frame.cursor)) after = Math.max(after, frame.cursor);
    if (cards.length > MAX_CARDS) cards.length = MAX_CARDS;
    if (added) renderCards();
    if (changed) { renderList(); refreshList(); }
  }
  async function streamLoop(ticket) {
    if (!fresh(ticket) || document.hidden || !sessionId || streamController) return;
    const request = streamController = new AbortController(), id = sessionId;
    let reader, failed = false;
    try {
      const response = await fetch(`/api/sessions/${encodeURIComponent(id)}/watchlist?after=${after}`,
        {headers: {'X-Maximus-Token': token()}, cache: 'no-store', credentials: 'same-origin', signal: request.signal});
      if (!response.ok || !response.body) throw new Error('HTTP ' + response.status);
      reader = response.body.getReader();
      const decoder = new TextDecoder(); let buffer = '';
      while (!request.signal.aborted) {
        const {value, done} = await reader.read(); if (done) break;
        if (value.byteLength > MAX_FRAME) throw new Error('Oversized watch telemetry');
        buffer += decoder.decode(value, {stream: true});
        if (buffer.length > MAX_FRAME * 2) throw new Error('Oversized watch telemetry');
        const records = buffer.split('\n\n'); buffer = records.pop();
        for (const record of records) {
          if (record.startsWith('data: ') && fresh(ticket) && id === sessionId) accept(JSON.parse(record.slice(6)), ticket);
        }
      }
    } catch (_) { failed = !request.signal.aborted; }
    finally {
      if (reader) { try { await reader.cancel(); } catch (_) {} try { reader.releaseLock(); } catch (_) {} }
      if (streamController === request) {
        streamController = null;
        if (failed && fresh(ticket) && id === sessionId) { service = 'unavailable'; renderList(); say('The watch service is unavailable. Retrying…'); }
        if (fresh(ticket) && id === sessionId && !document.hidden && (watches.length || drawer.open)) {
          streamTimer = setTimeout(() => { streamTimer = null; streamLoop(ticket); }, failed ? 4000 : 800);
        }
      }
    }
  }

  // ---- actions: create, enable/disable, remove
  function formValues() {
    const path = $('watch-path').value.trim(), metric = $('watch-metric').value.trim(), label = $('watch-label').value.trim();
    const seedText = $('watch-seed').value.trim(), valueText = $('watch-value').value.trim();
    const seed = /^\d{1,18}$/.test(seedText) ? Number(seedText) : null;
    const value = valueText !== '' && Number.isFinite(Number(valueText)) ? Number(valueText) : null;
    const horizonText = $('watch-horizon').value.trim();
    const horizon = /^\d{1,7}$/.test(horizonText) ? Number(horizonText) : null;
    return {path, metric, label, seed, value, pack: $('watch-pack').value, kind: $('watch-kind').value, horizonText, horizon};
  }
  function ruleText(values) {
    const word = {cross_up: 'rises to or above', cross_down: 'falls to or below', delta: 'changes by at least'}[values.kind];
    return `${values.metric || 'the metric'} ${word} ${values.value === null ? '…' : values.value}`;
  }
  function validForm(values) {
    return values.path.startsWith('/') && /^[A-Za-z][A-Za-z0-9_]{0,31}$/.test(values.metric) && values.seed !== null
      && values.value !== null && !(values.kind === 'delta' && values.value <= 0) && values.label.length <= 64
      && (values.horizonText === '' || (values.horizon !== null && values.horizon >= 60 && values.horizon <= 2592000 && values.kind !== 'delta'));
  }
  function updatePreview() {
    const values = formValues(), ok = validForm(values);
    preview.textContent = `Maximus will read only ${values.path || '(no file chosen)'} (read-only, on this Mac) and, when ${ruleText(values)}, `
      + `run a 256-persona ${PACKS[values.pack]} simulation with seed ${values.seed === null ? '…' : values.seed}. `
      + (values.horizon !== null ? `The decision will also record a forecast: will the crossing still hold ${values.horizon} s later? It is scored only when you resolve an outcome. ` : '')
      + 'No other file, folder or network source is used.';
    submit.disabled = fields.disabled || !ok || !approve.checked;
  }
  async function create(event) {
    event.preventDefault();
    const values = formValues();
    if (privateMode() || !sessionId || !validForm(values) || !approve.checked) return;
    const ticket = generation, id = sessionId;
    submit.disabled = true;
    try {
      const body = {session_id: id, path: values.path, metric: values.metric, pack: values.pack, seed: values.seed,
        rule: {kind: values.kind, value: values.value}, approved: approve.checked};
      if (values.label) body.label = values.label;
      if (values.horizon !== null) body.horizon_seconds = values.horizon;
      await fetchJSON('/api/watches', MAX_LIST, undefined, {method: 'POST', headers: {'X-Maximus-Token': token(), 'Content-Type': 'application/json'},
        body: JSON.stringify(body)});
      if (!fresh(ticket) || id !== sessionId) return;
      clearForm(); say('Watch approved. The current file contents are the baseline; only new observations trigger briefings.', 'notice');
      await loadList(ticket);
    } catch (error) {
      if (fresh(ticket) && id === sessionId) say(error.detail || (error.status === 403 ? 'Watches are unavailable in Incognito Mode.' : 'The watch could not be created.'), 'error');
    } finally { if (fresh(ticket)) updatePreview(); }
  }
  async function change(watchId, state) {
    const ticket = generation, id = sessionId;
    if (stateLine.dataset.kind === 'error') say('');
    try {
      await fetchJSON(`/api/watches/${encodeURIComponent(watchId)}`, MAX_LIST, undefined, {method: 'PATCH',
        headers: {'X-Maximus-Token': token(), 'Content-Type': 'application/json'}, body: JSON.stringify({session_id: id, state})});
      if (fresh(ticket) && id === sessionId) await loadList(ticket);
    } catch (error) { if (fresh(ticket) && id === sessionId) say(error.detail || 'The watch could not be updated.', 'error'); }
  }
  async function removeWatch(watchId) {
    const ticket = generation, id = sessionId;
    if (stateLine.dataset.kind === 'error') say('');
    try {
      await fetchJSON(`/api/watches/${encodeURIComponent(watchId)}?session_id=${encodeURIComponent(id)}`, MAX_LIST, undefined, {method: 'DELETE'});
      if (!fresh(ticket) || id !== sessionId) return;
      cards = cards.filter(item => item.watch_id !== watchId); renderCards();
      live.delete(watchId); await loadList(ticket);
    } catch (error) { if (fresh(ticket) && id === sessionId) say(error.detail || 'The watch could not be removed.', 'error'); }
  }

  form.addEventListener('submit', create);
  form.addEventListener('input', updatePreview);
  form.addEventListener('change', updatePreview);
  drawer.addEventListener('toggle', () => { if (drawer.open) { schedule(); ensureStream(); } });
  window.addEventListener('maximus-mode', event => { privateFlag = event?.detail?.incognito === true; if (privateFlag) enterPrivate(); else schedule(); });
  window.addEventListener('maximus-session', schedule);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { streamController?.abort(); streamController = null; clearTimeout(streamTimer); streamTimer = null; }
    else ensureStream();
  });
  window.addEventListener('pagehide', () => { active = false; cancel(); });
  window.addEventListener('pageshow', () => { active = true; schedule(); });
  updatePreview(); schedule();
})();
