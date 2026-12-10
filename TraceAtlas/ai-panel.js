/* Analysis companion for the current UI. API keys remain in server memory. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id),make=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
  const token=document.querySelector('meta[name="traceatlas-workspace-token"]')?.content??'';
  const online=/^[A-Za-z0-9_-]{32,}$/.test(token)&&/^https?:$/.test(location.protocol);
  const conversations=new Map();let busy=false;
  async function request(path,body){
    if(!online)throw Error('请通过 Start TraceAtlas.cmd 启动本地服务后使用 AI。');
    const r=await fetch(path,{method:body===undefined?'GET':'POST',headers:{'X-TraceAtlas-Token':token,...(body===undefined?{}:{'Content-Type':'application/json'})},body:body===undefined?undefined:JSON.stringify(body),cache:'no-store'});
    let data;try{data=await r.json();}catch{throw Error('服务未返回有效数据，请重启本地服务。');}
    if(!r.ok)throw Error(data.error??'请求失败');return data;
  }
  const config=make('dialog',null,'integration-dialog');config.id='ai-dialog';
  config.innerHTML='<div class="dialog-heading"><h2>AI 接口设置</h2><button type="button" class="btn" data-close>关闭</button></div><div class="dialog-content"><label for="ai-base">Base URL</label><input id="ai-base" value="https://api.opentech.top" spellcheck="false" autocomplete="off"><label for="ai-key">API Key</label><input id="ai-key" type="password" placeholder="sk-…" autocomplete="off"><div class="ai-field-row"><div><label for="ai-model">模型 API ID</label><input id="ai-model" list="ai-models" value="gpt-5.6-sol" autocomplete="off"><datalist id="ai-models"></datalist></div><div><label for="ai-protocol">协议</label><select id="ai-protocol" class="ctrl-select"><option value="responses">Responses</option><option value="chat">Chat Completions</option></select></div></div><div class="ai-controls"><button type="button" class="btn btn-primary" id="ai-apply">应用设置</button><button type="button" class="btn" id="ai-test">测试连接</button><button type="button" class="btn" id="ai-model-list">模型列表</button><button type="button" class="btn" id="ai-forget">清除密钥</button></div><output id="ai-config-status" role="status"></output><p class="ai-note">密钥只保留在本地服务内存，重启后需重新填写。测试连接会向所填站点发送简短请求。</p></div>';
  const preview=make('dialog',null,'integration-dialog');preview.innerHTML='<div class="dialog-heading"><h2>当前选区证据</h2><button type="button" class="btn" data-close>关闭</button></div><div class="dialog-content"><pre id="ai-context-preview"></pre></div>';
  preview.id='ai-context-dialog';document.body.append(config,preview);
  for(const dialog of [config,preview])dialog.querySelector('[data-close]').onclick=()=>dialog.close();
  const topButton=make('button','AI 设置','btn');topButton.type='button';topButton.id='ai-settings';$('review-reset').before(topButton);
  const panel=document.querySelector('.evolution-panel'),head=panel.querySelector('.head');
  head.querySelector('span').textContent='分析 Agent';
  const agent=panel.querySelector('.agent-body');agent.querySelector('small')?.remove();
  const threadHost=make('div',null,'ai-thread');threadHost.id='ai-thread';
  agent.insertBefore(threadHost,$('agent-input'));
  const controls=make('div',null,'ai-controls');
  for(const [id,label,cls] of [['ai-preview','查看证据','btn btn-sm'],['ai-clear','清空','btn btn-sm'],['ai-send','分析选区','btn btn-sm btn-primary']]){const b=make('button',label,cls);b.type='button';b.id=id;controls.append(b);}
  const status=make('div',online?'先在顶部 AI 设置中配置接口。':'离线模式；启动本地服务后可用 AI。','ai-note');status.id='ai-status';status.setAttribute('role','status');
  const input=$('agent-input');input.placeholder='询问当前选区…';input.setAttribute('aria-label','输入要分析的问题');
  const composerHint=make('span','Enter 发送 · Shift + Enter 换行','ai-composer-hint');
  agent.append(composerHint,controls,status);
  const expandButton=make('button','放大','btn btn-sm');expandButton.type='button';expandButton.id='ai-expand';expandButton.setAttribute('aria-label','放大 AI 对话');head.append(expandButton);
  const expanded=make('dialog',null,'ai-expanded-dialog');expanded.id='ai-expanded-dialog';
  const expandedHead=make('div',null,'ai-expanded-head');expandedHead.append(make('h2','分析 Agent'));
  const restoreButton=make('button','返回面板','btn');restoreButton.type='button';expandedHead.append(restoreButton);
  const expandedBody=make('div',null,'ai-expanded-body');expanded.append(expandedHead,expandedBody);document.body.append(expanded);
  const anchor=document.createComment('agent-panel-position');agent.before(anchor);
  function restorePanel(){if(anchor.parentNode)anchor.after(agent);expandButton.focus();}
  expandButton.onclick=()=>{expandedBody.append(agent);expanded.showModal();$('agent-input').focus();};
  restoreButton.onclick=()=>expanded.close();
  expanded.addEventListener('close',restorePanel);
  expanded.addEventListener('click',event=>{if(event.target===expanded)expanded.close();});
  function ws(){const w=globalThis.researchWorkspace;if(!w)throw Error('数据正在载入');return w;}
  function sourceKey(){try{const w=ws();return w.key??w.model.data.project;}catch{return 'loading';}}
  function thread(key=sourceKey()){if(!conversations.has(key))conversations.set(key,[]);return conversations.get(key);}
  function jump(kind,id){const w=ws();if(kind==='run'&&w.data.runById.has(id))w.selectRun(id);else if(kind==='file'&&w.model.files.has(id.toLowerCase()))w.selectFile(id.toLowerCase());else if(kind==='event'){const e=w.model.byId.get(id);if(e?.turn)w.selectTurn(e.turn);}else if(kind==='execution'){const r=w.data.runs.find(r=>r.items.some(i=>i.executionId===id||i.identity===id));if(r)w.selectRun(r.id);}}
  function message(m){
    const box=make('div',null,'ai-message');box.dataset.role=m.role;
    const author=make('strong',m.role==='user'?'你':'分析 Agent','ai-message-author');
    const avatar=make('span',m.role==='user'?'我':'A','ai-message-avatar');avatar.setAttribute('aria-hidden','true');
    const heading=make('div',null,'ai-message-heading');heading.append(avatar,author);box.append(heading);
    if(m.scope){
      const paths=m.scope.files??(m.scope.file?[m.scope.file]:[]);
      if(paths.length){const scope=make('small',paths.length===1?paths[0]:paths.length+' 个关联文件','ai-message-scope');scope.title=paths.join('\n');box.append(scope);}
    }
    box.append(m.role==='assistant'?AtlasAIAnswer.render(m.content,{jump}):make('p',m.content));
    if(m.receipt)box.append(make('small',m.receipt,'ai-message-receipt'));return box;
  }
  function draw(){threadHost.replaceChildren();const items=thread();if(!items.length)threadHost.append(make('div','选择轮次、运行或文件后，结合证据提问。','ai-note'));for(const m of items)threadHost.append(message(m));threadHost.scrollTop=threadHost.scrollHeight;}
  function buildContext(){
    const w=ws(),{model:M,view:v,state:s}=w,agg=w.aggregate();
    const rows=agg.filtered,runIds=new Set(rows.map(x=>x.run.id));
    const selected=(s.files?.length?s.files:s.file?[s.file]:[]).slice(0,5);
    const runs=selected.length?agg.selected.filter(r=>runIds.has(r.id)):agg.selected;
    let sampleRows=rows.slice(0,100);
    if(selected.length>1){
      const groups=selected.map(key=>rows.filter(row=>ReviewData.matchesFile(row.item,key))),seen=new Set();sampleRows=[];
      const longest=Math.max(0,...groups.map(group=>group.length));
      for(let i=0;i<longest&&sampleRows.length<100;i++)for(const group of groups){
        const row=group[i];if(row&&!seen.has(row)&&sampleRows.length<100){seen.add(row);sampleRows.push(row);}
      }
    }
    const turns=new Set(v.turn?[v.turn]:runs.map(r=>r.turn));
    const events=M.events.filter(e=>turns.has(e.turn??e.id.split(':')[0])&&(v.session==='all'||e.session===v.session));
    const paths=new Set(selected.length?selected.map(key=>M.files.get(key)?.path??key):rows.slice(0,40).flatMap(({item:i})=>[i.file,...Object.keys(i.targets)]).filter(Boolean));
    for(const {item:i} of sampleRows){if(i.file)paths.add(i.file);if(paths.size>=12)break;}
    const clipText=(txt,limit=60000)=>!txt?null:(txt.length<=limit?txt:(txt.slice(0,8000)+'\n/* ... omitted ... */\n'+txt.slice(-(limit-8000))));
    const editFilter=f=>{const low=f.path.toLowerCase();return !selected.length||selected.includes(low)||paths.has(f.path);};
    return {schema:'traceatlas-analysis-context/2',project:M.data.project,source:w.key,scope:{session:v.session,turn:v.turn,runs:v.runIds,file:s.file,files:selected.map(key=>M.files.get(key)?.path??key),time_range:v.range.map(t=>new Date(t).toISOString()),cutoff:new Date(v.clock).toISOString()},
      totals:{runs:runs.length,items:rows.length,summary_only:runs.reduce((n,r)=>n+r.missing,0)},
      runs:runs.slice(0,20).map(r=>({id:r.id,unit:r.unit,runner:r.runner,status:r.status,outcomes:r.reported,summary_only:r.missing,version_basis:r.version_basis,command:VerificationModel.text(M.byId.get(r.event)?.input).slice(0,2400),output:VerificationModel.text(M.byId.get(r.event)?.output).slice(0,4000)})),
      items:sampleRows.map(({run:r,item:i})=>({identity:i.identity,run_id:r.id,file:i.file,result:i.result,depth:i.level,target_basis:i.target_basis,targets:i.targets,version:i.version,version_basis:i.version_basis})),
      files:[...paths].slice(0,12).map(path=>({path,source_snapshot:clipText(M.data.testSources?.[path]?.text,60000)})),
      messages:events.filter(e=>['userMessage','agentMessage'].includes(e.type)).slice(-8).map(e=>({id:e.id,role:e.type,text:VerificationModel.text(e.input??e.output).slice(0,6000)})),
      edits:events.filter(e=>e.type==='fileChange').slice(-16).map(e=>({id:e.id,time:e.time,files:e.files.filter(editFilter).slice(0,10).map(f=>({path:f.path,diff:clipText(f.diff??'',20000)}))})),
      truncation:{omitted_runs:Math.max(0,runs.length-20),omitted_items:Math.max(0,rows.length-sampleRows.length)},evidence_policy:'输出结果、源码推断和动态覆盖必须区分；未知不是失败；当前快照不能确认历史版本。'};
  }
  async function openConfig(){config.showModal();try{const c=await request('/api/ai/config');$('ai-base').value=c.base_url;$('ai-model').value=c.model;$('ai-protocol').value=c.protocol;$('ai-key').value='';$('ai-key').placeholder=c.has_key?'已设置；输入可替换':'sk-…';$('ai-config-status').textContent=c.has_key?'接口已配置；可测试连接。':'尚未配置密钥。';}catch(e){$('ai-config-status').textContent=e.message;}}
  topButton.onclick=openConfig;
  async function configure(){const c=await request('/api/ai/config',{base_url:$('ai-base').value,api_key:$('ai-key').value,model:$('ai-model').value,protocol:$('ai-protocol').value});$('ai-key').value='';$('ai-key').placeholder=c.has_key?'已设置；输入可替换':'sk-…';return c;}
  async function action(kind){const buttons=[...config.querySelectorAll('.ai-controls button')];buttons.forEach(b=>b.disabled=true);$('ai-config-status').textContent='处理中…';try{await configure();if(kind==='test'){const r=await request('/api/ai/chat',{prompt:'只回复：连接成功',context:{purpose:'connection_test'},history:[]});$('ai-config-status').textContent='连接成功 · '+r.model+' · '+r.elapsed+' s\n'+r.answer;}else if(kind==='models'){const r=await request('/api/ai/models',{});$('ai-models').replaceChildren(...r.models.map(id=>{const n=make('option');n.value=id;return n;}));$('ai-config-status').textContent='读取到 '+r.models.length+' 个模型，请在模型框选择。';}else {$('ai-config-status').textContent='已应用；密钥仅保留在本地服务内存。';status.textContent='已配置接口，可分析当前选区。';}}catch(e){$('ai-config-status').textContent=e.message;}finally{buttons.forEach(b=>b.disabled=false);}}
  $('ai-apply').onclick=()=>action('apply');$('ai-test').onclick=()=>action('test');$('ai-model-list').onclick=()=>action('models');
  $('ai-forget').onclick=async()=>{try{await request('/api/ai/config',{clear_key:true});$('ai-key').value='';$('ai-key').placeholder='sk-…';$('ai-config-status').textContent='密钥已清除。';status.textContent='尚未配置密钥。';}catch(e){$('ai-config-status').textContent=e.message;}};
  $('ai-preview').onclick=()=>{try{$('ai-context-preview').textContent=JSON.stringify(buildContext(),null,2);preview.showModal();}catch(e){status.textContent=e.message;}};
  $('ai-clear').onclick=()=>{if(!busy){conversations.set(sourceKey(),[]);draw();}};
  $('ai-send').onclick=async()=>{
    if(busy)return;let context,key,prompt=input.value.trim();
    if(!prompt){prompt='这些验证具体检查了什么？结果支持哪些结论，还有哪些证据缺口？';}
    try{context=buildContext();key=sourceKey();}catch(e){status.textContent=e.message;return;}
    const items=thread(key),history=items.slice(-6).map(m=>({role:m.role,content:(m.scope?'[对应选区 '+JSON.stringify(m.scope)+']\n':'')+m.content}));
    busy=true;$('ai-send').disabled=true;status.textContent='正在分析当前选区…';items.push({role:'user',content:prompt,scope:context.scope});draw();
    try{const r=await request('/api/ai/chat',{prompt,context,history});items.push({role:'assistant',content:r.answer,scope:context.scope,receipt:r.model+' · '+r.elapsed+' s'});if(key===sourceKey()){input.value='';status.textContent='分析完成。';}}
    catch(e){status.textContent=e.message;}finally{busy=false;$('ai-send').disabled=false;if(key===sourceKey())draw();}
  };
  input.addEventListener('keydown',event=>{
    if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();$('ai-send').click();}
  });
  new MutationObserver(()=>{draw();}).observe($('review-session'),{childList:true});
  draw();
  globalThis.TraceAtlasAI={buildContext,openConfig};
})();
