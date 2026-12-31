const { chromium } = require('playwright-core')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const {randomBytes} = require('node:crypto')
async function test(browser) {
  const a = await browser.newPage()
  const b = await browser.newPage({viewport:{width:390,height:844}})
  for(const page of [a,b]) page.on('pageerror', console.error)
  const local = 'http://127.0.0.1:5019'
  const lan = process.argv[2]
  async function enter(page,url,name,register=true) {
    await page.goto(url)
    await page.fill('[name=username]',name)
    await page.fill('[name=password]','demo-test')
    await page.click(register?'#register':'.primary')
    await page.waitForURL('**/chat.html')
  }
  await enter(a,local,'alice')
  await enter(b,lan,'小星')
  assert(await a.evaluate(()=>!!crypto.subtle))
  assert(!await b.evaluate(()=>!!crypto.subtle))
  await b.waitForSelector('nav button', {state:'attached'})
  await a.waitForSelector('nav button')
  await a.click('nav button')
  await b.fill('textarea','测试🌌')
  await b.click('.primary')
  await a.getByText('测试🌌').waitFor()
  await b.click('#mobile-settings')
  await b.click('#mobile-logout')
  await b.waitForURL(lan+'/')
  await a.fill('textarea','offline text')
  await a.click('.primary')
  await a.getByText('offline text').waitFor()
  await enter(b,lan,'小星',false)
  await b.getByText('offline text').waitFor()
  const buffer=randomBytes(10*1024*1024)
  await a.setInputFiles('#file',{name:'测试.bin',mimeType:'application/octet-stream',buffer})
  const dl=b.waitForEvent('download')
  await b.click('article button')
  const file=await dl
  assert.equal(file.suggestedFilename(),'测试.bin')
  assert(buffer.equals(fs.readFileSync(await file.path())))
  console.log('PASS: mixed crypto, offline, 10 MiB')
}
chromium.launch({channel:'chrome',args:['--no-proxy-server']}).then(async browser=>{
  try {await test(browser)} finally {await browser.close()}
}).catch(e=>{console.error(e);process.exitCode=1})
