(async function(root){
  'use strict';
  const $=id=>document.getElementById(id),E=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const params=new URLSearchParams(location.search),dataset=params.get('dataset')||'sts2';
  try{await root.TraceAtlasSource.ready;}catch(error){
    const notice=document.createElement('div');notice.className='integration-fatal';
    const p=document.createElement('p');p.textContent='采集数据读取失败：'+error.message;
    const a=document.createElement('a');a.href='?dataset=sts2';a.textContent='返回历史数据';notice.append(p,a);document.body.append(notice);
    root.TraceAtlasSource.resolveReady();return;
  }
  const M=VerificationModel.build(dataset==='collector'?root.TraceAtlasSource.data:dataset==='sts2'?STS2_DATA:SSZX_DATA);
  TestEvidence.attach(M);M.references=ReferenceAtlas.extract(M);M.mapScope=TestEvidence.mapScope(M);
  const depthCeiling=TestEvidence.depthCeiling(M.mapScope),data=ReviewData.build(M,dataset==='sts2'?PYTEST_DEPTH:null);
  const islandFlow=root.IslandFlow;
  const clusterLabels=root.TestIslandClusters?.assign(M.mapScope,data);
  if(!islandFlow){
    M.atlas=ReferenceAtlas.layout(M.mapScope,M.mapScope.references);
    if(clusterLabels)for(const group of M.atlas.groups)group.label=clusterLabels.get(group.name)??group.label;
  }
  const depthPalette=islandFlow??root.TestMapView;
  const depthPanel=$('depth-inspector');
  if(dataset==='collector')depthPalette.names[3]='D3 外部系统';
  islandFlow?.prepare(M,data);
  const chronological=[...M.events].sort((a,b)=>Date.parse(a.time)-Date.parse(b.time)||a.index-b.index),eventIndex=new Map(chronological.map((e,i)=>[e.id,i]));
  const flatModeButton=document.querySelector('[data-map-mode="depth-flat"]');
  const state={session:'all',kind:'all',file:null,selected:null,run:null,pin:null,edge:null,mapBox:null,
    mapMode:flatModeButton&&data.unit==='instance'?'depth-flat':'structure'};
  const view={session:'all',range:[data.min,data.max],runIds:[],turn:null,cumulative:false,playMode:'turn',claim:null,level:null,basis:null,item:null,pin:null,clock:data.max};
  const tierNames={collector_observed:'采集器逐实例观测',command_or_output:'命令／输出定位',source_inferred:'历史源码推断',fixture_and_summary:'临时目录与摘要推断',nearby_version_only:'邻近版本候选',failed:'输出记录失败',error:'输出记录错误'};
  const resultNames={xfailed:'预期失败（XFAIL）',xpassed:'意外通过（XPASS）',pass:'通过',fail:'失败',error:'错误',unknown:'逐项结果未确认',pending:'进行中',skipped:'跳过',mixed:'部分通过',blocked:'启动受阻'};
  let mapSnapshot=null,renderScope=null,depthComposition=null,depthScope='',playing=null,playbackGeneration=0;
  const dateFormatter=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}),timeCache=new Map();
  const time=t=>{const key=+new Date(t);if(!timeCache.has(key)){if(timeCache.size>=6000)timeCache.clear();timeCache.set(key,dateFormatter.format(key));}return timeCache.get(key);};
  const short=(s,n=30)=>s.length>n?s.slice(0,n-1)+'…':s;
  const runLabel=r=>'R'+String(r.order).padStart(3,'0');
  const units=data.unit==='instance'?'测试执行实例':'检查目标条目';
  const eventTimes=chronological.map(e=>Date.parse(e.time));
  function info(){let lo=0,hi=eventTimes.length;while(lo<hi){const mid=(lo+hi)>>>1;if(eventTimes[mid]<=view.clock)lo=mid+1;else hi=mid;}const index=lo-1;return {index,event:{time:new Date(view.clock).toISOString()},seq:chronological,cursor:index,label:time(view.clock)};}
  function ctx(){return {M,state,render,selectFile,selectDepth,stopMapPlayback:stop,mapCutoffInfo:info,eventIndex,depthCeiling,mapCutoff:()=>info().index,mapDate:()=>time(view.clock),chronological};}
  function stop(){if(playing)clearTimeout(playing);playing=null;playbackGeneration++;$('map-play').textContent='▷';$('map-play').setAttribute('aria-label','开始播放');$('map-play').setAttribute('aria-pressed','false');}
  root.PytestDepth={update(context){
    if(data.unit!=='instance')return null;
    mapSnapshot=ReviewData.mapStats(data,view,context,renderScope);return mapSnapshot;
  }};
  function clearDepth(){state.depthSelection=null;state.depthFilter=null;}
  function showDepthPanel(){
    document.body.classList.remove('inspector-collapsed');
    document.querySelector('.map-panel.is-zoomed')?.classList.remove('is-zoomed');
  }
  function selectFile(key){
    stop();islandFlow?.clear();clearDepth();state.file=key;state.edge=null;view.item=null;state.selected=null;
    if(key&&state.mapMode==='depth-flat')showDepthPanel();
    render();
  }
  function selectDepth(kind,key){
    stop();state.file=null;state.edge=null;view.item=null;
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
    view.turn=null;view.cumulative=false;
    manualTurn=null;stop();const r=data.runById.get(id);if(!r)return;
    if(r.time<view.range[0]||r.time>view.range[1])view.range=[Math.min(view.range[0],r.time),Math.max(view.range[1],r.time)];
    view.runIds=[id];if(!keepClaim)view.claim=null;view.clock=r.time;view.item=null;state.file=null;state.edge=null;state.selected=r.event;render();
  }
  function selectClaim(id){
    view.turn=null;view.cumulative=false;
    manualTurn=null;stop();const c=data.claims.find(c=>c.id===Number(id));if(!c)return;
    view.claim=c.id;view.runIds=c.candidates.filter(id=>data.runById.get(id)?.time<=c.time&&ReviewData.inRange(data.runById.get(id),view));
    view.clock=c.time;view.item=null;state.file=null;state.edge=null;render();
  }
  function setRange(a,b){view.turn=null;view.cumulative=false;manualTurn=null;stop();view.range=[Math.max(data.min,Math.min(a,b)),Math.min(data.max,Math.max(a,b))];if(view.range[1]-view.range[0]<1000)view.range[1]=Math.min(data.max,view.range[0]+1000);manualTurn=null;view.runIds=[];view.claim=null;view.clock=view.range[1];view.item=null;state.file=null;state.edge=null;render();}
  function active(){
    return ReviewData.aggregate(data,view,state.file);
  }
  function bindFiles(host){host.querySelectorAll('[data-pick-file]').forEach(el=>el.onclick=()=>selectFile(el.dataset.pickFile));}
  function hideTip(){$('chart-tooltip').hidden=true;}
  function render(){
    state.session=view.session;mapSnapshot=null;renderScope=null;
    const scopeKey=[view.session,...view.range,view.turn,view.claim,...view.runIds].join('|');
    if(depthScope!==scopeKey){depthScope=scopeKey;clearDepth();}
    $('scope-label').textContent=view.runIds.length===1?runLabel(data.runById.get(view.runIds[0]))+' · '+time(view.clock):view.claim!=null?'声明 C'+String(view.claim+1).padStart(3,'0')+' · '+view.runIds.length+' 个运行候选':time(view.range[0])+' — '+time(view.range[1]);
    $('selection-label').textContent=state.file?M.files.get(state.file)?.path??state.file:view.item?view.item:'';
    $('clear-selection').hidden=!state.file&&!state.edge&&!state.depthSelection&&!view.runIds.length&&view.claim==null&&!view.item&&!islandFlow?.hasSelection();
    $('unit-label').textContent='单位：'+units+(view.runIds.length?' · 当前运行':' · 当前时段');
    if(view.turn){
      const turn=turnMap.get(view.turn);
      $('scope-label').textContent=M.sessions.get(turn.session).code+(turn.unassigned?' · 未关联轮次':' · 第 '+turn.number+' 轮')+' · '+view.runIds.length+' 次运行';
      $('unit-label').textContent='单位：'+units+' · 当前对话轮次';
      $('clear-selection').hidden=false;
    }
    if(view.cumulative){$('scope-label').textContent='累积 · '+time(view.range[0])+' — '+time(view.clock)+' · '+view.runIds.length+' 次运行';$('unit-label').textContent='单位：'+units+' · 截至当前轮';}
    const agg=active();renderScope=state.file?ReviewData.aggregate(data,view):agg;renderTurn();renderAgent();renderTimeline();
    depthComposition=AtlasViewsRender();
    if(depthPanel)root.MapDepthFlow.showComposition(depthPanel,depthComposition,depthPalette.colors,depthPalette.names,E,filterDepth,()=>selectFile(null));
    renderDetail(agg);
    document.dispatchEvent(new CustomEvent('atlas-selection-change'));
  }
  function AtlasViewsRender(){
    const context=ctx();
    if(islandFlow){
      mapSnapshot=ReviewData.mapStats(data,view,context,renderScope);
      islandFlow.render(context,data,view,mapSnapshot);
      return;
    }
    const composition=TestMapView.render(context);
    const metrics={depth:'柱高：实例深度和（辅助量）','depth-flat':'面积：当前范围内的相对实例数（0.75 次幂） · 颜色：深度 · 流带：执行权重',count:'数字：关联实例次数'};
    $('map-metric-caption').textContent=data.unit==='instance'?(view.cumulative?'累积至当前轮 · '+view.runIds.length+' 次运行':view.turn?'当前轮次 · '+view.runIds.length+' 次运行':view.runIds.length?'当前运行':'当前时段')+' · '+(metrics[state.mapMode]??'颜色：源码层级'):'源码引用 · 不代表执行覆盖';
    return composition;
  }
  const turnMap=new Map(), sessionNumbers=new Map();
  const turnKey=e=>e.turn||e.id.split(':')[0];
  for(const e of chronological){
    const key=turnKey(e);
    if(!turnMap.has(key)){
      const number=(sessionNumbers.get(e.session)||0)+1;
      sessionNumbers.set(e.session,number);
      turnMap.set(key,{key,number,unassigned:e.unassignedTurn,session:e.session,start:Date.parse(e.time),end:Date.parse(e.time),events:[],runs:[],claims:[]});
    }
    const turn=turnMap.get(key);
    turn.events.push(e);turn.end=Math.max(turn.end,Date.parse(e.time));
    if(e.type==='userMessage'&&!turn.promptEvent)turn.promptEvent=e;
  }
  const runTurn=r=>r.event?turnKey(M.byId.get(r.event)):r.turn;
  for(const r of data.runs){
    const turn=turnMap.get(runTurn(r));
    if(turn){turn.runs.push(r);turn.end=Math.max(turn.end,r.time);}
  }
  for(const c of data.claims){
    const turn=turnMap.get(c.turn_id);
    if(turn){turn.claims.push(c);turn.end=Math.max(turn.end,c.time);}
  }
  const cycleLabels=new Map();
  for(const turn of turnMap.values()){
    turn.runs.sort((a,b)=>Date.parse(a.start)-Date.parse(b.start));
    turn.runs.forEach((r,i)=>cycleLabels.set(r.id,M.sessions.get(turn.session).code+(turn.unassigned?' · 未关联轮次':' · 第 '+turn.number+' 轮')+' · 循环 '+(i+1)));
  }
  let manualTurn=null;
  function promptOf(turn){
    const e=turn.promptEvent;
    const input=VerificationModel.text(e?.input).replace(/<(environment_context|recommended_plugins|permissions instructions)>[\s\S]*?<\/\1>/gi,'').trim();
    if(input)return input;
    if(e?.input||!e?.summary||e.summary==='轮次开始')return '未记录用户提问正文';
    return e.summary;
  }
  function summaryOf(turn,run){
    const counts=Object.entries(run.reported??{});
    if(counts.length)return counts.map(([status,n])=>n+' '+status).join(', ');
    const commands=turn.events.filter(e=>e.type==='commandExecution'&&(run.event?e.id===run.event:Date.parse(e.time)===Date.parse(run.start)));
    if(commands.length!==1)return '';
    const lines=VerificationModel.text(commands[0].output).split(/\r?\n/);
    const summaries=lines.filter(s=>/^\s*=*\s*\d+\s+(passed|failed|skipped|errors?|warnings?|xfailed|xpassed)\b/i.test(s)&&/\bin\s+[\d.]+s\b/.test(s));
    return summaries.map(s=>s.trim().replace(/^=+\s*|\s*=+$/g,'')).join(' · ');
  }
  const histories=new Map();
  for(const t of turnMap.values()){
    if(!histories.has(t.session))histories.set(t.session,[]);
    histories.get(t.session).push(t);
  }
  let anchorKey=null,turnOptionsKey=null;
  function cycleButton(turn,r,index,paths){
    const counts=[0,0,0,0,0,r.missing];
    for(const item of r.items)counts[item.level??5]++;
    const {colors,names}=depthPalette;
    const total=counts.reduce((sum,n)=>sum+n,0),segments=[],description=[];
    let angle=0;
    counts.forEach((n,i)=>{
      if(!n)return;
      const end=angle+n/total*360;
      segments.push(colors[i]+' '+angle+'deg '+end+'deg');
      description.push(names[i]+' '+n+' 项');
      angle=end;
    });
    const outcome=summaryOf(turn,r)||resultNames[r.check?.status]||'结果未记录';
    const details=['循环 '+(index+1),runLabel(r),outcome,...description,...paths].join(' · ');
    const fill=segments.length===1?colors[counts.findIndex(n=>n>0)]:'conic-gradient('+segments.join(',')+')';
    const background=total?'background:'+fill:'';
    return '<button class="cycle-card" data-turn-run="'+E(r.id)+'" aria-label="'+E(details)+'" aria-pressed="'+view.runIds.includes(r.id)+'" title="'+E(details)+'"><small>循环 '+(index+1)+'</small><i class="cycle-pie" style="'+background+'"></i><span>'+E(outcome)+'</span><b class="dense-result">'+E(r.reported?.passed??'–')+'</b></button>';
  }
  function fitCycles(grid){
    const n=grid.childElementCount,w=grid.clientWidth,h=grid.clientHeight;
    let best=-Infinity,cols=1,dense=false;
    for(let c=1;c<=n;c++){
      const rows=Math.ceil(n/c),width=(w-3*(c-1))/c,height=(h-3*(rows-1))/rows;
      const compact=height<48||width<57;
      const score=compact?Math.min(width-22,height-4,26)-16:Math.min(width-6,height-32,64);
      if(score>best){best=score;cols=c;dense=compact;}
    }
    grid.classList.toggle('dense',dense);
    grid.style.gridTemplateColumns='repeat('+cols+',minmax(0,1fr))';
    grid.style.gridTemplateRows='repeat('+Math.ceil(n/cols)+',minmax(0,1fr))';
    grid.style.setProperty('--pie',Math.max(6,best+(dense?16:0))+'px');
  }
  const gridObserver=new ResizeObserver(entries=>entries.forEach(({target})=>fitCycles(target)));
  function renderTurn(){
    const claim=data.claims.find(c=>c.id===view.claim),run=data.runById.get(view.runIds[0]);
    const focused=claim?.turn_id||(run&&runTurn(run));
    const choices=[...turnMap.values()].filter(t=>(view.session==='all'||t.session===view.session)&&t.start<=view.range[1]&&t.end>=view.range[0]);
    const turn=turnMap.get(manualTurn||focused)||choices[0];
    const selector=$('turn-choice'),host=$('turn-detail');
    const title=t=>M.sessions.get(t.session).code+(t.unassigned?' · 未关联轮次':' · 第 '+t.number+' 轮');
    const options=turn&&!choices.some(t=>t.key===turn.key)?[...choices,turn].sort((a,b)=>a.start-b.start):choices;
    const optionsKey=options.map(t=>t.key).join('|');
    if(optionsKey!==turnOptionsKey){turnOptionsKey=optionsKey;selector.replaceChildren(new Option(options.length?'选择对话轮次':'当前范围无对话',''),...options.map(t=>new Option(title(t)+' · '+time(t.start),t.key)));}
    selector.value=turn?.key??'';
    if(anchorKey!==turn?.key){anchorKey=turn?.key;host.scrollTop=0;}
    if(!turn){gridObserver.disconnect();host.textContent='当前范围没有对话轮次。';return;}
    const shown=turn,list=histories.get(turn.session),position=list.indexOf(turn);
    const previous=list[position-1],next=list[position+1];
    const record=dataset==='sts2'?root.REVIEW_DIALOGUES[shown.key]:null;
    const reply=record?.reply||shown.events.filter(e=>e.type==='agentMessage').map(e=>VerificationModel.text(e.output)||e.summary).filter(Boolean).join('\n\n');
    gridObserver.disconnect();
    const savedSections=TurnContent.capture(host,shown.key);
    const openSections=new Set(host.dataset.shown===shown.key?
      [...host.querySelectorAll('.turn-disclosure[open]')].map(section=>section.id):[]);
    host.dataset.shown=shown.key;
    let html='<div class="turn-nav"><span>'+E(title(shown))+' · '+time(shown.start)+'</span><button id="previous-dialogue" '+(previous?'':'disabled')+'>上一轮</button><button id="next-dialogue" '+(next?'':'disabled')+'>下一轮</button></div>';
    const prompt=record?.prompt||promptOf(shown);
    const answer=(reply&&record&&!record.explicitFinal?'最后一条可见回复\n':'')+(reply||'未记录回复正文');
    for(const [id,label,content] of [['turn-prompt','用户提问',prompt],['turn-reply','Agent 回答',answer]]){
      html+='<details class="turn-disclosure" id="'+id+'"'+(openSections.has(id)?' open':'')+'><summary>'+label+'</summary></details>';
    }
    {
      const runs=turn.runs;
      html+='<h3>修改与测试循环</h3>';
      if(runs.length){
        const edits=turn.events.filter(e=>e.type==='fileChange').flatMap(e=>e.editPaths.map(path=>[e.time,path]));
        if(dataset==='sts2')edits.push(...(root.REVIEW_WRITES[turn.key]??[]));
        edits.sort((a,b)=>Date.parse(a[0])-Date.parse(b[0]));
        let cursor=0;
        html+='<div class="cycle-legend">'+depthPalette.names.map((label,i)=>'<span title="'+label+'"><i style="background:'+depthPalette.colors[i]+'"></i>'+label.split(' ')[0]+'</span>').join('')+'</div><div class="cycle-grid">';
        runs.forEach((r,i)=>{
          const paths=new Set();
          while(cursor<edits.length&&Date.parse(edits[cursor][0])<=Date.parse(r.start))paths.add(edits[cursor++][1]);
          html+=cycleButton(turn,r,i,paths);
        });
        html+='</div>';
      }else html+='<p>本轮未定位到对应运行。</p>';
    }
    host.innerHTML=html;
    TurnContent.mount(host,[['turn-prompt','用户提问',prompt],['turn-reply','Agent 回答',answer]],savedSections);
    const grid=host.querySelector('.cycle-grid');
    if(grid){fitCycles(grid);gridObserver.observe(grid);}
    $('previous-dialogue').onclick=()=>{if(previous)selectTurn(previous.key);};
    $('next-dialogue').onclick=()=>{if(next)selectTurn(next.key);};
    host.querySelectorAll('[data-turn-run]').forEach(b=>b.onclick=()=>selectRun(b.dataset.turnRun));
  }
  function selectTurn(key){
    const turn=turnMap.get(key);
    if(!turn){view.turn=null;view.cumulative=false;manualTurn=null;view.runIds=[];view.claim=null;view.clock=view.range[1];render();return;}
    stop();manualTurn=key;view.turn=key;view.cumulative=false;
    view.runIds=turn.runs.map(r=>r.id);view.claim=null;view.item=null;view.level=null;view.basis=null;
    view.range=[Math.min(view.range[0],turn.start),Math.max(view.range[1],turn.end)];
    view.clock=turn.end;state.file=null;state.edge=null;state.selected=null;state.run=null;
    render();
  }
  $('turn-choice').onchange=e=>selectTurn(e.target.value);
  function renderAgent(){
    const host=$('agent-context');
    if(!state.file){host.textContent='未选择文件';return;}
    const chip=document.createElement('button');
    const path=M.files.get(state.file)?.path||state.file;
    chip.className='file-chip';chip.textContent=path+' ×';chip.title='取消选择 '+path;
    chip.onclick=()=>$('clear-file').click();host.replaceChildren(chip);
  }
  // Range/session/width determine the static timeline. Playback changes only its selection layer.
  let timelineBase=null;
  function renderTimeline(){
    const w=Math.max(600,$('timeline').clientWidth-18),left=68,right=16,span=w-left-right,a=view.range[0],b=view.range[1],scale=t=>left+(t-a)/(b-a||1)*span;
    const key=[w,a,b,view.session].join('|');
    if(timelineBase?.key!==key){
      const runs=ReviewData.scoped(data,view),claims=data.claims.filter(c=>ReviewData.inRange(c,view));
      let svg='<svg viewBox="0 0 '+w+' 78" role="group" aria-label="共享时间轴上的声明、执行和修改"><defs><clipPath id="timeline-clip"><rect x="'+left+'" y="0" width="'+span+'" height="78"/></clipPath></defs>';
      [14,36,58].forEach((y,i)=>{svg+='<text x="4" y="'+(y+3)+'" class="chart-subtitle">'+['AI 声明','测试循环','文件修改'][i]+'</text><path d="M'+left+' '+y+'H'+(w-right)+'" stroke="#eef0f5"/>';});
      for(let i=0;i<6;i++){const x=left+i/5*span;svg+='<path d="M'+x+' 6V65" stroke="#f3f4f7"/><text x="'+x+'" y="76" text-anchor="'+(i===0?'start':i===5?'end':'middle')+'" class="chart-subtitle">'+time(a+(b-a)*i/5)+'</text>';}
      svg+='<g clip-path="url(#timeline-clip)"><g id="time-links" pointer-events="none"></g><g id="time-runs">';
      for(const r of runs){const x=scale(r.time);svg+='<circle class="time-event" role="button" tabindex="0" data-time-run="'+E(r.id)+'" cx="'+x+'" cy="36" r="2.3" fill="#a9b5cb"><title>'+E(cycleLabels.get(r.id))+' · '+runLabel(r)+' · '+time(r.time)+' · '+r.items.length+' 个身份条目</title></circle>';}
      svg+='</g>';
      for(const c of claims){const x=scale(c.time);svg+='<path class="time-event" role="button" tabindex="0" data-time-claim="'+c.id+'" d="M'+x+' 9l4 5-4 5-4-5Z" fill="white" stroke="'+(c.candidates.length?'#8f94bc':'#bdad94')+'"><title>C'+(c.id+1)+' · '+c.reported_passes+' passed · '+c.candidates.length+' 个运行候选 · '+E(c.candidates.map(id=>cycleLabels.get(id)).join(' / '))+'\n'+time(c.time)+'</title></path>';}
      for(const e of M.events){const t=Date.parse(e.time);if(t<a||t>b||!e.files.length||(view.session!=='all'&&e.session!==view.session))continue;const test=e.files.some(f=>TestEvidence.testPath(f.path)),x=scale(t);svg+='<path class="time-event" role="button" tabindex="0" data-time-edit="'+E(e.id)+'" d="M'+x+' '+(test?51:58)+'v6" stroke="'+(test?'#b4a5c5':'#a9bdbb')+'" stroke-width="1" opacity=".7"><title>'+time(t)+' · '+E(e.files.map(f=>f.path).join(', '))+'</title></path>';}
      svg+='<path id="time-cursor" stroke="#6578a6" stroke-width="1" opacity=".5"/></g></svg>';
      const host=$('timeline');host.innerHTML=svg;
      host.onclick=e=>{const run=e.target.closest('[data-time-run]'),claim=e.target.closest('[data-time-claim]'),edit=e.target.closest('[data-time-edit]');if(run)selectRun(run.dataset.timeRun);else if(claim)selectClaim(claim.dataset.timeClaim);else if(edit){const row=M.byId.get(edit.dataset.timeEdit);if(row?.editId)document.dispatchEvent(new CustomEvent('atlas-open-evidence',{detail:{family:'edits',id:row.editId}}));else if(row?.editPaths[0])selectFile(row.editPaths[0].toLowerCase());}};
      timelineBase={key,runs,claims,runNodes:new Map([...host.querySelectorAll('[data-time-run]')].map(el=>[el.dataset.timeRun,el])),claimNodes:new Map([...host.querySelectorAll('[data-time-claim]')].map(el=>[Number(el.dataset.timeClaim),el])),selected:new Set(),highlighted:new Set()};
      const fullSpan=data.max-data.min||1,bins=Array(100).fill(0);
      for(const r of data.runs)if(view.session==='all'||r.session===view.session)bins[Math.min(99,Math.floor((r.time-data.min)/fullSpan*100))]++;
      const max=Math.max(1,...bins),xa=left+(a-data.min)/fullSpan*span,xb=left+(b-data.min)/fullSpan*span;
      $('time-overview').innerHTML='<svg viewBox="0 0 '+w+' 20" aria-label="全时段运行密度与刷选范围"><text x="4" y="13" class="chart-subtitle">概览</text>'+bins.map((n,i)=>'<rect x="'+(left+i*span/100)+'" y="'+(17-n/max*14)+'" width="'+Math.max(.5,span/100-1)+'" height="'+(n/max*14)+'" fill="#d7deeb"/>').join('')+'<rect x="'+xa+'" y="1" width="'+Math.max(2,xb-xa)+'" height="17" fill="#7186b51c" stroke="#a6b5d0"/><path d="M'+xa+' 1v17M'+xb+' 1v17" stroke="#6b80b0" stroke-width="2"/></svg>';
      const overview=$('time-overview');let drag=null;
      const position=e=>{const box=overview.getBoundingClientRect(),x=(e.clientX-box.left-9)/(box.width-18)*w;return Math.max(data.min,Math.min(data.max,data.min+(x-left)/span*fullSpan));};
      overview.onpointerdown=e=>{drag=position(e);overview.setPointerCapture(e.pointerId);};
      overview.onpointermove=e=>{if(drag==null)return;const end=position(e);$('timeline-range').textContent=time(Math.min(drag,end))+' — '+time(Math.max(drag,end));};
      overview.onpointerup=e=>{if(drag==null)return;const start=drag;drag=null;const end=position(e);if(Math.abs(end-start)>fullSpan/200)setRange(start,end);};
      overview.onpointercancel=()=>{drag=null;};overview.ondblclick=()=>setRange(data.min,data.max);
    }
    const base=timelineBase,claim=data.claims.find(c=>c.id===view.claim),selected=new Set(view.runIds);
    const linked=claim?[claim]:base.claims.filter(c=>c.candidates.some(id=>selected.has(id))),highlighted=new Set(linked.map(c=>c.id));
    for(const id of new Set([...base.selected,...selected])){
      if(base.selected.has(id)===selected.has(id))continue;
      const node=base.runNodes.get(id);if(!node)continue;const active=selected.has(id);
      node.setAttribute('r',active?'4':'2.3');node.setAttribute('fill',active?'#526ca6':'#a9b5cb');if(active)node.parentNode.append(node);
    }
    for(const id of new Set([...base.highlighted,...highlighted]))if(base.highlighted.has(id)!==highlighted.has(id))base.claimNodes.get(id)?.setAttribute('fill',highlighted.has(id)?'#7c82b8':'white');
    base.selected=selected;base.highlighted=highlighted;
    const selectionKey=[view.claim,...view.runIds].join('|');
    if(base.selectionKey!==selectionKey){
      base.selectionKey=selectionKey;let links='';
      for(const c of linked)for(const id of c.candidates){const r=data.runById.get(id);if(!r||!ReviewData.inRange(r,view)||(!claim&&!selected.has(id)))continue;const x=scale(r.time),xx=scale(c.time);links+='<path d="M'+x+' 36Q'+((x+xx)/2)+' 18 '+xx+' 14" fill="none" stroke="#889bc3" stroke-dasharray="3 2"/>';}
      $('time-links').innerHTML=links;
    }
    const cursor=scale(view.clock);$('time-cursor').setAttribute('d','M'+cursor+' 4V65');
    const selectedRun=view.runIds.length===1&&data.runById.get(view.runIds[0]);
    $('timeline-range').textContent=(selectedRun?cycleLabels.get(selectedRun.id)+' · ':'')+base.runs.length+' 次运行 · '+base.claims.length+' 条声明';
  }
  function renderDetail(agg){
    const claim=data.claims.find(c=>c.id===view.claim),run=view.runIds.length===1?data.runById.get(view.runIds[0]):null;
    let html='<div class="detail">';
    $('detail-kind').textContent=state.file?'文件':view.cumulative?'累积播放':view.turn?'对话轮次':claim?'声明':run?'运行':'';
    if(islandFlow?.hasSelection())html+=islandFlow.detail();
    if(depthComposition?.depth!=null){
      html+='<div class="depth-evidence-title">'+E(depthPalette.names[depthComposition.depth])+' · '+depthComposition.evidence.length+' 条执行</div>';
      html+=instanceList(depthComposition.evidence);
    }else if(state.file){
      const f=M.files.get(state.file),s=mapSnapshot?.stats.get(state.file);
      html+='<div class="detail-path">'+E(f?.path??state.file)+'</div><div class="detail-meta">'+(f?.side==='test'?'测试文件':'项目文件')+' · 与左侧相同运行范围</div><div class="inspector-numbers"><div><strong>'+agg.filtered.length+'</strong><span>'+units+(dataset==='collector'?'':'（含推断）')+'</span></div><div><strong>'+new Set(agg.filtered.map(r=>r.run.id)).size+'</strong><span>关联运行</span></div></div>';
      if(islandFlow&&s&&data.unit==='instance')html+=islandFlow.fileDepth(s);
      else if(s)html+='<p class="detail-note">源码层级分布：'+s.histogram.map((n,i)=>n?(i===5?'未知':'D'+i)+' × '+n:'').filter(Boolean).join(' · ')+'</p>';
      if(data.unit==='instance')html+='<p class="detail-note">'+(dataset==='collector'?'实例目标来自已记录动态覆盖；执行不等于断言充分。':'关联来自源码调用，不表示动态覆盖。')+'相同测试在不同运行中会重复计数。</p>';
      html+=instanceList(agg.filtered);
      if(data.unit!=='instance'&&f){const d=TestEvidence.depth(f,info(),eventIndex,view.session,M);html+='<div class="inspector-section"><h3>源码层级依据</h3><p class="detail-note">'+E(d.reason)+'</p><pre>'+E(d.hits.join('\n'))+'</pre></div>';}
    }else if(view.turn){
      const turn=turnMap.get(view.turn);
      html+='<div class="detail-path">'+E(M.sessions.get(turn.session).code)+' · 第 '+turn.number+' 轮</div><div class="detail-meta">'+time(turn.start)+' — '+time(turn.end)+'</div><div class="inspector-numbers"><div><strong>'+turn.runs.length+'</strong><span>本轮运行</span></div><div><strong>'+(view.cumulative?turn.runs.reduce((n,r)=>n+r.items.length,0):agg.rows.length)+'</strong><span>'+units+(dataset==='collector'?'':'（含推断）')+'</span></div></div><p class="detail-note">'+(view.cumulative?'地图叠加所选时段起点至当前轮的 '+agg.selected.length+' 次运行（'+agg.rows.length+' 个条目）；相同测试重复运行会累加。下方列出当前轮运行。':'地图汇总本轮全部已记录运行；文件底座显示截至本轮末的可见文件。点左上某个循环，可进一步查看单次运行。')+'</p>';
      if(!turn.runs.length)html+='<p class="detail-note">'+(view.cumulative?'本轮没有定位到测试运行；地图保留此前运行。':'本轮没有定位到测试运行，不使用其他轮次的运行代替。')+'</p>';
      for(const r of turn.runs)html+='<button class="candidate-button" data-turn-detail-run="'+E(r.id)+'">'+E(cycleLabels.get(r.id))+' · '+runLabel(r)+'<br><span class="detail-note">'+r.items.length+' 个身份条目 · 未定位 '+r.missing+'</span></button>';
    }else if(claim){
      html+='<div class="detail-meta">C'+String(claim.id+1).padStart(3,'0')+' · '+time(claim.time)+'</div><h3 class="detail-claim">'+claim.reported_passes+' passed</h3><p class="detail-note">从 AI 回复提取的通过数量；以下关系为候选。</p><div class="inspector-section"><h3>'+claim.relation+' · '+claim.candidates.length+'</h3>';
      if(!claim.candidates.length)html+='<p class="detail-note">未找到可关联候选；不回退为全部运行。</p>';
      for(const id of claim.candidates){const r=data.runById.get(id);html+='<button class="candidate-button" data-candidate="'+E(id)+'" aria-pressed="'+view.runIds.includes(id)+'">'+E(cycleLabels.get(id))+' · '+runLabel(r)+' · '+time(r.time)+'<br><span class="detail-note">'+r.items.length+' 个身份条目 · 未定位 '+r.missing+'</span></button>';}
      html+='</div><div class="inspector-section"><h3>原始定位</h3><p class="detail-path">'+E(claim.source?.source_id??'未提供')+'</p><p class="detail-note">第 '+E(claim.source?.line??'?')+' 行 · '+E(claim.turn_id)+'</p></div>';
      if(run)html+=runSummary(run)+(islandFlow?instanceList(agg.filtered):'');
    }else if(run){html+=runSummary(run)+instanceList(agg.filtered);}
    else if(state.edge?.length){
      const links=mapSnapshot?.activeRefs??TestEvidence.refs(M,info(),eventIndex,view.session);html+='<h3>引用依据</h3>';
      for(const e of links.filter(e=>state.edge.includes(e.id)))html+='<div class="inspector-section"><p class="detail-path">'+E(e.source)+' → '+E(e.target)+'</p>'+e.evidence.map(ev=>'<pre>'+E(ev.excerpt)+'</pre>').join('')+'</div>';
    }else if(!islandFlow?.hasSelection()&&!depthComposition){
      html+='<div class="selection-empty">选择声明、运行或文件<div class="mini-rule"></div><span>◇ 时间轴：声明与执行关系<br>对话轮次详情：修改与测试循环</span></div><div class="inspector-section"><h3>当前数据范围</h3><p class="detail-note">'+agg.scope.length+' 次运行 · '+data.claims.filter(c=>ReviewData.inRange(c,view)).length+' 条声明<br>全部导出记录保留；空白表示未保存执行证据。</p></div>';
    }
    html+='</div>';$('detail').innerHTML=html;
    $('detail').querySelectorAll('[data-candidate]').forEach(el=>el.onclick=()=>selectRun(el.dataset.candidate,true));
    $('detail').querySelectorAll('[data-turn-detail-run]').forEach(el=>el.onclick=()=>selectRun(el.dataset.turnDetailRun));
    $('detail').querySelectorAll('[data-open-instance]').forEach(el=>el.onclick=()=>{view.item=el.dataset.openInstance;render();});
    bindFiles($('detail'));
    islandFlow?.bindDetail($('detail'),agg.filtered,instanceList);
  }
  function runSummary(r){
    let html='<div class="detail-path">'+runLabel(r)+' · '+time(r.time)+'</div><div class="detail-meta">'+E(r.id)+'</div><div class="inspector-numbers"><div><strong>'+r.items.length+'</strong><span>身份条目'+(dataset==='collector'?'':'（含推断）')+'</span></div><div><strong>'+r.missing+'</strong><span>摘要通过身份未定</span></div></div>';
    if(r.check){html+='<div class="inspector-section"><h3>'+E(r.check.label)+' · '+E(resultNames[r.check.status]??r.check.status)+'</h3><pre>'+E(r.check.proof)+'</pre></div>';}
    const e=M.byId.get(r.event);if(e)html+='<details><summary>原始输入 / 输出</summary><pre>'+E(VerificationModel.text(e.input))+'\n\n'+E(VerificationModel.text(e.output))+'</pre></details>';
    return html;
  }
  function instanceList(rows){
    if(islandFlow)return islandFlow.instances(rows,time,runLabel,tierNames,resultNames);
    const selected=view.item?rows.filter(x=>x.item.identity===view.item):rows;
    let html='<div class="inspector-section"><h3>实例与来源 · '+selected.length+'</h3><div class="evidence-list">';
    for(const {run:r,item:i} of selected.slice(0,60))html+='<button data-open-instance="'+E(i.identity)+'">'+E(i.identity)+'<small>'+runLabel(r)+' · '+E(tierNames[i.tier]??i.tier)+' · '+E(resultNames[i.result]??i.result)+'</small></button>';
    html+='</div>'+(selected.length>60?'<p class="detail-note">显示前 60 条。</p>':'');
    if(view.item&&selected[0]){
      const i=selected[0].item;html+='<p class="detail-meta">源码标识 '+E(i.version??'未知')+'</p>';
      for(const [target,[line,symbol]] of Object.entries(i.targets))html+='<button data-pick-file="'+E(target.toLowerCase())+'">'+E(target)+'</button><pre>'+E(symbol)+' · L'+line+'</pre>';
    }
    return html+'</div>';
  }
  $('review-dataset').value=dataset;$('review-dataset').onchange=e=>{const url=new URL(location.href);url.searchParams.set('dataset',e.target.value);location.href=url.href;};
  $('original-link').href=(islandFlow?'index.html':'review.html')+'?dataset='+dataset;

  $('review-session').innerHTML='<option value="all">全部会话</option>'+[...M.sessions.values()].map(s=>'<option value="'+E(s.id)+'">'+s.code+'</option>').join('');
  $('review-session').onchange=e=>{view.session=e.target.value;setRange(data.min,data.max);};
  $('data-counts').textContent=M.events.length.toLocaleString()+' 记录 / '+M.sessions.size+' 会话';
  $('review-reset').onclick=()=>{manualTurn=null;stop();clearDepth();Object.assign(view,{session:'all',range:[data.min,data.max],runIds:[],turn:null,cumulative:false,claim:null,level:null,basis:null,item:null,pin:null,clock:data.max});state.file=null;state.edge=null;state.mapBox=null;islandFlow?.clear();$('review-session').value='all';render();};
  $('clear-selection').onclick=()=>{stop();clearDepth();manualTurn=null;view.turn=null;view.cumulative=false;view.runIds=[];view.claim=null;view.item=null;view.clock=view.range[1];state.file=null;state.edge=null;islandFlow?.clear();render();};
  $('clear-file').onclick=()=>selectFile(null);
  if($('map-fit'))$('map-fit').onclick=()=>{state.mapBox=null;render();};
  ['show-refs','show-types'].forEach(id=>{if($(id))$(id).onchange=render;});
  if(flatModeButton)flatModeButton.hidden=data.unit!=='instance';
  document.querySelectorAll('[data-map-mode]').forEach(el=>el.onclick=()=>{clearDepth();state.mapMode=el.dataset.mapMode;state.mapBox=null;render();});
  $('map-zoom').onclick=()=>{$('map-zoom').closest('.panel').classList.toggle('is-zoomed');render();};
  $('inspector-toggle').onclick=()=>{document.body.classList.toggle('inspector-collapsed');};
  $('time-all').onclick=()=>setRange(data.min,data.max);
  const jump=delta=>{const claims=data.claims.filter(c=>ReviewData.inRange(c,view));const current=claims.findIndex(c=>c.id===view.claim);const i=current<0?(delta>0?0:claims.length-1):current+delta;if(claims[i])selectClaim(claims[i].id);};
  $('time-previous').onclick=()=>jump(-1);$('time-next').onclick=()=>jump(1);
  function playbackTurns(){
    return [...turnMap.values()].filter(t=>(view.session==='all'||t.session===view.session)&&t.start<=view.range[1]&&t.end>=view.range[0]).sort((a,b)=>a.end-b.end||a.start-b.start);
  }
  function showPlaybackTurn(turn){
    manualTurn=turn.key;view.turn=turn.key;view.cumulative=view.playMode==='cumulative';
    view.clock=Math.min(view.range[1],turn.end);
    const scope=ReviewData.scoped(data,view);
    view.runIds=(view.cumulative?scope.filter(r=>r.time<=view.clock):scope.filter(r=>runTurn(r)===turn.key&&r.time<=view.clock)).map(r=>r.id);
    view.claim=null;view.item=null;view.level=null;view.basis=null;
    state.file=null;state.edge=null;state.selected=null;state.run=null;
    render();
  }
  $('play-mode').onchange=e=>{
    stop();view.playMode=e.target.value;
    const turn=turnMap.get(view.turn);
    if(turn)showPlaybackTurn(turn);
  };
  $('map-play').onclick=()=>{
    if(playing){stop();return;}
    const turns=playbackTurns();if(!turns.length)return;
    const current=turns.findIndex(t=>t.key===(view.turn||manualTurn));
    let i=current<0||current>=turns.length-1?0:current+1;
    const generation=++playbackGeneration;
    const tick=()=>{
      if(generation!==playbackGeneration)return;
      showPlaybackTurn(turns[i++]);
      if(i<turns.length){$('map-play').textContent='Ⅱ';$('map-play').setAttribute('aria-label','暂停播放');$('map-play').setAttribute('aria-pressed','true');playing=setTimeout(tick,1000);}
      else stop();
    };
    tick();
  };
  $('review-help').onclick=()=>$('review-guide').showModal();$('close-help').onclick=()=>$('review-guide').close();
  document.addEventListener('keydown',e=>{if(e.key==='Escape'){stop();document.querySelector('.map-panel.is-zoomed')?.classList.remove('is-zoomed');hideTip();}const target=e.target.closest?.('[role=button]');if(target&&['Enter',' '].includes(e.key)){e.preventDefault();target.dispatchEvent(new MouseEvent('click',{bubbles:true}));}});
  let resizeTimer;window.addEventListener('resize',()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>{renderTimeline();},120);});
  root.researchWorkspace={model:M,data,turns:turnMap,view,state,render,selectRun,selectClaim,selectTurn,selectFile,setRange,ctx,aggregate:active};
  render();
  root.TraceAtlasSource.resolveReady();
  document.dispatchEvent(new CustomEvent('atlas-workspace-ready'));
})(globalThis);
