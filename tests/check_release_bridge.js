/* Deployed browser smoke. All chat traffic is Incognito; saved history stays closed. */
'use strict';
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const origin = 'http://127.0.0.1:8000';

(async () => {
  const browser = await chromium.launch({headless: true, executablePath:
    process.env.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  const page = await browser.newPage({viewport: {width: 1440, height: 900}});
  const errors = [], requests = [], audited = [];
  let job, session;
  async function jobRequest(method, suffix = '') {
    return page.evaluate(async ({job, session, method, suffix}) => {
      const url = '/api/swarm/jobs/' + job + suffix + '?session_id=' + session + '&incognito=true';
      const response = await fetch(url, {method, headers: {'X-Maximus-Token': token}});
      if (!response.ok) throw Error('Job transport returned ' + response.status);
      return response.json();
    }, {job, session, method, suffix});
  }
  try {
    page.on('pageerror', error => errors.push(error.message));
    await page.addInitScript(() => {
      window.releaseCspViolations = [];
      document.addEventListener('securitypolicyviolation', e => window.releaseCspViolations.push(e.violatedDirective));
    });
    await page.route('**/*', route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== origin) return route.abort();
      if (url.pathname === '/api/sessions' && req.method() === 'GET') return route.fulfill({json: []});
      if (req.method() === 'POST') {
        const data = req.postDataJSON();
        if (url.pathname !== '/api/chat' || !data.incognito || !/^incognito-/.test(data.session_id)) return route.abort();
        requests.push(data.background_prediction);
      } else if (req.method() === 'DELETE') {
        if (!job || url.pathname !== '/api/swarm/jobs/'+job ||
            url.searchParams.get('session_id') !== session || url.searchParams.get('incognito') !== 'true') return route.abort();
      } else if (!['GET','HEAD'].includes(req.method())) {
        return route.abort();
      }
      return route.continue();
    });
    const response = await page.goto(origin, {waitUntil: 'domcontentloaded'});
    assert.equal(response.status(), 200);
    const csp = response.headers()['content-security-policy'];
    assert(csp.includes("script-src 'self'") && !csp.includes('unsafe-eval') && !csp.includes('unsafe-inline'));
    const assets = await page.evaluate(async () => {
      const urls = [...document.querySelectorAll('link[rel=stylesheet],script[src]')].map(el => el.href || el.src);
      for (const url of urls) {
        const response = await fetch(url);
        if (response.status !== 200 || !(await response.text()).length) throw Error('Missing served asset: '+new URL(url).pathname);
      }
      return urls.length;
    });
    await page.waitForFunction(() => document.querySelector('.core-orb').dataset.coreMode === 'webgl');
    await page.click('#advanced');
    for (const [width, height] of [[1440,900],[1000,800],[390,844]]) {
      await page.setViewportSize({width, height});
      for (const theme of ['dark','light']) {
        await page.evaluate(theme => { if (document.documentElement.dataset.theme !== theme) document.querySelector('#theme-toggle').click(); }, theme);
        const layout = await page.evaluate(() => {
          const box = s => document.querySelector(s).getBoundingClientRect();
          const fields = ['#chat-input','#send-btn','#background-swarm'];
          const reachable = fields.every(s => {const r = box(s); return r.width > 0 && r.height > 0 &&
            document.querySelector(s).contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));});
          return reachable && box('#hud-core').width > 0 && box('.replay-panel').bottom <= box('#conversation').top+1 &&
            box('#conversation').bottom <= box('.composer-area').top+1 && document.documentElement.scrollWidth <= innerWidth;
        });
        assert(layout, `Layout at ${width}×${height} in ${theme}`); audited.push([width,height,theme]);
      }
    }
    await page.setViewportSize({width:1440,height:900});
    await page.locator('#incognito-toggle').check();
    session = await page.evaluate(() => privateId);
    const send = async command => {
      await page.locator('#chat-input').fill(command);
      const reply = page.waitForResponse(r => r.url() === origin+'/api/chat' && r.request().method() === 'POST', {timeout:20000});
      await page.locator('#send-btn').click();
      const response = await reply;
      assert.equal(response.status(), 200);
      await page.waitForFunction(() => !busy);
      return (await response.json()).response;
    };
    await page.locator('#background-swarm').check();
    const receipt = await send('Forecast inventory from these observations\nentity,inventory\nwarehouse,80\nwarehouse,90');
    job = receipt.match(/Job ID ([a-f0-9]{32})/)[1];
    await page.waitForFunction(() => document.querySelector('#swarm-status').textContent.includes('256'), null, {timeout:20000});
    assert.equal((await jobRequest('GET')).state, 'running');
    assert.match(await send('Who created you?'), /Snehith Reddy/i);
    await jobRequest('DELETE');
    await page.waitForFunction(() => privateMessages.some(m => m.content === 'Prediction cancelled.'), null, {timeout:10000});
    assert.equal((await jobRequest('GET', '/result')).state, 'cancelled');
    job = null;
    await page.locator('#background-swarm').uncheck();
    const reply = await send('Forecast warehouse inventory\nentity,inventory\nwarehouse,80\nwarehouse,85\nwarehouse,90');
    assert.match(reply, /Temporary replay ID [a-f0-9]{64}/);
    assert.match(reply, /Dissent:/); assert.match(reply, /Provenance:/);
    await page.waitForFunction(() => document.querySelector('.hud-ticker').textContent.includes('outcome pending'));
    assert.deepEqual(requests, [true,true,false]); assert.deepEqual(errors, []);
    assert.deepEqual(await page.evaluate(() => window.releaseCspViolations), []);
    console.log(JSON.stringify({assets, themed_layouts:audited.length, webgl:true, csp_violations:0,
      background_progress:true, foreground_identity:true, cancellation_delivered:true,
      verified_inline_source:reply.includes('Deterministic baseline') ? 'deterministic baseline' : 'live ballots'}));
  } finally {
    try { if (job) await jobRequest('DELETE'); }
    finally { await browser.close(); }
  }
})().catch(error => {console.error(error.message); process.exitCode = 1;});
