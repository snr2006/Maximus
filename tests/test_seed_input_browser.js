/* Run by tests/test_seed_input.py against an isolated server (real FastAPI app, real socket and job manager, a stand-in
   model, temporary stores). It drives the actual page in headless Chrome. */
'use strict';
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const BASE = process.env.MAXIMUS_PACK_BASE, SESSION = process.env.MAXIMUS_PACK_SESSION;

(async () => {
  const browser = await chromium.launch({headless: true, args: ['--renderer-process-limit=2'],
    executablePath: process.env.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try {
    const errors = [], requests = [];
    const open = async viewport => {
      const tab = await browser.newPage({viewport});
      tab.setDefaultTimeout(30000);
      tab.on('pageerror', error => errors.push(error.message));
      tab.on('request', request => {
        const url = new URL(request.url());
        assert.equal(url.origin, BASE, 'nothing leaves this Mac');
        if (url.pathname.startsWith('/api/')) requests.push({method: request.method(), path: url.pathname, body: request.postData()});
      });
      await tab.addInitScript(id => localStorage.setItem('maximus.activeSession', id), SESSION);
      await tab.goto(BASE + '/');
      await tab.waitForFunction(() => document.getElementById('chat-title').textContent === 'Lead chat'
        && document.getElementById('pack-select').options.length > 1);
      return tab;
    };
    const text = (page, selector) => page.locator(selector).evaluate(node => node.textContent);
    const page = await open({width: 1280, height: 1000});
    const chats = () => requests.filter(item => item.path === '/api/chat');

    // The dropdown: Chat first and selected, then every pack in the folder, including one the page has never heard of.
    assert.deepEqual(await page.$$eval('#pack-select option', nodes => nodes.map(node => node.textContent)),
      ['Chat', 'Finance', 'Defense', 'Supply chain', 'Retail']);
    assert.equal(await page.locator('#pack-select').inputValue(), '');
    const placeholder = await page.locator('#chat-input').getAttribute('placeholder');
    assert.equal(placeholder, 'Ask, explore, or make a plan…');

    // Chat is unchanged: the same request body as before, and no pack request.
    await page.fill('#chat-input', 'Hello there');
    await page.press('#chat-input', 'Enter');
    await page.getByText('Fixture reply: Hello there', {exact: true}).waitFor();
    assert.deepEqual(JSON.parse(chats()[0].body), {session_id: SESSION, command: 'Hello there', incognito: false, background_prediction: false});
    assert.deepEqual(requests.filter(item => item.path.startsWith('/api/packs')).map(item => item.method), ['GET'], 'only the list was read');

    // By keyboard: choosing a pack changes the placeholder and says how many personas run. Chat receives nothing.
    await page.focus('#pack-select');
    await page.keyboard.type('Sup');
    await page.waitForFunction(() => document.getElementById('pack-select').value === 'supply_chain');
    assert.equal(await text(page, '#pack-note'), '256 personas');
    assert.notEqual(await page.locator('#chat-input').getAttribute('placeholder'), placeholder);
    await page.fill('#chat-input', 'This must not reach Chat');
    await page.press('#chat-input', 'Enter');
    await page.click('#send-btn');
    assert.equal(chats().length, 1, 'with a pack selected, nothing goes to Chat');
    assert.equal(await page.locator('#chat-input').inputValue(), 'This must not reach Chat', 'what was typed is kept');
    await page.selectOption('#pack-select', '');
    assert.equal(await page.locator('#chat-input').getAttribute('placeholder'), placeholder);
    assert.equal(await text(page, '#pack-note'), '');

    const phone = await open({width: 390, height: 844});
    assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'no sideways scrolling on a phone width');

    assert.deepEqual(errors, []);
    console.log('PASS seed input');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exit(1); });
