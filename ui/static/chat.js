'use strict';
// Keep the established handler names compatible with the HUD's public IDs.
const hudIds = {input: 'chat-input', send: 'send-btn', messages: 'chat-log'};
const el = id => document.getElementById(hudIds[id] || id) || document.getElementById(id);
const token = document.querySelector('meta[name="maximus-token"]').content;
const mobileLayout = window.matchMedia('(max-width: 650px)');
let sessions = [], activeId = localStorage.getItem('maximus.activeSession'), busy = false, viewVersion = 0;
let incognito = false, privateId = null, privateMessages = [];
el('incognito-toggle').checked = false;

async function api(path, options = {}) {
  const response = await fetch(path, {...options, headers: {'Content-Type': 'application/json', 'X-Maximus-Token': token}});
  if (!response.ok) {
    let detail = 'Maximus could not complete the request.';
    if (response.status === 403) detail = 'The service restarted. Refresh this page to reconnect.';
    else { try { const data = await response.json(); if (typeof data.detail === 'string') detail = data.detail; } catch (_) {} }
    throw Object.assign(new Error(detail), {status: response.status});
  }
  return response.status === 204 ? null : response.json();
}
function showError(error) { el('error').textContent = error.message || String(error); el('error').hidden = false; }
function updateMenuAccess() { el('sidebar').inert = mobileLayout.matches && !el('sidebar').classList.contains('open'); }
function closeMenu() {
  const restoreFocus = mobileLayout.matches && el('sidebar').contains(document.activeElement);
  el('sidebar').classList.remove('open'); el('scrim').hidden = true; el('menu').setAttribute('aria-expanded', 'false');
  updateMenuAccess(); if (restoreFocus) el('menu').focus();
}
// A pack, lead or stress run ends when its chat is left. Each shows this element only while it runs; a pack run also
// marks it while it is still starting.
const runGoing = () => Boolean(document.getElementById('pack-run')?.dataset.starting)
  || ['pack-run', 'lead-cancel', 'stress-cancel'].some(id => document.getElementById(id)?.hidden === false);
const mayLeave = () => !runGoing() || confirm('A run is still going. Leaving cancels it. Leave anyway?');
window.addEventListener('beforeunload', event => { if (runGoing()) { event.preventDefault(); event.returnValue = ''; } });
function drawSessions() {
  el('sessions').replaceChildren();
  for (const session of incognito ? [] : sessions) {
    const row = document.createElement('div'); row.className = 'session-row' + (!incognito && session.session_id === activeId ? ' active' : '');
    const select = document.createElement('button'); select.className = 'session-select'; select.textContent = session.title; select.title = session.title;
    select.disabled = busy;
    select.setAttribute('aria-current', !incognito && session.session_id === activeId ? 'true' : 'false');
    select.onclick = () => { if (session.session_id === activeId || mayLeave()) selectSession(session.session_id).catch(showError); };
    const remove = document.createElement('button'); remove.className = 'session-delete'; remove.textContent = '×'; remove.disabled = busy;
    remove.setAttribute('aria-label', `Delete ${session.title}`);
    remove.onclick = async () => {
      const warning = session.session_id === activeId && runGoing() ? ' A run is still going in it and will be cancelled.' : '';
      if (!confirm(`Delete “${session.title}” and its messages? Its saved pack results are deleted too.${warning}`)) return;
      const version = viewVersion;
      try {
        const path = `/api/sessions/${encodeURIComponent(session.session_id)}`;
        try { await api(path, {method: 'DELETE'}); }
        catch (error) {        // 409: the results file is unreadable, so nothing in it can be saved or shown any more
          if (error.status !== 409 || !/is damaged/.test(error.message) || !confirm('The file of saved pack results is damaged and cannot be read. Delete that file, which holds the saved pack results of every chat, and then delete this chat? Messages in other chats stay.')) throw error;
          await api(path + '?reset_results=true', {method: 'DELETE'});
        }
        if (activeId === session.session_id) activeId = null;
        sessions = sessions.filter(item => item.session_id !== session.session_id);
        if (version !== viewVersion || incognito) { drawSessions(); return; }
        await refreshSessions();
        if (version !== viewVersion || incognito) return;
        if (!activeId) await selectSession(sessions[0]?.session_id || null); else drawSessions();
      } catch (error) { if (version === viewVersion) showError(error); }
    };
    row.append(select, remove); el('sessions').append(row);
  }
  el('chat-title').textContent = incognito ? 'Incognito chat' : sessions.find(s => s.session_id === activeId)?.title || 'New chat';
}
async function refreshSessions() {
  if (incognito) return;
  const version = viewVersion;
  const rows = await api('/api/sessions');
  if (version !== viewVersion || incognito) return;
  sessions = rows; drawSessions();
}
function appendMessage(message, animate = true) {
  const row = document.createElement('article'); row.className = `message ${message.role === 'user' ? 'user' : 'assistant'}${animate ? ' entering' : ''}`;
  const avatar = document.createElement('div'); avatar.className = 'avatar'; avatar.textContent = message.role === 'user' ? 'You' : 'M';
  const body = document.createElement('div'); body.className = 'message-body';
  const meta = document.createElement('div'); meta.className = 'message-meta'; meta.textContent = message.role === 'user' ? 'You' : 'Maximus';
  if (message.modality === 'voice') { const badge = document.createElement('span'); badge.textContent = 'VOICE'; meta.append(badge); }
  const content = document.createElement('div'); content.className = 'message-content';
  if (message.role === 'user' || !message.rendered_content) content.textContent = message.content;
  else content.innerHTML = message.rendered_content; // Server-rendered markdown with raw HTML disabled.
  content.querySelectorAll('a').forEach(link => { link.rel = 'noopener noreferrer'; link.target = '_blank'; });
  body.append(meta, content); row.append(avatar, body); el('messages').append(row);
}
async function selectSession(id, animateLatest = false) {
  if (incognito || id !== activeId) resetPrediction();
  if (incognito) { el('input').value = ''; el('input').style.height = 'auto'; el('error').hidden = true; el('error').textContent = ''; }
  incognito = false; privateId = null; privateMessages = []; updateMode();
  activeId = id; const version = ++viewVersion;
  // Panels bound to the open chat (the watchlist) re-sync once the new id is in place.
  if (typeof CustomEvent === 'function') window.dispatchEvent(new CustomEvent('maximus-session', {detail: {sessionId: id}}));
  if (id) localStorage.setItem('maximus.activeSession', id); else localStorage.removeItem('maximus.activeSession');
  drawSessions(); closeMenu(); el('messages').replaceChildren(); el('welcome').hidden = false;
  if (!id) return;
  const history = await api(`/api/sessions/${encodeURIComponent(id)}/messages`);
  if (version !== viewVersion) return;
  el('welcome').hidden = history.length > 0;
  history.forEach((message, index) => appendMessage(message, animateLatest && index === history.length - 1));
  el('conversation').scrollTop = el('conversation').scrollHeight;
}
async function newChat() {
  if (incognito) { startPrivateChat(); el('input').focus(); return; }
  const version = viewVersion;
  const session = await api('/api/sessions', {method: 'POST', body: JSON.stringify({title: 'New chat'})});
  if (version !== viewVersion || incognito) return;
  await refreshSessions();
  if (version !== viewVersion || incognito) return;
  await selectSession(session.session_id); el('input').focus();
}
function setBusy(value) {
  busy = value;
  el('background-swarm').disabled = value;
  if (typeof CustomEvent === 'function') window.dispatchEvent(new CustomEvent('maximus-stage', {detail:{stage:value?'thinking':'idle'}}));
  el('send').disabled = busy; el('input').disabled = busy;
  el('new-chat').disabled = busy; el('incognito-toggle').disabled = busy;
  el('compose-status').textContent = busy ? 'Working on your request…' : incognito ? 'Temporary chat · not saved' : 'Ready when you are'; drawSessions();
}
function resetPrediction() {
  el('background-swarm').checked = false;
  if (typeof CustomEvent === 'function') window.dispatchEvent(new CustomEvent('maximus-session-change'));
}
function updateMode() {
  el('incognito-toggle').checked = incognito;
  // Other panels (the reliability drawer) clear private-mode state immediately.
  if (typeof CustomEvent === 'function') window.dispatchEvent(new CustomEvent('maximus-mode', {detail: {incognito}}));
  el('mode-badge').textContent = incognito ? 'INCOGNITO · SILENT' : 'LOCAL · SILENT';
  el('history-label').textContent = incognito ? 'TEMPORARY CHAT' : 'CONVERSATIONS';
  el('incognito-note').hidden = !incognito;
  el('privacy-status').textContent = incognito ? 'Saved memory is off · Nothing is saved' : 'Stored on this Mac · No voice output';
  el('welcome-note').textContent = incognito ? 'A fresh start: no saved chats or personal memories are used. This conversation stays in RAM only and clears when you leave Incognito Mode, refresh, or close this page.' : 'Think it through, get things done, or start something new. Your conversations stay right here on your Mac.';
  el('compose-status').textContent = incognito ? 'Temporary chat · not saved' : 'Ready when you are';
  drawSessions();
}
function startPrivateChat() {
  resetPrediction();
  incognito = true; privateId = 'incognito-' + crypto.randomUUID(); privateMessages = [];
  ++viewVersion; el('messages').replaceChildren(); el('welcome').hidden = false;
  el('error').hidden = true; el('error').textContent = ''; el('input').value = ''; el('input').style.height = 'auto';
  updateMode(); closeMenu();
}
function privateContext() {
  const context = []; let remaining = 12000;
  for (const message of privateMessages.slice(-6).reverse()) {
    if (!remaining) break;
    const content = message.content.slice(-remaining);
    context.unshift({role: message.role, content}); remaining -= content.length;
  }
  return context;
}
el('incognito-toggle').onchange = async () => {
  if (busy) return;
  if (!mayLeave()) { el('incognito-toggle').checked = incognito; return; }
  if (el('incognito-toggle').checked) startPrivateChat();
  else {
    el('input').value = ''; el('input').style.height = 'auto';
    try { await selectSession(activeId); } catch (error) { showError(error); }
  }
  el('input').focus();
};
el('composer').onsubmit = async event => {
  event.preventDefault(); const command = el('input').value.trim(); if (!command || busy) return;
  el('error').hidden = true; setBusy(true); let submittedId, receivedReply = false;
  const submittedVersion = viewVersion;
  try {
    if (!incognito && !activeId) { const session = await api('/api/sessions', {method: 'POST', body: JSON.stringify({})}); activeId = session.session_id; }
    submittedId = incognito ? privateId : activeId;
    const payload = {session_id: submittedId, command, incognito, background_prediction: el('background-swarm').checked};
    if (incognito) payload.history = privateContext();
    // The service forgets private chats when it restarts, so the page says that this one was given a vote result.
    if (incognito && privateMessages.some(message => message.vote)) payload.vote_held = true;
    const userMessage = {role: 'user', content: command};
    el('welcome').hidden = true; appendMessage(userMessage);
    if (incognito) privateMessages.push(userMessage);
    el('input').value = ''; el('input').style.height = 'auto';
    const thinking = document.createElement('p'); thinking.className = 'thinking'; thinking.textContent = 'Maximus is thinking'; el('messages').append(thinking);
    el('conversation').scrollTop = el('conversation').scrollHeight;
    const response = await api('/api/chat', {method: 'POST', body: JSON.stringify(payload)});
    if (submittedVersion !== viewVersion) return;
    receivedReply = true;
    if (incognito) {
      thinking.remove();
      const message = {role: 'assistant', content: response.response, rendered_content: response.rendered_content};
      privateMessages.push(message); appendMessage(message);
      el('conversation').scrollTop = el('conversation').scrollHeight;
    }
  } catch (error) { if (submittedVersion === viewVersion) showError(error); }
  finally {
    setBusy(false);
    if (incognito) el('messages').querySelector('.thinking')?.remove();
    else if (submittedVersion === viewVersion) {
      try {
        await refreshSessions();
        if (submittedVersion === viewVersion && !incognito) await selectSession(activeId, receivedReply);
      } catch (error) { showError(error); }
    }
    el('input').focus();
  }
};
el('input').onkeydown = event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); el('composer').requestSubmit(); } };
el('input').oninput = () => { el('input').style.height = 'auto'; el('input').style.height = Math.min(el('input').scrollHeight, 180) + 'px'; };
el('new-chat').onclick = () => { if (mayLeave()) newChat().catch(showError); };
document.addEventListener('keydown', event => { if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); if (!busy && mayLeave()) newChat().catch(showError); } if (event.key === 'Escape') closeMenu(); });
el('menu').onclick = () => {
  const open = el('sidebar').classList.toggle('open'); el('scrim').hidden = !open; el('menu').setAttribute('aria-expanded', String(open));
  updateMenuAccess(); if (open) el('new-chat').focus();
};
mobileLayout.addEventListener('change', closeMenu);
updateMenuAccess();
el('scrim').onclick = closeMenu;
document.querySelectorAll('[data-prompt]').forEach(button => { button.onclick = () => { if (!busy) { el('input').value = button.dataset.prompt; el('input').focus(); el('input').oninput(); } }; });
el('messages').addEventListener('click', async event => {
  const button = event.target.closest('.copy-code'); if (!button) return;
  try { await navigator.clipboard.writeText(button.closest('.code-block').querySelector('code').textContent); button.textContent = 'Copied'; setTimeout(() => { button.textContent = 'Copy code'; }, 1600); }
  catch (_) { showError(new Error('Clipboard access was denied. Select the code to copy it.')); }
});
window.addEventListener('pagehide', () => {
  if (incognito) { ++viewVersion; privateId = null; privateMessages = []; el('messages').replaceChildren(); el('input').value = ''; el('error').hidden = true; el('error').textContent = ''; }
});
window.addEventListener('focus', () => {
  const input = el('input');
  if (input && !input.disabled) input.focus({preventScroll: true});
});
window.addEventListener('pageshow', () => { if (incognito && !privateId) startPrivateChat(); });
(async () => {
  const version = viewVersion;
  try {
    await refreshSessions();
    if (version !== viewVersion || incognito) return;
    if (!sessions.some(s => s.session_id === activeId)) activeId = sessions[0]?.session_id || null;
    await selectSession(activeId);
  } catch (error) { showError(error); }
})();
