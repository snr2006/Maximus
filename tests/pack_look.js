/* Shared by the search-bar browser tests. */
'use strict';
const assert = require('node:assert/strict');
// Every size and both themes: nothing is cut off, nothing scrolls sideways, and the words are easy to read.
async function checkLook(page, name, SHOT) {
  for (const viewport of [{width: 1280, height: 1000}, {width: 1000, height: 772}, {width: 360, height: 560}]) {
    await page.setViewportSize(viewport);
    for (const theme of ['dark', 'light']) {
      await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
      await page.evaluate(() => Promise.allSettled(document.getAnimations().filter(item => item instanceof CSSTransition).map(item => item.finished)));
      const wrong = await page.evaluate(() => {
        const numbers = color => color.match(/[\d.]+/g).map(Number), luminance = ([r, g, b]) => [r, g, b].map(v => v / 255).map(v => v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4).reduce((sum, v, at) => sum + v * [.2126, .7152, .0722][at], 0);
        const behind = item => { for (let node = item; node; node = node.parentElement) { const color = numbers(getComputedStyle(node).backgroundColor); if (color.length < 4 || color[3] === 1) return color; } return [255, 255, 255]; };
        const found = [];
        for (const item of document.querySelectorAll('#pack-panel, #pack-panel *, #composer, #composer *')) {
          if (!item.offsetParent || item.closest('.sr-only') || /^(SELECT|OPTION|TEXTAREA)$/.test(item.tagName)) continue;
          const style = getComputedStyle(item);
          if (style.display !== 'inline' && item.clientWidth && item.scrollWidth > item.clientWidth + 1) found.push(`cut off: ${item.tagName} ${item.className} ${item.textContent.slice(0, 40)}`);
          if (item.closest('.pack-simple, .pack-doing, .pack-two, .pack-halves, .pack-plan, #pack-result') && [...item.childNodes].some(node => node.nodeType === 3 && node.data.trim())) {
            const [front, back] = [luminance(numbers(style.color)), luminance(behind(item))], contrast = (Math.max(front, back) + .05) / (Math.min(front, back) + .05);
            if (contrast < 4.5) found.push(`contrast ${contrast.toFixed(2)}: ${item.tagName} ${item.textContent.slice(0, 40)}`);
          }
        }
        if (document.documentElement.scrollWidth > innerWidth + 1) found.push('sideways scrolling');
        if (document.getElementById('composer').getBoundingClientRect().bottom > innerHeight + 1) found.push('the search bar is outside the window');
        return found;
      });
      if (SHOT) await page.screenshot({path: SHOT.replace('MODE', `${name}-${theme}-${viewport.width}`)});
      assert.deepEqual(wrong, [], `${name} ${theme} ${viewport.width}`);
    }
  }
  await page.setViewportSize({width: 1280, height: 1000});
}
module.exports = {checkLook};
