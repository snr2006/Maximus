/* Optional visual QA: node tests/check_export_browser.js <project-local report.html>. */
'use strict';
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const root = path.resolve(__dirname, '..');
(async () => {
  const report = fs.realpathSync(process.argv[2]);
  assert(report.startsWith(path.join(root, 'data/exports') + path.sep));
  const browser = await chromium.launch({headless: true, executablePath: process.env.MAXIMUS_TEST_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  try {
    const page = await browser.newPage(), external = [], errors = [];
    page.on('request', request => { if (/^https?:/.test(request.url())) external.push(request.url()); });
    page.on('pageerror', error => errors.push(error.message));
    await page.route(/^https?:/, route => route.abort());
    await page.goto(pathToFileURL(report).href);
    assert.equal(await page.locator('script,iframe,img,form').count(), 0);
    assert.equal(await page.locator('h1').count(), 1);
    assert.equal(await page.locator('article').count(), 1);
    assert(await page.locator('section').count() >= 4);
    for (const width of [1200, 390]) {
      await page.setViewportSize({width, height: 1000});
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.screenshot({path: path.join(root, `build/export-preview-${width}.png`)});
    }
    await page.emulateMedia({media: 'print'});
    await page.setViewportSize({width: 794, height: 1123});
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.screenshot({path: path.join(root, 'build/export-preview-print.png')});
    assert.deepEqual(external, []); assert.deepEqual(errors, []);
    console.log('PASS executive HTML: desktop/mobile/print layout, semantic sections, no scripts or remote requests.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
