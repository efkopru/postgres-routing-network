// Uses Playwright with an installed Chrome, or PLAYWRIGHT_CHROMIUM_EXECUTABLE.
// Run after export_portfolio_data.py and build_portfolio_pages.py.
const {chromium} = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {pathToFileURL} = require('node:url');
const root = path.resolve(__dirname,'..','portfolio-screenshots');
const names = ['01-network-overview','02-directed-routes','03-time-budget','04-traffic-observations','05-validation-evidence'];
const sha = file => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');

(async()=>{
  fs.mkdirSync(path.join(root,'png'),{recursive:true});
  const browser = await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? {executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE}:{channel:'chrome'})});
  const context = await browser.newContext({viewport:{width:1600,height:900},deviceScaleFactor:1.5,locale:'en-US',reducedMotion:'reduce'});
  const page=await context.newPage();
  const errors=[];const results=[];
  page.on('pageerror',error=>errors.push(String(error)));
  await page.route(/^https?:/,route=>route.abort());
  try{
    for(const name of names){
      const file=path.join(root,'pages',name+'.html');
      await page.goto(pathToFileURL(file).href);
      await page.evaluate(()=>document.fonts.ready);
      const layout=await page.evaluate(()=>{
        const footer=document.querySelector('footer').getBoundingClientRect();
        const issues=[];
        for(const el of document.querySelectorAll('.content *')){
          if(el.closest('svg'))continue;
          const r=el.getBoundingClientRect();
          if(r.width && r.height && (r.right>1545||r.left<55||r.bottom>footer.top-12))issues.push({tag:el.tagName,cls:el.className,text:el.textContent.slice(0,65),right:r.right,bottom:r.bottom});
        }
        return {width:document.querySelector('.frame').offsetWidth,height:document.querySelector('.frame').offsetHeight,footerTop:footer.top,issues};
      });
      const png=path.join(root,'png',name+'.png');
      await page.screenshot({path:png,fullPage:false});
      const buf=fs.readFileSync(png);
      results.push({name,width:buf.readUInt32BE(16),height:buf.readUInt32BE(20),sha256:sha(png),html_sha256:sha(file),layout});
    }
  }finally{await browser.close();}
  const sources=['create_routing_network.sql','flow.py','sql/demo_roads.sql','sql/traffic_schema.sql','VALIDATION.md','tools/export_portfolio_data.py','tools/build_portfolio_pages.py','tools/render_portfolio_screenshots.cjs','portfolio-screenshots/palette.json','portfolio-screenshots/palette.css'];
  const manifest={title:'Road network portfolio screenshots',dataset:'Synthetic demo; base travel-time costs',width:2400,height:1350,aspect_ratio:'16:9',data_sha256:sha(path.join(root,'data.json')),css_sha256:sha(path.join(root,'screenshots.css')),source_sha256:Object.fromEntries(sources.map(file=>[file,sha(path.join(root,'..',file))])),files:results};
  fs.writeFileSync(path.join(root,'provenance.json'),JSON.stringify(manifest,null,2)+'\n');
  fs.writeFileSync(path.join(root,'render-audit.json'),JSON.stringify({errors,results},null,2)+'\n');
  console.log(JSON.stringify({errors,results},null,2));
  if(errors.length||results.some(r=>r.layout.issues.length||r.width!==2400||r.height!==1350))process.exitCode=1;
})().catch(error=>{console.error(error);process.exitCode=1});
