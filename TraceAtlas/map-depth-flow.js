
(function(root){
  'use strict';

  const missing='unmapped';
  const labels=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
  const n=value=>+value.toFixed(3);
  const bandsOf=()=>[0,0,0,0,0,0];
  const failed=row=>row.item.result==='fail'||row.item.result==='error';

  function groupBy(items,key){
    const groups=new Map();
    for(const item of items){
      const id=key(item);
      if(!groups.has(id))groups.set(id,[]);
      groups.get(id).push(item);
    }
    return groups;
  }

  function recordsFor(rows,stats){
    const records=[];
    for(const row of rows){
      const source=row.item.file.toLowerCase(),test=stats.get(source)?.file;
      if(test?.side!=='test')continue;
      const targets=[...new Set(Object.keys(row.item.targets).map(path=>path.toLowerCase()))]
        .filter(target=>stats.get(target)?.file.side==='product');
      records.push({row,source,from:test.atlasGroup,level:row.item.level??5,denominator:row.item.unit==='source'?1:Math.max(1,targets.length),targets:targets.length?targets:[missing]});
    }
    return records;
  }

  function collect(records,stats){
    const paths=new Map();
    for(const record of records)for(const target of record.targets){
      const from=record.from,to=target===missing?target:stats.get(target).file.atlasGroup;
      const key=JSON.stringify([from,to]);
      if(!paths.has(key))paths.set(key,{key,from,to,weight:0,depths:new Set()});
      const path=paths.get(key),amount=1/(record.denominator??record.targets.length);
      path.weight+=amount;path.depths.add(record.level);
    }
    return [...paths.values()];
  }

  function prepare(rows,stats){
    const records=recordsFor(rows,stats);
    return {records,routes:collect(records,stats)};
  }

  function compositionFor(records,stats,atlas,state){
    const selection=state.file?{kind:'file',key:state.file}:state.depthSelection;
    if(!selection)return null;
    const {kind,key}=selection;
    const names=id=>id===missing?'无目标映射':stats.get(id)?.file.path??atlas.byGroup.get(id)?.label??id;
    const route=kind==='route'?JSON.parse(key):null;
    const group=kind==='island'?atlas.byGroup.get(key):null;
    const incoming=group?.side==='product'||kind==='file'&&stats.get(key)?.file.side==='product';
    const title=route?'测试 '+names(route[0])+' → '+(route[1]===missing?names(route[1]):'项目 '+names(route[1])):
      (incoming?'项目':'测试')+(group?'岛 ':'文件 ')+names(key);
    const totals=bandsOf(),evidence=[],matched=[],mappings=new Map(),depth=state.depthFilter;
    const files=group?new Map(group.files.flatMap(file=>{
      const id=file.path.toLowerCase();
      return stats.has(id)?[[id,{id,path:file.path,bins:bandsOf(),failed:false}]]:[];
    })):null;
    for(const record of records){
      let targets=record.targets;
      if(route){
        if(record.from!==route[0])continue;
        targets=targets.filter(target=>(stats.get(target)?.file.atlasGroup??missing)===route[1]);
      }else if(incoming){
        targets=targets.filter(target=>group?stats.get(target)?.file.atlasGroup===key:target===key);
      }else{
        if((group?record.from:record.source)!==key)continue;
      }
      if(!targets.length)continue;
      totals[record.level]++;
      if(files){
        const members=incoming?targets:[record.source];
        for(const id of members){
          const file=files.get(id);
          if(!file)continue;
          file.bins[record.level]++;
          file.failed||=failed(record.row);
        }
      }
      matched.push({...record,targets});
      if(depth!=null&&depth!==record.level)continue;
      evidence.push(record.row);
      for(const target of targets){
        const id=route?target:incoming?(group?record.from:record.source):
          group?(stats.get(target)?.file.atlasGroup??missing):target;
        mappings.set(id,(mappings.get(id)??0)+1/record.denominator);
      }
    }
    const mapping=[...mappings].map(([id,weight])=>({name:names(id),weight})).sort((a,b)=>b.weight-a.weight);
    const file=kind==='file'?{key,incoming}:null;
    return {title,totals,evidence,depth,mapping,matched,file,files:files&&[...files.values()],heading:incoming?'来源测试':'映射目标',sourceOnly:evidence.length>0&&evidence.every(row=>row.run.unit==='source')};
  }

  function symbolRows(composition,profileFor){
    const {file,evidence}=composition, profiles=new Map(),groups=new Map();
    function get(path){
      const key=path.toLowerCase();
      if(!profiles.has(key)){
        const profile=profileFor(key);
        const names=[...new Set([...(profile.snapshot??[]),...Array.from(profile.changes?.keys()??[])])];
        profiles.set(key,{...profile,byShort:groupBy(names,name=>name.split('.').at(-1))});
      }
      return profiles.get(key);
    }
    function group(path,name){
      const profile=get(path),names=profile.byShort.get(name);
      const resolved=names?.length===1?names[0]:name;
      const key=JSON.stringify([path.toLowerCase(),resolved]);
      if(!groups.has(key))groups.set(key,{path,name:resolved,tests:new Map(),bins:bandsOf(),changed:profile.changes?.get(resolved)});
      return groups.get(key);
    }
    if(file.incoming){
      for(const name of get(file.key).snapshot??[])group(file.key,name);
    }
    for(const name of get(file.key).changes?.keys()??[])group(file.key,name);
    for(const row of evidence){
      const {item}=row,level=item.level??5;
      const links=Object.entries(item.targets).filter(([path])=>!file.incoming||path.toLowerCase()===file.key);
      if(!links.length&&!file.incoming)links.push(['',[]]);
      for(const [path,[,symbol]] of links){
        const entry=group(path,symbol||'无符号映射'),key=JSON.stringify([item.identity,level]);
        if(!entry.tests.has(key))entry.bins[level]++;
        const prior=entry.tests.get(key);
        if(!prior||failed(row)&&!failed(prior)||failed(row)===failed(prior)&&row.run.time>prior.run.time)entry.tests.set(key,row);
      }
    }
    return {rows:[...groups.values()].sort((a,b)=>Number(Boolean(b.changed))-Number(Boolean(a.changed))||
      b.tests.size-a.tests.size||a.path.localeCompare(b.path)||a.name.localeCompare(b.name))};
  }

  function islandPort({coastline,center},side){
    const low=Math.min(...coastline.map(([,y])=>y)),high=Math.max(...coastline.map(([,y])=>y));
    const xs=coastline.map(([x])=>x);
    const cx=center?.[0]??((Math.min(...xs)+Math.max(...xs))/2);
    return {y:(low+high)/2,span:(high-low)*.5,cx,x(y){
      const edges=[];
      for(let i=0;i<coastline.length;i++){
        const [ax,ay]=coastline[i],[bx,by]=coastline[(i+1)%coastline.length];
        if(y>=Math.min(ay,by)&&y<=Math.max(ay,by)&&ay!==by)edges.push(ax+(bx-ax)*(y-ay)/(by-ay));
      }
      if(!edges.length)return cx;
      return side===1?Math.max(...edges):Math.min(...edges);
    }};
  }

  function allocate(groups,node,other){
    const slots=new Map();
    for(const paths of groups.values()){
      paths.sort((a,b)=>other(a).y-other(b).y);
      const {y,span}=node(paths[0]),step=Math.min(7,span/paths.length);
      paths.forEach((path,i)=>slots.set(path,y+(i-(paths.length-1)/2)*step));
    }
    return slots;
  }

  function weightedSlots(groups,node,other,scale){
    const slots=new Map();
    for(const paths of groups.values()){
      paths.sort((a,b)=>other(a).y-other(b).y||a.key.localeCompare(b.key));
      const gap=1.2,total=paths.reduce((sum,p)=>sum+p.weight*scale,0)+gap*Math.max(0,paths.length-1);
      let cursor=node(paths[0]).y-total/2;
      for(const path of paths){const width=path.weight*scale;slots.set(path,{y:cursor+width/2,width});cursor+=width+gap;}
    }
    return slots;
  }

  function channel({start,end},coast){
    const [x1,y1]=start,[x2,y2]=end,[left,right]=coast??[x1,x2],mid=(left+right)/2;
    return 'M'+[x1,y1].map(n)+(coast?' L'+[left,y1].map(n):'')+
      ' C'+[mid,y1,mid,y2,right,y2].map(n)+(coast?' L'+[x2,y2].map(n):'');
  }

  function geometry(paths,layout,footprints){
    const terminal={x:()=>layout.terminalX,y:layout.terminalY,span:12};
    const from=new Map(),to=new Map();
    function port(id,side){
      if(id===missing)return terminal;
      return islandPort(footprints.get(id),side);
    }
    for(const path of paths){
      if(!from.has(path.from))from.set(path.from,port(path.from,1));
      if(!to.has(path.to))to.set(path.to,port(path.to,-1));
    }
    const source=path=>from.get(path.from),target=path=>to.get(path.to);
    const sources=groupBy(paths,p=>p.from),targets=groupBy(paths,p=>p.to);
    const capacities=[...sources.values()].map(ps=>({ps,node:source(ps[0])})).concat([...targets.values()].map(ps=>({ps,node:target(ps[0])})));
    const scale=Math.max(Number.EPSILON,Math.min(12,36/Math.max(1,...paths.map(p=>p.weight)),...capacities.map(({ps,node})=>Math.max(1,node.span*1.5-1.2*(ps.length-1))/ps.reduce((sum,p)=>sum+p.weight,0))));
    const left=weightedSlots(sources,source,target,scale),right=weightedSlots(targets,target,source,scale);
    return paths.map(path=>{
      const a=left.get(path),b=right.get(path);
      const src=source(path),dst=target(path);
      const sxOuter=src.x(a.y),exOuter=dst.x(b.y);
      const inset=Math.min(18,Math.max(8,a.width*0.55+5));
      const sxInner=path.from===missing?sxOuter:Math.max(src.cx??sxOuter-inset,sxOuter-inset);
      const exInner=path.to===missing?exOuter:Math.min(dst.cx??exOuter+inset,exOuter+inset);
      return {path,start:[sxOuter,a.y],end:[exOuter,b.y],startInner:sxInner,endInner:exInner,width:a.width};
    });
  }

  function ribbon(shape,coast){
    const half=shape.width/2,[x1,y1]=shape.start,[x2,y2]=shape.end;
    const x1In=shape.startInner??x1,x2In=shape.endInner??x2;
    const left=coast?.[0]!=null?Math.max(x1,coast[0]):x1;
    const right=coast?.[1]!=null?Math.min(x2,coast[1]):x2;
    const mid=(left+right)/2;
    return 'M'+[x1In,y1-half].map(n)+' L'+[left,y1-half].map(n)+' C'+[mid,y1-half,mid,y2-half,right,y2-half].map(n)+
      ' L'+[x2In,y2-half].map(n)+' L'+[x2In,y2+half].map(n)+' L'+[right,y2+half].map(n)+' C'+[mid,y2+half,mid,y1+half,left,y1+half].map(n)+' L'+[x1In,y1+half].map(n)+' Z';
  }

  const intersects=(a,b)=>a[0]<b[2]&&a[2]>b[0]&&a[1]<b[3]&&a[3]>b[1];
  function touches(rect,{box,polygon}){
    if(!intersects(rect,box))return false;
    if(!polygon)return true;
    // The coastline is a convex hull. An edge separating all four corners rules out contact.
    const [l,t,r,b]=rect,corners=[[l-1,t-1],[r+1,t-1],[r+1,b+1],[l-1,b+1]];
    return !polygon.some(([x,y],i)=>{
      const [nx,ny]=polygon[(i+1)%polygon.length];
      return corners.every(([cx,cy])=>(nx-x)*(cy-y)-(ny-y)*(cx-x)<0);
    });
  }
  function clear(lines,obstacles,coast){
    for(const {path,start,end,width=0} of lines){
      const pad=Math.max(2,width/2+1);
      let [x1,y1]=start,[x2,y2]=end;
      if(x1>=x2)return false;
      const bounds=[x1-pad,Math.min(y1,y2)-pad,x2+pad,Math.max(y1,y2)+pad];
      const nearby=obstacles.filter(({id,box})=>id!==path.from&&id!==path.to&&intersects(bounds,box));
      if(coast){
        const [left,right]=coast;
        if(x1>left||x2<right)return false;
        if(nearby.some(obstacle=>touches([bounds[0],y1-pad,left+pad,y1+pad],obstacle)||touches([right-pad,y2-pad,bounds[2],y2+pad],obstacle)))return false;
        x1=left;x2=right;
      }
      if(!nearby.length)continue;
      // Both coordinates are monotone, so sampling consecutive endpoints bounds each slice.
      let prev=[x1,y1];
      for(let i=1;i<=24;i++){
        const t=i/24,fadeY=t*t*(3-2*t),fadeX=(3*t-3*t*t+2*t*t*t)/2;
        const next=[x1+(x2-x1)*fadeX,y1+(y2-y1)*fadeY];
        const slice=[prev[0]-pad,Math.min(prev[1],next[1])-pad,next[0]+pad,Math.max(prev[1],next[1])+pad];
        if(nearby.some(obstacle=>touches(slice,obstacle)))return false;
        prev=next;
      }
    }
    return true;
  }

  function render({scope,stats,state,layout,footprints,atlas,colors,scopeEdits,escape,show}){
    const {records,routes}=scope;
    const editedIslands=new Set([...(scopeEdits??[])].filter(([key])=>stats.get(key)?.file.side==='product').map(([key])=>stats.get(key).file.atlasGroup));
    const align=editedIslands.size>0&&!state.file&&!state.depthSelection;
    const composition=compositionFor(records,stats,atlas,state);
    if(!show)return {lines:'',terminal:'',composition};
    const selectedKeys=new Set(state.files??[]);
    const selectedRecords=selectedKeys.size>1?records.filter(record=>selectedKeys.has(record.source)||record.targets.some(target=>selectedKeys.has(target))):null;
    const focus=selectedRecords?new Map(collect(selectedRecords,stats).map(path=>[path.key,path])):composition&&new Map(collect(composition.matched,stats).map(path=>[path.key,path]));
    const main=new Map();
    for(const path of routes)if(path.to!==missing&&path.weight>(main.get(path.from)?.weight??0))main.set(path.from,path);
    const name=id=>id===missing?'无目标映射':atlas.byGroup.get(id).label;
    const visibleRoutes=routes.filter(path=>path.from!=='test::cluster::unmapped'&&path.to!==missing&&footprints.has(path.from)&&footprints.has(path.to));
    const lines=geometry(visibleRoutes,layout,footprints).filter(({path})=>!focus||focus.has(path.key)).map(shape=>{
      const {path}=shape,detail=focus?.get(path.key)??path,depth=state.depthFilter;
      const primary=Boolean(focus)||main.get(path.from)===path||(align&&editedIslands.has(path.to));
      const title='测试 '+name(path.from)+' → '+(path.to===missing?name(path.to):'项目 '+name(path.to))+' · '+labels.format(detail.weight)+' 映射权重';
      const faded=depth!=null&&!detail.depths.has(depth);
      const d=channel(shape,layout.coast);
      const action=state.file?'':' data-depth-route="'+escape(path.key)+'" role="button" tabindex="0" aria-label="'+escape(title)+'"';
      return '<g class="flat-depth-route'+(!primary?' is-hidden':'')+(faded?' is-muted':'')+(align?(editedIslands.has(path.to)?' is-edit-aligned':' is-regression-muted'):'')+'" data-channel-from="'+escape(path.from)+
        '" data-channel-to="'+escape(path.to)+'" data-channel-primary="'+primary+'"'+action+
        ' style="color:'+(depth!=null&&!faded?colors[depth]:'#5c7794')+'"><title>'+escape(title)+'</title>'+
        '<path class="channel-ribbon" d="'+ribbon(shape,layout.coast)+'"/><path class="channel-hit" d="'+d+'" style="stroke-width:'+Math.max(9,shape.width+3)+'"/></g>';
    }).join('');
    const marker='<defs><marker id="channel-arrow" viewBox="0 0 7 8" refX="6.5" refY="4" markerWidth="6" markerHeight="7" markerUnits="userSpaceOnUse" orient="auto"><path d="M1 1 L6 4 L1 7" fill="none" stroke="#5c7794" stroke-width="1.1"/></marker></defs>';
    const terminalLabel=routes.some(path=>path.to===missing&&(!focus||focus.has(path.key)))?
      '<g class="flat-depth-missing'+(focus?'':' is-hidden')+'"><rect x="'+layout.terminalX+'" y="'+(layout.terminalY-9)+'" width="82" height="18" rx="4"/><text x="'+(layout.terminalX+41)+'" y="'+(layout.terminalY+4)+'">无目标映射</text></g>':'';
    return {lines:marker+lines,terminal:terminalLabel,composition};
  }

  function showComposition(host,composition,colors,names,{escape,select,close,selectFile,describe,showExecution,symbolProfile}){
    host.hidden=!composition;
    if(!composition){host.innerHTML='';return;}
    const {title,totals,depth,mapping,heading,file,files,evidence}=composition;
    const total=bins=>bins.reduce((a,b)=>a+b,0);
    const size=total(totals);
    const swatch=level=>'<i style="--depth-color:'+colors[level]+'"></i>';
    const control=(level,label)=>' data-composition-level="'+level+'" aria-pressed="'+(depth===level)+'" aria-label="'+escape(label)+'"';
    function strip(bins,interactive){
      const size=total(bins);
      return '<span class="depth-composition'+(size?'':' is-empty')+'">'+bins.map((count,level)=>{
        if(!count)return '';
        const label=names[level]+' · '+count+' 条 · '+labels.format(count/size*100)+'%';
        const style=' title="'+escape(label)+'" style="flex-grow:'+count+';--depth-color:'+colors[level]+'"';
        return interactive?'<button type="button"'+style+control(level,label)+'></button>':
          '<span'+style+(depth!=null&&depth!==level?' class="is-muted"':'')+'></span>';
      }).join('')+'</span>';
    }
    const legend=totals.map((count,level)=>{
      const label=names[level]+' · '+count+' 条';
      return '<button type="button"'+control(level,label)+' title="'+escape(label)+'"'+(!count?' disabled':'')+'>'+
        swatch(level)+escape(names[level].split(' ')[0])+'</button>';
    }).join('');
    const redLegend='<span class="depth-failure-key"><i'+(files?'':' class="is-outline"')+'></i>失败或错误</span>';
    const fileRows=files&&files.map(({id,path,bins,failed})=>{
      const name=path.split('/').at(-1);
      const summary=bins.flatMap((n,i)=>n?[names[i]+' '+n+' 条']:[]).join(' · ')||'本范围无记录';
      return '<button type="button" class="depth-file-row" data-depth-file="'+escape(id)+'" title="'+escape(path+'\n'+summary)+'" aria-label="'+escape(path+' · '+summary+(failed?' · 有失败或错误':''))+'">'+
        '<span class="depth-file-name">'+escape(name)+'</span>'+strip(bins,false)+
        '<span class="depth-file-status'+(failed?' is-failed':'')+'" aria-hidden="true"></span></button>';
    }).join('');
    host.innerHTML='<div class="depth-panel-head"><div><h3>'+(composition.sourceOnly?'源码关联候选':'验证条目深度')+'</h3><div class="depth-context" title="'+escape(title)+'">'+escape(title)+'</div></div>'+
      '<button type="button" id="depth-inspector-close" class="quiet" aria-label="关闭选择详情">×</button></div>'+
      (size?strip(totals,true):'<p class="detail-note">当前范围内无执行记录。</p>')+
      '<div class="depth-counts">'+legend+'</div>'+
      (files?'<div class="depth-chart-heading"><strong>文件深度构成</strong>'+redLegend+'</div><div class="depth-file-chart">'+fileRows+'</div>':
        file&&symbolProfile?'<div class="depth-symbol-chart"></div>':
        size?'<div class="depth-chart-heading"><strong>'+(composition.sourceOnly?'源码引用':'验证记录')+'</strong>'+redLegend+'</div>'+
          '<p class="depth-chart-note">'+(composition.sourceOnly?'关联不代表已经执行或动态覆盖。':'每行一个条目，按执行顺序排列。')+'</p>'+
          '<div class="depth-executions"></div><div class="depth-execution-evidence" hidden></div>':'')+
      (mapping.length?'<details class="depth-mapping-details"><summary>'+heading+' · '+mapping.length+'</summary>'+
        '<div class="depth-mapping-head"><span>'+(composition.sourceOnly?'不同文件引用关系计数':'每个条目按目标数分摊')+'</span><span>映射权重</span></div>'+
        '<ul class="depth-mapping">'+mapping.map(({name,weight})=>'<li><span title="'+escape(name)+'">'+escape(name)+'</span><strong>'+
        (weight<.01?'&lt;0.01':labels.format(weight))+'</strong></li>').join('')+'</ul></details>':'');
    host.querySelector('#depth-inspector-close').onclick=close;
    host.querySelectorAll('[data-composition-level]').forEach(button=>button.onclick=()=>select(Number(button.dataset.compositionLevel)));
    host.querySelectorAll('[data-depth-file]').forEach(button=>button.onclick=event=>selectFile(button.dataset.depthFile,{additive:event.ctrlKey||event.metaKey}));
    if(file&&symbolProfile){
      const chart=host.querySelector('.depth-symbol-chart'),{rows}=symbolRows(composition,symbolProfile);
      const added=lines=>lines.filter(([,line])=>line[0]==='+').length;
      const items=rows.map(row=>{
        const lines=row.changed?.flatMap(change=>change.lines)??[];
        return {row,lines,plus:added(lines)};
      });
      const testMax=Math.max(1,...rows.map(row=>row.tests.size));
      const editMax=Math.max(1,...items.map(item=>item.lines.length));
      chart.innerHTML='<div class="depth-chart-heading"><strong>测试与改动</strong></div>'+
        '<div class="symbol-axis"><span>↑ 测试数</span><span>↓ 增删行数</span></div>'+
        (items.length?'<div class="symbol-plot"><div class="symbol-columns" style="--bar-count:'+items.length+'">'+items.map(({row,lines},index)=>{
          const tests=row.tests.size,edit=lines.length;
          const title='柱 '+(index+1)+' · 测试 '+tests+' · 增删 '+edit+' 行'+(row.changed&&!edit?' · 有文件写入':'');
          return '<button type="button" class="symbol-column" data-symbol-row="'+index+'" aria-pressed="false" title="'+escape(title)+'" aria-label="'+escape(title)+'">'+
            '<span class="symbol-half symbol-tests">'+(tests?'<span style="--bar-size:'+100*tests/testMax+'%">'+row.bins.map((count,level)=>count?
              '<i style="flex-grow:'+count+';background:'+colors[level]+'"></i>':'').join('')+'</span>':'')+'</span>'+
            '<span class="symbol-half symbol-edits">'+(edit?'<span style="--bar-size:'+100*edit/editMax+'%"></span>':'')+
            (row.changed&&!edit?'<i class="symbol-write"></i>':'')+'</span></button>';
        }).join('')+'</div></div>':'<p class="detail-note">当前范围无测试映射或改动。</p>')+
        '<div class="symbol-axis"><span>上限 '+testMax+' 个测试项</span><span>下限 '+editMax+' 行</span></div>'+
        (items.some(({row,lines})=>row.changed&&!lines.length)?'<div class="symbol-write-key"><i class="symbol-write"></i> 文件写入</div>':'')+
        '<div class="depth-symbol-tests" hidden></div>';
      const details=chart.querySelector('.depth-symbol-tests');
      let active=null;
      chart.querySelectorAll('[data-symbol-row]').forEach(button=>button.onclick=()=>{
        const same=button===active;
        active?.setAttribute('aria-pressed','false');
        active=same?null:button;
        details.hidden=same;
        if(same)return;
        button.setAttribute('aria-pressed','true');
        const {row,lines,plus}=items[Number(button.dataset.symbolRow)],tests=[...row.tests.values()];
        const patches=row.changed?.filter(change=>change.lines.length)??[];
        details.innerHTML='<strong class="depth-symbol-label">'+escape(row.name)+'</strong>'+
          (row.path?'<div class="detail-path">'+escape(row.path)+'</div>':'')+
          '<p class="depth-chart-note">测试 '+tests.length+' 项 · '+(row.changed?'有修改':'无修改')+
          (lines.length?' · +'+plus+' / −'+(lines.length-plus)+' 行':'')+'</p>'+
          (patches.length?'<details class="depth-symbol-diffs" open><summary>代码改动 · '+patches.length+' 次</summary>'+
            patches.map(({date,lines})=>'<div>'+escape(date)+'</div><pre>'+lines.map(([number,line])=>
              '<span class="'+(line[0]==='+'?'is-added':'is-removed')+'">'+number+' '+escape(line)+'</span>').join('\n')+'</pre>').join('')+'</details>':'')+
          (tests.length?'<details class="symbol-linked-tests"><summary>关联测试 · '+tests.length+'</summary>'+tests.map(row=>
            '<button type="button" title="'+escape(describe(row))+'"><i style="--depth-color:'+colors[row.item.level??5]+'"></i>'+
            escape(row.item.identity.split('::').slice(1).join('::')||row.item.identity)+
            (failed(row)?'<span class="depth-file-status is-failed" title="有失败或错误"></span>':'')+'</button>').join('')+'</details>':'');
        const evidence=document.createElement('div');
        evidence.className='depth-execution-evidence';
        details.querySelectorAll('.symbol-linked-tests>button').forEach((test,i)=>test.onclick=()=>{
          test.after(evidence);
          showExecution(evidence,tests[i]);
        });
      });
      return;
    }
    if(files||!size)return;

    const chart=host.querySelector('.depth-executions'),details=host.querySelector('.depth-execution-evidence');
    const ordered=[...evidence].sort((a,b)=>a.run.time-b.run.time||a.run.order-b.run.order);
    const histories=[...groupBy(ordered,row=>row.item.identity)].map(([identity,rows])=>{
      const [file,...parts]=identity.split('::');
      return {identity,file,name:parts.join('::')||file,rows,failed:rows.some(failed)};
    }).sort((a,b)=>Number(b.failed)-Number(a.failed)||a.name.localeCompare(b.name));
    const nameCounts=groupBy(histories,history=>history.name);
    const failedHistories=histories.filter(history=>history.failed),pageSize=12;
    let page=0,onlyFailures=false;
    function draw(){
      details.hidden=true;
      details.replaceChildren();
      chart.after(details);
      const tests=onlyFailures?failedHistories:histories;
      const start=page*pageSize,pageTests=tests.slice(start,start+pageSize),pages=Math.ceil(tests.length/pageSize);
      const pageRows=pageTests.flatMap(test=>test.rows);
      chart.innerHTML=(failedHistories.length||pages>1?'<div class="depth-chart-controls">'+
          (failedHistories.length?'<label><input type="checkbox" class="depth-failures-only"'+(onlyFailures?' checked':'')+'>有失败或错误的测试 · '+failedHistories.length+'</label>':'')+
          (pages>1?'<div role="group" aria-label="执行记录分页"><button type="button" data-depth-page="-1" aria-label="上一页"'+(!page?' disabled':'')+'>‹</button>'+
          '<span>'+ (page+1)+' / '+pages+'</span><button type="button" data-depth-page="1" aria-label="下一页"'+(page+1===pages?' disabled':'')+'>›</button></div>':'')+'</div>':'')+
        pageTests.map(test=>{
          const name=test.name+(nameCounts.get(test.name).length>1?' · '+test.file.split('/').at(-1):'');
          return '<div class="depth-execution-group" role="group" aria-label="'+escape(test.identity)+'">'+
            '<div class="depth-test-heading"><span title="'+escape(test.identity)+'">'+escape(name)+'</span><span>'+test.rows.length+' 次</span></div>'+
            '<div class="depth-cells">'+test.rows.map(row=>{
              const level=row.item.level??5,label=escape(names[level]+' · '+describe(row));
              const status=failed(row)?' is-failed':'';
              return '<button type="button" class="depth-cell'+status+'" style="--depth-color:'+colors[level]+'" title="'+label+
                '" aria-label="'+label+'" aria-pressed="false"></button>';
            }).join('')+'</div></div>';
        }).join('');
      const cells=[...chart.querySelectorAll('.depth-cell')];
      let selected=null;
      cells.forEach((cell,i)=>cell.onclick=()=>{
        selected?.setAttribute('aria-pressed','false');
        cell.setAttribute('aria-pressed','true');
        selected=cell;
        cell.closest('.depth-execution-group').after(details);
        details.hidden=false;
        showExecution(details,pageRows[i]);
      });
      chart.querySelector('.depth-failures-only')?.addEventListener('change',event=>{
        onlyFailures=event.target.checked;
        page=0;
        draw();
        chart.querySelector('.depth-failures-only')?.focus();
      });
      chart.querySelectorAll('[data-depth-page]').forEach(button=>button.onclick=()=>{
        const direction=button.dataset.depthPage;
        page+=Number(direction);
        draw();
        (chart.querySelector('[data-depth-page="'+direction+'"]:enabled')??chart.querySelector('[data-depth-page]:enabled'))?.focus();
      });
    }
    draw();
  }

  root.MapDepthFlow={prepare,geometry,clear,render,showComposition};
})(globalThis);

