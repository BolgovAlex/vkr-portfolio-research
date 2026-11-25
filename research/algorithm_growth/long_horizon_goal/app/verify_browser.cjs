const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { existsSync } = require('node:fs');
const { readFile } = require('node:fs/promises');
const path = require('node:path');
const { performance } = require('node:perf_hooks');
const { chromium } = require('playwright');

const BASE = process.argv[2] || 'http://127.0.0.1:8766';
const adjacent = path.resolve(__dirname, '..');
const model = existsSync(path.join(adjacent, 'protocol.json')) ? adjacent
  : path.join(__dirname, '../../vkr_long_goal_2026-11-25/model');

async function load(name) {
  return JSON.parse(await readFile(path.join(model, name)));
}

async function fill(page, months, goal, initial = 100000, deposit = 1000) {
  await page.goto(BASE);
  for (const [id, value] of Object.entries({ months, goal, initial, deposit })) {
    await page.locator(`#${id}`).fill(String(value));
  }
}

function percentage(value) {
  return `${(value * 100).toFixed(2).replace('.', ',')}%`;
}

async function compare(page, test) {
  const { months, goal, chance, cash, initial, deposit } = test;
  await fill(page, months, goal, initial, deposit);
  const response = page.waitForResponse(response => response.url() === `${BASE}/calculate`);
  const observeProgress = months === 36 && initial === undefined
    ? page.getByText('Идет расчет модели и денежного контроля', { exact: true }).waitFor({ timeout: 5000 })
    : Promise.resolve();
  if (months === 36 && initial === undefined) {
    await page.route(`${BASE}/calculate`, async route => {
      await observeProgress;
      await route.continue();
    }, { times: 1 });
  }
  const started = performance.now();
  await Promise.all([observeProgress, page.getByRole('button', { name: 'Рассчитать' }).click({ noWaitAfter: true })]);
  assert.equal((await response).status(), 200);
  await page.getByRole('heading', { name: 'Результат расчета' }).waitFor();
  assert.equal(await page.getByTestId('chance').textContent(), percentage(chance));
  assert.equal((await page.getByTestId('cash').textContent()).replace(/\s/g, ''), `$${cash}`);
  const progress = await page.getByRole('progressbar').evaluate(element => element.value);
  assert.equal(progress, Number(Math.min(100, cash / goal * 100).toFixed(1)));
  const elapsed = performance.now() - started;
  return { months, goal, cash, model_chance: chance, elapsed_ms: Math.round(elapsed) };
}

async function invalidTerm(page, months) {
  await fill(page, months, 150000);
  assert.equal(await page.locator('#months').evaluate(element => element.checkValidity()), false);
  await page.locator('#goal-form').evaluate(form => { form.noValidate = true; });
  const response = page.waitForResponse(response => response.url() === `${BASE}/calculate`);
  await page.getByRole('button', { name: 'Рассчитать' }).click({ noWaitAfter: true });
  assert.equal((await response).status(), 422);
  assert.match(await page.getByRole('alert').innerText(), /от 36 до 60 месяцев/);
  assert.equal(await page.getByRole('heading', { name: 'Результат расчета' }).count(), 0);
  return months;
}

async function main() {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: 'ru-RU' });
    page.setDefaultTimeout(160000);
    page.setDefaultNavigationTimeout(160000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const pilots = await Promise.all([36, 48, 60].map(months => load(`pilot_${months}.json`)));
    const checks = pilots.map(pilot => ({ months: pilot.months, goal: pilot.real_goal_usd,
      cash: pilot.cash_contribution_only_usd, chance: pilot.optimal_goal_chance_by_information.first_session }));
    const funding = await load('funding_90.json');
    const horizon = funding.horizon.tested_months.find(row => row.months === 39);
    checks.splice(1, 0, { months: 39, goal: 150000, cash: 139000, chance: horizon.chance });
    checks.push({ months: 36, goal: 100000, cash: 100010, chance: 1, initial: 100010, deposit: 0 });

    const cases = [];
    const expectedSha = createHash('sha256').update(await readFile(path.join(model, 'protocol.json'))).digest('hex');
    for (const check of checks) {
      const sample = await compare(page, check);
      cases.push(sample);
      if (check.months === 36 && check.initial === undefined) {
        if (process.env.VKR_GOALS_PREVIEW) await page.screenshot({ path: process.env.VKR_GOALS_PREVIEW });
        await page.setViewportSize({ width: 390, height: 830 });
        await page.getByText('Границы модели и версия расчета', { exact: true }).click();
        assert.ok(await page.getByText(expectedSha, { exact: true }).isVisible());
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth === window.innerWidth));
        await page.setViewportSize({ width: 1440, height: 900 });
      }
    }
    const invalid = [await invalidTerm(page, 35), await invalidTerm(page, 61)];
    const money = await page.request.post(`${BASE}/calculate`, { form: { months: 36, initial: 100001, deposit: 1000, goal: 150000 } });
    assert.equal(money.status(), 422);
    assert.match(await money.text(), /с шагом 10 долларов/);
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ cases, invalid_months: invalid, invalid_quantum_rejected: true,
      desktop_width: 1440, mobile_width: 390, model_protocol_sha256: expectedSha }, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
