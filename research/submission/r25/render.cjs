const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright');
const MarkdownIt = require('markdown-it');
const katex = require('katex');

const paper = path.resolve(process.argv[2]);
const out = path.resolve(process.argv[3]);
const revision = process.env.VKR_SOURCE_REVISION;
if (revision && !/^[0-9a-f]{40}$/.test(revision)) throw new Error('Ожидается полный SHA ревизии для ссылок');
const edition = process.env.VKR_EDITION;
if (edition && !/^R\d+$/.test(edition)) throw new Error('Ожидается номер редакции вида R27');
const releaseDate = process.env.VKR_RELEASE_DATE || '2 декабря 2026 года';
const targetMap = process.env.VKR_LINK_TARGETS
  ? JSON.parse(fs.readFileSync(process.env.VKR_LINK_TARGETS, 'utf8'))
  : { repository: {}, archive: [] };
const archiveTargets = new Set(targetMap.archive);
const source = fs.readFileSync(paper, 'utf8');
const boundary = source.indexOf('## Аннотация');
if (boundary < 0) throw new Error('Не найдена аннотация');
const tex = (expression, displayMode) => katex.renderToString(expression.trim(), {
  displayMode, throwOnError: true, strict: 'warn', output: 'htmlAndMathml',
});
const math = [];
function saveMath(expression, display) {
  const key = 'VKRMATHPLACEHOLDER' + math.length + 'END';
  math.push([key, tex(expression, display)]);
  return key;
}
const markdown = source.slice(boundary)
  .replace(/\$\$([\s\S]+?)\$\$/g, (_, expression) => saveMath(expression, true))
  .replace(/\$([^$\n]+?)\$/g, (_, expression) => saveMath(expression, false));
const md = new MarkdownIt({ html: false, linkify: false, typographer: false });
const headings = [];
const defaultLink = (tokens, index, options, env, renderer) => renderer.renderToken(tokens, index, options);
const defaultImage = md.renderer.rules.image;
md.renderer.rules.image = (tokens, index, options, env, renderer) => {
  const token = tokens[index];
  const figure = token.attrGet('src');
  if (!figure || !figure.endsWith('.png') || /^(https?:|file:|data:|\/)/.test(figure)) {
    throw new Error('В рукописи ожидается относительный путь к рисунку PNG');
  }
  const png = fs.readFileSync(path.resolve(path.dirname(paper), figure));
  if (png.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a') throw new Error('Некорректный PNG: ' + figure);
  token.attrSet('src', 'data:image/png;base64,' + png.toString('base64'));
  const image = defaultImage(tokens, index, options, env, renderer);
  return image + '<span class="figure-caption">' + md.utils.escapeHtml(token.attrGet('alt')) + '</span>';
};
md.renderer.rules.link_open = (tokens, index, options, env, renderer) => {
  const token = tokens[index];
  const href = token.attrGet('href');
  if (href && !/^(https?:|mailto:|#)/.test(href)) {
    const [linkPath] = href.split('#', 1);
    if (archiveTargets.has(linkPath)) {
      token.attrs = token.attrs.filter(([name]) => name !== 'href');
      token.attrSet('class', 'archive-ref visible-archive-path');
      token.attrSet('data-file', linkPath);
      return defaultLink(tokens, index, options, env, renderer);
    }
    const repositoryPath = (Object.hasOwn(targetMap.repository, linkPath)
      ? targetMap.repository[linkPath] + href.slice(linkPath.length)
      : href.match(/^checks\/post_r\d+\/(research\/.*)$/)?.[1])
      ?? path.posix.normalize(path.posix.join('research/submission', href));
    if (revision && repositoryPath.startsWith('research/')) {
      token.attrSet('href', 'https://github.com/BolgovAlex/vkr-portfolio-research/blob/' + revision + '/' + repositoryPath);
    } else {
      token.attrs = token.attrs.filter(([name]) => name !== 'href');
      token.attrSet('class', 'archive-ref');
      token.attrSet('data-file', href);
    }
  }
  return defaultLink(tokens, index, options, env, renderer);
};
md.renderer.rules.heading_open = (tokens, index, options, env, renderer) => {
  const token = tokens[index];
  if (token.tag === 'h2') {
    const heading = {id: 'part-' + (headings.length + 1), title: tokens[index + 1].content};
    token.attrSet('id', heading.id);
    if (heading.title === 'Описание применения генеративной модели') token.attrSet('class', 'ai-disclosure');
    headings.push(heading);
  }
  return renderer.renderToken(tokens, index, options);
};
let body = md.render(markdown);
for (const [key, value] of math) body = body.replace(key, value);
if (body.includes('VKRMATHPLACEHOLDER')) throw new Error('Остались необработанные формулы');
const contents = '<nav aria-label="Содержание"><h2>Содержание</h2><ul>' + headings.map(heading =>
  '<li><a href="#' + heading.id + '">' + md.utils.escapeHtml(heading.title) + '</a></li>').join('') + '</ul></nav>';
const stylesheet = pathToFileURL(require.resolve('katex/dist/katex.min.css')).href;
const html = [
  '<!doctype html><html lang="ru"><head><meta charset="utf-8">',
  '<title>Формирование и оптимизация инвестиционного портфеля</title>',
  '<link rel="stylesheet" href="' + stylesheet + '">',
  '<style>',
  '@page { size: A4; margin: 18mm 19mm 19mm; }',
  'html { color: #1b2530; background: white; }',
  'body { margin: 0; font-family: "Times New Roman", Times, serif; font-size: 11.5pt; line-height: 1.43; }',
  '.cover { min-height: 227mm; display: flex; flex-direction: column; text-align: center; justify-content: space-between; page-break-after: always; padding: 6mm 3mm 4mm; }',
  '.cover-top { font-family: Arial, sans-serif; font-size: 11pt; line-height: 1.5; }',
  '.cover h1 { margin: 0 0 8mm; font-size: 27pt; font-weight: 700; line-height: 1.15; }',
  '.cover-subtitle { font-size: 16pt; color: #324558; }',
  '.cover-author { font-size: 13pt; }',
  '.cover-date { border-top: 0.5pt solid #b9c4cd; padding-top: 6mm; font-family: Arial, sans-serif; font-size: 10pt; color: #425466; }',
  'h2, h3 { font-family: Arial, sans-serif; color: #182a3b; page-break-after: avoid; break-after: avoid-page; line-height: 1.2; }',
  'h2 { font-size: 16pt; margin: 9mm 0 3.5mm; border-bottom: 0.6pt solid #d0d9e1; padding-bottom: 2mm; }',
  'h3 { font-size: 12pt; margin: 6mm 0 2mm; }',
  'p { margin: 0 0 3.2mm; orphans: 3; widows: 3; }',
  'ul, ol { margin: 1.5mm 0 4mm; padding-left: 6mm; }',
  'li { margin-bottom: 1mm; break-inside: avoid; }',
  'table { border-collapse: collapse; width: 100%; margin: 1.5mm 0 4.5mm; font: 9pt/1.25 Arial, sans-serif; }',
  'thead { display: table-header-group; }',
  'tr { break-inside: avoid; }',
  'th { background: #e9eff4; color: #1d3042; font-weight: 700; text-align: left; }',
  'td, th { border-bottom: 0.5pt solid #c8d2db; padding: 1.5mm 1.4mm; vertical-align: top; overflow-wrap: break-word; }',
  'a { color: #164c75; text-decoration: underline; text-decoration-thickness: 0.45pt; }',
  '.archive-ref { color: #344c5e; }',
  '.visible-archive-path::after { content: " (" attr(data-file) ")"; font-size: .84em; overflow-wrap: anywhere; }',
  'nav { break-after: page; } nav ul { list-style: none; padding-left: 0; } nav li { margin: 0 0 3mm; }',
  '.ai-disclosure { break-before: page; }',
  'p:has(> img) { break-inside: avoid; margin: 4mm 0; text-align: center; }',
  'p > img { display: block; max-width: 100%; max-height: 132mm; margin: 0 auto; }',
  '.figure-caption { display: block; margin-top: 2mm; font-size: 10pt; }',
  '.katex { font-size: 1em; } .katex-display { margin: 4mm 0; break-inside: avoid; }',
  '</style></head><body>',
  '<header class="cover"><div class="cover-top">Национальный исследовательский университет<br>«Высшая школа экономики»<br>Факультет компьютерных наук, Прикладная математика и информатика</div>',
  '<div><h1>Формирование и оптимизация<br>инвестиционного портфеля</h1><p class="cover-subtitle">Application of Kelly criterion to Portfolio Management</p></div>',
  '<p class="cover-author">Александр Сергеевич Болгов</p>',
  '<p class="cover-date">Исследовательская ВКР, версия для проверяющего' + (edition ? ' ' + edition : '') +
    '<br>' + md.utils.escapeHtml(releaseDate) + '</p></header>',
  contents,
  body,
  '</body></html>',
].join('\n');
const htmlPath = path.join(path.dirname(out), 'preview.html');
fs.writeFileSync(htmlPath, html);

(async () => {
  const browser = await chromium.launch({
    ...(process.env.VKR_CHROME ? { executablePath: process.env.VKR_CHROME } : {}),
    headless: true,
    args: ['--allow-file-access-from-files'],
  });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(pathToFileURL(htmlPath).href, {waitUntil: 'load'});
    await page.evaluate(() => document.fonts.ready);
    if (await page.locator('img').evaluateAll(images => images.some(image => !image.naturalWidth))) {
      throw new Error('Рисунок не отрисован');
    }
    const found = await page.locator('.katex').count();
    if (found !== math.length || errors.length) throw new Error(JSON.stringify({ found, wanted: math.length, errors }));
    await page.pdf({
      path: out, format: 'A4', preferCSSPageSize: true, printBackground: true,
      displayHeaderFooter: true, headerTemplate: '<span></span>',
      footerTemplate: '<div style="font:9px Arial; margin:0 19mm; width:100%; text-align:right; color:#46586a"><span class="pageNumber"></span> / <span class="totalPages"></span></div>',
    });
    console.log(JSON.stringify({math: found, sections: await page.locator('h2').count(), tables: await page.locator('table').count()}));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
