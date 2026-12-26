/* Search-bar packs: choose Chat (the default) or a pack in the dropdown. In Chat this script does nothing. With a pack
   selected, the search bar never reaches the chat: what is typed, pasted or attached is read by the daemon and shown as a
   short "Is this right?" list, one question at a time if something is missing. While the list is open, what is typed is a
   correction, a question about the list, or "undo"; the daemon only says what would change. Nothing runs until "Yes, run it" is pressed.
   The daemon works out from the typed words whether they ask for a vote, a What if or a suggested plan; the line above the list says
   which one it is, and one tap changes it (``tool`` is null for a vote).
   Everything technical, with the exact text the personas would receive, is under Details. The pack list comes from the daemon, so a
   new pack appears by itself. Persona quotes are shown here and never sent to Chat. Everything is rendered with textContent only and nothing is stored in the browser. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const select = $('pack-select'), note = $('pack-note'), question = $('chat-input'), composer = $('composer');
  if (!select || !composer) return;
  const panel = $('pack-panel'), stateLine = $('pack-state'), chip = $('pack-chip'), attachButton = $('pack-attach'), fileInput = $('pack-file');
  const card = $('pack-card'), runBox = $('pack-run'), progress = $('pack-progress'), cancelButton = $('pack-cancel');
  const resultBox = $('pack-result'), simpleBox = $('pack-simple'), savedBox = $('pack-saved'), savedList = $('pack-saved-list'), POLL_MS = 1000, SLOW_MS = 1200;
  const SEED_NOTE = 'At the current settings the seed does not change votes.';
  const CHAT_PLACEHOLDER = question.placeholder, MAX_BYTES = 5 * 1024 * 1024, KINDS = {text: 'Plain text', csv: 'Table', json: 'JSON'};
  const LONG_PASTE = 1500, LONG_LINES = 12, PASTED = 'Pasted text';
  const token = () => document.querySelector('meta[name="maximus-token"]')?.content || '';
  // The minutes are kept in step with core.pack_modes.MINUTES by a test.
  const MODES = {vote: {name: 'Vote', minutes: 40, does: 'run a vote. The 256 personas support or oppose one decision.'},
    what_if: {name: 'What if', minutes: 90, does: 'run a What if. The 256 personas vote twice on the same decision: once for now, once with your change.'},
    plan: {name: 'Suggest a plan', minutes: 35, does: 'suggest a plan. One persona writes it, and the other 255 say if they agree.'}};
  const BLANK = {what_if: () => ({mode: 'what_if', said: '', several: [], pick: '', changes: []}), plan: () => ({mode: 'plan', lead: '', question: ''})};
  let packs = [], fields = null, tool = null, kept = {}, preview = null, ticket = 0, timer = null, privateNow = false;
  let attached = null, source = '', reading = false, readText = '';          // the file or long paste beside the search bar
  let job = null, starting = false, savedCount = 0, savedTicket = 0;
  // While the list is open: what is crossed out, the steps "undo" takes back, and whether Details was used since the last step.
  let listed = false, marks = new Map(), steps = [], direct = false, asking = false;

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

  // ---- "In simple words": a few plain lines the daemon wrote from the calculated facts and the vote counts, above a card or a result
  function inSimpleWords(simple, id) {
    if (!simple) return [];
    const box = node('section', null, 'pack-simple'), name = node('h2', simple.title);
    box.id = id; name.id = `${id}-title`; box.setAttribute('aria-labelledby', name.id);
    box.append(name, ...simple.lines.map(line => node('p', line))); if (simple.end) box.append(node('p', simple.end, 'pack-simple-end'));
    return [box];
  }
  function emptyResult() { resultBox.replaceChildren(); simpleBox.replaceChildren(); }

  // ---- the dropdown
  function layout() {
    const on = Boolean(select.value);
    card.hidden = !on || !card.firstChild; attachButton.hidden = !on; chip.hidden = !on || !attached;
    runBox.hidden = !job; resultBox.hidden = !resultBox.firstChild; savedBox.hidden = !on || !card.hidden || !resultBox.hidden || !savedCount;
    panel.hidden = !stateLine.textContent && card.hidden && runBox.hidden && resultBox.hidden && savedBox.hidden;
    // The start cards and the monitor make room for a review or a result, and come back afterwards.
    document.querySelector('main').classList.toggle('pack-open', !card.hidden || !resultBox.hidden);
  }
  function showMode() {
    const pack = packs.find(item => item.id === select.value);
    note.textContent = pack ? `${pack.personas} personas` : '';
    const full = $('background-swarm');                       // a Chat setting: a pack never reads it
    full.closest('label').hidden = Boolean(select.value);
    if (select.value) full.checked = false;
    question.placeholder = !pack ? CHAT_PLACEHOLDER : listed ? 'Type a correction or a question…' : 'Paste data or add a file…';
    layout();
  }
  async function loadPacks() {
    try { packs = (await api('GET', '/api/packs')).packs || []; } catch (_) { return; }     // Chat stays available
    const chosen = select.value;
    select.replaceChildren(select.options[0], ...packs.map(pack => new Option(pack.label, pack.id)));
    select.value = packs.some(pack => pack.id === chosen) ? chosen : '';
    showMode();
  }

  // ---- a file or a very long paste sits beside the search bar as a chip
  function attach(name, file) {
    if (attached && (attached.name === PASTED || name === PASTED) && !confirm(`Replace ${attached.name === PASTED ? 'the pasted text' : `"${attached.name}"`} with ${name === PASTED ? 'the pasted text' : `"${name}"`}?`)) return;
    stop(); attached = {name, file}; chip.replaceChildren(node('span', name), node('small', size(file.size)));
    const remove = button('×', () => { stop(); detach(); question.focus(); }); remove.setAttribute('aria-label', `Remove ${name}`);
    chip.append(remove); say(''); question.focus();
  }
  // Another file, pack or chat: what is being read, or was read before, no longer fits and leaves the screen.
  function stop() { ticket += 1; reading = false; clear(); if (!job) say(''); }
  function detach() { attached = null; chip.replaceChildren(); layout(); }
  const size = bytes => bytes < 1024 ? `${bytes} bytes` : bytes < 1024 * 1024 ? `${Math.ceil(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  function takeFile(files) {
    if (!files.length) return;
    if (files.length > 1) return say('Choose one file at a time.', 'error');
    const [file] = files;
    if (file.size > MAX_BYTES) return say(`"${file.name}" is ${size(file.size)}. The limit is ${size(MAX_BYTES)}. Save only the part you need, or paste it.`, 'error');
    if (!file.size) return say(`"${file.name}" is empty.`, 'error');
    attach(file.name, file);
  }
  function encoded(file) {
    return new Promise((done, failed) => {
      const reader = new FileReader();
      reader.onload = () => done(reader.result.slice(reader.result.indexOf(',') + 1));
      reader.onerror = () => failed(new Error('This file could not be read. Attach it again.')); reader.readAsDataURL(file);
    });
  }

  // ---- reading what was typed, pasted or attached
  async function review(choice = '', mode = '') {
    if (reading || job || starting) return job ? say('A run is going. Wait for it to finish, or cancel it.', 'error') : undefined;
    const text = question.value.trim(), item = attached, pack = select.value;
    if (!text && !item) { say('Type or paste your data, or attach a file.', 'error'); return; }
    const mine = ++ticket;
    reading = true; readText = question.value; clear(); emptyResult(); say('Reading your data…');
    const slow = setTimeout(() => { if (mine === ticket) say('Reading your text. This can take up to a minute.'); }, SLOW_MS);
    try {
      const file = item ? {name: item.name.slice(-120), data: await encoded(item.file)} : null;
      const body = await api('POST', '/api/packs/input', Object.assign({pack, text, file, choice}, mode && {mode}));
      if (mine !== ticket || select.value !== pack) return;
      say('');
      if (body.choose?.modes) return ask({question: body.choose.question, hint: body.choose.hint, options: body.choose.modes.map(name => ({label: `${MODES[name].name} (about ${MODES[name].minutes} minutes)`, act: () => review(choice, name)}))});
      if (body.choose) return ask({question: body.choose.question, hint: body.choose.hint, options: body.choose.options.map(name => ({label: name, act: () => review(name, mode)}))});
      source = body.source; openCard(body);
    } catch (error) { if (mine === ticket) say(error.message, 'error'); }
    finally { clearTimeout(slow); if (mine === ticket) reading = false; }
  }

  // ---- the review: one short list, or one question
  const top = node('div', null, 'pack-top'), details = node('div', null, 'pack-details'), summed = node('div', null, 'pack-summed');
  details.id = 'pack-details';
  function write(text) { question.value = text; question.dispatchEvent(new Event('input')); }
  function clear() {
    if (listed) write(readText);                // the data comes back, so it can be read again or changed
    listed = direct = asking = false; marks = new Map(); steps = []; showMode();
    clearTimeout(timer); fields = tool = preview = null; kept = {}; top.replaceChildren(); details.replaceChildren(); details.hidden = true; card.replaceChildren(); layout();
  }
  function closeCard() { ticket += 1; clear(); say(''); question.focus(); }
  function openCard(body, keepOpen) {
    fields = body.fields; tool = body.tool || null; preview = null; details.replaceChildren(); buildCard(); details.hidden = !keepOpen;
    card.replaceChildren(summed, ...doing(), top, details); showPreview(body); layout(); panel.scrollTop = 0; heading()?.focus({preventScroll: true});
  }
  // What will run, in one sentence, with the other two one tap away. What was filled in for one of them is kept.
  const mode = () => tool?.mode || 'vote';
  function doing() {
    if (!fields) return [];
    const box = node('div', null, 'pack-doing'), line = node('p', 'Maximus will ', 'pack-hint'), choices = node('div', null, 'pack-modes');
    box.id = 'pack-mode'; choices.setAttribute('role', 'group'); choices.setAttribute('aria-label', 'What Maximus will do');
    line.append(node('strong', MODES[mode()].does.split('.')[0]), `.${MODES[mode()].does.split('.').slice(1).join('.')}`);
    for (const name of Object.keys(MODES)) {
      const item = button(MODES[name].name, () => turn(name)); item.append(' ', node('small', `${MODES[name].minutes} min`));
      item.dataset.mode = name; item.setAttribute('aria-pressed', String(name === mode())); choices.append(item);
    }
    box.append(line, choices); return [box];
  }
  async function turn(name) {
    if (name === mode() || starting || job) return;
    const now = mode(), had = tool;
    if (await apply([{field: 'tool', value: name === 'vote' ? null : kept[name] || BLANK[name]()}])) kept[now] = had;
  }
  const heading = () => top.querySelector('h3');
  function title(text) { const item = node('h3', text); item.tabIndex = -1; if (summed.firstChild) item.setAttribute('aria-describedby', 'pack-simple-card'); return item; }
  // One question: buttons to tap, and a box when the answer can be typed. Every button carries the changes it makes.
  function ask(item, quiet) {
    summed.replaceChildren(); top.replaceChildren(title(item.question));
    if (item.hint) top.append(node('p', item.hint, 'pack-hint'));
    const choices = node('div', null, 'pack-choices');
    (item.options || []).forEach(option => choices.append(button(option.label, option.act || (() => apply(option.edits)))));
    if (choices.firstChild) top.append(choices);
    if (item.typed) {
      const line = node('form', null, 'pack-answer'), input = node('input'), send = node('button', 'OK');
      input.type = 'text'; input.autocomplete = 'off'; input.placeholder = item.typed; input.value = item.value || ''; input.setAttribute('aria-label', item.question);
      send.type = 'submit'; line.append(input, send); top.append(line);
      line.addEventListener('submit', event => { event.preventDefault(); if (input.value.trim()) apply([{field: item.field, value: input.value.trim()}]); });
    }
    const foot = node('div', null, 'pack-foot'); foot.append(button(item.back ? 'Go back' : 'Start again', item.back || closeCard)); top.append(foot);
    if (!quiet) card.replaceChildren(summed, ...doing(), top, details);                // moving Details would take the cursor out of it
    layout();
    if (!quiet) { panel.scrollTop = 0; heading().focus(); }        // someone typing in Details keeps the cursor
  }
  // ``said`` is what a typed correction changes: the values to cross out and one line that says it.
  async function apply(edits, said) {
    const next = structuredClone({fields, tool});
    for (const edit of edits) {
      const path = edit.field.split('.'), root = path[0] === 'tool' ? next : next.fields, last = path.pop();
      path.reduce((place, part) => place[part], root)[last] = edit.value;
    }
    const crossed = new Map(marks);
    for (const {key, label, old, new: now} of said?.changes || []) {
      if (/^\d+:/.test(key)) crossed.delete(`use ${key.replace(/^\d+:/, '')}`);           // it is on the list again
      const first = crossed.has(key) ? crossed.get(key).old : old;          // several corrections still show what was read first
      if (first === now) crossed.delete(key); else crossed.set(key, {label, old: first, now});
      if (key.startsWith('use ')) for (const other of [...crossed.keys()]) if (other.replace(/^\d+:/, '') === key.slice(4)) crossed.delete(other);     // a figure that is left out has no other line
    }
    if (listed) steps.push({...structuredClone({fields, tool}), marks});
    const loaded = await load(next, crossed, said);
    if (!loaded && listed) steps.pop();
    return loaded;
  }
  async function load(next, crossed, said) {
    const before = preview;                                        // a refused answer leaves everything as it was
    const mine = ++ticket, open = !details.hidden; clearTimeout(timer); preview = null; card.querySelectorAll('.pack-top button, .pack-top input, .pack-modes button').forEach(item => { item.disabled = true; });
    try {
      const body = await api('POST', '/api/packs/preview', sent(next));
      if (mine !== ticket) return false;
      marks = crossed; direct = false; say(''); openCard(body, open);
      if (said) { say(said.note, 'answer'); question.focus(); }
      return true;
    } catch (error) {
      if (mine === ticket) { preview = before; say(error.message, 'error'); card.querySelectorAll('.pack-top button, .pack-top input, .pack-modes button').forEach(item => { item.disabled = false; }); ready(); }
      return false;
    }
  }

  const sent = state => Object.assign({fields: state.fields}, state.tool && {tool: state.tool});      // a vote sends what it always did

  // ---- a correction or a question typed while the list is open
  async function correct() {
    if (asking || starting || job) return;
    const text = question.value.trim(), at = ticket, before = fields;
    if (!text) return say('Type a correction, or press “Yes, run it”.', 'error');
    asking = true;
    try {
      const body = await api('POST', '/api/packs/correct', {...sent({fields, tool}), text});
      if (at !== ticket || before !== fields) { if (listed) say('The list changed while this was read. Send it again.', 'error'); return; }
      const done = () => { if (question.value.trim() === text) write(''); };
      if (body.kind === 'answer') { if (!body.again) done(); return say(body.text, 'answer'); }
      if (body.kind === 'change') { if (await apply(body.edits, body)) done(); return; }          // refused: the words stay in the bar
      done();
      if (body.kind === 'undo') {
        const last = steps.pop();
        if (!last) return say('There is nothing to undo.', 'answer');
        if (!await load(last, last.marks, {note: 'The last change was taken back.'})) steps.push(last);
        return;
      }
      say('');
      ask({question: body.question, hint: body.hint, back: () => { say(''); if (preview) { showReview(preview); question.focus(); } else changed(); },
        options: body.options.map(option => ({label: option.label, act: () => apply(option.edits, option)}))});
    } catch (error) { if (at === ticket) say(error.message, 'error'); }
    finally { asking = false; }
  }
  // Editing in Details is a step of its own for "undo", and what is edited there is no longer shown as crossed out.
  function touch(...keys) {
    if (!listed) return;
    if (!direct) steps.push({...structuredClone({fields, tool}), marks: new Map(marks)});
    direct = true; keys.forEach(key => marks.delete(key));
  }

  function line(name, value, was) { const item = node('li', `${name}: `); item.append(...swapped(value, was)); return item; }
  function swapped(value, was) {
    const now = node('strong', value);
    if (!was || was.old === value) return [now];
    if (!was.old) return [now, ' (added)'];
    return [node('span', 'was ', 'sr-only'), node('del', was.old), node('span', ', now', 'sr-only'), ' ', now];
  }
  function showReview(body) {
    summed.replaceChildren(...inSimpleWords(body.simple, 'pack-simple-card'));       // also after "Go back" from a question
    if (!listed) { listed = true; if (question.value === readText) write(''); showMode(); }        // from here the search bar takes corrections
    const left = new Map([...marks].filter(([key]) => mode() === 'what_if' || !key.startsWith('then:'))), facts = node('ul', null, 'pack-list');
    const crossed = key => { const was = left.get(key); left.delete(key); return was; };
    if (body.what_if) return showBoth(body, crossed, left);
    (body.plan ? ['statement'] : ['lead', 'question']).forEach(key => left.delete(key));
    facts.append(...body.plain.map(item => {
      const [, row, , at] = (item.field || '').split('.');
      return line(item.label, item.value, item.field && crossed(`${row}:${body.fields.metrics[at].name}`));
    }));
    const vote = body.plan ? asPlan(body, crossed) : node('p', 'The personas vote on: ', 'pack-fact'); if (!body.plan) vote.append(...swapped(body.fields.statement, crossed('statement')));
    left.forEach(was => facts.append(line(was.label, was.now, was)));        // a day in the middle, or a figure that was left out
    top.replaceChildren(title('Is this right?'));
    if (source) top.append(node('p', `From ${source}`, 'pack-hint'));
    top.append(facts, vote);
    if (body.fact) top.append(node('p', body.fact, 'pack-fact'));
    finishReview(body, body.plan ? 'Something wrong? Just type it, for example “the delay is 12 days” or “let the climate analyst lead”.' : 'Something wrong? Just type the correction.');
  }
  // A plan: the question, and the persona that writes it, with one tap for another one. Any persona can also be typed.
  function asPlan(body, crossed) {
    const box = node('div', null, 'pack-plan'), asked = node('p', 'The plan answers: ', 'pack-fact'), lead = node('p', 'Lead persona: ', 'pack-fact'), others = node('div', null, 'pack-modes');
    asked.append(...swapped(body.plan.question, crossed('question')));
    lead.append(...swapped(body.plan.lead.shown, crossed('lead')), node('span', ` It writes the plan. Chosen because ${body.plan.lead.why}.`));
    others.setAttribute('role', 'group'); others.setAttribute('aria-label', 'Another lead persona');
    others.append(...body.plan.others.map(item => button(`Use the ${item.label}`, () => apply([{field: 'tool.lead', value: item.id}]))));
    box.append(asked); if (body.fields.question) box.append(node('p', `It is also given your other question: “${body.fields.question}”`, 'pack-hint'));
    box.append(lead, others); return box;
  }
  function finishReview(body, hint) {
    const out = body.not_used.items.map(item => item.length > 60 ? `${item.slice(0, 57)}…` : item);
    if (body.not_used.note) top.append(node('p', body.not_used.note, 'pack-hint'));
    if (out.length) top.append(node('p', `Left out: ${out.slice(0, 2).join('; ')}${out.length > 2 ? `; and ${out.length - 2} more (see Details)` : ''}`, 'pack-hint'));
    if (body.warning) top.append(node('p', body.warning, 'lead-notice'));
    const actions = node('div', null, 'pack-choices'), run = button('Yes, run it', start); run.id = 'pack-start';
    const more = button('Details', () => { details.hidden = !details.hidden; more.setAttribute('aria-expanded', String(!details.hidden)); if (!details.hidden) details.scrollIntoView({block: 'nearest'}); });
    more.id = 'pack-more'; more.setAttribute('aria-expanded', String(!details.hidden)); more.setAttribute('aria-controls', 'pack-details');
    actions.append(run, more, button('Start again', closeCard));
    top.append(node('p', hint, 'pack-fact'), actions, node('p', `Takes about ${MODES[mode()].minutes} minutes. Stay in this chat until it finishes.`, 'pack-hint')); ready();
  }
  // A What if: the decision, then both halves side by side with the changed values marked, and the facts worked out for each.
  function showBoth(body, crossed, left) {
    const vote = node('p', 'Both times the personas vote on: ', 'pack-fact'); vote.append(...swapped(body.fields.statement, crossed('statement')));
    top.replaceChildren(title('Is this right?'));
    if (source) top.append(node('p', `From ${source}`, 'pack-hint'));
    top.append(vote, sideBySide(body.what_if.lines, item => {
      const [, row, , at] = item.field.split('.'), key = item.field && `${row}:${body.fields.metrics[at].name}`;
      return [key && crossed(key), key && crossed(`then:${key}`)];
    }));
    if (left.size) { const more = node('ul', null, 'pack-list'); left.forEach(was => more.append(line(was.label, was.now, was))); top.append(more); }
    top.append(halves(item => [factLines(item === 'now' ? body.facts : body.what_if.facts)]));
    finishReview(body, 'Something wrong? Just type it, for example “what if the delay is 12 days”.');
  }
  function sideBySide(lines, was = () => []) {
    const table = node('table', null, 'pack-two'), head = node('tr'), rows = node('tbody'), start = node('thead');
    for (const name of ['Figure', 'Now', 'What if']) { const cell = node('th', name); cell.scope = 'col'; head.append(cell); }
    head.firstChild.replaceChildren(node('span', 'Figure', 'sr-only'));
    for (const item of lines) {
      const row = node('tr'), name = node('th', item.label), now = node('td'), then = node('td'), [old, oldThen] = was(item);
      name.scope = 'row'; now.append(...swapped(item.now, old)); then.append(...swapped(item.then, oldThen));
      if (item.changed) { row.className = 'is-changed'; then.append(' ', node('small', 'changed')); }
      row.append(name, now, then); rows.append(row);
    }
    start.append(head); table.append(start, rows); return table;
  }
  function halves(fill) {
    const box = node('div', null, 'pack-halves');
    for (const [key, name] of [['now', 'Now'], ['what_if', 'What if']]) { const half = node('section'); half.append(node('h4', name), ...fill(key)); box.append(half); }
    return box;
  }
  function factLines(facts, none = 'No facts could be calculated.') {
    if (!facts.length) return node('p', none, 'pack-hint');
    const items = node('ul', null, 'pack-list'); facts.forEach(fact => items.append(node('li', fact.text))); return items;
  }

  // ---- Details: every field, the working and the exact text, closed until it is asked for
  function changed() {
    // Until the server has rebuilt the text from these exact fields, nothing can be started.
    preview = null; const mine = ++ticket; ready();
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try {
        const body = await api('POST', '/api/packs/preview', sent({fields, tool}));
        if (mine !== ticket) return;
        if (body.fields.metrics.length !== fields.metrics.length) return openCard(body, true);       // a What if can need one more figure
        tool = body.tool || null; showPreview(body, true);
      } catch (error) { if (mine === ticket) showProblem(error.message); }
    }, 250);
  }
  function control(name, value, set, options = {}) {
    const input = node(options.tag || 'input');
    if (!options.tag) { input.type = 'text'; input.spellcheck = false; }
    if (options.rows) input.rows = options.rows;
    input.value = value; input.autocomplete = 'off'; input.dataset.field = name;
    if (options.label) input.setAttribute('aria-label', options.label);
    input.addEventListener('input', () => {
      const [list, at, , index] = name.split('.');
      touch(...list === 'rows' ? [`${at}:${fields.metrics[index]?.name}`] : list === 'metrics' ? fields.rows.map((_, row) => `${row}:${fields.metrics[at].name}`) : [name.replace('tool.', '')]);
      set(input.value); changed();
    });
    return input;
  }
  function tick(label, value, set, key) {
    const input = node('input'); input.type = 'checkbox'; input.checked = value; input.autocomplete = 'off'; input.setAttribute('aria-label', label);
    input.addEventListener('change', () => { touch(key); set(input.checked); changed(); });
    return input;
  }
  function labelled(text, input, wide) { const item = node('label', text); if (wide) item.className = 'wide'; item.append(input); return item; }
  function buildCard() {
    const form = node('fieldset', null, 'lead-controls'), type = node('output', KINDS[fields.input_type] || fields.input_type);
    form.append(node('legend', 'The data, field by field'), labelled('Read as', type),
      labelled('Cutoff: ignore data after (optional)', control('cutoff', fields.cutoff, value => { fields.cutoff = value; })),
      labelled('Random seed (makes a run repeatable; it is not your data)', control('seed', fields.seed, value => { fields.seed = value; })),
      mode() === 'plan' ? labelled('Question the plan answers', control('tool.question', tool.question, value => { tool.question = value; }), true)
        : labelled('Personas will vote on', control('statement', fields.statement, value => { fields.statement = value; }), true),
      labelled(mode() === 'plan' ? 'My other question (optional)' : 'My question (optional)', control('question', fields.question, value => { fields.question = value; }), true),
      labelled('Note: other facts personas should know (optional)', control('brief', fields.brief, value => { fields.brief = value; }, {tag: 'textarea', rows: 3}), true));
    const group = (name, ...parts) => { const box = node('div', null, 'pack-row wide'); box.setAttribute('role', 'group'); box.setAttribute('aria-label', name); box.append(...parts); form.append(box); };
    const use = (text, label, value, set, key) => { const box = node('label', null, 'pack-use'); box.append(tick(label, value, set, key), node('span', text)); return box; };
    fields.metrics.forEach((metric, index) => group(`Metric ${index + 1}`, use('Use', `Use metric ${metric.name}`, metric.use, value => { metric.use = value; }, `use ${metric.name}`),
      labelled('Name', control(`metrics.${index}.name`, metric.name, value => { metric.name = value; }, {label: `Name of metric ${index + 1}`})),
      labelled('Unit', control(`metrics.${index}.unit`, metric.unit, value => { metric.unit = value; }, {label: `Unit of ${metric.name}`}))));
    fields.rows.forEach((row, at) => group(`Row ${at + 1}`, use(`Row ${at + 1}`, `Use row ${at + 1}`, row.use, value => { row.use = value; }, `row ${at}`),
      labelled('Timestamp', control(`rows.${at}.timestamp`, row.timestamp, value => { row.timestamp = value; }, {label: `Timestamp of row ${at + 1}`})),
      ...row.values.map((value, index) => labelled(fields.metrics[index].name,
        control(`rows.${at}.values.${index}`, value, text => { row.values[index] = text; }, {label: `${fields.metrics[index].name}, row ${at + 1}`})))));
    const check = node('div', null, 'lead-section'); check.id = 'pack-check';
    details.append(check, form, node('p', SEED_NOTE, 'lead-note'));
  }
  function list(items) { const box = node('ul', null, 'lead-list'); items.forEach(item => box.append(node('li', item))); return box; }
  function fold(title, content, open) { const box = node('details'); box.open = Boolean(open); box.append(node('summary', title), content); return box; }
  function mark(missing) {
    const wrong = new Set(missing.map(item => item.field));
    details.querySelectorAll('[data-field]').forEach(input => {
      if (wrong.has(input.dataset.field)) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid');
    });
  }
  function showProblem(message) { say(message, 'error'); summed.replaceChildren(); $('pack-check')?.replaceChildren(node('h4', 'Needs fixing'), list([message])); ready(); }
  const reasoned = fact => `${fact.formula}${fact.assumption ? ` · assumes ${fact.assumption}` : ''}`;
  function factList(body) {
    // Code did this arithmetic. Each result can be removed; editing an input recalculates it.
    const box = node('div', null, 'lead-section'), items = node('ul', null, 'lead-reasons pack-facts');
    const line = (fact, text, label, action) => {
      const item = node('li'), row = node('span', null, 'lead-actions'), control = button(label, action);
      control.setAttribute('aria-label', `${label}: ${fact.text}`); row.append(node('span', text), control);
      item.append(row, node('small', reasoned(fact))); items.append(item);
    };
    body.facts.forEach(fact => line(fact, fact.text, 'Remove', () => { touch(); fields.removed = [...(fields.removed || []), fact.id]; changed(); }));
    body.removed.forEach(fact => line(fact, `Removed: ${fact.text}`, 'Put back', () => { touch(); fields.removed = fields.removed.filter(id => id !== fact.id); changed(); }));
    box.append(node('h4', 'Calculated facts (done in code, not by the model)'), items);
    if (body.skipped.length) box.append(fold(`Not calculated (${body.skipped.length})`, list(body.skipped.map(item => `${item.item}: ${item.reason}`)), true));
    return box;
  }
  function showPreview(body, quiet) {
    if (stateLine.dataset.kind === 'error' && !details.hidden) say('');
    preview = body.missing.length ? null : body;
    if (preview) showReview(body); else ask(body.asking, quiet);
    const box = details.querySelector('#pack-check'); box.replaceChildren(); mark(body.missing);
    if (body.facts.length || body.removed.length || body.skipped.length) box.append(factList(body));
    if (body.missing.length) box.append(node('h4', 'Missing or unclear'), list(body.missing.map(item => item.message)));
    else {
      box.append(node('h4', body.plan ? 'What the lead persona and the reviewers are given' : body.what_if ? 'What the personas vote on, Now' : 'What the personas vote on'), node('pre', body.text, 'pack-text'), ...(body.what_if ? [node('h4', 'What the personas vote on, What if'), node('pre', body.what_if.text, 'pack-text')] : []),
        node('p', `${body.bytes} of ${body.limit} bytes. All ${body.pack.personas} personas get all of it${body.plan ? '' : ', with labels such as D1 and F1 added'}. A dated row shows only its date when no two rows share one.`, 'lead-note'),
        fold(`Used (${body.used.length})`, list(body.used)));
    }
    const out = body.left_out.map(item => `${item.item}: ${item.reason}`);
    box.append(out.length ? fold(`Left out (${out.length})`, list(out), true) : node('p', 'Nothing was left out.', 'lead-note'));
    if (preview) {
      const example = node('div'); example.append(node('p', body.plan ? 'This is the full message for the lead persona. The reviewers get the same data with the finished plan and their own role.'
        : 'This is the full message for the first persona. The others get the same text with their own role, mandate, priority and focus.', 'lead-note'), node('pre', body.example, 'pack-text'));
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
    if (asking) return say('Your correction is still being read. Press “Yes, run it” again.', 'error');
    if (listed && question.value.trim()) return say('You typed something that was not sent. Press Send, or empty the bar, and then run.', 'error');
    const approved = preview, asked = structuredClone({fields, tool}), file = attached;
    starting = runBox.dataset.starting = true; ready();       // the chat script warns before this chat is left
    try {
      if (!currentSession()) await newChat();
      const place = here();
      if (!place.session) throw new Error('Start a chat first, then press Run again.');
      const body = await api('POST', '/api/packs/runs', {session_id: place.session, incognito: place.private, ...sent(asked),
        text_sha256: approved.text_sha256, pack_sha256: approved.pack.sha256});
      const item = {...place, id: body.id, ...asked, mode: asked.tool?.mode || 'vote', total: approved.pack.personas, misses: 0};
      if (currentSession() !== place.session) { release(item); return; }      // the chat was left while this was starting
      job = item; clear(); emptyResult();
      if (attached === file) detach();                             // anything added since then was not a part of this run
      if (question.value === readText) { question.value = ''; question.style.height = 'auto'; }
      if (!question.value && !attached) select.value = '';
      progress.textContent = item.mode === 'plan' ? 'Starting: the plan is written first' : `Starting: 0 of ${item.total} personas`; stateLine.textContent = ''; showMode();
      poll(item);
    } catch (error) { say(error.message, 'error'); }
    finally { starting = false; delete runBox.dataset.starting; ready(); }
  }
  const STAGES = {drafting: 'Step 1 of 2: the lead persona is writing the plan', reviewing: 'Step 2 of 2, reviews: ', now: 'Vote 1 of 2, Now: ', what_if: 'Vote 2 of 2, What if: '};
  async function poll(item) {
    if (job !== item) return;
    try {
      const body = await api('GET', `/api/packs/runs/${item.id}?${owner(item)}`);
      if (job !== item) return;
      item.misses = 0;
      if (body.state === 'queued') progress.textContent = 'Waiting for a background slot';
      else if (body.state === 'running') progress.textContent = (STAGES[body.progress.stage] || '') + (body.progress.stage === 'drafting' ? '' : `${body.progress.completed} of ${body.progress.total} personas have answered` + (body.progress.failed ? `, ${body.progress.failed} could not` : ''));
      else return finish(item, body.state, body.simple);
    } catch (error) {
      if (job !== item) return;
      // A long run survives a brief hiccup; a run the service no longer knows is over.
      if (error.status === 404 || ++item.misses > 10) return ended(item, error.status === 404 ? 'The run stopped because the Maximus service restarted.' : error.message);
    }
    setTimeout(() => poll(item), POLL_MS);
  }
  function ended(item, message, simple) {
    job = null; stateLine.textContent = message; stateLine.dataset.kind = 'error'; select.value = ''; showMode();
    emptyResult(); simpleBox.append(...inSimpleWords(simple, 'pack-simple-result')); const actions = node('div', null, 'pack-choices');
    actions.append(button('Back to review', () => reopen(item)), button('Close', closeResult)); resultBox.append(actions); layout();
  }
  async function finish(item, state, simple) {
    if (state === 'cancelled' && item.mode !== 'what_if') return ended(item, 'Cancelled. Nothing was saved or sent to Chat.', simple);
    if (state === 'failed' && item.mode !== 'plan') return ended(item, 'The run failed: no persona gave an answer. Check that Ollama is running, then try again.', simple);
    let body;
    try { body = await api('GET', `/api/packs/runs/${item.id}/result?${owner(item)}`); }
    catch (error) { if (job === item) ended(item, error.message); return; }
    if (job !== item) return;
    if (state === 'failed') return ended(item, `No plan: ${body.result?.reason || 'the run stopped'}. Check that Ollama is running, then try again.`, simple);
    if (!body.result) return ended(item, 'Cancelled. Nothing was saved or sent to Chat.', simple);       // a What if keeps a half that finished
    job = null; select.value = ''; stateLine.textContent = ''; showMode(); showResult(body.result, false);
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
  function closeResult() { emptyResult(); stateLine.textContent = ''; layout(); question.focus(); }
  function showResult(doc, replayed) {
    emptyResult(); simpleBox.append(...inSimpleWords(doc.simple, 'pack-simple-result'));
    if (doc.mode) return SHOW[doc.mode](doc, replayed);
    const verdict = node('p', `${RESULTS[doc.result]}: “${doc.fields.statement}”`, 'lead-verdict'); verdict.dataset.position = doc.result;
    const facts = node('dl', null, 'calibration-facts');
    const votes = ['support', 'oppose', 'uncertain'];
    const [bar, tally] = counted(doc.votes, votes);
    for (const [key, value] of [['Weighted scores', votes.map(name => `${doc.scores[name]} ${name}`).join(' · ')],
      ['Answered', `${doc.answered} of ${doc.personas}` + (doc.invalid ? `, ${doc.invalid} gave no usable answer` : '') + (doc.unavailable ? `, ${doc.unavailable} could not be reached` : '')],
      ['Random seed', `${doc.seed}. ${SEED_NOTE}`], ['Pack version', doc.pack.sha256.slice(0, 12)], ['Model', doc.model], ['Run time', minutes(doc.elapsed_seconds)]])
      facts.append(node('dt', key), node('dd', value));
    const status = stored(doc, replayed);
    // First the facts, because code did them; the votes are a model's. Everything technical waits in Details.
    resultBox.append(node('h3', `Result: ${doc.pack.name}`), workedOut(doc), verdict, bar, tally,
      node('p', 'Simulated votes from local personas. This is not a decision, and no action was taken. '
        + 'All personas use one local model. Votes can change with wording.', 'lead-notice'), node('p', status, 'pack-hint'));
    const quotes = node('div', null, 'lead-section pack-quotes');
    for (const name of votes) {
      const said = doc.quotes.filter(item => item.position === name); if (!said.length) continue;
      const list = node('ul', null, 'lead-reasons');
      said.forEach(item => { const line = node('li'); line.append(node('span', item.text), node('small', `${item.role} · ${item.focus} · confidence ${item.confidence}`)); list.append(line); });
      quotes.append(fold(`${name[0].toUpperCase() + name.slice(1)} (${said.length})`, list));
    }
    resultBox.append(fold('What the personas said (shown here only, never sent to Chat)', quotes));
    const technical = node('div', null, 'lead-section');
    technical.append(facts, node('h4', 'What the personas voted on'), node('pre', doc.text, 'pack-text'));
    if (doc.left_out.length) technical.append(node('h4', `Left out (${doc.left_out.length})`), list(doc.left_out.map(item => `${item.item}: ${item.reason}`)));
    technical.append(node('p', (doc.run_id ? 'Replay always shows this saved result. Deleted with this chat, including automatic cleanup after 30 idle days. ' : '')
      + 'Run again asks all the personas again with the same data. Even with the same random seed, the local model can give a slightly different result.', 'lead-note'));
    resultBox.append(fold('Details', technical));
    endResult(doc);
  }
  function endResult(doc) {
    const actions = node('div', null, 'pack-choices');
    if (doc.run_id) actions.append(button('Replay', () => replay(doc.run_id)));
    actions.append(button('Run again', () => reopen(doc, doc.pack.sha256)), button('Close', closeResult));
    if (doc.run_id) actions.append(button('Delete', () => remove(doc.run_id)));
    resultBox.append(actions);
    layout(); panel.scrollTop = 0;
  }
  const VOTES = ['support', 'oppose', 'uncertain'];
  function counted(votes, names) {
    const bar = node('div', null, 'pack-bar'); bar.setAttribute('aria-hidden', 'true');        // the numbers are the text below
    names.forEach(name => { const part = node('span'); part.dataset.position = name; part.style.flexGrow = votes[name]; bar.append(part); });
    return [bar, node('p', names.map(name => `${votes[name]} ${name}`).join(' · '), 'pack-tally')];
  }
  function stored(doc, replayed) {
    return replayed ? `Saved result from ${when(doc.created)}. No persona was run again.`
      : doc.run_id ? 'Saved with this chat.' : doc.status !== 'complete' ? 'Some personas could not be reached, so this result was not saved or sent to Chat.'
        : privateMode() ? 'Incognito: this result is not saved.' : 'This result could not be saved, so it cannot be replayed later.';
  }
  const minutes = seconds => `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
  const NOTICE = 'Simulated votes from local personas. This is not a decision, and no action was taken. All personas use one local model. Votes can change with wording.';
  function showWhatIf(doc, replayed) {
    const finished = name => doc.finished.includes(name), half = {now: doc.now, what_if: doc.then};
    resultBox.append(node('h3', `What if: ${doc.pack.name}`), node('p', `The decision: “${doc.fields.statement}”`, 'pack-fact'),
      node('p', `What changed: ${doc.changes.map(item => `${item.label}: ${item.now} → ${item.then}`).join('; ')}`, 'pack-fact'));
    const verdict = node('p', null, 'lead-verdict'), compared = doc.compare;
    if (compared) verdict.textContent = `${compared.switched} of ${compared.answered_both} personas changed their vote.`;
    else {
      const [one] = doc.finished;
      verdict.textContent = one ? `Only the ${one === 'now' ? 'Now' : 'What if'} half finished${doc.stopped ? ' before you cancelled' : ''}, so nothing is compared.` : 'Neither half finished, so nothing is compared.';
      verdict.dataset.position = 'tie';
    }
    resultBox.append(verdict, halves(name => !half[name] ? [node('p', doc.stopped ? 'Cancelled. No votes are shown.' : 'Not run.', 'pack-hint')]
      : !finished(name) ? [node('p', 'Not finished: some personas could not be reached. No votes are shown.', 'pack-hint')]
        : [node('p', RESULTS[half[name].result], 'pack-fact'), ...counted(half[name].votes, VOTES), factLines(half[name].facts)]));
    if (compared?.moves.length) {
      const why = node('div', null, 'lead-section'); why.append(node('h4', 'Who changed, and why (their words in the What if)'));
      for (const move of compared.moves) {
        const reasons = node('ul', null, 'lead-reasons');
        move.reasons.forEach(item => { const line = node('li'); line.append(node('span', item.text), node('small', `${item.count} ${item.count === 1 ? 'persona' : 'personas'} · ${item.roles.join(', ')}`)); reasons.append(line); });
        why.append(node('p', `${move.count} from ${move.from} to ${move.to}`, 'pack-fact'), reasons);
        if (move.more) why.append(node('p', `and ${move.more} other ${move.more === 1 ? 'reason' : 'reasons'}`, 'pack-hint'));
      }
      resultBox.append(why);
    }
    resultBox.append(node('p', NOTICE, 'lead-notice'), node('p', compared ? stored(doc, replayed) : 'This result was not saved or sent to Chat.', 'pack-hint'));
    const technical = node('div', null, 'lead-section'), facts = node('dl', null, 'calibration-facts');
    technical.append(sideBySide(doc.lines), facts);
    for (const [key, value] of [...doc.finished.map(name => [`Weighted scores, ${name === 'now' ? 'Now' : 'What if'}`, VOTES.map(vote => `${half[name].scores[vote]} ${vote}`).join(' · ')]),
      ...doc.finished.map(name => [`Answered, ${name === 'now' ? 'Now' : 'What if'}`, `${half[name].answered} of ${half[name].personas}`]),
      ['Random seed', `${doc.seed}, the same for both`], ['Pack version', doc.pack.sha256.slice(0, 12)], ['Model', doc.now.model], ['Run time', minutes(doc.elapsed_seconds)]]) facts.append(node('dt', key), node('dd', value));
    for (const name of doc.finished) technical.append(node('h4', `What the personas voted on, ${name === 'now' ? 'Now' : 'What if'}`), node('pre', half[name].text, 'pack-text'));
    if (doc.now.left_out.length) technical.append(node('h4', `Left out (${doc.now.left_out.length})`), list(doc.now.left_out.map(item => `${item.item}: ${item.reason}`)));
    resultBox.append(fold('Details', technical));
    endResult(doc);
  }
  // The plan's own words, cut after each sentence, with what the number check says under the sentence it is about.
  const NOTES = {wrong: note => ` “${note.number}”. The facts: ${note.facts.join(' ')}`, unknown: note => ` “${note.number}”.`, unchecked: note => ` “${note.number}”. What it stands for is not certain.`};
  function noted(words, pieces) {
    const box = document.createDocumentFragment(), said = pieces || [{text: words, notes: []}];
    let open = null;
    for (const {text, notes} of said) {
      if (!open || notes.length) box.append(open = node('p', '', 'pack-said'));       // a sentence with a note stands alone, so the note can only mean it
      open.append(text);
      if (notes.length) open = null;
      notes.forEach(note => { const line = node('p', null, 'pack-warn'); line.dataset.kind = note.kind; line.append(node('strong', `${note.say}:`), NOTES[note.kind](note)); box.append(line); });
    }
    return box;
  }
  function topLine(check) {
    if (!check?.line) return [];
    const line = node('p', check.line, 'pack-warn pack-warn-top'), kinds = [check.summary, ...check.actions, ...check.risks].flat().flatMap(piece => piece.notes.map(note => note.kind));
    line.dataset.kind = ['wrong', 'unknown', 'unchecked'].find(kind => kinds.includes(kind));
    return [line];
  }
  const notedList = (texts, checks) => { const items = node('ul', null, 'lead-list'); texts.forEach((words, at) => { const item = node('li'); item.append(noted(words, checks?.[at])); items.append(item); }); return items; };
  function showPlan(doc, replayed) {
    const section = (name, items) => { const box = node('div', null, 'lead-section'); box.append(node('h4', name), items); return box; };
    const names = {support: 'agree', oppose: 'disagree', uncertain: 'not sure'}, votes = {support: doc.votes.agree, oppose: doc.votes.disagree, uncertain: doc.votes.unsure};
    const verdict = node('p', `${votes.support} of ${doc.reviewers} personas agree with this plan, and ${votes.oppose} disagree.`, 'lead-verdict'), [bar] = counted(votes, VOTES);
    verdict.dataset.position = !doc.enough || votes.support === votes.oppose ? 'tie' : votes.support > votes.oppose ? 'support' : 'oppose';
    resultBox.append(node('h3', `Suggested plan: ${doc.pack.name}`), node('p', `Your question: “${doc.tool.question}”`, 'pack-fact'), node('p', doc.warning, 'lead-notice'),
      ...topLine(doc.check), workedOut(doc),
      section(`The plan, by the ${doc.lead.shown}`, noted(doc.plan.summary, doc.check?.summary)), section('What to do', notedList(doc.plan.actions, doc.check?.actions)));
    if (doc.plan.risks.length) resultBox.append(section('Risks it names', notedList(doc.plan.risks, doc.check?.risks)));
    resultBox.append(verdict, bar, node('p', VOTES.map(name => `${votes[name]} ${names[name]}`).join(' · ') + (doc.invalid ? ` · ${doc.invalid} no usable answer` : '') + (doc.unavailable ? ` · ${doc.unavailable} could not be reached` : ''), 'pack-tally'));
    if (!doc.enough) resultBox.append(node('p', `Fewer than ${doc.quorum} personas gave a clear answer, so this says little.`, 'pack-hint'));
    const against = node('ul', null, 'lead-reasons');
    doc.objections.forEach(item => { const line = node('li'); line.append(node('span', item.text), node('small', `${item.count} ${item.count === 1 ? 'persona' : 'personas'} · ${item.roles.join(', ')}`)); against.append(line); });
    resultBox.append(section('Strongest objections', doc.objections.length ? against : node('p', 'No persona objected.', 'pack-hint')),
      node('p', 'A simulated plan and simulated reviews from local personas. This is not a decision, and no action was taken. All personas use one local model.', 'lead-notice'), node('p', stored(doc, replayed), 'pack-hint'));
    const technical = node('div', null, 'lead-section'), facts = node('dl', null, 'calibration-facts');
    for (const [key, value] of [['Lead persona', `${doc.lead.id}, chosen because ${doc.lead.why}`], ['Weighted agreement', doc.weighted === null ? 'n/a' : `${(100 * doc.weighted).toFixed(1)}%`],
      ['Random seed', doc.seed], ['Pack version', doc.pack.sha256.slice(0, 12)], ['Model', doc.model], ['Run time', minutes(doc.elapsed_seconds)]]) facts.append(node('dt', key), node('dd', value));
    technical.append(facts, node('h4', 'What the personas were given'), node('pre', doc.text, 'pack-text'));
    if (doc.left_out.length) technical.append(node('h4', `Left out (${doc.left_out.length})`), list(doc.left_out.map(item => `${item.item}: ${item.reason}`)));
    resultBox.append(fold('Details', technical));
    endResult(doc);
  }
  const SHOW = {what_if: showWhatIf, plan: showPlan};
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
    const mine = ++ticket, {fields: was} = saved;
    try {
      const body = await api('POST', '/api/packs/preview', sent(saved));
      if (mine !== ticket) return;
      emptyResult(); select.value = body.fields.pack; stateLine.textContent = ''; source = readText = ''; showMode(); openCard(body);
      if (!was.removed && body.facts.length) say('This run was made before calculated facts existed, so the text now includes them.', 'error');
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
      runs.forEach(run => savedList.append(button(`${run.mode ? `${MODES[run.mode].name} · ` : ''}${run.pack} · ${when(run.created)} · ${run.result} · ${run.statement}`, () => replay(run.run_id))));
      savedCount = runs.length;
    } catch (_) { /* the list is optional; packs still work */ }
    layout();
  }
  function sync() {
    // Leaving the chat ends its run, and its result leaves the screen.
    if (job && job.session !== currentSession()) { release(job); job = null; stateLine.textContent = ''; }
    if (shownIn !== currentSession()) { shownIn = currentSession(); if (!job) emptyResult(); loadSaved(); }
    layout();
  }
  let shownIn = null;

  // ---- wiring
  select.addEventListener('change', () => {
    const open = reading || card.firstChild; if (open) stop();
    if (open && select.value) say('Press Send to read it with this pack.');
    showMode(); loadSaved();
  });
  cancelButton.addEventListener('click', cancel);
  select.addEventListener('focus', () => { if (!packs.length) loadPacks(); });
  attachButton.addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', event => { takeFile([...event.target.files]); event.target.value = ''; });
  question.addEventListener('paste', event => {
    if (!select.value) return;
    const files = [...event.clipboardData?.files || []], text = event.clipboardData?.getData('text/plain') || '';
    if (files.length && !text) { event.preventDefault(); takeFile(files); return; }
    if (text.length < LONG_PASTE && text.split('\n').length <= LONG_LINES) return;
    event.preventDefault(); attach(PASTED, new Blob([text]));
  });
  // With a pack selected a dropped file is attached; otherwise the browser would leave the page to open it.
  for (const type of ['dragover', 'drop']) window.addEventListener(type, event => {
    if (!select.value || !event.dataTransfer?.types.includes('Files')) return;
    event.preventDefault();
    if (type === 'drop') takeFile([...event.dataTransfer.files]);
  });
  // Captured before the chat's own handler: with a pack selected, nothing typed here is ever sent to Chat.
  document.addEventListener('submit', event => {
    if (event.target !== composer || !select.value) return;
    event.preventDefault(); event.stopImmediatePropagation();
    if (listed && fields) correct(); else review();
  }, true);
  window.addEventListener('maximus-mode', event => {
    // Entering or leaving Incognito starts clean: nothing pasted crosses between private and saved chats.
    const next = event?.detail?.incognito === true;
    if (next === privateNow) return;
    privateNow = next; ticket += 1; clear(); detach(); question.value = ''; select.value = '';
    stateLine.textContent = ''; showMode();
  });
  for (const name of ['maximus-mode', 'maximus-session']) window.addEventListener(name, () => setTimeout(sync, 0));
  window.addEventListener('pagehide', () => { if (job) { release(job); job = null; } });
  sync();          // the chat may have opened before this script loaded
  loadPacks();
})();
