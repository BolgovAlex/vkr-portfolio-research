const assert = require('node:assert/strict');
const { chromium } = require('playwright');

const base = process.argv[2] || 'http://127.0.0.1:8765';
const running = { job_id: '12345678901234567890123456789012', state: 'running' };
const jobURL = `${base}/jobs/${running.job_id}`;
const completed = { ...running, state: 'complete', result_url: '/result/finished-before-cancellation' };

async function prepare(page, horizon = '252') {
  await page.goto(base);
  await page.locator('#date').fill('2019-12-31');
  await page.locator('#capital').fill('100000');
  await page.locator('#profile').selectOption('moderate');
  await page.locator('#horizon').selectOption(horizon);
}

function submit(page) {
  return page.getByRole('button', { name: 'Рассчитать', exact: true }).click();
}

function cancel(page) {
  return page.getByRole('button', { name: 'Отменить расчет' }).click();
}

async function verifyPendingPoll(page) {
  await page.route(`${base}/jobs`, route => route.fulfill({ status: 202, json: running }));
  let releaseStatus;
  const heldStatus = new Promise(resolve => { releaseStatus = resolve; });
  let finishPoll;
  const pollFinished = new Promise(resolve => { finishPoll = resolve; });
  await page.route(jobURL, async route => {
    // Удерживаем старое состояние, пока пользователь отменяет расчет.
    await heldStatus;
    try {
      await route.fulfill({ json: completed });
    } catch {
      // Браузер вправе прервать исходный GET.
    } finally {
      finishPoll();
    }
  });
  await page.route(`${jobURL}/cancel`, route => route.fulfill({
    json: { ...running, state: 'cancelled', message: 'Расчет отменен' },
  }));
  await prepare(page);
  const polling = page.waitForRequest(jobURL);
  await submit(page);
  await polling;
  try {
    const requestedCancel = page.waitForRequest(`${jobURL}/cancel`, { timeout: 3000 });
    await cancel(page);
    await requestedCancel;
    await page.getByText('Расчет отменен', { exact: true }).waitFor();
    releaseStatus();
    await pollFinished;
    await page.getByText('Расчет отменен', { exact: true }).waitFor();
    assert.equal(page.url(), `${base}/`);
  } finally {
    releaseStatus();
  }
}

async function verifyFinishedFirst(page) {
  let answerCreation;
  let cancelRequests = 0;
  const creation = new Promise(resolve => { answerCreation = resolve; });
  await page.route(`${base}/jobs`, async route => {
    await creation;
    await route.fulfill({ status: 202, json: completed });
  });
  await page.route(`${jobURL}/cancel`, route => {
    cancelRequests += 1;
    return route.fulfill({ status: 503, json: { message: 'Отмена временно недоступна' } });
  });
  await prepare(page);
  const started = page.waitForRequest(`${base}/jobs`);
  await submit(page);
  await started;
  await cancel(page);
  answerCreation();
  const link = page.getByRole('link', { name: 'Открыть результат' });
  await link.waitFor();
  assert.equal(await link.getAttribute('href'), completed.result_url);
  assert.equal(cancelRequests, 0);
  assert.equal(page.url(), `${base}/`);
}

async function verifyProgressStages(page) {
  let portfoliosReady = 0;
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route(`${base}/jobs`, route => route.fulfill({ status: 202, json: {
    ...running, portfolios_ready: 0,
  } }));
  await page.route(jobURL, route => route.fulfill({ json: {
    ...running, portfolios_ready: portfoliosReady,
  } }));
  await prepare(page, '1260');
  await submit(page);
  const progress = page.locator('#form-status');
  const stages = [
    'Готовим входы и рассчитываем первый портфель…',
    'Первый портфель рассчитан. Рассчитываем второй…',
    'Оба портфеля рассчитаны. Собираем отчет о риске…',
  ];
  for (const [count, message] of stages.entries()) {
    portfoliosReady = count;
    await page.getByText(message, { exact: true }).waitFor();
    assert.equal(await progress.textContent(), message);
    const box = await progress.boundingBox();
    assert.ok(box.x >= 0 && box.x + box.width <= 390);
    assert.ok(await page.getByRole('button', { name: 'Отменить расчет' }).isEnabled());
  }
}

async function verifyRealCancelAndRestart(page) {
  await prepare(page, '1260');
  const started = page.waitForResponse(`${base}/jobs`);
  await submit(page);
  const job = await (await started).json();
  assert.equal(job.portfolios_ready, 0);
  const duplicate = await page.request.post(`${base}/jobs`, {
    form: { date: '2019-12-31', capital: '100000', profile: 'moderate', horizon: '252', currency: 'USD' },
  });
  assert.equal(duplicate.status(), 409);
  await cancel(page);
  await page.getByText('Расчет отменен', { exact: true }).waitFor();
  const stopped = await (await page.request.get(`${base}/jobs/${job.job_id}`)).json();
  assert.equal(stopped.state, 'cancelled');
  assert.equal(stopped.portfolios_ready, undefined);
  assert.equal(stopped.result_url, undefined);
  await submit(page);
  await page.getByRole('heading', { name: 'Результат сравнения' }).waitFor({ timeout: 90_000 });
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.VKR_M08_CHROMIUM_PATH });
  try {
    const checks = [verifyProgressStages, verifyPendingPoll, verifyFinishedFirst, verifyRealCancelAndRestart];
    for (const check of checks) {
      const page = await browser.newPage();
      try {
        await check(page);
        console.log(check.name);
      } finally {
        await page.close();
      }
    }
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
