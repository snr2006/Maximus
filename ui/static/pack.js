/* Search-bar packs: choose Chat (the default) or a pack in the dropdown. In Chat this script does nothing. With a pack
   selected, the search bar never reaches the chat: pasted seed data is read by the daemon, shown on a review card with the
   exact text the personas would receive, and nothing runs until Run is pressed. The pack list comes from the daemon, so a
   new pack appears by itself. Persona quotes are shown here and never sent to Chat. Everything is rendered with textContent only and nothing is stored in the browser. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const select = $('pack-select'), note = $('pack-note'), question = $('chat-input'), composer = $('composer');
  if (!select || !composer) return;
  const panel = $('pack-panel'), stateLine = $('pack-state'), entry = $('pack-entry'), dataInput = $('pack-data');
  const typeInput = $('pack-type'), card = $('pack-card'), runBox = $('pack-run'), progress = $('pack-progress'), cancelButton = $('pack-cancel');
  const resultBox = $('pack-result'), savedBox = $('pack-saved'), savedList = $('pack-saved-list'), POLL_MS = 1000;
  const SEED_NOTE = 'At the current settings the seed does not change votes.';
  const CHAT_PLACEHOLDER = question.placeholder, MAX_BYTES = 64 * 1024, KINDS = {text: 'Plain text', csv: 'CSV', json: 'JSON'};
  const token = () => document.querySelector('meta[name="maximus-token"]')?.content || '';
  let packs = [], fields = null, preview = null, ticket = 0, timer = null, privateNow = false;
  let job = null, starting = false, savedCount = 0, savedTicket = 0;

  function node(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined && text !== null) item.textContent = String(text);
    if (className) item.className = className;
    return item;
  }
  function button(text, action) {
    const item = node('button', text); item.type = 'button'; item.addEventListener('click', action); return item;
  }
  function say(text, kind) { stateLine.textContent = text || ''; stateLine.dataset.kind = text && kind || ''; layout(); if (text) panel.scrollTop = 0; }
  async function api(method, url, body) {
    let response;
    try {
      response = await fetch(url, {method, headers: Object.assign({'X-Maximus-Token': token()}, body ? {'Content-Type': 'application/json'} : {}),
        body: body ? JSON.stringify(body) : undefined, cache: 'no-store', credentials: 'same-origin'});
    } catch (_) { throw new Error('The Maximus service is not responding.'); }
    let data = null;
    try { data = await response.json(); } catch (_) { data = null; }
    if (!response.ok) {
      const error = new Error(response.status === 503 ? 'The Maximus service is not responding.'
        : response.status === 403 ? 'The Maximus service restarted. Copy your data, then refresh this page.'
        : data && typeof data.detail === 'string' ? data.detail : 'Maximus could not complete that.');
      error.status = response.status; throw error;
    }
    return data;
  }

  // The open chat, read from the chat script. A run belongs to exactly one chat.
  const privateMode = () => typeof incognito !== 'undefined' && incognito === true;
  const currentSession = () => (privateMode() ? typeof privateId === 'string' && privateId : typeof activeId === 'string' && activeId) || null;
  const owner = item => `session_id=${encodeURIComponent(item.session)}&incognito=${item.private}`;
  const here = () => ({session: currentSession(), private: privateMode()});

  // ---- the dropdown
  function layout() {
    const on = Boolean(select.value);
    entry.hidden = !on || Boolean(fields); card.hidden = !on || !fields;
    runBox.hidden = !job; resultBox.hidden = !resultBox.firstChild; savedBox.hidden = !on || Boolean(fields) || !savedCount;
    panel.hidden = !on && !stateLine.textContent && runBox.hidden && resultBox.hidden;
  }
  function showMode() {
    const pack = packs.find(item => item.id === select.value);
    note.textContent = pack ? `${pack.personas} personas` : '';
    question.placeholder = pack ? `Ask the ${pack.label} personas…` : CHAT_PLACEHOLDER;
    layout();
  }
  async function loadPacks() {
    try { packs = (await api('GET', '/api/packs')).packs || []; } catch (_) { return; }     // Chat stays available
    const chosen = select.value;
    select.replaceChildren(select.options[0], ...packs.map(pack => new Option(pack.label, pack.id)));
    select.value = packs.some(pack => pack.id === chosen) ? chosen : '';
    showMode();
  }

  // ---- a chosen or dropped file goes into the box, so you see exactly what will be read
  const FILE_KINDS = {txt: 'text', csv: 'csv', json: 'json'};
  async function takeFile(files) {
    if (!files.length) return;
    if (files.length > 1) return say('Choose one file at a time.', 'error');
    const [file] = files, kind = FILE_KINDS[file.name.split('.').pop().toLowerCase()], mode = privateNow;
    const refuse = reason => say(`"${file.name}" ${reason} Nothing was changed.`, 'error');
    if (!kind) return refuse('was not read: only .txt, .csv and .json files work, not yet Word, Excel or PDF.');
    if (file.size > MAX_BYTES) return refuse(`is ${Math.ceil(file.size / 1024)} KB. The limit is ${MAX_BYTES / 1024} KB.`);
    let text;
    try { text = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer()); } catch (_) { return refuse('could not be read as UTF-8 text.'); }
    if (!text.trim()) return refuse('is empty.');
    if (mode !== privateNow || (dataInput.value.trim() && !confirm(`Replace what is in the box with "${file.name}"?`))) return;
    dataInput.value = text; typeInput.value = kind; say(`Read "${file.name}". Press Review.`);
  }

  // ---- reading what was pasted
  async function review() {
    if ($('pack-review').disabled) return;
    const text = dataInput.value;
    if (!text.trim()) { say('Paste some text, CSV or JSON first.', 'error'); dataInput.focus(); return; }
    const size = new TextEncoder().encode(text).length;
    if (size > MAX_BYTES) return say(`This input is ${Math.ceil(size / 1024)} KB. The limit is ${MAX_BYTES / 1024} KB. Nothing was removed from your text.`, 'error');
    const mine = ++ticket;
    say(typeInput.value === 'text' ? 'Reading your text. This can take up to a minute.' : 'Reading your data…');
    $('pack-review').disabled = true;
    try {
      const body = await api('POST', '/api/packs/read', {text, input_type: typeInput.value, pack: select.value, question: question.value});
      if (mine !== ticket) return;
      say(''); openCard(body);
    } catch (error) { if (mine === ticket) say(error.message, 'error'); }
    finally { $('pack-review').disabled = false; }
  }

  // ---- the review card
  function openCard(body) {
    fields = body.fields; preview = null; card.replaceChildren(); buildCard(); showPreview(body); layout();
    card.querySelector('[aria-invalid="true"]')?.focus();
  }
  function closeCard() { ticket += 1; clearTimeout(timer); fields = null; preview = null; card.replaceChildren(); say(''); layout(); dataInput.focus(); }
  function changed() {
    // Until the server has rebuilt the text from these exact fields, the card is not ready.
    preview = null; const mine = ++ticket; ready();
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try {
        const body = await api('POST', '/api/packs/preview', {fields});
        if (mine === ticket) showPreview(body);
      } catch (error) { if (mine === ticket) showProblem(error.message); }
    }, 250);
  }
  function control(name, value, set, options = {}) {
    const input = node(options.tag || 'input');
    if (!options.tag) { input.type = 'text'; input.spellcheck = false; }
    if (options.rows) input.rows = options.rows;
    input.value = value; input.autocomplete = 'off'; input.dataset.field = name;
    if (options.label) input.setAttribute('aria-label', options.label);
    input.addEventListener('input', () => { set(input.value); changed(); });
    return input;
  }
  function tick(label, value, set) {
    const input = node('input'); input.type = 'checkbox'; input.checked = value; input.autocomplete = 'off'; input.setAttribute('aria-label', label);
    input.addEventListener('change', () => { set(input.checked); changed(); });
    return input;
  }
  function labelled(text, input, wide) { const item = node('label', text); if (wide) item.className = 'wide'; item.append(input); return item; }
  function buildCard() {
    const run = button('Run', start); run.id = 'pack-start'; run.disabled = true;
    const form = node('fieldset', null, 'lead-controls');
    const packInput = node('select'); packInput.append(...packs.map(pack => new Option(pack.label, pack.id))); packInput.value = fields.pack;
    packInput.addEventListener('change', () => { fields.pack = packInput.value; select.value = packInput.value; showMode(); changed(); });
    const type = node('output', KINDS[fields.input_type] || fields.input_type);
    form.append(node('legend', 'Review before running'), labelled('Pack', packInput), labelled('Input type (use Back to change it)', type),
      labelled('Personas will vote on (they can support, oppose or be uncertain)', control('statement', fields.statement, value => { fields.statement = value; }), true),
      labelled('My question (optional)', control('question', fields.question, value => { fields.question = value; }), true),
      labelled('Brief: other facts personas should know (optional)', control('brief', fields.brief, value => { fields.brief = value; }, {tag: 'textarea', rows: 3}), true),
      labelled('Cutoff: ignore data after (optional)', control('cutoff', fields.cutoff, value => { fields.cutoff = value; })));

    const table = node('table', null, 'reliability-table pack-table'), head = node('thead'), body = node('tbody');
    const names = node('tr'), units = node('tr');
    names.append(node('th', 'Use'), node('th', 'Timestamp')); units.append(node('td'), node('td', 'Unit'));
    fields.metrics.forEach((metric, index) => {
      const cell = node('th');
      cell.append(tick(`Use metric ${metric.name}`, metric.use, value => { metric.use = value; }),
        control(`metrics.${index}.name`, metric.name, value => { metric.name = value; }, {label: `Name of metric ${index + 1}`}));
      names.append(cell);
      const unit = node('td'); unit.append(control(`metrics.${index}.unit`, metric.unit, value => { metric.unit = value; }, {label: `Unit of ${metric.name}`})); units.append(unit);
    });
    head.append(names); body.append(units);
    fields.rows.forEach((row, at) => {
      const line = node('tr'), use = node('td'), when = node('td');
      use.append(tick(`Use row ${at + 1}`, row.use, value => { row.use = value; }), node('span', ` ${at + 1}`));
      when.append(control(`rows.${at}.timestamp`, row.timestamp, value => { row.timestamp = value; }, {label: `Timestamp of row ${at + 1}`}));
      line.append(use, when);
      row.values.forEach((value, index) => {
        const cell = node('td');
        cell.append(control(`rows.${at}.values.${index}`, value, text => { row.values[index] = text; }, {label: `${fields.metrics[index].name}, row ${at + 1}`}));
        line.append(cell);
      });
      body.append(line);
    });
    table.append(head, body);
    const scroller = node('div', null, 'pack-scroll wide'); scroller.append(table);
    const advanced = node('details', null, 'wide'); advanced.append(node('summary', 'Advanced'),
      labelled('Random seed (makes a run repeatable; it is not your data)', control('seed', fields.seed, value => { fields.seed = value; })),
      node('p', SEED_NOTE, 'lead-note'));
    form.append(scroller, advanced);

    const check = node('div', null, 'lead-section'); check.id = 'pack-check'; check.setAttribute('aria-live', 'polite');
    const actions = node('div', null, 'lead-actions'); actions.id = 'pack-actions';
    actions.append(run, button('Back', closeCard));
    card.append(form, check, actions, node('p', 'A run takes about 30 minutes. Stay in this chat until it finishes: opening another chat, '
      + 'switching Incognito, or closing or reloading the window cancels it.', 'lead-hint'));
  }
  function list(items) { const box = node('ul', null, 'lead-list'); items.forEach(item => box.append(node('li', item))); return box; }
  function fold(title, content, open) { const box = node('details'); box.open = Boolean(open); box.append(node('summary', title), content); return box; }
  function mark(missing) {
    const wrong = new Set(missing.map(item => item.field));
    card.querySelectorAll('[data-field]').forEach(input => {
      if (wrong.has(input.dataset.field)) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid');
      if (input.dataset.field === 'seed' && wrong.has('seed')) input.closest('details').open = true;
    });
  }
  function showProblem(message) { const box = $('pack-check'); if (box) box.replaceChildren(node('h4', 'Needs fixing'), list([message])); ready(); }
  const reasoned = fact => `${fact.formula}${fact.assumption ? ` · assumes ${fact.assumption}` : ''}`;
  function factList(body) {
    // Code did this arithmetic. Each result can be removed; editing an input recalculates it.
    const box = node('div', null, 'lead-section'), items = node('ul', null, 'lead-reasons pack-facts');
    const line = (fact, text, label, action) => {
      const item = node('li'), row = node('span', null, 'lead-actions'), control = button(label, action);
      control.setAttribute('aria-label', `${label}: ${fact.text}`); row.append(node('span', text), control);
      item.append(row, node('small', reasoned(fact))); items.append(item);
    };
    body.facts.forEach(fact => line(fact, fact.text, 'Remove', () => { fields.removed = [...(fields.removed || []), fact.id]; changed(); }));
    body.removed.forEach(fact => line(fact, `Removed: ${fact.text}`, 'Put back', () => { fields.removed = fields.removed.filter(id => id !== fact.id); changed(); }));
    box.append(node('h4', 'Calculated facts (done in code, not by the model)'), items);
    if (body.skipped.length) box.append(fold(`Not calculated (${body.skipped.length})`, list(body.skipped.map(item => `${item.item}: ${item.reason}`)), true));
    return box;
  }
  function showPreview(body) {
    const box = $('pack-check'); box.replaceChildren(); mark(body.missing);
    if (body.warning) box.append(node('p', body.warning, 'lead-notice'));
    if (body.facts.length || body.removed.length || body.skipped.length) box.append(factList(body));
    if (body.missing.length) box.append(node('h4', 'Missing or unclear'), list(body.missing.map(item => item.message)));
    else {
      preview = body;
      box.append(node('h4', 'Exactly what the personas receive'), node('pre', body.text, 'pack-text'),
        node('p', `${body.bytes} of ${body.limit} bytes. All ${body.pack.personas} personas get this text, unshortened.`, 'lead-note'),
        fold(`Used (${body.used.length})`, list(body.used)));
    }
    const out = body.left_out.map(item => `${item.item}: ${item.reason}`);
    box.append(out.length ? fold(`Left out (${out.length})`, list(out), true) : node('p', 'Nothing was left out.', 'lead-note'));
    if (preview) {
      const example = node('div'); example.append(node('p', 'This is the full message for the first persona. The others get the same text with their own role, mandate and focus. '
        + 'The engine shortens the pack’s built-in guidance, shown by […]; it does not shorten your text.', 'lead-note'), node('pre', body.example, 'pack-text'));
      box.append(fold('Full message for one persona', example));
    }
    ready();
  }
  function ready() { const run = $('pack-start'); if (run) run.disabled = !preview || starting || Boolean(job); }

  // ---- running. Progress is the engine's own count of finished personas.
  function release(item) {
    fetch(`/api/packs/runs/${item.id}?${owner(item)}`, {method: 'DELETE', headers: {'X-Maximus-Token': token()}, keepalive: true, credentials: 'same-origin'}).catch(() => {});
  }
  async function start() {
    if (!preview || starting || job) return;
    const approved = preview, sent = fields;
    starting = runBox.dataset.starting = true; ready();       // the chat script warns before this chat is left
    try {
      if (!currentSession()) await newChat();
      const place = here();
      if (!place.session) throw new Error('Start a chat first, then press Run again.');
      const body = await api('POST', '/api/packs/runs', {session_id: place.session, incognito: place.private, fields: sent,
        text_sha256: approved.text_sha256, pack_sha256: approved.pack.sha256});
      const item = {...place, id: body.id, fields: sent, total: approved.pack.personas, misses: 0};
      if (currentSession() !== place.session) { release(item); return; }      // the chat was left while this was starting
      job = item; fields = preview = null; card.replaceChildren(); resultBox.replaceChildren(); question.value = '';
      select.value = ''; progress.textContent = `Starting: 0 of ${item.total} personas`; stateLine.textContent = ''; showMode();
      poll(item);
    } catch (error) { say(error.message, 'error'); }
    finally { starting = false; delete runBox.dataset.starting; ready(); }
  }
  async function poll(item) {
    if (job !== item) return;
    try {
      const body = await api('GET', `/api/packs/runs/${item.id}?${owner(item)}`);
      if (job !== item) return;
      item.misses = 0;
      if (body.state === 'queued') progress.textContent = 'Waiting for a background slot';
      else if (body.state === 'running') progress.textContent = `${body.progress.completed} of ${body.progress.total} personas have answered` + (body.progress.failed ? `, ${body.progress.failed} could not` : '');
      else return finish(item, body.state);
    } catch (error) {
      if (job !== item) return;
      // A long run survives a brief hiccup; a run the service no longer knows is over.
      if (error.status === 404 || ++item.misses > 10) return ended(item, error.status === 404 ? 'The run stopped because the Maximus service restarted.' : error.message);
    }
    setTimeout(() => poll(item), POLL_MS);
  }
  function ended(item, message) {
    job = null; stateLine.textContent = message; stateLine.dataset.kind = 'error'; select.value = ''; showMode();
    resultBox.replaceChildren(); const actions = node('div', null, 'lead-actions');
    actions.append(button('Back to review', () => reopen(item.fields)), button('Close', closeResult)); resultBox.append(actions); layout();
  }
  async function finish(item, state) {
    if (state === 'cancelled') return ended(item, 'Cancelled. Nothing was saved or sent to Chat.');
    if (state === 'failed') return ended(item, 'The run failed: no persona gave an answer. Check that Ollama is running, then try again.');
    let body;
    try { body = await api('GET', `/api/packs/runs/${item.id}/result?${owner(item)}`); }
    catch (error) { if (job === item) ended(item, error.message); return; }
    if (job !== item) return;
    job = null; dataInput.value = ''; select.value = ''; stateLine.textContent = ''; showMode(); showResult(body.result, false);
    if (!body.result.chat) return;
    if (item.private) {
      const message = {role: 'assistant', content: body.result.chat, rendered_content: body.rendered_chat, vote: true};
      privateMessages.push(message); appendMessage(message); $('welcome').hidden = true;
    } else if (!busy) await selectSession(activeId, true).catch(showError);
  }
  async function cancel() {
    const item = job; if (!item) return;
    cancelButton.disabled = true; progress.textContent += ' · cancelling…';
    try { await api('DELETE', `/api/packs/runs/${item.id}?${owner(item)}`); } catch (_) { /* polling reports how it ended */ }
    cancelButton.disabled = false;
  }

  // ---- results, replay and running again
  const RESULTS = {support: 'The personas support this', oppose: 'The personas oppose this', uncertain: 'The personas are uncertain', tie: 'Tie', none: 'No usable votes'};
  const when = text => new Date(text).toLocaleString();
  function closeResult() { resultBox.replaceChildren(); stateLine.textContent = ''; layout(); question.focus(); }
  function showResult(doc, replayed) {
    resultBox.replaceChildren();
    const verdict = node('p', `${RESULTS[doc.result]}: “${doc.fields.statement}”`, 'lead-verdict'); verdict.dataset.position = doc.result;
    const facts = node('dl', null, 'calibration-facts');
    const votes = ['support', 'oppose', 'uncertain'];
    const bar = node('div', null, 'pack-bar'); bar.setAttribute('aria-hidden', 'true');        // the numbers are the text below
    votes.forEach(name => { const part = node('span'); part.dataset.position = name; part.style.flexGrow = doc.votes[name]; bar.append(part); });
    const tally = node('p', votes.map(name => `${doc.votes[name]} ${name}`).join(' · '), 'pack-tally');
    for (const [key, value] of [['Weighted scores', votes.map(name => `${doc.scores[name]} ${name}`).join(' · ')],
      ['Answered', `${doc.answered} of ${doc.personas}` + (doc.invalid ? `, ${doc.invalid} gave no usable answer` : '') + (doc.unavailable ? `, ${doc.unavailable} could not be reached` : '')],
      ['Random seed', `${doc.seed}. ${SEED_NOTE}`], ['Pack version', doc.pack.sha256.slice(0, 12)], ['Model', doc.model], ['Run time', `${Math.floor(doc.elapsed_seconds / 60)} min ${doc.elapsed_seconds % 60} s`]])
      facts.append(node('dt', key), node('dd', value));
    const status = replayed ? `Saved result from ${when(doc.created)}. No persona was run again.`
      : doc.run_id ? 'Saved with this chat.' : doc.status !== 'complete' ? 'Some personas could not be reached, so this result was not saved or sent to Chat.'
        : privateMode() ? 'Incognito: this result is not saved.' : 'This result could not be saved, so it cannot be replayed later.';
    resultBox.append(node('h4', `Pack result: ${doc.pack.name}`));
    resultBox.append(workedOut(doc));                              // first: code did these, the votes are a model's
    resultBox.append(verdict, bar, tally, facts, node('p', status, 'lead-note'),
      node('p', 'Simulated votes from local personas. This is not a decision, and no action was taken. '
        + 'All personas use one local model. Votes can change with wording.', 'lead-notice'));
    const quotes = node('div', null, 'lead-section pack-quotes');
    for (const name of votes) {
      const said = doc.quotes.filter(item => item.position === name); if (!said.length) continue;
      const list = node('ul', null, 'lead-reasons');
      said.forEach(item => { const line = node('li'); line.append(node('span', item.text), node('small', `${item.role} · ${item.focus} · confidence ${item.confidence}`)); list.append(line); });
      const box = node('div', null, 'pack-scroll'); box.append(list); quotes.append(fold(`${name[0].toUpperCase() + name.slice(1)} (${said.length})`, box));
    }
    resultBox.append(fold('Persona quotes (shown here only, never sent to Chat)', quotes, true), fold('Exactly what the personas received', node('pre', doc.text, 'pack-text')));
    if (doc.left_out.length) resultBox.append(fold(`Left out (${doc.left_out.length})`, list(doc.left_out.map(item => `${item.item}: ${item.reason}`))));
    if (doc.run_id) resultBox.append(node('p', 'Deleted with this chat, including automatic cleanup after 30 idle days.', 'lead-note'));
    const actions = node('div', null, 'lead-actions');
    if (doc.run_id) actions.append(button('Replay', () => replay(doc.run_id)));
    actions.append(button('Run again', () => reopen(doc.fields, doc.pack.sha256)), button('Close', closeResult));
    if (doc.run_id) actions.append(button('Delete', () => remove(doc.run_id)));
    resultBox.append(actions, node('p', (doc.run_id ? 'Replay always shows this saved result. ' : '') + 'Run again asks all the personas again with the same data. '
      + 'Even with the same random seed, the local model can give a slightly different result.', 'lead-hint'));
    layout(); panel.scrollTop = 0;
  }
  function workedOut(doc) {
    const box = node('div', null, 'lead-section');
    box.append(node('h4', 'Calculated facts (done in code, not by the model)'));
    if (!doc.facts?.length) {
      box.append(node('p', doc.no_facts || 'This result was saved before calculated facts existed.', 'lead-note'));
      return box;
    }
    const tiles = node('div', null, 'pack-tiles');
    doc.facts.forEach(fact => {
      const tile = node('details'), face = node('summary');          // the browser gives it click and keyboard
      face.append(node('strong', fact.value), node('span', fact.label));
      tile.append(face, node('p', fact.text), node('small', reasoned(fact)));
      tiles.append(tile);
    });
    box.append(tiles);
    return box;
  }
  async function remove(id) {
    if (!confirm('Delete this saved result? This cannot be undone. The message already in Chat stays.')) return;
    const place = here();
    try {
      await api('DELETE', `/api/packs/saved/${id}?${owner(place)}`);
      if (currentSession() !== place.session) return;
      closeResult(); say('The saved result was deleted.'); loadSaved();
    } catch (error) { say(error.message, 'error'); }
  }
  async function replay(id) {
    const place = here();
    try { const doc = await api('GET', `/api/packs/saved/${id}?${owner(place)}`); if (currentSession() === place.session) { stateLine.textContent = ''; select.value = ''; showMode(); showResult(doc, true); } }
    catch (error) { say(error.message, 'error'); }
  }
  async function reopen(saved, version) {
    // The saved fields go straight back to the review card: nothing is translated again and nothing runs yet.
    const mine = ++ticket;
    try {
      const body = await api('POST', '/api/packs/preview', {fields: saved});
      if (mine !== ticket) return;
      resultBox.replaceChildren(); select.value = body.fields.pack; stateLine.textContent = ''; showMode(); openCard(body);
      if (!saved.removed && body.facts.length) say('This run was made before calculated facts existed, so the text now includes them.', 'error');
      if (version && version !== body.pack.sha256) say('This pack has changed since that run, so the result can differ.', 'error');
    } catch (error) { if (mine === ticket) say(error.message, 'error'); }
  }
  async function loadSaved() {
    const place = here(), mine = ++savedTicket;
    savedCount = 0; savedList.replaceChildren();
    if (!select.value || !place.session || place.private) return layout();
    try {
      const runs = (await api('GET', `/api/packs/saved?${owner(place)}`)).runs;
      if (mine !== savedTicket) return;
      runs.forEach(run => savedList.append(button(`${run.pack} · ${when(run.created)} · ${run.result} · ${run.statement}`, () => replay(run.run_id))));
      savedCount = runs.length;
    } catch (_) { /* the list is optional; packs still work */ }
    layout();
  }
  function sync() {
    // Leaving the chat ends its run, and its result leaves the screen.
    if (job && job.session !== currentSession()) { release(job); job = null; stateLine.textContent = ''; }
    if (shownIn !== currentSession()) { shownIn = currentSession(); if (!job) resultBox.replaceChildren(); loadSaved(); }
    layout();
  }
  let shownIn = null;

  // ---- wiring
  select.addEventListener('change', () => { showMode(); loadSaved(); });
  cancelButton.addEventListener('click', cancel);
  select.addEventListener('focus', () => { if (!packs.length) loadPacks(); });
  $('pack-review').addEventListener('click', review);
  $('pack-file').addEventListener('change', event => { takeFile([...event.target.files]); event.target.value = ''; });
  // With a pack selected a dropped file is read here; otherwise the browser would leave the page to open it.
  for (const type of ['dragover', 'drop']) window.addEventListener(type, event => {
    if (!select.value || !event.dataTransfer?.types.includes('Files')) return;
    event.preventDefault();
    if (type === 'drop' && !entry.hidden) takeFile([...event.dataTransfer.files]);
  });
  // Captured before the chat's own handler: with a pack selected, nothing typed here is ever sent to Chat.
  document.addEventListener('submit', event => {
    if (event.target !== composer || !select.value) return;
    event.preventDefault(); event.stopImmediatePropagation();
    if (fields) { fields.question = question.value.trim(); const box = card.querySelector('[data-field="question"]'); box.value = fields.question; changed(); box.focus(); } else review();
  }, true);
  window.addEventListener('maximus-mode', event => {
    // Entering or leaving Incognito starts clean: nothing pasted crosses between private and saved chats.
    const next = event?.detail?.incognito === true;
    if (next === privateNow) return;
    privateNow = next; ticket += 1; clearTimeout(timer); fields = preview = null; card.replaceChildren(); dataInput.value = ''; select.value = '';
    stateLine.textContent = ''; showMode();
  });
  for (const name of ['maximus-mode', 'maximus-session']) window.addEventListener(name, () => setTimeout(sync, 0));
  window.addEventListener('pagehide', () => { if (job) { release(job); job = null; } });
  sync();          // the chat may have opened before this script loaded
  loadPacks();
})();
