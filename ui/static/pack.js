/* Search-bar packs: choose Chat (the default) or a pack in the dropdown. In Chat this script does nothing. With a pack
   selected, the search bar never reaches the chat: pasted seed data is read by the daemon, shown on a review card with the
   exact text the personas would receive, and nothing starts from here on its own. The pack list comes from the daemon, so a
   new pack appears by itself. Everything is rendered with textContent only and nothing is stored in the browser. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const select = $('pack-select'), note = $('pack-note'), question = $('chat-input'), composer = $('composer');
  if (!select || !composer) return;
  const panel = $('pack-panel'), stateLine = $('pack-state'), entry = $('pack-entry'), dataInput = $('pack-data');
  const typeInput = $('pack-type'), card = $('pack-card');
  const CHAT_PLACEHOLDER = question.placeholder, MAX_BYTES = 64 * 1024, KINDS = {csv: 'CSV', json: 'JSON'};
  const token = () => document.querySelector('meta[name="maximus-token"]')?.content || '';
  let packs = [], fields = null, preview = null, ticket = 0, timer = null, privateNow = false;

  function node(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined && text !== null) item.textContent = String(text);
    if (className) item.className = className;
    return item;
  }
  function button(text, action) {
    const item = node('button', text); item.type = 'button'; item.addEventListener('click', action); return item;
  }
  function say(text, kind) { stateLine.textContent = text || ''; stateLine.dataset.kind = text && kind || ''; layout(); }
  async function api(method, url, body) {
    const response = await fetch(url, {method, headers: Object.assign({'X-Maximus-Token': token()}, body ? {'Content-Type': 'application/json'} : {}),
      body: body ? JSON.stringify(body) : undefined, cache: 'no-store', credentials: 'same-origin'});
    let data = null;
    try { data = await response.json(); } catch (_) { data = null; }
    if (!response.ok) {
      const error = new Error(response.status === 503 ? 'The Maximus service is not responding.'
        : data && typeof data.detail === 'string' ? data.detail : 'Maximus could not complete that.');
      error.status = response.status; throw error;
    }
    return data;
  }

  // ---- the dropdown
  function layout() {
    const on = Boolean(select.value);
    entry.hidden = !on || Boolean(fields); card.hidden = !on || !fields;
    panel.hidden = !on && !stateLine.textContent;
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

  // ---- reading what was pasted
  async function review() {
    const text = dataInput.value;
    if (!text.trim()) { say('Paste some CSV or JSON data first.', 'error'); dataInput.focus(); return; }
    const size = new TextEncoder().encode(text).length;
    if (size > MAX_BYTES) return say(`This input is ${Math.ceil(size / 1024)} KB. The limit is ${MAX_BYTES / 1024} KB. Nothing was removed from your text.`, 'error');
    const mine = ++ticket;
    say('Reading your data…');
    try {
      const body = await api('POST', '/api/packs/read', {text, input_type: typeInput.value, pack: select.value, question: question.value});
      if (mine !== ticket) return;
      say(''); openCard(body);
    } catch (error) { if (mine === ticket) say(error.message, 'error'); }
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
      labelled('Random seed (makes a run repeatable; it is not your data)', control('seed', fields.seed, value => { fields.seed = value; })));
    form.append(scroller, advanced);

    const check = node('div', null, 'lead-section'); check.id = 'pack-check'; check.setAttribute('aria-live', 'polite');
    const actions = node('div', null, 'lead-actions'); actions.id = 'pack-actions';
    actions.append(button('Back', closeCard));
    card.append(form, check, actions);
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
  function showPreview(body) {
    const box = $('pack-check'); box.replaceChildren(); mark(body.missing);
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
  function ready() {}

  // ---- wiring
  select.addEventListener('change', showMode);
  select.addEventListener('focus', () => { if (!packs.length) loadPacks(); });
  $('pack-review').addEventListener('click', review);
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
  loadPacks();
})();
