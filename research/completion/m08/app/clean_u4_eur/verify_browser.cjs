const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const {chromium}=require('playwright');
const [mode, baseArg, root] = process.argv.slice(2);
if (!['create', 'reopen'].includes(mode) || !baseArg || !root || process.argv.length !== 5) {
 console.error('Usage: node verify_browser.cjs <create|reopen> <base-url> <result-directory>'); process.exit(2);
}
const base=baseArg.replace(/\/$/, '');
(async()=>{
 await fs.mkdir(root, {recursive:true});
 const browser=await chromium.launch();
 try {
  const page=await browser.newPage({acceptDownloads:true}); const errors=[]; page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base);
  let id;
  if(mode==='create') {
   for(const [key,value] of Object.entries({date:'2019-12-31',capital:'100000.01',tickers:'AAPL, AMD, MSFT'})) await page.locator('#'+key).fill(value);
   for(const [key,value] of Object.entries({profile:'moderate',horizon:'756',currency:'EUR'})) await page.locator('#'+key).selectOption(value);
   await page.locator('#max-loss').fill('');
   const response=page.waitForResponse(r=>r.url()===base+'/jobs'); await page.getByRole('button',{name:'Рассчитать',exact:true}).click(); assert.equal((await response).status(),202);
   await page.getByRole('heading',{name:'Результат сравнения'}).waitFor({timeout:120000}); id=new URL(page.url()).pathname.split('/').at(-1);
   await page.getByRole('button',{name:'Сохранить расчет'}).click();
  }
  await page.getByRole('link',{name:'Сохраненные',exact:true}).click();
  if (mode === 'reopen') {
   const links = page.locator('a[href^="/result/"]'); assert.equal(await links.count(),1);
   id = (await links.getAttribute('href')).split('/').at(-1);
  }
  await page.locator(`[href="/result/${id}"]`).click();
  await page.getByRole('heading',{name:'Результат сравнения'}).waitFor();
  for(const [type,label] of [['json','Скачать JSON'],['zip','Скачать ZIP']]) {
   const [d]=await Promise.all([page.waitForEvent('download'),page.getByRole('link',{name:label}).click()]); await d.saveAs(`${root}/${mode}.${type}`);
   const [d2]=await Promise.all([page.waitForEvent('download'),page.getByRole('link',{name:label}).click()]); assert.deepEqual(await fs.readFile(await d.path()),await fs.readFile(await d2.path()));
  }
  const rec=JSON.parse(await fs.readFile(`${root}/${mode}.json`));
  assert.equal(rec.record_id,id); assert.equal(rec.core.risk.horizon_sessions,756);
  assert.equal(rec.core.signal_date,'2019-12-31'); assert.equal(rec.core.profile,'moderate');
  assert.deepEqual(rec.core.selected_tickers,['AAPL','AMD','MSFT']);
  assert.deepEqual(rec.core.capital_input,{amount:'100000.01',currency:'EUR',usd_per_eur:'1.1234',rate_date:'2019-12-31'});
  const rows=await page.getByRole('region',{name:'Парная таблица позиций'}).locator('tbody tr').evaluateAll(rows=>rows.map(row=>({id:row.querySelector('th')?.getAttribute('title'),ticker:row.querySelector('th')?.textContent,cells:[...row.querySelectorAll('td')].map(x=>x.textContent)})));
  let keys=new Set(); for(const m of ['markowitz','kelly']) for(const x of [...rec.core.books[m].positions,...rec.submitted_orders[m]]) keys.add(x.security_id);
  assert.equal(rows.length,keys.size);
  for(const row of rows){assert(keys.delete(row.id));for(const [i,m] of ['markowitz','kelly'].entries()){const p=rec.core.books[m].positions.find(x=>x.security_id===row.id);const o=rec.submitted_orders[m].find(x=>x.security_id===row.id);assert.equal(row.ticker,(p||o).ticker);assert.equal(Number(row.cells[i*3+1]),o?.shares||0);assert.equal(Number(row.cells[i*3+2]),p?.achieved_shares||0);assert(Math.abs(Number(row.cells[i*3].replace(',','.').replace('%',''))-(p?.raw_target_weight||0)*100)<.0051);}}
  assert.deepEqual(errors,[]); console.log(JSON.stringify({mode,id,rows:rows.length,errors}));
 } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
