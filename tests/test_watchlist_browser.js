/* Run by tests/test_watchlist.py against an isolated server (real FastAPI app, Unix-socket daemon, real 256-persona
   pipeline with an injected ballot worker): NODE_PATH=<playwright modules> node tests/test_watchlist_browser.js
   Handshake: this script prints "STEP <name>" and waits for one line on stdin before continuing, so the Python side
   advances the fixture feed deterministically. No sleeps decide outcomes; waits are on DOM state. */
'use strict';
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const readline = require('node:readline');
const {BASE, SESSION, OTHER, FEED} = {BASE: process.env.MAXIMUS_WATCH_BASE, SESSION: process.env.MAXIMUS_WATCH_SESSION,
  OTHER: process.env.MAXIMUS_WATCH_OTHER, FEED: process.env.MAXIMUS_WATCH_FEED};
const input = readline.createInterface({input: process.stdin}), queued = []; let waiting = null;
input.on('line', line => { if (waiting) { const done = waiting; waiting = null; done(line); } else queued.push(line); });
const step = name => { console.log('STEP ' + name); return queued.length ? Promise.resolve(queued.shift()) : new Promise(done => { waiting = done; }); };
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done; }); return {promise, resolve}; };
const go = (page, selector, timeout = 60000) => page.waitForSelector(selector, {timeout});
const setPrivate = (page, on) => page.evaluate(value => { const box = document.getElementById('incognito-toggle'); box.checked = value; box.dispatchEvent(new Event('change')); }, on);

(async () => {
  const browser = await chromium.launch({headless: true, args: ['--renderer-process-limit=2'],
    executablePath: process.env.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try {
    const page = await browser.newPage({viewport: {width: 1280, height: 1000}});
    const errors = [], watchRequests = [], outside = [];
    page.on('pageerror', error => errors.push(error.message));
    // Network failures are checked from the response log below (the only expected ones are the favicon and the
    // two deliberately unauthenticated probes); every other console error fails the test.
    const failed = [];
    page.on('console', message => { if (message.type() === 'error' && !/^Failed to load resource/.test(message.text())) errors.push(message.text()); });
    page.on('response', response => { if (response.status() >= 400) failed.push(response.status() + ' ' + new URL(response.url()).pathname); });
    page.on('request', request => {
      const url = new URL(request.url());
      if (url.origin !== BASE) { outside.push(url.origin); return; }
      if (url.pathname.startsWith('/api/watches') || url.pathname.endsWith('/watchlist'))
        watchRequests.push({method: request.method(), path: url.pathname + url.search, token: request.headers()['x-maximus-token']});
    });
    await page.addInitScript(id => localStorage.setItem('maximus.activeSession', id), SESSION);
    await page.goto(BASE + '/');
    await page.click('#advanced');
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Watch chat');
    const token = await page.evaluate(() => document.querySelector('meta[name="maximus-token"]').content);
    const cards = () => page.locator('#watch-briefings .watch-briefing').count();
    const visible = selector => page.locator(selector).innerText();

    // Fresh install: zero watches, one cheap list request, no event stream, no write, drawer collapsed.
    assert.equal(await page.locator('#watchlist-drawer').evaluate(node => node.open), false);
    await page.waitForFunction(() => document.getElementById('watchlist-drawer').dataset.panel === 'empty');
    assert.deepEqual(watchRequests.map(r => r.method + ' ' + r.path.split('?')[0]), ['GET /api/watches']);
    assert.equal(await page.locator('#watch-list li').count(), 0);

    // The authenticated stream and list reject a missing token.
    const statuses = await page.evaluate(async id => [
      (await fetch('/api/watches?session_id=' + id)).status, (await fetch(`/api/sessions/${id}/watchlist`)).status], SESSION);
    assert.deepEqual(statuses, [403, 403]);

    // Open with the keyboard: empty state, then the stream starts with the token header.
    await page.focus('#watchlist-drawer > summary');
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.getElementById('watchlist-state').textContent.startsWith('No watches yet'));
    await page.waitForFunction(() => performance.getEntriesByType('resource').some(e => e.name.endsWith('/watchlist?after=0')));
    assert.ok(watchRequests.some(r => r.path.endsWith('/watchlist?after=0') && r.token === token));
    assert.equal(await cards(), 0);

    // Explicit approval: the submit button stays disabled until the exact file and rule are approved.
    assert.equal(await page.locator('#watch-submit').isDisabled(), true);
    await page.fill('#watch-path', FEED);
    await page.fill('#watch-metric', 'price');
    await page.selectOption('#watch-pack', 'finance');
    await page.fill('#watch-seed', '7');
    await page.selectOption('#watch-kind', 'cross_up');
    await page.fill('#watch-value', '100');
    await page.fill('#watch-label', '<b>Px</b>');
    const previewText = await visible('#watch-preview');
    assert.ok(previewText.includes(FEED) && previewText.includes('price rises to or above 100')
      && previewText.includes('256-persona finance simulation with seed 7'), previewText);
    assert.equal(await page.locator('#watch-submit').isDisabled(), true, 'not approved yet');
    await page.check('#watch-approve');
    assert.equal(await page.locator('#watch-submit').isDisabled(), false);
    await page.fill('#watch-seed', '7.5');
    assert.equal(await page.locator('#watch-submit').isDisabled(), true, 'a non-integer seed is not accepted');
    await page.fill('#watch-seed', '7');
    await page.click('#watch-submit');
    await go(page, '#watch-list li[data-state="active"]');
    assert.equal(await page.locator('#watch-path').inputValue(), '', 'the form is cleared after approval');
    assert.equal(await page.locator('#watch-approve').isChecked(), false);
    const item = await visible('#watch-list li');
    assert.ok(item.includes('<b>Px</b>') && item.includes('price rises to or above 100') && item.includes('Active')
      && item.includes(FEED) && item.includes('finance pack · seed 7'), item);
    assert.equal(await page.locator('#watch-list b, #watch-list i').count(), 0, 'labels and paths are text, not markup');
    assert.equal(await cards(), 0, 'registration launches no backlog');
    await step('watch-created');

    // A real crossing: the briefing arrives over the authenticated stream.
    await go(page, '#watch-briefings .watch-briefing[data-state="complete"]');
    const brief = await visible('#watch-briefings .watch-briefing');
    assert.ok(/price: 90 → 101 · price rises to or above 100/.test(brief), brief);
    assert.ok(/Consensus\s+support · \d+\.\d% weighted share/.test(brief), brief);
    assert.ok(brief.includes('finance-') && brief.includes('Check supply before acting.'), 'top dissenting rationale is shown');
    assert.ok(/Prior 0\.5 \(no credibility history at 2025-03-01T12:01:00/.test(brief), brief);
    assert.ok(brief.includes('observed 2025-03-01T12:00:00.000000Z') && brief.includes('available 2025-03-01T12:01:00.000000Z'));
    assert.ok(brief.includes('feed<i>x.csv') && brief.includes('256 personas'), brief);
    const replay = await page.locator('.watch-replay').first().innerText();
    assert.match(replay, /^[0-9a-f]{64}$/);
    assert.equal(await page.locator('#watch-briefings .watch-briefing').first().getAttribute('data-replay'), replay);
    assert.equal(await page.locator('#watch-briefings i, #watch-briefings b').count(), 0);
    assert.equal(await page.locator('#watchlist-count').innerText(), '1');
    assert.equal(await cards(), 1);
    await page.waitForFunction(() => document.querySelector('#watch-list li .watch-meta').textContent.includes('1 briefing'));

    // Reconnect (a fresh page load) and repeated daemon polls never duplicate the briefing.
    await page.reload();
    await page.click('#advanced');
    await page.waitForFunction(() => document.getElementById('watchlist-count').textContent === '1', null, {timeout: 60000});
    assert.equal(await page.locator('#watchlist-drawer').evaluate(node => node.open), false, 'collapsed again after reload');
    await page.focus('#watchlist-drawer > summary');
    await page.keyboard.press('Enter');
    await go(page, '#watch-briefings .watch-briefing');
    assert.equal(await cards(), 1);
    assert.equal(await page.locator('.watch-replay').first().innerText(), replay);
    await step('reloaded');
    await page.waitForTimeout(1500); // Let a few stream frames pass after the daemon's extra polls.
    assert.equal(await cards(), 1);

    // Session isolation in the UI: another chat shows no watches or briefings.
    await page.evaluate(id => selectSession(id), OTHER);
    await page.waitForFunction(() => document.getElementById('watchlist-state').textContent.startsWith('No watches yet'));
    assert.equal(await cards(), 0);
    assert.equal(await page.locator('#watch-list li').count(), 0);
    await page.evaluate(id => selectSession(id), SESSION);
    await go(page, '#watch-briefings .watch-briefing');
    assert.equal(await cards(), 1);

    // Incognito: cleared at once, no request is made, and an event produced meanwhile is never shown.
    const before = watchRequests.length;
    await setPrivate(page, true);
    assert.match(await visible('#watchlist-state'), /Hidden in Incognito Mode/);
    assert.equal(await cards(), 0);
    assert.equal(await page.locator('#watch-list li').count(), 0);
    assert.equal(await page.locator('#watch-fields').evaluate(node => node.disabled), true);
    assert.equal(await page.locator('#watch-path').inputValue(), '');
    await step('private-crossing');
    await page.waitForTimeout(1200);
    assert.equal(await cards(), 0, 'a late event is discarded while Incognito');
    assert.equal(watchRequests.length, before, 'no watch request is made while Incognito');
    await page.click('#watchlist-drawer > summary'); await page.click('#watchlist-drawer > summary');
    await page.waitForTimeout(300);
    assert.equal(watchRequests.length, before, 'collapse and reopen in Incognito still sends nothing');
    assert.equal(await page.locator('#watch-fields').evaluate(node => node.disabled), true);

    // A list response still in flight when Incognito starts again is discarded.
    const gate = deferred(); let held = false;
    await page.route('**/api/watches?*', async route => {
      if (held) return route.continue();
      held = true;
      const response = await route.fetch();
      await gate.promise;
      return route.fulfill({response});
    });
    await setPrivate(page, false);
    await page.waitForFunction(() => document.getElementById('watchlist-state').textContent.startsWith('Loading'));
    await setPrivate(page, true);
    gate.resolve();
    await page.waitForTimeout(500);
    assert.equal(await page.locator('#watch-list li').count(), 0, 'stale list response never repaints');
    assert.equal(await cards(), 0);
    assert.match(await visible('#watchlist-state'), /Hidden in Incognito Mode/);
    await page.unroute('**/api/watches?*');

    // Leaving Incognito resumes: both briefings are replayed from the durable cursor, each exactly once.
    await setPrivate(page, false);
    await page.waitForFunction(() => document.querySelectorAll('#watch-briefings .watch-briefing').length === 2, null, {timeout: 60000});
    const triggers = await page.locator('#watch-briefings .watch-briefing').evaluateAll(nodes => nodes.map(n => n.dataset.trigger));
    assert.equal(new Set(triggers).size, 2);
    assert.equal(await page.locator('#watchlist-count').innerText(), '2');

    // Disable, enable and remove from the keyboard-reachable buttons.
    await page.click('#watch-list li button[data-action="disable"]');
    await go(page, '#watch-list li[data-state="disabled"]');
    assert.ok((await visible('#watch-list li')).includes('Disabled'));
    await page.click('#watch-list li button[data-action="enable"]');
    await go(page, '#watch-list li[data-state="active"]');
    await page.click('#watch-list li button[data-action="remove"]');
    await page.waitForFunction(() => document.getElementById('watch-list').children.length === 0);
    assert.equal(await cards(), 0, 'removing a watch removes its briefings from view');
    assert.deepEqual(outside, []); assert.deepEqual(errors, []);
    assert.deepEqual(failed.filter(item => item !== '404 /favicon.ico'),
      [`403 /api/watches`, `403 /api/sessions/${SESSION}/watchlist`], 'only the deliberate unauthenticated probes failed');
    assert.deepEqual(watchRequests.filter(r => r.token !== token).map(r => r.path.split('?')[0]),
      ['/api/watches', `/api/sessions/${SESSION}/watchlist`], 'every watch request carried the local token except the two probes');
    await step('removed');
    console.log('PASS watchlist HUD: fresh state, approval, authenticated SSE briefing, replay id, dedup on reload, session isolation, Incognito clear/stale discard/resume, disable/enable/remove.');
  } finally { await browser.close(); input.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
