/* Run by tests/test_suggest_plan.py against an isolated server (real FastAPI app, real socket and job manager, a stand-in
   model, temporary stores). It drives a suggested plan in the actual page. */
'use strict';
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {checkLook} = require('./pack_look.js');
const BASE = process.env.MAXIMUS_PACK_BASE, SESSION = process.env.MAXIMUS_PACK_SESSION, GATE = process.env.MAXIMUS_PACK_GATE, SHOT = process.env.MAXIMUS_PACK_SHOT;
const DATA = 'Stock: 21 days\nSales: 200 units/day\nNormal delivery time: 14 days\nDelay: 10 days\nBackup delivery time: 5 days\n';
const LOGISTICS = 'Logistics Analyst (inventory buffers)', PROCUREMENT = 'Procurement Analyst (alternative sourcing)', CLIMATE = 'Climate Risk Analyst (seasonal disruption)';

(async () => {
  const browser = await chromium.launch({headless: true, args: ['--renderer-process-limit=2'],
    executablePath: process.env.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try {
    const errors = [], requests = [], page = await browser.newPage({viewport: {width: 1280, height: 1000}});
    page.setDefaultTimeout(8000);
    page.on('pageerror', error => errors.push(error.message));
    page.on('request', request => { const url = new URL(request.url()); assert.equal(url.origin, BASE, 'nothing leaves this Mac');
      if (url.pathname.startsWith('/api/')) requests.push({method: request.method(), path: url.pathname, body: request.postData()}); });
    await page.addInitScript(id => localStorage.setItem('maximus.activeSession', id), SESSION);
    await page.goto(BASE + '/');
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Lead chat' && document.getElementById('pack-select').options.length > 1);
    const text = selector => page.locator(selector).evaluate(node => node.textContent);
    const send = async words => { await page.fill('#chat-input', words); await page.press('#chat-input', 'Enter'); };
    const asks = wanted => page.waitForFunction(said => new RegExp(said).test(document.querySelector('#pack-card h3')?.textContent || ''), wanted);
    const says = (selector, wanted) => page.waitForFunction(([place, said]) => new RegExp(said).test(document.querySelector(place)?.textContent || ''), [selector, wanted]);
    const count = (path, method = 'POST') => requests.filter(item => item.path === path && item.method === method).length;
    const look = name => checkLook(page, name, SHOT);

    // The words ask for a plan: the card names the question, the lead and why, and says that nobody measured these plans.
    await page.selectOption('#pack-select', 'supply_chain');
    await send(DATA + 'What should we do?');
    await asks('^Is this right\\?$');
    assert.equal(await page.locator('.pack-modes [aria-pressed="true"]').getAttribute('data-mode'), 'plan');
    assert.match(await text('.pack-doing'), /^Maximus will suggest a plan\. One persona writes it, and the other 255 say if they agree\./);
    const card = await text('.pack-top');
    assert.ok(card.includes(`The plan answers: What should we do?Lead persona: ${LOGISTICS} It writes the plan. Chosen because stock and deliveries`), card);
    assert.match(card, /accuracy of these plans has not been measured.*Takes about 35 minutes/s);
    assert.ok(!/personas vote on/.test(card));
    await look('plan-card');

    // Another lead by one tap (here by keyboard) and by typing; "undo" takes it back.
    await page.getByRole('button', {name: `Use the ${PROCUREMENT}`}).focus();
    await page.keyboard.press('Enter');
    await says('.pack-plan', 'Procurement Analyst \\(alternative sourcing\\) It writes the plan\\. Chosen because you chose it');
    await send('let the climate analyst lead');
    await says('.pack-plan', 'was Procurement Analyst \\(alternative sourcing\\), now Climate Risk Analyst');
    await send('undo');
    await says('.pack-plan', 'Lead persona: Procurement Analyst');
    await send('undo');
    await says('.pack-plan', 'Lead persona: Logistics Analyst');
    await send('change the lead');
    await asks('^Which persona should lead\\?$');
    assert.deepEqual(await page.$$eval('.pack-choices button', nodes => nodes.map(node => node.textContent)), [LOGISTICS, PROCUREMENT, CLIMATE]);
    await page.getByRole('button', {name: 'Go back'}).click();
    // A figure is corrected as in a vote, and the question can be typed again.
    await send('the delay is 12 days, not 10');
    await says('.pack-list', 'Delay: was 10 days, now 12 days');
    await send('How do we keep the costs down?');
    await says('.pack-plan', 'was What should we do\\?, now How do we keep the costs down\\?.*Procurement Analyst \\(cost sensitivity\\).*you asked about costs');
    await page.click('#pack-more');
    assert.equal(await page.getByLabel('Question the plan answers').inputValue(), 'How do we keep the costs down?');
    assert.match(await text('#pack-check'), /What the lead persona and the reviewers are given.*of 1200 bytes/s);
    await page.getByLabel('Question the plan answers').fill('');
    await asks('^What should the plan answer\\?$');
    assert.equal(await page.locator('#pack-start').count(), 0, 'nothing can run without a question');
    await page.getByLabel('Question the plan answers').fill('What should we do now?');
    await says('.pack-plan', 'The plan answers: What should we do now\\?');
    await look('plan-details');
    await page.click('#pack-more');

    // From a plan to a vote asks for the decision, and back again nothing is lost.
    await page.click('.pack-modes [data-mode="vote"]');
    await asks('^What should the personas vote on\\?$');
    await page.click('.pack-modes [data-mode="plan"]');
    await says('.pack-plan', 'The plan answers: What should we do now\\?');
    assert.equal(count('/api/packs/runs'), 0, 'nothing has started');
    await page.getByRole('button', {name: 'Start again'}).click();

    // Too much data: it is said, with buttons, and nothing is cut without a tap.
    const rows = 'date,price (USD),volume (shares)\n' + Array.from({length: 60}, (_, at) => `2026-0${1 + Math.floor(at / 28)}-${String(1 + at % 28).padStart(2, '0')}T09:00:00Z,${100 + at}.25,${5000 + at}`).join('\n');
    await page.selectOption('#pack-select', 'finance');
    await page.setInputFiles('#pack-file', {name: 'prices.csv', mimeType: 'text/csv', buffer: Buffer.from(rows)});
    await send('What should we do?');
    await asks('^This is too long for a plan');
    assert.match(await text('.pack-top'), /It is [\d,]+ bytes, and a plan can use 1,200\. Nothing is left out unless you choose it\./);
    assert.equal(await page.locator('#pack-start').count(), 0);
    await look('plan-too-long');
    await page.getByRole('button', {name: /^Use only the newest \d+ rows$/}).click();
    await asks('^Is this right');
    assert.match(await text('.pack-top'), /Left out: Row 1; Row 2; and \d+ more/);
    await page.getByRole('button', {name: 'Start again'}).click();
    await page.getByRole('button', {name: 'Remove prices.csv'}).click();
    // A pack the engine does not know is refused in plain words.
    await page.selectOption('#pack-select', 'retail');
    await send('Price: 100 USD\nWhat should we do?');
    await says('#pack-state', 'Plans work with the Finance, Defense and Supply chain packs only');
    await page.fill('#chat-input', '');

    // The run: both steps are named, every way out asks first, and Cancel saves nothing.
    await page.selectOption('#pack-select', 'supply_chain');
    await send(DATA + 'What should we do?');
    await asks('^Is this right');
    await page.click('#pack-start');
    await says('#pack-progress', '^Step 1 of 2: the lead persona is writing the plan$');
    await look('plan-running');
    const asked = [], no = dialog => { asked.push(dialog.type() === 'beforeunload' ? 'beforeunload' : dialog.message()); dialog.dismiss(); };
    page.on('dialog', no);
    await page.click('#new-chat');
    await page.evaluate(() => { const box = document.getElementById('incognito-toggle'); box.checked = true; box.dispatchEvent(new Event('change')); });
    await page.evaluate(() => { setTimeout(() => location.reload()); });
    for (let tries = 0; asked.length < 3 && tries < 200; tries += 1) await page.waitForTimeout(25);
    page.off('dialog', no);
    assert.deepEqual(asked.map(said => /run is still going|beforeunload/.test(said)), [true, true, true], 'every way out asks first');
    fs.writeFileSync(GATE + '.draft', 'open');
    await says('#pack-progress', '^Step 2 of 2, reviews: \\d+ of 255 personas have answered');
    await page.click('#pack-cancel');
    await says('#pack-state', '^Cancelled\\. Nothing was saved or sent to Chat');
    fs.writeFileSync(GATE + '.reviews', 'open');
    await page.getByRole('button', {name: 'Back to review'}).click();
    await asks('^Is this right');
    await page.click('#pack-start');
    await says('#pack-result', 'Strongest objections');
    const result = await text('#pack-result');
    assert.match(result, /^Suggested plan: Supply Chain & OperationsYour question: “What should we do\?”The accuracy of these plans has not been measured\./);
    assert.match(result, /The plan, by the Logistics Analyst \(inventory buffers\)<b>Expedite<\/b> the next shipment by air\.What to doBook air freight for the next shipment/);
    assert.match(result, /Risks it namesAir freight costs more\d+ of 255 personas agree with this plan, and \d+ disagree\./);
    assert.match(result, /\d+ agree · \d+ disagree · \d+ not sure.*Strongest objectionsFreight cost outweighs the schedule gain\.\d+ personas/);
    assert.equal(await page.locator('#pack-result b').count(), 0, 'the plan is plain text');
    assert.match(result, /Saved with this chat/);
    const chat = await text('#chat-log');
    assert.ok(/Suggested plan: Supply Chain/.test(chat) && !/Expedite|Freight cost/.test(chat), 'Chat gets the numbers and no persona words');
    await look('plan-result');

    // Replay runs nobody, and Delete removes it.
    const runs = count('/api/packs/runs');
    await page.getByRole('button', {name: 'Close', exact: true}).click();
    await page.selectOption('#pack-select', 'supply_chain');
    await page.locator('#pack-saved > summary').click();
    assert.match(await text('#pack-saved-list button'), /^Suggest a plan · Supply Chain.*\d+ agree, \d+ disagree · What should we do\?/);
    await page.locator('#pack-saved-list button').click();
    await says('#pack-result', 'No persona was run again');
    assert.equal(count('/api/packs/runs'), runs);
    page.once('dialog', dialog => dialog.accept());
    await page.getByRole('button', {name: 'Delete', exact: true}).click();
    await says('#pack-state', 'The saved result was deleted');

    // Incognito: the same card and result, and nothing is saved.
    await page.evaluate(() => { const box = document.getElementById('incognito-toggle'); box.checked = true; box.dispatchEvent(new Event('change')); });
    await page.waitForFunction(() => document.getElementById('chat-title').textContent === 'Incognito chat');
    await page.selectOption('#pack-select', 'supply_chain');
    await send(DATA + 'What should we do?');
    await asks('^Is this right');
    await page.click('#pack-start');
    await says('#pack-result', 'Incognito: this result is not saved');
    await page.getByText('Suggested plan: Supply Chain').first().waitFor();
    assert.equal(await page.getByRole('button', {name: 'Replay'}).count(), 0);
    assert.deepEqual(errors, []);
    console.log('PASS suggest a plan');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exit(1); });
