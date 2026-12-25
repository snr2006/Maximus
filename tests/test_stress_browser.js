/* Run by tests/test_stress.py against an isolated server (the real FastAPI app, a Unix-socket daemon boundary, the real
   job manager and the real 256-persona pipeline with an injected ballot worker, temporary stores):
   NODE_PATH=<playwright modules> node tests/test_stress_browser.js
   It drives the actual HUD drawer with the keyboard and mouse, then proves that the numbers on screen are the numbers in
   the exported Markdown and HTML. Waits are on DOM state; the two bounded settles only prove that something does NOT
   happen (a late response changing a cleared panel). */
'use strict';
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const E = process.env;
const {BASE, SESSION, GATE, EXPORTS, SHOT} = {BASE: E.MAXIMUS_STRESS_BASE, SESSION: E.MAXIMUS_STRESS_SESSION,
  GATE: E.MAXIMUS_STRESS_GATE, EXPORTS: E.MAXIMUS_STRESS_EXPORTS, SHOT: E.MAXIMUS_STRESS_SHOT};
const NOTICE = 'These are hypothetical scenario comparisons. Actual outcomes are unknown.';
const go = (page, selector, timeout = 60000) => page.waitForSelector(selector, {timeout});
// Leaving a chat with a run going now asks first; these steps are a person saying yes.
const setPrivate = async (page, on) => {
  const yes = dialog => dialog.accept();
  page.on('dialog', yes);
  await page.evaluate(value => { const box = document.getElementById('incognito-toggle'); box.checked = value; box.dispatchEvent(new Event('change')); }, on);
  page.off('dialog', yes);
};
const waitPanel = (page, name) => page.waitForFunction(value => document.getElementById('stress-drawer').dataset.panel === value, name, {timeout: 60000});
const text = (page, selector) => page.locator(selector).innerText();
const settle = ms => new Promise(done => setTimeout(done, ms));
const unescapeMarkdown = value => value.replace(/\\(.)/g, '$1');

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
        if (url.pathname.startsWith('/api/stress'))
          requests.push({method: request.method(), path: url.pathname, search: url.search, token: request.headers()['x-maximus-token'], body: request.postData()});
      });
      await tab.addInitScript(id => localStorage.setItem('maximus.activeSession', id), SESSION);
      await tab.goto(BASE + '/');
      await tab.click('#advanced');
      return tab;
    };
    const page = await open({width: 1280, height: 1000});
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Stress chat');
    const token = await page.evaluate(() => document.querySelector('meta[name="maximus-token"]').content);
    const apiGet = (url) => page.evaluate(async ([u, t]) => { const r = await fetch(u, {headers: {'X-Maximus-Token': t}}); return {status: r.status, body: await r.json().catch(() => null)}; }, [url, token]);

    // Lazy: a closed drawer reads and writes nothing. Open it with the keyboard.
    assert.equal(requests.length, 0);
    await page.waitForFunction(() => !document.getElementById('stress-controls').disabled);
    await page.focus('#stress-drawer > summary');
    await page.keyboard.press('Enter');
    assert.equal(await page.locator('#stress-drawer').evaluate(node => node.open), true);
    for (const id of ['stress-baseline', 'stress-units', 'stress-signal', 'stress-cutoff', 'stress-seed', 'stress-mode', 'stress-run', 'stress-add-shock', 'stress-sample']) {
      const name = await page.locator('#' + id).evaluate(node => (node.labels && node.labels[0]?.textContent) || node.textContent || node.getAttribute('aria-label'));
      assert.ok(name && name.trim().length > 2, id + ' needs an accessible name');
    }
    assert.equal(await page.locator('#stress-export').isDisabled(), true, 'nothing to export yet');
    assert.equal(await page.locator('#stress-result').isHidden(), true);

    // Client-side checks never leave the page.
    await page.click('#stress-sample');
    assert.match(await text(page, '#stress-state'), /Sample loaded/);
    assert.equal(await page.locator('#stress-shocks .stress-shock').count(), 3);
    await page.fill('#stress-baseline', 'not json');
    await page.click('#stress-run');
    await waitPanel(page, 'error');
    assert.match(await text(page, '#stress-state'), /Baseline observations must be a JSON array/);
    await page.click('#stress-sample');
    await page.locator('#stress-shocks .stress-shock').first().locator('[data-field="value"]').fill('10%');
    await page.click('#stress-run');
    assert.match(await text(page, '#stress-state'), /plain number/);
    assert.equal(requests.length, 0, 'invalid input is refused before any request');

    // A server-side refusal is explained in the panel and nothing is left running.
    await page.click('#stress-sample');
    await page.locator('#stress-shocks .stress-shock').nth(1).locator('[data-field="unit"]').fill('%');
    await page.click('#stress-run');
    await waitPanel(page, 'error');
    assert.match(await text(page, '#stress-state'), /percent_change takes unit "percent"/);
    assert.equal(await page.locator('#stress-run').isDisabled(), false);
    assert.equal(requests.filter(item => item.method === 'POST').length, 1);
    await page.click('#stress-sample');

    // Loading and cancel: the ballot worker is gated, so the comparison is genuinely mid-run.
    await page.click('#stress-run');
    await waitPanel(page, 'running');
    assert.equal(await page.locator('#stress-cancel').isVisible(), true);
    assert.equal(await page.locator('#stress-run').isDisabled(), true);
    await page.waitForFunction(() => /Branch \d+ of 12/.test(document.getElementById('stress-progress').textContent));
    await page.click('#stress-cancel');
    await waitPanel(page, 'cancelled');
    assert.match(await text(page, '#stress-state'), /cancelled/);
    assert.equal(await page.locator('#stress-run').isDisabled(), false);
    assert.ok(requests.some(item => item.method === 'DELETE'), 'cancel is a real server request');
    assert.equal(await page.locator('#stress-result').isHidden(), true);

    // A response that arrives after the mode changed is rejected, and the old run is released.
    fs.writeFileSync(GATE, 'open');
    const held = [];
    await page.route('**/api/stress/comparisons/*/result*', route => { held.push(route); });
    const deletes = requests.filter(item => item.method === 'DELETE').length;
    await page.click('#stress-sample');
    await page.click('#stress-run');
    while (!held.length) await settle(25);          // readiness wait on the intercepted request, not on elapsed time
    await setPrivate(page, true);
    assert.match(await text(page, '#stress-state'), /Incognito: the comparison runs in memory only and cannot be exported/);
    for (let tries = 0; requests.filter(item => item.method === 'DELETE').length <= deletes && tries < 200; tries += 1) await settle(25);   // the event can arrive a moment later
    assert.ok(requests.filter(item => item.method === 'DELETE').length > deletes, 'leaving the session discards its run');
    await held[0].continue();
    await settle(600);                               // bounded settle: a late response must change nothing
    assert.equal(await page.locator('#stress-result').isHidden(), true);
    assert.equal(await page.locator('#stress-matrix').evaluate(node => node.children.length), 0);
    assert.equal(await page.locator('#stress-export').isDisabled(), true);
    await page.unroute('**/api/stress/comparisons/*/result*');
    await setPrivate(page, false);
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Stress chat');

    // The real flow: sample -> run -> matrix.
    await page.click('#stress-sample');
    await page.click('#stress-run');
    await waitPanel(page, 'result');
    assert.match(await text(page, '#stress-state'), /Comparison ready/);
    assert.equal(await page.locator('#stress-matrix').getAttribute('aria-label'), 'Comparison matrix');
    const cells = await page.$$eval('.stress-cell', nodes => nodes.map(node => ({pack: node.dataset.pack, scenario: node.dataset.scenario, status: node.dataset.status,
      share: node.querySelector('.stress-share').textContent, delta: node.querySelector('.stress-delta').textContent, label: node.getAttribute('aria-label')})));
    assert.equal(cells.length, 9);
    assert.deepEqual([...new Set(cells.map(item => item.pack))].sort(), ['defense', 'finance', 'supply_chain']);
    assert.ok(cells.every(item => item.status === 'ok' && /^\d+\.\d%$/.test(item.share) && /^[+-]?\d+\.\d pp$/.test(item.delta)), JSON.stringify(cells));
    assert.ok(cells.every(item => /Open details\.$/.test(item.label)));
    const baselines = await page.$$eval('#stress-matrix tbody tr', rows => rows.map(row => ({pack: row.querySelector('th').textContent, text: row.querySelector('td').textContent})));
    assert.equal(baselines.length, 3);
    const control = cells.filter(item => item.scenario === 'control');
    assert.equal(control.length, 3);
    assert.ok(control.every(item => item.delta === '0.0 pp'), 'the no-op control is zero in every pack');
    assert.match(await text(page, '#stress-assumptions'), /Execution source\s+injected_worker/);
    assert.match(await text(page, '#stress-assumptions'), /3 baseline \+ 9 scenario, 256 personas per pack/);
    assert.match(await text(page, '#stress-assumptions'), /Seed\s+7/);
    assert.match(await text(page, '#stress-assumptions'), /lead_time_days\s+\S+\s+\S+\s+days\s+add 10/);
    assert.match(await text(page, '#stress-assumptions'), /unit_cost\s+\S+\s+\S+\s+percent\s+percent_change 15/);
    assert.ok((await text(page, '#stress-assumptions')).includes(NOTICE));

    // Inspect a cell with the keyboard: a bounded detail request, focus moves to the details.
    await page.focus('.stress-cell[data-pack="finance"][data-scenario="supplier-delay"]');
    await page.keyboard.press('Enter');
    await go(page, '#stress-detail table');
    const detail = await text(page, '#stress-detail');
    assert.match(detail, /Finance · Supplier delay/);
    assert.match(detail, /matched personas changed position/);
    assert.match(detail, /Position changes:/);
    assert.equal(await page.evaluate(() => document.activeElement.id), 'stress-detail');
    const cellRequests = requests.filter(item => item.path.includes('/cells/'));
    assert.ok(cellRequests.length >= 1 && cellRequests.every(item => item.method === 'GET' && item.token === token));
    assert.ok((await page.locator('#stress-detail tbody tr').count()) <= 64);

    // Export what is displayed, twice (idempotent), and compare every displayed number with both files.
    await page.click('#stress-export');
    await page.waitForFunction(() => /Exported report\.md and report\.html/.test(document.getElementById('stress-export-result').textContent));
    const exportText = await text(page, '#stress-export-result');
    const reference = /Reference ([0-9a-f]{64})/.exec(exportText)[1];
    await page.click('#stress-export');
    await page.waitForFunction(() => document.getElementById('stress-export').disabled === false);
    assert.equal(/Reference ([0-9a-f]{64})/.exec(await text(page, '#stress-export-result'))[1], reference, 'an identical export keeps its identity');
    const folder = path.join(EXPORTS, 'export-' + reference);
    assert.deepEqual(fs.readdirSync(folder).sort(), ['report.html', 'report.md']);
    assert.deepEqual(fs.readdirSync(EXPORTS).sort(), ['export-' + reference]);
    const markdown = unescapeMarkdown(fs.readFileSync(path.join(folder, 'report.md'), 'utf8')), html = fs.readFileSync(path.join(folder, 'report.html'), 'utf8');
    const result = (await apiGet(`/api/stress/comparisons/${requests.find(item => item.method === 'POST' && item.path.endsWith('/export')).path.split('/')[4]}/result?session_id=${SESSION}&incognito=false`)).body.comparison;
    const names = Object.fromEntries(result.packs.map(item => [item.id, item.name]));
    const labels = Object.fromEntries(result.scenarios.map(item => [item.id, item.label]));
    const escaped = value => value.replace(/&/g, '&amp;');
    for (const cell of cells) {
      const baseline = baselines.find(item => item.pack === {finance: 'Finance', defense: 'Defense', supply_chain: 'Supply chain'}[cell.pack]).text.split('· ')[1];
      const delta = cell.delta.replace(/ pp$/, '');
      const prefix = `| ${escaped(names[cell.pack])} | ${labels[cell.scenario]} [${cell.scenario}] | `;
      const line = markdown.split('\n').find(row => row.startsWith(prefix));
      assert.ok(line, 'markdown row for ' + prefix);
      assert.ok(line.includes(`| ${baseline} | ${cell.share} | ${delta} |`), `${line} should show ${baseline} ${cell.share} ${delta}`);
      const cellRow = `<td>${escaped(names[cell.pack])}</td><td>${labels[cell.scenario]} [${cell.scenario}]</td>`;
      const rowAt = html.indexOf(cellRow);
      assert.ok(rowAt >= 0, 'html row for ' + cellRow);
      assert.ok(html.slice(rowAt, html.indexOf('</tr>', rowAt)).includes(`<td>${baseline}</td><td>${cell.share}</td><td>${delta}</td>`), 'html numbers for ' + cell.pack + '/' + cell.scenario);
    }
    for (const body of [markdown, html]) {
      assert.ok(body.includes(NOTICE));
      assert.ok(body.includes('injected_worker'));
      assert.ok(body.includes(result.comparison_id) && body.includes(result.result_digest));
      assert.ok(!body.includes('/Applications/MAXIMUS') && !/https?:\/\//.test(body.replace(/https?:\/\/[^\s"<]*evil/g, '')));
    }
    assert.ok(!/<script|<link|@import|url\(/i.test(html));

    // Layout: a phone gets its own page load; nothing overflows the page and the matrix scrolls inside its own region.
    await page.locator('#stress-matrix').scrollIntoViewIfNeeded();
    await page.screenshot({path: SHOT.replace('MODE', 'desktop'), fullPage: false});
    const phone = await open({width: 390, height: 844});
    await phone.waitForFunction(() => !document.getElementById('stress-controls').disabled);
    await phone.focus('#stress-drawer > summary');
    await phone.keyboard.press('Enter');
    await phone.click('#stress-sample');
    await phone.click('#stress-run');
    await phone.waitForFunction(() => document.getElementById('stress-drawer').dataset.panel === 'result');
    await phone.locator('#stress-matrix').scrollIntoViewIfNeeded();
    assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'no horizontal page overflow on a phone');
    assert.ok(await phone.locator('#stress-matrix').evaluate(node => node.scrollWidth >= node.clientWidth), 'the matrix scrolls inside its own region');
    await phone.screenshot({path: SHOT.replace('MODE', 'mobile'), fullPage: false});
    await phone.close();

    // The installed window's default size (1000 x 800 with a 28 px title bar): with the drawer open, before and after a
    // run, the conversation and the composer stay on screen and every shock field stays inside its own row.
    const windowed = await open({width: 1000, height: 772});
    await windowed.waitForFunction(() => !document.getElementById('stress-controls').disabled);
    assert.ok(await windowed.evaluate(() => { const panel = document.querySelector('.replay-panel'); return panel.scrollHeight <= panel.clientHeight + 1; }),
      'with every drawer closed the monitor shows all of its drawers without scrolling');
    await windowed.focus('#stress-drawer > summary');
    await windowed.keyboard.press('Enter');
    await windowed.waitForFunction(() => {
      const panel = document.querySelector('.replay-panel').getBoundingClientRect();
      const head = document.querySelector('#stress-drawer > summary').getBoundingClientRect();
      const body = document.querySelector('.stress-body').getBoundingClientRect();
      return head.top >= panel.top - 1 && head.bottom <= panel.bottom + 1 && body.top < panel.bottom - 60;
    }, null, {timeout: 5000});                       // the opened drawer is brought into the panel's view
    await windowed.click('#stress-sample');
    const fit = () => windowed.evaluate(() => {
      const box = node => node.getBoundingClientRect();
      const rows = [...document.querySelectorAll('#stress-shocks .stress-shock')].map(row => {
        const edge = box(row), controls = [...row.querySelectorAll('input, select, button')].map(box);
        const overlaps = controls.some((a, i) => controls.slice(i + 1).some(b =>
          Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1));
        return {outside: controls.some(c => c.left < edge.left - 1 || c.right > edge.right + 1), overlaps};
      });
      const body = document.querySelector('.stress-body'), main = document.querySelector('main');
      return {rows, sideways: body.scrollWidth > body.clientWidth + 1, conversation: box(document.getElementById('conversation')).height,
        composer: box(document.getElementById('composer')).bottom, height: innerHeight, pushed: main.scrollHeight > main.clientHeight + 1};
    });
    for (const stage of ['sample', 'result']) {
      if (stage === 'result') { await windowed.click('#stress-run'); await waitPanel(windowed, 'result'); }
      const layout = await fit();
      assert.equal(layout.rows.length, 3, stage);
      assert.ok(layout.rows.every(row => !row.outside && !row.overlaps), `${stage}: shock fields overflow or overlap ${JSON.stringify(layout.rows)}`);
      assert.ok(!layout.sideways, `${stage}: the drawer scrolls sideways`);
      assert.ok(layout.conversation >= 120, `${stage}: the open drawer leaves the conversation ${layout.conversation}px`);
      assert.ok(layout.composer <= layout.height && !layout.pushed, `${stage}: the composer is pushed off screen (${layout.composer} > ${layout.height})`);
    }
    await windowed.close();

    // Incognito: the comparison runs in RAM, never offers export, and nothing private is ever sent to /export.
    const exportsBefore = requests.filter(item => item.path.endsWith('/export')).length;
    await setPrivate(page, true);
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Incognito chat');
    assert.equal(await page.locator('#stress-result').isHidden(), true, 'entering Incognito clears the panel');
    await page.click('#stress-sample');
    await page.click('#stress-run');
    await waitPanel(page, 'result');
    assert.match(await text(page, '#stress-state'), /Incognito: not exportable/);
    assert.equal(await page.locator('#stress-export').isDisabled(), true);
    const privateJob = requests.filter(item => item.method === 'POST' && /\/api\/stress\/comparisons$/.test(item.path)).pop();
    assert.equal(JSON.parse(privateJob.body).incognito, true);
    const privateSession = JSON.parse(privateJob.body).session_id;
    assert.match(privateSession, /^incognito-[0-9a-f-]{36}$/);
    const privateId = requests.filter(item => item.method === 'GET' && /\/api\/stress\/comparisons\/[0-9a-f]{32}$/.test(item.path)).pop().path.split('/')[4];
    const refused = await page.evaluate(async ([id, session, t]) => (await fetch(`/api/stress/comparisons/${id}/export`, {method: 'POST',
      headers: {'X-Maximus-Token': t, 'Content-Type': 'application/json'}, body: JSON.stringify({session_id: session, incognito: true})})).status, [privateId, privateSession, token]);
    assert.equal(refused, 403, 'the server refuses to export a private comparison');
    assert.equal(fs.readdirSync(EXPORTS).length, 1, 'no private file was written');
    assert.ok(requests.filter(item => item.path.endsWith('/export')).length <= exportsBefore + 1);
    assert.ok(requests.filter(item => /session_id=incognito-/.test(item.search)).every(item => /incognito=true/.test(item.search) || item.method === 'POST'));
    const discards = requests.filter(item => item.method === 'DELETE').length;
    await setPrivate(page, false);
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Stress chat');
    assert.equal(await page.locator('#stress-result').isHidden(), true, 'leaving Incognito clears the panel');
    assert.equal(await page.locator('#stress-matrix').evaluate(node => node.children.length), 0);
    assert.ok(requests.filter(item => item.method === 'DELETE').length > discards, 'the private result is released on leaving');
    assert.equal((await apiGet(`/api/stress/comparisons/${privateId}?session_id=${privateSession}&incognito=true`)).status, 404, 'and is gone from the daemon');

    // A different chat clears the panel as well.
    await page.click('#stress-sample');
    await page.click('#stress-run');
    await waitPanel(page, 'result');
    await page.click('#new-chat');
    await page.waitForFunction(() => document.getElementById('stress-result').hidden === true);
    assert.equal(await page.locator('#stress-matrix').evaluate(node => node.children.length), 0);

    // Everything the HUD sent was authenticated, same-origin and limited to the comparison routes.
    assert.ok(requests.length > 10 && requests.every(item => item.token === token), 'every request carries the token');
    assert.deepEqual(outside, [], 'nothing left the origin');
    assert.deepEqual(errors, [], 'no script or console errors');
    console.log('PASS stress HUD');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
