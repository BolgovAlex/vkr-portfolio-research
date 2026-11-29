const assert = require('node:assert/strict');
const { readFile } = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright');

const base = process.argv[2] || 'http://127.0.0.1:8765';
const savedId = 'm08-56a599bfff856a45e4c9-bcb502d7890b';
const title = 'Удержание позиций на исторических ценах';
const normalize = value => value.replace(/[\u202f\u00a0]/g, ' ');
const number = value => normalize(new Intl.NumberFormat('ru', {
  minimumFractionDigits: 2, maximumFractionDigits: 2,
}).format(Number(value)));

async function checkTable(page, expected) {
  const control = page.getByRole('region', { name: 'Исторический результат и сценарный риск' });
  await page.getByRole('heading', { name: title }).waitFor();
  const header = normalize(await control.locator('thead').innerText());
  assert.match(header, /Сценарный VaR 95%/);
  const rows = control.locator('tbody tr');
  assert.equal(await rows.count(), 2);
  for (const [index, method] of ['markowitz', 'kelly'].entries()) {
    const text = normalize(await rows.nth(index).innerText());
    assert(text.includes(number(expected.books[method].historical_growth_pct) + '%'));
    assert(text.includes('$' + number(expected.books[method].terminal_nav_usd)));
  }
}

async function calculate(page, horizon) {
  await page.goto(base);
  await page.locator('#horizon').selectOption(horizon);
  const started = page.waitForResponse(response => response.url() === `${base}/jobs`);
  await page.getByRole('button', { name: 'Рассчитать', exact: true }).click();
  assert.equal((await started).status(), 202);
  await page.getByRole('heading', { name: 'Результат сравнения' }).waitFor({ timeout: 90_000 });
}

(async () => {
  const expected = JSON.parse(await readFile(path.join(__dirname, 'result.json')));
  const saved = await readFile(path.join(__dirname, '../clean_u4', savedId + '.json'));
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 900 } });
    assert.equal((await page.goto(`${base}/result/${savedId}`)).status(), 200);
    await checkTable(page, expected);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    assert(await page.getByRole('region', { name: 'Исторический результат и сценарный риск' })
      .evaluate(element => element.scrollWidth <= element.clientWidth));
    const exportResponse = await page.request.get(`${base}/export/${savedId}`);
    assert.equal(exportResponse.status(), 200);
    assert.deepEqual(await exportResponse.body(), saved);
    if (process.env.VKR_M08_HOLDING_SCREENSHOT) {
      await page.getByRole('heading', { name: title }).locator('..').screenshot({
        path: process.env.VKR_M08_HOLDING_SCREENSHOT,
      });
    }

    await page.setViewportSize({ width: 1280, height: 900 });
    await calculate(page, '252');
    await checkTable(page, expected);
    await calculate(page, '756');
    assert.equal(await page.getByRole('heading', { name: title }).count(), 0);
    console.log(JSON.stringify({
      archived_case_at_390px: true, unchanged_archived_json: true,
      live_252_comparison: true, live_756_without_historical_comparison: true,
    }));
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
