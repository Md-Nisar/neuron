const { chromium } = require('playwright');
const pages = ['vega_interp','vega_default','echarts_html','echarts_tpl','echarts_rich','echarts_rich_canvas','flint_static','flint_vl','flint_vl_css','flint_ec'];
(async () => {
  const b = await chromium.launch(); const out = {};
  for (const p of pages) {
    const pg = await b.newPage({ viewport: { width: 640, height: 400 } });
    const csp = [];
    pg.on('console', m => { const t = m.text(); if (/Content Security Policy|Refused/.test(t)) csp.push(t.slice(0, 220)); });
    await pg.goto(`http://127.0.0.1:8971/${p}.html`);
    await pg.waitForFunction(() => window.__done, null, { timeout: 15000 }).catch(() => {});
    await pg.waitForTimeout(800);
    const st = await pg.evaluate(() => {
      const root = document.getElementById('chart');
      const svg = root.querySelector('svg'); const canvas = root.querySelector('canvas');
      return { done: window.__done || null, err: window.__err || [], v: window.__v,
        svgShapes: svg ? svg.querySelectorAll('path,rect').length : 0, canvas: !!canvas, html: root.innerHTML.length };
    });
    // hover the tallest-ish point in the plot area
    const box = await pg.locator('#chart').boundingBox();
    let tip = null;
    if (box) {
      for (const [fx, fy] of [[0.15,0.6],[0.25,0.7],[0.35,0.75]]) {
        await pg.mouse.move(box.x + box.width*fx, box.y + Math.min(box.height,300)*fy); await pg.waitForTimeout(400);
        tip = await pg.evaluate(() => {
          const t = document.querySelector('[title]:not(title)'); if (t && t.getAttribute('title')) return 'title-attr: ' + t.getAttribute('title').slice(0,60);
          const divs = [...document.querySelectorAll('div')].filter(d => d.id !== 'chart' && d.offsetParent !== null && /\d/.test(d.textContent) && getComputedStyle(d).position === 'absolute');
          if (divs.length) return 'html-tooltip: ' + divs[0].textContent.slice(0,60) + ' | styled=' + (getComputedStyle(divs[0]).backgroundColor);
          const txt = [...document.querySelectorAll('#chart svg text')].map(t=>t.textContent).filter(s=>/:/.test(s)); if (txt.length) return 'svg-text: ' + txt.join(' ').slice(0,60);
          return null; });
        if (tip) break;
      }
    }
    await pg.screenshot({ path: `${process.argv[2]}/${p}.png` });
    out[p] = { ...st, tooltip: tip, consoleCsp: csp.slice(0,6), cspCount: csp.length };
    await pg.close();
  }
  await b.close(); console.log(JSON.stringify(out, null, 1));
})();
