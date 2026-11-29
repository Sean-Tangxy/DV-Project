(function(root){
  'use strict';
  const $=id=>document.getElementById(id);
  const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const levels=['D0 静态','D1 逻辑','D2 替身／进程','D3 引擎','D4 界面','未知深度','源码关系'];
  const colors=['#879bb2','#5081a9','#8b78a9','#ce8646','#4c9688','#a0a4ad','#7d919f'];
  const purposes=[
    ['rule','规则与计算',/\b(?:calculate|calculation|score|scoring|search|algorithm|strategy|policy|ranking|parity|math|damage|cost|compare|evaluat\w*)\b/gi],
    ['state','状态与流程',/\b(?:transition|snapshot|restore|save|load|choice|selection|select|turn|event|flow|lifecycle|reward|history|recover\w*|(?:next|current|initial|final) state)\b/gi],
    ['interface','接口与数据交换',/\b(?:request|response|protocol|contract|schema|encode|encoding|decode|serializ\w*|format|payload|api|interop|message|command|arguments|json|unicode|render|display)\b/gi],
    ['runtime','运行与环境',/\b(?:startup|launch|runtime|process|subprocess|connect\w*|reconnect\w*|install|environment|workdir|timeout|worker|boot|shutdown|path)\b/gi],
    ['mixed','混合'],['unclassified','未分类']
  ];
  const missing='__unmapped__',width=900,height=620,center=450;
  const formatter=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
  const number=n=>formatter.format(n);
  const countText=(n,unit)=>number(n)+' '+unit;
  const tokens=s=>String(s??'').replace(/([a-z0-9])([A-Z])/g,'$1 $2').replace(/[_./-]/g,' ');
  const classify=text=>{
    const words=tokens(text);
    const scores=purposes.slice(0,4).map(([id,,pattern])=>[id,new Set((words.toLowerCase().match(pattern)??[])).size]).sort((a,b)=>b[1]-a[1]);
    return scores[0][1]>scores[1][1]?scores[0][0]:null;
  };
  const short=(s,n)=>s.length>n?'…'+s.slice(1-n):s;

  function sourceAssertions(text){
    const bodies=new Map();
    for(const block of String(text??'').split(/(?=^[ \t]*(?:async\s+)?def\s+)/m)){
      const name=block.match(/^\s*(?:async\s+)?def\s+(test_\w+)/)?.[1];
      if(!name)continue;
      const assertions=block.split('\n').filter(line=>/^\s*(?:assert\b|with\s+pytest\.raises\b|Assert\.)/.test(line));
      bodies.set(name,assertions.join(' '));
    }
    return bodies;
  }

  function prepare(M,data){
    const tests=new Map(),sourceByPath=new Map(Object.entries(M.data.testSources??{}).map(([path,source])=>[path.toLowerCase(),sourceAssertions(source.text)]));
    for(const item of data.items.values()){
      const path=item.file.toLowerCase();
      if(!tests.has(path))tests.set(path,new Map());
      const name=item.identity.split('::').at(-1).replace(/\[.*$/,'');
      const purpose=classify(sourceByPath.get(path)?.get(name))??classify(name)??classify(item.file.split('/').at(-1));
      tests.get(path).set(name,purpose);
    }
    for(const [path,file] of M.mapScope.files){
      if(file.side!=='test')continue;
      const counts=new Map();
      const observed=tests.get(path)??sourceByPath.get(path);
      if(observed)for(const [name,value] of observed){
        const purpose=tests.has(path)?value:classify(value)??classify(name);
        if(purpose)counts.set(purpose,(counts.get(purpose)??0)+1);
      }
      const ranked=[...counts].sort((a,b)=>b[1]-a[1]),total=[...counts.values()].reduce((sum,n)=>sum+n,0);
      const id=ranked.length?(ranked[0][1]*2>total?ranked[0][0]:'mixed'):observed?.size?'unclassified':classify(file.path.split('/').at(-1))??'unclassified';
      file.islandPurpose=purposes.find(entry=>entry[0]===id)[1];
      file.islandPurposeCounts=purposes.filter(([key])=>counts.has(key)).map(([key,label])=>[label,counts.get(key)]);
      file.atlasGroup='test::'+id;
    }
    M.atlas=ReferenceAtlas.layout(M.mapScope,M.mapScope.references);
    for(const group of M.atlas.groups)if(group.side==='test')group.label=group.files[0].islandPurpose;
    const knownLinks=data.unit==='instance'?[...data.items.values()].flatMap(item=>Object.keys(item.targets)):M.mapScope.references.map(ref=>ref.target);
    const linked=new Set(knownLinks.map(path=>M.mapScope.files.get(path.toLowerCase())?.atlasGroup));
    const sources=M.atlas.groups.filter(group=>group.side==='test').sort((a,b)=>purposes.findIndex(p=>'test::'+p[0]===a.name)-purposes.findIndex(p=>'test::'+p[0]===b.name));
    const products=M.atlas.groups.filter(group=>group.side!=='test');
    const active=products.filter(group=>linked.has(group.name));
    const rest=products.filter(group=>!linked.has(group.name));
    function column(groups,cx,left,right,top,bottom){
      const weights=groups.map(group=>Math.sqrt(group.files.length)+2);
      const total=weights.reduce((sum,n)=>sum+n,0);
      let y=top;
      return groups.map((group,i)=>{
        const h=(bottom-top)*weights[i]/total,entry=place(group,cx,left,right,y,h);
        y+=h;
        return entry;
      });
    }
    function place(group,cx,left,right,top,h){
      const xSpan=Math.max(15,...group.cells.map(p=>Math.abs(p.x)+12));
      const ySpan=Math.max(15,...group.cells.map(p=>Math.abs(p.y)+12));
      const scale=Math.max(.15,Math.min(1.08,(h-23)/(2*ySpan),(right-left-22)/(2*xSpan)));
      const cy=top+Math.max(8,(h-16)/2);
      const files=new Map(group.files.map((f,i)=>[f.path.toLowerCase(),{
        x:cx+group.cells[i].x*scale,y:cy+group.cells[i].y*scale
      }]));
      const w=xSpan*scale+6,ry=ySpan*scale+5;
      return {...group,cx,cy,w,ry,files,labelY:cy+ry+12,port:group.side==='test'?cx+w:cx-w,portHeight:Math.max(8,Math.min(ry*1.55,h-15))};
    }
    const hasActive=active.length>0;
    const shelfTop=!hasActive?67:rest.length?470:height-40;
    const shelfColumns=rest.length>6?3:2,cellWidth=270/shelfColumns;
    const shelfRows=Math.ceil(rest.length/shelfColumns),shelfHeight=(height-shelfTop-43)/Math.max(1,shelfRows);
    M.flowGeometry={groups:new Map([
      ...column(sources,141,17,266,49,height-20),
      ...column(active,757,632,882,49,shelfTop-(rest.length?10:0)),
      ...rest.map((group,i)=>{
        const left=623+(i%shelfColumns)*cellWidth;
        return {...place(group,left+cellWidth/2,left,left+cellWidth,shelfTop+Math.floor(i/shelfColumns)*shelfHeight,shelfHeight),shelf:true};
      })
    ].map(group=>[group.name,group])),missing:{name:missing,label:'无目标映射',port:716,cy:height-28,portHeight:22}};
    const maxByFile=new Map();
    function identity(path,id){
      if(!M.mapScope.files.has(path))return;
      if(!maxByFile.has(path))maxByFile.set(path,new Set());
      maxByFile.get(path).add(id);
    }
    for(const item of data.items.values()){
      identity(item.file.toLowerCase(),item.identity);
      for(const path of Object.keys(item.targets))identity(path.toLowerCase(),item.identity);
    }
    M.flowGeometry.areaCeiling=Math.max(1,...[...maxByFile.values()].map(set=>set.size));
  }

  function pathsFor(M,data,snapshot,context){
    const {groups}=M.flowGeometry,paths=new Map();
    const files=M.mapScope.files;
    function add(source,target,depth,weight,row,reference){
      const from=files.get(source)?.atlasGroup,to=target===missing?missing:files.get(target)?.atlasGroup;
      if(!groups.has(from)||!to)return;
      const id=JSON.stringify([source,depth,target]);
      if(!paths.has(id))paths.set(id,{key:id,source,target,from,to,depth,weight:0,rows:new Set(),references:[]});
      const path=paths.get(id);
      path.weight+=weight;
      if(row)path.rows.add(row);
      if(reference)path.references.push(reference);
    }
    if(data.unit==='instance'){
      for(const row of snapshot.aggregate.filtered){
        const {item}=row,source=item.file.toLowerCase();
        if(files.get(source)?.side!=='test')continue;
        const valid=[...new Set(Object.keys(item.targets).map(path=>path.toLowerCase()).filter(path=>files.has(path)&&files.get(path).side!=='test'))];
        if(!valid.length)add(source,missing,item.level??5,1,row);
        else for(const target of valid)add(source,target,item.level??5,1/valid.length,row);
      }
    }else{
      for(const edge of TestEvidence.refs(M,context.mapCutoffInfo(),context.eventIndex,context.state.session)){
        const source=edge.source.toLowerCase(),target=edge.target.toLowerCase();
        if(snapshot.stats.has(source)&&snapshot.stats.has(target)&&files.get(source)?.side==='test'&&files.get(target)?.side==='product')add(source,target,6,1,null,edge);
      }
    }
    return [...paths.values()];
  }

  function groupPaths(paths){
    const groups=new Map();
    for(const path of paths){
      const key=JSON.stringify([path.from,path.depth,path.to]);
      if(!groups.has(key))groups.set(key,{key,from:path.from,to:path.to,depth:path.depth,weight:0,parts:[]});
      const group=groups.get(key);
      group.weight+=path.weight;group.parts.push(path);
    }
    return [...groups.values()];
  }

  const ribbon=(x1,y1,x2,y2,w)=>{
    const middle=(x1+x2)/2;
    return 'M'+x1+','+y1+'C'+middle+','+y1+' '+middle+','+y2+' '+x2+','+y2+'v'+w+'C'+middle+','+(y2+w)+' '+middle+','+(y1+w)+' '+x1+','+(y1+w)+'Z';
  };
  const hex=(x,y,r)=>Array.from({length:6},(_,i)=>{
    const a=(i*60-30)*Math.PI/180;
    return (x+Math.cos(a)*r).toFixed(2)+','+(y+Math.sin(a)*r).toFixed(2);
  }).join(' ');
  function shoreline({cx,cy,w,ry}){
    const x=cx-w,y=cy-ry,r=Math.min(w,ry)*.62;
    return 'M'+(x+r)+','+y+' H'+(cx+w-r)+' Q'+(cx+w)+','+y+' '+(cx+w)+','+(y+r)
      +' V'+(cy+ry-r)+' Q'+(cx+w)+','+(cy+ry)+' '+(cx+w-r)+','+(cy+ry)
      +' H'+(x+r)+' Q'+x+','+(cy+ry)+' '+x+','+(cy+ry-r)+' V'+(y+r)+' Q'+x+','+y+' '+(x+r)+','+y+'Z';
  }
  function sum(items){return items.reduce((total,item)=>total+item.weight,0);}
  function by(items,key){
    const groups=new Map();
    for(const item of items){
      const id=key(item);
      if(!groups.has(id))groups.set(id,[]);
      groups.get(id).push(item);
    }
    return groups;
  }

  let selection=null,scopeKey='',current=null;
  const clear=()=>{selection=null;};
  function hasSelection(){return Boolean(selection);}
  function matchesFocus(link,focus){
    if(!focus)return true;
    if(focus.kind==='depth')return link.depth===focus.value;
    if(focus.kind==='group')return link.from===focus.value||link.to===focus.value;
    return link.key===focus.value;
  }

  function render(context,data,view,snapshot){
    const {M,state,selectFile}=context,{groups}=M.flowGeometry;
    const key=JSON.stringify([view.session,view.range,view.turn,view.claim,view.clock,view.runIds.length]);
    if(key!==scopeKey){clear();scopeKey=key;}
    const instance=data.unit==='instance',unit=instance?'执行条目权重':'源码引用对';
    const full=pathsFor(M,data,snapshot,context),paths=state.file?full.filter(p=>p.source===state.file||p.target===state.file):full;
    const links=state.file?paths.map(p=>({...p,parts:[p]})):groupPaths(paths);
    const shownDepths=instance?[0,1,2,3,4,5]:[6];
    const sourceOf=p=>state.file?groups.get(p.from).files.get(p.source):groups.get(p.from);
    const targetOf=p=>p.to===missing?M.flowGeometry.missing:state.file?groups.get(p.to).files.get(p.target):groups.get(p.to);
    const y=node=>node.cy??node.y;
    const portsFrom=by(links,link=>state.file?link.source:link.from),portsTo=by(links,link=>state.file?link.target:link.to);
    const portCapacity=node=>node.portHeight??12;
    const weight=sum(links);
    let scale=weight?365/weight:0;
    for(const ports of portsFrom.values())scale=Math.min(scale,portCapacity(sourceOf(ports[0]))/sum(ports));
    for(const ports of portsTo.values())scale=Math.min(scale,portCapacity(targetOf(ports[0]))/sum(ports));
    const harborFrom=new Map(),harborTo=new Map(),enter=new Map(),exit=new Map();
    function assign(ports,positions,at,order){
      for(const items of ports.values()){
        let top=y(at(items[0]))-sum(items)*scale/2;
        for(const link of items.sort(order)){positions.set(link,top);top+=link.weight*scale;}
      }
    }
    assign(portsFrom,harborFrom,sourceOf,(a,b)=>a.depth-b.depth||y(targetOf(a))-y(targetOf(b)));
    assign(portsTo,harborTo,targetOf,(a,b)=>a.depth-b.depth||y(sourceOf(a))-y(sourceOf(b)));
    const depths=shownDepths.map(depth=>({depth,links:links.filter(link=>link.depth===depth)}));
    const gap=34,used=weight*scale+(depths.length-1)*gap;
    let railY=(height-used)/2;
    for(const depth of depths){
      depth.weight=sum(depth.links);depth.height=depth.weight*scale;depth.y=railY;
      assign(new Map([[0,depth.links]]),enter,()=>({y:railY+depth.height/2}),(a,b)=>y(sourceOf(a))-y(sourceOf(b))||y(targetOf(a))-y(targetOf(b)));
      assign(new Map([[0,depth.links]]),exit,()=>({y:railY+depth.height/2}),(a,b)=>y(targetOf(a))-y(targetOf(b))||y(sourceOf(a))-y(sourceOf(b)));
      railY+=depth.height+gap;
    }
    const host=$('file-map'),show=$('show-refs').checked,actions=[];
    const control=(kind,value,name)=>{
      actions.push({kind,value,name});
      return ' role="button" tabindex="0" data-flow-action="'+(actions.length-1)+'" aria-label="'+escape(name)+'"';
    };
    const label=id=>groups.get(id)?.label??M.flowGeometry.missing.label;
    const fileCount=new Map([...snapshot.stats].map(([path,entry])=>[path,new Set(entry.items.map(item=>item.identity)).size]));
    const radius=path=>{
      const count=fileCount.get(path)??0;
      return count?Math.sqrt(12+57*Math.min(1,count/M.flowGeometry.areaCeiling)):2.2;
    };
    const pathTitle=link=>label(link.from)+' → '+levels[link.depth]+' → '+label(link.to)+' · '+countText(link.weight,unit);
    const head='<text class="flow-region" x="141" y="29">测试文件</text><text class="flow-region" x="450" y="29">'+(instance?'执行深度':'关联依据')+'</text><text class="flow-region" x="757" y="29">项目文件</text>';
    let shores='',nodes='',bands='',rail='';
    for(const group of groups.values()){
      const visible=[...group.files].filter(([path])=>snapshot.stats.has(path));
      if(!visible.length)continue;
      const title=group.label+' · '+visible.length+' 个文件';
      const name=group.shelf?short(group.label.split('/').at(-1),11):short(group.label,23);
      shores+='<g class="flow-island '+group.side+(group.shelf?' flow-shelf':'')+'" data-island="'+escape(group.name)+'"'+control('group',group.name,title)+'><path d="'+shoreline(group)+'"/><text x="'+group.cx+'" y="'+group.labelY+'">'+escape(name)+'<tspan> '+visible.length+'</tspan></text></g>';
      for(const [path,p] of visible){
        const name=M.mapScope.files.get(path).path,count=fileCount.get(path)??0,r=radius(path);
        const title=name+' · '+(instance?countText(count,'个不同 pytest 用例'):countText(count,'个不同检查目标'));
        nodes+='<g class="flow-file '+group.side+(count?' active':'')+(path===state.file?' selected':'')+'" data-file="'+escape(path)+'" data-count="'+count+'" data-x="'+p.x+'" data-y="'+p.y+'"'+control('file',path,title)+'><polygon points="'+hex(p.x,p.y,r)+'"/><circle cx="'+p.x+'" cy="'+p.y+'" r="'+Math.max(4,r)+'"/></g>';
      }
    }
    for(const link of [...links].sort((a,b)=>b.weight-a.weight)){
      const from=sourceOf(link),to=targetOf(link),w=link.weight*scale;
      const x1=from.port??from.x+radius(link.source)*.84,x2=to.port??to.x-radius(link.target)*.84;
      const d1=ribbon(x1,harborFrom.get(link),center-8,enter.get(link),w);
      const d2=ribbon(center+8,exit.get(link),x2,harborTo.get(link),w);
      const title=pathTitle(link);
      const hit=w<2?' stroke="transparent" stroke-width="2"':'';
      bands+='<g class="flow-band" data-link="'+escape(link.key)+'" data-weight="'+link.weight+'" data-depth="'+link.depth+'"'+control('link',link.key,title)+' fill="'+colors[link.depth]+'"><path d="'+d1+'"'+hit+'/><path d="'+d2+'"'+hit+'/></g>';
    }
    for(const depth of depths){
      const title=levels[depth.depth]+' · '+countText(depth.weight,unit);
      rail+='<g class="flow-depth" data-depth-node="'+depth.depth+'" data-weight="'+depth.weight+'"'+control('depth',depth.depth,title)+'><rect x="'+(center-8)+'" y="'+depth.y+'" width="16" height="'+Math.max(2,depth.height)+'" rx="1.5" fill="'+(depth.weight?colors[depth.depth]:'#dce3e6')+'"/><text x="'+center+'" y="'+(depth.y-7)+'">'+levels[depth.depth]+(depth.weight?' · '+number(depth.weight):'')+'</text></g>';
    }
    if(portsTo.has(missing)){
      const m=M.flowGeometry.missing,title=m.label+' · '+countText(sum(portsTo.get(missing)),unit);
      shores+='<g class="flow-missing"'+control('group',missing,title)+'><rect x="'+m.port+'" y="'+(m.cy-13)+'" width="84" height="26" rx="9"/><text x="'+(m.port+42)+'" y="'+(m.cy+4)+'">'+m.label+'</text></g>';
    }
    current={M,groups,links,unit,fileCount,label,file:state.file};
    host.innerHTML='<svg class="flow-svg" viewBox="0 0 '+width+' '+height+'" role="group" aria-label="测试文件群岛、深度与项目文件群岛">'+head+shores+(show?bands+rail:'')+nodes+'</svg>';
    $('map-metric-caption').textContent=instance?'六边形增量面积：不同 pytest 用例 · 带宽：按目标均分的执行条目权重':'六边形增量面积：不同检查目标 · 带宽：截至当前时点的静态源码引用对';
    $('map-legend').textContent=instance?'带宽按当前范围缩放。淡色小六边形表示当前未定位到用例。源码关联可用于追查，执行覆盖由运行证据确认。':'中栏显示源码关系，带宽按当前范围缩放。';
    $('map-caption').textContent=countText(weight,unit);
    function mark(focus){
      const keys=new Set(links.filter(link=>matchesFocus(link,focus)).map(link=>link.key));
      for(const band of host.querySelectorAll('.flow-band')){
        band.classList.toggle('is-active',Boolean(focus)&&keys.has(band.dataset.link));
        band.classList.toggle('is-dim',Boolean(focus)&&!keys.has(band.dataset.link));
      }
    }
    mark(selection);
    const tooltip=$('chart-tooltip');
    tooltip.hidden=true;
    function hover(event){
      const control=event.target.closest('[data-flow-action]'),action=control&&actions[Number(control.dataset.flowAction)];
      if(!action){tooltip.hidden=true;mark(selection);return;}
      tooltip.textContent=action.name;tooltip.hidden=false;
      const rect=control.getBoundingClientRect(),x=event.clientX??rect.right,y=event.clientY??rect.top;
      tooltip.style.left=Math.max(0,Math.min(innerWidth-tooltip.offsetWidth-10,x+12))+'px';
      tooltip.style.top=Math.max(0,Math.min(innerHeight-tooltip.offsetHeight-10,y+12))+'px';
      mark(action.kind==='file'?selection:action);
    }
    host.onpointermove=hover;host.onfocusin=hover;
    host.onpointerleave=host.onfocusout=()=>{tooltip.hidden=true;mark(selection);};
    host.onclick=event=>{
      const node=event.target.closest('[data-flow-action]');
      if(!node)return;
      const action=actions[Number(node.dataset.flowAction)];
      if(action.kind==='file'){clear();selectFile(state.file===action.value?null:action.value);return;}
      const selected=selection?.kind===action.kind&&selection.value===action.value;
      selection=selected?null:action;
      context.render();
      host.querySelector('[data-flow-action="'+node.dataset.flowAction+'"]')?.focus({preventScroll:true});
    };
  }

  function detail(){
    if(!current||!selection)return '';
    const {links,groups,label,fileCount,unit}=current;
    const matches=links.filter(link=>matchesFocus(link,selection)).sort((a,b)=>b.weight-a.weight);
    const items=new Set(),references=new Map();
    for(const link of matches)for(const path of link.parts){
      for(const row of path.rows)items.add(row);
      for(const ref of path.references)references.set(ref.id,ref);
    }
    const selectedGroup=selection.kind==='group'?groups.get(selection.value):null;
    const files=selectedGroup?[...selectedGroup.files.keys()].filter(path=>fileCount.has(path)):[...new Set(matches.flatMap(link=>link.parts.flatMap(p=>[p.source,p.target===missing?null:p.target]).filter(Boolean)))];
    files.sort((a,b)=>(fileCount.get(b)??0)-(fileCount.get(a)??0)||a.localeCompare(b));
    return '<section class="inspector-section flow-inspection"><h3>'+escape(selection.kind==='link'?'选中路径':selection.kind==='depth'?levels[selection.value]:label(selection.value))+'</h3>'
      +'<p class="detail-note">'+countText(sum(matches),unit)+(items.size?' · '+items.size+' 条执行记录':'')+'</p>'
      +(matches.length?'<ul>'+matches.map(link=>'<li>'+escape(label(link.from))+' → '+levels[link.depth]+' → '+escape(label(link.to))+' <strong>'+number(link.weight)+'</strong></li>').join('')+'</ul>':'')
      +(files.length?'<details'+(selectedGroup?' open':'')+'><summary>关联文件 · '+files.length+'</summary><div class="flow-file-list">'+files.map(path=>'<button data-pick-file="'+escape(path)+'">'+escape(current.M.mapScope.files.get(path).path)+' · '+(fileCount.get(path)??0)+'</button>').join('')+'</div></details>':'')
      +(references.size?'<details><summary>源码引用依据 · '+references.size+'</summary>'+[...references.values()].map(ref=>'<p class="detail-path">'+escape(ref.source+' → '+ref.target)+'</p>'+ref.evidence.map(ev=>'<pre>'+escape(ev.excerpt)+'</pre>').join('')).join('')+'</details>':'')
      +'</section>';
  }

  function fileDepth(entry){
    const total=entry.histogram.reduce((sum,n)=>sum+n,0);
    const bar=entry.histogram.map((n,i)=>n?'<span style="flex:'+n+';background:'+colors[i]+'" title="'+levels[i]+' · '+n+'"></span>':'').join('');
    const labels=entry.histogram.map((n,i)=>n?'<span><i style="background:'+colors[i]+'"></i>'+levels[i]+' '+n+'</span>':'').join('');
    const distinct=new Set(entry.items.map(item=>item.identity)).size;
    const category=entry.file.islandPurpose,breakdown=(entry.file.islandPurposeCounts??[]).map(([label,n])=>label+' '+n).join(' · ');
    return (category?'<p class="detail-note">测试目的 '+escape(category)+(breakdown?' · '+escape(breakdown):'')+'</p>':'')
      +'<p class="detail-note">'+distinct+' 个不同 pytest 用例'+(total?' · 执行深度和 '+entry.sum:'')+'</p>'
      +(total?'<div class="flow-mini-depth" aria-label="执行深度分布">'+bar+'</div><div class="flow-mini-legend">'+labels+'</div>':'');
  }

  let listing={scope:null,query:'',visible:30,opened:null};
  function instances(rows,time,runLabel,tierNames,resultNames){
    const signature=JSON.stringify([scopeKey,current?.file,rows.length,rows[0]?.item.identity,rows.at(-1)?.item.identity]);
    if(listing.scope!==signature)listing={scope:signature,query:'',visible:30,opened:null};
    if(!rows.length)return '';
    return '<section id="flow-instances" class="inspector-section">'
      +'<h3>实例与来源 · '+rows.length+'</h3><input type="search" placeholder="搜索用例或运行编号" aria-label="搜索用例或运行编号" value="'+escape(listing.query)+'">'
      +'<div data-flow-results>'+instanceResults(rows,time,runLabel,tierNames,resultNames)+'</div></section>';
  }

  function instanceResults(rows,time,runLabel,tierNames,resultNames){
    const query=listing.query.trim().toLowerCase(),matches=[];
    rows.forEach((row,index)=>{
      if(!query||(row.item.identity+' '+runLabel(row.run)).toLowerCase().includes(query))matches.push({row,index});
    });
    let html='<div class="evidence-list">';
    for(const {row:{run,item},index} of matches.slice(0,listing.visible)){
      const expanded=listing.opened===index;
      html+='<button data-flow-instance="'+index+'" aria-expanded="'+expanded+'">'+escape(item.identity)+'<small>'+runLabel(run)+' · '+escape(time(run.time))+' · '+levels[item.level??5]+' · '+escape(resultNames[item.result]??item.result)+'</small></button>';
      if(expanded){
        html+='<p class="detail-note">'+escape(tierNames[item.tier]??item.tier)+' · 源码标识 '+escape(item.version??'未知')+'</p>';
        for(const [target,[line,symbol]] of Object.entries(item.targets))html+='<button data-pick-file="'+escape(target.toLowerCase())+'">'+escape(target)+'</button><pre>'+escape(symbol)+' · L'+line+'</pre>';
      }
    }
    if(!matches.length)html+='<p class="detail-note">没有匹配的实例。</p>';
    return html+'</div>'+(matches.length>listing.visible?'<button data-flow-more>显示更多（'+listing.visible+' / '+matches.length+'）</button>':'');
  }

  function bindDetail(host,rows,instanceList){
    const section=host.querySelector('#flow-instances');
    if(!section)return;
    const results=section.querySelector('[data-flow-results]');
    function refresh(){
      const fragment=document.createElement('div');
      fragment.innerHTML=instanceList(rows);
      results.replaceChildren(...fragment.querySelector('[data-flow-results]').childNodes);
    }
    section.querySelector('input').oninput=event=>{listing.query=event.target.value;listing.visible=30;listing.opened=null;refresh();};
    results.onclick=event=>{
      const entry=event.target.closest('[data-flow-instance]');
      if(entry){const id=Number(entry.dataset.flowInstance);listing.opened=listing.opened===id?null:id;refresh();results.querySelector('[data-flow-instance="'+id+'"]')?.focus();return;}
      if(event.target.closest('[data-flow-more]')){listing.visible+=30;refresh();return;}
      const target=event.target.closest('[data-pick-file]');
      if(target){event.stopPropagation();root.researchWorkspace.selectFile(target.dataset.pickFile);}
    };
  }

  root.IslandFlow={prepare,render,clear,hasSelection,detail,fileDepth,instances,bindDetail,names:levels.slice(0,6),colors};
})(globalThis);
