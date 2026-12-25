/* Run by tests/test_advanced_row.py: NODE_PATH=<playwright modules> node tests/test_advanced_row_browser.js
   The real page and scripts in a headless browser with fixture responses only: no daemon, network or saved data. */
'use strict';
const {chromium} = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.join(__dirname, '..');
const base = 'http://127.0.0.1:8133';
const policy = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'";
const SHOT = process.env.MAXIMUS_ADVANCED_SHOT;
const sse = value => ({contentType: 'text/event-stream', body: 'data: ' + JSON.stringify(value) + '\n\n'});
const LEAD = {id: 'finance-quant-001', role: 'quant', focus: 'prices'};
const watch = {id: 'w1', label: 'Copper', metric: 'price', state: 'active', status: 'ok', pending: 0, path: '/tmp/x.csv', pack: 'finance', seed: 7, rule: {text: 'rises'}};
const briefing = id => ({event: 'watch_briefing', id, trigger_id: 't' + id, watch_id: 'w1', metric: 'price', label: 'Copper', state: 'failed',
  pack: 'finance', seed: 7, previous: {value: 1}, current: {value: 2}, rule: {text: 'rises'}});
const simulation = {status: 'complete', lead: LEAD, proposal: {summary: 'Hedge.', actions: ['Hedge'], risks: []}, consensus: null, dissent: null,
  participation: {}, display: {}, seed: 7, notice: 'Fixture.'};
const comparison = {request: {cutoff: 'now', seed: 7, signal: 'x'}, packs: [], scenarios: [], matrix: [], material_disagreement: [], missing: [], notice: 'Fixture.',
  comparison_id: 'a'.repeat(64), execution: {ballot_source: 'fixture', downgrades: [], baseline_runs: 1, scenario_runs: 1, personas_per_pack: 256}};

async function open(browser, viewport = {width: 1280, height: 820}) {
  const page = await browser.newPage({viewport});
  const server = {replay: null, watches: [], events: [], lead: 'running', stress: 'running', broken: new Set(), deletes: 0, chat: 200}, errors = [];
  page.setDefaultTimeout(10000);
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), at = url.pathname, method = request.method();
    if (url.origin !== base) { errors.push('outside: ' + url.origin); return route.abort(); }
    if (at === '/') return route.fulfill({contentType: 'text/html', headers: {'Content-Security-Policy': policy},
      body: fs.readFileSync(path.join(root, 'ui/templates/chat.html'), 'utf8').replace('{{ token }}', 'fixture-token')});
    if (at.startsWith('/assets/')) return route.fulfill({contentType: at.endsWith('.js') ? 'application/javascript' : 'text/css',
      body: at.endsWith('highlight.css') ? '' : fs.readFileSync(path.join(root, 'ui/static', at.slice(8)), 'utf8')});
    if (method === 'DELETE') { server.deletes += 1; return route.fulfill({json: {}}); }
    if ([...server.broken].some(part => at.startsWith(part))) return route.fulfill({status: 500, json: {}});
    if (at === '/api/replay') return route.fulfill(server.replay ? sse(server.replay) : {contentType: 'text/event-stream', body: ''});
    if (at.endsWith('/watchlist')) return route.fulfill(sse({state: 'ok', watches: server.watches, events: server.events, cursor: 0}));
    if (at === '/api/watches') return route.fulfill({json: {watches: server.watches}});
    if (at === '/api/lead/personas') return route.fulfill({json: {personas: [LEAD]}});
    for (const [kind, prefix, result] of [['lead', '/api/lead/simulations', {simulation}], ['stress', '/api/stress/comparisons', {comparison}]]) {
      if (at === prefix) return route.fulfill({json: {id: 'job', state: 'running', progress: {}}});
      if (at === prefix + '/job') return route.fulfill({json: {state: server[kind], progress: {stage: 'reviewing', reviewed: 5}}});
      if (at === prefix + '/job/result') return route.fulfill({json: result});
    }
    if (at === '/api/evaluation/reports') return route.fulfill({json: []});
    if (at === '/api/sessions') return route.fulfill({json: [{session_id: 'a', title: 'Example chat'}, {session_id: 'b', title: 'Second chat'}]});
    if (at.endsWith('/messages')) return route.fulfill({json: []});
    if (at.endsWith('/events') || at.endsWith('/swarm')) return route.fulfill({contentType: 'text/event-stream', body: ''});
    return route.fulfill({status: 404, json: {}});
  });
  await page.goto(base + '/');
  await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Example chat' && !document.getElementById('lead-controls').disabled);
  return {page, server, errors};
}
const status = page => page.locator('#advanced-status').innerText();
const says = (page, words) => page.waitForFunction(text => document.getElementById('advanced-status').textContent.includes(text), words, {timeout: 10000});
const quiet = (page, words) => page.waitForFunction(text => !document.getElementById('advanced-status').textContent.includes(text), words, {timeout: 10000});
const isOpen = async page => {
  const shown = await page.locator('#advanced-panel').isVisible();
  assert.equal(await page.locator('#advanced').getAttribute('aria-expanded'), String(shown), 'the button says what is on screen');
  return shown;
};
const toggle = async (page, wanted) => { await page.click('#advanced'); assert.equal(await isOpen(page), wanted); };
const drawer = (page, name) => page.click(`#${name}-drawer > summary`);
const setPrivate = (page, on) => page.evaluate(value => { const box = document.getElementById('incognito-toggle'); box.checked = value; box.dispatchEvent(new Event('change')); }, on);

(async () => {
  const browser = await chromium.launch({headless: true, args: ['--renderer-process-limit=2'],
    executablePath: process.env.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  const all = [];
  const fresh = async viewport => { const tab = await open(browser, viewport); all.push(tab); return tab; };
  try {
    // Closed on every load, slim, nothing to report, and the freed room goes to the conversation.
    let {page, server} = await fresh();
    assert.equal(await isOpen(page), false);
    assert.equal(await status(page), '');
    assert.equal((await page.locator('#advanced').innerText()).toLowerCase(), 'advanced');
    const innerHeightOf = tab => tab.viewportSize().height;
    const height = selector => page.locator(selector).evaluate(node => node.getBoundingClientRect().height);
    assert.ok(await height('.advanced-row') <= 36, 'one slim row');
    const room = await height('#conversation');
    await toggle(page, true);
    for (const name of ['calibration', 'watchlist', 'reliability', 'stress', 'lead']) assert.equal(await page.locator(`#${name}-drawer > summary`).isVisible(), true, name);
    assert.ok(room - await height('#conversation') >= await height('#advanced-panel'), 'the conversation has all of the closed panel\'s room');
    await page.reload();
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Example chat');
    assert.equal(await isOpen(page), false, 'closed again after a reload');
    await toggle(page, true);
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true})));
    assert.equal(await isOpen(page), false, 'closed again when the browser brings the page back');

    // Keyboard: Tab reaches it, Space and Enter work it, the focus is visible and stays, and closed panels are out of the way.
    await page.focus('#theme-toggle');
    for (let i = 0; i < 12 && await page.evaluate(() => document.activeElement.id) !== 'advanced'; i += 1) await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'advanced');
    assert.notEqual(await page.locator('.advanced-row').evaluate(node => getComputedStyle(node).outlineStyle), 'none');
    await page.keyboard.press('Enter'); assert.equal(await isOpen(page), true);
    await page.keyboard.press('Space'); assert.equal(await isOpen(page), false);
    assert.equal(await page.evaluate(() => document.activeElement.id), 'advanced');
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => Boolean(document.activeElement.closest('#advanced-panel'))), false);

    // Typed text, open panels and a run all survive closing; the row reports the run.
    await toggle(page, true);
    await drawer(page, 'lead');
    await page.fill('#lead-search', LEAD.id);
    await page.locator('#lead-options [role="option"]').first().click();
    await page.fill('#lead-brief', 'Hedge copper?');
    await page.click('#lead-run');
    await says(page, 'Lead Persona running');
    await drawer(page, 'stress');
    await page.click('#stress-sample');
    await page.fill('#stress-seed', '11');
    await page.click('#stress-run');
    await toggle(page, false);
    await says(page, 'Stress Test running');
    await page.waitForTimeout(1600);                       // two polls go by while it is closed
    assert.equal(await status(page), 'Stress Test running\nLead Persona running');
    await page.fill('#chat-input', 'My question');
    await toggle(page, true); await toggle(page, false);
    assert.equal(server.deletes, 0, 'closing cancels nothing');
    assert.deepEqual(await page.evaluate(() => ['chat-input', 'lead-brief', 'lead-search', 'stress-seed'].map(id => document.getElementById(id).value)), ['My question', 'Hedge copper?', LEAD.id, '11']);
    assert.deepEqual(await page.evaluate(() => ['lead', 'stress'].map(name => document.getElementById(name + '-drawer').open)), [true, true]);
    server.lead = server.stress = 'complete';
    await says(page, 'Stress Test finished'); await says(page, 'Lead Persona finished');
    assert.equal(await page.locator('#lead-proposal').textContent().then(text => /Hedge\./.test(text)), true);
    // An export that fails after closing is an error too, beside the finished run.
    server.broken.add('/api/stress');
    await page.evaluate(() => document.getElementById('stress-export').click());
    await says(page, 'Stress Test error'); await says(page, 'Stress Test finished');
    assert.match(await page.locator('#lead-state').textContent(), /Completed/);
    for (const [panel, words] of [['partial', 'Lead Persona finished (partial)'], ['cancelled', 'Lead Persona cancelled'], ['failed', 'Lead Persona error']]) {
      await page.evaluate(value => { document.getElementById('lead-drawer').dataset.panel = value; }, panel); await says(page, words);
    }
    // Incognito and a different chat start clean; the runs were released, as before.
    await setPrivate(page, true);
    await page.waitForFunction(() => document.getElementById('advanced-status').textContent === '');
    await setPrivate(page, false);
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Example chat');
    server.broken.clear(); server.stress = 'complete';
    await page.waitForFunction(() => !document.getElementById('stress-controls').disabled);
    await page.evaluate(() => { document.getElementById('stress-sample').click(); document.getElementById('stress-run').click(); });
    await says(page, 'Stress Test finished');
    await page.locator('.session-select', {hasText: 'Second chat'}).click();
    await quiet(page, 'finished'); await quiet(page, 'error');
    assert.equal(await isOpen(page), false);

    // Every panel's error shows, and goes when the panel recovers.
    ({page, server} = await fresh());
    await toggle(page, true);
    for (const [name, part, words] of [['calibration', '/api/evaluation', 'Calibration error'], ['reliability', '/api/credibility', 'Persona Reliability error']]) {
      server.broken.add(part);
      await drawer(page, name); await says(page, words); await drawer(page, name);
    }
    await drawer(page, 'lead'); await page.click('#lead-run'); await says(page, 'Lead Persona error');
    await drawer(page, 'stress'); await page.click('#stress-run'); await says(page, 'Stress Test error');
    await page.click('#stress-sample'); await quiet(page, 'Stress Test error');            // corrected: the message is gone
    await page.fill('#stress-baseline', 'not json'); await page.click('#stress-run'); await says(page, 'Stress Test error');
    server.broken.add('/api/watches'); server.watches = [watch];
    await page.locator('.session-select', {hasText: 'Second chat'}).click();
    await says(page, 'Watchlist error');
    await toggle(page, false);
    server.broken.clear();
    await page.locator('.session-select', {hasText: 'Example chat'}).click();
    await quiet(page, 'Watchlist error'); await quiet(page, 'Stress Test error'); await quiet(page, 'Lead Persona error');
    server.watches = [{...watch, status: 'feed_unavailable'}];
    await says(page, 'Watchlist error');
    await page.waitForTimeout(1200);                       // the stream has reported it too, not only the list
    server.watches = [watch];
    await quiet(page, 'Watchlist error');
    server.broken.add('/api/watches/');                    // Disable fails, and then works
    await page.evaluate(() => document.querySelector('#watch-list [data-action="disable"]').click());
    await says(page, 'Watchlist error');
    server.broken.clear();
    await page.evaluate(() => document.querySelector('#watch-list [data-action="disable"]').click());
    await quiet(page, 'Watchlist error');

    // Watchlist alerts are new until the watchlist itself has been open on screen; Incognito hides them.
    server.events = [briefing(1)];
    await says(page, '1 new watchlist alert');
    server.events = [briefing(1), briefing(2)];
    await says(page, '2 new watchlist alerts');
    await toggle(page, true);
    await says(page, '2 new watchlist alerts');
    await drawer(page, 'watchlist');
    await quiet(page, 'alert');
    await toggle(page, false);
    server.events = [briefing(1), briefing(2), briefing(3)];
    await says(page, '1 new watchlist alert');
    // The service sends the stored briefings again after a reload: only the one never viewed is still new.
    await page.reload();
    await says(page, '1 new watchlist alert');
    assert.match(await page.evaluate(() => localStorage.getItem('maximus.viewedAlerts')), /^\["t[12]","t[12]"\]$/, 'only ids are kept');
    await setPrivate(page, true);
    await quiet(page, 'alert');
    assert.equal(await status(page), '');
    await toggle(page, true); await drawer(page, 'watchlist');
    assert.match(await page.locator('#watchlist-state').innerText(), /Hidden in Incognito Mode/);
    await drawer(page, 'watchlist'); await drawer(page, 'stress');
    await page.fill('#stress-signal', 'typed in private'); await toggle(page, false);
    await page.waitForFunction(() => !document.getElementById('lead-controls').disabled);
    assert.equal(await page.locator('#stress-signal').inputValue(), 'typed in private');

    // A live replay shows while it runs and goes when it ends.
    server.replay = {state: 'scored', timeline: 'baseline', predicted: 10, actual: 8, divergence_delta: 2, drift: .25, sequence: 1, decision_timestamp: 'x'};
    await says(page, 'Live replay');
    server.replay = {...server.replay, state: 'complete', sequence: 2};
    await quiet(page, 'Live replay');

    // A pack review takes the room and gives it back, but the row and its messages stay, and it can still be opened.
    const review = on => page.evaluate(value => document.querySelector('main').classList.toggle('pack-open', value), on);
    await toggle(page, true);
    await review(true); await page.waitForFunction(() => document.getElementById('advanced-panel').hidden);
    assert.equal(await isOpen(page), false);
    assert.equal(await page.locator('.advanced-row').isVisible(), true);
    await review(false); await page.waitForFunction(() => !document.getElementById('advanced-panel').hidden);
    await toggle(page, false);
    await review(true); await toggle(page, true);
    assert.ok(await height('#advanced-panel') <= innerHeightOf(page) * .4 + 1, 'opened during a review it leaves the review its share');
    await toggle(page, false);
    await review(false); await page.waitForTimeout(50);
    assert.equal(await isOpen(page), false, 'the person\'s own last choice wins');

    // Both themes and small windows, with every message at once: readable, nothing cut off, covered or pushed out.
    await Promise.all([{width: 1280, height: 820}, {width: 1000, height: 772}, {width: 650, height: 600}, {width: 360, height: 560}].map(async viewport => {
      const {page, server} = await fresh(viewport);
      if (SHOT && viewport.width !== 650) await page.screenshot({path: SHOT.replace('MODE', `quiet-${viewport.width}`)});
      server.watches = [{...watch, status: 'feed_unavailable'}]; server.events = [briefing(1)];
      server.replay = {state: 'scored', timeline: 'baseline', predicted: 10, actual: 8, divergence_delta: 2, drift: .25, sequence: 1, decision_timestamp: 'x'};
      await page.evaluate(() => { document.getElementById('watchlist-drawer').open = true; document.getElementById('lead-run').click(); document.getElementById('stress-sample').click(); document.getElementById('stress-run').click(); });
      for (const words of ['1 new watchlist alert', 'Stress Test running', 'Lead Persona error', 'Live replay', 'Watchlist error']) await says(page, words);
      await page.evaluate(() => { document.getElementById('watchlist-drawer').open = false; });
      for (const theme of ['dark', 'light']) {
        await page.evaluate(name => { document.documentElement.dataset.theme = name; }, theme);
        await page.evaluate(() => Promise.allSettled(document.getAnimations().filter(item => item instanceof CSSTransition).map(item => item.finished)));   // the colours have arrived
        for (const opened of [false, true]) {
          if (opened) await toggle(page, true);
          const seen = await page.evaluate(() => {
            const box = node => node.getBoundingClientRect(), $ = selector => document.querySelector(selector), row = box($('.advanced-row'));
            const luminance = color => { const [r, g, b] = color.match(/[\d.]+/g).slice(0, 3).map(v => v / 255).map(v => v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
            const back = luminance(getComputedStyle($('.advanced-row')).backgroundColor);
            const contrast = [...document.querySelectorAll('#advanced, #advanced-status > span')].map(node => { const front = luminance(getComputedStyle(node).color); return (Math.max(front, back) + .05) / (Math.min(front, back) + .05); });
            const inside = [...document.querySelectorAll('#advanced-status > span')].every(node => { const b = box(node); return b.left >= row.left && b.right <= row.right && b.top >= row.top && b.bottom <= row.bottom; });
            const send = box($('#send-btn')), chat = box($('#conversation'));
            return {contrast: Math.min(...contrast), inside, items: document.querySelectorAll('#advanced-status > span').length, sideways: document.documentElement.scrollWidth > innerWidth,
              send: send.bottom <= innerHeight && send.right <= innerWidth, chat: chat.height, order: row.bottom <= chat.top && chat.bottom <= box($('.composer-area')).top + 1};
          });
          const where = JSON.stringify({viewport, theme, opened, seen});
          assert.ok(seen.contrast >= 4.5 && seen.inside && seen.items === 5 && !seen.sideways && seen.send && seen.order && seen.chat >= 80, where);
          if (SHOT && viewport.width !== 650) await page.screenshot({path: SHOT.replace('MODE', `${opened ? 'open' : 'closed'}-${theme}-${viewport.width}`)});
          if (opened) await toggle(page, false);
        }
      }
      // Advanced opened during a review, with every drawer open: the review keeps room and nothing overlaps.
      const share = await page.evaluate(async () => {
        const card = document.getElementById('pack-card'), box = selector => document.querySelector(selector).getBoundingClientRect();
        card.hidden = document.getElementById('pack-panel').hidden = false; card.style.height = '400px';
        document.querySelector('main').classList.add('pack-open');
        await new Promise(done => setTimeout(done, 50));
        document.querySelectorAll('#advanced-panel > details').forEach(node => { node.open = true; });
        document.getElementById('advanced').click();
        await new Promise(done => setTimeout(done, 50));
        return {monitor: box('#advanced-panel').height, review: box('#pack-panel').height, order: box('#advanced-panel').bottom <= box('.composer-area').top + 1, send: box('#send-btn').bottom <= innerHeight};
      });
      assert.ok(share.monitor >= 60 && share.review >= 60 && share.order && share.send, JSON.stringify({viewport, share}));
    }));
    for (const tab of all) assert.deepEqual(tab.errors, []);
    console.log('PASS advanced row: closed on load, slim, room, keyboard, runs and text kept, alerts, runs, replay, errors, Incognito, pack review, themes and small windows.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exit(1); });
