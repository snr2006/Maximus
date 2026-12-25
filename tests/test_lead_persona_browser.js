/* Run by tests/test_lead_persona.py against an isolated server (the real FastAPI app, a Unix-socket daemon boundary, the
   real job manager and LeadSimulator with an injected deterministic model stand-in, temporary stores):
   NODE_PATH=<playwright modules> node tests/test_lead_persona_browser.js
   It drives the actual Multiverse Monitor drawer: the keyboard persona picker, a run held mid-review (reviews after the
   first 60 wait for a gate file), ordinary chat during that run, cancellation, late responses, a complete result in the
   required order, a phone-width window and an Incognito run. Waits are on DOM state; the one bounded settle only proves
   that something does NOT happen (a late response changing a cleared panel). */
'use strict';
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const E = process.env;
const {BASE, SESSION, GATE, SHOT} = {BASE: E.MAXIMUS_LEAD_BASE, SESSION: E.MAXIMUS_LEAD_SESSION, GATE: E.MAXIMUS_LEAD_GATE, SHOT: E.MAXIMUS_LEAD_SHOT};
const LEAD = 'supply_chain-logistics-002';
const EXAMPLE = 'Our supplier’s delivery slipped from 5 days to 12 days. Propose a response that keeps the next shipment on schedule.';
const NOTICE = 'Simulated advice from local personas. It is not a decision, and no action was taken.';
// Leaving a chat with a run going now asks first; these steps are a person saying yes.
const setPrivate = async (page, on) => {
  const yes = dialog => dialog.accept();
  page.on('dialog', yes);
  await page.evaluate(value => { const box = document.getElementById('incognito-toggle'); box.checked = value; box.dispatchEvent(new Event('change')); }, on);
  page.off('dialog', yes);
};
const waitPanel = (page, ...names) => page.waitForFunction(values => values.includes(document.getElementById('lead-drawer').dataset.panel), names, {timeout: 60000});
const text = (page, selector) => page.locator(selector).evaluate(node => node.textContent);   // DOM text, not CSS-transformed
const settle = ms => new Promise(done => setTimeout(done, ms));
const until = async (check, what, limit = 30000) => {    // bounded readiness wait on test-side state
  for (const start = Date.now(); !(await check());) { if (Date.now() - start > limit) throw new Error('timed out waiting for ' + what); await settle(25); }
};
const fieldsFit = tab => tab.evaluate(() => {     // every field stays inside the form (no clipped or overflowing control)
  const box = document.getElementById('lead-controls').getBoundingClientRect();
  return [...document.querySelectorAll('#lead-controls input, #lead-controls select, #lead-controls textarea')]
    .every(node => { const r = node.getBoundingClientRect(); return r.left >= box.left - .5 && r.right <= box.right + .5; });
});
const fact = async (page, box, name) => page.locator(`${box} dt`, {hasText: name}).first().evaluate(node => node.nextElementSibling.textContent);

(async () => {
  const browser = await chromium.launch({headless: true, args: ['--renderer-process-limit=2'],
    executablePath: E.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try {
    const errors = [], requests = [], outside = [];
    const open = async viewport => {
      const tab = await browser.newPage({viewport});
      tab.setDefaultTimeout(60000);
      tab.on('pageerror', error => errors.push(error.message));
      tab.on('console', message => { if (message.type() === 'error' && !/^Failed to load resource/.test(message.text())) errors.push(message.text()); });
      tab.on('request', request => {
        const url = new URL(request.url());
        if (url.origin !== BASE) { outside.push(url.origin); return; }
        if (url.pathname.startsWith('/api/lead'))
          requests.push({method: request.method(), path: url.pathname, search: url.search, token: request.headers()['x-maximus-token'], body: request.postData()});
      });
      await tab.addInitScript(id => localStorage.setItem('maximus.activeSession', id), SESSION);
      await tab.goto(BASE + '/');
      await tab.click('#advanced');
      await tab.waitForFunction(() => document.getElementById('chat-title').textContent === 'Lead chat');
      await tab.waitForFunction(() => !document.getElementById('lead-controls').disabled);
      return tab;
    };
    const openDrawer = async tab => {
      await tab.focus('#lead-drawer > summary');
      await tab.keyboard.press('Enter');
      assert.equal(await tab.locator('#lead-drawer').evaluate(node => node.open), true);
    };
    const pickById = async (tab, id) => {
      await tab.locator('#lead-search').fill(id);
      await tab.waitForFunction(value => document.querySelectorAll('#lead-options [role="option"]').length === 1
        && document.querySelector('#lead-options [role="option"]').dataset.persona === value, id);
      await tab.locator('#lead-search').press('Enter');
      await tab.waitForFunction(value => document.getElementById('lead-selected').textContent.startsWith('Lead: ' + value + ' · '), id);
    };
    const page = await open({width: 1280, height: 1000});
    const token = await page.evaluate(() => document.querySelector('meta[name="maximus-token"]').content);
    const apiGet = url => page.evaluate(async ([u, t]) => { const r = await fetch(u, {headers: {'X-Maximus-Token': t}}); return {status: r.status, body: await r.json().catch(() => null)}; }, [url, token]);

    // A closed drawer requests nothing. Open it with the keyboard; every control has an accessible name.
    assert.equal(requests.length, 0);
    await openDrawer(page);
    for (const id of ['lead-pack', 'lead-seed', 'lead-search', 'lead-brief', 'lead-run', 'lead-example']) {
      const name = await page.locator('#' + id).evaluate(node => (node.labels && node.labels[0]?.textContent) || node.textContent || node.getAttribute('aria-label'));
      assert.ok(name && name.trim().length > 2, id + ' needs an accessible name');
    }
    assert.equal(await page.locator('#lead-seed').inputValue(), '7', 'the existing seed convention');
    assert.ok(await fieldsFit(page), 'every field fits the form on a desktop window');
    assert.equal(await page.locator('#lead-result').isHidden(), true);

    // Client-side checks never leave the page.
    await page.click('#lead-run');
    await waitPanel(page, 'error');
    assert.match(await text(page, '#lead-state'), /Choose a lead persona from the list first/);
    assert.equal(requests.filter(item => item.method === 'POST').length, 0, 'invalid input is refused before any request');

    // The picker, by keyboard: search by role, move with the arrows, choose with Enter, close with Escape.
    await page.focus('#lead-search');
    await page.keyboard.type('risk');
    await page.waitForFunction(() => document.querySelectorAll('#lead-options [role="option"]').length === 40);
    const riskOptions = await page.$$eval('#lead-options [role="option"]', nodes => nodes.map(node => ({id: node.dataset.persona, text: node.textContent})));
    assert.ok(riskOptions.every(item => /risk/i.test(item.text) && item.id.startsWith('finance-')), JSON.stringify(riskOptions.slice(0, 3)));
    assert.match(await text(page, '#lead-options'), /Showing 40 of \d+ matches/);
    assert.equal(await page.locator('#lead-search').getAttribute('aria-expanded'), 'true');
    assert.ok(await page.locator('#lead-options .lead-option').first().evaluate(node => node.querySelector('.lead-role').textContent.length > 0 && node.querySelector('.lead-focus').textContent.length > 0), 'options show role and focus');
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowDown');
    assert.equal(await page.locator('#lead-search').getAttribute('aria-activedescendant'), 'lead-option-' + riskOptions[1].id);
    assert.equal(await page.locator('#lead-option-' + riskOptions[1].id).getAttribute('aria-selected'), 'true');
    await page.keyboard.press('Enter');
    assert.match(await text(page, '#lead-selected'), new RegExp('^Lead: ' + riskOptions[1].id + ' · '));
    assert.equal(await page.locator('#lead-search').getAttribute('aria-expanded'), 'false');
    await page.keyboard.press('ArrowDown');
    assert.equal(await page.locator('#lead-options').isHidden(), false);
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#lead-options').isHidden(), true);
    assert.equal(await page.locator('#lead-drawer').evaluate(node => node.open), true, 'Escape closes the list, not the drawer');
    await page.locator('#lead-search').fill('no such persona here');
    await page.waitForFunction(() => /No persona matches/.test(document.getElementById('lead-options').textContent));
    assert.equal(await text(page, '#lead-selected'), 'No lead selected.', 'editing the search clears the lead');

    // Switching packs clears the selected lead; a mouse choice works too.
    await pickById(page, 'finance-quant-001');
    await page.selectOption('#lead-pack', 'supply_chain');
    assert.equal(await text(page, '#lead-selected'), 'No lead selected.');
    assert.equal(await page.locator('#lead-search').inputValue(), '');
    await page.focus('#lead-search');
    await page.keyboard.type('logistics');
    await page.waitForFunction(() => document.querySelectorAll('#lead-options [role="option"]').length > 0
      && [...document.querySelectorAll('#lead-options [role="option"]')].every(node => node.dataset.persona.startsWith('supply_chain-')));
    const third = await page.locator('#lead-options [role="option"]').nth(2).getAttribute('data-persona');
    await page.locator('#lead-options [role="option"]').nth(2).click();
    assert.match(await text(page, '#lead-selected'), new RegExp('^Lead: ' + third + ' · '));
    await pickById(page, LEAD);
    await page.click('#lead-example');
    assert.equal(await page.locator('#lead-brief').inputValue(), EXAMPLE);
    const catalogRequests = requests.filter(item => item.path === '/api/lead/personas');
    assert.deepEqual(catalogRequests.map(item => new URLSearchParams(item.search).get('pack')), ['finance', 'supply_chain'], 'each catalog is fetched once');

    // A run held mid-review: progress is visible at once and counts reviews as n / 255.
    await page.click('#lead-run');
    assert.ok(['queued', 'drafting', 'reviewing'].includes(await page.locator('#lead-drawer').getAttribute('data-panel')));
    assert.ok((await text(page, '#lead-progress')).length > 0, 'progress shows immediately');
    assert.equal(await page.locator('#lead-cancel').isVisible(), true);
    assert.equal(await page.locator('#lead-run').isDisabled(), true);
    await page.waitForFunction(() => /^Reviewing 60 \/ 255$/.test(document.getElementById('lead-progress').textContent));
    assert.equal(await page.locator('#lead-drawer').getAttribute('data-panel'), 'reviewing');
    const submitted = JSON.parse(requests.find(item => item.method === 'POST').body);
    assert.deepEqual(submitted, {session_id: SESSION, incognito: false, request: {pack: 'supply_chain', lead_id: LEAD, brief: EXAMPLE, seed: 7}});

    // Ordinary chat stays usable while the simulation is active, and so do typing and scrolling in the panel.
    await page.locator('#chat-input').fill('Hello while the simulation runs');
    assert.equal(await page.locator('#chat-input').inputValue(), 'Hello while the simulation runs');
    await page.locator('#send-btn').click();
    await page.getByText('Fixture reply: Hello while the simulation runs', {exact: true}).waitFor();
    await page.waitForFunction(() => !document.getElementById('chat-input').disabled);
    assert.equal(await text(page, '#lead-progress'), 'Reviewing 60 / 255', 'the run is still held mid-review');
    await page.locator('#lead-brief').press('End');
    await page.locator('.lead-body').hover();
    await page.mouse.wheel(0, 200);
    await page.mouse.wheel(0, -200);

    // Cancel: the run stops and reports exactly what returned.
    await page.click('#lead-cancel');
    await waitPanel(page, 'cancelled');
    assert.match(await text(page, '#lead-state'), /^Cancelled: cancelled during review after 60 of 255 reviews returned\.$/);
    assert.ok(requests.some(item => item.method === 'DELETE'), 'cancel is a real server request');
    assert.match(await text(page, '#lead-participation'), /60 of 255 reviewers returned/);
    assert.equal(await fact(page, '#lead-participation', 'Not completed'), '195');
    assert.equal(await fact(page, '#lead-details', 'Replay'), 'none (only complete runs are recorded)');
    assert.equal(await page.locator('#lead-run').isDisabled(), false);
    assert.equal(await page.locator('#lead-cancel').isHidden(), true);

    // A response that arrives after the mode changed is ignored, and the old run is released.
    fs.writeFileSync(GATE, 'open');
    const held = [];
    await page.route('**/api/lead/simulations/*/result*', route => { held.push(route); });
    const deletes = requests.filter(item => item.method === 'DELETE').length;
    await page.click('#lead-run');
    while (!held.length) await settle(25);          // readiness wait on the intercepted request, not on elapsed time
    await setPrivate(page, true);
    await page.waitForFunction(() => /Incognito: the simulation and its replay stay in memory only/.test(document.getElementById('lead-state').textContent));
    await until(() => requests.filter(item => item.method === 'DELETE').length > deletes, 'leaving the session discards its run');
    await held[0].continue();
    await settle(600);                               // bounded settle: a late response must change nothing
    assert.equal(await page.locator('#lead-result').isHidden(), true);
    assert.equal(await page.locator('#lead-proposal').evaluate(node => node.children.length), 0);
    await page.unroute('**/api/lead/simulations/*/result*');
    await setPrivate(page, false);
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Lead chat');

    // The complete flow: proposal first, then consensus, the strongest dissent, participation and run details.
    await page.click('#lead-run');
    await waitPanel(page, 'complete');
    assert.match(await text(page, '#lead-state'), /^Completed\.$/);
    const tops = await page.$$eval('#lead-result > section', nodes => nodes.map(node => [node.id, node.getBoundingClientRect().top]));
    assert.deepEqual(tops.map(item => item[0]), ['lead-proposal', 'lead-consensus', 'lead-dissent', 'lead-participation', 'lead-details']);
    assert.ok(tops.every((item, index) => !index || item[1] > tops[index - 1][1]), 'the sections appear in order');
    assert.match(await text(page, '#lead-proposal h4'), new RegExp('^Proposal by ' + LEAD + ' \\('));
    assert.equal(await text(page, '#lead-proposal .lead-summary'), 'Expedite the next shipment by air and qualify a second supplier.');
    assert.equal(await page.locator('#lead-proposal ol li').count(), 2);
    const job = requests.filter(item => item.method === 'GET' && /\/api\/lead\/simulations\/[0-9a-f]{32}\/result$/.test(item.path)).pop().path.split('/')[4];
    const sim = (await apiGet(`/api/lead/simulations/${job}/result?session_id=${SESSION}&incognito=false`)).body.simulation;
    assert.equal(await text(page, '#lead-consensus .lead-verdict'), sim.display.verdict);
    assert.equal(await page.locator('#lead-consensus .lead-verdict').getAttribute('data-position'), sim.consensus.position);
    assert.equal(await fact(page, '#lead-consensus', 'Weighted support'), sim.display.support_share);
    assert.match(sim.display.support_share, /^\d+\.\d%$/);
    assert.equal(await fact(page, '#lead-consensus', 'Votes'), sim.display.votes);
    assert.ok((await text(page, '#lead-consensus')).includes(sim.display.denominator));
    assert.equal(await text(page, '#lead-dissent h4'), sim.dissent.label);
    const reasons = await page.$$eval('#lead-dissent .lead-reason', nodes => nodes.map(node => node.textContent));
    assert.deepEqual(reasons, sim.dissent.reasons.map(item => item.reason));
    assert.ok(reasons.length >= 1);
    assert.equal(await fact(page, '#lead-participation', 'Assigned reviewers'), '255 (the lead is not among them)');
    const votes = Number(await fact(page, '#lead-participation', 'Usable votes')), abstain = Number(await fact(page, '#lead-participation', 'Abstentions'));
    assert.equal(votes + abstain, 255, 'every assigned reviewer is accounted for');
    assert.equal(votes, sim.participation.vote);
    assert.equal(await fact(page, '#lead-details', 'Seed'), '7');
    assert.equal(await fact(page, '#lead-details', 'Source'), 'injected_worker');
    // The run whose late response was ignored above completed on the server with the same inputs and seed, so this
    // run is recorded as reproducing it exactly.
    const replay = await fact(page, '#lead-details', 'Replay');
    assert.equal(replay, sim.replay.id + ' · verified · reproduces an earlier run exactly');
    assert.equal(sim.replay.reproduces, true);
    assert.ok((await text(page, '#lead-details')).includes(NOTICE));
    await page.locator('#lead-result').scrollIntoViewIfNeeded();
    await page.screenshot({path: SHOT.replace('MODE', 'desktop'), fullPage: false});

    // A phone-width window: its own page load, nothing overflows, the option list stacks to one column.
    const phone = await open({width: 390, height: 844});
    await openDrawer(phone);
    await phone.selectOption('#lead-pack', 'supply_chain');
    await phone.focus('#lead-search');
    await phone.keyboard.type('climate');
    await phone.waitForFunction(() => document.querySelectorAll('#lead-options [role="option"]').length > 0);
    assert.equal(await phone.locator('#lead-options .lead-option').first().evaluate(node => getComputedStyle(node).gridTemplateColumns.trim().split(/\s+/).length), 1);
    assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'no horizontal overflow with the list open');
    assert.ok(await fieldsFit(phone), 'every field fits the form on a phone');
    await pickById(phone, LEAD);
    await phone.click('#lead-example');
    await phone.click('#lead-run');
    await phone.waitForFunction(() => document.getElementById('lead-drawer').dataset.panel === 'complete');
    assert.equal(await fact(phone, '#lead-details', 'Replay'), sim.replay.id + ' · verified · reproduces an earlier run exactly');
    await phone.locator('#lead-result').scrollIntoViewIfNeeded();
    assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'no horizontal page overflow on a phone');
    assert.ok(await phone.evaluate(() => [...document.querySelectorAll('#lead-result *')].every(node => node.getBoundingClientRect().right <= window.innerWidth + 1)), 'the result fits the width');
    await phone.screenshot({path: SHOT.replace('MODE', 'narrow'), fullPage: false});
    await phone.close();

    // Incognito: the run and its replay stay in memory, and leaving releases them.
    await setPrivate(page, true);
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Incognito chat');
    assert.equal(await page.locator('#lead-result').isHidden(), true, 'entering Incognito clears the panel');
    await page.click('#lead-run');
    await waitPanel(page, 'complete');
    assert.match(await fact(page, '#lead-details', 'Replay'), /^[0-9a-f]{64} \(temporary, this session only\) · verified$/);
    const privateJob = requests.filter(item => item.method === 'POST').pop();
    assert.equal(JSON.parse(privateJob.body).incognito, true);
    const privateSession = JSON.parse(privateJob.body).session_id;
    assert.match(privateSession, /^incognito-[0-9a-f-]{36}$/);
    const privateId = requests.filter(item => item.method === 'GET' && /\/api\/lead\/simulations\/[0-9a-f]{32}$/.test(item.path)).pop().path.split('/')[4];
    assert.ok(requests.filter(item => /session_id=incognito-/.test(item.search)).every(item => /incognito=true/.test(item.search)));
    const discards = requests.filter(item => item.method === 'DELETE').length;
    await setPrivate(page, false);
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Lead chat');
    assert.equal(await page.locator('#lead-result').isHidden(), true, 'leaving Incognito clears the panel');
    await until(() => requests.filter(item => item.method === 'DELETE').length > discards, 'the private result to be released on leaving');
    await until(async () => (await apiGet(`/api/lead/simulations/${privateId}?session_id=${privateSession}&incognito=true`)).status === 404, 'the private run to leave the daemon');

    // A different chat clears the panel as well.
    await page.click('#lead-run');
    await waitPanel(page, 'complete');
    await page.click('#new-chat');
    await page.waitForFunction(() => document.getElementById('lead-result').hidden === true);
    assert.equal(await page.locator('#lead-proposal').evaluate(node => node.children.length), 0);

    // Everything the panel sent was authenticated, same-origin and limited to the lead routes.
    assert.ok(requests.length > 10 && requests.every(item => item.token === token), 'every request carries the token');
    assert.ok(requests.every(item => /^\/api\/lead\/(personas|simulations(\/[0-9a-f]{32}(\/result)?)?)$/.test(item.path)), JSON.stringify(requests.map(item => item.path)));
    assert.deepEqual(outside, [], 'nothing left the origin');
    assert.deepEqual(errors, [], 'no script or console errors');
    console.log('PASS lead persona HUD');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
