/* Run by tests/test_real_benchmark.py: NODE_PATH=<playwright modules> node tests/test_calibration_drawer_browser.js
   Headless Chrome, fixture responses only (MAXIMUS_DRAWER_FIXTURES), no daemon, network or saved data. */
'use strict';
const {chromium} = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.join(__dirname, '..');
const base = 'http://127.0.0.1:8131';
const policy = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'";
const DISCLAIMER = 'These results apply only to the historical dataset and evaluation window shown. They do not establish reliability on other datasets or future outcomes.';
const fixtures = JSON.parse(fs.readFileSync(process.env.MAXIMUS_DRAWER_FIXTURES, 'utf8'));
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done; }); return {promise, resolve}; };

async function open(browser, handler) {
  const page = await browser.newPage({viewport: {width: 1200, height: 900}});
  const errors = [], requests = [], outside = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== base) { outside.push(url.origin); return route.abort(); }
    if (url.pathname === '/') return route.fulfill({contentType: 'text/html', headers: {'Content-Security-Policy': policy},
      body: fs.readFileSync(path.join(root, 'ui/templates/chat.html'), 'utf8').replace('{{ token }}', 'fixture-token')});
    if (url.pathname.startsWith('/assets/')) return route.fulfill({
      contentType: url.pathname.endsWith('.js') ? 'application/javascript' : 'text/css',
      body: url.pathname.endsWith('highlight.css') ? '' : fs.readFileSync(path.join(root, 'ui/static', url.pathname.slice(8)), 'utf8')});
    if (url.pathname.startsWith('/api/evaluation/')) {
      assert.equal(request.headers()['x-maximus-token'], 'fixture-token');
      requests.push(url.pathname + url.search);
      return handler(route, url);
    }
    if (url.pathname === '/api/sessions') return route.fulfill({json: []});
    if (url.pathname === '/api/replay' || url.pathname.endsWith('/events') || url.pathname.endsWith('/swarm'))
      return route.fulfill({contentType: 'text/event-stream', body: ''});
    return route.fulfill({status: 404, body: 'missing'});
  });
  await page.goto(base + '/');
  await page.click('#advanced');
  await page.waitForSelector('#calibration-drawer');
  return {page, errors, requests, outside};
}
const text = (page, selector) => page.locator(selector).innerText();
const list = [fixtures.classification_summary, fixtures.regression_summary];
const detailFor = id => id === fixtures.classification_summary.report_id ? fixtures.classification : fixtures.regression;
const serve = (route, url) => url.pathname === '/api/evaluation/reports'
  ? route.fulfill({json: list}) : route.fulfill({json: detailFor(url.pathname.split('/').pop())});

(async () => {
  const browser = await chromium.launch({headless: true, args: ['--renderer-process-limit=2'],
    executablePath: process.env.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try {
    // Collapsed by default, keyboard-operable, classification view with zeros and unavailable values.
    {
      const ui = await open(browser, serve);
      assert.equal(await ui.page.locator('#calibration-drawer').evaluate(node => node.open), false);
      await ui.page.waitForTimeout(150);
      assert.deepEqual(ui.requests, [], 'nothing is fetched while the drawer is collapsed');
      await ui.page.focus('#calibration-drawer > summary');
      await ui.page.keyboard.press('Enter');
      await ui.page.waitForSelector('#calibration-detail table');
      assert.equal(await ui.page.locator('#calibration-drawer').evaluate(node => node.open), true);
      const body = await text(ui.page, '#calibration-detail');
      assert.ok(body.includes(DISCLAIMER));
      assert.ok(body.includes(fixtures.classification.dataset.dataset_version));
      assert.equal(await ui.page.locator('#calibration-detail table.reliability tbody tr').count(), 20);
      assert.ok(body.includes('ECE (calibrated)'));
      assert.match(await ui.page.locator('[data-metric="ece_calibrated"]').innerText(), /^0$/, 'a valid zero stays 0');
      assert.match(await ui.page.locator('[data-metric="brier_score"]').innerText(), /^\d/);
      assert.ok(body.includes('Unavailable'), 'null skill is shown explicitly');
      assert.ok(body.includes('brier_skill') && body.includes('accuracy_difference'));
      assert.equal(await ui.page.locator('#calibration-detail script, #calibration-detail img').count(), 0);
      assert.ok(!(await ui.page.locator('#calibration-detail').innerHTML()).includes('<b>'), 'report text is rendered as text');
      // Regression view via keyboard selection.
      await ui.page.focus('#calibration-report');
      await ui.page.selectOption('#calibration-report', fixtures.regression_summary.report_id);
      await ui.page.waitForSelector('#calibration-detail table.coverage');
      const regression = await text(ui.page, '#calibration-detail');
      assert.equal(await ui.page.locator('#calibration-detail table.coverage tbody tr').count(), 3);
      assert.ok(regression.includes('Empirical coverage') && regression.includes('Interval width'));
      assert.ok(regression.includes(DISCLAIMER) && regression.includes('mae_skill'));
      assert.ok(regression.includes(fixtures.regression.dataset.dataset_version));
      assert.deepEqual(ui.errors, []); assert.deepEqual(ui.outside, []);
      await ui.page.close();
    }
    // Empty and failure states.
    for (const [mode, expected] of [['empty', /No evaluation reports/], ['error', /Could not load/]]) {
      const ui = await open(browser, route => mode === 'empty' ? route.fulfill({json: []}) : route.fulfill({status: 500, body: 'x'}));
      await ui.page.click('#calibration-drawer > summary');
      await ui.page.waitForFunction(() => document.getElementById('calibration-state').textContent.length > 0
        && !document.getElementById('calibration-state').textContent.startsWith('Loading'));
      assert.match(await text(ui.page, '#calibration-state'), expected);
      assert.equal(await ui.page.locator('#calibration-detail table').count(), 0);
      await ui.page.close();
    }
    // A slow detail for report A must not overwrite a newer selection of report B.
    {
      const gate = deferred();
      const ui = await open(browser, async (route, url) => {
        if (url.pathname === '/api/evaluation/reports') return route.fulfill({json: list});
        const id = url.pathname.split('/').pop();
        if (id === fixtures.classification_summary.report_id) await gate.promise;
        return route.fulfill({json: detailFor(id)});
      });
      await ui.page.click('#calibration-drawer > summary');
      await ui.page.waitForFunction(() => document.getElementById('calibration-report').options.length === 2);
      await ui.page.selectOption('#calibration-report', fixtures.regression_summary.report_id);
      await ui.page.waitForSelector('#calibration-detail table.coverage');
      gate.resolve(); await ui.page.waitForTimeout(300);
      assert.equal(await ui.page.locator('#calibration-detail table.coverage').count(), 1);
      assert.equal(await ui.page.locator('#calibration-detail table.reliability').count(), 0);
      await ui.page.close();
    }
    // Entering Incognito clears immediately; a late list response never repaints; resume after leaving.
    {
      const gate = deferred();
      let held = true;
      const ui = await open(browser, async (route, url) => {
        if (url.pathname === '/api/evaluation/reports' && held) { held = false; await gate.promise; }
        return serve(route, url);
      });
      await ui.page.click('#calibration-drawer > summary');
      await ui.page.waitForFunction(() => document.getElementById('calibration-state').textContent.startsWith('Loading'));
      await ui.page.evaluate(() => { const box = document.getElementById('incognito-toggle'); box.checked = true; box.dispatchEvent(new Event('change')); });
      assert.match(await text(ui.page, '#calibration-state'), /Incognito/);
      assert.equal(await ui.page.locator('#calibration-report option').count(), 0);
      const before = ui.requests.length;
      gate.resolve(); await ui.page.waitForTimeout(400);
      assert.equal(await ui.page.locator('#calibration-report option').count(), 0, 'late response stayed discarded');
      assert.equal(await ui.page.locator('#calibration-detail *').count(), 0);
      assert.equal(ui.requests.length, before, 'no report requests while Incognito');
      // Collapse and reopen in Incognito: still nothing is fetched.
      await ui.page.click('#calibration-drawer > summary'); await ui.page.click('#calibration-drawer > summary');
      await ui.page.waitForTimeout(200);
      assert.equal(ui.requests.length, before);
      // Leave Incognito: normal-mode loading resumes.
      await ui.page.evaluate(() => { const box = document.getElementById('incognito-toggle'); box.checked = false; box.dispatchEvent(new Event('change')); });
      await ui.page.waitForSelector('#calibration-detail table');
      assert.ok((await text(ui.page, '#calibration-detail')).includes(DISCLAIMER));
      // A detail request in flight when Incognito starts is also discarded.
      const slow = deferred(); let hold = true;
      await ui.page.unroute('**/api/evaluation/**');
      await ui.page.route('**/api/evaluation/**', async route => {
        const url = new URL(route.request().url());
        if (url.pathname !== '/api/evaluation/reports' && hold) { hold = false; await slow.promise; }
        return serve(route, url);
      });
      await ui.page.selectOption('#calibration-report', fixtures.regression_summary.report_id);
      await ui.page.waitForFunction(() => document.getElementById('calibration-state').textContent.startsWith('Loading'));
      await ui.page.evaluate(() => { const box = document.getElementById('incognito-toggle'); box.checked = true; box.dispatchEvent(new Event('change')); });
      slow.resolve(); await ui.page.waitForTimeout(400);
      assert.equal(await ui.page.locator('#calibration-detail *').count(), 0);
      assert.deepEqual(ui.errors, []);
      await ui.page.close();
    }
    console.log('PASS calibration drawer: collapsed default, keyboard, classification/regression, zeros, unavailable, empty/error, stale selection, Incognito clear/resume.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
