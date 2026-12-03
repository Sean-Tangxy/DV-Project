import {spawn} from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const root=path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const relay=spawn('python',[path.join(root,'tests/mock_relay.py')],{windowsHide:true,stdio:'ignore'});
const chrome=spawn('C:/Program Files/Google/Chrome/Application/chrome.exe',[
  '--headless=new','--no-sandbox','--disable-gpu','--no-first-run','--no-default-browser-check','--remote-debugging-port=9237',
  '--remote-allow-origins=http://localhost','--window-size=1600,1000','--user-data-dir='+path.join(root,'runtime/browser-test'),'about:blank'
],{windowsHide:true,stdio:['ignore','ignore','pipe']});
let chromeError='';chrome.stderr.on('data',c=>chromeError+=c.toString());
const pause=ms=>new Promise(r=>setTimeout(r,ms));
let pages;
for(let i=0;i<40;i++){try{pages=await(await fetch('http://127.0.0.1:9237/json')).json();break;}catch{await pause(250);}}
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
const report={};let originalSource;
try{
  await navigate();await pause(800);
  originalSource=await evaluate("TraceAtlasSource.request('/api/config').then(x=>x.source)");
  report.initial=await evaluate(`(()=>{const w=researchWorkspace;return {runs:w.data.runs.length,instances:[...w.data.runs].reduce((n,r)=>n+r.items.length,0),files:w.model.files.size,claims:w.data.claims.length,svg:document.querySelectorAll('#file-map svg').length,bodyWidth:document.body.scrollWidth,window:innerWidth,buttons:!!document.querySelector('#ai-send'),agent:[...document.querySelector('.agent-body').children].map(e=>({tag:e.tagName,id:e.id,class:e.className,height:e.clientHeight,flex:getComputedStyle(e).flex,overflow:getComputedStyle(e).overflow,position:getComputedStyle(e).position}))};})()`);
  await evaluate('researchWorkspace.selectRun(researchWorkspace.data.runs[0].id)');await pause(200);
  report.selection=await evaluate(`({run:researchWorkspace.view.runIds[0],detail:document.querySelector('#detail').innerText.slice(-800),linked:document.querySelector('#atlas-link-status')?.innerText||''})`);
  await evaluate("document.querySelector('#ai-preview').click()");
  report.context=await evaluate("JSON.parse(document.querySelector('#context-preview').textContent)");
  await evaluate("document.querySelector('#context-dialog').close();document.querySelector('#data-settings').click()");await pause(200);
  report.dataSettings=await evaluate("({project:document.querySelector('#source-project').value,command:document.querySelector('#pytest-command').textContent})");
  await evaluate("document.querySelector('#hook-preview').click()");await pause(200);
  report.hooks=await evaluate("JSON.parse(document.querySelector('#hook-code').textContent)");
  await evaluate("document.querySelector('#data-dialog').close();document.querySelector('#ai-settings').click()");await pause(200);
  report.aiSettings=await evaluate("({base:document.querySelector('#ai-base').value,key:document.querySelector('#ai-key').value,model:document.querySelector('#ai-model').value})");
  await evaluate("document.querySelector('#ai-base').value='http://127.0.0.1:8898/v1';document.querySelector('#ai-key').value='sk-local-fixture';document.querySelector('#ai-model').value='gpt-local-fixture';document.querySelector('#ai-protocol').value='chat';document.querySelector('#ai-apply').click()");
  await pause(250);
  await evaluate("document.querySelector('#ai-dialog').close()");
  await evaluate("document.querySelector('#agent-input').value='解释当前测试';document.querySelector('#ai-send').click();document.querySelector('#context-send').click()");
  for(let i=0;i<40;i++){await pause(150);if(await evaluate("document.querySelectorAll('.ai-message[data-role=assistant]').length>0"))break;}
  report.aiMock=await evaluate("({answer:document.querySelector('.ai-message[data-role=assistant]')?.innerText,status:document.querySelector('#ai-status').textContent,citations:document.querySelectorAll('.ai-evidence-ref').length,sendVisible:(()=>{const r=document.querySelector('#ai-send').getBoundingClientRect(),p=document.querySelector('.evolution-panel').getBoundingClientRect();return r.bottom<=p.bottom;})()})");
  if(!report.aiMock.answer?.includes('本机模拟接口')||!report.aiMock.citations||!report.aiMock.sendVisible)throw Error('AI UI failed: '+JSON.stringify(report.aiMock));
  await evaluate("document.querySelector('.ai-evidence-ref').click()");
  await evaluate("TraceAtlasSource.request('/api/ai/config',{base_url:'https://api.opentech.top',model:'gpt-5.6-sol',protocol:'responses',clear_key:true})");
  await cdp('Page.captureScreenshot',{format:'png'}).then(x=>fs.writeFile(path.join(root,'runtime/integration-preview.png'),Buffer.from(x.data,'base64')));
  await navigate('?dataset=sszx');await pause(500);
  report.sszx=await evaluate("({events:researchWorkspace.model.events.length,runs:researchWorkspace.data.runs.length,files:researchWorkspace.model.files.size,ai:!!document.querySelector('#ai-send')})");
  await navigate('?dataset=sts2');await pause(1000);
  report.sts2=await evaluate("({events:researchWorkspace.model.events.length,runs:researchWorkspace.data.runs.length,files:researchWorkspace.model.files.size,ai:!!document.querySelector('#ai-send')})");
  const project=path.join(root,'runtime/browser-smoke-project'),state=path.join(root,'runtime/browser-smoke-state-'+Date.now());
  await fs.mkdir(project,{recursive:true});await fs.writeFile(path.join(project,'sample.py'),'value = 1\n');
  await evaluate(`TraceAtlasSource.request('/api/source',${JSON.stringify({project,state})})`);
  await navigate('?dataset=collector');
  report.empty=await evaluate("({files:researchWorkspace.model.files.size,runs:researchWorkspace.data.runs.length})");
  await evaluate("TraceAtlasSource.request('/api/scan',{})");await pause(3200);
  report.newEvents=await evaluate("({visible:!document.querySelector('#source-update').hidden,label:document.querySelector('#source-update').textContent})");
  await navigate('?dataset=collector');
  report.baseline=await evaluate("({files:researchWorkspace.model.files.size,runs:researchWorkspace.data.runs.length})");
  await fs.writeFile(path.join(project,'sample.py'),'value = 2\n');await evaluate("TraceAtlasSource.request('/api/scan',{})");
  await navigate('?dataset=collector');
  report.edit=await evaluate("({edits:researchWorkspace.model.events.filter(e=>e.type==='fileChange').length,markers:document.querySelectorAll('[data-time-edit]').length})");
  await evaluate("(async()=>{await TraceAtlasSource.saveImport(await TraceAtlasSource.request('/api/snapshot'));})()");
  await navigate('?dataset=collector');
  report.offline=await evaluate("({offline:TraceAtlasSource.offline,files:researchWorkspace.model.files.size})");
  await evaluate("TraceAtlasSource.clearImport()");
  await evaluate(`TraceAtlasSource.request('/api/source',${JSON.stringify({project:originalSource.project,state:originalSource.state})})`);
  originalSource=null;
  if(report.empty.files!==0||!report.newEvents.visible||report.baseline.files!==1||(report.edit.edits!==1||report.edit.markers!==1)||!report.offline.offline)throw Error('Data integration failed '+JSON.stringify(report));
  await navigate('review.html?dataset=collector');
  report.reviewCollector=await evaluate("({runs:researchWorkspace.data.runs.length,files:researchWorkspace.model.files.size,ai:!!document.querySelector('#ai-send'),removed:!document.querySelector('#island-flow-link'),header:getComputedStyle(document.querySelector('.review-top')).backgroundColor})");
  await navigate('review.html?dataset=sts2');
  report.reviewHistorical=await evaluate("({runs:researchWorkspace.data.runs.length,files:researchWorkspace.model.files.size})");
  await navigate('index.html?dataset=sts2');
  await cdp('Page.captureScreenshot',{format:'png'}).then(x=>fs.writeFile(path.join(root,'runtime/github-integration-preview.png'),Buffer.from(x.data,'base64')));
  report.removedVersion=await evaluate("({entry:!!document.querySelector('#island-flow-link'),nav:[...document.querySelectorAll('.review-top a')].map(a=>a.getAttribute('href'))})");
  await cdp('Page.navigate',{url:'http://127.0.0.1:8900/%E4%BD%BF%E7%94%A8%E8%AF%B4%E6%98%8E.html'});await pause(500);
  report.manual=await evaluate("({text:document.querySelector('#manual')?.innerText.length||0,title:document.title})");
  report.errors=errors;
  await fs.writeFile(path.join(root,'runtime/browser-check.json'),JSON.stringify(report,null,2));
  console.log(JSON.stringify({...report,context:{runs:report.context.evidence.runs.length,executions:report.context.evidence.executions.length},hooks:{events:Object.keys(report.hooks.hooks)}},null,2));
  if(errors.length||report.removedVersion.entry||report.reviewCollector.runs!==2||report.reviewHistorical.runs!==888)process.exitCode=1;
}finally{if(originalSource)try{await evaluate(`TraceAtlasSource.request('/api/source',${JSON.stringify({project:originalSource.project,state:originalSource.state})})`);}catch{}try{await cdp('Browser.close');}catch{}socket.close();chrome.kill();relay.kill();}
