// Optional UI acceptance run. Requires Playwright and an installed Chrome.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright');

async function main() {
  const root = path.resolve(__dirname, '..');
  const out = path.join(root, 'results', 'screenshots');
  await fs.mkdir(out, { recursive: true });
  const url = 'http://127.0.0.1:8765';
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 },
      locale: 'zh-CN', timezoneId: 'Asia/Shanghai' });
    const jsErrors = [];
    page.on('pageerror', error => jsErrors.push(error.message));
    const summary = await (await page.request.get(url + '/api/summary')).json();
    async function capture(name) {
      await page.screenshot({path: path.join(out, name + '.png')});
    }
    await page.goto(url);
    await page.waitForFunction(() => document.querySelector('#valid').textContent === '6,442,262');
    for (const amount of Object.values(summary.nodes)) {
      assert((await page.locator('#shards').innerText()).includes(amount.toLocaleString('en-US')));
    }
    await page.waitForSelector('#world-map[data-loaded="true"]');
    const {bins} = await (await page.request.get(url + '/api/grid')).json();
    assert.equal(bins.reduce((total,cell) => total + cell[2], 0), summary.valid);
    const twin = await Promise.all(['A','B'].map(async n =>
      (await (await page.request.get(url+'/api/query?uid=557&node='+n)).json()).rows));
    assert.deepEqual(twin[0],twin[1]);
    await capture('01-入库概况');
    await page.locator('nav a[href="/quality"]').click();
    await page.waitForSelector('.sample-pair .record');
    const pair = summary.samples.ambiguous[0];
    for (const row of [pair.first, pair.second]) {
      assert((await page.locator('#quality-items').innerText()).includes(String(row.line)));
    }
    await capture('02-地点歧义');
    await page.locator('[data-kind="invalid"]').click();
    assert((await page.locator('#quality-items').innerText()).includes('剔除'));
    await page.locator('[data-kind="duplicates"]').click();
    assert((await page.locator('#quality-items .record').count()) >= 2);
    await page.locator('nav a[href="/query"]').click();
    for (const node of ['A', 'B']) {
      await page.locator('#example-' + node.toLowerCase()).click();
      await page.waitForFunction(n => document.querySelector('#result-meta').textContent.includes('节点 ' + n), node);
      assert((await page.locator('#results tbody tr').count()) > 0);
      await capture('03-用户查询-' + node);
      if (node === 'A') {
        const first = await page.locator('#results tbody tr').first().innerText();
        await page.locator('#next').click();
        await page.waitForFunction(() => document.querySelector('#page-number').textContent.includes('2') &&
          !!document.querySelector('#results tbody tr'));
        assert.notEqual(await page.locator('#results tbody tr').first().innerText(), first);
      }
    }
    async function filter(uid, day) {
      await page.locator('#uid').fill(String(uid));
      await page.locator('#start').fill(day);
      await page.locator('#end').fill(day);
      const done = page.waitForResponse(r => new URL(r.url()).pathname === '/api/query');
      await page.locator('#filters button').click();
      await done;
      await page.waitForFunction(() => document.querySelector('#result-meta').textContent.includes('来源节点'));
    }
    const [uid, stamp] = pair.first.raw.split('\t');
    await filter(uid, stamp.slice(0,10));
    const returned = await page.locator('#results tbody tr').allTextContents();
    for (const row of [pair.first, pair.second]) {
      assert(returned.some(t => t.includes(row.raw.split('\t')[4]) && t.includes(String(row.line))));
    }
    assert(returned.every(t => t.includes(stamp.slice(0,10))));
    const sharedPin = page.locator('.checkin-pin.ambiguous').first();
    await sharedPin.click();
    for (const record of [pair.first, pair.second]) {
      assert((await page.locator('.leaflet-popup-content').innerText()).includes(String(record.line)));
    }
    assert.equal(await page.locator('tr.selected-row').count(), 2);
    await capture('04-日期筛选');
    await filter(uid, '1999-01-01');
    assert((await page.locator('#results').innerText()).includes('没有符合条件'));
    assert(await page.locator('#point-panel').isHidden());
    assert.deepEqual(jsErrors, []);
    await fs.writeFile(path.join(root, 'results', 'browser.json'), JSON.stringify({
      batch:summary.batch, passed:true, checked_at:new Date().toISOString(),
      examples:summary.examples, ambiguity_lines:[pair.first.line,pair.second.line],
      checks:['概况与数据库计数','质量样例','示例 A/B','分页','UTC 单日筛选','歧义两行仍可查询','空结果','单副本网格计数及 A/B 查询一致','同点地图与表格联动'],
      javascript_errors:jsErrors
    },null,2));
    console.log('Chrome 浏览器验收通过，截图已保存。');
  } finally { await browser.close(); }
}
main().catch(error => {console.error(error); process.exitCode = 1;});
