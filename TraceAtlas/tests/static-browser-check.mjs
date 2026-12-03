import {spawn,spawnSync} from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const root=path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const staticServer=spawn('python',['-m','http.server','8902','--bind','127.0.0.1','--directory',root],{windowsHide:true,stdio:'ignore'});
const chrome=spawn('C:/Program Files/Google/Chrome/Application/chrome.exe',[
  '--headless=new','--no-sandbox','--disable-gpu','--no-first-run','--no-default-browser-check','--remote-debugging-port=9239',
  '--remote-allow-origins=http://localhost','--window-size=1600,1000','--user-data-dir='+path.join(root,'runtime/static-browser-test'),'about:blank'
],{windowsHide:true,stdio:['ignore','ignore','pipe']});
let chromeError='';chrome.stderr.on('data',c=>chromeError+=c.toString());
const pause=ms=>new Promise(r=>setTimeout(r,ms));
let pages;
for(let i=0;i<40;i++){try{pages=await(await fetch('http://127.0.0.1:9239/json')).json();break;}catch{await pause(250);}}
if(!pages){chrome.kill();throw Error('Chrome CDP unavailable: '+chromeError);}
const socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);await new Promise(r=>socket.onopen=r);
let seq=0;const pending=new Map(),errors=[];
socket.onmessage=e=>{const v=JSON.parse(e.data);if(v.id){const p=pending.get(v.id);pending.delete(v.id);v.error?p.reject(Error(v.error.message)):p.resolve(v.result);}else if(v.method==='Runtime.exceptionThrown')errors.push(v.params.exceptionDetails.exception?.description||v.params.exceptionDetails.text);};
const cdp=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params}));});
const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;};
await cdp('Runtime.enable');await cdp('Page.enable');
async function navigate(suffix=''){
  await cdp('Page.navigate',{url:'http://127.0.0.1:8902/'+suffix});
  for(let i=0;i<120;i++){await pause(250);if(await evaluate('!!globalThis.researchWorkspace'))return;}
  throw Error('workspace did not initialize: '+await evaluate('document.body.innerText.slice(-2500)')+'\n'+errors.join('\n'));
}

const report={};
try{
 await navigate();await pause(500);
 report.index=await evaluate("({local:TraceAtlasSource.local,runs:researchWorkspace.data.runs.length,removed:!document.querySelector('#island-flow-link')})");
 await evaluate("document.querySelector('#ai-settings').click()");await pause(100);
 report.staticNotice=await evaluate("document.querySelector('#ai-config-status').textContent");
 await evaluate("document.querySelector('#ai-dialog').close()");
 await navigate('review.html?dataset=sszx');
 report.review=await evaluate("({runs:researchWorkspace.data.runs.length,files:researchWorkspace.model.files.size})");
 const sample=spawnSync('python',['-c','import server,json; print(json.dumps(server.App().snapshot()))'],{cwd:root,encoding:'utf8',windowsHide:true});
 const example=JSON.parse(sample.stdout);
 await evaluate(`TraceAtlasSource.saveImport(${JSON.stringify(example)})`);
 await navigate('?dataset=collector');
 report.offline=await evaluate("({offline:TraceAtlasSource.offline,runs:researchWorkspace.data.runs.length,files:researchWorkspace.model.files.size})");
 await evaluate("TraceAtlasSource.clearImport()");
 await cdp('Page.navigate',{url:'http://127.0.0.1:8902/%E4%BD%BF%E7%94%A8%E8%AF%B4%E6%98%8E.html'});await pause(500);
 report.manual=await evaluate("({length:document.querySelector('#manual')?.innerText.length||0})");report.errors=errors;
 if(report.index.local||report.index.runs!==888||!report.index.removed||!report.staticNotice.includes('静态展示')||report.review.runs!==41||report.offline.runs!==2||report.manual.length<5000||errors.length)throw Error(JSON.stringify(report));
 await fs.writeFile(path.join(root,'runtime/static-browser-check.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));
}finally{try{await cdp('Browser.close');}catch{}socket.close();chrome.kill();staticServer.kill();}
