/* Run with node tests/test_incognito_frontend.js. No browser, network, or audio. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');
const source = fs.readFileSync(path.join(__dirname, '../ui/static/chat.js'), 'utf8');
const savedSessions = [{session_id: 'saved-id', title: 'Saved conversation'}];
const savedHistory = [{role: 'user', content: 'NORMAL-CONTEXT-SECRET'}];
const response = data => ({ok: true, status: 200, json: async () => data});
const settle = async () => { for (let i = 0; i < 4; i++) await new Promise(resolve => setImmediate(resolve)); };
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
}
function harness(fetchHook = () => undefined) {
  const nodes = new Map(), listeners = {}, requests = [], writes = [];
  const storage = new Map([['maximus.activeSession', 'saved-id']]);
  let document;
  class Element {
    constructor() {
      this.children = []; this.style = {}; this.value = ''; this.textContent = ''; this.hidden = false;
      const classes = new Set();
      this.classList = {contains: name => classes.has(name), add: name => classes.add(name),
        remove: name => classes.delete(name), toggle: name => { if (classes.has(name)) { classes.delete(name); return false; } classes.add(name); return true; }};
    }
    replaceChildren() { this.children = []; }
    append(...children) { for (const child of children) { child.parent = this; this.children.push(child); } }
    remove() { if (this.parent) this.parent.children = this.parent.children.filter(child => child !== this); }
    setAttribute() {}
    contains(node) { return this.children.includes(node); }
    focus() { document.activeElement = this; }
    addEventListener() {}
    querySelectorAll() { return []; }
    querySelector(selector) { return this.children.find(child => selector === '.thinking' && child.className === 'thinking'); }
  }
  const ids = ['incognito-toggle', 'sessions', 'chat-title', 'sidebar', 'scrim', 'menu', 'messages', 'welcome',
               'conversation', 'input', 'error', 'new-chat', 'send', 'compose-status', 'mode-badge', 'privacy-status',
               'welcome-note', 'history-label', 'incognito-note', 'composer', 'background-swarm'];
  for (const id of ids) nodes.set(id, new Element());
  // Exercise the real HUD IDs; aliases here only keep test assertions readable.
  const hudNodes = new Map(nodes);
  for (const [legacy, current] of Object.entries({input: 'chat-input', send: 'send-btn', messages: 'chat-log'})) {
    hudNodes.set(current, nodes.get(legacy)); hudNodes.delete(legacy);
  }
  document = {getElementById: id => hudNodes.get(id), createElement: () => new Element(), activeElement: null,
              querySelector: () => ({content: 'test-token'}), querySelectorAll: () => [], addEventListener() {}};
  const sandbox = vm.createContext({document, crypto, setTimeout, navigator: {}, confirm: () => true,
    localStorage: {getItem: key => storage.get(key) || null, setItem: (key, value) => { writes.push([key, value]); storage.set(key, value); }, removeItem: key => storage.delete(key)},
    window: {matchMedia: () => ({matches: false, addEventListener() {}}), addEventListener: (name, callback) => { listeners[name] = callback; }},
    fetch: async (url, options) => {
      const request = {url, ...options, body: options.body ? JSON.parse(options.body) : undefined};
      requests.push(request);
      const override = fetchHook(request);
      if (override !== undefined) return override;
      if (url === '/api/sessions') return response(savedSessions);
      if (request.method === 'POST') return response({response: 'Private reply', rendered_content: '<p>Private reply</p>'});
      return response(savedHistory);
    }});
  vm.runInContext(source, sandbox);
  return {nodes, requests, writes, listeners, run: code => vm.runInContext(code, sandbox),
    toggle: async checked => { nodes.get('incognito-toggle').checked = checked; await nodes.get('incognito-toggle').onchange(); },
    submit: async command => { nodes.get('input').value = command; await nodes.get('composer').onsubmit({preventDefault() {}}); }};
}

const tests = [
  ['window focus restores the chat cursor without changing private context or drafts', async () => {
    const ui = harness(); await settle(); await ui.toggle(true);
    const id = ui.run('privateId'), requestCount = ui.requests.length;
    ui.nodes.get('input').value = 'Unsent private draft';
    ui.nodes.get('new-chat').focus();
    ui.listeners.focus();
    assert.equal(ui.run("document.activeElement === el('input')"), true);
    assert.equal(ui.nodes.get('input').value, 'Unsent private draft');
    assert.equal(ui.run('privateId'), id);
    assert.equal(ui.requests.length, requestCount);
  }],
  ['window focus leaves disabled input alone during an active request', async () => {
    const ui = harness(); await settle();
    ui.run('setBusy(true)'); ui.nodes.get('menu').focus();
    ui.listeners.focus();
    assert.equal(ui.run("document.activeElement === el('menu')"), true);
    assert.equal(ui.nodes.get('input').disabled, true);
  }],
  ['late initial session load cannot disable Incognito', async () => {
    const pending = deferred();
    const ui = harness(() => pending.promise);
    await ui.toggle(true);
    pending.resolve(response(savedSessions)); await settle();
    assert.equal(ui.run('incognito'), true);
    assert.equal(ui.nodes.get('sessions').children.length, 0);
    assert.equal(ui.nodes.get('messages').children.length, 0);
    assert.equal(ui.requests.length, 1);
    assert.equal(ui.nodes.get('incognito-note').hidden, false);
  }],
  ['late saved history cannot enter a new private conversation', async () => {
    const pending = deferred();
    const ui = harness(request => request.url.endsWith('/messages') ? pending.promise : undefined);
    await settle();
    assert.equal(ui.requests.length, 2);
    await ui.toggle(true);
    pending.resolve(response(savedHistory)); await settle();
    assert.equal(ui.run('incognito'), true);
    assert.equal(ui.nodes.get('messages').children.length, 0);
    assert.equal(ui.run('privateMessages.length'), 0);
  }],
  ['private payloads contain only current RAM history and never saved chats', async () => {
    const ui = harness(); await settle(); await ui.toggle(true);
    const count = ui.requests.length;
    ui.nodes.get('background-swarm').checked = true;
    await ui.submit('TEMPORARY-QUESTION');
    await ui.submit('Follow up');
    const requests = ui.requests.slice(count);
    assert.equal(requests.length, 2);
    assert.equal(requests[0].body.background_prediction, true);
    assert.ok(requests.every(request => request.method === 'POST' && request.body.incognito === true));
    assert.ok(requests.every(request => request.url === '/api/chat' && /^incognito-[a-f0-9-]+$/.test(request.body.session_id)));
    assert.deepEqual(requests[0].body.history, []);
    assert.deepEqual(requests[1].body.history, [{role: 'user', content: 'TEMPORARY-QUESTION'}, {role: 'assistant', content: 'Private reply'}]);
    assert.ok(!JSON.stringify(requests).includes('NORMAL-CONTEXT-SECRET'));
    assert.ok(!JSON.stringify(ui.writes).includes('TEMPORARY-QUESTION'));
    assert.ok(!JSON.stringify(ui.writes).includes('incognito-'));
    await ui.run('refreshSessions()');
    assert.equal(ui.requests.length, count + 2);
  }],
  ['switching off discards RAM and sends normal incognito=false payloads', async () => {
    const ui = harness(); await settle(); await ui.toggle(true); await ui.submit('TEMPORARY-QUESTION');
    await ui.toggle(false);
    assert.equal(ui.run('privateId'), null);
    assert.equal(ui.run('privateMessages.length'), 0);
    assert.equal(ui.nodes.get('sessions').children.length, 1);
    await ui.submit('Normal question');
    const request = ui.requests.find(request => request.method === 'POST' && request.body.command === 'Normal question');
    assert.equal(request.body.incognito, false);
    assert.equal(request.body.background_prediction, false);
    assert.equal(request.body.history, undefined);
    assert.equal(request.url, '/api/chat');
    assert.equal(request.body.session_id, 'saved-id');
  }],
  ['New Chat in Incognito resets context without creating a saved session', async () => {
    const ui = harness(); await settle(); await ui.toggle(true); await ui.submit('TEMPORARY-QUESTION');
    const oldId = ui.run('privateId'), count = ui.requests.length;
    await ui.run('newChat()');
    assert.notEqual(ui.run('privateId'), oldId);
    assert.equal(ui.run('privateMessages.length'), 0);
    assert.equal(ui.requests.length, count);
  }],
  ['pagehide and late private replies cannot revive an old private chat', async () => {
    for (const failure of [false, true]) {
      const pending = deferred();
      const ui = harness(request => request.method === 'POST' ? pending.promise : undefined);
      await settle(); await ui.toggle(true);
      const oldId = ui.run('privateId');
      const submit = ui.submit('TEMPORARY-QUESTION'); await settle();
      ui.nodes.get('error').textContent = 'OLD-PRIVATE-ERROR';
      ui.listeners.pagehide(); ui.listeners.pageshow();
      assert.notEqual(ui.run('privateId'), oldId);
      pending.resolve(failure ? {ok: false, status: 500, json: async () => ({detail: 'OLD-PRIVATE-ERROR'})}
                              : response({response: 'OLD-PRIVATE-REPLY', rendered_content: '<p>OLD-PRIVATE-REPLY</p>'}));
      await submit;
      assert.equal(ui.run('privateMessages.length'), 0);
      assert.equal(ui.nodes.get('messages').children.length, 0);
      assert.equal(ui.nodes.get('error').hidden, true);
      assert.equal(ui.nodes.get('error').textContent, '');
    }
  }],
  ['late normal-submit refresh cannot switch a newly enabled private mode off', async () => {
    const pending = deferred(); let sessionReads = 0;
    const ui = harness(request => request.url === '/api/sessions' && ++sessionReads === 2 ? pending.promise : undefined);
    await settle();
    const submit = ui.submit('Normal question'); await settle();
    assert.equal(ui.nodes.get('incognito-toggle').disabled, false);
    await ui.toggle(true);
    const privateId = ui.run('privateId');
    pending.resolve(response(savedSessions)); await submit;
    assert.equal(ui.run('incognito'), true);
    assert.equal(ui.run('privateId'), privateId);
    assert.equal(ui.nodes.get('messages').children.length, 0);
  }],
  ['late normal New Chat creation cannot switch Incognito off', async () => {
    const pending = deferred();
    const ui = harness(request => request.url === '/api/sessions' && request.method === 'POST' ? pending.promise : undefined);
    await settle();
    const creating = ui.run('newChat()'); await settle();
    await ui.toggle(true);
    const id = ui.run('privateId');
    pending.resolve(response({session_id: 'new-normal-id'})); await creating;
    assert.equal(ui.run('incognito'), true);
    assert.equal(ui.run('privateId'), id);
    assert.equal(ui.nodes.get('messages').children.length, 0);
  }],
  ['late saved-session deletion cannot restore saved history in Incognito', async () => {
    const pending = deferred();
    const ui = harness(request => request.method === 'DELETE' ? pending.promise : undefined);
    await settle();
    const remove = ui.nodes.get('sessions').children[0].children[1];
    const deleting = remove.onclick(); await settle();
    await ui.toggle(true);
    pending.resolve({ok: true, status: 204}); await deleting;
    assert.equal(ui.run('incognito'), true);
    assert.equal(ui.nodes.get('sessions').children.length, 0);
    assert.equal(ui.nodes.get('messages').children.length, 0);
    assert.equal(ui.run('activeId'), null);
  }],
];
(async () => {
  for (const [name, test] of tests) { await test(); console.log('PASS', name); }
  console.log(`${tests.length} frontend Incognito checks passed; zero network/browser/audio calls.`);
})().catch(error => { console.error(error); process.exitCode = 1; });
