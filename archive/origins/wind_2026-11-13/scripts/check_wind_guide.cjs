const fs=require('fs'),path=require('path');
const {pathToFileURL}=require('url');
const {chromium}=require('playwright');
(async()=>{
 const file=path.resolve('WIND_session_guide_2026-11-13.html');
 const dir=path.resolve('.research_work/preview_wind');
 const browser=await chromium.launch({channel:'msedge',headless:true});
 const page=await browser.newPage({viewport:{width:1320,height:1100}});
 const errors=[];page.on('pageerror',e=>errors.push(String(e)));
 await page.goto(pathToFileURL(file).href);
 const sections=await page.locator('section').count();
 const desktopOverflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth);
 const links=await page.locator('a').evaluateAll(xs=>xs.map(x=>x.getAttribute('href')));
 for(const id of ['p1','p4','p9']){
  await page.locator('#'+id).scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(dir,id+'_desktop.png')});
 }
 await page.setViewportSize({width:390,height:844});
 await page.goto(pathToFileURL(file).href);
 await page.screenshot({path:path.join(dir,'mobile.png')});
 const mobileOverflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth);
 const result={sections,externalSourceLinks:links.length,desktopOverflow,mobileOverflow,errors};
 fs.writeFileSync(path.join(dir,'html_checks.json'),JSON.stringify(result,null,2));
 console.log(JSON.stringify(result));await browser.close();
 if(sections!==9||links.length<8||desktopOverflow||mobileOverflow||errors.length)process.exit(1);
})().catch(e=>{console.error(e);process.exit(1)});
