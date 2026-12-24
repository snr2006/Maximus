/* Search-bar packs: choose Chat (the default) or a pack in the dropdown. In Chat this script does nothing. With a pack
   selected, the search bar never reaches the chat. The list comes from the daemon, so a new pack appears by itself. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const select = $('pack-select'), note = $('pack-note'), question = $('chat-input'), composer = $('composer');
  if (!select || !composer) return;
  const CHAT_PLACEHOLDER = question.placeholder;
  const token = () => document.querySelector('meta[name="maximus-token"]')?.content || '';
  let packs = [];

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

  function showMode() {
    const pack = packs.find(item => item.id === select.value);
    note.textContent = pack ? `${pack.personas} personas` : '';
    question.placeholder = pack ? `Ask the ${pack.label} personas…` : CHAT_PLACEHOLDER;
  }
  async function loadPacks() {
    try { packs = (await api('GET', '/api/packs')).packs || []; } catch (_) { return; }     // Chat stays available
    const chosen = select.value;
    select.replaceChildren(select.options[0], ...packs.map(pack => new Option(pack.label, pack.id)));
    select.value = packs.some(pack => pack.id === chosen) ? chosen : '';
    showMode();
  }

  select.addEventListener('change', showMode);
  select.addEventListener('focus', () => { if (!packs.length) loadPacks(); });
  // Captured before the chat's own handler: with a pack selected, nothing typed here is ever sent to Chat.
  document.addEventListener('submit', event => {
    if (event.target !== composer || !select.value) return;
    event.preventDefault(); event.stopImmediatePropagation();
    note.textContent = 'Running a pack arrives in the next step.';
  }, true);
  loadPacks();
})();
