(() => {
  'use strict';
  const $=id=>document.getElementById(id),source=globalThis.TraceAtlasSource;
  const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
  let config=null,posting=false,polling=false,pendingContext=null,lastCursor=null,thread=[],generation=null;
  let controller=null;
  const req=source.request;
  const dataDialog=el('dialog',null,'integration-dialog');dataDialog.id='data-dialog';
  dataDialog.innerHTML=`<div class="dialog-heading"><h2>数据连接</h2><button data-close>关闭</button></div><div class="dialog-content">
    <p class="dialog-note">默认载入随包的 pytest 验收回放。连接自己的工程后，再启用采集。原有 STS2 / sszx 数据仍可从顶部切换。</p>
    <label for="source-project">工程目录</label><input id="source-project" placeholder="C:\\Users\\…\\你的项目">
    <label for="source-state">证据库目录（留空使用工程下 .traceatlas）</label><input id="source-state">
    <div class="dialog-actions"><button id="source-connect" class="primary">连接工程</button><button id="monitor-start">开始监听</button><button id="monitor-stop">停止监听</button><button id="source-scan">扫描一次</button></div>
    <output id="source-status"></output><hr>
    <label>Codex Hook</label><p class="dialog-note">Hook 保存可见对话与工具事件。文件监听单独启动；逐测试结果和动态覆盖需通过下方采集命令运行。写入后请在目标 Codex 客户端审查并信任。</p>
    <div class="dialog-actions"><button id="hook-preview">预览配置</button><button id="hook-download">下载 hooks.json</button><button id="hook-install">写入当前工程 Hook</button></div><pre id="hook-code" hidden></pre>
    <label>在当前工程采集 pytest 的命令</label><pre id="pytest-command"></pre><hr>
    <div class="dialog-actions"><button id="source-import">打开离线 JSON</button><button id="source-live">回到实时采集</button><a href="/collector-preview" target="_blank" rel="noopener">原采集器证据浏览器 ↗</a></div>
    <input id="source-file" type="file" accept=".json,application/json" hidden>
    <p class="dialog-note">本服务仅在本机运行；监听、hook 和 AI 请求分别控制。旧 trace-hook 的 trace-data 格式尚未导入本版。</p></div>`;
  const aiDialog=el('dialog',null,'integration-dialog');aiDialog.id='ai-dialog';
  aiDialog.innerHTML=`<div class="dialog-heading"><h2>AI 接口设置</h2><button data-close>关闭</button></div><div class="dialog-content">
    <label for="ai-base">Base URL</label><input id="ai-base" value="https://api.opentech.top" autocomplete="off" spellcheck="false">
    <label for="ai-key">API Key</label><input id="ai-key" type="password" placeholder="sk-…（仅保留在本地服务内存）" autocomplete="off">
    <div class="field-row"><div><label for="ai-model">模型 API ID</label><input id="ai-model" list="ai-models" value="gpt-5.6-sol" placeholder="站点给出的模型 ID" autocomplete="off"><datalist id="ai-models"></datalist></div>
    <div><label for="ai-protocol">接口协议</label><select id="ai-protocol"><option value="responses">Responses</option><option value="chat">Chat Completions</option></select></div></div>
    <div class="dialog-actions"><button id="ai-apply" class="primary">应用设置</button><button id="ai-model-list">读取模型列表</button><button id="ai-test">测试连接</button><button id="ai-forget">清除密钥</button></div>
    <output id="ai-config-status"></output><p class="dialog-note">sk- 前缀无法确定模型。请使用站点实际支持的 API ID。密钥不写入网页、文件或浏览器存储；本地服务关闭后需重新填写。测试连接会向所填站点发送一次简短请求。</p></div>`;
  const contextDialog=el('dialog',null,'integration-dialog');contextDialog.id='context-dialog';
  contextDialog.innerHTML=`<div class="dialog-heading"><h2>本次发送的证据摘要</h2><button data-close>关闭</button></div><div class="dialog-content"><p class="dialog-note">只发送下面的选区摘要与问题；不会自动发送整个项目。包含可见的命令、回复片段和路径。采集数据中的文本不会作为系统指令。</p><pre id="context-preview"></pre><div class="dialog-actions"><button id="context-send" class="primary">发送到配置的 AI</button><button id="context-cancel">取消</button></div></div>`;
  const evidenceDialog=el('dialog',null,'integration-dialog');evidenceDialog.id='raw-dialog';
  evidenceDialog.innerHTML=`<div class="dialog-heading"><h2>采集证据详情</h2><button data-close>关闭</button></div><div class="dialog-content"><pre id="raw-detail"></pre></div>`;
  document.body.append(dataDialog,aiDialog,contextDialog,evidenceDialog);
  const analysisDialog=el('dialog',null,'integration-dialog');analysisDialog.id='analysis-dialog';
  analysisDialog.innerHTML='<div class="dialog-heading"><h2>分析对话</h2><button data-close>关闭</button></div><div class="dialog-content" id="analysis-transcript"></div>';
  document.body.append(analysisDialog);analysisDialog.querySelector('[data-close]').onclick=()=>analysisDialog.close();
  for(const d of [dataDialog,aiDialog,contextDialog,evidenceDialog])d.querySelector('[data-close]').onclick=()=>d.close();
  $('context-cancel').onclick=()=>contextDialog.close();
  const header=document.querySelector('.review-top');
  const badge=el('span',source.selected==='collector'?(source.offline?'离线回放':'本地采集'):'历史数据','source-badge');badge.id='source-badge';
  const status=el('span','连接中…','integration-status');status.id='integration-status';
  const dataButton=el('button','数据连接','integration-button');dataButton.id='data-settings';
  const aiButton=el('button','AI 设置','integration-button');aiButton.id='ai-settings';
  const update=el('button','应用新数据','integration-button');update.id='source-update';update.hidden=true;
  const liveLabel=el('label',null,'integration-status');liveLabel.title='有新事件时自动重载地图；保留当前选择和分析对话';
  const liveCheck=el('input');liveCheck.type='checkbox';liveCheck.id='auto-refresh';liveCheck.checked=localStorage.getItem('traceatlas-auto')==='1';liveLabel.append(liveCheck,document.createTextNode('实时'));
  header.querySelector('.top-spacer').before(badge,status,update,liveLabel);
  header.querySelector('#review-reset').before(dataButton,aiButton);
  liveCheck.onchange=()=>localStorage.setItem('traceatlas-auto',liveCheck.checked?'1':'0');
  const panel=document.querySelector('.evolution-panel');panel.querySelector('h2').textContent='证据分析';panel.querySelector('.head span').textContent='AI';
  const expandAnalysis=el('button','展开');expandAnalysis.id='ai-expand';expandAnalysis.title='展开阅读分析对话';
  panel.querySelector('.head').append(expandAnalysis);
  expandAnalysis.onclick=()=>{const holder=$('analysis-transcript');holder.replaceChildren();for(const m of thread)holder.append(messageNode(m));if(!thread.length)holder.append(el('p','在左下方输入问题并发送后，这里显示分析对话。'));analysisDialog.showModal();};
  const agent=panel.querySelector('.agent-body');agent.querySelector('small')?.remove();
  const originalLabel=agent.querySelector('label[for="agent-input"]');originalLabel.textContent='问题';
  const threadHost=el('div',null,'ai-thread');threadHost.id='ai-thread';
  agent.insertBefore(threadHost,originalLabel);
  const contextInfo=el('div','选择运行、文件或轮次后提问','ai-context-info');contextInfo.id='ai-context-info';agent.append(contextInfo);
  const controls=el('div',null,'ai-controls');
  for(const [id,title] of [['ai-preview','查看证据'],['ai-clear','清空'],['ai-send','分析选区']]){const b=el('button',title);b.id=id;controls.append(b);}
  agent.append(controls);const aiStatus=el('div',null,'ai-error');aiStatus.id='ai-status';agent.append(aiStatus);
  try{thread=JSON.parse(sessionStorage.getItem('traceatlas-ai-thread')||'[]');$('agent-input').value=sessionStorage.getItem('traceatlas-ai-draft')||'';}catch{}
  $('agent-input').addEventListener('input',()=>sessionStorage.setItem('traceatlas-ai-draft',$('agent-input').value));
  function remember(){try{sessionStorage.setItem('traceatlas-ai-thread',JSON.stringify(thread));}catch{}}
  function ws(){return globalThis.researchWorkspace;}
  function jump(kind,id){
    const w=ws();if(!w)return;
    if(analysisDialog.open)analysisDialog.close();
    if(kind==='run'&&w.data.runById.has(id))w.selectRun(id);
    else if(kind==='file'&&w.model.files.has(id.toLowerCase()))w.selectFile(id.toLowerCase());
    else if(kind==='execution'){
      const r=w.data.runs.find(r=>r.items.some(i=>i.executionId===id));if(r){w.selectRun(r.id);w.view.item=r.items.find(i=>i.executionId===id).identity;w.render();}
    }else if(kind==='event')showRaw('events',id);
  }
  function describeEvidence(kind,id){
    const w=ws(),names={run:'运行',execution:'测试实例',file:'文件',event:'原始事件'};
    if(kind==='execution'){
      const item=w?.data.runs.flatMap(r=>r.items).find(i=>i.executionId===id);
      if(item)return '测试实例：'+item.identity+'\n'+id;
    }
    if(kind==='run'){
      const r=w?.data.runById.get(id);if(r)return '运行 R'+String(r.order).padStart(3,'0')+' · '+r.items.length+' 个实例\n'+id;
    }
    return (names[kind]||kind)+'：'+id;
  }
  function messageNode(m){
    const box=el('div',null,'ai-message');box.dataset.role=m.role;
    box.append(el('strong',m.role==='user'?'你':'分析 Agent'));
    box.append(m.role==='assistant'?AtlasAIAnswer.render(m.content,{jump,describe:describeEvidence}):el('div',m.content,'ai-answer'));
    if(m.role==='assistant'&&m.receipt){
      const meta=el('details',null,'ai-receipt');meta.append(el('summary','调用详情'),el('div',m.receipt));box.append(meta);
    }
    return box;
  }
  function drawThread(){
    threadHost.replaceChildren();if(!thread.length)threadHost.append(el('div','选中地图、运行或对话轮次，结合证据讨论测试范围、结果与缺口。','ai-empty'));
    for(const m of thread)threadHost.append(messageNode(m));
    threadHost.scrollTop=threadHost.scrollHeight;
  }
  function buildContext(){
    const w=ws();if(!w)throw Error('数据正在载入');
    const {view,state,data,model}=w,agg=w.aggregate();
    const rs=state.file?agg.selected.filter(r=>r.items.some(i=>ReviewData.matchesFile(i,state.file))):agg.selected;
    const rows=agg.filtered,selectedFiles=new Set(state.file?[state.file]:globalThis.AtlasLinkage?.current()?.files||[]);
    const limited=rows.slice(0,60).map(({run,item})=>({execution_id:item.executionId||null,identity:item.identity,run_id:run.id,test_file:item.file,outcome:item.result,
      depth:item.level==null?'unknown':'D'+item.level,depth_reason:item.depthReason||null,test_version:item.version,
      dynamic_targets:item.mapping||null,targets:item.targets,static_candidates:item.staticCandidates||null,phases:item.phases||null,evidence_ids:item.evidenceIds||[]}));
    const turnKeys=new Set(view.turn?[view.turn]:rs.map(r=>r.turn));
    const edits=model.events.filter(e=>e.type==='fileChange'&&Date.parse(e.time)>=view.range[0]&&Date.parse(e.time)<=view.range[1]&&
      (view.session==='all'||e.session===view.session)&&(!view.turn||e.turn===view.turn)&&(!selectedFiles.size||e.editPaths.some(p=>selectedFiles.has(p.toLowerCase()))));
    const native=model.data._collector;
    const claimPool=data.claims.filter(c=>ReviewData.inRange(c,view)&&(!view.turn||c.turn_id===view.turn)&&(!selectedFiles.size||c.candidates.some(id=>rs.some(r=>r.id===id))));
    const messages=model.events.filter(e=>['userMessage','agentMessage'].includes(e.type)&&turnKeys.has(e.turn)).slice(-8).map(e=>({event_id:e.evidenceId||e.id,turn_id:e.turn,type:e.type,text:VerificationModel.text(e.input||e.output||e.summary).slice(0,2400)}));
    return {schema:'traceatlas-analysis-context/1',source:native?(source.offline?'collector_offline':'collector_live'):'historical_export',project:model.data.project,
      project_id:native?.atlas.project_id||null,workspace_id:native?.atlas.workspace_id||null,as_of_sequence:native?.atlas.as_of_sequence||null,
      scope:{session_id:view.session,turn_id:view.turn,run_ids:view.runIds,claim_id:view.claim,file:state.file,time_range:view.range.map(t=>new Date(t).toISOString()),playback_cutoff:new Date(view.clock).toISOString()},
      totals:{scoped_runs:rs.length,selected_executions:rows.length,edits:edits.length,claims:claimPool.length},selected_files:[...selectedFiles].slice(0,80),
      runs:rs.slice(0,30).map(r=>({run_id:r.id,start:r.start,turn_id:r.turn,outcomes:r.reported,exit_code:r.native?.exit_code,collection_errors:r.native?.collection_errors,
        command:VerificationModel.text(model.byId.get(r.event)?.input).slice(0,1600),execution_count:r.items.length,summary_only:r.missing})),executions:limited,
      edits:edits.slice(-30).map(e=>({event_id:e.evidenceId||e.id,edit_id:e.editId,time:e.time,turn_id:e.turn,version:e.version,before_version:e.beforeVersion,files:e.files.map(f=>({path:f.path,added:f.added,deleted:f.deleted,diff:(f.diff||'').slice(0,800)}))})),
      claims:claimPool.slice(0,20).map(c=>({claim_id:c.claim_id||c.id,text:c.text||c.claim||c.sentence||'',reported_passes:c.reported_passes,candidate_run_ids:c.candidates,relation:c.relation,status:c.status||'unverified'})),
      messages,gaps:native?.atlas.gaps.slice(0,20)||[],
      truncation:{execution_limit:60,omitted_executions:Math.max(0,rows.length-60),omitted_runs:Math.max(0,rs.length-30),omitted_edits:Math.max(0,edits.length-30),messages_tail:8},
      evidence_policy:'静态引用不等于动态覆盖；未知不等于失败；历史数据并不具备完整运行版本；AI输出不是新的观测证据。'};
  }
  function updateContextLabel(){
    const w=ws();if(!w)return;
    const v=w.view;contextInfo.textContent=w.state.file?w.model.files.get(w.state.file)?.path||w.state.file:v.turn?'当前轮次 · '+v.runIds.length+' 次运行':v.runIds.length?'已选 '+v.runIds.length+' 次运行':'当前时间范围';
  }
  function preview(send){
    try{
      const context=buildContext();pendingContext={context,prompt:$('agent-input').value.trim()};
      $('context-preview').textContent=JSON.stringify({question:pendingContext.prompt,evidence:context},null,2);
      $('context-send').hidden=!send;contextDialog.showModal();
    }catch(e){aiStatus.textContent=e.message;}
  }
  $('ai-preview').onclick=()=>preview(false);$('ai-send').onclick=()=>{if(!$('agent-input').value.trim())$('agent-input').value='这些测试具体验证了什么？结果能支持哪些结论，还有哪些证据缺口？';preview(true);};
  $('ai-clear').onclick=()=>{if(posting)return;thread=[];remember();drawThread();aiStatus.textContent='';};
  $('context-send').onclick=async()=>{
    if(posting||!pendingContext)return;
    const frozen=pendingContext;contextDialog.close();posting=true;aiStatus.className='ai-loading';aiStatus.textContent='正在分析…';$('ai-send').disabled=true;
    const history=thread.slice(-6).map(m=>({role:m.role,content:(m.scope?'[此历史消息对应选区 '+JSON.stringify(m.scope)+']\n':'')+m.content}));
    thread.push({role:'user',content:frozen.prompt,scope:frozen.context.scope});remember();drawThread();
    try{
      const r=await req('/api/ai/chat',{...frozen,history});
      thread.push({role:'assistant',content:r.answer,scope:frozen.context.scope,receipt:r.model+' · '+r.elapsed+' s · '+r.context_bytes.toLocaleString()+' B 证据摘要'+(r.usage.total_tokens?' · '+r.usage.total_tokens+' tokens':'')});
      $('agent-input').value='';sessionStorage.removeItem('traceatlas-ai-draft');aiStatus.textContent='';
    }catch(e){aiStatus.textContent=e.message;aiStatus.className='ai-error';}
    finally{posting=false;$('ai-send').disabled=false;remember();drawThread();}
  };
  async function loadConfig(){
    config=await req('/api/config');
    const s=config.source,a=config.ai;
    $('source-project').value=s.project;$('source-state').value=s.state;
    $('source-status').textContent=(s.monitor.active?'监听中':'监听未启动')+' · '+s.as_of_sequence+' 个事件 · '+s.gaps+' 个采集缺口\n'+s.project;
    $('pytest-command').textContent='python "'+s.integration_cli+'" pytest --project "'+s.project+'" --state "'+s.state+'" -- -q';
    $('ai-base').value=a.base_url;$('ai-model').value=a.model;$('ai-protocol').value=a.protocol;
    $('ai-key').placeholder=a.has_key?'已设置（输入新密钥可替换）':'sk-…（仅保留在本地服务内存）';
    $('ai-config-status').textContent=a.has_key?'密钥已在当前服务内存中；尚不代表连接测试通过。':'尚未配置密钥。';
    return config;
  }
  dataButton.onclick=async()=>{dataDialog.showModal();try{await loadConfig();}catch(e){$('source-status').textContent=e.message;}};
  aiButton.onclick=async()=>{aiDialog.showModal();try{await loadConfig();}catch(e){$('ai-config-status').textContent=e.message;}};
  async function aiApply(){
    const r=await req('/api/ai/config',{base_url:$('ai-base').value,api_key:$('ai-key').value,model:$('ai-model').value,protocol:$('ai-protocol').value});
    $('ai-key').value='';$('ai-key').placeholder=r.has_key?'已设置（仅服务内存）':'sk-…';return r;
  }
  function lockButtons(d,busy){for(const b of d.querySelectorAll('.dialog-actions button'))b.disabled=busy;}
  async function aiAction(action){
    lockButtons(aiDialog,true);$('ai-config-status').textContent='正在连接…';
    try{
      await aiApply();
      if(action==='models'){
        const r=await req('/api/ai/models',{});$('ai-models').replaceChildren(...r.models.map(id=>{const n=el('option');n.value=id;return n;}));
        const gpts=r.models.filter(id=>/gpt/i.test(id));if(!$('ai-model').value&&gpts.length)$('ai-model').value=gpts[0];
        $('ai-config-status').textContent='连接成功 · '+r.models.length+' 个可用模型。请在模型框选择确切 ID。\n'+gpts.slice(0,25).join(' · ');
      }else if(action==='test'){
        const r=await req('/api/ai/chat',{prompt:'只回复：连接成功',context:{purpose:'用户点击接口连通性测试；不含项目数据'},history:[]});
        $('ai-config-status').textContent='测试通过 · '+r.model+' · '+r.elapsed+' s\n'+r.answer;
      }else $('ai-config-status').textContent='已应用；密钥只保留在本地服务内存。';
    }catch(e){$('ai-config-status').textContent=e.message;}finally{lockButtons(aiDialog,false);}
  }
  $('ai-apply').onclick=()=>aiAction('apply');$('ai-model-list').onclick=()=>aiAction('models');$('ai-test').onclick=()=>aiAction('test');
  $('ai-forget').onclick=async()=>{try{await req('/api/ai/config',{base_url:$('ai-base').value,model:$('ai-model').value,protocol:$('ai-protocol').value,clear_key:true});$('ai-key').value='';$('ai-config-status').textContent='密钥已从服务内存清除。';}catch(e){$('ai-config-status').textContent=e.message;}};
  function reload(collector=false){
    const w=ws();if(w)try{sessionStorage.setItem('traceatlas-restore',JSON.stringify({view:w.view,file:w.state.file,mapMode:w.state.mapMode,sourceGeneration:generation}));}catch{}
    const u=new URL(location.href);if(collector)u.searchParams.set('dataset','collector');location.href=u.href;
  }
  $('source-connect').onclick=async()=>{try{await req('/api/source',{project:$('source-project').value,state:$('source-state').value});await source.clearImport();sessionStorage.removeItem('traceatlas-restore');reload(true);}catch(e){$('source-status').textContent=e.message;}};
  for(const [id,path] of [['monitor-start','/api/monitor/start'],['monitor-stop','/api/monitor/stop'],['source-scan','/api/scan']])$(id).onclick=async()=>{
    $(id).disabled=true;try{const r=await req(path,{});await loadConfig();$('source-status').textContent+='\n'+JSON.stringify(r);}catch(e){$('source-status').textContent=e.message;}finally{$(id).disabled=false;}
  };
  $('hook-preview').onclick=async()=>{try{$('hook-code').textContent=JSON.stringify(await req('/api/hooks'),null,2);$('hook-code').hidden=false;}catch(e){$('source-status').textContent=e.message;}};
  $('hook-download').onclick=async()=>{try{const json=await req('/api/hooks'),url=URL.createObjectURL(new Blob([JSON.stringify(json,null,2)],{type:'application/json'}));const a=el('a');a.href=url;a.download='hooks.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){$('source-status').textContent=e.message;}};
  $('hook-install').onclick=async()=>{try{const r=await req('/api/hooks/install',{});$('source-status').textContent=r.note+'\n'+r.path+(r.backup?'\n备份：'+r.backup:'');}catch(e){$('source-status').textContent=e.message;}};
  $('source-import').onclick=()=>$('source-file').click();
  $('source-file').onchange=async e=>{const file=e.target.files[0];if(!file)return;try{const bundle=JSON.parse(await file.text());source.normalize(bundle);await source.saveImport(bundle);sessionStorage.removeItem('traceatlas-restore');reload(true);}catch(err){$('source-status').textContent='导入失败：'+err.message;}};
  $('source-live').onclick=async()=>{await source.clearImport();sessionStorage.removeItem('traceatlas-restore');reload(true);};
  update.onclick=()=>reload();
  async function poll(){
    if(polling||document.hidden||source.selected!=='collector'||source.offline)return;
    polling=true;
    try{
      const s=await req('/v1/status');
      if(lastCursor==null)lastCursor=ws()?.model.data._collector?.atlas.as_of_sequence??s.as_of_sequence;
      const diff=s.as_of_sequence-lastCursor;update.hidden=diff<=0;update.textContent='更新 +'+diff;
      status.className='integration-status';status.textContent=(s.monitor.active?'监听中':'本地已连接')+' · '+s.as_of_sequence;
      if(diff>0&&liveCheck.checked&&!posting&&!document.querySelector('dialog[open]')&&document.activeElement?.tagName!=='TEXTAREA'&&$('map-play')?.getAttribute('aria-pressed')!=='true')reload();
    }catch(e){status.className='integration-status error';status.textContent='数据连接中断';status.title=e.message;}
    finally{polling=false;}
  }
  async function showRaw(family,id){
    evidenceDialog.showModal();$('raw-detail').textContent='载入中…';
    try{
      if(source.offline){
        const b=source.snapshot;
        let value=family==='events'?(b.events||b.records||[]).find(e=>e.event_id===id):family==='versions'?b.versions?.[id]:family==='edits'?b.edits?.[id]:null;
        if(!value)throw Error('离线包未包含此项明细，请使用 --with-details 导出。');$('raw-detail').textContent=JSON.stringify(value,null,2);
      }else{$('raw-detail').textContent=JSON.stringify(await req('/v1/'+family+'/'+encodeURIComponent(id)),null,2);}
    }catch(e){$('raw-detail').textContent=e.message;}
  }
  function enhanceEvidence(){
    updateContextLabel();const w=ws();if(!w?.model.data._collector)return;
    const holder=$('detail');holder.querySelector('.collector-evidence-extra')?.remove();
    const box=el('section',null,'collector-evidence-extra');box.append(el('h3','采集证据'));
    function rawButton(label,family,id){const b=el('button',label);b.onclick=()=>showRaw(family,id);box.append(b);}
    if(w.view.item){
      const rows=w.aggregate().filtered.filter(x=>x.item.identity===w.view.item);
      for(const {item} of rows.slice(0,12)){
        box.append(el('p',(item.native?.outcome||item.result)+' · '+(item.depthReason||'深度未知')));
        rawButton('实例 '+item.executionId,'executions',item.executionId);
        for(const y of item.mapping||[])box.append(el('p','动态覆盖：'+y.target_path+' · '+(y.lines||[]).join(', ')+' 行 · '+y.phase));
        for(const y of item.staticCandidates||[])box.append(el('p','静态候选：'+y.target_path+'（未据此计入动态覆盖）'));
        if(item.version)rawButton('测试源版本','versions',item.version);
      }
    }else if(w.state.file){
      const f=w.model.data._collector.atlas.files.find(f=>f.path.toLowerCase()===w.state.file);
      if(f){box.append(el('p',f.versions.length+' 个保存版本 · '+f.edits.length+' 次修改'));for(const id of f.edits.slice(-8))rawButton('差异 '+id.slice(-6),'edits',id);for(const id of f.versions.slice(-3))rawButton('版本 '+id.slice(-6),'versions',id);}
    }else if(w.view.claim!=null){
      const c=w.data.claims.find(c=>c.id===w.view.claim);if(c){box.append(el('p','声明状态：'+c.status+' · '+c.relation));rawButton('原始声明','events',c.event_id);}
    }else if(w.view.runIds.length){for(const id of w.view.runIds.slice(0,8))rawButton('运行详情 '+id.slice(-6),'runs',id);}
    else{box.append(el('p','逐实例结果来自运行插件；未知深度保留为未知。地图的结构引用与动态覆盖分开解释。'));}
    holder.append(box);
  }
  function restoreSelection(){
    const w=ws();if(!w)return;
    generation=source.snapshot?.source?.generation??null;
    try{
      const previous=JSON.parse(sessionStorage.getItem('traceatlas-restore')||'null');sessionStorage.removeItem('traceatlas-restore');
      if(previous&&previous.sourceGeneration===generation){
        const v=previous.view;w.state.mapMode=previous.mapMode||w.state.mapMode;
        if(v.session==='all'||w.model.sessions.has(v.session))w.view.session=v.session;
        if(v.turn&&w.turns.has(v.turn))w.selectTurn(v.turn);
        else if(v.runIds?.length===1&&w.data.runById.has(v.runIds[0]))w.selectRun(v.runIds[0]);
        else if(v.claim!=null&&w.data.claims.some(c=>c.id===v.claim))w.selectClaim(v.claim);
        if(previous.file&&w.model.files.has(previous.file))w.selectFile(previous.file);
      }
    }catch{}
  }
  document.addEventListener('atlas-linkage-change',()=>queueMicrotask(enhanceEvidence));
  document.addEventListener('atlas-open-evidence',e=>showRaw(e.detail.family,e.detail.id));
  document.addEventListener('atlas-selection-change',()=>queueMicrotask(enhanceEvidence));
  drawThread();
  function ready(){restoreSelection();enhanceEvidence();if(source.selected==='collector'){status.textContent=source.offline?'离线导出':'本地已连接';poll();setInterval(poll,3000);}else status.textContent=source.local?'历史数据 · 本机服务':'静态展示';}
  if(ws())ready();else document.addEventListener('atlas-workspace-ready',ready,{once:true});
})();
