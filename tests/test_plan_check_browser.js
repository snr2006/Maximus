/* Run by tests/test_plan_check.py against an isolated server (real FastAPI app, real socket and job manager, a stand-in
   model, temporary stores). It checks the warnings beside a plan's sentences in the actual page. */
'use strict';
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const {checkLook} = require('./pack_look.js');
const BASE = process.env.MAXIMUS_PACK_BASE, SESSION = process.env.MAXIMUS_PACK_SESSION, SHOT = process.env.MAXIMUS_PACK_SHOT, TEXT = process.env.MAXIMUS_PACK_TEXT;
const TOP = 'Check the numbers in this plan: 1 may be wrong and 1 is not from your data. The agree votes do not prove that the numbers are right.';
const WRONG = 'This may be wrong: “3 days”. The facts: Stock on hand will last 21 days. Current supplier: stock runs out 3 days before the delivery arrives.';
const UNKNOWN = 'This number is not from your data: “10%”.';

(async () => {
  const browser = await chromium.launch({headless: true, args: ['--renderer-process-limit=2'],
    executablePath: process.env.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try {
    const errors = [], page = await browser.newPage({viewport: {width: 1280, height: 1000}});
    page.setDefaultTimeout(8000);
    page.on('pageerror', error => errors.push(error.message));
    page.on('request', request => assert.equal(new URL(request.url()).origin, BASE, 'nothing leaves this Mac'));
    await page.addInitScript(id => localStorage.setItem('maximus.activeSession', id), SESSION);
    await page.goto(BASE + '/');
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Lead chat' && document.getElementById('pack-select').options.length > 1);
    const text = selector => page.locator(selector).evaluate(node => node.textContent), all = selector => page.$$eval(selector, nodes => nodes.map(node => node.textContent));
    const says = (selector, wanted) => page.waitForFunction(([place, said]) => (document.querySelector(place)?.textContent || '').includes(said), [selector, wanted]);
    const run = async () => {
      await page.selectOption('#pack-select', 'supply_chain');
      await page.fill('#chat-input', TEXT);
      await page.press('#chat-input', 'Enter');
      await says('#pack-card h3', 'Is this right?');
      await page.focus('#pack-start');
      await page.keyboard.press('Enter');                                        // by keyboard, as every other step here
      await says('#pack-result', 'Strongest objections');
    };
    // What the reader sees: the line at the top, and each warning right under the sentence it is about.
    const warned = async () => {
      const result = await text('#pack-result');
      assert.ok(result.indexOf(TOP) > 0 && result.indexOf(TOP) < result.indexOf('Calculated facts'), result.slice(0, 400));
      assert.ok(result.includes('has not been measured') && result.includes('255 of 255 personas agree with this plan'));
      assert.deepEqual(await page.$$eval('.pack-warn:not(.pack-warn-top)', nodes => nodes.map(node => [node.previousElementSibling.textContent.trim(), node.textContent])), [
        ["Given the current supplier's delay, stock will run out in 3 days, leaving a 600-unit gap.", WRONG], ['Increase inventory buffers by 10% to mitigate future disruptions.', UNKNOWN]]);
      assert.deepEqual((await all('.pack-said')).map(said => said.trim()).slice(0, 2), ["Given the current supplier's delay, stock will run out in 3 days, leaving a 600-unit gap.",
        'Switching to the backup supplier, despite higher costs, ensures continuous supply with a 16-day buffer.'], 'the plan is whole');
    };
    await run();
    await warned();
    await checkLook(page, 'warnings', SHOT);
    for (const [width, height] of [[1280, 1000], [360, 560]]) {                  // the sentence and its warning, for the eye
      await page.setViewportSize({width, height});
      await page.locator('.pack-warn[data-kind="wrong"]:not(.pack-warn-top)').scrollIntoViewIfNeeded();
      for (const theme of ['dark', 'light']) { await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme); await page.evaluate(() => Promise.allSettled(document.getAnimations().filter(item => item instanceof CSSTransition).map(item => item.finished))); await page.waitForTimeout(500); await page.screenshot({path: SHOT.replace('MODE', `sentence-${theme}-${width}`)}); }
    }
    await page.setViewportSize({width: 1280, height: 1000});
    assert.ok(!/may be wrong|not from your data/.test(await text('#chat-log')), 'Chat is as before');

    // The same from the saved results.
    await page.getByRole('button', {name: 'Close', exact: true}).click();
    await page.selectOption('#pack-select', 'supply_chain');
    await page.locator('#pack-saved > summary').click();
    await page.locator('#pack-saved-list button').click();
    await says('#pack-result', 'No persona was run again');
    await warned();
    await page.getByRole('button', {name: 'Close', exact: true}).click();

    // "Not checked", in plain text: a tag in the plan stays text.
    await run();
    assert.deepEqual(await all('.pack-warn'), ['Check the numbers in this plan: 1 was not checked. The agree votes do not prove that the numbers are right.', 'Not checked: “600 units”. What it stands for is not certain.']);
    assert.ok((await text('#pack-result')).includes('<b>Stock</b> lasts 21 days.'));
    assert.equal(await page.locator('#pack-result b').count(), 0);
    assert.deepEqual(await page.$$eval('.pack-said', nodes => nodes.map(node => node.textContent.trim()).slice(1)), ['Call them today.', 'Order 600 units.'], 'the note stands under its own sentence only');
    assert.equal(await page.locator('.pack-warn-top').getAttribute('data-kind'), 'unchecked');
    await page.getByRole('button', {name: 'Close', exact: true}).click();

    // Nothing found, in Incognito: no warning, no praise, and the accuracy message stays.
    await page.evaluate(() => { const box = document.getElementById('incognito-toggle'); box.checked = true; box.dispatchEvent(new Event('change')); });
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Incognito chat');
    await run();
    assert.equal(await page.locator('.pack-warn').count(), 0);
    const clean = await text('#pack-result');
    assert.ok(clean.includes('has not been measured') && clean.includes('this result is not saved'));
    assert.ok(!/numbers are (right|correct)|no (mistakes|errors|warnings)|verified|checked/i.test(clean), clean);
    assert.deepEqual(errors, []);
    console.log('PASS plan check');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exit(1); });
