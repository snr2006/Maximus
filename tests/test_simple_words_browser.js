/* Run by tests/test_simple_words.py against an isolated server (real FastAPI app, real socket and job manager, a stand-in
   model, temporary stores). It checks the "In simple words" box in the actual page: on the card, above each kind of result,
   after a cancelled run, from the saved results and in Incognito. */
'use strict';
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {checkLook} = require('./pack_look.js');
const BASE = process.env.MAXIMUS_PACK_BASE, SESSION = process.env.MAXIMUS_PACK_SESSION, GATE = process.env.MAXIMUS_PACK_GATE, SHOT = process.env.MAXIMUS_PACK_SHOT;
const DATA = 'Stock: 21 days\nSales: 200 units/day\nNormal delivery time: 14 days\nDelay: 10 days\nBackup delivery time: 5 days\n';
const SWITCH = 'Switch to the backup supplier now.', TITLE = 'In simple words', END = 'This is help for thinking, not a final decision.';
const FACTS = ["Your stock lasts 21 days, but the delivery from your current supplier takes 24 days. You'll run out 3 days before it arrives and miss 600 sales.", "The backup supplier takes 5 days. You'd have 16 days of stock left."];
const STORY = 'Normal delivery takes 14 days. Our supplier is 10 days late. We have 21 days of stock and sell 200 units a day.';
const WATCH = 'Watch for: a backup delivery that takes more than 21 days. Then you run out of stock with that supplier too.', USED = 'Your numbers and decision were used. The rest of your text was not.';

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
    const text = selector => page.locator(selector).evaluate(node => node.textContent);
    const says = (selector, wanted) => page.waitForFunction(([place, said]) => (document.querySelector(place)?.textContent || '').includes(said), [selector, wanted]);
    const box = place => page.$$eval(`${place} .pack-simple`, nodes => nodes.map(node => [...node.children].map(item => item.textContent)));
    const send = async words => { await page.fill('#chat-input', words); await page.press('#chat-input', 'Enter'); };
    const typed = async words => { await page.selectOption('#pack-select', 'supply_chain'); await send(words); await says('#pack-card h3', 'Is this right?'); };
    const above = async (first, second) => assert.ok(await page.evaluate(([one, two]) => document.querySelector(one).getBoundingClientRect().bottom <= document.querySelector(two).getBoundingClientRect().top + 1, [first, second]), `${first} stands above ${second}`);
    const closed = async () => { await page.getByRole('button', {name: 'Close', exact: true}).click(); assert.equal(await page.locator('.pack-simple').count(), 0, 'the box leaves with its result'); };

    // Chat has no box.
    assert.equal(await page.locator('.pack-simple').count(), 0);
    // Typed sentences: what was used is said in plain words, and an item that was left out is still listed.
    await typed(STORY + ' ' + SWITCH);
    assert.ok((await text('.pack-top')).includes(USED) && !/Your sentences|Left out/.test(await text('.pack-top')), await text('.pack-top'));
    await page.getByRole('button', {name: 'Start again'}).click();
    await typed(STORY + ' We own 50 trucks. ' + SWITCH);
    assert.match(await text('.pack-top'), /Left out: The rest of your text; .*50 trucks/);
    assert.ok(!(await text('.pack-top')).includes(USED), 'the 50 was not used');
    await page.getByRole('button', {name: 'Start again'}).click();
    // The card: the facts only, above the list, read out together with the heading that gets the focus.
    await typed(DATA + SWITCH);
    assert.deepEqual(await box('#pack-card'), [[TITLE, ...FACTS, WATCH]]);
    await above('.pack-simple', '.pack-doing');
    assert.equal(await page.evaluate(() => document.getElementById(document.activeElement.getAttribute('aria-describedby'))?.textContent), TITLE + FACTS.join('') + WATCH);
    const card = await text('.pack-top');
    assert.ok(!card.includes('The rest of your text') && !card.includes('Left out'), 'a list has no other words: ' + card);
    await checkLook(page, 'card', SHOT);
    // In a small window it is what the reader sees first.
    await page.getByRole('button', {name: 'Start again'}).click();
    await page.setViewportSize({width: 360, height: 560});
    await typed(DATA + SWITCH);
    assert.ok(await page.evaluate(() => document.querySelector('.pack-simple').getBoundingClientRect().top >= document.getElementById('pack-panel').getBoundingClientRect().top), 'the box is not scrolled away');
    await page.setViewportSize({width: 1280, height: 1000});
    // A correction that needs a question takes the box away, and "Go back" brings it back.
    await send('make it 12');
    await page.getByRole('button', {name: 'Go back'}).waitFor();
    assert.equal(await page.locator('.pack-simple').count(), 0);
    await page.getByRole('button', {name: 'Go back'}).click();
    await says('#pack-card h3', 'Is this right?');
    assert.deepEqual(await box('#pack-card'), [[TITLE, ...FACTS, WATCH]]);
    assert.equal(await page.locator('#pack-card h3[aria-describedby="pack-simple-card"]').count(), 1);
    // A correction updates it, and an open question takes it away.
    await send('the delay is 0 days');
    await says('#pack-card .pack-simple', "You'll have 7 days of stock left when it arrives.");
    await send('undo');
    await says('#pack-card .pack-simple', FACTS[0]);
    await page.click('#pack-more');
    await page.getByLabel('Personas will vote on').fill('');
    await says('#pack-card h3', 'What should the personas vote on?');
    assert.equal(await page.locator('.pack-simple').count(), 0, 'nothing is summed up while something is missing');
    await page.getByLabel('Personas will vote on').fill(SWITCH);
    await says('#pack-card .pack-simple', FACTS[0]);
    await page.getByLabel('Unit of daily_sales').fill('crates/day');
    await says('#pack-card .pack-simple', 'miss 600 crates of sales');
    await page.getByLabel('Unit of daily_sales').fill('units/day');
    await says('#pack-card .pack-simple', FACTS[0]);
    await page.click('#pack-more');

    // A vote.
    await page.click('#pack-start');
    await says('#pack-result', 'Calculated facts');
    const vote = [TITLE, ...FACTS, 'All 256 personas (AI advisers) say: switch to the backup supplier now.', WATCH, END];
    assert.deepEqual(await box('#pack-panel'), [vote]);
    await above('.pack-simple', '#pack-result h3');
    assert.match(await text('#pack-result'), /^Result: Supply Chain & Operations.*256 support · 0 oppose · 0 uncertain/, 'everything that was shown is still there');
    const region = page.getByRole('region', {name: TITLE});
    assert.equal(await region.count(), 1, 'a screen reader finds it by name');
    assert.equal(await region.getByRole('heading', {name: TITLE}).count(), 1);
    assert.equal(await page.locator('[aria-live="polite"]:has(> .pack-simple)').count(), 1, 'and it is read out when the run ends');
    assert.ok(!(await text('#chat-log')).includes('AI advisers'), 'Chat is as before');
    await checkLook(page, 'vote', SHOT);
    await closed();
    // The same from the saved results.
    await page.selectOption('#pack-select', 'supply_chain');
    await page.locator('#pack-saved > summary').click();
    await page.locator('#pack-saved-list button').click();
    await says('#pack-result', 'No persona was run again');
    assert.deepEqual(await box('#pack-panel'), [vote]);
    // Run again: the result's box makes room for the card's own.
    await page.getByRole('button', {name: 'Run again'}).click();
    await says('#pack-card h3', 'Is this right?');
    assert.deepEqual(await box('#pack-panel'), [[TITLE, ...FACTS, WATCH]]);
    await page.getByRole('button', {name: 'Start again'}).click();
    assert.equal(await page.locator('.pack-simple').count(), 0);

    // A What if.
    await typed(DATA.replace('Delay: 10', 'Delay: 0') + SWITCH + ' What if the supplier is 10 days late?');
    const halves = ["If your current supplier is on time, you won't run out. You'll have 7 days of stock left when the delivery arrives.", "If your current supplier is 10 days late, you'll run out 3 days before the delivery arrives and miss 600 sales."];
    assert.deepEqual(await box('#pack-card'), [[TITLE, ...halves, 'Watch for: a delay of more than 7 days. Then you run out of stock.']]);
    await checkLook(page, 'what-if-card', SHOT);
    await page.click('#pack-start');
    await says('#pack-result', 'personas changed their vote');
    assert.deepEqual(await box('#pack-panel'), [[TITLE, ...halves, "Most personas (AI advisers) say: don't switch to the backup supplier now, but do switch if the delay happens.", 'Watch for: a delay of more than 7 days. Then you run out of stock.', END]]);
    await checkLook(page, 'what-if', SHOT);
    await closed();

    // A plan with a wrong number: the box points at the warning and does not repeat the sentence.
    await typed(DATA + 'What should we do?');
    await page.click('#pack-start');
    await says('#pack-result', 'Strongest objections');
    assert.deepEqual(await box('#pack-panel'), [[TITLE, ...FACTS, 'All 255 personas (AI advisers) agree with the suggested plan below.', 'Some numbers in this plan may be wrong. See the warnings below.', END]]);
    assert.ok((await text('#pack-result')).includes('This may be wrong: “3 days”'));
    await checkLook(page, 'plan', SHOT);
    await closed();

    // Cancelled: said, and no conclusion.
    await typed(DATA.replace('21 days', '13 days') + SWITCH);
    await page.click('#pack-start');
    await page.locator('#pack-cancel').waitFor();
    assert.equal(await page.locator('.pack-simple').count(), 0, 'nothing is summed up while it runs');
    await page.click('#pack-cancel');
    await says('#pack-state', 'Cancelled. Nothing was saved or sent to Chat');
    fs.writeFileSync(GATE, 'open');
    assert.deepEqual(await box('#pack-panel'), [[TITLE, 'You cancelled this run, so there is no answer.', END]]);
    await checkLook(page, 'cancelled', SHOT);
    await page.getByRole('button', {name: 'Close', exact: true}).click();

    // Incognito.
    await page.evaluate(() => { const toggle = document.getElementById('incognito-toggle'); toggle.checked = true; toggle.dispatchEvent(new Event('change')); });
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Incognito chat');
    await typed(DATA + SWITCH);
    await page.click('#pack-start');
    await says('#pack-result', 'Incognito: this result is not saved');
    assert.deepEqual(await box('#pack-panel'), [vote]);
    assert.deepEqual(errors, []);
    console.log('PASS in simple words');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exit(1); });
