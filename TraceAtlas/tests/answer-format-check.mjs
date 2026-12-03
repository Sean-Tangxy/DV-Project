import {spawn} from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const root=path.dirname(path.dirname(fileURLToPath(import.meta.url)));

const chrome=spawn('C:/Program Files/Google/Chrome/Application/chrome.exe',[
  '--headless=new','--no-sandbox','--disable-gpu','--no-first-run','--no-default-browser-check','--remote-debugging-port=9238',
  '--remote-allow-origins=http://localhost','--window-size=1600,1000','--user-data-dir='+path.join(root,'runtime/answer-render-test'),'about:blank'
],{windowsHide:true,stdio:['ignore','ignore','pipe']});
let chromeError='';chrome.stderr.on('data',c=>chromeError+=c.toString());
const pause=ms=>new Promise(r=>setTimeout(r,ms));
let pages;
for(let i=0;i<40;i++){try{pages=await(await fetch('http://127.0.0.1:9238/json')).json();break;}catch{await pause(250);}}
if(!pages){chrome.kill();throw Error('Chrome CDP unavailable: '+chromeError);}
const socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);await new Promise(r=>socket.onopen=r);
let seq=0;const pending=new Map(),errors=[];
socket.onmessage=e=>{const v=JSON.parse(e.data);if(v.id){const p=pending.get(v.id);pending.delete(v.id);v.error?p.reject(Error(v.error.message)):p.resolve(v.result);}else if(v.method==='Runtime.exceptionThrown')errors.push(v.params.exceptionDetails.exception?.description||v.params.exceptionDetails.text);};
const cdp=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params}));});
const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;};
await cdp('Runtime.enable');await cdp('Page.enable');
async function navigate(suffix='?dataset=collector'){
  await cdp('Page.navigate',{url:'http://127.0.0.1:8900/'+suffix});
  for(let i=0;i<120;i++){await pause(250);if(await evaluate('!!globalThis.researchWorkspace'))return;}
  throw Error('workspace did not initialize: '+await evaluate('document.body.innerText.slice(-2500)')+'\n'+errors.join('\n'));
}

const fixture=`**观察**

\`test_cases.py\` 是一个 pytest 测试文件，主要用于验证 \`engine.py\`。

- 参数化测试 \`test_choose\`：
  - \`negative\` 用例执行第 5、6 行并通过，验证深度为 D1。[execution:exec_49342f8b63084153b8f4e8bed962c672]
  - \`positive\` 用例断言失败，验证深度为 D1。[execution:exec_0e858928e3f54407883207289afa2c01]
- \`test_injected\`：观察到 mock 被调用且参数经过验证，测试通过，验证深度为 D2。[execution:exec_6400182f8cd1420ca182886b590f4c55]

**证据与边界**

完整运行记录 10 个执行：3 个通过、1 个失败、2 个错误、1 个跳过、1 个预期失败和 2 个意外通过。进程退出码为 1。[run:run_a5b93f74d04f4997a28ad14c0989d1c7]

动态覆盖仅说明对应代码行被执行，不等于业务需求已经满足。[file:test_cases.py]

**建议**

查看源码和失败事件的 traceback，确认期望值与正分支实现。[event:evt_107f3aaca76d42cd935a1cc5e3de2ec0]

| 结果 | 含义 |
| --- | --- |
| passed | 本次断言通过 |
| unknown | 证据不足 |
`;
const report={};
try{
  await navigate();
  await evaluate(`sessionStorage.setItem('traceatlas-ai-thread',${JSON.stringify(JSON.stringify([{role:'assistant',content:fixture,receipt:'模拟排版样例 · 无 API 调用'}]))})`);
  await navigate();await pause(300);
  report.inline=await evaluate(`(()=>{const h=document.querySelector('#ai-thread .ai-prose');return {strong:h.querySelectorAll('strong').length,code:h.querySelectorAll('code').length,lists:h.querySelectorAll('ul').length,table:h.querySelectorAll('table').length,references:[...h.querySelectorAll('.ai-evidence-ref')].map(b=>({text:b.textContent,title:b.title})),leakedIds:h.textContent.includes('[execution:'),literalMarkdown:h.textContent.includes('**观察**')};})()`);
  await evaluate("document.querySelector('#ai-expand').click()");
  report.expanded=await evaluate("({open:document.querySelector('#analysis-dialog').open,paragraphs:document.querySelectorAll('#analysis-transcript .ai-prose p').length})");
  const escapeFixture="\\*\\*观察\\*\\*\n\n\\`test_cases.py\\` 测试内容。\n\n\\- 第一项\n";
  report.security=await evaluate(`(()=>{window.__injected=false;const h=AtlasAIAnswer.render('**安全样例**<img src=x onerror="window.__injected=true"><script>window.__injected=true</script><a href="javascript:alert(1)">恶意链接</a>');document.body.append(h);const result={scripts:h.querySelectorAll('script').length,images:h.querySelectorAll('img').length,unsafeLinks:h.querySelectorAll('[href^="javascript:"]').length,injected:window.__injected};h.remove();return result;})()`);
  report.escaped=await evaluate(`(()=>{const h=AtlasAIAnswer.render(${JSON.stringify(escapeFixture)});return {strong:h.querySelector('strong')?.textContent,text:h.textContent};})()`);
  await cdp('Page.captureScreenshot',{format:'png'}).then(x=>fs.writeFile(path.join(root,'runtime/answer-format-preview.png'),Buffer.from(x.data,'base64')));
  await evaluate("document.querySelector('#analysis-transcript .ai-evidence-ref').click()");
  report.jump=await evaluate("({open:document.querySelector('#analysis-dialog').open,item:researchWorkspace.view.item,runs:researchWorkspace.view.runIds})");
  report.errors=errors;
  if(report.inline.literalMarkdown||report.inline.leakedIds||report.inline.references.length!==6||!report.inline.table||!report.inline.code||report.jump.open||!report.jump.item||report.security.scripts||report.security.images||report.security.unsafeLinks||report.security.injected||errors.length)throw Error(JSON.stringify(report));
  await fs.writeFile(path.join(root,'runtime/answer-format-check.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));
}finally{try{await cdp('Browser.close');}catch{}socket.close();chrome.kill();}
