const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { readFile } = require('node:fs/promises');
const path = require('node:path');
const { performance } = require('node:perf_hooks');
const { chromium } = require('playwright');

const base = process.argv[2] || 'http://127.0.0.1:8765';
const repeat = process.argv[3] === 'reopen';
const runsDir = process.env.VKR_M08_RUNS_DIR || path.join(__dirname, 'runs');

async function run(page, values, expectedState = 'complete') {
  await page.goto(base);
  await page.locator('#date').fill(values.date);
  await page.locator('#capital').fill(values.capital);
  await page.locator('#profile').selectOption(values.profile);
  await page.locator('#max-loss').fill(values.limit ?? '');
  await page.locator('#horizon').selectOption(values.horizon ?? '252');
  await page.locator('#currency').selectOption(values.currency ?? 'USD');
  await page.locator('#tickers').fill(values.tickers ?? '');
  const created = page.waitForResponse(response => response.url() === `${base}/jobs`);
  const started = performance.now();
  await page.getByRole('button', { name: 'Рассчитать', exact: true }).click();
  const reply = await created;
  assert.equal(reply.status(), 202);
  const job = await reply.json();
  if (expectedState === 'cancelled') {
    await page.getByRole('button', { name: 'Отменить расчет' }).click();
    await page.getByText('Расчет отменен', { exact: true }).waitFor();
  } else if (expectedState === 'complete') {
    await page.getByRole('heading', { name: 'Результат сравнения' }).waitFor({ timeout: 90_000 });
  } else {
    await page.getByRole('alert').waitFor();
  }
  const resolved = await (await page.request.get(`${base}/jobs/${job.job_id}`)).json();
  assert.equal(resolved.state, expectedState);
  assert.equal(Boolean(resolved.result_url), expectedState === 'complete');
  return { ...resolved, elapsed_ms: Math.round(performance.now() - started) };
}

async function validateArchive(page, expected, entry = null) {
  await page.getByRole('link', { name: 'Сохраненные', exact: true }).click();
  const row = page.getByRole('listitem').filter({ hasText: '31.12.2019 · $100\u202f000,00 · Умеренный · 252 сессий' });
  const linkFilter = entry ? page.locator(`[href="/result/${entry}"]`) : row.getByRole('link', { name: 'Открыть расчет' }).first();
  const started = performance.now();
  await linkFilter.click();
  assert.ok(await page.getByRole('heading', { name: 'Результат сравнения' }).isVisible());
  const openMs = Math.round(performance.now() - started);
  const link = page.getByRole('link', { name: 'Скачать JSON' });
  const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
  const exported = await readFile(await download.path());
  assert.equal(download.suggestedFilename(), exportedFilename(exported));
  assert.deepEqual(exported, await readFile(path.join(runsDir, download.suggestedFilename())));
  const record = JSON.parse(exported);
  assert.equal(record.schema_version, 1);
  if (expected) assert.deepEqual(record.core, expected);
  assert.equal(record.core.risk.horizon_sessions, 252);
  for (const [method, orders] of Object.entries(record.submitted_orders)) {
    assert.equal(orders.length, record.core.books[method].order_count);
    assert.ok(orders.every(row => Number.isInteger(row.shares) && row.shares > 0));
  }
  const zipLink = page.getByRole('link', { name: 'Скачать ZIP' });
  const zipHref = await zipLink.getAttribute('href');
  const [bundle] = await Promise.all([page.waitForEvent('download'), zipLink.click()]);
  const bundlePath = await bundle.path();
  assert.equal(bundle.suggestedFilename(), `${record.record_id}.zip`);
  const again = await page.request.get(new URL(zipHref, base).href);
  assert.equal(again.status(), 200);
  assert.deepEqual(await readFile(bundlePath), await again.body());
  const verification = execFileSync(process.env.VKR_M08_ZIP_PYTHON || 'python3', [
    '-B', path.join(__dirname, 'verify_export.py'), await download.path(), bundlePath,
  ], { encoding: 'utf8' });
  return { record, zip: JSON.parse(verification), open_ms: openMs };
}

function exportedFilename(payload) {
  return `${JSON.parse(payload).record_id}.json`;
}

async function main() {
  const browser = await chromium.launch();
  try {
    const sample = process.env.VKR_M08_SAMPLE;
    const expected = sample ? JSON.parse(await readFile(sample)) : null;
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const baseParams = { date: '2019-12-31', capital: '100000', profile: 'moderate' };
    if (repeat) {
      await page.goto(base);
      const { record, zip, open_ms } = await validateArchive(page, expected, process.env.VKR_M08_USD_RECORD);
      if (process.env.VKR_M08_PREVIEW) await page.screenshot({ path: process.env.VKR_M08_PREVIEW });
      const eurId = process.env.VKR_M08_EUR_RECORD;
      const eur = eurId ? await validateArchive(page, null, eurId) : null;
      if (eur) {
        assert.equal(await page.locator('#currency').inputValue(), 'EUR');
        assert.equal(await page.locator('#tickers').inputValue(), 'AAPL, AMD, MSFT');
      }
      assert.deepEqual(errors, []);
      console.log(JSON.stringify({ reopened: record.record_id, open_ms, exported_bytes_match: true, zip,
        eur_reopened: eur?.record.record_id, eur_open_ms: eur?.open_ms, eur_zip: eur?.zip }));
      return;
    }

    const baseline = await run(page, baseParams);
    assert.ok(await page.getByRole('heading', { name: 'Результат сравнения' }).isVisible());
    assert.match(await page.getByRole('article', { name: 'Марковиц' }).innerText(), /8 из 9/);
    assert.match(await page.getByRole('article', { name: 'Келли' }).innerText(), /9 из 10/);
    const entry = new URL(page.url()).pathname.split('/').at(-1);
    const save = page.getByRole('button', { name: 'Сохранить расчет' });
    const firstSave = await save.isVisible();
    if (firstSave) {
      const unsaved = await context.request.get(page.url().replace('/result/', '/export/'));
      assert.equal(unsaved.status(), 404);
      await save.click();
    }
    const { record, zip } = await validateArchive(page, expected, entry);
    if (process.env.VKR_M08_PREVIEW) await page.screenshot({ path: process.env.VKR_M08_PREVIEW });

    await page.setViewportSize({ width: 390, height: 844 });
    const table = page.getByRole('region', { name: 'Парная таблица позиций' });
    assert.ok(await table.evaluate(element => element.scrollWidth > element.clientWidth));
    await page.getByText('Версия расчета и контрольные суммы', { exact: true }).click();
    assert.ok(await page.getByText(record.record_sha256, { exact: true }).isVisible());
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth === window.innerWidth));
    await page.setViewportSize({ width: 1440, height: 900 });

    const unsupported = await run(page, { ...baseParams, profile: 'conservative', limit: '11' }, 'refused');
    assert.match(await page.getByRole('alert').innerText(), /от 0% до 10%/);
    assert.equal(await page.getByRole('heading', { name: 'Результат сравнения' }).count(), 0);

    const strictParams = { date: '2020-03-31', capital: '100000', profile: 'conservative' };
    const rejection = await run(page, strictParams);
    assert.match(await page.getByRole('article', { name: 'Келли' }).innerText(), /Пакет отклонен.*ES 10,36%/s);
    assert.match(await page.getByRole('article', { name: 'Марковиц' }).innerText(), /11 из 11/);
    const tightened = await run(page, { ...strictParams, limit: '0' });
    assert.equal(await page.getByText('Счет в деньгах', { exact: true }).count(), 2);

    const small = await run(page, { date: '2020-01-31', capital: '1000', profile: 'moderate' });
    assert.match(await page.getByRole('article', { name: 'Марковиц' }).innerText(), /\$814,58/);
    assert.match(await page.getByRole('article', { name: 'Келли' }).innerText(), /\$903,93/);
    assert.deepEqual(await page.getByRole('row').filter({ has: page.getByRole('rowheader', { name: 'AMD', exact: true }) })
      .getByRole('cell').allTextContents(), ['10,00%', '2', '2', '10,00%', '2', '2']);
    const incomplete = await run(page, { ...baseParams, date: '2019-12-30' }, 'incomplete');
    assert.equal(incomplete.reason, 'signal_outside_supported_release');
    assert.match(await page.getByRole('alert').innerText(), /30.12.2019/);
    assert.equal(await page.locator('#date').inputValue(), '2019-12-30');
    assert.equal(await page.locator('.results').count(), 0);

    const cancelled = await run(page, { ...baseParams, horizon: '1260' }, 'cancelled');
    assert.equal(await page.locator('#horizon').inputValue(), '1260');
    assert.equal(await page.locator('.results').count(), 0);

    for (const horizon of ['756', '1260']) {
      await run(page, { ...baseParams, horizon });
      assert.match(await page.locator('.scope').innerText(), new RegExp(`${horizon}.*252`, 's'));
      assert.equal(await page.locator('#horizon').inputValue(), horizon);
      assert.match(await page.locator('.context-note').innerText(), /253/);
    }
    const unknownTicker = await run(page, { ...baseParams, tickers: 'AAPL,ZZZINVALID' }, 'refused');
    assert.equal(unknownTicker.reason, 'unavailable_universe');
    assert.match(await page.getByRole('alert').innerText(), /ZZZINVALID/);
    assert.equal(await page.locator('#tickers').inputValue(), 'AAPL,ZZZINVALID');

    const eur = await run(page, { ...baseParams, capital: '100000.01', currency: 'EUR', tickers: 'msft, aapl, amd' });
    const eurEntry = eur.result_url.split('/').at(-1);
    await page.getByRole('button', { name: 'Сохранить расчет' }).click();
    const eurArchive = await validateArchive(page, null, eurEntry);
    const eurCore = eurArchive.record.core;
    assert.deepEqual(eurCore.capital_input, { amount: '100000.01', currency: 'EUR', usd_per_eur: '1.1234', rate_date: '2019-12-31' });
    assert.equal(eurCore.capital_usd, '112340.01');
    assert.equal(eurCore.currency, 'USD');
    assert.equal(eurCore.eligible_securities, 3);
    assert.deepEqual(eurCore.selected_tickers, ['AAPL', 'AMD', 'MSFT']);
    assert.ok(Object.values(eurCore.books).every(book =>
      book.fill_count > 0 && book.positions.every(position => eurCore.selected_tickers.includes(position.ticker))));
    assert.equal(await page.locator('#currency').inputValue(), 'EUR');
    assert.equal(await page.locator('#tickers').inputValue(), 'AAPL, AMD, MSFT');
    assert.match(await page.getByText(/Деньги, издержки и риск рассчитаны в USD/).innerText(), /112\u202f340,01/);
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({
      baseline, unsupported, rejection, tightened, small, incomplete, cancelled, mobile_width: 390, firstSave,
      archive_record_id: record.record_id, archive_sha256: record.record_sha256, exported_bytes_match: true, zip,
      unknownTicker, eur, eur_archive_record_id: eurEntry, eur_zip: eurArchive.zip,
    }, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
