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

  const state={session:'all',kind:'all',file:null,selected:null,run:null,pin:null,edge:null,mapBox:null,mapMode:'depth-flat',evidenceMode:'execution'};
  const evidenceChoice=document.createElement('select');evidenceChoice.id='map-evidence';evidenceChoice.setAttribute('aria-label','文件关联依据');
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
      const fullView={...view,session:'all',range:[data.min,data.max],runIds:[],turn:null,claim:null,clock:data.max};
      const fullCutoff=()=>({index:Math.max(0,chronological.length-1),event:{time:new Date(data.max).toISOString()},seq:chronological,cursor:Math.max(0,chronological.length-1),label:time(data.max)});
      const context={M,eventIndex,mapCutoffInfo:fullCutoff};
      const snapshot=state.evidenceMode==='source'?ReviewData.sourceStats(data,fullView,context):ReviewData.mapStats(data,fullView,context);
      const groups=new Set([...snapshot.stats.values()].filter(entry=>M.data.sharedWorkspace||entry.count>0).map(entry=>entry.file.atlasGroup));
      return {groups,routes:root.MapDepthFlow.prepare(snapshot.aggregate.rows,snapshot.stats).routes};
    })();
  }
  function ctx(){return {M,state,mapSignature:JSON.stringify([datasetKey,activeBundle?.activeSubdir??'',view]),render,selectFile,selectDepth,stopMapPlayback:stop,mapCutoffInfo:info,eventIndex,depthCeiling,mapCutoff:()=>info().index,mapDate:()=>time(view.clock),chronological,flatHistory};}
  function stop(){if(playing)clearTimeout(playing);playing=null;playbackGeneration++;$('map-play').textContent='▷';$('map-play').setAttribute('aria-label','开始播放');$('map-play').setAttribute('aria-pressed','false');}

  root.PytestDepth={update(context){
    if(!data)return null;
    if(!mapSnapshot)mapSnapshot=state.evidenceMode==='source'?ReviewData.sourceStats(data,view,context):ReviewData.mapStats(data,view,context,renderScope);
    return mapSnapshot;
  }};

  function clearDepth(){state.depthSelection=null;state.depthFilter=null;}
  function showDepthPanel(){
    document.body.classList.remove('inspector-collapsed');
    document.querySelector('.map-panel.is-zoomed')?.classList.remove('is-zoomed');
    if(depthPanel?.parentElement.classList.contains('inspector-content'))depthPanel.parentElement.scrollTop=0;
  }
  function selectFile(key){
    stop();root.IslandFlow?.clear();clearDepth();state.file=key;state.edge=null;view.item=null;state.selected=null;
    if(key&&state.mapMode==='depth-flat')showDepthPanel();
    render();
  }
  function selectDepth(kind,key){
    stop();state.file=null;state.edge=null;view.item=null;state.selected=null;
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
    view.runIds=[id];if(!keepClaim)view.claim=null;view.clock=r.time;view.item=null;state.file=null;state.edge=null;state.selected=r.event;render();
  }
  function selectClaim(id){
    const c=data.claims.find(c=>c.id===Number(id));if(!c||!inSession(c))return;
    view.turn=null;view.cumulative=false;
    manualTurn=null;stop();
    view.claim=c.id;view.runIds=c.candidates.filter(id=>data.runById.get(id)?.time<=c.time+2000&&ReviewData.inRange(data.runById.get(id),view));
    view.clock=c.time;view.item=null;state.file=null;state.edge=null;render();
  }
  function setRange(a,b){
    view.turn=null;view.cumulative=false;manualTurn=null;stop();
    view.range=[Math.max(data.min,Math.min(a,b)),Math.min(data.max,Math.max(a,b))];
    if(view.range[1]-view.range[0]<1000)view.range[1]=Math.min(data.max,view.range[0]+1000);
    view.runIds=[];view.claim=null;view.clock=view.range[1];view.item=null;state.file=null;state.edge=null;render();
  }
  function active(){return ReviewData.aggregate(data,view,state.file);}
  function bindFiles(host){host.querySelectorAll('[data-pick-file]').forEach(el=>el.onclick=()=>selectFile(el.dataset.pickFile));}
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
    if(progressLabel){$('data-counts').textContent=progressLabel;return;}
    if(!M){$('data-counts').textContent=statusNote;return;}
    $('data-counts').textContent=M.events.length.toLocaleString()+' 记录 / '+M.sessions.size+' 会话'+(statusNote?' · '+statusNote:'')+(activeBundle?.syncing?' · 后台同步会话中…':'');
    const capture=M.data.captureSummary;
    $('data-counts').title=capture?'当前证据范围：已采集来源；历史记录可能不完整。过滤 '+capture.excludedFiles+' 个文件；生成目录：'+capture.generatedDirectories.join('、')+'。':'';
  }

  function render(){
    if(!M||!data)return;
    if(!view.runIds.length&&!view.turn&&view.claim==null&&!view.cumulative){
      const turn=currentTurn();
      if(turn){manualTurn=turn.key;view.turn=turn.key;view.runIds=turn.runs.map(r=>r.id);view.clock=turn.end;view.range=[Math.min(view.range[0],turn.start),Math.max(view.range[1],turn.end)];}
    }
    state.session=view.session;mapSnapshot=null;renderScope=null;
    const scopeKey=[datasetKey,view.session,...view.range,view.turn,view.claim,...view.runIds].join('|');
    if(depthScope!==scopeKey){depthScope=scopeKey;clearDepth();}
    $('scope-label').textContent=view.runIds.length===1&&data.runById.has(view.runIds[0])?runLabel(data.runById.get(view.runIds[0]))+' · '+time(view.clock):view.claim!=null?'声明 C'+String(view.claim+1).padStart(3,'0')+' · '+view.runIds.length+' 个运行候选':time(view.range[0])+' — '+time(view.range[1]);
    $('selection-label').textContent=state.file?M.files.get(state.file)?.path??state.file:view.item?view.item:'';
    $('clear-selection').hidden=!state.file&&!state.edge&&!state.depthSelection&&!view.runIds.length&&view.claim==null&&!view.item&&!root.IslandFlow?.hasSelection();
    $('unit-label').textContent='单位：'+units+(view.runIds.length?' · 当前运行':' · 当前时段');
    if(view.turn&&turnMap.has(view.turn)){
      const turn=turnMap.get(view.turn);
      $('scope-label').textContent=titleOf(turn)+' · '+view.runIds.length+' 次运行';
      $('unit-label').textContent='单位：'+units+' · 当前对话轮次';
      $('clear-selection').hidden=false;
    }
    if(view.cumulative){$('scope-label').textContent='累积 · '+time(view.range[0])+' — '+time(view.clock)+' · '+view.runIds.length+' 次运行';$('unit-label').textContent='单位：'+units+' · 截至当前轮';}
    const metricsKey=JSON.stringify([scopeKey,state.evidenceMode,view.clock,view.level,view.basis,view.item]);
    if(scopeCache?.key!==metricsKey)scopeCache={key:metricsKey,aggregation:ReviewData.aggregate(data,view),snapshot:null};
    renderScope=scopeCache.aggregation;mapSnapshot=scopeCache.snapshot;
    const agg=state.file?active():renderScope;renderTurn();renderAgent();renderTimeline();
    depthComposition=AtlasViewsRender();
    scopeCache.snapshot=mapSnapshot;
    if(depthPanel)root.MapDepthFlow.showComposition(depthPanel,depthComposition,depthPalette.colors,depthPalette.names,{
      escape:E,select:filterDepth,close:()=>selectFile(null),selectFile,describe:executionLabel,showExecution,
      symbolProfile:state.file&&symbolScope()
    });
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
    $('map-metric-caption').textContent=source?'源码引用候选 · 大小：不同关联文件数 · 颜色：源码深度 · 带宽：关联权重':'执行关联 · 大小：关联条目数 · 颜色：深度构成 · 带宽：关联权重';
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
  const topicOf=t=>dialogueOf(t).prompt.trim().split(/\r?\n/)[0];
  const titleOf=t=>view.session==='all'&&t.kind==='effective'?
    '第 '+t.mergedNumber+' 轮'+(M.sessions.size>1?' ['+(M.sessions.get(t.session)?.code??t.session)+']':''):
    (M.sessions.get(t.session)?.code??t.session)+' · 第 '+t.number+' 轮';
  const optionOf=t=>titleOf(t)+(t.runs.length?' ('+t.runs.length+' 环)':t.hasEdits?' (0 环 · 无运行证据)':'')+' · '+(short(topicOf(t),26)||time(t.start));
  const nodeOf=item=>item.nodeid??item.identity;
  const failed=item=>['fail','failed','error'].includes(item?.result);
  const caseColor=item=>!item?'rgba(22,38,54,0.05)':failed(item)?'#b44c3d':depthPalette.colors[item.level]??'#d4dae2';

  // Stroke arcs keep radial bands exact; all rings share this turn's nodeid slots.
  function ringArc(radius,start,end){
    const point=t=>{const a=t*Math.PI*2-Math.PI/2;return [(150+radius*Math.cos(a)).toFixed(3),(150+radius*Math.sin(a)).toFixed(3)].join(' ');};
    if(end-start>=.999999)return 'M'+point(start)+' A'+radius+' '+radius+' 0 1 1 '+point(start+.5)+' A'+radius+' '+radius+' 0 1 1 '+point(end);
    return 'M'+point(start)+' A'+radius+' '+radius+' 0 '+(end-start>.5?1:0)+' 1 '+point(end);
  }
  function ringModel(turn){
    if(turn.ringModel)return turn.ringModel;
    const nodes=new Map(),maps=turn.runs.map(run=>{
      const map=new Map();
      for(const item of run.items){
        const node=nodeOf(item);if(!node)continue;
        nodes.set(node,item.file??node.split('::')[0]);
        // A repeated identity occupies one slot; retain any failure in that execution.
        if(!map.has(node)||failed(item))map.set(node,item);
      }
      return map;
    });
    const ids=[...nodes.keys()].sort((a,b)=>nodes.get(a).localeCompare(nodes.get(b))||a.localeCompare(b));
    const n=ids.length,step=94/turn.runs.length,width=step*.8;
    const rings=turn.runs.map((run,i)=>{
      const radius=43+step*(i+.5),map=maps[i],segments=[];
      for(let j=0;j<n;j++){
        const color=caseColor(map.get(ids[j])),previous=segments.at(-1);
        if(n>80&&previous?.color===color)previous.end=j+1;
        else segments.push({start:j,end:j+1,color});
      }
      const gap=n<=80?Math.min(.0025,1/n*.12):0;
      const paths=segments.map(segment=>'<path'+(n<=80?' data-case="'+segment.start+'"':'')+' d="'+ringArc(radius,segment.start/n+gap/2,segment.end/n-gap/2)+'" stroke="'+segment.color+'"/>').join('');
      const passed=run.reported?.passed??run.items.filter(item=>['pass','passed'].includes(item.result)).length;
      const failures=(run.reported?.failed!=null||run.reported?.error!=null||run.reported?.errors!=null)?(run.reported.failed??0)+(run.reported.error??run.reported.errors??0):run.items.filter(failed).length;
      const tip='循环 '+(i+1)+' · '+time(run.start)+' · '+(run.runner??'')+(run.unit==='check'?' · 检查操作 · '+(resultNames[run.status??run.items[0]?.result]??'未知'):' · '+passed+' passed / '+failures+' failed')+(run.missing?' · '+run.missing+' 项仅有汇总':'');
      return {run,map,tip,svg:'<circle class="ring-track"'+(n?' style="stroke:transparent"':'')+' cx="150" cy="150" r="'+radius+'"/>'+paths,width};
    });
    return turn.ringModel={ids,rings};
  }
  function concentricRings(turn){
    const model=ringModel(turn),isolated=view.turn!==turn.key&&view.runIds.length===1?view.runIds[0]:null;
    let svg='<div class="cycle-rings"><svg viewBox="0 0 300 300" role="group" aria-label="同心圆：内圈到外圈依次为循环 1 至 '+turn.runs.length+'；相同角度代表相同测试或检查条目">';
    for(const ring of model.rings){
      const selected=isolated===ring.run.id;
      svg+='<g class="cycle-ring'+(isolated&&!selected?' is-muted':'')+'" role="button" tabindex="0" data-turn-run="'+E(ring.run.id)+'" aria-pressed="'+selected+'" aria-label="'+E(ring.tip)+'" fill="none" stroke-width="'+ring.width+'">'+ring.svg+'</g>';
    }
    svg+='<g class="cycle-center" data-turn-all="1" role="button" tabindex="0" aria-label="显示整轮全部循环" aria-pressed="'+!isolated+'"><circle cx="150" cy="150" r="36"/><text x="150" y="148">'+(isolated?'循环 '+(turn.runs.findIndex(r=>r.id===isolated)+1):'整轮')+'</text><text class="cycle-center-sub" x="150" y="163">'+turn.runs.length+' 次循环</text></g></svg></div>';
    return svg+'<div class="cycle-ring-note">内 → 外：循环 1–'+turn.runs.length+' · 淡轨：无对应记录'+(model.ids.length?' · '+model.ids.length+' 个已定位条目':' · 仅运行汇总')+'</div>';
  }
  function bindRings(host,turn){
    const model=ringModel(turn);
    host.querySelectorAll('[data-turn-run]').forEach((element,i)=>{
      const ring=model.rings[i];
      element.onclick=()=>{hideTip();if(view.turn!==turn.key&&view.runIds.length===1&&view.runIds[0]===ring.run.id)selectTurn(turn.key);else selectRun(ring.run.id);};
      element.onmousemove=event=>{
        let node=null;
        const segment=event.target.closest('[data-case]');
        if(segment)node=model.ids[Number(segment.dataset.case)];
        else if(model.ids.length>80){
          const svg=element.ownerSVGElement,point=new DOMPoint(event.clientX,event.clientY).matrixTransform(svg.getScreenCTM().inverse());
          const angle=(Math.atan2(point.y-150,point.x-150)+Math.PI/2+Math.PI*2)%(Math.PI*2);
          node=model.ids[Math.floor(angle/(Math.PI*2)*model.ids.length)];
        }
        const item=ring.map.get(node);
        showTip(event,ring.tip+(node?'\n'+node+' · '+(item?(item.level==null?'未知':'D'+item.level)+' · '+(resultNames[item.result]??item.result):'无对应记录'):''));
      };
      element.onmouseleave=hideTip;element.onfocus=event=>showTip(event,ring.tip);element.onblur=hideTip;
    });
    host.querySelector('[data-turn-all]').onclick=()=>{hideTip();selectTurn(turn.key);};
  }

  function renderTurn(){
    const choices=primaryTurns(),turn=currentTurn(choices),selector=$('turn-choice'),host=$('turn-detail');
    const optionsKey=datasetKey+'|'+view.session+'|'+choices.map(t=>t.key+':'+t.runs.length).join('|');
    if(optionsKey!==turnOptionsKey){turnOptionsKey=optionsKey;selector.replaceChildren(new Option(choices.length?'选择对话轮次':'当前范围无对话',''),...choices.map(t=>new Option(optionOf(t),t.key)));}
    selector.value=turn?.key??'';
    if(anchorKey!==turn?.key){anchorKey=turn?.key;host.scrollTop=0;}
    if(!turn){host.textContent='当前范围没有对话轮次。';return;}
    const position=choices.indexOf(turn),previous=choices[position-1],next=choices[position+1];
    const savedSections=root.TurnContent?.capture(host,turn.key);
    const openSections=new Set(host.dataset.shown===turn.key?[...host.querySelectorAll('.turn-disclosure[open]')].map(section=>section.id):[]);
    const priorSelection=host.dataset.shown===turn.key?host.querySelector('.discussion-select')?.value:null;
    host.dataset.shown=turn.key;
    let html='<div class="turn-nav"><span>'+E(titleOf(turn))+' · '+time(turn.start)+'</span><button id="previous-dialogue" '+(previous?'':'disabled')+'>上一轮</button><button id="next-dialogue" '+(next?'':'disabled')+'>下一轮</button></div>';
    html+='<div class="turn-topic" title="'+E(topicOf(turn))+'">'+E(topicOf(turn))+'</div>';
    const dialogue=dialogueOf(turn);
    for(const [id,label,content] of [['turn-prompt','用户提问',dialogue.prompt],['turn-reply','Agent 回答',dialogue.answer]]){
      html+='<details class="turn-disclosure" id="'+id+'"'+(openSections.has(id)?' open':'')+'><summary>'+label+'</summary>'+(root.TurnContent?'':'<p>'+E(content)+'</p>')+'</details>';
    }
    // Include all preceding discussions in the selected session scope, even outside the time brush.
    const discussions=turn.kind==='effective'?[...turnMap.values()].filter(t=>t.kind==='discussion'&&(view.session==='all'||t.session===turn.session)&&turnOrder(t,turn)<0).sort(turnOrder):[];
    if(discussions.length){
      html+='<details class="turn-disclosure turn-discussions" id="turn-discussions"'+(openSections.has('turn-discussions')?' open':'')+'><summary>历史讨论 ('+discussions.length+')</summary><select class="discussion-select" aria-label="选择历史讨论">'+discussions.map(t=>'<option value="'+E(t.key)+'">'+E(optionOf(t))+'</option>').join('')+'</select><div class="discussion-reading"></div></details>';
    }
    html+='<h3>修改与测试循环</h3>';
    if(turn.runs.length){
      html+='<div class="cycle-legend">'+Array.from({length:6},(_,i)=>'<span><i style="background:'+(depthPalette.colors[i]??'#d4dae2')+'"></i>'+(i===5?'未知':'D'+i)+'</span>').join('')+'<span><i style="background:#b44c3d"></i>失败</span></div>'+concentricRings(turn);
    }else html+=turn.hasEdits?'<p class="turn-untested" role="note">本轮已修改 '+turn.changedFiles+' 个文件，未记录或未识别到验证运行。</p>':'<p>本轮未定位到对应运行。</p>';
    host.innerHTML=html;
    root.TurnContent?.mount(host,[['turn-prompt','用户提问',dialogue.prompt],['turn-reply','Agent 回答',dialogue.answer]],savedSections);
    $('previous-dialogue').onclick=()=>{if(previous)selectTurn(previous.key);};
    $('next-dialogue').onclick=()=>{if(next)selectTurn(next.key);};
    const discussionSelect=host.querySelector('.discussion-select');
    if(discussionSelect){
      discussionSelect.value=discussions.some(t=>t.key===priorSelection)?priorSelection:discussions.at(-1).key;
      discussionSelect.onchange=()=>{
        const content=dialogueOf(turnMap.get(discussionSelect.value));
        const reading=host.querySelector('.discussion-reading');
        reading.replaceChildren();
        for(const [label,text] of [['用户提问',content.prompt],['Agent 回答',content.answer]]){
          const heading=document.createElement('div');heading.className='discussion-label';heading.textContent=label;reading.append(heading);
          if(root.AtlasAIAnswer)reading.append(root.AtlasAIAnswer.render(text,{references:false}));
          else {const p=document.createElement('p');p.textContent=text;reading.append(p);}
        }
      };
      discussionSelect.onchange();
    }
    if(turn.runs.length)bindRings(host,turn);
  }

  function selectTurn(key){
    const turn=turnMap.get(key);
    if(turn&&!inSession(turn))return;
    if(!turn){view.turn=null;view.cumulative=false;manualTurn=null;view.runIds=[];view.claim=null;view.clock=view.range[1];render();return;}
    stop();manualTurn=key;view.turn=key;view.cumulative=false;
    view.runIds=turn.runs.map(r=>r.id);view.claim=null;view.item=null;view.level=null;view.basis=null;
    view.range=[Math.min(view.range[0],turn.start),Math.max(view.range[1],turn.end)];
    view.clock=turn.end;state.file=null;state.edge=null;state.selected=null;state.run=null;
    render();
  }

  function renderAgent(){
    const host=$('agent-context');
    if(!state.file){host.textContent='未选择文件';return;}
    const chip=document.createElement('button');
    const path=M.files.get(state.file)?.path||state.file;
    chip.className='file-chip';chip.textContent=path+' ×';chip.title='取消选择 '+path;
    chip.onclick=()=>$('clear-file').click();host.replaceChildren(chip);
  }

  function renderTimeline(){
    const w=Math.max(600,$('timeline').clientWidth-18),left=68,right=16,span=w-left-right,a=view.range[0],b=view.range[1],scale=t=>left+(t-a)/(b-a||1)*span;
    const key=[datasetKey,M.events.length,data.runs.length,data.claims.length,w,a,b,view.session].join('|');
    if(timelineBase?.key!==key){
      const runs=ReviewData.scoped(data,view),claims=data.claims.filter(c=>ReviewData.inRange(c,view));
      let svg='<svg viewBox="0 0 '+w+' 78" role="group" aria-label="共享时间轴上的声明、执行和修改"><defs><clipPath id="timeline-clip"><rect x="'+(left-5)+'" y="0" width="'+(span+10)+'" height="78"/></clipPath></defs>';
      [14,36,58].forEach((y,i)=>{svg+='<text x="4" y="'+(y+3)+'" class="chart-subtitle">'+['AI 声明','测试循环','文件修改'][i]+'</text><path d="M'+left+' '+y+'H'+(w-right)+'" stroke="#eef0f5"/>';});
      for(let i=0;i<6;i++){const x=left+i/5*span;svg+='<path d="M'+x+' 6V65" stroke="#f3f4f7"/><text x="'+x+'" y="76" text-anchor="'+(i===0?'start':i===5?'end':'middle')+'" class="chart-subtitle">'+time(a+(b-a)*i/5)+'</text>';}
      svg+='<g clip-path="url(#timeline-clip)"><g id="time-links" pointer-events="none"></g><g id="time-runs">';
      for(const r of runs){const x=scale(r.time);svg+='<circle class="time-event" role="button" tabindex="0" data-time-run="'+E(r.id)+'" cx="'+x+'" cy="36" r="2.3" fill="#a9b5cb"><title>'+E(cycleLabel(r.id)??runLabel(r))+' · '+runLabel(r)+' · '+time(r.time)+' · '+r.items.length+' 个身份条目</title></circle>';}
      svg+='</g>';
      for(const c of claims){const x=scale(c.time);svg+='<path class="time-event" role="button" tabindex="0" data-time-claim="'+c.id+'" d="M'+x+' 9l4 5-4 5-4-5Z" fill="white" stroke="'+(c.candidates.length?'#8f94bc':'#bdad94')+'"><title>C'+(c.id+1)+' · '+c.reported_passes+' passed · '+c.candidates.length+' 个运行候选 · '+E(c.candidates.map(id=>cycleLabel(id)??id).join(' / '))+'\n'+time(c.time)+'</title></path>';}
      for(const e of M.events){const t=Date.parse(e.time);if(t<a||t>b||!e.files.length||(view.session!=='all'&&e.session!==view.session))continue;const test=e.files.some(f=>TestEvidence.testPath(f.path)),x=scale(t);svg+='<path d="M'+x+' '+(test?51:58)+'v6" stroke="'+(test?'#b4a5c5':'#a9bdbb')+'" stroke-width="1" opacity=".7"><title>'+time(t)+' · '+E(e.files.map(f=>f.path).join(', '))+'</title></path>';}
      svg+='<path id="time-cursor" stroke="#6578a6" stroke-width="1" opacity=".5"/></g></svg>';
      const host=$('timeline');host.innerHTML=svg;
      host.onclick=e=>{const run=e.target.closest('[data-time-run]'),claim=e.target.closest('[data-time-claim]');if(run)selectRun(run.dataset.timeRun);else if(claim)selectClaim(claim.dataset.timeClaim);};
      timelineBase={key,runs,claims,runNodes:new Map([...host.querySelectorAll('[data-time-run]')].map(el=>[el.dataset.timeRun,el])),claimNodes:new Map([...host.querySelectorAll('[data-time-claim]')].map(el=>[Number(el.dataset.timeClaim),el])),selected:new Set(),highlighted:new Set()};
      const fullSpan=data.max-data.min||1,bins=Array(100).fill(0);
      for(const r of data.runs)if(view.session==='all'||r.session===view.session)bins[Math.min(99,Math.max(0,Math.floor((r.time-data.min)/fullSpan*100)))]++;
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
      const node=base.runNodes.get(id);if(!node)continue;const isActive=selected.has(id);
      node.setAttribute('r',isActive?'4':'2.3');node.setAttribute('fill',isActive?'#526ca6':'#a9b5cb');if(isActive)node.parentNode.append(node);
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
    $('timeline-range').textContent=(selectedRun?(cycleLabel(selectedRun.id)??runLabel(selectedRun))+' · ':'')+base.runs.length+' 次运行 · '+base.claims.length+' 条声明';
  }

  function renderDetail(agg){
    const claim=data.claims.find(c=>c.id===view.claim),run=view.runIds.length===1?data.runById.get(view.runIds[0]):null;
    let html='<div class="detail">';
    $('detail-kind').textContent=state.file?'文件':view.cumulative?'累积播放':view.turn?'对话轮次':claim?'声明':run?'运行':'';
    if(root.IslandFlow?.hasSelection())html+=root.IslandFlow.detail();
    if(depthComposition){
      $('detail-kind').textContent=state.file?'文件':state.depthSelection?.kind==='island'?'岛屿':'航道';
    }else if(state.file){
      const f=M.files.get(state.file),s=mapSnapshot?.stats.get(state.file);
      html+='<div class="detail-path">'+E(f?.path??state.file)+'</div><div class="detail-meta">'+(f?.side==='test'?'测试文件':'项目文件')+' · 与左侧相同运行范围</div><div class="inspector-numbers"><div><strong>'+agg.filtered.length+'</strong><span>'+units+'</span></div><div><strong>'+new Set(agg.filtered.map(r=>r.run.id)).size+'</strong><span>关联运行</span></div></div>';
      if(s)html+='<p class="detail-note">深度分布：'+s.histogram.map((n,i)=>n?(i===5?'未知':'D'+i)+' × '+n:'').filter(Boolean).join(' · ')+'</p>';
      html+=instanceList(agg.filtered);
      if(data.unit!=='instance'&&f){const d=TestEvidence.depth(f,info(),eventIndex,view.session,M);html+='<div class="inspector-section"><h3>源码层级依据</h3><p class="detail-note">'+E(d.reason)+'</p><pre>'+E(d.hits.join('\n'))+'</pre></div>';}
    }else if(view.turn&&turnMap.has(view.turn)){
      const turn=turnMap.get(view.turn);
      html+='<div class="detail-path">'+E(M.sessions.get(turn.session)?.code??turn.session)+' · 第 '+turn.number+' 轮</div><div class="detail-meta">'+time(turn.start)+' — '+time(turn.end)+'</div><div class="inspector-numbers"><div><strong>'+turn.runs.length+'</strong><span>本轮运行</span></div><div><strong>'+(view.cumulative?turn.runs.reduce((n,r)=>n+r.items.length,0):agg.rows.length)+'</strong><span>'+units+'</span></div></div><p class="detail-note">'+(view.cumulative?'地图叠加所选时段起点至当前轮的 '+agg.selected.length+' 次运行（'+agg.rows.length+' 个条目）；相同测试重复运行会累加。下方列出当前轮运行。':'地图汇总本轮全部已记录运行；文件底座显示截至本轮末的可见文件。点左上某个循环，可进一步查看单次运行。')+'</p>';
      if(!turn.runs.length)html+='<p class="detail-note">'+(view.cumulative?'本轮没有定位到测试运行；地图保留此前运行。':'本轮没有定位到测试运行，不使用其他轮次的运行代替。')+'</p>';
      for(const r of turn.runs)html+='<button class="candidate-button" data-turn-detail-run="'+E(r.id)+'">'+E(cycleLabel(r.id)??runLabel(r))+' · '+runLabel(r)+'<br><span class="detail-note">'+E(r.label??r.runner??'测试')+' · '+r.items.length+' 个已定位条目'+(r.missing?' · 仅汇总 '+r.missing:'')+'</span></button>';
    }else if(claim){
      html+='<div class="detail-meta">C'+String(claim.id+1).padStart(3,'0')+' · '+time(claim.time)+'</div><h3 class="detail-claim">'+claim.reported_passes+' passed</h3><p class="detail-note">从 AI 回复提取的通过数量；以下关系为候选。</p><div class="inspector-section"><h3>'+claim.relation+' · '+claim.candidates.length+'</h3>';
      if(!claim.candidates.length)html+='<p class="detail-note">未找到可关联候选；不回退为全部运行。</p>';
      for(const id of claim.candidates){const r=data.runById.get(id);if(!r)continue;html+='<button class="candidate-button" data-candidate="'+E(id)+'" aria-pressed="'+view.runIds.includes(id)+'">'+E(cycleLabel(id)??runLabel(r))+' · '+runLabel(r)+' · '+time(r.time)+'<br><span class="detail-note">'+r.items.length+' 个身份条目 · 未定位 '+r.missing+'</span></button>';}
      html+='</div><div class="inspector-section"><h3>原始定位</h3><p class="detail-path">'+E(claim.source?.source_id??'未提供')+'</p><p class="detail-note">第 '+E(claim.source?.line??'?')+' 行 · '+E(claim.turn_id)+'</p></div>';
      if(run)html+=runSummary(run);
    }else if(run){html+=runSummary(run)+instanceList(agg.filtered);}
    else if(state.edge?.length){
      const links=mapSnapshot?.activeRefs??TestEvidence.refs(M,info(),eventIndex,view.session);html+='<h3>引用依据</h3>';
      for(const e of links.filter(e=>state.edge.includes(e.id)))html+='<div class="inspector-section"><p class="detail-path">'+E(e.source)+' → '+E(e.target)+'</p>'+e.evidence.map(ev=>'<pre>'+E(ev.excerpt)+'</pre>').join('')+'</div>';
    }else if(!depthComposition){
      html+='<div class="selection-empty">选择声明、运行或文件<div class="mini-rule"></div><span>◇ 时间轴：声明与执行关系<br>对话轮次详情：修改与测试循环</span></div><div class="inspector-section"><h3>当前数据范围</h3><p class="detail-note">'+agg.scope.length+' 次运行 · '+data.claims.filter(c=>ReviewData.inRange(c,view)).length+' 条声明<br>全部记录保留；空白表示未保存执行证据。</p></div>';
    }
    html+='</div>';$('detail').innerHTML=html;
    $('detail').querySelectorAll('[data-candidate]').forEach(el=>el.onclick=()=>selectRun(el.dataset.candidate,true));
    $('detail').querySelectorAll('[data-turn-detail-run]').forEach(el=>el.onclick=()=>selectRun(el.dataset.turnDetailRun));
    $('detail').querySelectorAll('[data-open-instance]').forEach(el=>el.onclick=()=>{view.item=el.dataset.openInstance;render();});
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
    const writesSource=activeBundle?.writes??(datasetKey==='sts2'?root.REVIEW_WRITES:null);
    const windows=new Map();
    const cycleScope=!view.turn&&view.runIds.length>0;
    if(cycleScope)for(const id of view.runIds){
      const run=data.runById.get(id),key=run&&runTurn(run),turn=key&&turnMap.get(key);
      if(!turn)continue;
      const previous=turn.runs[turn.runs.indexOf(run)-1];
      if(!windows.has(key))windows.set(key,[]);
      windows.get(key).push([previous?Date.parse(previous.start):-Infinity,Date.parse(run.start)]);
    }
    const modified=new Map();
    for(const turn of turnMap.values()){
      if(view.session!=='all'&&turn.session!==view.session)continue;
      const cycles=windows.get(turn.key);
      if(cycleScope&&!cycles||!cycleScope&&view.turn&&!view.cumulative&&view.turn!==turn.key)continue;
      const inWindow=at=>{
        const t=Date.parse(at);
        return cycles?cycles.some(([a,b])=>a<t&&t<=b):t>=view.range[0]&&t<=view.clock;
      };
      const entry=path=>{
        const key=path.replaceAll('\\','/').toLowerCase();
        if(!modified.has(key))modified.set(key,new Map());
        return modified.get(key);
      };
      const add=(path,name,date,lines)=>{
        const changes=entry(path);
        if(!changes.has(name))changes.set(name,[]);
        changes.get(name).push({date:time(date),lines});
      };
      for(const event of turn.events){
        if(event.type!=='fileChange'||!inWindow(event.time))continue;
        for(const path of event.editPaths){
          const raw=source?.edits?.[event.id]?.[path.toLowerCase()]??[['文件级改动',[]]];
          for(const [name,lines] of raw)add(path,name,event.time,lines);
        }
      }
      if(!activeBundle?.symbolEvidence){
        for(const [at,path] of writesSource?.[turn.key]??[])if(inWindow(at))add(path,'文件级改动',at,[]);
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
    host.innerHTML='<div class="detail-path">'+E(item.identity)+'</div><div class="detail-meta">'+
      E([cycleLabel(run.id),runLabel(run),time(run.time),resultNames[item.result]??item.result,tierNames[item.tier]??item.tier].filter(Boolean).join(' · '))+
      '</div>'+instanceSource(item);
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
      runIds:[...view.runIds],claim:view.claim,file:state.file,mapMode:state.mapMode,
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
    cycleLabels=new Map();
    for(const turn of turnMap.values()){
      const writesSource=activeBundle?.writes??(datasetKey==='sts2'?root.REVIEW_WRITES:null);
      const writes=writesSource?.[turn.key]??[];
      const paths=new Set();
      for(const event of turn.events)if(event.type==='fileChange')for(const file of event.files??[])if(file.path)paths.add(file.path.replace(/\\/g,'/').toLowerCase());
      for(const [,path] of writes)if(path)paths.add(path.replace(/\\/g,'/').toLowerCase());
      turn.changedFiles=paths.size;
      turn.hasEdits=turn.events.some(e=>e.type==='fileChange')||writes.length>0;
      turn.kind=turn.hasEdits||turn.runs.length>0?'effective':'discussion';
      turn.runs.sort((a,b)=>Date.parse(a.start)-Date.parse(b.start)||a.time-b.time||String(a.id).localeCompare(String(b.id)));
      turn.runs.forEach((r,i)=>cycleLabels.set(r.id,{turn,index:i+1}));
    }

    [...turnMap.values()].filter(t=>t.kind==='effective').sort(completionOrder).forEach((turn,i)=>{turn.mergedNumber=i+1;});

    rebuildFlatHistory();

    const sessionEl=$('review-session');
    const canImportChat=datasetKey.startsWith('ws:')&&Boolean(root.TraceAtlasOnline?.importChatDialog);
    sessionEl.innerHTML='<option value="all">全部会话 · 按时间合并</option>'+[...M.sessions.values()].map(s=>{
      const label=M.data.sharedWorkspace&&s.title?s.code+' · '+short(s.title,22):s.code;
      return '<option value="'+E(s.id)+'" title="'+E(s.title||s.code)+'">'+E(label)+'</option>';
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
      state.file=prev.file&&M.files.has(prev.file)?prev.file:null;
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
      Object.assign(state,{session:'all',file:null,selected:null,run:null,pin:null,edge:null,mapBox:null,flatBounds:null,mapMode:state.mapMode||'depth-flat'});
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
    setRange(data.min,data.max);
  };
  $('review-reset').onclick=()=>{manualTurn=null;stop();clearDepth();Object.assign(view,{session:'all',range:[data.min,data.max],runIds:[],turn:null,cumulative:false,claim:null,level:null,basis:null,item:null,pin:null,clock:data.max});state.file=null;state.edge=null;state.mapBox=null;$('review-session').value='all';render();};
  $('clear-selection').onclick=()=>{stop();clearDepth();manualTurn=null;view.turn=null;view.cumulative=false;view.runIds=[];view.claim=null;view.item=null;view.clock=view.range[1];state.file=null;state.edge=null;render();};
  $('clear-file').onclick=()=>selectFile(null);
  if($('map-fit'))$('map-fit').onclick=()=>{state.mapBox=null;render();};
  ['show-refs','show-types'].forEach(id=>{if($(id))$(id).onchange=render;});
  document.querySelectorAll('[data-map-mode]').forEach(el=>el.onclick=()=>{clearDepth();state.mapMode=el.dataset.mapMode;state.mapBox=null;render();});
  $('map-zoom').onclick=()=>{$('map-zoom').closest('.panel').classList.toggle('is-zoomed');render();};
  $('inspector-toggle').onclick=()=>{document.body.classList.toggle('inspector-collapsed');};
  $('time-all').onclick=()=>setRange(data.min,data.max);
  const jump=delta=>{const claims=data.claims.filter(c=>ReviewData.inRange(c,view));const current=claims.findIndex(c=>c.id===view.claim);const i=current<0?(delta>0?0:claims.length-1):current+delta;if(claims[i])selectClaim(claims[i].id);};
  $('time-previous').onclick=()=>jump(-1);$('time-next').onclick=()=>jump(1);

  function playbackTurns(){
    return primaryTurns();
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
  let resizeTimer;window.addEventListener('resize',()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>{if(M&&data)renderTimeline();},120);});
  const mapHost=$('file-map');
  const observer=new ResizeObserver(()=>{
    if(M&&data&&flatHistory&&state.mapMode==='depth-flat'&&TestMapView.mapAspect(mapHost)!==state.flatAspect)AtlasViewsRender();
  });
  observer.observe(mapHost);

  root.TraceAtlasApp={
    loadBundle,setLoadProgress,finishLoadProgress,cancelLoad,
    setStatusNote(note){statusNote=note;updateCountsLabel();}
  };
})(globalThis);
