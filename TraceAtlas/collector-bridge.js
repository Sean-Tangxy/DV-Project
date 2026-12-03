/* Data contract adapter. No project names or keyword-derived depth labels. */
(() => {
  'use strict';
  const selected=new URLSearchParams(location.search).get('dataset')||'sts2';
  const result={passed:'pass',failed:'fail',error:'error',skipped:'skipped',xfailed:'xfailed',xpassed:'xpassed',unknown:'unknown'};
  const safeTime=(t,fallback)=>Number.isFinite(Date.parse(t))?t:fallback;
  const at=e=>e.timestamp||e.observed_at;
  const native={snapshot:null,offline:false};
  native.appReady=new Promise(resolve=>native.resolveReady=resolve);
  function importDB(){return new Promise((resolve,reject)=>{const r=indexedDB.open('traceatlas-offline',1);r.onupgradeneeded=()=>r.result.createObjectStore('exports');r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error);});}
  async function imported(action,value){const db=await importDB();try{return await new Promise((resolve,reject)=>{const t=db.transaction('exports',action==='get'?'readonly':'readwrite'),s=t.objectStore('exports');const r=action==='get'?s.get('current'):action==='put'?s.put(value,'current'):s.delete('current');t.oncomplete=()=>resolve(r.result);t.onerror=()=>reject(t.error);});}finally{db.close();}}
  native.saveImport=async bundle=>{await imported('put',bundle);sessionStorage.setItem('traceatlas-import-active','1');};
  native.clearImport=async()=>{sessionStorage.removeItem('traceatlas-import-active');await imported('delete');};
  const token=()=>document.querySelector('meta[name="traceatlas-token"]')?.content||'';
  const local=Boolean(document.querySelector('meta[name="traceatlas-token"]'));
  async function request(url,body){
    if(!local)throw Error('当前是静态展示页。实时采集和 AI 分析需要下载仓库并运行 启动系统.cmd，再访问 http://127.0.0.1:8900/。');
    const r=await fetch(url,body===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json','X-TraceAtlas-Token':token()},body:JSON.stringify(body)});
    const data=await r.json();if(!r.ok)throw Error(data.error||'HTTP '+r.status);return data;
  }
  function normalize(bundle){
    const a=bundle.atlas||bundle;
    if(a.schema_version!==1||!Array.isArray(a.runs)||!Array.isArray(a.executions)||!Array.isArray(a.files))throw Error('需要 TraceAtlas schema_version=1 导出。');
    const records=bundle.records||bundle.events||[],recordById=new Map(records.map(e=>[e.event_id,e]));
    const validTimes=[...a.runs.map(r=>r.start),...a.edits.map(e=>e.time),...a.messages.map(m=>m.time),...records.map(at)].filter(t=>Number.isFinite(Date.parse(t))).sort((a,b)=>Date.parse(a)-Date.parse(b));
    const first=validTimes[0]||new Date().toISOString();
    const events=[],sessions=new Map(),testPaths=new Set(a.test_files.map(x=>x.path)),mapFiles={};
    const session=id=>{id=id||'unassigned-session';if(!sessions.has(id))sessions.set(id,{id,title:id,source:'collector'});return id;};
    const fallbackSession=records.find(e=>e.session_id)?.session_id||a.runs.find(r=>r.session_id)?.session_id||'unassigned-session';
    const turn=(tid,sid,id)=>tid||'unassigned-turn@'+id;
    function push(e){e.session=session(e.session);e.unassignedTurn=!e.turn;e.turn=turn(e.turn,e.session,e.id);e.files=e.files||[];events.push(e);return e;}
    for(const f of a.files)mapFiles[f.path]=testPaths.has(f.path)?'test':'product';
    // Baselines live in a non-edit field; they must not inflate the modification track.
    const baseline=push({id:'collector-baseline',session:fallbackSession,turn:'workspace-baseline',time:first,type:'baseline',summary:'初次可见文件基线',baselinePaths:Object.keys(mapFiles),provenance:'observed'});
    for(const m of a.messages){
      const rec=recordById.get(m.event_id);
      push({id:m.event_id,session:m.session_id||fallbackSession,turn:m.turn_id,time:safeTime(m.time,first),type:m.role==='user'?'userMessage':'agentMessage',
        summary:m.role==='user'?'用户提问':'Agent 回复',input:m.role==='user'?m.text:null,output:m.role==='user'?null:m.text,evidenceId:m.event_id,provenance:rec?.provenance?.kind||'observed'});
    }
    for(const e of a.edits){
      const rec=recordById.get(e.event_id),details=bundle.edits?.[e.edit_id];
      push({id:e.event_id,session:rec?.session_id||fallbackSession,turn:e.turn_id,time:safeTime(e.time,first),type:'fileChange',summary:e.path,
        files:[{path:e.path,diff:details?.diff||'',added:e.diff?.added||0,deleted:e.diff?.deleted||0}],editId:e.edit_id,evidenceId:e.event_id,
        version:e.after_version_id,beforeVersion:e.before_version_id,provenance:rec?.provenance?.kind||'observed'});
    }
    const runEvents=new Map();
    for(const r of a.runs){
      const p=recordById.get(r.start_event)?.payload||{};
      const e=push({id:'collector-run:'+r.run_id,session:r.session_id||fallbackSession,turn:r.turn_id,time:safeTime(r.start,first),type:'commandExecution',
        summary:'测试运行',input:{command:Array.isArray(p.argv||p.command)?(p.argv||p.command).join(' '):p.command||'（运行命令未记录）'},output:'',exit_code:r.exit_code,
        providedChecks:[],runId:r.run_id,evidenceId:r.start_event});
      if(r.end)e.output='逐实例结果：'+JSON.stringify(r.stats.outcomes)+'；退出码：'+r.exit_code;
      runEvents.set(r.run_id,e);
    }
    // Native tools are visible even when no pytest adapter captured test instances.
    const paired=new Map();
    for(const e of records)if(['tool.started','tool.ended'].includes(e.event_type)){
      const p=e.payload||{},key=[e.session_id,e.turn_id,e.tool_call_id||p.tool_call_id||e.event_id].join('|');
      const prev=paired.get(key)||{};paired.set(key,{...prev,[e.event_type.endsWith('started')?'start':'end']:e});
    }
    for(const {start,end} of paired.values()){
      const rec=end||start,p=rec.payload||{};
      push({id:rec.event_id,session:rec.session_id||fallbackSession,turn:rec.turn_id,time:safeTime(at(start||end),first),type:'toolObservation',summary:p.tool_name||'工具事件',
        input:{command:(start?.payload||p).command||''},output:p.tool_response||'',evidenceId:rec.event_id});
    }
    events.sort((a,b)=>Date.parse(a.time)-Date.parse(b.time));events.forEach((e,i)=>e.ordinal=i);
    const references=[],seen=new Set();
    for(const rel of [...a.relations,...a.static_relations]){
      if(rel.source_path===rel.target_path)continue;
      if(!(rel.source_path in mapFiles))mapFiles[rel.source_path]='test';
      if(!(rel.target_path in mapFiles))mapFiles[rel.target_path]='product';
      const key=[rel.source_path,rel.target_path,rel.relation_type].join('|');if(seen.has(key))continue;seen.add(key);
      references.push({id:'collector-ref-'+references.length,source:rel.source_path,target:rel.target_path,relationType:rel.relation_type,
        evidence:[{event:rel.event_id&&events.some(e=>e.id===rel.event_id)?rel.event_id:baseline.id,at:first,type:rel.relation_type,
          symbol:rel.relation_type==='dynamic_coverage'?'动态覆盖':'静态引用（候选）',excerpt:rel.basis||((rel.lines||[]).length+' 行动态覆盖'),sourceEventId:rel.event_id||null}]});
    }
    return {project:a.project||'采集工作区',source:native.offline?'离线导出':'本地采集器',historyComplete:false,sessions:[...sessions.values()],events,mapFiles,references,
      _collector:{atlas:a,records,runEvents,bundle,baseline:first}};
  }
  function buildReview(M){
    const {atlas:a,records,runEvents,baseline}=M.data._collector;
    const xs=new Map(a.executions.map(x=>[x.execution_id,x])),items=new Map(),runs=[],claims=[];
    for(const r of a.runs){
      const entries=r.executions.map(id=>xs.get(id)).filter(Boolean).map(x=>{
        const targets={},relations=a.relations.filter(y=>y.execution_id===x.execution_id&&y.relation_type==='dynamic_coverage'&&y.verified&&y.target_path!==x.path);
        for(const y of relations)targets[y.target_path]=[y.lines?.[0]||0,'动态覆盖 · '+(y.lines?.length||0)+' 行'];
        const level=/^D[0-4]$/.test(x.depth)?Number(x.depth.slice(1)):null;
        const testVersion=a.files.find(f=>f.path===x.path)?.columns.find(c=>c.executions?.includes(x.execution_id))?.version_id||null;
        const item={key:x.execution_id,identity:x.nodeid||x.execution_id,file:x.path,level,targets,version:testVersion,
          tier:'collector_observed',basis:0,result:result[x.outcome]||'unknown',index:x.execution_id,executionId:x.execution_id,
          phases:x.phases||[],depthReason:x.depth_reason,evidenceIds:[x.start_event,...x.phases.map(p=>p.event_id)],
          mapping:relations,staticCandidates:a.static_relations.filter(y=>y.source_path===x.path),native:x};
        items.set(x.execution_id,item);return item;
      });
      const e=runEvents.get(r.run_id);
      runs.push({id:r.run_id,turn:e.turn,session:e.session,start:e.time,at:e.time,time:Date.parse(e.time),missing:0,
        reported:r.stats.outcomes,items:entries,unit:'instance',event:e.id,native:r});
    }
    const runById=new Map(runs.map(r=>[r.id,r]));
    for(const c of a.claims){
      const rec=records.find(e=>e.event_id===c.event_id),msg=a.messages.find(m=>m.event_id===c.message_id||m.message_id===c.message_id);
      const tid=rec?.turn_id||msg?.turn_id,session=rec?.session_id||msg?.session_id||runs[0]?.session||'unassigned-session';
      const explicit=c.links.map(l=>l.run_id).filter(id=>runById.has(id));
      const same=runs.filter(r=>r.turn===tid&&r.time<=Date.parse(c.time)).map(r=>r.id);
      claims.push({...c,id:claims.length,at:c.time,time:Date.parse(c.time),turn_id:tid||'unassigned-turn@'+session,session,
        reported_passes:c.claimed_passed,candidates:explicit.length?explicit:same,relation:explicit.length?'已记录关联':'同轮候选（未核实）',native:c});
    }
    runs.sort((a,b)=>a.time-b.time);runs.forEach((r,i)=>r.order=i+1);
    claims.sort((a,b)=>a.time-b.time);
    const times=M.events.map(e=>Date.parse(e.time)).filter(Number.isFinite),min=Math.min(...times),max=Math.max(...times);
    return {M,runs,claims,items,runById,turns:new Map(),min:Number.isFinite(min)?min:Date.parse(baseline),max:Math.max(min+1000,max),unit:'instance'};
  }
  const originalAttach=TestEvidence.attach;
  TestEvidence.attach=M=>{
    originalAttach(M);if(!M.data._collector)return;
    const baseline=M.byId.get('collector-baseline');
    for(const f of M.files.values()){
      f.events.set(baseline.id,new Set(['baseline']));
      // Only runtime classifier evidence from the collector. No lexical inference of depth.
      f.depthEvidence=[];
    }
  };
  const originalRefs=ReferenceAtlas.extract;
  ReferenceAtlas.extract=M=>M.data._collector?M.data.references:originalRefs(M);
  const originalBuild=ReviewData.build;
  ReviewData.build=(M,raw)=>M.data._collector?buildReview(M):originalBuild(M,raw);
  const originalScope=TestEvidence.mapScope;
  TestEvidence.mapScope=M=>M.data._collector?{files:new Map(M.files),references:M.references}:originalScope(M);
  native.ready=(async()=>{
    if(selected!=='collector')return;
    let offline;
    try{if(sessionStorage.getItem('traceatlas-import-active')==='1')offline=await imported('get');}catch{}
    if(offline){native.offline=true;native.snapshot=offline;}
    else native.snapshot=await request('/api/snapshot');
    native.data=normalize(native.snapshot);
  })();
  native.local=local;native.normalize=normalize;native.buildReview=buildReview;native.request=request;native.selected=selected;
  globalThis.TraceAtlasSource=native;
})();
