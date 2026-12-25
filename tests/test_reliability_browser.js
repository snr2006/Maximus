/* Run by tests/test_credibility_live.py against an isolated server (real FastAPI app, Unix-socket daemon, real 256-persona
   pipeline traces with an injected ballot worker, temp credibility store): NODE_PATH=<playwright modules> node tests/test_reliability_browser.js
   No sleeps decide outcomes; waits are on DOM state, except the two bounded settles that prove something does NOT happen. */
'use strict';
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const E = process.env;
const {BASE, SESSION, RESOLVED, UNRESOLVED, UNSCORABLE, ORIGIN, SHOT} = {BASE: E.MAXIMUS_CRED_BASE, SESSION: E.MAXIMUS_CRED_SESSION,
  RESOLVED: E.MAXIMUS_CRED_RESOLVED, UNRESOLVED: E.MAXIMUS_CRED_UNRESOLVED, UNSCORABLE: E.MAXIMUS_CRED_UNSCORABLE,
  ORIGIN: E.MAXIMUS_CRED_ORIGIN, SHOT: E.MAXIMUS_CRED_SHOT};
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done; }); return {promise, resolve}; };
const go = (page, selector, timeout = 60000) => page.waitForSelector(selector, {timeout});
const setPrivate = (page, on) => page.evaluate(value => { const box = document.getElementById('incognito-toggle'); box.checked = value; box.dispatchEvent(new Event('change')); }, on);
const panel = page => page.locator('#reliability-drawer').getAttribute('data-panel');
const waitPanel = (page, name) => page.waitForFunction(value => document.getElementById('reliability-drawer').dataset.panel === value, name, {timeout: 60000});
const text = (page, selector) => page.locator(selector).innerText();

(async () => {
  const browser = await chromium.launch({headless: true, args: ['--renderer-process-limit=2'],
    executablePath: E.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try {
    const page = await browser.newPage({viewport: {width: 1280, height: 1000}});
    const errors = [], requests = [], outside = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', message => { if (message.type() === 'error' && !/^Failed to load resource/.test(message.text())) errors.push(message.text()); });
    page.on('request', request => {
      const url = new URL(request.url());
      if (url.origin !== BASE) { outside.push(url.origin); return; }
      if (url.pathname.startsWith('/api/credibility'))
        requests.push({method: request.method(), path: url.pathname, search: url.search, token: request.headers()['x-maximus-token']});
    });
    await page.addInitScript(id => localStorage.setItem('maximus.activeSession', id), SESSION);
    await page.goto(BASE + '/');
    await page.click('#advanced');
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Cred chat');
    const token = await page.evaluate(() => document.querySelector('meta[name="maximus-token"]').content);
    const personaRequests = () => requests.filter(item => item.path === '/api/credibility/personas');
    const rows = () => page.locator('#reliability-personas tbody tr');
    const firstPersona = () => page.locator('#reliability-personas tbody tr th button').first().innerText();

    // Lazy and read-only: nothing is requested while the drawer is closed, and nothing here can write.
    await waitPanel(page, 'closed');
    assert.equal(await page.locator('#reliability-drawer').evaluate(node => node.open), false);
    assert.equal(requests.length, 0, 'a closed drawer reads nothing');
    assert.equal((await page.evaluate(async id => (await fetch('/api/credibility/personas?pack=finance&session_id=' + id)).status, SESSION)), 403, 'the token is required');
    assert.equal(requests.pop().token, undefined, 'the deliberate unauthenticated probe');

    // Open with the keyboard: a measured table with honest scale, pack version and sample counts.
    await page.focus('#reliability-drawer > summary');
    await page.keyboard.press('Enter');
    await waitPanel(page, 'ready');
    assert.ok(personaRequests().length >= 1 && personaRequests().every(item => item.method === 'GET' && item.token === token));
    assert.equal(await rows().count(), 25);
    assert.equal(await text(page, '#reliability-state'), '');
    const facts = await text(page, '#reliability-facts');
    assert.match(facts, /As of\s+20\d\d-/);
    assert.match(facts, /Pack\s+finance · version [0-9a-f]{12}/);
    assert.match(facts, /Eligible samples\s+256/);
    assert.match(facts, /1\.0 is neutral/);
    assert.equal(await page.locator('#reliability-personas tbody tr').first().getAttribute('data-evidence'), 'measured');
    const first = await firstPersona();
    assert.match(first, /^finance-/);
    assert.match(await text(page, '#reliability-personas tbody tr:first-child'), /\b(1\.04\d|0\.95\d)\b.*measured/);

    // Bounded pages in a stable order.
    await page.click('#reliability-pager button[data-action="next"]');
    await page.waitForFunction(name => document.querySelector('#reliability-personas tbody tr th button').textContent !== name, first);
    assert.equal(await rows().count(), 25);
    assert.match(await text(page, '#reliability-pager'), /26–50 of 256/);
    await page.click('#reliability-pager button[data-action="prev"]');
    await page.waitForFunction(name => document.querySelector('#reliability-personas tbody tr th button').textContent === name, first);
    assert.equal(await page.locator('#reliability-pager button[data-action="prev"]').isDisabled(), true);
    assert.ok(personaRequests().every(item => /limit=25/.test(item.search) && /offset=\d+/.test(item.search)));

    // A regime with no evidence says so and shows the persona-wide value a decision would use.
    await page.selectOption('#reliability-regime', 'ranging-calm');
    await page.waitForFunction(() => document.querySelector('#reliability-personas caption')?.textContent.includes('Regime ranging-calm'));
    assert.match(await text(page, '#reliability-personas tbody tr:first-child'), /persona-wide.*no regime evidence/);
    await page.selectOption('#reliability-regime', 'rising-volatile');
    await page.waitForFunction(() => document.querySelector('#reliability-personas caption')?.textContent.includes('Regime rising-volatile'));
    assert.equal(await page.locator('#reliability-personas tbody tr').first().getAttribute('data-evidence'), 'measured');
    assert.ok(personaRequests().some(item => /regime=rising-volatile/.test(item.search)));
    await page.selectOption('#reliability-regime', '');
    await page.selectOption('#reliability-sort', 'multiplier_desc');
    await page.waitForFunction(() => /1\.0\d\d/.test(document.querySelector('#reliability-personas tbody tr td:nth-child(3)').textContent));

    // One persona: global and every regime, evidence versus no evidence told apart.
    await page.locator('#reliability-personas tbody tr th button').first().click();
    await go(page, '#reliability-detail table tbody tr[data-regime="rising-volatile"]');
    assert.equal(await page.locator('#reliability-detail tbody tr').count(), 8);
    assert.equal(await page.locator('#reliability-detail tr[data-regime="rising-volatile"]').getAttribute('data-evidence'), 'measured');
    assert.equal(await page.locator('#reliability-detail tr[data-regime="falling-calm"]').getAttribute('data-evidence'), 'none');
    assert.match(await text(page, '#reliability-detail tr[data-regime="falling-calm"]'), /no evidence: uses persona-wide/);
    assert.match(await text(page, '#reliability-detail'), /Regime breakdown as of/);

    // A decision's state: resolved, unresolved, unscorable, unknown, malformed (the last makes no request).
    const lookup = async id => { await page.fill('#reliability-replay', id); await page.click('#reliability-lookup'); };
    await lookup(RESOLVED);
    await go(page, '#reliability-replay-result dl[data-state="resolved"]');
    const resolved = await text(page, '#reliability-replay-result');
    assert.ok(/State\s+Resolved/.test(resolved) && /Scored personas\s+256/.test(resolved) && /neutral 1\.000–1\.000/.test(resolved) && /0\.5 scale/.test(resolved), resolved);
    await lookup(UNRESOLVED);
    await go(page, '#reliability-replay-result dl[data-state="unresolved"]');
    assert.match(await text(page, '#reliability-replay-result'), /Unresolved: waiting for an explicit outcome[\s\S]*Outcome due/);
    await lookup(UNSCORABLE);
    await go(page, '#reliability-replay-result dl[data-state="unscorable"]');
    assert.match(await text(page, '#reliability-replay-result'), /Unscorable: no forecast target was fixed/);
    await lookup('0'.repeat(64));
    await page.waitForFunction(() => document.getElementById('reliability-replay-result').textContent === 'No such replay.');
    const before = requests.length;
    await lookup('not-a-replay-id');
    assert.match(await text(page, '#reliability-replay-result'), /64 lowercase hex characters/);
    assert.equal(requests.length, before, 'a malformed id never leaves the page');

    // A pack with no resolved outcomes: an honest empty state, not a table of neutral scores presented as measured.
    await page.selectOption('#reliability-pack', 'defense');
    await waitPanel(page, 'empty');
    assert.match(await text(page, '#reliability-state'), /^No resolved outcomes yet/);
    assert.match(await text(page, '#reliability-personas tbody tr:first-child'), /1\.000 neutral.*no evidence/);
    assert.match(await text(page, '#reliability-facts'), /Eligible samples\s+0/);
    await page.selectOption('#reliability-pack', 'finance');
    await waitPanel(page, 'ready');

    // Point-in-time: before the outcome was accepted nothing was known; a malformed cutoff never leaves the page.
    const count = requests.length;
    await page.fill('#reliability-cutoff', 'yesterday');
    await page.locator('#reliability-cutoff').dispatchEvent('change');
    await waitPanel(page, 'error');
    assert.match(await text(page, '#reliability-state'), /ISO time with a timezone/);
    assert.equal(requests.length, count);
    await page.fill('#reliability-cutoff', ORIGIN);
    await page.locator('#reliability-cutoff').dispatchEvent('change');
    await waitPanel(page, 'empty');
    assert.match(await text(page, '#reliability-facts'), /As of\s+20\d\d-\d\d-\d\dT\d\d:\d\d:00/);
    await page.fill('#reliability-cutoff', '');
    await page.locator('#reliability-cutoff').dispatchEvent('change');
    await waitPanel(page, 'ready');

    // Unavailable and error states are visible and recoverable.
    await page.route('**/api/credibility/personas?*', route => route.fulfill({status: 503, contentType: 'application/json', body: '{"detail":"Prediction service unavailable"}'}));
    await page.click('#reliability-refresh');
    await waitPanel(page, 'unavailable');
    assert.match(await text(page, '#reliability-state'), /unavailable/);
    await page.unroute('**/api/credibility/personas?*');
    await page.route('**/api/credibility/personas?*', route => route.fulfill({status: 500, contentType: 'application/json', body: '{}'}));
    await page.click('#reliability-refresh');
    await waitPanel(page, 'error');
    assert.match(await text(page, '#reliability-state'), /could not be loaded/);
    await page.unroute('**/api/credibility/personas?*');
    await page.click('#reliability-refresh');
    await waitPanel(page, 'ready');

    // Incognito: decided before any store access, cleared at once, aborted, and a late response is discarded.
    const held = deferred(); let heldRoute = null;
    await page.route('**/api/credibility/personas?*', route => { heldRoute = route; held.resolve(); });
    await page.click('#reliability-refresh');
    await held.promise;
    const duringHold = requests.length;
    await setPrivate(page, true);
    assert.equal(await panel(page), 'private');
    assert.match(await text(page, '#reliability-state'), /Hidden in Incognito Mode/);
    assert.equal(await rows().count(), 0);
    assert.equal(await page.locator('#reliability-detail').innerText(), '');
    assert.equal(await page.locator('#reliability-replay-result').innerText(), '');
    assert.equal(await page.locator('#reliability-facts').innerText(), '');
    assert.equal(await page.locator('#reliability-controls').evaluate(node => node.disabled), true);
    assert.equal(await page.locator('#reliability-replay').inputValue(), '');
    try { await heldRoute.continue(); } catch (_) { /* the aborted request may already be gone */ }
    await page.unroute('**/api/credibility/personas?*');
    await page.evaluate(id => { window.dispatchEvent(new CustomEvent('maximus-inspect-replay', {detail: {replay_id: id, pack: 'finance'}})); }, RESOLVED);
    await page.evaluate(() => document.getElementById('reliability-refresh').click());
    await page.waitForTimeout(700);  // A bounded settle: the point is that nothing arrives.
    assert.equal(await panel(page), 'private');
    assert.equal(await rows().count(), 0, 'a late response is discarded');
    assert.equal(requests.length, duringHold, 'no credibility request is made while Incognito is on');
    await setPrivate(page, false);
    await waitPanel(page, 'ready');
    assert.equal(await rows().count(), 25);

    // Desktop and phone renderings (kept under build/ by the Python side for review).
    await page.locator('#reliability-drawer').scrollIntoViewIfNeeded();
    await page.screenshot({path: SHOT.replace('mobile', 'desktop')});
    await page.setViewportSize({width: 390, height: 844});
    await page.reload();
    await page.click('#advanced');
    await waitPanel(page, 'closed');
    await page.focus('#reliability-drawer > summary');
    await page.keyboard.press('Enter');
    await waitPanel(page, 'ready');
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'no horizontal overflow');
    await page.locator('#reliability-drawer').scrollIntoViewIfNeeded();
    await page.screenshot({path: SHOT, fullPage: false});

    assert.deepEqual(errors, []);
    assert.deepEqual(outside, []);
    assert.ok(requests.every(item => item.method === 'GET' && item.token === token), 'every request is an authenticated GET');
    assert.ok(requests.every(item => !/incognito=true/.test(item.search)));
    console.log('PASS reliability HUD');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
