/* Optional integration check: NODE_PATH=<playwright modules> node tests/test_hud_browser.js.
   Uses a temporary headless Chrome profile, fixture responses, and no real daemon/data. */
'use strict';
const {chromium} = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.join(__dirname, '..');
const output = process.env.MAXIMUS_TEST_OUTPUT || path.join(root, 'build');
const base = 'http://127.0.0.1:8129';
const policy = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'";
async function fixture(browser, mode = 'normal') {
  const page = await browser.newPage({viewport: {width: 1000, height: 800}, deviceScaleFactor: 2});
  const errors = [], violations = [], posts = [], confirmations = [];
  let history = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.addInitScript(mode => {
    window.coreStats = {frames: 0, durations: [], instances: 0, disposed: 0};
    const getContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(type, ...args) {
      if (mode === 'no-webgl' && type.includes('webgl')) return null;
      return getContext.call(this, type, ...args);
    };
    let factory;
    Object.defineProperty(window, 'createMaximusCore', {
      get() { return factory; },
      set(value) {
        factory = container => {
          let scene;
          try { scene = value(container); } catch (error) { window.coreStats.initError = error.message; throw error; }
          if (!scene) return scene;
          window.coreStats.instances++;
          window.sceneStats = () => scene.stats?.();
          const render = scene.render, dispose = scene.dispose;
          scene.render = (...args) => {
            const start = performance.now(); render(...args);
            window.coreStats.frames++; window.coreStats.durations.push(performance.now() - start);
          };
          scene.dispose = () => { window.coreStats.disposed++; dispose(); };
          return scene;
        };
      }
    });
    document.addEventListener('securitypolicyviolation', event => window.coreViolation = event.violatedDirective);
  }, mode);
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== base) { violations.push(url.origin); return route.abort(); }
    if (url.pathname === '/') return route.fulfill({contentType: 'text/html', headers: {'Content-Security-Policy': policy},
      body: fs.readFileSync(path.join(root, 'ui/templates/chat.html'), 'utf8').replace('{{ token }}', 'fixture-token')});
    if (url.pathname.startsWith('/assets/')) {
      if (mode === 'missing-three' && url.pathname.includes('/vendor/')) return route.abort();
      return route.fulfill({contentType: url.pathname.endsWith('.js') ? 'application/javascript' : 'text/css',
        body: url.pathname.endsWith('highlight.css') ? '' : fs.readFileSync(path.join(root, 'ui/static', url.pathname.slice(8)), 'utf8')});
    }
    let body;
    if (url.pathname.endsWith('/events')) {
      assert.equal(request.headers()['x-maximus-token'], 'fixture-token');
      const pending = mode === 'normal' && url.pathname === '/api/sessions/test/events' && !confirmations.length;
      const events = pending ? [{id:1,event:'confirm_action',summary:'Change appearance',
        tool_name:'control_mac_system',confirmation_token:'temporary-fixture-token'}] : [];
      return route.fulfill({contentType:'text/event-stream',body:'data: '+JSON.stringify({events})+'\n\n'});
    }
    if (url.pathname === '/api/sessions/test/confirm') {
      assert.equal(request.headers()['x-maximus-token'], 'fixture-token');
      confirmations.push(request.postDataJSON());
      return route.fulfill({json:{result:'Mock appearance change completed.'}});
    }
    if (url.pathname === '/api/replay') {
      assert.equal(request.headers()['x-maximus-token'], 'fixture-token');
      return route.fulfill({contentType: 'text/event-stream', body:
        [.02,.12,.06,.34,.62,.48,.28,.2].map((drift, i) => 'data: ' + JSON.stringify({state:'scored',
          timeline:'baseline', predicted:10 + drift * 10, actual:10, divergence_delta:drift * 10,
          drift, sequence:i, decision_timestamp:`2020-01-0${i+1}T00:00:00Z`}) + '\n\n').join('')});
    }
    if (url.pathname.endsWith('/swarm')) {
      assert.equal(request.headers()['x-maximus-token'], 'fixture-token');
      return route.fulfill({contentType: 'text/event-stream', body:
        'data: {"state":"running","active":256,"total":256,"progress":0.5}\n\n'});
    }
    if (url.pathname === '/api/sessions') body = request.method() === 'POST' ? {session_id: 'test', title: 'HUD verification'} : [{session_id: 'test', title: 'HUD verification'}];
    else if (request.method() === 'POST') {
      const data = request.postDataJSON(); posts.push(data);
      assert.equal(url.pathname, '/api/chat'); assert.equal(typeof data.background_prediction, 'boolean');
      assert.equal(request.headers()['x-maximus-token'], 'fixture-token');
      body = {response: 'Verified reply', rendered_content: '<p>Verified reply</p><div class="code-block"><div class="code-toolbar"><button class="copy-code">Copy code</button></div><pre><code>print("hello")</code></pre></div>'};
      if (!data.incognito) history = [{role: 'user', content: data.command}, {role: 'assistant', content: body.response, rendered_content: body.rendered_content}];
    } else body = history;
    return route.fulfill({json: body});
  });
  await page.goto(base);
  await page.click('#advanced');
  await page.waitForFunction(() => document.querySelector('.core-orb').dataset.coreMode);
  return {page, posts, confirmations, errors, violations};
}
async function chatChecks({page, posts}) {
  await page.locator('#chat-input').fill('Hello from the hologram');
  await page.locator('#send-btn').click();
  await page.getByText('Verified reply', {exact: true}).waitFor();
  await page.waitForFunction(() => !document.querySelector('#chat-input').disabled);
  assert.equal(posts.length, 1); assert.equal(posts[0].incognito, false);
  await page.locator('#incognito-toggle').check();
  await page.locator('#chat-input').fill('Private command');
  await page.locator('#chat-input').press('Shift+Enter');
  assert.equal(await page.locator('#chat-input').inputValue(), 'Private command\n');
  await page.locator('#chat-input').press('Enter');
  await page.getByText('Verified reply', {exact: true}).waitFor();
  assert.equal(posts.length, 2); assert.equal(posts[1].incognito, true); assert.deepEqual(posts[1].history, []);
}
(async () => {
  const browser = await chromium.launch({headless: true,
    args: ['--use-angle=swiftshader', '--renderer-process-limit=2'], executablePath: process.env.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try {
    const ui = await fixture(browser), {page} = ui;
    assert.equal(await page.locator('.core-orb').getAttribute('data-core-mode'), 'webgl', JSON.stringify({stats:await page.evaluate(() => coreStats), errors:ui.errors}));
    await page.waitForFunction(() => document.getElementById('replay-status').textContent.includes('2.000'));
    await page.waitForFunction(() => document.querySelector('.core-orb').dataset.replayDrift === '0.2');
    await page.getByRole('button', {name:'Confirm action'}).click();
    await page.getByText('Mock appearance change completed.', {exact:true}).waitFor();
    assert.deepEqual(ui.confirmations, [{confirmation_token:'temporary-fixture-token'}]);
    await chatChecks(ui);
    await page.evaluate(() => { busy = true; });
    await page.waitForFunction(() => document.getElementById('swarm-status').textContent.includes('256'));
    // Include the existing native hide control in the layout checks.
    await page.evaluate(() => {
      const button = document.createElement('button'); button.id = 'desktop-hide'; button.className = 'icon-button'; button.textContent = '−'; document.querySelector('.topbar').append(button);
    });
    const orb = page.locator('#hud-core');
    const box = await orb.boundingBox();
    await page.mouse.move(box.x + 30, box.y + 30); await page.mouse.down();
    await page.mouse.move(box.x + 60, box.y + 50, {steps: 5}); await page.mouse.up();
    const start = await page.evaluate(() => coreStats.frames);
    await page.waitForTimeout(1000);
    const count = await page.evaluate(() => coreStats.frames) - start;
    // Phase 25 raises the active ceiling to 60; idle/economy remain at 30.
    assert(count > 0 && count <= 64, `Unbounded or stopped render loop: ${count}`);
    const sceneBefore = await page.evaluate(() => sceneStats());
    assert.equal(sceneBefore.particles, 256);
    assert(sceneBefore.calls <= 8, 'Unexpected GPU draw-call growth');
    await page.evaluate(() => {
      for (let i = 0; i < 512; i++) window.dispatchEvent(new CustomEvent('maximus-swarm', {
        detail: {state: 'running', total: 256, completed: i % 257, active: 2, aligned: i % 128}}));
    });
    await page.waitForTimeout(100);
    const sceneAfter = await page.evaluate(() => sceneStats());
    assert.equal(sceneBefore.geometries, sceneAfter.geometries);
    assert.equal(sceneBefore.textures, sceneAfter.textures);
    assert.equal(await page.locator('.core-orb').getAttribute('data-agent-count'), '256');
    assert.equal(await page.locator('#divergence-chart').isVisible(), true);
    assert((await page.locator('#divergence-line').getAttribute('d')).length <= 8192);
    for (const event of ['blur', 'pagehide']) {
      await page.evaluate(event => window.dispatchEvent(event === 'pagehide' ? new PageTransitionEvent(event, {persisted: true}) : new Event(event)), event);
      if (event === 'pagehide') {
        assert.equal(await page.locator('#swarm-status').textContent(), '');
        assert.equal(await page.locator('#replay-status').textContent(), '');
      }
      const before = await page.evaluate(() => coreStats.frames);
      await page.waitForTimeout(150);
      assert.equal(await page.evaluate(() => coreStats.frames), before);
      await page.evaluate(event => window.dispatchEvent(new Event(event === 'blur' ? 'focus' : 'pageshow')), event);
      if (event === 'pagehide') {
        await page.waitForFunction(() => document.getElementById('swarm-status').textContent.includes('256'));
        await page.waitForFunction(() => document.getElementById('replay-status').textContent.includes('2.000'));
      }
    }
    // The media-query change event is delivered with the next rendering update, which a busy or
    // occluded browser can postpone past any fixed sleep. Wait for the event itself (our listener
    // runs after the HUD's, so its sync() has finished), then keep the original assertion unchanged.
    const switched = page.evaluate(() => new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('reduced-motion change event never arrived')), 15000);
      matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change', () => { clearTimeout(timer); resolve(); }, {once: true});
    }));
    await page.emulateMedia({reducedMotion: 'reduce'}); await switched; await page.waitForTimeout(100);
    const reduced = await page.evaluate(() => coreStats.frames);
    await page.waitForTimeout(150); assert.equal(await page.evaluate(() => coreStats.frames), reduced);
    await page.emulateMedia({reducedMotion: 'no-preference'});
    for (const width of [1000, 768, 650, 390, 320, 1440]) {
      const height = width === 1440 ? 900 : width === 390 ? 844 : 800;
      await page.setViewportSize({width, height}); await page.waitForTimeout(250);
      await page.waitForFunction(width => innerWidth === width, width); // the resize must have reached the page
      const bounds = await page.evaluate(() => {
        const rect = id => {const r = document.getElementById(id).getBoundingClientRect(); return {x: r.x, y: r.y, right: r.right, bottom: r.bottom};};
        const blocked = ['chat-input', 'send-btn', 'mode-badge', 'background-swarm'].map(id => {
          const el = document.getElementById(id), r = el.getBoundingClientRect(), top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
          return el.contains(top) ? '' : `${id} at (${Math.round(r.x + r.width / 2)}, ${Math.round(r.y + r.height / 2)}) of ${innerWidth}x${innerHeight} is covered by ${top ? `${top.tagName}#${top.id}.${top.className}` : 'nothing'}`;
        }).filter(Boolean);
        return {orb: rect('hud-core'), badge: rect('mode-badge'), send: rect('send-btn'), input: rect('chat-input'), conversation: rect('conversation'), width: document.documentElement.scrollWidth,
          blocked, hit: blocked.length === 0};
      });
      assert(bounds.hit, `Blocked controls at ${width}: ${bounds.blocked.join('; ')}`); assert(bounds.width <= width);
      assert(bounds.send.right <= width && bounds.send.bottom <= height);
      assert(bounds.orb.right > bounds.orb.x && bounds.orb.right <= bounds.badge.x && bounds.orb.bottom <= bounds.conversation.y);
      for (const theme of ['dark','light']) {
        const overlaps = await page.evaluate(theme => {
          document.documentElement.dataset.theme = theme;
          const box = selector => document.querySelector(selector).getBoundingClientRect();
          return box('.replay-panel').bottom > box('#conversation').top + 1 ||
            box('#conversation').bottom > box('.composer-area').top + 1;
        }, theme);
        assert(!overlaps, `HUD overlaps at ${width} × ${height} in ${theme}`);
      }
      await page.evaluate(() => {document.documentElement.dataset.theme = 'dark';});
      if (width === 1000) {
        await page.screenshot({path: path.join(output, 'hud-three-desktop.png')});
        await page.locator('#theme-toggle').check(); await page.waitForTimeout(250);
        await page.screenshot({path: path.join(output, 'hud-three-light.png')});
        await page.locator('#theme-toggle').uncheck();
      }
      if (width === 390) await page.screenshot({path: path.join(output, 'hud-three-mobile.png')});
    }
    const dimensions = await page.locator('.webgl-core').evaluate(canvas => [canvas.width, canvas.height]);
    await page.evaluate(() => { busy = false; });
    assert(dimensions.every(size => size <= 240));
    assert.equal(await page.evaluate(() => coreStats.instances), 1);
    await page.evaluate(() => {
      const gl = document.querySelector('.webgl-core').getContext('webgl2') || document.querySelector('.webgl-core').getContext('webgl');
      gl.getExtension('WEBGL_lose_context').loseContext();
    });
    await page.waitForFunction(() => document.querySelector('.core-orb').dataset.coreMode === 'fallback');
    assert.equal(await page.evaluate(() => coreStats.disposed), 1);
    await page.locator('#new-chat').click();
    await page.locator('#chat-input').fill('After GPU loss'); await page.locator('#send-btn').click();
    await page.getByText('Verified reply', {exact: true}).waitFor();
    assert.deepEqual(ui.errors, []); assert.deepEqual(ui.violations, []);
    assert.equal(await page.evaluate(() => window.coreViolation), undefined);
    const timings = await page.evaluate(() => coreStats.durations.slice(5).sort((a,b) => a-b));
    console.log(`PASS WebGL: ${count} frames/second; render-call p95 ${timings[Math.floor(timings.length * .95)].toFixed(2)} ms (test browser only).`);
    await page.close();
    for (const mode of ['no-webgl', 'missing-three']) {
      const ui = await fixture(browser, mode);
      assert.equal(await ui.page.locator('.core-orb').getAttribute('data-core-mode'), 'fallback', mode);
      await chatChecks(ui); assert.deepEqual(ui.errors, []); assert.deepEqual(ui.violations, []);
      await ui.page.close();
    }
    console.log('PASS send/Enter/multiline/Incognito; 1000x800 and five responsive sizes; control hit tests; drag; bounded DPR; single renderer; pause/resume/reduced motion; GPU loss and missing WebGL/vendor fallback; strict CSP.');
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
