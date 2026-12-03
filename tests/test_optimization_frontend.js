/* Standalone bounded telemetry validation; no browser, daemon or private data. */
'use strict';
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict');
const root = path.join(__dirname, '..'), context = {window: {}, TextEncoder};
vm.runInNewContext(fs.readFileSync(path.join(root, 'ui/static/telemetry.js'), 'utf8'), context);
const api = context.window.MaximusTelemetry;
assert.equal(api.maxBytes, 8192);
assert.equal(api.withinBudget('😺'.repeat(2048)), true);
assert.equal(api.withinBudget('😺'.repeat(2049)), false);
assert.equal(api.withinBudget('x'.repeat(8193)), false);
for (const value of [-1, 257, Infinity, NaN, '256', {}, []]) {
  assert.equal(api.swarm({state: 'running', total: value}), null);
}
assert.equal(api.swarm({state: 'running', total: 256, completed: 257}), null);
const safe = api.swarm({state: 'complete', total: 256, completed: 256, active: 4, aligned: 90,
  private: 'x'.repeat(1000000)});
assert.equal(safe.active, 0); assert.equal(safe.aligned, 90); assert.equal(safe.private, undefined);
assert(JSON.stringify(safe).length < 1024);
const replay = {state: 'scored', timeline: 'baseline', predicted: 10, actual: 8, divergence_delta: 2, drift: .25};
for (const mutation of [{predicted:'x'.repeat(8193)}, {actual:{}}, {drift:2}, {divergence_delta:NaN},
  {timeline:'<img src=x>'}, {agent_count:257}]) assert.equal(api.replay({...replay, ...mutation}), null);
assert.equal(api.replay(replay).drift, .25);

// Exercise replay rendering and its trail cap with the real client script.
class Element {
  constructor() { this.dataset = {}; this.textContent = ''; this.hidden = false; this.isConnected = true; this.children = []; this.attrs = {}; }
  setAttribute(key, value) { this.attrs[key] = value; }
  replaceChildren() { this.children.length = 0; }
  append(...children) { this.children.push(...children); }
}
const elements = Object.fromEntries(['replay-status','replay-empty','replay-timeline','divergence-chart',
  'divergence-line','divergence-glow','divergence-caption'].map(id => [id, new Element()]));
const panel = new Element(), listeners = {}, emitted = [];
const ui = {
  window: {MaximusTelemetry:api, dispatchEvent: event => emitted.push(event), addEventListener: () => {}},
  document: {hidden:true, getElementById: id => elements[id], createElement: () => new Element(),
    querySelector: () => panel, addEventListener: (event, fn) => listeners[event] = fn},
  CustomEvent: function(name, options) { this.detail = options.detail; },
  AbortController, TextDecoder, setTimeout: () => 0, clearTimeout: () => {}, token:'fixture'
};
let script = fs.readFileSync(path.join(root, 'ui/static/replay.js'), 'utf8');
// Expose the private renderer only in this isolated VM, not in product code.
script = script.replace('  async function watch()', '  window.testShow = show;\n  async function watch()');
vm.runInNewContext(script, ui);
for (let i = 0; i < 5000; i++) ui.window.testShow({...replay, sequence:i,
  decision_timestamp:String(i), divergence_delta:i / 5000, drift:i / 5000});
assert.equal(elements['divergence-caption'].textContent, '48 recent outcomes · normalized error');
assert.equal((elements['divergence-line'].attrs.d.match(/ C/g) || []).length, 47);
assert(elements['divergence-line'].attrs.d.length < 8192);
assert.equal(elements['replay-status'].children.length, 3);
assert.equal(panel.dataset.state, 'critical');
ui.window.testShow({...replay, timeline: 'nexus-' + 'a'.repeat(16)});
assert.equal(elements['divergence-caption'].textContent, '1 recent outcome · normalized error');
ui.window.testShow(null);
assert.equal(elements['divergence-chart'].hidden, true);
assert.equal(elements['replay-status'].children.length, 0);
assert.equal(emitted.at(-1).detail.drift, 0);
console.log('PASS bounded swarm/replay payloads, malformed metrics, 5,000-event trail cap, timeline reset and cleanup.');
