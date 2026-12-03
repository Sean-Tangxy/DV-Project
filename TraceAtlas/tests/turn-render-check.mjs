import {spawn} from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const root=path.dirname(path.dirname(fileURLToPath(import.meta.url)));

const chrome=spawn('C:/Program Files/Google/Chrome/Application/chrome.exe',[
  '--headless=new','--no-sandbox','--disable-gpu','--no-first-run','--no-default-browser-check','--remote-debugging-port=9241',
  '--remote-allow-origins=http://localhost','--window-size=1600,1000','--user-data-dir='+path.join(root,'runtime/turn-render-test'),'about:blank'
],{windowsHide:true,stdio:['ignore','ignore','pipe']});
let chromeError='';chrome.stderr.on('data',c=>chromeError+=c.toString());
const pause=ms=>new Promise(r=>setTimeout(r,ms));
let pages;
for(let i=0;i<40;i++){try{pages=await(await fetch('http://127.0.0.1:9241/json')).json();break;}catch{await pause(250);}}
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


const fixture="## 测试说明\n\n**结论**：检查 `engine.py`。\n\n- 第一项\n  - 子项\n- 第二项\n\n```python\nassert choose(-1) == 1\n```\n\n| 结果 | 范围 |\n| --- | --- |\n| passed | 本地逻辑 |\n\n<script>window.__dialogueInjected=true</script>\n<img src=x onerror=\"window.__dialogueInjected=true\">";
const report={};
try{
 for(const page of ['index.html','review.html']){
  await navigate(page+'?dataset=sts2');await pause(200);
  const id=await evaluate(`(()=>{const w=researchWorkspace;const t=[...w.turns.values()].find(t=>t.runs.length&&[...w.turns.values()].some(n=>n.session===t.session&&n.start>t.start));REVIEW_DIALOGUES[t.key]={...(REVIEW_DIALOGUES[t.key]||{}),prompt:${JSON.stringify(fixture)},reply:${JSON.stringify(fixture)},explicitFinal:true};w.selectTurn(t.key);return t.key;})()`);
  const collapsed=await evaluate("({blocks:document.querySelectorAll('#turn-detail .turn-prose').length,expand:document.querySelectorAll('#turn-detail .turn-read-full').length})");
  if(collapsed.blocks!==0||collapsed.expand!==2)throw Error('Collapsed content must remain lazy');
  await evaluate("document.querySelector('#turn-prompt').open=true;document.querySelector('#turn-reply').open=true");await pause(120);
  const rendered=await evaluate("(()=>{const h=document.querySelector('#turn-reply');return {headings:h.querySelectorAll('.turn-prose h3').length,strong:h.querySelectorAll('strong').length,code:h.querySelectorAll('pre code').length,lists:h.querySelectorAll('ul').length,table:h.querySelectorAll('table').length,scripts:h.querySelectorAll('script').length,images:h.querySelectorAll('img').length,literal:h.textContent.includes('## 测试说明'),viewTurn:researchWorkspace.view.turn,selectedRuns:researchWorkspace.view.runIds.length};})()");
  await evaluate("window.__savedTurnBody=document.querySelector('#turn-reply .turn-prose');researchWorkspace.selectRun(researchWorkspace.view.runIds[0])");await pause(100);
  const preserved=await evaluate("({same:window.__savedTurnBody===document.querySelector('#turn-reply .turn-prose'),open:document.querySelector('#turn-reply').open})");
  await evaluate("document.querySelector('#turn-reply .turn-read-full').click()");
  const modal=await evaluate("({open:document.querySelector('.turn-reading-dialog').open,table:document.querySelectorAll('.turn-reading-dialog table').length})");
  await evaluate("document.querySelector('.turn-reading-dialog .turn-message-tools button').click()");
  const original=await evaluate("document.querySelector('.turn-reading-dialog .turn-raw').textContent");
  if(original!==fixture)throw Error('Original text changed');
  if(page==='index.html'){
   await evaluate("document.querySelector('.turn-reading-dialog .turn-message-tools button').click()");
   await cdp('Page.captureScreenshot',{format:'png'}).then(x=>fs.writeFile(path.join(root,'runtime/turn-render-preview.png'),Buffer.from(x.data,'base64')));
  }
  await evaluate("document.querySelector('.turn-reading-dialog .dialog-heading button').click();document.querySelector('#next-dialogue').click()");await pause(100);
  const next=await evaluate("({id:researchWorkspace.view.turn,shown:document.querySelector('#turn-detail').dataset.shown,scoped:researchWorkspace.view.runIds.every(id=>researchWorkspace.data.runById.get(id).turn===researchWorkspace.view.turn)})");
  if(rendered.headings!==1||rendered.strong!==1||rendered.code!==1||rendered.lists!==2||rendered.table!==1||rendered.scripts||rendered.images||rendered.literal||rendered.viewTurn!==id||!preserved.same||!preserved.open||!modal.open||modal.table!==1||next.id===id||next.shown!==next.id||!next.scoped)throw Error(JSON.stringify({rendered,preserved,modal,next}));
  report[page]={collapsed,rendered,preserved,modal,originalExact:original===fixture,next};
 }
 report.errors=errors;if(errors.length)throw Error(errors.join('\n'));
 await fs.writeFile(path.join(root,'runtime/turn-render-check.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));
}finally{try{await cdp('Browser.close');}catch{}socket.close();chrome.kill();}
