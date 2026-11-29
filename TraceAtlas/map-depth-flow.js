(function(root){
  'use strict';

  const missing='unmapped';
  const labels=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
  const sum=paths=>paths.reduce((total,path)=>total+path.weight,0);
  const n=value=>+value.toFixed(3);
  const bandsOf=()=>[0,0,0,0,0,0];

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
      records.push({row,source,from:test.atlasGroup,level:row.item.level??5,targets:targets.length?targets:[missing]});
    }
    return records;
  }

  function collect(records,stats,file){
    const paths=new Map();
    for(const record of records)for(const target of record.targets){
      if(file&&record.source!==file&&target!==file)continue;
      const from=file?record.source:record.from,to=file||target===missing?target:stats.get(target).file.atlasGroup;
      const key=JSON.stringify([from,to]);
      if(!paths.has(key))paths.set(key,{key,from,to,weight:0,depths:new Set()});
      const path=paths.get(key),amount=1/record.targets.length;
      path.weight+=amount;path.depths.add(record.level);
    }
    return [...paths.values()];
  }

  function prepare(rows,stats){
    const records=recordsFor(rows,stats);
    return {records,routes:collect(records,stats,null)};
  }

  function compositionFor(records,stats,atlas,state){
    const selection=state.file?{kind:'file',key:state.file}:state.depthSelection;
    if(!selection)return null;
    const {kind,key}=selection;
    const names=id=>id===missing?'无目标映射':stats.get(id)?.file.path??atlas.byGroup.get(id)?.label??id;
    const route=kind==='route'?JSON.parse(key):null;
    const group=kind==='island'?atlas.byGroup.get(key):null;
    const testFile=kind==='file'&&stats.get(key)?.file.side==='test';
    const title=route?route.map(names).join(' → '):names(key);
    const totals=bandsOf(),evidence=[],depth=state.depthFilter;
    for(const record of records){
      let matches;
      if(route){
        matches=record.from===route[0]&&record.targets.some(target=>(stats.get(target)?.file.atlasGroup??missing)===route[1]);
      }else if(group?.side==='test'){
        matches=record.from===key;
      }else if(group){
        matches=record.targets.some(target=>stats.get(target)?.file.atlasGroup===key);
      }else{
        matches=testFile?record.source===key:record.targets.includes(key);
      }
      if(!matches)continue;
      totals[record.level]++;
      if(depth===record.level)evidence.push(record.row);
    }
    return {title,totals,evidence,depth};
  }

  function islandPort({coastline},side){
    const low=Math.min(...coastline.map(([,y])=>y)),high=Math.max(...coastline.map(([,y])=>y));
    return {y:(low+high)/2,capacity:(high-low)*.64,x(y){
      const edges=[];
      for(let i=0;i<coastline.length;i++){
        const [ax,ay]=coastline[i],[bx,by]=coastline[(i+1)%coastline.length];
        if(y>=Math.min(ay,by)&&y<=Math.max(ay,by)&&ay!==by)edges.push(ax+(bx-ax)*(y-ay)/(by-ay));
      }
      return side===1?Math.max(...edges):Math.min(...edges);
    }};
  }

  function allocate(groups,node,other,scale){
    const slots=new Map();
    for(const paths of groups.values()){
      let y=node(paths[0]).y-sum(paths)*scale/2;
      paths.sort((a,b)=>other(a).y-other(b).y);
      for(const path of paths){slots.set(path,y);y+=path.weight*scale;}
    }
    return slots;
  }

  function band(start,end,coast,w){
    const [left,right]=coast,mid=(left+right)/2,[x1,y1,x1Bottom]=start,[x2,y2,x2Bottom]=end;
    return 'M'+n(x1)+','+n(y1)+' L'+n(left)+','+n(y1)+' C'+n(mid)+','+n(y1)+' '+n(mid)+','+n(y2)+' '+n(right)+','+n(y2)+' L'+n(x2)+','+n(y2)+
      ' L'+n(x2Bottom)+','+n(y2+w)+' L'+n(right)+','+n(y2+w)+' C'+n(mid)+','+n(y2+w)+' '+n(mid)+','+n(y1+w)+' '+n(left)+','+n(y1+w)+' L'+n(x1Bottom)+','+n(y1+w)+'Z';
  }

  function render({scope,stats,state,layout,footprints,atlas,colors,escape,show}){
    const selected=state.file,{records,routes}=scope;
    const composition=compositionFor(records,stats,atlas,state);
    if(!show)return {ribbons:'',terminal:'',composition};
    const paths=selected?collect(records,stats,selected):routes;
    const terminal={x:()=>layout.coast[1]+12,y:layout.terminalY,capacity:12};
    const from=new Map(),to=new Map();
    function port(id,side){
      if(id===missing)return terminal;
      if(!selected)return islandPort(footprints.get(id),side);
      const {x,y,r}=layout.positions.get(id);
      return {x:()=>x+side*r*.84,y,capacity:r*.95};
    }
    for(const path of paths){
      if(!from.has(path.from))from.set(path.from,port(path.from,1));
      if(!to.has(path.to))to.set(path.to,port(path.to,-1));
    }
    const source=path=>from.get(path.from),target=path=>to.get(path.to);
    const sources=groupBy(paths,p=>p.from),targets=groupBy(paths,p=>p.to);
    let scale=paths.length?150/sum(paths):0;
    for(const set of sources.values())scale=Math.min(scale,source(set[0]).capacity/sum(set));
    for(const set of targets.values())scale=Math.min(scale,target(set[0]).capacity/sum(set));
    const left=allocate(sources,source,target,scale),right=allocate(targets,target,source,scale);
    const name=id=>id===missing?'无目标映射':selected?stats.get(id).file.path:atlas.byGroup.get(id).label;
    const ribbons=paths.sort((a,b)=>b.weight-a.weight).map(path=>{
      const w=path.weight*scale,a=left.get(path),b=right.get(path);
      const start=[source(path).x(a)-.6,a,source(path).x(a+w)-.6];
      const end=[target(path).x(b)+.6,b,target(path).x(b+w)+.6];
      const title=name(path.from)+' → '+name(path.to)+' · '+labels.format(path.weight)+' 执行条目权重';
      const hit=w<3?' stroke="transparent" stroke-width="3"':'';
      const focus=state.depthSelection;
      const matches=!focus||selected||(focus.kind==='route'?focus.key===path.key:[path.from,path.to].includes(focus.key));
      const depth=state.depthFilter;
      const active=depth!=null&&matches&&path.depths.has(depth);
      const faded=!matches||(depth!=null&&!active);
      const action=selected?'':' data-depth-route="'+escape(path.key)+'" role="button" tabindex="0" aria-label="'+escape(title)+'"';
      return '<g class="flat-depth-route'+(active?' is-active':'')+(faded?' is-muted':'')+'" data-flow-weight="'+path.weight+'"'+action+' fill="'+(active?colors[depth]:'#89a1a9')+'"><title>'+escape(title)+'</title><path d="'+band(start,end,layout.coast,w)+'"'+hit+'/></g>';
    }).join('');
    const terminalLabel=to.has(missing)?'<g class="flat-depth-missing"><rect x="'+terminal.x()+'" y="'+(terminal.y-9)+'" width="82" height="18" rx="4"/><text x="'+(terminal.x()+41)+'" y="'+(terminal.y+4)+'">无目标映射</text></g>':'';
    return {ribbons,terminal:terminalLabel,composition};
  }

  function showComposition(host,composition,colors,names,escape,select,close){
    host.hidden=!composition;
    if(!composition){host.innerHTML='';return;}
    const {title,totals,depth}=composition;
    const size=totals.reduce((a,b)=>a+b,0);
    const control=(count,level)=>' data-composition-level="'+level+'" aria-pressed="'+(depth===level)+'" title="'+escape(names[level])+' · '+count+'"';
    const segment=(count,level)=>count?'<button'+control(count,level)+' style="flex:'+count+';background:'+colors[level]+'"></button>':'';
    const breakdown=totals.map((count,level)=>'<button'+control(count,level)+(!count?' disabled':'')+'><i style="background:'+colors[level]+'"></i>'+escape(names[level].split(' ')[0])+' <b>'+count+'</b></button>').join('');
    host.innerHTML='<div class="depth-panel-head"><div><h3>执行深度</h3><div class="depth-context" title="'+escape(title)+'">'+escape(title)+' · '+size+' 条执行</div></div><button id="depth-inspector-close" class="quiet" aria-label="关闭深度构成">×</button></div>'
      +(size?'<div class="depth-composition">'+totals.map(segment).join('')+'</div>':'')+'<div class="depth-counts">'+breakdown+'</div>';
    host.querySelector('#depth-inspector-close').onclick=close;
    host.querySelectorAll('button[data-composition-level]').forEach(b=>b.onclick=()=>select(Number(b.dataset.compositionLevel)));
  }

  root.MapDepthFlow={prepare,render,showComposition};
})(globalThis);
