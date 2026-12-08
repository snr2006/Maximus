/* Lead Persona simulation: choose a pack and one persona as the lead, write a brief, and run it in the background. The lead
   drafts a proposal; the other 255 personas of the same pack review that exact proposal, each on its own.
   Every number on screen is a string the daemon formatted; nothing is computed here. Server text is rendered with
   textContent only and nothing is stored in the browser. A session or mode change cancels any run, clears the panel and
   makes late responses harmless; a newer run supersedes an older one on the server as well. */
(() => {
  'use strict';
  const drawer = document.getElementById('lead-drawer');
  if (!drawer) return;
  const $ = id => document.getElementById(id);
  const stateLine = $('lead-state'), form = $('lead-form'), controls = $('lead-controls'), packInput = $('lead-pack');
  const search = $('lead-search'), listbox = $('lead-options'), chosen = $('lead-selected'), briefInput = $('lead-brief');
  const seedInput = $('lead-seed'), runButton = $('lead-run'), cancelButton = $('lead-cancel'), progress = $('lead-progress');
  const result = $('lead-result'), proposalBox = $('lead-proposal'), consensusBox = $('lead-consensus');
  const dissentBox = $('lead-dissent'), participationBox = $('lead-participation'), detailsBox = $('lead-details');
  const MAX_BODY = 1024 * 1024, POLL_MS = 700, MAX_OPTIONS = 40, REVIEWERS = 255, MAX_BRIEF = 2000;
  const PACKS = [['finance', 'Finance'], ['defense', 'Defense'], ['supply_chain', 'Supply chain']];
  const EXAMPLE = 'Our supplier’s delivery slipped from 5 days to 12 days. Propose a response that keeps the next shipment on schedule.';
  const STAGES = {queued: 'Queued: waiting for a background slot', drafting: 'Drafting the proposal', reviewing: 'Reviewing'};
  let generation = 0, privateFlag = false, active = true, syncTimer = null, sessionId = null, sessionPrivate = false;
  let jobId = null, poller = null, controller = null, cancelling = false, runLead = null;
  let personas = [], catalogPack = null, catalogTicket = 0, loading = null, lead = null, matches = [], activeIndex = -1;
  const catalogs = new Map();                      // pack -> persona list, in page memory only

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
  const packName = id => (PACKS.find(item => item[0] === id) || [id, id])[1];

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
  const base = () => '/api/lead/simulations';
  const owner = () => `session_id=${encodeURIComponent(sessionId)}&incognito=${sessionPrivate ? 'true' : 'false'}`;

  // ---- persona picker: a keyboard-accessible combobox over the pack's 256 personas
  function closeList() {
    listbox.hidden = true; listbox.replaceChildren(); search.setAttribute('aria-expanded', 'false');
    search.removeAttribute('aria-activedescendant'); activeIndex = -1; matches = [];
  }
  function describe(persona) { return `${persona.id} · ${persona.role} · ${persona.focus}`; }
  function showSelected() {
    chosen.textContent = lead ? 'Lead: ' + describe(lead) : 'No lead selected.';
    chosen.dataset.selected = lead ? 'true' : 'false';
  }
  function choose(persona) {
    lead = persona; search.value = persona.id; closeList(); showSelected();
  }
  function setActive(index) {
    const options = listbox.querySelectorAll('[role="option"]');
    if (!options.length) return;
    activeIndex = (index + options.length) % options.length;
    options.forEach((option, position) => option.setAttribute('aria-selected', position === activeIndex ? 'true' : 'false'));
    search.setAttribute('aria-activedescendant', options[activeIndex].id);
    options[activeIndex].scrollIntoView({block: 'nearest'});
  }
  function filter() {
    if (!personas.length) { closeList(); return; }
    const terms = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const all = personas.filter(persona => { const text = `${persona.id} ${persona.role} ${persona.focus}`.toLowerCase(); return terms.every(term => text.includes(term)); });
    matches = all.slice(0, MAX_OPTIONS);
    listbox.replaceChildren();
    if (!matches.length) {
      const empty = node('li', 'No persona matches. Try a role such as “risk” or a focus such as “lead-time”.', 'lead-empty');
      empty.setAttribute('role', 'presentation'); listbox.append(empty);
    }
    matches.forEach((persona, index) => {
      const option = node('li', null, 'lead-option');
      option.id = 'lead-option-' + persona.id; option.setAttribute('role', 'option'); option.setAttribute('aria-selected', 'false');
      option.dataset.persona = persona.id;
      option.append(node('strong', persona.id), node('span', persona.role, 'lead-role'), node('span', persona.focus, 'lead-focus'));
      option.addEventListener('mousedown', event => { event.preventDefault(); choose(persona); });
      option.addEventListener('mousemove', () => { if (activeIndex !== index) setActive(index); });
      listbox.append(option);
    });
    if (all.length > matches.length) {
      const more = node('li', `Showing ${matches.length} of ${all.length} matches. Keep typing to narrow the list.`, 'lead-empty');
      more.setAttribute('role', 'presentation'); listbox.append(more);
    }
    listbox.hidden = false; search.setAttribute('aria-expanded', 'true'); activeIndex = -1; search.removeAttribute('aria-activedescendant');
  }
  async function loadCatalog() {
    const pack = packInput.value;
    if (catalogs.has(pack)) { catalogTicket += 1; loading = null; personas = catalogs.get(pack); catalogPack = pack; return; }
    if (!sessionId || loading === pack) return;     // one request per pack; the pending one filters when it lands
    const ticket = ++catalogTicket;
    loading = pack; personas = []; catalogPack = null;
    say(`Loading the ${packName(pack)} personas…`);
    try {
      const body = await api('GET', `/api/lead/personas?pack=${encodeURIComponent(pack)}&${owner()}`);
      if (ticket !== catalogTicket || pack !== packInput.value) return;
      catalogs.set(pack, body.personas); personas = body.personas; catalogPack = pack;
      if (stateLine.textContent.startsWith('Loading')) say('');
      if (document.activeElement === search) filter();
    } catch (error) {
      if (ticket === catalogTicket) say(error.status === 503 ? 'The Maximus service is not responding.' : 'The persona list could not be loaded.', 'error');
    } finally {
      if (ticket === catalogTicket) loading = null;
    }
  }
  search.addEventListener('input', () => {
    if (lead && search.value.trim() !== lead.id) { lead = null; showSelected(); }
    filter();
  });
  search.addEventListener('focus', () => { if (catalogPack !== packInput.value) loadCatalog(); else filter(); });
  search.addEventListener('blur', () => closeList());
  search.addEventListener('keydown', event => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (listbox.hidden) filter();
      setActive(activeIndex < 0 ? (event.key === 'ArrowDown' ? 0 : -1) : activeIndex + (event.key === 'ArrowDown' ? 1 : -1));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      if (!listbox.hidden && activeIndex >= 0 && matches[activeIndex]) choose(matches[activeIndex]);
      else if (!listbox.hidden && matches.length === 1) choose(matches[0]);
    } else if (event.key === 'Escape') {
      if (!listbox.hidden) { event.preventDefault(); event.stopPropagation(); closeList(); }
    } else if (event.key === 'Tab') closeList();
  });
  packInput.addEventListener('change', () => {
    // A lead belongs to exactly one pack: switching packs clears the selection.
    lead = null; search.value = ''; showSelected(); closeList(); loadCatalog();
  });

  // ---- lifecycle
  function stopPolling() { clearTimeout(poller); poller = null; }
  function clearView() {
    for (const box of [proposalBox, consensusBox, dissentBox, participationBox, detailsBox]) box.replaceChildren();
    result.hidden = true; progress.textContent = '';
  }
  function discard() {
    // Fire-and-forget: this session's running job is cancelled, a finished one released from daemon memory.
    if (jobId && sessionId) {
      fetch(`${base()}/${jobId}?${owner()}`, {method: 'DELETE', headers: {'X-Maximus-Token': token()}, keepalive: true, credentials: 'same-origin'}).catch(() => {});
    }
    jobId = null;
  }
  function idle() { runButton.disabled = !sessionId; cancelButton.hidden = true; cancelling = false; }
  function reset(keepSay) {
    generation += 1; stopPolling(); controller?.abort(); controller = null;
    discard(); clearView(); idle();
    if (!keepSay) say('');
  }
  function sync() {
    const next = currentSession(), nextPrivate = privateMode();
    if (next === sessionId && nextPrivate === sessionPrivate) return;
    reset();
    sessionId = next; sessionPrivate = nextPrivate;
    controls.disabled = !sessionId; runButton.disabled = !sessionId;
    drawer.dataset.panel = sessionId ? 'ready' : 'nosession';
    if (!sessionId) say('Start or open a chat to run a simulation.');
    else if (nextPrivate) say('Incognito: the simulation and its replay stay in memory only.');
    if (sessionId && drawer.open && catalogPack !== packInput.value) loadCatalog();
  }
  const schedule = () => { clearTimeout(syncTimer); syncTimer = setTimeout(sync, 0); };

  function readRequest() {
    if (!lead) throw new Error('Choose a lead persona from the list first.');
    if (lead.id && catalogPack !== packInput.value) throw new Error('Choose a lead persona from the selected pack.');
    const brief = briefInput.value.trim();
    if (!brief) throw new Error('Write a brief for the lead persona.');
    if (brief.length > MAX_BRIEF) throw new Error(`The brief can be at most ${MAX_BRIEF} characters.`);
    const seedText = seedInput.value.trim() || '7';
    if (!/^\d{1,19}$/.test(seedText) || !Number.isSafeInteger(Number(seedText))) throw new Error('The seed must be a whole number from 0.');
    return {pack: packInput.value, lead_id: lead.id, brief, seed: Number(seedText)};
  }

  async function run() {
    if (!sessionId) return say('Start or open a chat to run a simulation.', 'error');
    let request;
    try { request = readRequest(); } catch (error) { drawer.dataset.panel = 'error'; return say(error.message, 'error'); }
    reset(true);
    const ticket = generation, ownerSession = sessionId, ownerPrivate = sessionPrivate;
    controller = new AbortController(); runLead = request.lead_id;
    // Progress is visible before the daemon has even answered.
    runButton.disabled = true; cancelButton.hidden = false; drawer.dataset.panel = 'queued';
    say(`Submitted: ${request.lead_id} drafts a proposal, then ${REVIEWERS} ${packName(request.pack)} personas review it.`);
    progress.textContent = STAGES.queued;
    try {
      const job = await api('POST', base(), {session_id: ownerSession, incognito: ownerPrivate, request}, controller.signal);
      if (!fresh(ticket)) { if (job?.id) fetch(`${base()}/${job.id}?session_id=${encodeURIComponent(ownerSession)}&incognito=${ownerPrivate}`, {method: 'DELETE', headers: {'X-Maximus-Token': token()}, keepalive: true}).catch(() => {}); return; }
      jobId = job.id; showProgress(job); poll(ticket);
    } catch (error) {
      if (!fresh(ticket) || error.name === 'AbortError') return;
      failRun(error, 'The simulation could not be started');
    }
  }
  function failRun(error, what) {
    idle(); drawer.dataset.panel = 'error'; progress.textContent = '';
    const detail = error.detail && typeof error.detail.detail === 'string' ? error.detail.detail : '';
    if (error.status === 503) return say(`${what}: the Maximus service is not responding.`, 'error');
    if (error.status === 404) return say(`${what}: that simulation is no longer available. Run it again.`, 'error');
    say(error.status === 422 ? `${what}. ${detail || 'Check the pack, lead and brief.'}` : `${what}.`, 'error');
  }
  function showProgress(status) {
    const done = status.progress || {}, stage = status.state === 'queued' ? 'queued' : done.stage;
    drawer.dataset.panel = stage === 'reviewing' ? 'reviewing' : stage === 'drafting' ? 'drafting' : 'queued';
    if (stage === 'reviewing') {
      progress.textContent = `${STAGES.reviewing} ${done.reviewed ?? 0} / ${REVIEWERS}` + (done.unavailable ? ` · ${done.unavailable} unavailable` : '');
    } else progress.textContent = stage === 'drafting' ? `${STAGES.drafting} (${runLead})` : STAGES.queued;
    if (cancelling) progress.textContent += ' · cancelling…';
  }
  async function poll(ticket) {
    if (!fresh(ticket) || !jobId) return;
    try {
      const status = await api('GET', `${base()}/${jobId}?${owner()}`, null, controller?.signal);
      if (!fresh(ticket)) return;
      if (status.state === 'queued' || status.state === 'running') { showProgress(status); poller = setTimeout(() => poll(ticket), POLL_MS); return; }
      return load(ticket);
    } catch (error) { if (fresh(ticket) && error.name !== 'AbortError') failRun(error, 'The simulation status could not be read'); }
  }
  async function load(ticket) {
    try {
      const body = await api('GET', `${base()}/${jobId}/result?${owner()}`, null, controller?.signal);
      if (!fresh(ticket)) return;
      idle(); progress.textContent = '';
      render(body.simulation);
    } catch (error) { if (fresh(ticket) && error.name !== 'AbortError') failRun(error, 'The simulation result could not be read'); }
  }
  async function cancel() {
    if (!jobId || cancelling) return;
    const ticket = generation;
    cancelling = true; cancelButton.disabled = true; say('Cancelling: the run stops and reports what it finished.');
    try { await api('DELETE', `${base()}/${jobId}?${owner()}`); } catch (_) { /* a job that already finished simply reports its result */ }
    cancelButton.disabled = false;
    if (fresh(ticket) && !poller && jobId) poll(ticket);
  }

  // ---- rendering (strings only; no arithmetic)
  function facts(rows) {
    const list = node('dl', null, 'calibration-facts');
    for (const [key, value] of rows) if (value !== undefined && value !== null && value !== '') list.append(node('dt', key), node('dd', value));
    return list;
  }
  const STATUS = {complete: 'Completed', partial: 'Partial: some reviews are missing', failed: 'Failed', cancelled: 'Cancelled'};
  function render(sim) {
    result.hidden = false;
    drawer.dataset.panel = sim.status === 'complete' ? 'complete' : sim.status;
    say(`${STATUS[sim.status] || sim.status}${sim.reason ? ': ' + sim.reason : ''}.`, sim.status === 'failed' ? 'error' : 'status');
    // 1. The lead's proposal comes first.
    proposalBox.replaceChildren(node('h4', sim.lead ? `Proposal by ${sim.lead.id} (${sim.lead.role})` : 'Proposal'));
    if (sim.proposal) {
      proposalBox.append(node('p', sim.proposal.summary, 'lead-summary'));
      const actions = node('ol', null, 'lead-list'); sim.proposal.actions.forEach(item => actions.append(node('li', item)));
      proposalBox.append(node('h5', 'Actions'), actions);
      if (sim.proposal.risks.length) { const risks = node('ul', null, 'lead-list'); sim.proposal.risks.forEach(item => risks.append(node('li', item))); proposalBox.append(node('h5', 'Risks the lead names'), risks); }
    } else proposalBox.append(node('p', 'No proposal was drafted, so no reviewer was asked.', 'lead-note'));
    // 2. Weighted reviewer consensus, with ties and insufficient evidence stated outright.
    consensusBox.replaceChildren(node('h4', 'Reviewer consensus'));
    const display = sim.display || {};
    if (sim.consensus) {
      const verdict = node('p', display.verdict, 'lead-verdict'); verdict.dataset.position = sim.consensus.position; consensusBox.append(verdict);
      consensusBox.append(facts([['Weighted support', display.support_share], ['Votes', display.votes],
        ['Support weight', display.support_weight], ['Oppose weight', display.oppose_weight]]));
      consensusBox.append(node('p', display.denominator, 'lead-note'));
      if (display.quorum) consensusBox.append(node('p', display.quorum, 'lead-note'));
    } else consensusBox.append(node('p', 'No consensus: no review was completed.', 'lead-note'));
    // 3. The strongest dissenting reasons.
    dissentBox.replaceChildren();
    if (sim.dissent) {
      dissentBox.append(node('h4', sim.dissent.label));
      if (sim.dissent.reasons.length) {
        const list = node('ol', null, 'lead-reasons');
        for (const reason of sim.dissent.reasons) {
          const item = node('li');
          item.append(node('span', reason.reason, 'lead-reason'), node('small', `${reason.display.share} of that side's weight · ${reason.display.count} · ${reason.roles.join(', ')}`));
          list.append(item);
        }
        dissentBox.append(list);
      } else dissentBox.append(node('p', sim.dissent.side === 'oppose' ? 'No reviewer objected.' : 'No reviewer supported the proposal.', 'lead-note'));
    }
    // 4. Participation: usable reviews, abstentions and unavailable reviews, separately.
    const p = sim.participation || {};
    participationBox.replaceChildren(node('h4', 'Participation'), node('p', display.participation, 'lead-note'), facts([
      ['Assigned reviewers', `${p.assigned ?? REVIEWERS} (the lead is not among them)`], ['Usable votes', p.vote], ['Abstentions (uncertain)', p.abstain],
      ['Invalid reviews', p.invalid], ['Unavailable', p.unavailable], ['Not completed', p.not_completed], ['Not dispatched', p.not_dispatched]]));
    // 5. Run details, including the seed and the replay reference.
    const replay = sim.replay;
    detailsBox.replaceChildren(node('h4', 'Run details'), facts([
      ['Pack', sim.pack ? `${sim.pack.name} (${sim.pack.sha256.slice(0, 12)})` : null], ['Lead', sim.lead ? describe(sim.lead) : null],
      ['Seed', sim.seed], ['Source', sim.source], ['Model', sim.model], ['Elapsed', display.elapsed],
      ['Replay', replay ? `${replay.id}${replay.private ? ' (temporary, this session only)' : ''}${replay.verified ? ' · verified' : ''}${replay.reproduces === true ? ' · reproduces an earlier run exactly' : replay.reproduces === false ? ' · differs from an earlier run with the same inputs' : ''}` : 'none (only complete runs are recorded)']]),
      node('p', sim.notice, 'lead-notice'));
  }

  // ---- wiring
  showSelected();
  $('lead-example').addEventListener('click', () => { briefInput.value = EXAMPLE; briefInput.focus(); });
  form.addEventListener('submit', event => { event.preventDefault(); run(); });
  cancelButton.addEventListener('click', cancel);
  drawer.addEventListener('toggle', () => { if (drawer.open) { sync(); if (sessionId && catalogPack !== packInput.value) loadCatalog(); } });
  window.addEventListener('maximus-mode', event => { privateFlag = event?.detail?.incognito === true; schedule(); });
  window.addEventListener('maximus-session', schedule);
  window.addEventListener('pagehide', () => { active = false; reset(); });
  window.addEventListener('pageshow', () => { active = true; schedule(); });
  cancelButton.hidden = true; result.hidden = true;
  schedule();
})();
