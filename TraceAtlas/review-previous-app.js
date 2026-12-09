(function(root){
  'use strict';
  const $=id=>document.getElementById(id),E=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const tierNames={collector_observed:'采集器逐实例观测',command_or_output:'命令／输出定位',source_inferred:'历史源码',fixture_and_summary:'临时目录与摘要',nearby_version_only:'邻近版本',failed:'输出记录失败',error:'输出记录错误'};
  const resultNames={xfailed:'预期失败',xpassed:'意外通过',pass:'通过',fail:'失败',error:'错误',unknown:'结果未知',completed:'执行完成',pending:'进行中',skipped:'跳过',mixed:'部分通过',blocked:'启动受阻'};
  const dateFormatter=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}),timeCache=new Map();
  const time=t=>{const key=+new Date(t);if(!Number.isFinite(key))return '';if(!timeCache.has(key)){if(timeCache.size>=6000)timeCache.clear();timeCache.set(key,dateFormatter.format(key));}return timeCache.get(key);};
  const short=(s,n=30)=>s.length>n?s.slice(0,n-1)+'…':s;
  const runLabel=r=>'R'+String(r.order).padStart(3,'0');
  const depthPanel=$('depth-inspector');

  let activeBundle=null,datasetKey='sts2',statusNote='';
  let M=null,data=null,depthCeiling=1,depthPalette=root.TestMapView;
  let chronological=[],eventIndex=new Map(),eventTimes=[],flatHistory=null;
  let turnMap=new Map(),cycleLabels=new Map();
  const cycleLabel=id=>{const cycle=cycleLabels.get(id);return cycle?titleOf(cycle.turn)+' · 循环 '+cycle.index:null;};
  let units='测试执行实例';
  let mapSnapshot=null,renderScope=null,depthComposition=null,depthScope='',playing=null,playbackGeneration=0;
  let manualTurn=null,anchorKey=null,turnOptionsKey=null,timelineBase=null,scopeCache=null;
  let editRecords=[],scopeEdits=new Map(),instanceKeys=new WeakMap();

  const state={session:'all',kind:'all',file:null,files:[],selected:null,run:null,pin:null,edge:null,mapBox:null,mapMode:'depth-flat',evidenceMode:'execution'};
  const evidenceChoice=document.createElement('select');evidenceChoice.id='map-evidence';evidenceChoice.className='ctrl-select';evidenceChoice.setAttribute('aria-label','文件关联依据');
  evidenceChoice.innerHTML='<option value="execution">执行关联</option><option value="source">源码引用</option>';
  document.querySelector('.map-panel .map-modes').before(evidenceChoice);
  evidenceChoice.onchange=()=>{stop();state.evidenceMode=evidenceChoice.value;state.mapBox=null;scopeCache=null;rebuildFlatHistory();clearDepth();render();};
  const view={session:'all',range:[0,1000],runIds:[],turn:null,cumulative:false,playMode:'turn',claim:null,level:null,basis:null,item:null,pin:null,clock:1000};

  const completionOrder=(a,b)=>a.end-b.end||a.start-b.start;
  const turnOrder=(a,b)=>view.session==='all'?completionOrder(a,b):a.start-b.start||a.end-b.end;
  const inSession=t=>view.session==='all'||t?.session===view.session;
  function scopedTurns(){
    return [...turnMap.values()].filter(t=>(view.session==='all'||t.session===view.session)&&t.start<=view.range[1]&&t.end>=view.range[0]).sort(turnOrder);
  }
  function primaryTurns(){
    const turns=scopedTurns(),effective=turns.filter(t=>t.kind==='effective');
    return effective.length?effective:turns;
  }
  function currentTurn(choices=primaryTurns()){
    const claim=data.claims.find(c=>c.id===view.claim),run=data.runById.get(view.runIds[0]);
    const key=manualTurn||view.turn||claim?.turn_id||(run&&runTurn(run));
    return choices.find(t=>t.key===key)||(M.data.sharedWorkspace?choices.at(-1):choices[0]);
  }

  function info(){
    if(!eventTimes.length)return {index:-1,event:{time:new Date(view.clock).toISOString()},seq:chronological,cursor:-1,label:time(view.clock)};
    let lo=0,hi=eventTimes.length;
    while(lo<hi){const mid=(lo+hi)>>>1;if(eventTimes[mid]<=view.clock)lo=mid+1;else hi=mid;}
    const index=Math.max(0,lo-1);
    return {index,event:{time:new Date(view.clock).toISOString()},seq:chronological,cursor:index,label:time(view.clock)};
  }

  const turnKey=e=>e.turn||e.id.split(':')[0];
  const runTurn=r=>r.event&&M.byId.has(r.event)?turnKey(M.byId.get(r.event)):r.turn;

  function rebuildFlatHistory(){
    flatHistory=(()=>{
      const terminalTime=Math.max(data.max,...data.runs.map(run=>run.time));
      const fullView={...view,session:'all',range:[data.min,terminalTime],runIds:[],turn:null,claim:null,clock:terminalTime};
      const fullCutoff=()=>({index:Math.max(0,chronological.length-1),event:{time:new Date(terminalTime).toISOString()},seq:chronological,cursor:Math.max(0,chronological.length-1),label:time(terminalTime)});
      const context={M,eventIndex,mapCutoffInfo:fullCutoff};
      const snapshot=state.evidenceMode==='source'?ReviewData.sourceStats(data,fullView,context):ReviewData.mapStats(data,fullView,context);
      for(const [key,file] of M.files)if(!snapshot.stats.has(key))snapshot.stats.set(key,{file,count:0});
      const groups=new Set([...snapshot.stats.values()].filter(entry=>M.data.sharedWorkspace||entry.count>0).map(entry=>entry.file.atlasGroup));
      let turnFilePeak=1;
      for(const turn of turnMap.values()){
        if(!turn.runs.length)continue;
        const perFile=new Map();
        for(const run of turn.runs){
          for(const item of run.items){
            const seen=new Set([pathKey(item.file),...Object.keys(item.targets??{}).map(pathKey)]);
            for(const k of seen){
              if(!k)continue;
              const next=(perFile.get(k)??0)+1;
              perFile.set(k,next);
              if(next>turnFilePeak)turnFilePeak=next;
            }
          }
        }
      }
      return {groups,stats:snapshot.stats,turnFilePeak,routes:snapshot.aggregate&&root.MapDepthFlow?root.MapDepthFlow.prepare(snapshot.aggregate.rows,snapshot.stats).routes:[]};
    })();
  }
  function ctx(){return {M,state,scopeEdits,mapSignature:JSON.stringify([datasetKey,activeBundle?.activeSubdir??'',view]),render,selectFile,selectDepth,stopMapPlayback:stop,mapCutoffInfo:info,eventIndex,depthCeiling,mapCutoff:()=>info().index,mapDate:()=>time(view.clock),chronological,flatHistory};}
  function stop(){if(playing)clearTimeout(playing);playing=null;playbackGeneration++;$('map-play').textContent='▶ 播放';$('map-play').setAttribute('aria-label','开始播放');$('map-play').setAttribute('aria-pressed','false');}

  function visibleSnapshot(snapshot,context){
    // Historical mappings can mention a file before its creation. A mapping must
    // not resurrect a future/deleted node, hit target, label or route.
    const cutoff=context.mapCutoffInfo();
    const present=file=>TestEvidence.present(M,file,cutoff,eventIndex,M.data.fileLifetimes?.[file.path]?'all':view.session);
    for(const [key,stat] of snapshot.stats)if(!present(stat.file))snapshot.stats.delete(key);
    for(const [key,file] of M.mapScope.files)if(!snapshot.stats.has(key)&&present(file))snapshot.stats.set(key,{file,histogram:[0,0,0,0,0,0],failures:[0,0,0,0,0,0],depth:{level:null},sum:0,count:0,sources:new Set(),targets:new Set(),items:[]});
    snapshot.activeRefs=snapshot.activeRefs.filter(edge=>snapshot.stats.has(pathKey(edge.source))&&snapshot.stats.has(pathKey(edge.target)));
    return snapshot;
  }
  root.PytestDepth={update(context){
    if(!data)return null;
    if(!mapSnapshot)mapSnapshot=visibleSnapshot(state.evidenceMode==='source'?ReviewData.sourceStats(data,view,context):ReviewData.mapStats(data,view,context,renderScope),context);
    return mapSnapshot;
  }};

  function clearDepth(){state.depthSelection=null;state.depthFilter=null;}
  function showDepthPanel(){
    document.body.classList.remove('inspector-collapsed');
    document.querySelector('.map-panel.is-zoomed')?.classList.remove('is-zoomed');
    if(depthPanel?.parentElement.classList.contains('inspector-content'))depthPanel.parentElement.scrollTop=0;
  }
  const selectedFileKeys=()=>state.files?.length?state.files:state.file?[state.file]:[];
  function selectFile(key,{additive=false}={}){
    const normalized=key?String(key).replaceAll('\\','/').toLowerCase():null;
    if(normalized&&!M.files.has(normalized))return;
    let keys=[...selectedFileKeys()];
    if(!normalized)keys=[];
    else if(!additive)keys=[normalized];
    else if(keys.includes(normalized))keys=keys.filter(k=>k!==normalized);
    else if(keys.length>=5){
      const host=$('agent-context');host.dataset.notice='最多选择 5 个文件';renderAgent();
      document.dispatchEvent(new CustomEvent('traceatlas:selection-limit'));
      return;
    }else keys.push(normalized);
    stop();root.IslandFlow?.clear();clearDepth();
    state.files=keys;state.file=keys.at(-1)??null;state.edge=null;view.item=null;state.selected=null;
    if(state.file&&state.mapMode==='depth-flat')showDepthPanel();
    render();
    document.dispatchEvent(new CustomEvent('traceatlas:selection-change'));
  }
  function selectDepth(kind,key){
    stop();state.file=null;state.files=[];state.edge=null;view.item=null;state.selected=null;
    const prior=state.depthSelection;
    state.depthSelection=prior?.kind===kind&&prior.key===key?null:{kind,key};
    state.depthFilter=null;
    if(state.depthSelection)showDepthPanel();
    render();
  }
  function filterDepth(level){
    state.depthFilter=state.depthFilter===level?null:level;
    view.item=null;
    render();
  }
  function selectRun(id,keepClaim=false){
    const r=data.runById.get(id);if(!r||!inSession(r))return;
    view.turn=null;view.cumulative=false;
    manualTurn=null;stop();
    if(r.time<view.range[0]||r.time>view.range[1])view.range=[Math.min(view.range[0],r.time),Math.max(view.range[1],r.time)];
    view.runIds=[id];if(!keepClaim)view.claim=null;view.clock=r.time;view.item=null;state.edge=null;state.selected=r.event;render();
  }
  function selectCycle(ids){
    const runs=(ids??[]).map(id=>data.runById.get(id)).filter(r=>r&&inSession(r));
    if(!runs.length)return;
    view.turn=null;view.cumulative=false;
    manualTurn=null;stop();
    const minT=Math.min(...runs.map(r=>r.time)),maxT=Math.max(...runs.map(r=>r.time));
    if(minT<view.range[0]||maxT>view.range[1])view.range=[Math.min(view.range[0],minT),Math.max(view.range[1],maxT)];
    view.runIds=runs.map(r=>r.id);view.claim=null;view.clock=maxT;view.item=null;state.edge=null;state.selected=runs.at(-1).event;render();
  }
  function selectClaim(id){
    const c=data.claims.find(c=>c.id===Number(id));if(!c||!inSession(c))return;
    view.turn=null;view.cumulative=false;
    manualTurn=null;stop();
    view.claim=c.id;view.runIds=c.candidates.filter(id=>data.runById.get(id)?.time<=c.time+2000&&ReviewData.inRange(data.runById.get(id),view));
    view.clock=c.time;view.item=null;state.edge=null;render();
  }
  function setRange(a,b){
    view.turn=null;view.cumulative=false;manualTurn=null;stop();
    view.range=[Math.max(data.min,Math.min(a,b)),Math.min(data.max,Math.max(a,b))];
    if(view.range[1]-view.range[0]<1000)view.range[1]=Math.min(data.max,view.range[0]+1000);
    view.runIds=[];view.claim=null;view.clock=view.range[1];view.item=null;state.edge=null;render();
  }
  function active(){
    const keys=selectedFileKeys(),agg=ReviewData.aggregate(data,view);
    if(!keys.length)return agg;
    return {...agg,rows:agg.rows.filter(row=>keys.some(k=>ReviewData.matchesFile(row.item,k))),filtered:agg.filtered.filter(row=>keys.some(k=>ReviewData.matchesFile(row.item,k)))};
  }
  function bindFiles(host){host.querySelectorAll('[data-pick-file]').forEach(el=>el.onclick=e=>selectFile(el.dataset.pickFile,{additive:e.ctrlKey||e.metaKey}));}
  function hideTip(){$('chart-tooltip').hidden=true;}
  function showTip(event,text){
    const tip=$('chart-tooltip');tip.textContent=text;tip.hidden=false;
    const box=event.currentTarget.getBoundingClientRect();
    const x=Number.isFinite(event.clientX)?event.clientX:box.x+box.width/2;
    const y=Number.isFinite(event.clientY)?event.clientY:box.y+box.height/2;
    tip.style.left=Math.max(8,Math.min(x+12,window.innerWidth-tip.offsetWidth-8))+'px';
    tip.style.top=Math.max(8,Math.min(y+12,window.innerHeight-tip.offsetHeight-8))+'px';
  }

  let progressLabel=null,progressTimer=null,loadGeneration=0;
  const nextFrame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
  function setLoadProgress(percent,label){
    clearTimeout(progressTimer);
    const bar=$('load-progress'),fill=bar?.querySelector('.load-progress-fill');
    if(fill){if(percent===0){fill.style.transition='none';fill.style.width='0%';void fill.offsetWidth;fill.style.transition='';}fill.style.width=Math.max(0,Math.min(100,percent))+'%';}
    bar?.classList.add('is-loading');
    progressLabel=label;
    if(label)$('data-counts').textContent=label;
  }
  function finishLoadProgress(){
    setLoadProgress(100,null);progressLabel=null;updateCountsLabel();
    progressTimer=setTimeout(()=>$('load-progress')?.classList.remove('is-loading'),250);
  }
  function cancelLoad(){loadGeneration++;}

  function updateCountsLabel(){
    const el=$('data-counts');if(!el)return;
    el.classList.remove('is-live','is-error');
    const capture=M?.data?.captureSummary;
    el.title=capture?'当前证据范围：已采集来源；过滤 '+capture.excludedFiles+' 个文件。':'';
    if(progressLabel){el.textContent=progressLabel;return;}
    if(statusNote&&statusNote.startsWith('读取失败')||statusNote&&statusNote.startsWith('导入失败')){el.textContent=statusNote;el.classList.add('is-error');return;}
    if(activeBundle?.syncing){el.textContent='同步中…';el.classList.add('is-live');return;}
    if(statusNote==='实时同步中'){el.textContent='实时同步';el.classList.add('is-live');return;}
    if(statusNote&&statusNote!=='本地已载入'){el.textContent=statusNote;return;}
    el.textContent='';
  }

  function render(){
    if(!M||!data)return;
    if(!view.runIds.length&&!view.turn&&view.claim==null&&!view.cumulative){
      const turn=currentTurn();
      if(turn){manualTurn=turn.key;view.turn=turn.key;view.runIds=turn.runs.map(r=>r.id);view.clock=turn.end;view.range=[Math.min(view.range[0],turn.start),Math.max(view.range[1],turn.end)];}
    }
    state.session=view.session;mapSnapshot=null;renderScope=null;
    const scopeKey=[datasetKey,view.session,...view.range,view.turn,view.claim,...view.runIds].join('|');
    const contextKey=datasetKey+'|'+view.session;
    if(depthScope!==contextKey){depthScope=contextKey;clearDepth();}
    $('scope-label').textContent=view.runIds.length===1&&data.runById.has(view.runIds[0])?runLabel(data.runById.get(view.runIds[0]))+' · '+time(view.clock):view.claim!=null?'声明 C'+String(view.claim+1).padStart(3,'0'):time(view.range[0])+' — '+time(view.range[1]);
    $('selection-label').textContent=selectedFileKeys().length>1?selectedFileKeys().length+' 个文件':state.file?M.files.get(state.file)?.path??state.file:view.item?view.item:'';
    $('unit-label').textContent='单位：'+units;
    const filterParts=[];
    const rangeZoomed=view.range[0]>data.min+1500||view.range[1]<data.max-1500;
    if(view.cumulative)filterParts.push('累积模式');
    if(view.claim!=null)filterParts.push('声明 C'+String(view.claim+1).padStart(2,'0'));
    else if(!view.turn&&view.runIds.length>=1&&data.runById.has(view.runIds[0]))filterParts.push(cycleLabel(view.runIds[0])??runLabel(data.runById.get(view.runIds[0])));
    if(state.depthSelection?.kind==='island')filterParts.push(M.atlas.byGroup.get(state.depthSelection.key)?.label??state.depthSelection.key);
    else if(state.depthSelection?.kind==='route'){
      let rLabel='航道筛选';
      try{const p=JSON.parse(state.depthSelection.key);if(Array.isArray(p)&&p.length===2)rLabel=(M.atlas.byGroup.get(p[0])?.label??p[0])+' → '+(p[1]==='unmapped'?'无目标映射':(M.atlas.byGroup.get(p[1])?.label??p[1]));}catch{}
      filterParts.push(rLabel);
    }
    if(state.file)filterParts.push((M.files.get(state.file)?.path??state.file).split('/').at(-1));
    else if(view.item)filterParts.push(short(view.item,24));
    if(rangeZoomed&&!filterParts.length)filterParts.push(time(view.range[0])+' – '+time(view.range[1]));
    const filterBox=$('active-filter'),filterText=$('active-filter-text');
    if(filterBox&&filterText){
      filterText.textContent=filterParts.join(' · ');
      filterBox.hidden=!filterParts.length;
    }
    $('clear-selection').hidden=!filterParts.length;
    const activePlayMode=view.cumulative?'cumulative':'turn';
    if($('play-mode'))$('play-mode').value=activePlayMode;
    document.querySelectorAll('[data-play-mode]').forEach(btn=>btn.setAttribute('aria-pressed',String(btn.dataset.playMode===activePlayMode)));
    const metricsKey=JSON.stringify([scopeKey,state.evidenceMode,view.clock,view.level,view.basis,view.item]);
    if(scopeCache?.key!==metricsKey)scopeCache={key:metricsKey,aggregation:ReviewData.aggregate(data,view),snapshot:null};
    renderScope=scopeCache.aggregation;mapSnapshot=scopeCache.snapshot;
    scopeEdits=aggregateEdits(editRecords.filter(editInScope));
    const agg=state.file?active():renderScope;renderTurn();renderAgent();renderTimeline();
    depthComposition=AtlasViewsRender();
    scopeCache.snapshot=mapSnapshot;
    if(depthPanel){depthPanel.hidden=true;depthPanel.innerHTML='';}
    renderDetail(agg);
    updateCountsLabel();
  }

  function AtlasViewsRender(){
    const context=ctx();
    if(root.IslandFlow){
      mapSnapshot=ReviewData.mapStats(data,view,context,renderScope);
      root.IslandFlow.render(context,data,view,mapSnapshot);
      return;
    }
    const composition=TestMapView.render(context);
    const source=state.evidenceMode==='source';
    $('map-metric-caption').textContent=source?'源码引用候选 · 大小：不同关联文件数 · 颜色：源码层级 · 带宽：关联权重':'执行关联 · 大小：关联条目数 · 颜色：层级 · 带宽：关联权重';
    return composition;
  }

  function promptOf(turn){
    const e=turn.promptEvent;
    const input=VerificationModel.text(e?.input).replace(/<(environment_context|recommended_plugins|permissions instructions)>[\s\S]*?<\/\1>/gi,'').trim();
    if(input)return input;
    if(e?.input||!e?.summary||e.summary==='轮次开始')return '未记录用户提问正文';
    return e.summary;
  }
  function dialogueOf(turn){
    if(turn.dialogue)return turn.dialogue;
    const source=activeBundle?.dialogues??(datasetKey==='sts2'?root.REVIEW_DIALOGUES:null);
    const record=source?.[turn.key];
    const reply=record?.reply||turn.events.filter(e=>e.type==='agentMessage').map(e=>VerificationModel.text(e.output)||e.summary).filter(Boolean).join('\n\n');
    return turn.dialogue={prompt:record?.prompt||promptOf(turn),answer:(reply&&record?.explicitFinal===false?'最后一条可见回复\n':'')+(reply||'未记录回复正文')};
  }
  const isPlaceholderText=s=>{
    const t=String(s??'').trim();
    return !t||/^[（(]?本机实时采集轮次[）)]?$/.test(t)||t==='未记录用户提问正文'||t==='未记录回复正文'||t==='轮次开始';
  };
  const topicOf=t=>{const line=dialogueOf(t).prompt.trim().split(/\r?\n/)[0];return isPlaceholderText(line)?'':line;};
  const titleOf=t=>view.session==='all'&&t.kind==='effective'?
    '第 '+t.mergedNumber+' 轮'+(M.sessions.size>1?' ['+(M.sessions.get(t.session)?.code??t.session)+']':''):
    (M.sessions.get(t.session)?.code??t.session)+' · 第 '+t.number+' 轮';
  const optionOf=t=>titleOf(t);
  const nodeOf=item=>item.nodeid??item.identity;
  const failed=item=>['fail','failed','error'].includes(item?.result);
  const caseColor=item=>!item?'rgba(23,25,30,0.055)':depthPalette.colors[item.level]??'#dfd9cc';

  // Stroke arcs keep radial bands exact; all rings share this turn's nodeid slots.
  function ringArc(radius,start,end){
    const point=t=>{const a=t*Math.PI*2-Math.PI/2;return [(150+radius*Math.cos(a)).toFixed(3),(150+radius*Math.sin(a)).toFixed(3)].join(' ');};
    if(end-start>=.999999)return 'M'+point(start)+' A'+radius+' '+radius+' 0 1 1 '+point(start+.5)+' A'+radius+' '+radius+' 0 1 1 '+point(end);
    return 'M'+point(start)+' A'+radius+' '+radius+' 0 '+(end-start>.5?1:0)+' 1 '+point(end);
  }
  function runHasTests(run){
    if(!Array.isArray(run?.items)||!run.items.length)return false;
    const valid=run.items.filter(item=>Boolean(nodeOf(item)));
    if(!valid.length)return false;
    // Exclude synthetic unmapped command fallbacks (e.g. aborted pytest -> "pytest · 未定位文件")
    if(run.unit==='check'&&valid.every(item=>item.file==='未定位文件'&&!Object.keys(item.targets??{}).length&&item.level==null))return false;
    // Exclude runs with 0 passed and 0 failed/error (no actual pass/fail outcome)
    const passed=valid.filter(item=>['pass','passed'].includes(item.result)).length;
    const failures=valid.filter(failed).length;
    return passed>0||failures>0;
  }
  function buildTurnCycles(turn,records){
    const validRuns=turn.runs.filter(runHasTests);
    return validRuns.map((run,idx)=>{
      const prevTime=validRuns[idx-1]?.time??-Infinity;
      const batch=records.filter(record=>record.time>prevTime&&record.time<=run.time);
      return {index:idx+1,runs:[run],runIds:[run.id],edits:batch,startTime:prevTime,endTime:run.time};
    });
  }
  function ringModel(turn){
    if(turn.ringModel)return turn.ringModel;
    const records=editRecords.filter(record=>record.turn===turn.key);
    const turnEdits=aggregateEdits(records);
    const cycles=turn.cycles??buildTurnCycles(turn,records);
    const nodes=new Map(),targets=new Map(),nodeGroup=new Map();
    const pickPrimaryFile=item=>{
      const entries=Object.entries(item.targets??{});
      if(entries.length){
        let bestKey=null,bestScore=-1;
        for(const [p,meta] of entries){
          const k=pathKey(p),side=M.files.get(k)?.side;
          const weight=Array.isArray(meta)?Number(meta[0]??1):Number(meta??1);
          const score=(side==='product'?1000:0)+(turnEdits.has(k)?500:0)+weight;
          if(score>bestScore){bestScore=score;bestKey=k;}
        }
        if(bestKey)return bestKey;
      }
      return pathKey(item.file??nodeOf(item).split('::')[0]);
    };
    const maps=cycles.map(cycle=>{
      const map=new Map();
      for(const run of cycle.runs){
        const runNodes=new Map();
        for(const item of run.items){
          const node=nodeOf(item);if(!node)continue;
          nodes.set(node,item.file??node.split('::')[0]);
          if(!nodeGroup.has(node))nodeGroup.set(node,pickPrimaryFile(item));
          if(!targets.has(node))targets.set(node,new Set());
          for(const path of [item.file,...Object.keys(item.targets??{})])targets.get(node).add(pathKey(path));
          if(!runNodes.has(node))runNodes.set(node,[]);
          runNodes.get(node).push(item);
        }
        for(const [node,items] of runNodes)map.set(node,items);
      }
      return map;
    });
    const byGroup=new Map();
    for(const node of nodes.keys()){
      const g=nodeGroup.get(node)||'__other__';
      if(!byGroup.has(g))byGroup.set(g,[]);
      byGroup.get(g).push(node);
    }
    const sectors=[...byGroup.entries()].map(([key,list])=>{
      list.sort((a,b)=>a.localeCompare(b));
      const edit=turnEdits.get(key)??null;
      const path=M.files.get(key)?.path??key;
      return {key,path,label:path.split('/').at(-1)||path,ids:list,edited:Boolean(edit),edit};
    }).sort((a,b)=>(b.edited-a.edited)||(b.ids.length-a.ids.length)||a.path.localeCompare(b.path));
    const ids=[];
    const slotSector=[];
    sectors.forEach((sec,sIdx)=>{
      sec.index=sIdx;
      sec.slotStart=ids.length;
      for(const id of sec.ids){ids.push(id);slotSector.push(sIdx);}
      sec.slotEnd=ids.length;
    });
    // Compact top gap for vertical cycle badges (1,2,3) + clean white gaps between file sectors.
    const S=sectors.length,n=ids.length;
    const badgeGap=cycles.length>0?0.038:0;
    const origin=badgeGap/2,totalSpan=1-badgeGap;
    const sectorGap=S>1?Math.min(0.0055,0.055/S):0;
    const availSpan=Math.max(0.55,totalSpan-sectorGap*Math.max(0,S-1));
    const minSecSpan=S>1&&n>0?Math.min(0.02,availSpan/(S*2.5)):0;
    const rawSpans=sectors.map(sec=>Math.max(minSecSpan,n?availSpan*sec.ids.length/n:0));
    const rawSum=rawSpans.reduce((a,b)=>a+b,0)||1;
    const slotRanges=[];
    let cursor=origin;
    sectors.forEach((sec,sIdx)=>{
      const spanLen=availSpan*(rawSpans[sIdx]/rawSum);
      sec.start=cursor;sec.end=cursor+spanLen;
      const m=sec.ids.length||1;
      for(let k=0;k<m;k++)slotRanges.push([sec.start+spanLen*k/m,sec.start+spanLen*(k+1)/m]);
      cursor=sec.end+sectorGap;
    });
    const slot=j=>slotRanges[j]??[origin,origin];
    const k=cycles.length,baseR=56,step=19,outerR=Math.max(72,baseR+step*Math.max(0,k-1)+12),size=Math.ceil(2*(outerR+4)),center=size/2;
    const scale=Math.min(1,size/280),centerR=+(34*scale).toFixed(2),rimR=+(centerR+3.8).toFixed(2);
    const arc=(radius,a,b)=>ringArc(radius,a,b);
    const editBand=(batch,radius,index)=>{
      const edits=aggregateEdits(batch);let svg='';
      const draw=(selected,a,b,slotIdx)=>{
        if(!selected.length)return;
        const lines=selected.reduce((n,[,e])=>n+e.lines,0);
        const width=1.6+2.6*Math.min(1,Math.log1p(lines)/Math.log1p(120));
        const tip='第 '+(index+1)+' 次修改 · '+selected.map(([key,e])=>(M.files.get(key)?.path??key)+' (+'+e.added+'/-'+e.removed+')'+(!e.known?' · 行数未知':'')).join(' / ');
        svg+='<path class="turn-edit-arc" data-case="'+slotIdx+'" data-sector="'+slotSector[slotIdx]+'" d="'+arc(radius,a,b)+'" fill="none" stroke="#d97706" stroke-width="'+width+'"><title>'+E(tip)+' · 关联测试 '+E(ids[slotIdx]??'')+'</title></path>';
      };
      for(let j=0;j<n;j++){
        const [a,b]=slot(j),gap=Math.min(.0016,(b-a)*.12);
        draw([...edits].filter(([key])=>targets.get(ids[j]).has(key)),a+gap,b-gap,j);
      }
      return svg;
    };
    const rings=cycles.map((cycle,i)=>{
      const radius=baseR+step*i,map=maps[i],segments=[];
      const tracks=sectors.map(sec=>'<path class="ring-track" data-sector="'+sec.index+'" data-sector-file="'+E(sec.key)+'" d="'+arc(radius,sec.start,sec.end)+'"/>').join('');
      for(let j=0;j<n;j++){
        const [a,b]=slot(j),sIdx=slotSector[j],secKey=sectors[sIdx]?.key??'',items=map.get(ids[j])??[null],width=(b-a)/items.length,gap=Math.min(.0016,width*.12);
        items.forEach((item,instance)=>{
          const start=a+instance*width+gap/2,end=a+(instance+1)*width-gap/2;
          segments.push('<path data-case="'+j+'" data-sector="'+sIdx+'" data-sector-file="'+E(secKey)+'" d="'+arc(radius,start,Math.max(start+.000001,end))+'" stroke="'+caseColor(item)+'"><title>'+E(sectors[sIdx]?.path??'')+' · '+E(ids[j])+' · '+(item?(depthPalette.names[item.level??5]??'未知')+' · '+E(resultNames[item.result]??item.result):'未执行')+'</title></path>');
          if(failed(item))segments.push('<path class="turn-test-failure" data-case="'+j+'" data-sector="'+sIdx+'" data-sector-file="'+E(secKey)+'" d="'+arc(radius+5.8,start,Math.max(start+.000001,end))+'" stroke="#c8372d" stroke-width="1.8"><title>失败 · '+E(ids[j])+'</title></path>');
        });
      }
      const lastRun=cycle.runs.at(-1);
      const mergedItems=[...map.values()].flat();
      let passed=mergedItems.filter(item=>['pass','passed'].includes(item.result)).length;
      let failures=mergedItems.filter(failed).length;
      if(!mergedItems.length&&lastRun){
        passed=lastRun.reported?.passed??0;
        failures=(lastRun.reported?.failed??0)+(lastRun.reported?.error??lastRun.reported?.errors??0);
      }
      const mergeNote=cycle.runs.length>1?' · 合并 '+cycle.runs.length+' 次测试':'';
      const tip='循环 '+(i+1)+' · '+time(cycle.endTime)+' · '+passed+' passed / '+failures+' failed'+mergeNote;
      return {run:lastRun,runIds:cycle.runIds,cycle,map,radius,tip,svg:tracks+segments.join(''),editSVG:editBand(cycle.edits,radius-8.6,i),width:10};
    });
    return turn.ringModel={ids,sectors,slotSector,slotRanges,rings,centerR,rimR,slot,origin,span:totalSpan,size,center,trailing:''};
  }
  function concentricRings(turn){
    const model=ringModel(turn);
    const isolatedIdx=view.turn!==turn.key&&view.runIds.length?model.rings.findIndex(r=>r.runIds.length===view.runIds.length&&r.runIds.every(id=>view.runIds.includes(id))):-1;
    const scale=Math.min(1,model.size/280);
    const centerR=model.centerR??+(34*scale).toFixed(2),titleFs=+(12*scale).toFixed(2),subFs=+(9.5*scale).toFixed(2);
    const titleY=+(150-2*scale).toFixed(2),subY=+(150+13*scale).toFixed(2),strokeW=+(1*scale).toFixed(2);
    const badgeR=+(5.8*scale).toFixed(2),badgeFs=+(7.6*scale).toFixed(2);
    const metaText=model.rings.length+' 次循环'+(model.ids.length?' · '+model.ids.length+' 测试':'')+(model.sectors.length?' · '+model.sectors.length+' 文件':'');
    let svg='<section class="cycle-section"><div class="section-head-row"><h3>修改与测试循环</h3><span class="mirror-readout">'+metaText+'</span></div><div class="cycle-rings" style="--ring-size:'+model.size+'px"><svg id="turn-rings" viewBox="0 0 '+model.size+' '+model.size+'" role="group" aria-label="按文件分块的修改细带与测试圆环：内向外"><g transform="translate('+(model.center-150)+' '+(model.center-150)+')">';
    model.rings.forEach((ring,i)=>{
      const selected=isolatedIdx===i;
      svg+=ring.editSVG+'<g class="cycle-ring'+(isolatedIdx>=0&&!selected?' is-muted':'')+'" role="button" tabindex="0" data-turn-run="'+E(ring.run.id)+'" aria-pressed="'+selected+'" aria-label="'+E(ring.tip)+'" fill="none" stroke-width="'+ring.width+'">'+ring.svg+'</g>';
    });
    if(model.sectors.length){
      svg+='<g class="ring-sector-rims">';
      for(const sec of model.sectors){
        const picked=state.file===sec.key;
        const editNote=sec.edit?' · +'+sec.edit.added+'/-'+sec.edit.removed:'';
        const tip=sec.path+editNote+' · '+sec.ids.length+' 条测试（点击筛选该文件）';
        svg+='<path class="ring-sector-rim" role="button" tabindex="0" data-sector="'+sec.index+'" data-sector-rim="'+E(sec.key)+'" aria-pressed="'+picked+'" aria-label="'+E(tip)+'" d="'+ringArc(model.rimR,sec.start,sec.end)+'"><title>'+E(tip)+'</title></path>';
      }
      svg+='</g>';
    }
    model.rings.forEach((ring,i)=>{
      const selected=isolatedIdx===i&&!state.file;
      const by=+(150-ring.radius).toFixed(2);
      svg+='<g class="cycle-badge" role="button" tabindex="0" data-cycle-badge="'+i+'" aria-pressed="'+selected+'" aria-label="'+E(ring.tip+'（点击选中该循环全部文件）')+'"><circle cx="150" cy="'+by+'" r="'+badgeR+'"/><text x="150" y="'+by+'" style="font-size:'+badgeFs+'px">'+(i+1)+'</text></g>';
    });
    svg+=model.trailing+'<g class="cycle-center" data-turn-all="1" role="button" tabindex="0" aria-label="显示整轮全部循环与全部文件" aria-pressed="'+(isolatedIdx<0&&!state.file)+'"><circle cx="150" cy="150" r="'+centerR+'" style="stroke-width:'+strokeW+'"/><text x="150" y="'+titleY+'" style="font-size:'+titleFs+'px">'+(isolatedIdx>=0?'循环 '+(isolatedIdx+1):'整轮')+'</text><text class="cycle-center-sub" x="150" y="'+subY+'" style="font-size:'+subFs+'px">'+(state.file?short(M.files.get(state.file)?.path?.split('/').at(-1)??state.file,10):model.rings.length+' 次循环')+'</text></g></g></svg></div></section>';
    return svg;
  }
  function bindRings(host,turn){
    const model=ringModel(turn);
    const svgRoot=host.querySelector('#turn-rings');
    const setHoverSector=sIdx=>{
      if(!svgRoot)return;
      if(sIdx==null){
        svgRoot.classList.remove('has-sector-hover');
        svgRoot.querySelectorAll('.is-sector-hover').forEach(el=>el.classList.remove('is-sector-hover'));
      }else{
        svgRoot.classList.add('has-sector-hover');
        svgRoot.querySelectorAll('[data-sector]').forEach(el=>el.classList.toggle('is-sector-hover',Number(el.dataset.sector)===sIdx));
      }
    };
    host.querySelectorAll('[data-turn-run]').forEach((element,i)=>{
      const ring=model.rings[i];
      element.onclick=event=>{
        hideTip();
        const seg=event.target.closest('[data-sector-file]');
        const fileKey=seg?.dataset.sectorFile||null;
        const sameCycle=view.turn!==turn.key&&view.runIds.length===ring.runIds.length&&ring.runIds.every(id=>view.runIds.includes(id));
        if(fileKey){
          if(sameCycle&&state.file===fileKey){state.file=null;selectCycle(ring.runIds);}
          else{state.file=fileKey;state.depthSelection=null;state.depthFilter=null;selectCycle(ring.runIds);}
          return;
        }
        if(sameCycle&&!state.file)selectTurn(turn.key);
        else{state.file=null;selectCycle(ring.runIds);}
      };
      element.onmousemove=event=>{
        const segment=event.target.closest('[data-case]');
        const sectorEl=event.target.closest('[data-sector]');
        const sIdx=sectorEl!=null?Number(sectorEl.dataset.sector):null;
        setHoverSector(sIdx);
        let node=segment?model.ids[Number(segment.dataset.case)]:null;
        const sec=sIdx!=null?model.sectors[sIdx]:null;
        const item=node?ring.map.get(node)?.at(-1):null;
        const fileLine=sec?'\n文件：'+sec.path+(sec.edit?' (+'+sec.edit.added+'/-'+sec.edit.removed+')':''):'';
        const caseLine=node?'\n'+node+' · '+(item?(depthPalette.names[item.level??5]??'未知')+' · '+E(resultNames[item.result]??item.result):'未执行'):'';
        showTip(event,ring.tip+fileLine+caseLine+'\n点击：选中该循环下的此文件');
      };
      element.onmouseleave=()=>{hideTip();setHoverSector(null);};
      element.onfocus=event=>showTip(event,ring.tip);
      element.onblur=hideTip;
    });
    host.querySelectorAll('[data-sector-rim]').forEach(el=>{
      const sIdx=Number(el.dataset.sector),sec=model.sectors[sIdx];
      el.onclick=()=>{hideTip();selectFile(state.file===sec.key?null:sec.key);};
      el.onmousemove=event=>{
        setHoverSector(sIdx);
        const editNote=sec.edit?' · +'+sec.edit.added+'/-'+sec.edit.removed:'';
        showTip(event,sec.path+editNote+' · '+sec.ids.length+' 条测试\n点击：筛选该文件（保留当前整轮/循环）');
      };
      el.onmouseleave=()=>{hideTip();setHoverSector(null);};
      el.onfocus=event=>{setHoverSector(sIdx);showTip(event,el.getAttribute('aria-label')||'');};
      el.onblur=()=>{hideTip();setHoverSector(null);};
    });
    host.querySelectorAll('[data-cycle-badge]').forEach(el=>{
      const i=Number(el.dataset.cycleBadge),ring=model.rings[i];
      el.onclick=()=>{
        hideTip();
        const sameCycle=view.turn!==turn.key&&view.runIds.length===ring.runIds.length&&ring.runIds.every(id=>view.runIds.includes(id));
        state.file=null;
        if(sameCycle)selectTurn(turn.key);
        else selectCycle(ring.runIds);
      };
      el.onmousemove=event=>showTip(event,ring.tip+'\n点击：选中该循环全部文件');
      el.onmouseleave=hideTip;
    });
    host.querySelector('[data-turn-all]').onclick=()=>{hideTip();state.file=null;state.depthSelection=null;state.depthFilter=null;selectTurn(turn.key);};
    const matcher=selectionMatcher();
    if(matcher.active){
      const matchedSlots=new Set(),matchedSectors=new Set();
      model.ids.forEach((id,j)=>{
        if(model.rings.some(r=>(r.map.get(id)??[]).some(matcher.matchItem))){
          matchedSlots.add(j);
          matchedSectors.add(model.slotSector[j]);
        }
      });
      if(state.file){
        model.sectors.forEach(sec=>{if(sec.key===state.file)matchedSectors.add(sec.index);});
      }
      host.querySelectorAll('#turn-rings [data-case]').forEach(el=>{
        el.classList.toggle('is-dimmed',!matchedSlots.has(Number(el.dataset.case)));
      });
      host.querySelectorAll('#turn-rings [data-sector-rim], #turn-rings .ring-track').forEach(el=>{
        el.classList.toggle('is-dimmed',!matchedSectors.has(Number(el.dataset.sector)));
      });
    }
    bindFiles(host);
  }

  function renderTurn(){
    const choices=primaryTurns(),turn=currentTurn(choices),selector=$('turn-choice'),host=$('turn-detail');
    const prevBtn=$('previous-dialogue'),nextBtn=$('next-dialogue');
    const optionsKey=datasetKey+'|'+view.session+'|'+choices.map(t=>t.key+':'+t.runs.length).join('|');
    if(optionsKey!==turnOptionsKey){turnOptionsKey=optionsKey;selector.replaceChildren(new Option(choices.length?'选择轮次':'无对话',''),...choices.map(t=>new Option(optionOf(t),t.key)));}
    selector.value=turn?.key??'';
    if(anchorKey!==turn?.key){anchorKey=turn?.key;host.scrollTop=0;}
    if(!turn){
      if(prevBtn){prevBtn.disabled=true;prevBtn.onclick=null;}
      if(nextBtn){nextBtn.disabled=true;nextBtn.onclick=null;}
      host.innerHTML='<p class="turn-empty-note">当前范围无对话轮次</p>';return;
    }
    const position=choices.indexOf(turn),previous=choices[position-1],next=choices[position+1];
    if(prevBtn){prevBtn.disabled=!previous;prevBtn.onclick=()=>{if(previous)selectTurn(previous.key);};}
    if(nextBtn){nextBtn.disabled=!next;nextBtn.onclick=()=>{if(next)selectTurn(next.key);};}
    const priorTab=host.dataset.shown===turn.key?host.dataset.activeTab:null;
    const priorSelection=host.dataset.shown===turn.key?host.querySelector('.discussion-select')?.value:null;
    host.dataset.shown=turn.key;
    const model=ringModel(turn),dialogue=dialogueOf(turn);
    // Discussions strictly after the previous turn that had edits, and before this turn.
    const priorTurns=[...turnMap.values()]
      .filter(t=>(view.session==='all'||t.session===turn.session)&&turnOrder(t,turn)<0)
      .sort(turnOrder);
    let lastEditIdx=-1;
    for(let i=priorTurns.length-1;i>=0;i--){if(priorTurns[i].hasEdits){lastEditIdx=i;break;}}
    const discussions=priorTurns.slice(lastEditIdx+1).filter(t=>t.kind==='discussion');
    const hasPrompt=!isPlaceholderText(dialogue.prompt),hasReply=!isPlaceholderText(dialogue.answer);
    const activeTab=(priorTab==='prompt'&&hasPrompt)||(priorTab==='reply'&&hasReply)||(priorTab==='discussions'&&discussions.length)?priorTab:
      hasPrompt?'prompt':hasReply?'reply':discussions.length?'discussions':'prompt';
    host.dataset.activeTab=activeTab;
    const metaRight=model.ids.length?model.ids.length+' 测试':turn.hasEdits?'已改 '+turn.changedFiles+' 文件':'无测试';
    let html='<div class="turn-dialogue-box"><div class="turn-tab-bar"><div class="seg-group" role="tablist" aria-label="对话内容">'+
      '<button type="button" role="tab" data-turn-tab="prompt" aria-pressed="'+(activeTab==='prompt')+'"'+(hasPrompt?'':' disabled')+'>提问</button>'+
      '<button type="button" role="tab" data-turn-tab="reply" aria-pressed="'+(activeTab==='reply')+'"'+(hasReply?'':' disabled')+'>回答</button>'+
      '<button type="button" role="tab" data-turn-tab="discussions" aria-pressed="'+(activeTab==='discussions')+'"'+(discussions.length?'':' disabled')+'>讨论 ('+discussions.length+')</button>'+
      '</div><span class="meta-mono" title="'+time(turn.start)+' · '+metaRight+'">'+time(turn.start)+'</span></div>'+
      '<div class="turn-tab-panel" data-turn-panel></div></div>';
    html+=concentricRings(turn);
    if(!turn.runs.length)html+=turn.hasEdits?'<p class="turn-untested" role="note">已修改 '+turn.changedFiles+' 个文件，尚未运行测试</p>':'<p class="turn-empty-note">本轮无修改与测试</p>';
    host.innerHTML=html;
    const panelEl=host.querySelector('[data-turn-panel]');
    const renderTab=(tab)=>{
      host.dataset.activeTab=tab;
      host.querySelectorAll('[data-turn-tab]').forEach(btn=>btn.setAttribute('aria-pressed',String(btn.dataset.turnTab===tab)));
      panelEl.replaceChildren();
      if(tab==='prompt'||tab==='reply'){
        const text=tab==='prompt'?dialogue.prompt:dialogue.answer;
        if(isPlaceholderText(text)){const p=document.createElement('p');p.className='detail-note';p.textContent=tab==='prompt'?'本轮无用户提问记录':'本轮无 Agent 回答记录';panelEl.append(p);return;}
        if(root.AtlasAIAnswer){const rendered=root.AtlasAIAnswer.render(text,{references:false});rendered.classList.add('turn-prose');panelEl.append(rendered);}
        else{const p=document.createElement('p');p.className='turn-prose';p.textContent=text;panelEl.append(p);}
        return;
      }
      if(!discussions.length){const p=document.createElement('p');p.className='detail-note';p.textContent='上一次修改后暂无额外讨论';panelEl.append(p);return;}
      const sel=document.createElement('select');sel.className='ctrl-select discussion-select';sel.setAttribute('aria-label','选择历史讨论');
      discussions.forEach(t=>sel.append(new Option(optionOf(t),t.key)));
      sel.value=discussions.some(t=>t.key===priorSelection)?priorSelection:discussions.at(-1).key;
      const reading=document.createElement('div');reading.className='discussion-reading';
      const drawDisc=()=>{
        const content=dialogueOf(turnMap.get(sel.value));
        reading.replaceChildren();
        for(const [lbl,txt] of [['用户提问',content.prompt],['Agent 回答',content.answer]]){
          const heading=document.createElement('div');heading.className='discussion-label';heading.textContent=lbl;reading.append(heading);
          if(root.AtlasAIAnswer){const r=root.AtlasAIAnswer.render(txt,{references:false});r.classList.add('turn-prose');reading.append(r);}
          else{const p=document.createElement('p');p.textContent=txt;reading.append(p);}
        }
      };
      sel.onchange=drawDisc;
      panelEl.append(sel,reading);
      drawDisc();
    };
    host.querySelectorAll('[data-turn-tab]').forEach(btn=>btn.onclick=()=>renderTab(btn.dataset.turnTab));
    renderTab(activeTab);
    bindRings(host,turn);
  }

  function selectTurn(key){
    const turn=turnMap.get(key);
    if(turn&&!inSession(turn))return;
    if(!turn){view.turn=null;view.cumulative=false;manualTurn=null;view.runIds=[];view.claim=null;view.clock=view.range[1];render();return;}
    stop();manualTurn=key;view.turn=key;view.cumulative=false;
    view.runIds=turn.runs.map(r=>r.id);view.claim=null;view.item=null;view.level=null;view.basis=null;
    view.range=[Math.min(view.range[0],turn.start),Math.max(view.range[1],turn.end)];
    view.clock=turn.end;state.edge=null;state.selected=null;state.run=null;
    render();
  }

  function renderAgent(){
    const host=$('agent-context'),keys=selectedFileKeys(),notice=host.dataset.notice;
    delete host.dataset.notice;host.replaceChildren();
    const hint=document.createElement('span');hint.className='file-selection-hint';
    hint.textContent=notice|| (keys.length?keys.length+' / 5 个文件':'点击文件选择，Ctrl + 点击多选（最多 5 个）');
    if(notice)hint.classList.add('is-limit');host.append(hint);
    for(const key of keys){
      const path=M.files.get(key)?.path||key,chip=document.createElement('button');chip.type='button';
      chip.className='file-chip'+(key===state.file?' is-primary':'');chip.textContent=path.split('/').at(-1)+' ×';
      chip.title=path+'（点击移除）';chip.setAttribute('aria-label','移除 '+path);
      chip.onclick=()=>selectFile(key,{additive:true});host.append(chip);
    }
  }
  function selectionMatcher(){
    if(state.file){
      const targets=selectedFileKeys();
      return {
        active:true,
        matchFile:k=>targets.includes(k),
        matchItem:item=>targets.some(target=>ReviewData.matchesFile(item,target))
      };
    }
    if(state.depthSelection?.kind==='island'){
      const groupKey=state.depthSelection.key;
      return {
        active:true,
        matchFile:k=>M.files.get(k)?.atlasGroup===groupKey,
        matchItem:item=>M.files.get(pathKey(item.file))?.atlasGroup===groupKey||Object.keys(item.targets??{}).some(p=>M.files.get(pathKey(p))?.atlasGroup===groupKey)
      };
    }
    if(state.depthSelection?.kind==='route'){
      let pair=null;
      try{pair=JSON.parse(state.depthSelection.key);}catch{}
      if(Array.isArray(pair)&&pair.length===2){
        const [fromGroup,toGroup]=pair;
        return {
          active:true,
          matchFile:k=>{const g=M.files.get(k)?.atlasGroup;return g===fromGroup||g===toGroup;},
          matchItem:item=>{
            if(M.files.get(pathKey(item.file))?.atlasGroup!==fromGroup)return false;
            const targets=Object.keys(item.targets??{});
            if(toGroup==='unmapped')return !targets.some(p=>M.files.get(pathKey(p))?.side==='product');
            return targets.some(p=>M.files.get(pathKey(p))?.atlasGroup===toGroup);
          }
        };
      }
    }
    return {active:false,matchFile:()=>false,matchItem:()=>false};
  }

  function renderTimeline(){
    const w=Math.max(600,$('timeline').clientWidth-4),left=66,right=14,span=w-left-right,a=view.range[0],b=view.range[1];
    const sessionAll=[...turnMap.values()].filter(t=>view.session==='all'||t.session===view.session);
    const eff=sessionAll.filter(t=>t.kind==='effective');
    const axisTurns=(eff.length?eff:sessionAll).sort((x,y)=>x.start-y.start||x.end-y.end||turnOrder(x,y));
    const segs=[];
    let prevEnd=-Infinity;
    axisTurns.forEach((t,i)=>{
      const s=Math.max(prevEnd,t.start),e=Math.max(s+1,t.end);
      prevEnd=e;
      const num=view.session==='all'&&t.kind==='effective'?t.mergedNumber:t.number;
      segs.push({turn:t,i,s,e,label:'第 '+num+' 轮'});
    });
    const N=segs.length;
    const toU=t=>{
      if(!N)return (t-data.min)/(data.max-data.min||1);
      if(t<=segs[0].s)return 0;
      if(t>=segs[N-1].e)return N;
      for(let i=0;i<N;i++){
        const g=segs[i];
        if(t<=g.e)return i+0.06+0.88*(t-g.s)/(g.e-g.s);
        if(i+1<N&&t<segs[i+1].s)return i+1;
      }
      return N;
    };
    const fromU=u=>{
      if(!N)return data.min+Math.max(0,Math.min(1,u))*(data.max-data.min);
      const clamped=Math.max(0,Math.min(N,u));
      if(clamped>=N)return segs[N-1].e;
      const idx=Math.floor(clamped),frac=Math.max(0,Math.min(1,(clamped-idx-0.06)/0.88));
      return segs[idx].s+frac*(segs[idx].e-segs[idx].s);
    };
    const uMax=N||1,uA=toU(a),uB=Math.max(uA+1e-4,toU(b)),uSpan=uB-uA;
    const scale=t=>left+(toU(t)-uA)/uSpan*span;
    const key=[datasetKey,M.events.length,data.runs.length,w,a,b,view.session,N].join('|');
    if(timelineBase?.key!==key){
      const runs=ReviewData.scoped(data,view);
      let svg='<svg viewBox="0 0 '+w+' 60" role="group" aria-label="按对话轮次均匀分布的测试循环与文件修改时间轴"><defs><clipPath id="timeline-clip"><rect x="'+(left-5)+'" y="0" width="'+(span+10)+'" height="60"/></clipPath></defs>';
      svg+='<g clip-path="url(#timeline-clip)"><rect id="time-turn-band" y="4" height="44" fill="rgba(29,78,216,0.06)" rx="2" visibility="hidden"/><g id="time-selection-bands"></g></g>';
      [16,38].forEach((y,i)=>{svg+='<text x="2" y="'+(y+3.5)+'" class="chart-subtitle">'+['测试循环','文件修改'][i]+'</text><path d="M'+left+' '+y+'H'+(w-right)+'" stroke="#e5e0d5"/>';});
      if(N){
        const visStart=Math.max(0,Math.floor(uA)),visEnd=Math.min(N-1,Math.ceil(uB)-1),visCount=Math.max(1,visEnd-visStart+1);
        const step=Math.max(1,Math.ceil(visCount/8));
        for(let i=visStart;i<=visEnd;i++){
          const x0=left+(i-uA)/uSpan*span,xMid=left+(i+0.5-uA)/uSpan*span;
          if(x0>=left-1&&x0<=w-right+1)svg+='<path d="M'+x0+' 5V48" stroke="#eeeadf"/>';
          if((i-visStart)%step===0||i===visEnd){
            if(xMid>=left&&xMid<=w-right)svg+='<text x="'+xMid+'" y="57" text-anchor="middle" class="chart-subtitle time-turn-tick" data-time-turn="'+E(segs[i].turn.key)+'" style="cursor:pointer"><title>'+E(segs[i].label)+' · '+time(segs[i].turn.start)+'</title>'+E(segs[i].label)+'</text>';
          }
        }
      }else{
        for(let i=0;i<6;i++){const x=left+i/5*span;svg+='<path d="M'+x+' 5V48" stroke="#eeeadf"/><text x="'+x+'" y="57" text-anchor="'+(i===0?'start':i===5?'end':'middle')+'" class="chart-subtitle">'+time(a+(b-a)*i/5)+'</text>';}
      }
      svg+='<g clip-path="url(#timeline-clip)"><g id="time-runs">';
      for(const r of runs){const x=scale(r.time);svg+='<circle class="time-event" role="button" tabindex="0" data-time-run="'+E(r.id)+'" cx="'+x+'" cy="16" r="2.8" fill="#8faac6"><title>'+E(cycleLabel(r.id)??runLabel(r))+' · '+runLabel(r)+' · '+time(r.time)+' · '+r.items.length+' 实例</title></circle>';}
      svg+='</g><g id="time-edits">';
      const editMeta=[];
      for(const e of M.events){
        const t=Date.parse(e.time);if(t<a||t>b||!e.files.length||(view.session!=='all'&&e.session!==view.session))continue;
        const test=e.files.some(f=>TestEvidence.testPath(f.path)),x=scale(t);
        const idx=editMeta.length;
        editMeta.push({keys:e.files.map(f=>pathKey(f.path)),test,turn:turnKey(e)});
        svg+='<path class="time-edit-tick" data-edit-idx="'+idx+'" d="M'+x+' '+(test?31:38)+'v6" stroke="'+(test?'#567da8':'#c85a32')+'" stroke-width="1.2" opacity=".78"><title>'+time(t)+' · '+E(e.files.map(f=>f.path).join(', '))+'</title></path>';
      }
      svg+='</g><path id="time-cursor" stroke="#1d4ed8" stroke-width="1.2" opacity=".65"/></g></svg>';
      const host=$('timeline');host.innerHTML=svg;
      host.onclick=e=>{
        const run=e.target.closest('[data-time-run]'),turnTick=e.target.closest('[data-time-turn]');
        if(run)selectRun(run.dataset.timeRun);else if(turnTick)selectTurn(turnTick.dataset.timeTurn);
      };
      const editNodes=[...host.querySelectorAll('[data-edit-idx]')].map(el=>({el,...editMeta[Number(el.dataset.editIdx)]}));
      timelineBase={key,runs,segs,uA,uSpan,left,span,runNodes:new Map([...host.querySelectorAll('[data-time-run]')].map(el=>[el.dataset.timeRun,el])),editNodes,selected:new Set()};
      const bins=Array(100).fill(0);
      for(const r of data.runs)if(view.session==='all'||r.session===view.session)bins[Math.min(99,Math.max(0,Math.floor(toU(r.time)/uMax*100)))]++;
      const max=Math.max(1,...bins),xa=left+uA/uMax*span,xb=left+uB/uMax*span;
      $('time-overview').innerHTML='<svg viewBox="0 0 '+w+' 22" aria-label="全时段轮次密度与刷选范围"><text x="6" y="14" class="chart-subtitle">概览</text>'+bins.map((n,i)=>'<rect x="'+(left+i*span/100)+'" y="'+(19-n/max*15)+'" width="'+Math.max(.6,span/100-1)+'" height="'+(n/max*15)+'" fill="#cfc9ba"/>').join('')+'<rect x="'+xa+'" y="1" width="'+Math.max(2,xb-xa)+'" height="20" fill="rgba(29,78,216,0.10)" stroke="#88a8f0"/><path d="M'+xa+' 1v20M'+xb+' 1v20" stroke="#1d4ed8" stroke-width="2"/></svg>';
      const overview=$('time-overview');let drag=null;
      const positionU=e=>{const box=overview.getBoundingClientRect(),x=(e.clientX-box.left)/box.width*w;return Math.max(0,Math.min(uMax,(x-left)/span*uMax));};
      overview.onpointerdown=e=>{drag=positionU(e);overview.setPointerCapture(e.pointerId);};
      overview.onpointermove=e=>{if(drag==null)return;const end=positionU(e),lo=Math.min(drag,end),hi=Math.max(drag,end);$('timeline-range').textContent=N?segs[Math.min(N-1,Math.floor(lo))].label+' — '+segs[Math.min(N-1,Math.floor(hi))].label:time(fromU(lo))+' — '+time(fromU(hi));};
      overview.onpointerup=e=>{if(drag==null)return;const start=drag;drag=null;const end=positionU(e);if(Math.abs(end-start)>uMax/200)setRange(fromU(Math.min(start,end)),fromU(Math.max(start,end)));};
      overview.onpointercancel=()=>{drag=null;};overview.ondblclick=()=>setRange(data.min,data.max);
    }
    const base=timelineBase,selected=new Set(view.runIds),matcher=selectionMatcher();
    const band=$('time-turn-band');
    if(band){
      const activeSeg=base.segs?.find(g=>g.turn.key===view.turn);
      if(activeSeg){
        const bx=base.left+(activeSeg.i-base.uA)/base.uSpan*base.span,bw=base.span/base.uSpan;
        band.setAttribute('x',bx);band.setAttribute('width',Math.max(2,bw));band.setAttribute('visibility','visible');
      }else band.setAttribute('visibility','hidden');
    }
    const turnState=new Map();
    for(const r of base.runs){
      const node=base.runNodes.get(r.id);if(!node)continue;
      const isActive=selected.has(r.id);
      if(!matcher.active){
        node.setAttribute('r',isActive?'4.4':'2.8');
        node.setAttribute('fill',isActive?'#1d4ed8':'#8faac6');
        node.setAttribute('opacity','1');
        if(isActive)node.parentNode.append(node);
      }else{
        const matchedItems=r.items.filter(matcher.matchItem);
        const hit=matchedItems.length>0;
        const hasFail=hit&&matchedItems.some(failed);
        const maxLvl=hit?matchedItems.reduce((mx,it)=>Math.max(mx,it.level??-1),-1):-1;
        if(hit){
          const tkey=runTurn(r),st=turnState.get(tkey)??{edited:false,tested:false,failed:false};
          st.tested=true;st.failed||=hasFail;turnState.set(tkey,st);
          node.setAttribute('r',isActive?'4.6':'3.6');
          node.setAttribute('fill',hasFail?'#c8372d':isActive?'#1d4ed8':(maxLvl>=0?depthPalette.colors[maxLvl]:'#567da8'));
          node.setAttribute('opacity','1');
          node.parentNode.append(node);
        }else{
          node.setAttribute('r',isActive?'3.8':'2.4');
          node.setAttribute('fill',isActive?'#1d4ed8':'#8faac6');
          node.setAttribute('opacity',isActive?'0.45':'0.16');
        }
      }
    }
    for(const entry of base.editNodes??[]){
      if(!matcher.active){
        entry.el.setAttribute('stroke',entry.test?'#567da8':'#c85a32');
        entry.el.setAttribute('stroke-width','1.2');
        entry.el.setAttribute('opacity','0.78');
      }else{
        const hit=entry.keys.some(matcher.matchFile);
        if(hit){
          const st=turnState.get(entry.turn)??{edited:false,tested:false,failed:false};
          st.edited=true;turnState.set(entry.turn,st);
          entry.el.setAttribute('stroke','#d97706');
          entry.el.setAttribute('stroke-width','2');
          entry.el.setAttribute('opacity','1');
          entry.el.parentNode.append(entry.el);
        }else{
          entry.el.setAttribute('stroke',entry.test?'#567da8':'#c85a32');
          entry.el.setAttribute('stroke-width','1.2');
          entry.el.setAttribute('opacity','0.14');
        }
      }
    }
    const selBands=$('time-selection-bands');
    if(selBands){
      if(!matcher.active||!base.segs?.length){
        selBands.innerHTML='';
      }else{
        const bw=Math.max(2,base.span/base.uSpan);
        selBands.innerHTML=base.segs.map(seg=>{
          const st=turnState.get(seg.turn.key);
          if(!st)return '';
          const bx=base.left+(seg.i-base.uA)/base.uSpan*base.span;
          const color=st.failed?'#c8372d':st.edited?'#d97706':'#567da8';
          const desc=[st.edited?'有修改':'',st.tested?'有测试':'',st.failed?'含失败':''].filter(Boolean).join(' · ');
          return '<rect class="time-selection-band" data-time-turn="'+E(seg.turn.key)+'" x="'+bx+'" y="45" width="'+bw+'" height="3" rx="1" fill="'+color+'"><title>'+E(seg.label)+' · '+desc+'（点击跳转）</title></rect>';
        }).join('');
      }
    }
    base.selected=selected;
    const cursor=scale(view.clock);$('time-cursor').setAttribute('d','M'+cursor+' 4V48');
    const selectedRun=view.runIds.length===1&&data.runById.get(view.runIds[0]);
    const runTag=selectedRun?(cycleLabels.get(selectedRun.id)?'循环 '+cycleLabels.get(selectedRun.id).index:runLabel(selectedRun))+' · ':'';
    $('timeline-range').textContent=runTag+(N?N+' 轮 · ':'')+base.runs.length+' 运行';
    const rangeZoomed=view.range[0]>data.min+1500||view.range[1]<data.max-1500;
    const allBtn=$('time-all');if(allBtn)allBtn.disabled=!rangeZoomed;
  }

  // All sources enter the same edit ledger. Prefer symbol patches, then structured
  // line metrics, then a write-only record; never count the fallback twice.
  const pathKey=path=>String(path??'').replaceAll('\\','/').toLowerCase();
  const stamp=value=>typeof value==='number'?value:Date.parse(value);
  function normalizeEdits(){
    const source=activeBundle?.symbolEvidence,records=new Map();
    const add=(path,event,raw={})=>{
      const key=pathKey(path),at=stamp(raw.time??raw.at??event?.time);
      if(!key||!Number.isFinite(at)||!M.files.has(key))return;
      const symbols=source?.edits?.[event?.id]?.[key];
      const seenLines=new Set();
      const patches=symbols?.map(([name,lines])=>({name,lines:lines.filter(([number,line])=>{const id=number+'|'+line;if(seenLines.has(id))return false;seenLines.add(id);return true;}),date:time(at)}));
      const lines=patches?.flatMap(p=>p.lines)??[];
      const added=lines.filter(([,line])=>line.startsWith('+')).length;
      const removed=lines.filter(([,line])=>line.startsWith('-')).length;
      const known=lines.length>0||raw.added!=null||raw.removed!=null||raw.deleted!=null;
      const record={key,time:at,session:raw.session??event?.session,turn:raw.turn??(event&&turnKey(event)),
        added:lines.length?added:Math.max(0,Number(raw.added)||0),removed:lines.length?removed:Math.max(0,Number(raw.removed??raw.deleted)||0),known,
        patches:patches??[{name:'文件级 / 未定位符号',lines:[],date:time(at)}]};
      if(!patches)record.patches[0].metrics={added:record.added,removed:record.removed,known};
      const id=key+'|'+at,prior=records.get(id);
      if(!prior||(!prior.known&&known))records.set(id,record);
    };
    for(const event of M.events){
      const paths=new Map();
      for(const file of event.files??[])if(file.role==='edit'||event.type==='fileChange')paths.set(pathKey(file.path),file);
      for(const path of event.editPaths??[])paths.set(pathKey(path),{});
      for(const path of Object.keys(source?.edits?.[event.id]??{}))paths.set(pathKey(path),{});
      for(const [path,raw] of paths)add(path,event,raw);
    }
    for(const [key,file] of M.files)for(const [id,roles] of file.events??[])if(roles.has('edit'))add(key,M.byId.get(id));
    const sources=[activeBundle?.writes,M.writes,data.writes,M.data.writes];
    for(const writes of sources){
      const entries=writes instanceof Map?[...writes]:Array.isArray(writes)?[[null,writes]]:Object.entries(writes??{});
      for(const [turn,rows] of entries)for(const row of Array.isArray(rows)?rows:[]){
        const raw=Array.isArray(row)?{time:row[0],path:row[1],event:row[2],turn}:row;
        const event=M.byId.get(raw.event??raw.event_id)??turnMap.get(raw.turn??turn)?.events.find(e=>stamp(e.time)===stamp(raw.time));
        add(raw.path??raw.file,event,{...raw,turn:raw.turn??turn,session:raw.session??turnMap.get(raw.turn??turn)?.session});
      }
    }
    return [...records.values()].sort((a,b)=>a.time-b.time||a.key.localeCompare(b.key));
  }
  function aggregateEdits(records){
    const result=new Map();
    for(const record of records){
      if(!result.has(record.key))result.set(record.key,{added:0,removed:0,lines:0,events:0,known:true});
      const value=result.get(record.key);value.added+=record.added;value.removed+=record.removed;
      value.lines+=record.added+record.removed;value.events++;value.known&&=record.known;
    }
    return result;
  }
  function editInScope(record){
    if(view.session!=='all'&&record.session!==view.session)return false;
    if(record.time<view.range[0]||record.time>Math.min(view.clock,view.range[1]))return false;
    if(view.turn&&!view.cumulative)return record.turn===view.turn;
    if(!view.turn&&view.runIds.length)return view.runIds.some(id=>{
      const run=data.runById.get(id),turn=run&&turnMap.get(runTurn(run));
      if(!turn||record.turn!==turn.key)return false;
      const i=turn.runs.indexOf(run),previous=turn.runs[i-1];
      return record.time>(previous?.time??-Infinity)&&record.time<=run.time;
    });
    return true;
  }
  const binsOf=rows=>{const bins=[0,0,0,0,0,0];for(const row of rows)bins[row.item.level??5]++;return bins;};
  const uniqueRows=rows=>[...new Map(rows.map(row=>[instanceKeys.get(row.item)??row.run.id+'|'+row.run.items.indexOf(row.item),row])).values()];
  const statusOf=row=>row.edited?(row.tests.length?'verified':'unverified'):'regression';
  function couplingFile(key){
    const file=M.files.get(key),edit=scopeEdits.get(key),tests=(renderScope?.filtered??[]).filter(row=>ReviewData.matchesFile(row.item,key));
    return {key,name:file?.path??key,kind:'file',edited:!!edit,added:edit?.added??0,removed:edit?.removed??0,lines:edit?.lines??0,known:edit?.known??true,tests:uniqueRows(tests)};
  }
  function couplingSymbols(key){
    const profile=symbolScope()(key),groups=new Map();
    const get=name=>{if(!groups.has(name))groups.set(name,{key:name,name,kind:'symbol',edited:false,added:0,removed:0,lines:0,known:true,tests:[],patches:[]});return groups.get(name);};
    for(const name of profile.snapshot??[])get(name);
    for(const [name,changes] of profile.changes??[]){
      const row=get(name);row.edited=true;row.patches=changes;
      for(const change of changes)for(const [,line] of change.lines??[]){if(line[0]==='+')row.added++;else if(line[0]==='-')row.removed++;}
      row.lines=row.added+row.removed;row.known=row.lines>0;
      if(!row.lines&&changes.some(change=>change.metrics)){for(const change of changes){row.added+=change.metrics?.added??0;row.removed+=change.metrics?.removed??0;}row.lines=row.added+row.removed;row.known=changes.every(change=>change.metrics?.known);}
    }
    for(const test of couplingFile(key).tests){
      const links=Object.entries(test.item.targets??{}).filter(([path])=>pathKey(path)===key);
      if(M.files.get(key)?.side==='test')links.push([key,[null,nodeOf(test.item).split('::').slice(1).join('::')||'文件级 / 未定位符号']]);
      for(const [,mapping] of links){
        const name=mapping?.[1]||'文件级 / 未定位符号',matches=[...groups.keys()].filter(n=>n===name||n.split('.').at(-1)===name);
        get(matches.length===1?matches[0]:name).tests.push(test);
      }
    }
    if(scopeEdits.has(key)&&![...groups.values()].some(r=>r.edited)){
      Object.assign(get('文件级 / 未定位符号'),scopeEdits.get(key),{edited:true});
    }
    return [...groups.values()].map(row=>({...row,tests:uniqueRows(row.tests)}));
  }
  function depthStrip(bins){
    return '<span class="coupling-depth" aria-label="'+bins.map((n,i)=>(depthPalette.names[i]??'未知')+': '+n).join(' / ')+'">'+bins.map((n,i)=>n?'<i style="flex-grow:'+n+';background:'+depthPalette.colors[i]+'"></i>':'').join('')+'</span>';
  }
  function extractTestSnippet(text,identity){
    if(!text)return null;
    const rawName=String(identity||'').split('::').at(-1)?.split('[')[0]?.trim();
    if(!rawName)return {startLine:1,text,sliced:false};
    const lines=text.split(/\r?\n/);
    const esc=rawName.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
    const pyRe=new RegExp('^(\\s*)(?:async\\s+)?def\\s+'+esc+'\\s*\\(');
    let start=lines.findIndex(l=>pyRe.test(l));
    if(start<0){
      const jsRe=new RegExp('\\b'+esc+'\\b');
      start=lines.findIndex(l=>jsRe.test(l));
      if(start<0)return {startLine:1,text,sliced:false};
      const from=Math.max(0,start-2),to=Math.min(lines.length,start+45);
      return {startLine:from+1,text:lines.slice(from,to).join('\n'),sliced:true};
    }
    const baseIndent=(lines[start].match(/^(\s*)/)?.[1]??'').length;
    let from=start;
    while(from>0&&/^\s*@/.test(lines[from-1]))from--;
    let end=start+1;
    while(end<lines.length){
      const line=lines[end];
      if(line.trim()!==''){
        const indent=(line.match(/^(\s*)/)?.[1]??'').length;
        if(indent<=baseIndent&&!/^\s*[)\]}]/.test(line))break;
      }
      end++;
    }
    while(end>start+1&&lines[end-1].trim()==='')end--;
    return {startLine:from+1,text:lines.slice(from,end).join('\n'),sliced:true};
  }
  function renderDiffCode(patches){
    const valid=(patches??[]).filter(p=>p.lines?.length);
    if(!valid.length)return '<div class="ev-empty">当前范围暂无此符号的行级代码改动</div>';
    return valid.map(p=>
      (valid.length>1?'<div class="ev-patch-label">'+E(p.date)+'</div>':'')+
      '<div class="code-view">'+p.lines.map(([num,line])=>{
        const cls=line[0]==='+'?' is-added':line[0]==='-'?' is-removed':'';
        return '<div class="code-line'+cls+'"><span class="code-gutter">'+E(num)+'</span><span class="code-text">'+E(line)+'</span></div>';
      }).join('')+'</div>'
    ).join('');
  }
  const DEPTH_KEYWORD_PATTERNS={
    4:/\b(?:playwright|selenium|pyautogui|pywebview|cypress|puppeteer|qtbot)\b|\b(?:page|browser|context|driver|webview|pilot)\.(?:goto|click|locator|get_by_\w+|find_elements?|new_page|newPage|wait_for_selector)\b/g,
    3:/\b(?:sqlite3|psycopg2?|asyncpg|pymysql|sqlalchemy|redis|pymongo|httpx|requests|aiohttp|TestClient|AsyncClient|ThreadingHTTPServer|HTTPServer|create_engine|UnityEngine|Godot|SceneTree|EditorSceneManager|SceneManager|PlayModeTest|UnityTest|RunSimulator|Headless|Sts2Headless)\b|\.(?:start|action|load_save|import_combat_snapshot|restore_combat_snapshot|LoadScene|OpenScene|Instantiate|execute_action|execute_transaction)\b/g,
    2:/\b(?:monkeypatch|MagicMock|AsyncMock|NonCallableMock|PropertyMock|MockTransport|mocker|respx_mock|httpx_mock|requests_mock|httpretty|freezegun|fakeredis|mongomock|CliRunner)\b|\bmock\.patch\b|\bunittest\.mock\b|\b(?:Fake|Stub|Dummy|Mock|Spy)[A-Z_a-z0-9]*\b|\bsubprocess\.(?:Popen|run|check_output|check_call)\b|\bproc\.stdin\b/g,
    1:/\bassert\b|\bpytest\.raises\b|\bself\.assert\w*\b|\bexpect(?=\s*\()|\bAssert\.\w+\b/g,
    0:/\b(?:read_text|read_bytes|readFileSync|ReadAllText|getsource|iter_child_nodes|get_instructions)\b|\bast\.parse\b/g
  };
  const ASSERT_KW_PATTERN=/\bassert\b|\bpytest\.raises\b|\bself\.assert\w*\b|\bexpect(?=\s*\()|\bAssert\.\w+\b/g;
  function highlightCodeLine(line,level){
    const matches=[];
    const collect=(re,isAssert)=>{
      if(!re)return;
      re.lastIndex=0;
      let m;
      while((m=re.exec(line))!==null){
        if(!m[0])break;
        matches.push({start:m.index,end:m.index+m[0].length,text:m[0],isAssert});
      }
    };
    const isComment=/^\s*(?:#|\/\/)/.test(line);
    if(!isComment){
      if(level!=null&&DEPTH_KEYWORD_PATTERNS[level])collect(DEPTH_KEYWORD_PATTERNS[level],level===1);
      if(level!==1)collect(ASSERT_KW_PATTERN,true);
    }
    if(!matches.length)return {html:E(line),hasDepth:false,hasAssert:false,keywords:[]};
    matches.sort((a,b)=>a.start-b.start||(b.end-b.start)-(a.end-a.start));
    const merged=[];
    for(const m of matches){
      if(!merged.length||m.start>=merged.at(-1).end)merged.push(m);
    }
    let out='',pos=0,hasDepth=false,hasAssert=false;
    const keywords=[];
    for(const m of merged){
      if(m.start>pos)out+=E(line.slice(pos,m.start));
      out+='<mark class="code-kw'+(m.isAssert?' is-assert-kw':'')+'">'+E(m.text)+'</mark>';
      if(m.isAssert)hasAssert=true;else hasDepth=true;
      keywords.push(m.text);
      pos=m.end;
    }
    if(pos<line.length)out+=E(line.slice(pos));
    return {html:out,hasDepth,hasAssert,keywords};
  }
  function renderSourceCode(text,startLine=1,{highlightAssert=false,depthLevel=null}={}){
    if(!text)return {html:'<div class="ev-empty">暂无测试源码快照</div>',keywords:[]};
    const lines=text.split(/\r?\n/);
    const found=[];
    const html='<div class="code-view">'+lines.map((line,i)=>{
      const res=highlightAssert?highlightCodeLine(line,depthLevel):{html:E(line),hasDepth:false,hasAssert:false,keywords:[]};
      for(const kw of res.keywords)found.push(kw);
      const cls=res.hasDepth?' is-depth-hit':res.hasAssert?' is-assert':'';
      return '<div class="code-line'+cls+'"><span class="code-gutter">'+(startLine+i)+'</span><span class="code-text">'+res.html+'</span></div>';
    }).join('')+'</div>';
    return {html,keywords:[...new Set(found)]};
  }
  function extractFailureProof(run,item){
    if(!failed(item))return '';
    if(run.check?.proof)return String(run.check.proof).trim();
    if(run.proof)return String(run.proof).trim();
    const ev=run.event?M.byId.get(run.event):null;
    const rawOut=ev?VerificationModel.text(ev.output):'';
    if(rawOut){
      const fnName=String(item.identity||'').split('::').at(-1)?.split('[')[0]?.trim();
      const lines=rawOut.split(/\r?\n/);
      if(fnName){
        const headIdx=lines.findIndex(l=>l.includes('___')&&l.includes(fnName));
        if(headIdx>=0){
          const endIdx=lines.findIndex((l,idx)=>idx>headIdx&&(/^_{5,}\s/.test(l)||/^={5,}\s/.test(l)));
          return lines.slice(headIdx,endIdx>headIdx?Math.min(endIdx,headIdx+24):headIdx+24).join('\n').trim();
        }
        const failIdx=lines.findIndex(l=>l.includes(fnName)&&(/FAILED|ERROR|AssertionError|E\s+assert/i.test(l)));
        if(failIdx>=0){
          const from=Math.max(0,failIdx-2),to=Math.min(lines.length,failIdx+16);
          return lines.slice(from,to).join('\n').trim();
        }
      }
      const fallback=lines.filter(l=>/FAILED|ERROR|AssertionError|^\s*E\s+/.test(l)).slice(0,12).join('\n').trim();
      if(fallback)return fallback;
    }
    const passed=run.reported?.passed,failedCnt=(run.reported?.failed??0)+(run.reported?.error??run.reported?.errors??0);
    const statsText=passed!=null||failedCnt?`运行汇总：${passed??0} passed / ${failedCnt} failed`:'';
    return ['测试结果：'+(resultNames[item.result]??item.result),statsText,'证据来源：'+(tierNames[item.tier]??item.tier)+'（当前数据包未附带完整失败堆栈）'].filter(Boolean).join(' · ');
  }
  function testShortName(item){
    const parts=String(item.identity||'').split('::');
    return parts.length>1?parts.slice(1).join('::'):(item.identity||item.file);
  }
  function collectProductTargetPatches(testEntries){
    const targetKeys=[...new Set((testEntries??[]).flatMap(t=>Object.keys(t?.item?.targets??{}).map(pathKey)).filter(k=>k&&M.files.get(k)?.side==='product'))];
    const editedKeys=targetKeys.filter(k=>scopeEdits.has(k));
    const keys=editedKeys.length?editedKeys:targetKeys;
    const multi=keys.length>1;
    const patches=keys.flatMap(k=>{
      const pName=M.files.get(k)?.path??k;
      return couplingSymbols(k).flatMap(s=>s.patches??[]).filter(p=>p.lines?.length).map(p=>({...p,date:multi?(pName+' · '+(p.date||'')):(pName+(p.date?' · '+p.date:''))}));
    });
    const primaryPath=editedKeys.length?(M.files.get(editedKeys[0])?.path??editedKeys[0]):(keys.length?(M.files.get(keys[0])?.path??keys[0]):null);
    return {patches,primaryPath};
  }
  function openEvidenceModal(filePath,row,initialIndex=null,{isTestSide=false,altPatches=null,leftTitle=null,rightTitle=null}={}){
    const modal=$('evidence-modal');
    if(!modal)return;
    const tests=row.tests??[];
    const failCount=tests.filter(t=>failed(t.item)).length;
    let activeIdx=initialIndex!=null&&initialIndex>=0&&initialIndex<tests.length?initialIndex:
      tests.findIndex(t=>failed(t.item));
    if(activeIdx<0&&tests.length){
      activeIdx=tests.reduce((best,t,i)=>((t.item.level??-1)>(tests[best].item.level??-1)?i:best),0);
    }
    let showFullFile=false;
    const primaryPatches=(row.patches??[]).filter(p=>p.lines?.length);
    const secondaryPatches=(altPatches??[]).filter(p=>p.lines?.length);
    const hasLeftToggle=Boolean(isTestSide&&primaryPatches.length&&secondaryPatches.length);
    let leftMode='primary';
    const diffBadge=row.added||row.removed?'<span class="ev-badge is-edit">+'+row.added+' / -'+row.removed+'</span>':'';
    const failBadge=failCount?'<span class="ev-badge is-fail">'+failCount+' 失败</span>':'';
    const testBadge='<span class="ev-badge">'+tests.length+(isTestSide?' 执行':' 测试')+'</span>';
    const lHeading=leftTitle||(isTestSide?'测试代码改动':'代码改动');
    const rHeading=rightTitle||(isTestSide?'测试源码':'关联测试');
    modal.innerHTML='<div class="ev-modal-head"><div class="ev-modal-title-group"><span class="ev-modal-symbol" title="'+E(row.name)+'">'+E(row.name)+'</span><span class="ev-modal-path" title="'+E(filePath)+'">'+E(filePath)+'</span></div><div class="ev-modal-badges">'+diffBadge+failBadge+testBadge+'</div><button type="button" class="btn" id="ev-modal-close">关闭</button></div>'+
      '<div class="ev-modal-body">'+
        '<section class="ev-pane"><div class="ev-pane-head"><h3 id="ev-left-heading">'+E(lHeading)+'</h3>'+(hasLeftToggle?'<div class="seg-group"><button type="button" data-ev-left="primary" aria-pressed="true">被测改动</button><button type="button" data-ev-left="secondary" aria-pressed="false">测试改动</button></div>':'<span class="meta-mono" id="ev-left-meta">'+(primaryPatches.length?primaryPatches.length+' 次修改':'无改动')+'</span>')+'</div><div class="ev-code-scroll" id="ev-left-code">'+renderDiffCode(primaryPatches)+'</div></section>'+
        '<section class="ev-pane"><div class="ev-pane-head"><h3>'+E(rHeading)+'</h3><button type="button" class="btn btn-sm" id="ev-toggle-full" hidden>查看完整文件</button></div>'+
          (tests.length?'<div class="ev-test-tabs">'+tests.map((t,i)=>{
            const isFail=failed(t.item),dotColor=isFail?'#c8372d':depthPalette.colors[t.item.level??5];
            return '<button type="button" class="ev-test-tab'+(isFail?' is-failed':'')+'" data-ev-tab="'+i+'" aria-pressed="'+(i===activeIdx)+'"><i style="background:'+dotColor+'"></i>'+E(short(testShortName(t.item),28))+'</button>';
          }).join('')+'</div><div class="ev-test-subbar"><span class="ev-test-subbar-info" id="ev-test-info"></span><span class="ev-depth-basis" id="ev-depth-basis" hidden></span></div><div class="ev-fail-proof" id="ev-fail-proof" hidden></div><div class="ev-code-scroll" id="ev-test-code"></div>':'<div class="ev-code-scroll"><div class="ev-empty">当前范围无关联测试</div></div>')+
        '</section></div>';
    modal.querySelector('#ev-modal-close').onclick=()=>modal.close();
    modal.onclick=e=>{if(e.target===modal)modal.close();};
    if(hasLeftToggle){
      modal.querySelectorAll('[data-ev-left]').forEach(btn=>btn.onclick=()=>{
        leftMode=btn.dataset.evLeft;
        modal.querySelectorAll('[data-ev-left]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.evLeft===leftMode)));
        const h=modal.querySelector('#ev-left-heading');if(h)h.textContent=leftMode==='primary'?'被测项目改动':'测试代码改动';
        const c=modal.querySelector('#ev-left-code');if(c)c.innerHTML=renderDiffCode(leftMode==='primary'?primaryPatches:secondaryPatches);
      });
    }
    const renderActiveTest=()=>{
      if(!tests.length)return;
      const {run,item}=tests[activeIdx];
      modal.querySelectorAll('[data-ev-tab]').forEach(btn=>btn.setAttribute('aria-pressed',String(Number(btn.dataset.evTab)===activeIdx)));
      const depthName=depthPalette.names[item.level??5]??'未知';
      const depthColor=depthPalette.colors[item.level??5]??'#dfd9cc';
      const infoText=[cycleLabel(run.id)??runLabel(run),resultNames[item.result]??item.result,item.file].filter(Boolean).join(' · ');
      const infoEl=modal.querySelector('#ev-test-info');if(infoEl){infoEl.textContent=infoText;infoEl.title=item.identity+' · '+infoText;}
      const proofEl=modal.querySelector('#ev-fail-proof');
      if(proofEl){
        const proof=extractFailureProof(run,item);
        proofEl.hidden=!proof;
        proofEl.textContent=proof;
      }
      const source=M.data.testSources?.[item.file]??M.data.testSources?.[pathKey(item.file)];
      const snippet=source?.text?extractTestSnippet(source.text,item.identity):null;
      const toggleBtn=modal.querySelector('#ev-toggle-full');
      if(toggleBtn){
        toggleBtn.hidden=!snippet?.sliced;
        toggleBtn.textContent=showFullFile?'仅看当前测试':'查看完整文件';
      }
      const codeHost=modal.querySelector('#ev-test-code');
      if(codeHost){
        if(!source?.text){codeHost.innerHTML='<div class="ev-empty">暂无测试源码快照</div>';}
        else{
          const rendered=showFullFile||!snippet
            ?renderSourceCode(source.text,1,{highlightAssert:true,depthLevel:item.level})
            :renderSourceCode(snippet.text,snippet.startLine,{highlightAssert:true,depthLevel:item.level});
          codeHost.innerHTML=rendered.html;
        }
      }
      const basisEl=modal.querySelector('#ev-depth-basis');
      if(basisEl){
        basisEl.hidden=false;
        basisEl.innerHTML='<i style="background:'+depthColor+'"></i>'+E(depthName);
        basisEl.title='测试深度：'+depthName;
      }
    };
    modal.querySelectorAll('[data-ev-tab]').forEach(btn=>btn.onclick=()=>{activeIdx=Number(btn.dataset.evTab);showFullFile=false;renderActiveTest();});
    const toggleBtn=modal.querySelector('#ev-toggle-full');
    if(toggleBtn)toggleBtn.onclick=()=>{showFullFile=!showFullFile;renderActiveTest();};
    renderActiveTest();
    if(!modal.open)modal.showModal();
  }
  function symbolEvidenceHTML(row){
    const hasDiff=row.patches?.some(p=>p.lines?.length);
    const tests=row.tests??[];
    return '<div class="evidence-inline-head"><span class="evidence-inline-title" title="'+E(row.name)+'">'+E(row.name)+'</span><button type="button" class="btn btn-sm btn-primary" data-open-modal>放大对照</button></div>'+
      (hasDiff?'<div class="evidence-inline-code">'+renderDiffCode(row.patches)+'</div>':'')+
      (tests.length?'<div class="evidence-test-pills">'+tests.map((test,i)=>{
        const isFail=failed(test.item),dotColor=isFail?'#c8372d':depthPalette.colors[test.item.level??5];
        const meta=(isFail?'失败':depthPalette.names[test.item.level??5]??'未知');
        return '<button type="button" class="evidence-test-pill'+(isFail?' is-failed':'')+'" data-symbol-test="'+i+'" title="'+E(executionLabel(test))+'"><i class="pill-dot" style="background:'+dotColor+'"></i><span class="pill-name">'+E(testShortName(test.item))+'</span><span class="pill-meta">'+meta+'</span></button>';
      }).join('')+'</div>':'<p class="detail-note">无关联测试记录</p>');
  }
  function renderDetail(){
    const island=state.depthSelection?.kind==='island'?M.atlas.byGroup.get(state.depthSelection.key):null;
    let routePair=null;
    if(!state.file&&!island&&state.depthSelection?.kind==='route'){
      try{const p=JSON.parse(state.depthSelection.key);if(Array.isArray(p)&&p.length===2)routePair=p;}catch{}
    }
    const level=state.file?3:(island||routePair)?2:1;
    const isTestFileSel=Boolean(state.file&&M.files.get(state.file)?.side==='test');
    const isTestIslandSel=Boolean(!state.file&&island&&island.side==='test');
    const isTestOrigin=isTestFileSel||isTestIslandSel;
    const isProductFileLevel=level===3&&!isTestOrigin;
    const visible=[...(mapSnapshot?.stats.keys()??[])];
    const fileMissingInTurn=Boolean(state.file&&!mapSnapshot?.stats.has(state.file));
    const routeTests=routePair?uniqueRows((renderScope?.filtered??[]).filter(row=>{
      if(M.files.get(pathKey(row.item.file))?.atlasGroup!==routePair[0])return false;
      const targets=Object.keys(row.item.targets??{});
      if(routePair[1]==='unmapped')return !targets.some(p=>M.files.get(pathKey(p))?.side==='product');
      return targets.some(p=>M.files.get(pathKey(p))?.atlasGroup===routePair[1]);
    })):null;
    const testOriginTests=isTestOrigin?uniqueRows((renderScope?.filtered??[]).filter(row=>{
      const tf=pathKey(row.item.file);
      return isTestFileSel?tf===state.file:M.files.get(tf)?.atlasGroup===island.name;
    })):null;
    const linkedProductKeys=isTestOrigin?(()=>{
      const linked=new Set();
      for(const row of testOriginTests??[]){
        for(const p of Object.keys(row.item.targets??{})){
          const pk=pathKey(p);
          if(M.files.get(pk)?.side==='product')linked.add(pk);
        }
      }
      const sourceKeys=isTestFileSel?[state.file]:visible.filter(k=>M.files.get(k)?.atlasGroup===island.name);
      for(const tk of sourceKeys){
        for(const pk of mapSnapshot?.stats.get(tk)?.targets??[]){
          if(M.files.get(pk)?.side==='product')linked.add(pk);
        }
      }
      return [...linked];
    })():null;
    const scopedTests=routeTests??testOriginTests;
    const keys=isTestOrigin?linkedProductKeys
      :state.file?[state.file]
      :routePair?visible.filter(key=>M.files.get(key)?.side==='product'&&M.files.get(key)?.atlasGroup===routePair[1])
      :visible.filter(key=>!island||M.files.get(key)?.atlasGroup===island.name);
    const couplingFileScoped=key=>{
      if(!scopedTests)return couplingFile(key);
      const file=M.files.get(key),edit=scopeEdits.get(key);
      const matched=scopedTests.filter(row=>ReviewData.matchesFile(row.item,key));
      return {key,name:file?.path??key,kind:'file',edited:!!edit,added:edit?.added??0,removed:edit?.removed??0,lines:edit?.lines??0,known:edit?.known??true,tests:uniqueRows(matched)};
    };
    let rows=isProductFileLevel?(fileMissingInTurn?[]:couplingSymbols(state.file).filter(row=>row.edited||row.tests.length)):keys.map(couplingFileScoped).filter(row=>row.edited||row.tests.length);
    const isTestSide=false;
    const isAddedRisk=row=>row.edited&&!row.tests.length&&(row.added>0||!row.known);
    if(level===1){
      const islands=new Map();
      for(const row of rows){
        const fileMeta=M.files.get(row.key);
        if(fileMeta?.side!=='product')continue;
        const group=fileMeta?.atlasGroup;if(!group||group==='test::cluster::unmapped')continue;
        if(!islands.has(group))islands.set(group,{key:group,name:M.atlas.byGroup.get(group)?.label??group,kind:'island',edited:false,added:0,removed:0,lines:0,known:true,tests:[]});
        const entry=islands.get(group);entry.edited||=row.edited;entry.added+=row.added;entry.removed+=row.removed;entry.lines+=row.lines;entry.known&&=row.known;entry.tests.push(...row.tests);
        entry.risk||=row.edited&&!row.tests.length&&(row.added>0||!row.known);
      }
      rows=[...islands.values()].map(row=>({...row,tests:uniqueRows(row.tests)}));
    }
    const status=row=>row.risk?'unverified':(isAddedRisk(row)?'unverified':(row.edited?'verified':'regression'));
    if(!isProductFileLevel){
      rows.sort((a,b)=>({unverified:0,verified:1,regression:2}[status(a)]-({unverified:0,verified:1,regression:2}[status(b)]))||b.added-a.added||b.lines-a.lines||a.name.localeCompare(b.name));
    }
    const units=isProductFileLevel?rows:keys.filter(key=>M.files.get(key)?.side==='product').map(couplingFileScoped);
    const edited=units.filter(row=>row.edited),verified=edited.filter(row=>row.tests.length),risk=edited.filter(isAddedRisk).length;
    const tests=scopedTests??uniqueRows(keys.flatMap(key=>couplingFile(key).tests)),bins=binsOf(tests);
    const added=edited.reduce((n,row)=>n+row.added,0),removed=edited.reduce((n,row)=>n+row.removed,0);
    const parentGroup=state.file?M.files.get(state.file)?.atlasGroup:null;
    const parentLabel=parentGroup?M.atlas.byGroup.get(parentGroup)?.label??parentGroup:'';
    const routeFromLabel=routePair?M.atlas.byGroup.get(routePair[0])?.label??routePair[0]:'';
    const routeToLabel=routePair?(routePair[1]==='unmapped'?'无目标映射':(M.atlas.byGroup.get(routePair[1])?.label??routePair[1])):'';
    const label=level===3?M.files.get(state.file)?.path:routePair?routeFromLabel+' → '+routeToLabel:island?.label??'';
    $('detail-kind').textContent=routePair?'航道 → 项目':isTestFileSel?'测试文件 → 项目':isTestIslandSel?'测试岛 → 项目':['','总览','单岛','单文件'][level];
    const breadcrumb=level===1?'':routePair
      ?'<div class="coupling-breadcrumb"><button type="button" data-coupling-back>总览</button><span>/</span><button type="button" data-coupling-island="'+E(routePair[0])+'">'+E(short(routeFromLabel,16))+'</button><span>→</span>'+(routePair[1]==='unmapped'?'<strong>无目标映射</strong>':'<button type="button" data-coupling-island="'+E(routePair[1])+'">'+E(short(routeToLabel,16))+'</button>')+'</div>'
      :'<div class="coupling-breadcrumb"><button type="button" data-coupling-back>总览</button><span>/</span>'+(level===3&&parentLabel?'<button type="button" data-coupling-parent>'+E(short(parentLabel,18))+'</button><span>/</span>':'')+'<strong>'+E(label)+'</strong>'+(isTestOrigin?'<span>→</span><span>关联项目</span>':'')+'</div>';
    const compactNum=n=>n>=10000?(n/1000).toFixed(1).replace(/\.0$/,'')+'k':String(n);
    const editSub=added||removed?'+'+compactNum(added)+'/-'+compactNum(removed):'';
    const editTitle=added||removed?'+'+added+' / -'+removed:'';
    const kpiEditLabel=isProductFileLevel?'修改符号':'修改文件';
    const kpiRateLabel='已测率';
    const kpiRiskLabel='未测风险';
    const kpiTestLabel='测试实例';
    let html='<div class="detail coupling-panel" data-coupling-level="'+level+'">'+breadcrumb+
      '<section class="coupling-summary" aria-label="耦合摘要"><div><small>'+kpiEditLabel+'</small><strong>'+edited.length+'</strong>'+(editSub?'<span title="'+editTitle+'">'+editSub+'</span>':'')+'</div><div><small>'+kpiRateLabel+'</small><strong>'+(edited.length?Math.round(100*verified.length/edited.length)+'%':'—')+'</strong>'+(edited.length?'<span>'+verified.length+'/'+edited.length+'</span>':'')+'</div><div class="'+(risk?'is-risk':'')+'"><small>'+kpiRiskLabel+'</small><strong>'+risk+'</strong></div><div><small>'+kpiTestLabel+'</small><strong>'+tests.length+'</strong>'+depthStrip(bins)+'</div></section>';
    const bars=rows,rawTestMax=Math.max(0,...bars.map(row=>row.tests.length)),rawEditMax=Math.max(0,...bars.map(row=>row.lines));
    const testMax=Math.max(20,rawTestMax),editMax=Math.max(60,rawEditMax);
    const barGap=bars.length>24?'1px':bars.length>14?'2px':bars.length>8?'3px':'5px';
    const barDensity=(bars.length>8?' is-dense':'')+(bars.length>20?' is-ultra':'');
    const defaultReadout='↑ '+rawTestMax+' · ↓ '+rawEditMax+' 行';
    if(bars.length){
      html+='<section class="coupling-mirror"><div class="section-head-row"><h3>'+(isTestSide?'执行 ↑ / 修改 ↓':'测试 ↑ / 修改 ↓')+'</h3><span class="mirror-readout" data-mirror-readout>'+defaultReadout+'</span></div><div class="coupling-bars-frame"><div class="coupling-bars'+barDensity+'" style="--bar-count:'+bars.length+';--bar-gap:'+barGap+'">'+bars.map((row,i)=>{
        const shortName=row.name.split('/').at(-1);
        const failCount=row.tests.filter(t=>failed(t.item)).length;
        const passBins=binsOf(row.tests.filter(t=>!failed(t.item)));
        const editDesc=row.lines?'↓+'+row.added+'/-'+row.removed:row.edited?'已改':'↓0';
        const readout=short(shortName,16)+' · ↑'+row.tests.length+(failCount?' ('+failCount+'失败)':'')+' · '+editDesc;
        const tip=E(row.name)+' · 测试 '+row.tests.length+(failCount?' · '+failCount+' 失败':'')+' · +'+row.added+'/-'+row.removed;
        const testBar=row.tests.length?'<span class="bar-hit" role="button" tabindex="0" data-coupling-row="'+i+'" title="'+tip+'" style="height:'+100*row.tests.length/testMax+'%">'+passBins.map((n,d)=>n?'<i style="flex-grow:'+n+';background:'+depthPalette.colors[d]+'"></i>':'').join('')+(failCount?'<i style="flex-grow:'+failCount+';background:#cfc8bc"></i>':'')+'</span>':'';
        const editSegs=row.lines
          ?(row.added?'<i style="flex-grow:'+row.added+';background:#d97706"></i>':'')+(row.removed?'<i style="flex-grow:'+row.removed+';background:#cfc8bc"></i>':'')
          :'<i style="flex-grow:1;background:#d97706"></i>';
        const editBar=(row.lines||row.edited)?'<span class="bar-hit" role="button" tabindex="0" data-coupling-row="'+i+'" title="'+tip+'" style="height:'+(row.lines?100*row.lines/editMax:6)+'%">'+editSegs+'</span>':'';
        return '<div class="coupling-bar" data-bar-idx="'+i+'" data-readout="'+E(readout)+'"><span class="coupling-test-half">'+testBar+'</span><span class="coupling-edit-half">'+editBar+'</span><span class="coupling-bar-name" data-coupling-row="'+i+'" title="'+tip+'">'+E(short(shortName,8))+'</span></div>';
      }).join('')+'</div></div></section>';
    }
    const totalBricks=rows.reduce((sum,row)=>sum+row.tests.length,0);
    const brickDensity=totalBricks>200?' is-micro':totalBricks>80?' is-compact':'';
    const editedTestCache=new Map();
    const isTestEdited=item=>{
      const tFile=pathKey(item?.file);
      if(!tFile||!scopeEdits.has(tFile))return false;
      const fnName=String(item?.identity||'').split('::').at(-1)?.split('[')[0]?.trim()||'';
      const cacheKey=tFile+'|'+fnName;
      if(editedTestCache.has(cacheKey))return editedTestCache.get(cacheKey);
      let res=false;
      const changes=symbolScope()(tFile)?.changes;
      if(changes&&changes.size){
        const named=[...changes.keys()].filter(n=>n&&n!=='文件级 / 未定位符号');
        if(named.length&&fnName){
          res=named.some(n=>n===fnName||n.split('.').at(-1)===fnName);
        }else{
          res=true;
        }
      }else{
        res=true;
      }
      editedTestCache.set(cacheKey,res);
      return res;
    };
    const layerMap=new Map();
    const distinctTurns=new Set();
    rows.forEach((row,i)=>{
      row.tests.forEach((t,ti)=>{
        const cyc=cycleLabels.get(t.run.id);
        const turnObj=cyc?.turn??null;
        if(turnObj)distinctTurns.add(turnObj.key);
        const key=cyc?(cyc.turn.key+'#'+cyc.index):('run:'+t.run.id);
        if(!layerMap.has(key)){
          layerMap.set(key,{
            key,
            turn:turnObj,
            cycleIndex:cyc?.index??null,
            run:t.run,
            order:t.run.time??0,
            byRow:new Map(),
            count:0,
            editedCount:0,
            failCount:0
          });
        }
        const layer=layerMap.get(key);
        if((t.run.time??0)>layer.order)layer.order=t.run.time??0;
        const editedFlag=isTestEdited(t.item);
        const failFlag=failed(t.item);
        layer.count++;
        if(editedFlag)layer.editedCount++;
        if(failFlag)layer.failCount++;
        if(!layer.byRow.has(i))layer.byRow.set(i,[]);
        layer.byRow.get(i).push({t,ti,edited:editedFlag,fail:failFlag});
      });
    });
    const layers=[...layerMap.values()].sort((a,b)=>b.order-a.order||((b.cycleIndex??0)-(a.cycleIndex??0)));
    const multiTurnLayers=distinctTurns.size>1;
    if(isProductFileLevel)html+='<div class="symbol-focus-bar" data-symbol-focus hidden></div>';
    html+='<section class="brick-section"><div class="section-head-row"><h3>测试实例</h3><span class="brick-readout" data-brick-readout>共 '+totalBricks+' 块'+(layers.length>1?' · '+layers.length+' 层':'')+'</span></div>';
    if(totalBricks){
      html+='<div class="brick-wall brick-wall-layered'+brickDensity+'" data-brick-wall>'+layers.map(layer=>{
        const layerTitle=layer.cycleIndex!=null
          ?(multiTurnLayers&&layer.turn?short(titleOf(layer.turn),12)+' · 循环 '+layer.cycleIndex:'循环 '+layer.cycleIndex)
          :runLabel(layer.run);
        const layerMeta=layer.count+' 块'+(layer.editedCount?' · '+layer.editedCount+' 改':'')+(layer.failCount?' · '+layer.failCount+' 败':'');
        const clustersHtml=[...layer.byRow.entries()].map(([i,entries])=>{
          const row=rows[i];
          entries.sort((a,b)=>(b.edited-a.edited)||(a.fail-b.fail)||a.ti-b.ti);
          return '<div class="brick-cluster" data-brick-cluster="'+i+'" title="'+E(row.name)+'">'+entries.map(({t,ti,edited:isEd,fail:isFail})=>{
            const depth=depthPalette.names[t.item.level??5]??'未知';
            const bColor=isFail?'#cfc8bc':depthPalette.colors[t.item.level??5];
            const bReadout=short(testShortName(t.item),20)+' · '+(isFail?'失败':depth)+(isEd?' · 本轮改':'');
            return '<button type="button" class="pytest-brick'+(isFail?' is-failed':'')+(isEd?' is-edited':'')+'" data-brick-sym="'+i+'" data-brick-test="'+ti+'" data-brick-info="'+E(bReadout)+'" style="--brick-color:'+bColor+'" title="'+E(row.name+' ← '+executionLabel(t)+(isEd?' · 本轮修改测试':''))+'" aria-label="'+E(bReadout)+'"></button>';
          }).join('')+'</div>';
        }).join('');
        return '<div class="brick-layer"><div class="brick-layer-head"><span class="brick-layer-title">'+E(layerTitle)+'</span><span class="brick-layer-meta">'+E(layerMeta)+'</span></div><div class="brick-layer-body">'+clustersHtml+'</div></div>';
      }).join('')+'</div>';
    }else{
      const emptyMsg=fileMissingInTurn?'该文件在当前轮次尚未创建，切换后续轮次将继续追踪。':
        island&&!keys.length?'该岛屿在当前轮次暂无活跃文件，切换其他轮次将继续追踪。':
        routePair?'该航道在当前轮次暂无关联测试实例。':'当前范围无测试实例';
      html+='<p class="detail-note">'+emptyMsg+'</p>';
    }
    html+='</section>';
    html+='</div>';$('detail').innerHTML=html;
    const backBtn=$('detail').querySelector('[data-coupling-back]');if(backBtn)backBtn.onclick=()=>{clearDepth();selectFile(null);};
    const parent=$('detail').querySelector('[data-coupling-parent]');if(parent)parent.onclick=()=>selectDepth('island',M.files.get(state.file).atlasGroup);
    $('detail').querySelectorAll('[data-coupling-island]').forEach(btn=>btn.onclick=()=>selectDepth('island',btn.dataset.couplingIsland));
    const readoutEl=$('detail').querySelector('[data-mirror-readout]');
    const barsWrap=$('detail').querySelector('.coupling-bars');
    const barEls=[...$('detail').querySelectorAll('.coupling-bar')];
    const brickWall=$('detail').querySelector('[data-brick-wall]');
    const brickReadout=$('detail').querySelector('[data-brick-readout]');
    const focusHost=$('detail').querySelector('[data-symbol-focus]');
    const defaultBrickText='共 '+totalBricks+' 块'+(layers.length>1?' · '+layers.length+' 层':'');
    let lockedIdx=null;
    const syncHighlight=(hoverIdx=null)=>{
      const active=hoverIdx!=null?hoverIdx:lockedIdx;
      const has=active!=null;
      barsWrap?.classList.toggle('has-focus',has);
      barEls.forEach((b,i)=>{
        b.classList.toggle('is-active',lockedIdx===i);
        b.classList.toggle('is-linked',hoverIdx===i);
      });
      if(brickWall){
        brickWall.classList.toggle('has-focus',has);
        brickWall.querySelectorAll('[data-brick-cluster]').forEach(cl=>{
          cl.classList.toggle('is-highlighted',Number(cl.dataset.brickCluster)===active);
        });
      }
    };
    const openRowModal=(filePath,row,testIdx=null)=>{
      const rowIsTest=isTestSide||(row.kind==='file'&&M.files.get(row.key)?.side==='test');
      if(rowIsTest){
        const ownPatches=row.kind==='file'?couplingSymbols(row.key).flatMap(s=>s.patches??[]).filter(p=>p.lines?.length):(row.patches??[]).filter(p=>p.lines?.length);
        const targetInfo=collectProductTargetPatches(testIdx!=null&&row.tests[testIdx]?[row.tests[testIdx]]:row.tests);
        if(targetInfo.patches.length){
          openEvidenceModal(targetInfo.primaryPath||filePath,{...row,patches:targetInfo.patches},testIdx,{isTestSide:true,altPatches:ownPatches,leftTitle:'被测项目改动',rightTitle:'测试源码'});
          return;
        }
        openEvidenceModal(filePath,{...row,patches:ownPatches},testIdx,{isTestSide:true,leftTitle:'测试代码改动',rightTitle:'测试源码'});
        return;
      }
      if(row.kind==='file'){
        const filePatches=couplingSymbols(row.key).flatMap(s=>s.patches??[]).filter(p=>p.lines?.length);
        openEvidenceModal(row.name,{...row,patches:filePatches},testIdx);
        return;
      }
      openEvidenceModal(filePath,row,testIdx);
    };
    const renderFocusBar=()=>{
      if(!focusHost)return;
      if(lockedIdx==null){focusHost.hidden=true;focusHost.innerHTML='';return;}
      const row=rows[lockedIdx];
      const failCount=row.tests.filter(t=>failed(t.item)).length;
      const metaParts=[row.tests.length+(isTestSide?' 执行':' 测试')];
      if(failCount)metaParts.push(failCount+' 失败');
      if(row.added||row.removed)metaParts.push('+'+row.added+'/-'+row.removed);
      focusHost.hidden=false;
      focusHost.innerHTML='<div class="symbol-focus-info"><span class="symbol-focus-name" title="'+E(row.name)+'">'+E(row.name)+'</span><span class="symbol-focus-meta">'+metaParts.join(' · ')+'</span></div><div class="symbol-focus-actions"><button type="button" class="btn btn-sm btn-primary" data-focus-open>放大对照</button><button type="button" class="btn btn-sm" data-focus-clear aria-label="取消聚焦">×</button></div>';
      focusHost.querySelector('[data-focus-open]').onclick=()=>openRowModal(label,row);
      focusHost.querySelector('[data-focus-clear]').onclick=()=>{lockedIdx=null;renderFocusBar();syncHighlight(null);};
    };
    barEls.forEach((bar,i)=>{
      const show=()=>{if(readoutEl){readoutEl.textContent=bar.dataset.readout;readoutEl.classList.add('is-hover');}syncHighlight(i);};
      const reset=()=>{if(readoutEl){readoutEl.textContent=lockedIdx!=null?barEls[lockedIdx].dataset.readout:defaultReadout;readoutEl.classList.toggle('is-hover',lockedIdx!=null);}syncHighlight(null);};
      const pick=event=>{
        const row=rows[i];
        if(row.kind==='island'){selectDepth('island',row.key);return;}
        if(row.kind==='file'){selectFile(row.key,{additive:Boolean(event?.ctrlKey||event?.metaKey)});return;}
        if(lockedIdx===i){openRowModal(label,row);return;}
        lockedIdx=i;renderFocusBar();syncHighlight(null);
        if(readoutEl){readoutEl.textContent=bar.dataset.readout;readoutEl.classList.add('is-hover');}
      };
      bar.querySelectorAll('.bar-hit,.coupling-bar-name').forEach(hit=>{
        hit.onmouseenter=show;hit.onfocus=show;hit.onmouseleave=reset;hit.onblur=reset;hit.onclick=pick;
      });
    });
    $('detail').querySelectorAll('.pytest-brick').forEach(brick=>{
      const symIdx=Number(brick.dataset.brickSym),testIdx=Number(brick.dataset.brickTest);
      const isFail=brick.classList.contains('is-failed');
      const show=()=>{
        if(brickReadout){brickReadout.textContent=brick.dataset.brickInfo;brickReadout.classList.toggle('is-fail',isFail);brickReadout.classList.toggle('is-hover',!isFail);}
        if(readoutEl&&barEls[symIdx]){readoutEl.textContent=barEls[symIdx].dataset.readout;readoutEl.classList.add('is-hover');}
        syncHighlight(symIdx);
      };
      const reset=()=>{
        if(brickReadout){brickReadout.textContent=defaultBrickText;brickReadout.classList.remove('is-fail','is-hover');}
        if(readoutEl){readoutEl.textContent=lockedIdx!=null?barEls[lockedIdx].dataset.readout:defaultReadout;readoutEl.classList.toggle('is-hover',lockedIdx!=null);}
        syncHighlight(null);
      };
      brick.onmouseenter=show;brick.onfocus=show;brick.onmouseleave=reset;brick.onblur=reset;
      brick.onclick=()=>{
        const row=rows[symIdx];
        if(level===3||row.kind==='file'){openRowModal(label,row,testIdx);return;}
        const t=row.tests[testIdx];
        const targetInfo=collectProductTargetPatches(t?[t]:[]);
        const fallbackKeys=[...new Set([...Object.keys(t?.item.targets??{}).map(pathKey),pathKey(t?.item.file)].filter(k=>k&&M.files.has(k)))];
        const collectedPatches=targetInfo.patches.length?targetInfo.patches:fallbackKeys.flatMap(k=>couplingSymbols(k).flatMap(s=>s.patches??[]).filter(p=>p.lines?.length));
        const primaryPath=targetInfo.primaryPath||(t?.item.file??row.name);
        openEvidenceModal(primaryPath,{...row,patches:collectedPatches},testIdx);
      };
    });
    bindFiles($('detail'));
  }

  function runSummary(r){
    let html='<div class="detail-path">'+runLabel(r)+' · '+time(r.time)+'</div><div class="detail-meta">'+E(r.id)+'</div><div class="inspector-numbers"><div><strong>'+r.items.length+'</strong><span>身份条目</span></div><div><strong>'+r.missing+'</strong><span>仅摘要记录</span></div></div>';
    if(r.label||r.runner)html+='<div class="inspector-section"><h3>'+E(r.label??r.runner)+' · '+E(resultNames[r.status]??r.status??'结果见条目')+'</h3><p class="detail-note">'+(r.unit==='check'?'检查操作；不计为测试用例。':r.granularity==='summary'?'仅有运行汇总，未补造用例身份。':'用例结果来自已保存的输出或采集记录。')+'</p>'+(r.proof?'<pre>'+E(r.proof)+'</pre>':'')+(r.version_basis==='snapshot_candidate'?'<p class="detail-note">源码关联为当前快照候选，历史被测版本未确认。</p>':'')+'</div>';
    if(r.association==='output_and_interval_candidate')html+='<p class="detail-note">插件与命令按一致输出和执行区间合并，调用身份关联为候选。</p>';
    if(r.check){html+='<div class="inspector-section"><h3>'+E(r.check.label)+' · '+E(resultNames[r.check.status]??r.check.status)+'</h3><pre>'+E(r.check.proof)+'</pre></div>';}
    const e=r.event?M.byId.get(r.event):null;if(e)html+='<details><summary>原始输入 / 输出</summary><pre>'+E(VerificationModel.text(e.input))+'\n\n'+E(VerificationModel.text(e.output))+'</pre></details>';
    return html;
  }
  function instanceList(rows){
    const selected=view.item?rows.filter(x=>x.item.identity===view.item):rows;
    let html='<div class="inspector-section"><h3>实例与来源 · '+selected.length+'</h3><div class="evidence-list">';
    for(const {run:r,item:i} of selected.slice(0,60))html+='<button data-open-instance="'+E(i.identity)+'">'+E(i.identity)+'<small>'+runLabel(r)+' · '+E(tierNames[i.tier]??i.tier)+' · '+E(resultNames[i.result]??i.result)+'</small></button>';
    html+='</div>'+(selected.length>60?'<p class="detail-note">显示前 60 条。</p>':'');
    if(view.item&&selected[0])html+=instanceSource(selected[0].item);
    return html+'</div>';
  }
  function instanceSource(item){
    let html='<p class="detail-meta">源码标识 '+E(item.version??'未知')+(item.version_basis==='snapshot_candidate'?' · 快照候选，历史版本未确认':'')+'</p>';
    for(const [target,[line,symbol]] of Object.entries(item.targets)){
      html+='<button type="button" data-pick-file="'+E(target.toLowerCase())+'">'+E(target)+'</button><pre>'+E(symbol)+' · L'+line+'</pre>';
    }
    return html;
  }
  function executionLabel({run,item}){
    if(run.unit==='source')return item.identity+' · 源码引用候选，不证明已执行';
    return item.identity+' · '+(cycleLabel(run.id)??runLabel(run))+' · '+time(run.time)+' · '+(resultNames[item.result]??item.result);
  }

  function symbolScope(){
    const source=activeBundle?.symbolEvidence??(datasetKey==='sts2'?root.STS2_SYMBOL_EVIDENCE:null);
    const cycleScope=!view.turn&&view.runIds.length>0,modified=new Map();
    for(const record of editRecords.filter(editInScope)){
      if(!modified.has(record.key))modified.set(record.key,new Map());
      const changes=modified.get(record.key);
      for(const patch of record.patches){
        if(!changes.has(patch.name))changes.set(patch.name,[]);
        changes.get(patch.name).push(patch);
      }
    }
    const run=cycleScope&&view.runIds.length===1?data.runById.get(view.runIds[0]):null;
    const session=run?.session??(!view.cumulative&&view.turn?turnMap.get(view.turn)?.session:view.session);
    const cutoff=run?Date.parse(run.start):view.clock;
    return path=>{
      const key=path.toLowerCase();
      const snapshot=source?.inventories?.[key]?.findLast(([at,id])=>
        (session==='all'||id==='all'||session===id)&&Date.parse(at)<=cutoff);
      return {snapshot:snapshot?.[2],changes:modified.get(key)};
    };
  }

  function showExecution(host,{run,item}){
    if(run.unit==='source'){
      host.innerHTML='<div class="detail-path">'+E(item.file)+'</div><p class="detail-note">源码引用候选；不证明执行或覆盖。</p>'+instanceSource(item);bindFiles(host);return;
    }
    const source=M.data.testSources?.[item.file]??M.data.testSources?.[pathKey(item.file)];
    host.innerHTML='<div class="detail-path">'+E(item.identity)+'</div><div class="detail-meta">'+
      E([cycleLabel(run.id),runLabel(run),time(run.time),resultNames[item.result]??item.result].filter(Boolean).join(' · '))+
      '</div>'+instanceSource(item)+'<details open><summary>测试源码</summary><pre>'+E(source?.text??'源码缺失')+'</pre></details>';
    bindFiles(host);
    host.scrollIntoView({block:'nearest'});
  }

  async function loadBundle(bundle,{key='sts2',preserveState=false,note=''}={}){
    const generation=++loadGeneration;
    setLoadProgress(88,'解析模型…');
    await nextFrame();await nextFrame();
    if(generation!==loadGeneration)return;
    const wasInitialized=Boolean(M&&data);
    const wasAtLatest=!wasInitialized||(view.clock>=data.max-1500&&!view.turn&&!view.runIds.length&&view.claim==null);
    const wasFullRange=!wasInitialized||(view.range[0]<=data.min+1000&&view.range[1]>=data.max-1500);
    const prevLastTurnKey=wasInitialized&&turnMap?[...turnMap.values()].filter(t=>t.kind==='effective'&&inSession(t)).sort(turnOrder).at(-1)?.key??null:null;
    const prevGroupCount=wasInitialized?M.atlas?.groups?.length??0:0;
    const prev={
      session:view.session,range:[...view.range],clock:view.clock,turn:view.turn,manualTurn,
      runIds:[...view.runIds],claim:view.claim,file:state.file,files:[...selectedFileKeys()],mapMode:state.mapMode,
      mapBox:state.mapBox,depthSelection:state.depthSelection,depthFilter:state.depthFilter
    };

    if(!preserveState)stop();
    activeBundle=bundle;
    datasetKey=key;
    statusNote=note;
    M=VerificationModel.build(bundle.dataset);
    TestEvidence.attach(M);
    M.references=ReferenceAtlas.extract(M);
    M.mapScope=TestEvidence.mapScope(M);
    depthCeiling=TestEvidence.depthCeiling(M.mapScope);
    data=ReviewData.build(M,bundle.pytestDepth??null);
    data.runs=data.runs.filter(runHasTests);
    data.runById=new Map(data.runs.map(r=>[r.id,r]));
    instanceKeys=new WeakMap(data.runs.flatMap(run=>run.items.map((item,index)=>[item,run.id+'|'+index])));
    if(!preserveState)state.evidenceMode=data.runs.some(r=>r.items.some(i=>i.file&&Object.keys(i.targets).length))?'execution':'source';
    evidenceChoice.value=state.evidenceMode;
    if(!Number.isFinite(data.min)){const now=Date.now();data.min=now-1000;data.max=now;}
    if(data.max<=data.min)data.max=data.min+1000;

    setLoadProgress(94,'计算岛屿布局…');
    await nextFrame();await nextFrame();
    if(generation!==loadGeneration)return;
    const clusterLabels=root.TestIslandClusters?.assign(M.mapScope,data);
    M.atlas=ReferenceAtlas.layout(M.mapScope,M.mapScope.references);
    if(clusterLabels)for(const group of M.atlas.groups)group.label=clusterLabels.get(group.name)??group.label;

    chronological=[...M.events].sort((a,b)=>Date.parse(a.time)-Date.parse(b.time)||a.index-b.index);
    eventIndex=new Map(chronological.map((e,i)=>[e.id,i]));
    eventTimes=chronological.map(e=>Date.parse(e.time));
    units=data.mixed?'测试实例／检查条目':data.units?.has('check')?'检查条目':data.unit==='instance'?'测试执行实例':'检查目标条目';

    turnMap=new Map();
    const sessionNumbers=new Map();
    for(const e of chronological){
      const tkey=turnKey(e);
      if(!turnMap.has(tkey)){
        const number=(sessionNumbers.get(e.session)||0)+1;
        sessionNumbers.set(e.session,number);
        turnMap.set(tkey,{key:tkey,number,session:e.session,start:Date.parse(e.time),end:Date.parse(e.time),events:[],runs:[],claims:[]});
      }
      const turn=turnMap.get(tkey);
      turn.events.push(e);turn.end=Math.max(turn.end,Date.parse(e.time));
      if(e.type==='userMessage'&&!turn.promptEvent)turn.promptEvent=e;
    }
    for(const r of data.runs){
      const turn=turnMap.get(runTurn(r));
      if(turn){turn.runs.push(r);turn.end=Math.max(turn.end,r.time);}
    }
    for(const c of data.claims){
      const turn=turnMap.get(c.turn_id);
      if(turn){turn.claims.push(c);turn.end=Math.max(turn.end,c.time);}
    }
    editRecords=normalizeEdits();
    cycleLabels=new Map();
    for(const turn of turnMap.values()){
      const records=editRecords.filter(record=>record.turn===turn.key),paths=new Set(records.map(record=>record.key));
      for(const event of turn.events)if(event.type==='fileChange')for(const file of event.files??[])if(file.path)paths.add(pathKey(file.path));
      turn.changedFiles=paths.size;
      turn.hasEdits=turn.events.some(e=>e.type==='fileChange')||records.length>0;
      turn.kind=turn.hasEdits||turn.runs.length>0?'effective':'discussion';
      turn.runs.sort((a,b)=>Date.parse(a.start)-Date.parse(b.start)||a.time-b.time||String(a.id).localeCompare(String(b.id)));
      turn.cycles=buildTurnCycles(turn,records);
      turn.cycles.forEach(c=>c.runIds.forEach(id=>cycleLabels.set(id,{turn,index:c.index,runIds:c.runIds})));
    }

    [...turnMap.values()].filter(t=>t.kind==='effective').sort(completionOrder).forEach((turn,i)=>{turn.mergedNumber=i+1;});

    rebuildFlatHistory();

    const cleanSessionTitle=s=>{
      const raw=String(s.title??'').replace(/<(environment_context|recommended_plugins|permissions instructions)>[\s\S]*?(?:<\/\1>|$)/gi,'').replace(/<[^>]+>/g,' ').replace(/\s+/g,' ').trim();
      if(raw&&!isPlaceholderText(raw))return raw;
      const firstTurn=[...turnMap.values()].filter(t=>t.session===s.id).sort((a,b)=>a.start-b.start).find(t=>topicOf(t));
      return firstTurn?topicOf(firstTurn):'';
    };
    const sessionEl=$('review-session');
    const canImportChat=datasetKey.startsWith('ws:')&&Boolean(root.TraceAtlasOnline?.importChatDialog);
    sessionEl.innerHTML='<option value="all">全部会话</option>'+[...M.sessions.values()].map(s=>{
      const cleaned=cleanSessionTitle(s);
      const label=M.data.sharedWorkspace&&cleaned?s.code+' · '+short(cleaned,16):s.code;
      return '<option value="'+E(s.id)+'" title="'+E(cleaned||s.code)+'">'+E(label)+'</option>';
    }).join('')+(canImportChat?'<option value="__import_chat__">导入桌面聊天 (.json)…</option>':'');

    turnOptionsKey=null;
    timelineBase=null;
    scopeCache=null;
    depthScope='';

    if(preserveState&&wasInitialized){
      const newLastTurnKey=[...turnMap.values()].filter(t=>t.kind==='effective'&&inSession(t)).sort(turnOrder).at(-1)?.key??null;
      const followLatestTurn=(!prev.manualTurn||prev.manualTurn===prevLastTurnKey)&&newLastTurnKey!==prevLastTurnKey;
      view.session=prev.session!=='all'&&M.sessions.has(prev.session)?prev.session:'all';
      sessionEl.value=view.session;
      state.mapMode=prev.mapMode||'depth-flat';
      state.mapBox=(M.atlas?.groups?.length??0)!==prevGroupCount?null:prev.mapBox;
      state.files=(prev.files??[prev.file]).filter(key=>key&&M.files.has(key)).slice(0,5);state.file=state.files.includes(prev.file)?prev.file:state.files.at(-1)??null;
      state.depthSelection=prev.depthSelection;
      state.depthFilter=prev.depthFilter;
      if(followLatestTurn){
        manualTurn=null;
        view.turn=null;
        view.runIds=[];
        view.claim=null;
        view.range=[data.min,data.max];
        view.clock=data.max;
      }else{
        manualTurn=prev.manualTurn&&turnMap.has(prev.manualTurn)?prev.manualTurn:null;
        view.turn=prev.turn&&turnMap.has(prev.turn)?prev.turn:null;
        view.runIds=view.turn&&!view.cumulative?turnMap.get(view.turn).runs.map(r=>r.id):prev.runIds.filter(id=>data.runById.has(id));
        view.claim=prev.claim!=null&&data.claims.some(c=>c.id===prev.claim)?prev.claim:null;
        if(wasFullRange){
          view.range=[data.min,data.max];
        }else{
          view.range=[Math.max(data.min,prev.range[0]),wasAtLatest?data.max:Math.min(data.max,Math.max(prev.range[1],data.min+1000))];
        }
        view.clock=wasAtLatest?data.max:Math.min(data.max,Math.max(data.min,prev.clock));
      }
    }else{
      manualTurn=null;
      anchorKey=null;
      clearDepth();
      Object.assign(view,{session:'all',range:[data.min,data.max],runIds:[],turn:null,cumulative:false,claim:null,level:null,basis:null,item:null,pin:null,clock:data.max});
      Object.assign(state,{session:'all',file:null,files:[],selected:null,run:null,pin:null,edge:null,mapBox:null,flatBounds:null,mapMode:state.mapMode||'depth-flat'});
      sessionEl.value='all';
      const latestVerified=[...turnMap.values()].filter(t=>t.runs.length).sort(completionOrder).at(-1);
      if(latestVerified){manualTurn=latestVerified.key;view.turn=latestVerified.key;view.runIds=latestVerified.runs.map(r=>r.id);view.clock=latestVerified.end;}
    }

    root.researchWorkspace={key:datasetKey,model:M,data,turns:turnMap,view,state,render,selectRun,selectClaim,selectTurn,selectFile,setRange,ctx,aggregate:active,loadBundle};
    render();
    await nextFrame();
    if(generation===loadGeneration)finishLoadProgress();
  }

  $('turn-choice').onchange=e=>selectTurn(e.target.value);
  $('review-session').onchange=e=>{
    if(e.target.value==='__import_chat__'){
      e.target.value=view.session;
      root.TraceAtlasOnline?.importChatDialog?.();
      return;
    }
    view.session=e.target.value;
    clearDepth();state.file=null;state.files=[];
    setRange(data.min,data.max);
  };
  $('review-reset').onclick=()=>{manualTurn=null;stop();clearDepth();Object.assign(view,{session:'all',range:[data.min,data.max],runIds:[],turn:null,cumulative:false,claim:null,level:null,basis:null,item:null,pin:null,clock:data.max});state.file=null;state.files=[];state.edge=null;state.mapBox=null;$('review-session').value='all';render();};
  $('clear-selection').onclick=()=>{
    stop();
    if(state.file||state.edge||state.depthSelection){clearDepth();state.file=null;state.files=[];state.edge=null;view.item=null;render();return;}
    clearDepth();manualTurn=null;view.turn=null;view.cumulative=false;view.runIds=[];view.claim=null;view.item=null;view.range=[data.min,data.max];view.clock=data.max;state.file=null;state.files=[];state.edge=null;render();
  };
  $('clear-file').onclick=()=>selectFile(null);
  if($('map-fit'))$('map-fit').onclick=()=>{state.mapBox=null;render();};
  ['show-refs','show-types'].forEach(id=>{if($(id))$(id).onchange=render;});
  document.querySelectorAll('[data-map-mode]').forEach(el=>el.onclick=()=>{clearDepth();state.mapMode=el.dataset.mapMode;state.mapBox=null;render();});
  $('map-zoom').onclick=()=>{const zoomed=$('map-zoom').closest('.panel').classList.toggle('is-zoomed');$('map-zoom').textContent=zoomed?'退出':'全屏';render();};
  $('inspector-toggle').onclick=()=>{const collapsed=document.body.classList.toggle('inspector-collapsed');$('inspector-toggle').textContent=collapsed?'展开':'收起';};
  $('time-all').onclick=()=>setRange(data.min,data.max);
  if($('time-previous'))$('time-previous').onclick=()=>{};
  if($('time-next'))$('time-next').onclick=()=>{};

  function playbackTurns(){
    return primaryTurns();
  }
  function showPlaybackTurn(turn){
    manualTurn=turn.key;view.turn=turn.key;view.cumulative=view.playMode==='cumulative';
    view.clock=Math.min(view.range[1],turn.end);
    const scope=ReviewData.scoped(data,view);
    view.runIds=(view.cumulative?scope.filter(r=>r.time<=view.clock):scope.filter(r=>runTurn(r)===turn.key&&r.time<=view.clock)).map(r=>r.id);
    view.claim=null;view.item=null;view.level=null;view.basis=null;
    state.edge=null;state.selected=null;state.run=null;
    render();
  }
  function setPlayMode(mode){
    stop();view.playMode=mode;
    if($('play-mode'))$('play-mode').value=mode;
    document.querySelectorAll('[data-play-mode]').forEach(btn=>btn.setAttribute('aria-pressed',String(btn.dataset.playMode===mode)));
    const turn=turnMap.get(view.turn);
    if(turn)showPlaybackTurn(turn);
  }
  $('play-mode').onchange=e=>setPlayMode(e.target.value);
  document.querySelectorAll('[data-play-mode]').forEach(btn=>btn.onclick=()=>setPlayMode(btn.dataset.playMode));
  $('map-play').onclick=()=>{
    if(playing){stop();return;}
    const turns=playbackTurns();if(!turns.length)return;
    const current=turns.findIndex(t=>t.key===(view.turn||manualTurn));
    let i=current<0||current>=turns.length-1?0:current+1;
    const generation=++playbackGeneration;
    const tick=()=>{
      if(generation!==playbackGeneration)return;
      showPlaybackTurn(turns[i++]);
      if(i<turns.length){$('map-play').textContent='⏸ 暂停';$('map-play').setAttribute('aria-label','暂停播放');$('map-play').setAttribute('aria-pressed','true');playing=setTimeout(tick,1000);}
      else stop();
    };
    tick();
  };
  const fsBtn=$('workspace-fullscreen');
  const syncFullscreenUI=()=>{
    const active=document.body.classList.contains('is-fullscreen-fit');
    if(fsBtn){fsBtn.textContent=active?'退出全屏':'全屏';fsBtn.setAttribute('aria-pressed',String(active));}
    setTimeout(()=>{if(M&&data)renderTimeline();},140);
  };
  if(fsBtn)fsBtn.onclick=()=>{
    const entering=!document.body.classList.contains('is-fullscreen-fit');
    document.body.classList.toggle('is-fullscreen-fit',entering);
    if(entering&&!document.fullscreenElement){document.documentElement.requestFullscreen?.().catch(()=>{});}
    else if(!entering&&document.fullscreenElement){document.exitFullscreen?.().catch(()=>{});}
    syncFullscreenUI();
  };
  document.addEventListener('fullscreenchange',()=>{
    if(!document.fullscreenElement&&document.body.classList.contains('is-fullscreen-fit')){
      document.body.classList.remove('is-fullscreen-fit');
      syncFullscreenUI();
    }
  });
  $('review-help').onclick=()=>$('review-guide').showModal();$('close-help').onclick=()=>$('review-guide').close();
  document.addEventListener('keydown',e=>{if(e.key==='Escape'){stop();const zoomed=document.querySelector('.map-panel.is-zoomed');if(zoomed){zoomed.classList.remove('is-zoomed');$('map-zoom').textContent='全屏';}if(document.body.classList.contains('is-fullscreen-fit')&&!document.fullscreenElement){document.body.classList.remove('is-fullscreen-fit');syncFullscreenUI();}hideTip();}const target=e.target.closest?.('[role=button]');if(target&&['Enter',' '].includes(e.key)){e.preventDefault();target.dispatchEvent(new MouseEvent('click',{bubbles:true}));}});
  let resizeTimer;window.addEventListener('resize',()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>{if(M&&data)renderTimeline();},120);});

  root.TraceAtlasApp={
    loadBundle,setLoadProgress,finishLoadProgress,cancelLoad,
    setStatusNote(note){statusNote=note;updateCountsLabel();}
  };
})(globalThis);
