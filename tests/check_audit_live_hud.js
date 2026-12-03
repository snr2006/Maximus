/* Render the real deployed template, assets and telemetry for one synthetic session.
   The unrelated chat-list/history calls are fixtures and chat writes are denied. */
'use strict';
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const [session, run, delta] = process.argv.slice(2);
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.MAXIMUS_TEST_CHROME ||
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try {
    const page = await browser.newPage({viewport:{width:1150,height:850}}), errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const origin = 'http://127.0.0.1:8000';
    await page.route('**/*', route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== origin || req.method() !== 'GET') return route.abort();
      if (url.pathname === '/api/sessions') return route.fulfill({json:[{session_id:session,title:'Synthetic audit'}]});
      if (url.pathname === '/api/sessions/' + session + '/messages') return route.fulfill({json:[]});
      if (url.pathname === '/' || url.pathname.startsWith('/assets/') || url.pathname === '/api/replay' ||
          url.pathname === '/api/sessions/' + session + '/swarm') return route.continue();
      return route.abort();
    });
    await page.goto(origin,{waitUntil:'domcontentloaded',timeout:10000});
    await page.waitForFunction(s => activeId === s, session, {timeout:5000});
    await page.evaluate(() => {busy=true;});
    await page.waitForFunction(() => document.querySelector('.core-orb').dataset.completedAgents === '256' &&
      document.querySelector('.core-orb').dataset.coreMode === 'webgl' &&
      document.getElementById('swarm-status').textContent.includes('100%') &&
      !document.getElementById('divergence-chart').hidden, null, {timeout:7000});
    const values = await page.locator('#replay-status strong').allTextContents();
    assert.equal(Number(values[2]),Number(Number(delta).toFixed(3)));
    const state = await page.evaluate(async () => {
      const response = await fetch('/api/replay',{headers:{'X-Maximus-Token':token}});
      const reader = response.body.getReader();
      try {
        let buffer=''; const decoder=new TextDecoder();
        while (buffer.length < 8192) {
          const {value,done}=await reader.read(); if (done) break;
          buffer+=decoder.decode(value,{stream:true});
          if (buffer.includes('\n\n')) return JSON.parse(buffer.split('\n\n')[0].slice(6));
        }
        throw Error('No bounded replay packet');
      } finally { await reader.cancel(); reader.releaseLock(); }
    });
    assert.equal(state.run_id,run);
    assert.deepEqual(errors,[]);
    await page.close();
    console.log('PASS deployed WebGL, 256 completed particles, matched replay run and displayed divergence.');
  } finally {await browser.close();}
})().catch(e => {console.error(e);process.exitCode=1;});
