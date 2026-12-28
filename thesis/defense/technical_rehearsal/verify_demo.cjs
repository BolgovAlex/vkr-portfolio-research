const assert = require('node:assert/strict');
const { spawn, execFileSync } = require('node:child_process');
const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');
const { performance } = require('node:perf_hooks');
const { chromium } = require('playwright');

const [repoArgument, runsArgument, outputArgument, portArgument] = process.argv.slice(2);
assert(repoArgument && runsArgument && outputArgument && /^\d+$/.test(portArgument ?? ''),
  'Usage: node verify_demo.cjs repository runs-dir output-dir port');
const repo = path.resolve(repoArgument);
const runs = path.resolve(runsArgument);
const output = path.resolve(outputArgument);
const port = Number(portArgument);
assert(Number.isSafeInteger(port) && port >= 1024 && port < 65536, 'Use a dedicated local TCP port');
const url = `http://127.0.0.1:${port}`;
const ids = ['m08-56a599bfff856a45e4c9-bcb502d7890b', 'm08-aee766352ad4ddc61da7-ad4948755169'];
const archiveDigest = 'd70e298bd007837775498733f2ee1c363dafc6682a1ba2c53296f7804067e3f3';

function waitForServer(server) {
  return new Promise((resolve, reject) => {
    let output = '';
    const timeout = setTimeout(() => reject(new Error('M08 did not become ready')), 15000);
    function finish(error) {
      clearTimeout(timeout);
      if (error) reject(error); else resolve();
    }
    server.once('error', finish);
    server.once('exit', code => finish(new Error(`M08 exited with code ${code}`)));
    server.stdout.on('data', chunk => {
      output += chunk.toString();
      if (output.includes('М08:')) finish();
    });
  });
}

async function main() {
  for (const id of ids) await fs.access(path.join(runs, `${id}.json`));
  await fs.mkdir(output);
  const started = performance.now();
  const python = process.env.VKR_M08_REHEARSAL_PYTHON || 'python3';
  const server = spawn(python, ['-uB', 'research/completion/m08/app/server.py', '--port', String(port), '--runs-dir', runs],
    { cwd: repo, stdio: ['ignore', 'pipe', 'inherit'] });
  let browser;
  try {
    await waitForServer(server);
    const serverReady = performance.now();
    browser = await chromium.launch();
    const browserReady = performance.now();
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 }, acceptDownloads: true });
    const errors = [];
    const external = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => {
      const origin = new URL(route.request().url()).origin;
      if (origin === url) return route.continue();
      external.push(origin);
      return route.abort();
    });
    const steps = [];
    const elapsed = since => Math.round(performance.now() - since);
    async function step(name, action) {
      const start = performance.now();
      await action();
      steps.push({ name, ms: elapsed(start) });
    }
    const saved = page.getByRole('link', { name: 'Сохраненные', exact: true });
    const resultLink = id => page.locator(`[href="/result/${id}"]`);
    async function open(id, strings) {
      await saved.click();
      await resultLink(id).click();
      await page.getByRole('heading', { name: 'Результат сравнения' }).waitFor();
      await page.getByRole('article', { name: 'Марковиц' }).scrollIntoViewIfNeeded();
      const text = await page.locator('body').innerText();
      for (const value of strings) assert(text.includes(value), value);
    }
    await step('Открытие приложения', async () => { await page.goto(url); await saved.waitFor(); });
    await step('Запись 252 и строка AAPL', async () => {
      await open(ids[0], ['−16,66%', '−12,09%']);
      const row = page.getByRole('region', { name: 'Парная таблица позиций' }).getByRole('row').filter({ hasText: 'AAPL' });
      await row.scrollIntoViewIfNeeded();
      assert.match(await row.innerText(), /\b30\b/);
    });
    await step('Запись 756 и годовой предел', () => open(ids[1], [
      '−99,44%', '−89,92%', 'предел 25,00% на 252 сессиях', 'Риск рассчитан для достигнутых фиксированных позиций',
    ]));
    await step('Скачать и проверить экспорт', async () => {
      const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('link', { name: 'Скачать ZIP' }).click()]);
      const archive = path.join(output, 'result-756.zip');
      await download.saveAs(archive);
      assert.equal(createHash('sha256').update(await fs.readFile(archive)).digest('hex'), archiveDigest);
      await fs.mkdir(path.join(output, 'export'));
      execFileSync('unzip', ['-q', archive, '-d', path.join(output, 'export')]);
      assert.deepEqual((await fs.readdir(path.join(output, 'export'))).sort(),
        ['config.json', 'manifest.json', 'positions.csv', 'report.md']);
    });
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    const report = { status: 'technical_accept', server_ms: Math.round(serverReady - started),
      browser_ms: Math.round(browserReady - serverReady), total_ms: elapsed(started), steps,
      archive_sha256: archiveDigest, browser_external_requests: external,
      author_speech_timed: false };
    await fs.writeFile(path.join(output, 'repeat.json'), `${JSON.stringify(report, null, 2)}\n`);
    console.log(JSON.stringify(report));
  } finally {
    try { if (browser) await browser.close(); } finally { server.kill('SIGINT'); }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
