(function(root){
  'use strict';
  const E=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const palette=['#5b99c5','#faa256','#badaba','#f0afaf','#c2bfd7','#cde0cc','#f7bfbf','#b1ddf0'];
  const colors=[palette[5],palette[0],palette[4],palette[1],palette[2],palette[7]];
  const names=['D0 静态','D1 逻辑','D2 替身／进程','D3 引擎','D4 界面','未知'];
  const failureColor=palette[3],ink='#6D8193';
  const curve=(a,b)=>'M'+a+'C'+[(a[0]+b[0])/2,a[1],(a[0]+b[0])/2,b[1],...b].join(',');
  const short=(s,n)=>s.length>n?'…'+s.slice(-(n-1)):s;
  // Horizontal scan of an island outline: the extreme intersection x at height y (side +1 right / -1 left).
  function edgeX(points,y,side){
    let best=null;
    for(let i=0;i<points.length;i++){
      const a=points[i],b=points[(i+1)%points.length];
      if((a[1]-y)*(b[1]-y)>0)continue;
      const dy=b[1]-a[1],t=Math.abs(dy)<1e-9?0:(y-a[1])/dy,x=a[0]+t*(b[0]-a[0]);
      if(best===null||(side>0?x>best:x<best))best=x;
    }
    return best;
  }
  const bandPath=(x1,yt1,yb1,x2,yt2,yb2)=>{const m=(x1+x2)/2;return 'M'+x1.toFixed(2)+','+yt1.toFixed(2)+'C'+m.toFixed(2)+','+yt1.toFixed(2)+' '+m.toFixed(2)+','+yt2.toFixed(2)+' '+x2.toFixed(2)+','+yt2.toFixed(2)+'L'+x2.toFixed(2)+','+yb2.toFixed(2)+'C'+m.toFixed(2)+','+yb2.toFixed(2)+' '+m.toFixed(2)+','+yb1.toFixed(2)+' '+x1.toFixed(2)+','+yb1.toFixed(2)+'Z';};
  // Three-layer sankey: test island -> depth divider rail -> product island.
  // Band widths and rail segment heights share one linear scale (count-conserving).
  function depthRailFlows(M,geometry,connections,state,atlas){
    const divider=atlas.divider,railX=divider.x,railW=divider.width,top=64,bottom=atlas.box[3]-32,gap=12;
    let svg='<text class="review-rail-title" x="'+(railX+railW/2)+'" y="33" text-anchor="middle">深度</text>';
    // Split each bundle by its actual depth histogram; test->test pairs are never drawn (none exist in current data).
    const triples=[];
    for(const b of connections.files){
      const sg=geometry.groups.get(b.source),tg=geometry.groups.get(b.target);
      if(!sg||!tg||sg.side!=='test'||tg.side==='test')continue;
      b.histogram.forEach((n,level)=>{if(n>0)triples.push({bundle:b.id,source:b.source,target:b.target,level,count:n});});
    }
    if(!triples.length){
      return svg+'<line x1="'+(railX+railW/2)+'" y1="'+top+'" x2="'+(railX+railW/2)+'" y2="'+bottom+'" stroke="#D8DFE7" stroke-width="1.5" stroke-dasharray="4 5"/><text class="review-rail-label" x="'+(railX+railW/2)+'" y="'+((top+bottom)/2)+'" text-anchor="middle">当前范围无跨岛关联</text>';
    }
    const levelTotals=[0,0,0,0,0,0],outBy=new Map(),inBy=new Map();
    for(const t of triples){levelTotals[t.level]+=t.count;outBy.set(t.source,(outBy.get(t.source)||0)+t.count);inBy.set(t.target,(inBy.get(t.target)||0)+t.count);}
    const total=levelTotals.reduce((a,b)=>a+b,0);
    // The linear scale is bounded by the rail height and by each island's usable port span.
    let k=Math.max(.0005,(bottom-top-gap*5-16)/total);
    const spanOf=name=>{const ys=geometry.groups.get(name).points.map(p=>p[1]);return (Math.max(...ys)-Math.min(...ys))*.9;};
    for(const [name,n] of outBy)k=Math.min(k,spanOf(name)/n);
    for(const [name,n] of inBy)k=Math.min(k,spanOf(name)/n);
    // Rail segments: D0 at the top down to unknown at the bottom; zero-count levels keep a thin tick.
    const segs=[];let stack=0;
    for(let l=0;l<6;l++){const h=levelTotals[l]>0?levelTotals[l]*k:2;segs.push({level:l,y:0,height:h,count:levelTotals[l]});stack+=h;}
    let y=Math.max(top,Math.min((top+bottom-(stack+gap*5))/2,bottom-stack-gap*5));
    for(const s of segs){s.y=y;y+=s.height+gap;}
    for(const s of segs){
      if(s.count>0)svg+='<rect class="review-rail-seg" data-rail-level="'+s.level+'" x="'+railX+'" y="'+s.y.toFixed(2)+'" width="'+railW+'" height="'+s.height.toFixed(2)+'" fill="'+colors[s.level]+'"><title>'+E(names[s.level])+' · '+s.count+' 条跨岛关联（含重复执行及推断）</title></rect>';
      else svg+='<rect x="'+railX+'" y="'+s.y.toFixed(2)+'" width="'+railW+'" height="2" fill="#E2E8EE"><title>'+E(names[s.level])+' · 当前范围 0 条</title></rect>';
      svg+='<text class="review-rail-label" x="'+(railX-8)+'" y="'+(s.y+(s.count>0?s.height/2+4:8)).toFixed(2)+'" text-anchor="end">'+E(names[s.level])+'</text>';
      if(s.count>0&&s.height>=14)svg+='<text class="review-rail-value" x="'+(railX+railW/2)+'" y="'+(s.y+s.height/2+4).toFixed(2)+'" text-anchor="middle">'+s.count+'</text>';
    }
    const segCenter=l=>segs[l].y+segs[l].height/2,centerY=name=>geometry.groups.get(name).y;
    for(const t of triples)t._w=t.count*k;
    // Slot allocation: island ports center the stack; rail slots fill each segment exactly (conservation).
    const srcSlots=new Map(),tgtSlots=new Map(),railIn=new Map(),railOut=new Map();
    const bySource=new Map(),byTarget=new Map();
    for(const t of triples){
      if(!bySource.has(t.source))bySource.set(t.source,[]);bySource.get(t.source).push(t);
      if(!byTarget.has(t.target))byTarget.set(t.target,[]);byTarget.get(t.target).push(t);
    }
    for(const list of bySource.values()){
      list.sort((a,b)=>segCenter(a.level)-segCenter(b.level)||centerY(a.target)-centerY(b.target)||a.target.localeCompare(b.target));
      const g=geometry.groups.get(list[0].source),ys=g.points.map(p=>p[1]),h=Math.max(...ys)-Math.min(...ys),cy=g.y,sum=list.reduce((n,t)=>n+t._w,0);
      let yy=Math.max(cy-.45*h,Math.min(cy-sum/2,cy+.45*h-sum));
      for(const t of list){srcSlots.set(t,[yy,yy+t._w]);yy+=t._w;}
    }
    for(const list of byTarget.values()){
      list.sort((a,b)=>segCenter(a.level)-segCenter(b.level)||centerY(a.source)-centerY(b.source)||a.source.localeCompare(b.source));
      const g=geometry.groups.get(list[0].target),ys=g.points.map(p=>p[1]),h=Math.max(...ys)-Math.min(...ys),cy=g.y,sum=list.reduce((n,t)=>n+t._w,0);
      let yy=Math.max(cy-.45*h,Math.min(cy-sum/2,cy+.45*h-sum));
      for(const t of list){tgtSlots.set(t,[yy,yy+t._w]);yy+=t._w;}
    }
    for(const s of segs){
      let yy=s.y;
      for(const t of triples.filter(t=>t.level===s.level).sort((a,b)=>centerY(a.source)-centerY(b.source)||centerY(a.target)-centerY(b.target))){railIn.set(t,[yy,yy+t._w]);yy+=t._w;}
      yy=s.y;
      for(const t of triples.filter(t=>t.level===s.level).sort((a,b)=>centerY(a.target)-centerY(b.target)||centerY(a.source)-centerY(b.source))){railOut.set(t,[yy,yy+t._w]);yy+=t._w;}
    }
    const portX=(name,side,yy)=>{const g=geometry.groups.get(name),x=edgeX(g.points,yy,side);return (x===null?g.x:x-side*4).toFixed(2);};
    for(const t of triples){
      const s1=srcSlots.get(t),s2=tgtSlots.get(t),r1=railIn.get(t),r2=railOut.get(t);
      const title=atlas.byGroup.get(t.source).label+' → '+atlas.byGroup.get(t.target).label+' · '+names[t.level]+'\n'+t.count+' 条关联条目（含重复执行及推断）';
      const active=state.bundle===t.bundle,opacity=state.bundle?(active?.92:.06):.45;
      const hit=t._w<6?' stroke="transparent" stroke-width="7"':'';
      svg+='<g class="review-flow" role="button" tabindex="0" data-pick-bundle="'+E(t.bundle)+'" data-triple="'+E(t.bundle+'@'+t.level)+'" data-flow-level="'+t.level+'" data-flow-count="'+t.count+'" data-flow-width="'+t._w.toFixed(3)+'" aria-pressed="'+active+'"><title>'+E(title)+'</title>'
        +'<path d="'+bandPath(Number(portX(t.source,1,(s1[0]+s1[1])/2)),s1[0],s1[1],railX,r1[0],r1[1])+'" fill="'+colors[t.level]+'" fill-opacity="'+opacity+'"'+hit+'/>'
        +'<path d="'+bandPath(railX+railW,r2[0],r2[1],Number(portX(t.target,-1,(s2[0]+s2[1])/2)),s2[0],s2[1])+'" fill="'+colors[t.level]+'" fill-opacity="'+opacity+'"'+hit+'/></g>';
    }
    return svg;
  }
  function render(ctx){
    const {M,state,view,render,selectFile,selectTopic,selectBundle,stopMapPlayback,mapCutoffInfo,eventIndex}=ctx,$=id=>document.getElementById(id),atlas=M.atlas;
    const snapshot=root.PytestDepth.update(ctx),{stats}=snapshot,info=mapCutoffInfo(),agg=snapshot.aggregate;
    // Restrict paths to rows supporting the selected file, so the rail never invents a cross-product.
    const topic=view.topic,content=ReviewMapModel.content(agg,state.file,M,topic);
    const connections=ReviewMapModel.bundles(M,content),bundle=connections.files.find(b=>b.id===state.bundle);
    const bundleFiles=new Set(bundle?bundle.pairs.flatMap(p=>[p.source,p.target]):[]);
    const mode=state.mapMode,geometry=ReviewAreaLayout.layout(M,stats,mode==='structure');
    M.activeAreaGeometry=geometry;
    const position=key=>geometry.cells.get(key)??atlas.positions.get(key);
    const focused=Boolean(state.file||topic||bundle),relevant=bundle?bundleFiles:content.related;
    const host=$('file-map'),fit=state.mapBox??atlas.box,projection=Math.min(host.clientWidth/fit[2],host.clientHeight/fit[3]);
    const labelScale=Math.min(1.6,Math.max(1,8.5/(16*projection))); 
    let svg='<svg class="map-interaction review-map-flat" style="--map-label-scale:'+labelScale+'" viewBox="'+fit.join(' ')+'" role="group" aria-label="验证内容矩阵、测试文件与项目文件的关联地图"><defs><pattern id="review-unknown" width="4" height="4" patternUnits="userSpaceOnUse"><rect width="4" height="4" fill="#F4F5F7"/><path d="M0 4L4 0" stroke="#C4CBD4"/></pattern></defs>';
    const sides=[['test','测试范围'],['product','项目文件']];
    for(const [side,title] of sides){const groups=atlas.groups.filter(g=>g.side===side);if(!groups.length)continue;
      const x=Math.min(...groups.map(g=>g.x-g.radius)),n=[...stats.values()].filter(s=>s.file.side===side).length;
      svg+='<text class="review-map-heading" x="'+x+'" y="33">'+title+'<tspan class="review-map-sub"> / '+n+'</tspan></text>';

    }
    // Two-stage sankey flows are drawn first so the islands naturally cover their tips.
    if($('show-refs').checked&&!state.file)svg+=depthRailFlows(M,geometry,connections,state,atlas);
    // The whole file region now carries area and dominant-layer color; no node glyphs.
    const visibleCells=[...geometry.cells.values()],visibleKeys=new Set(visibleCells.map(c=>c.key));
    for(const c of visibleCells){
      const s=stats.get(c.key),h=s.histogram,dominant=h.some(Boolean)?h.indexOf(Math.max(...h)):null;
      const selected=state.file===c.key,dim=focused&&!relevant.has(c.key)&&!selected,fill=!s.count?'#F0F2F4':$('show-types').checked?colors[dominant]:palette[0];
      const bad=s.failures.reduce((a,b)=>a+b,0),title=s.file.path+'\n'+s.count+' 个关联条目（含推断）'+(dominant!=null?' · 主导层级 '+names[dominant]:' · 当前范围无已定位执行条目')+'\n面积 = 最小保留面积 + 次数 × 全局固定比例尺'+(bad?'\n'+bad+' 个失败／错误条目':'');
      svg+='<path class="review-territory" role="button" tabindex="0" data-file="'+E(c.key)+'" data-territory-file="'+E(c.key)+'" data-territory-group="'+E(c.group)+'" data-area-count="'+s.count+'" data-target-area="'+c.targetArea+'" data-actual-area="'+c.area+'" data-area-error="'+Math.abs(c.area-c.targetArea)/c.targetArea+'" d="'+c.path+'" fill="'+fill+'" fill-opacity="'+(dim?.18:s.count?.82:1)+'" stroke="'+(selected?'#365F7D':'#94AABD')+'" stroke-width="'+(selected?2:.65)+'" vector-effect="non-scaling-stroke"><title>'+E(title)+'</title></path>';
      if(bad)svg+='<path class="review-error-mark" d="M'+(c.x-3)+','+(c.y-3)+'l6,6m-6,0l6,-6" stroke="'+failureColor+'" stroke-width="1.6" vector-effect="non-scaling-stroke" pointer-events="none"><title>'+bad+' 个失败／错误条目</title></path>';
      const xs=c.points.map(p=>p[0]),ys=c.points.map(p=>p[1]),cellW=Math.max(...xs)-Math.min(...xs),cellH=Math.max(...ys)-Math.min(...ys),showName=cellW*projection>=44&&cellH*projection>=22,showCount=mode==='count'||Math.min(cellW,cellH)*projection>=11;
      if(showName)svg+='<text class="review-file-label" x="'+c.x+'" y="'+(c.y-2*labelScale)+'" text-anchor="middle" pointer-events="none">'+E(short(s.file.path.split('/').at(-1),Math.max(8,Math.floor(cellW/(6.2*labelScale)))))+'</text>';
      if(showCount)svg+='<text class="review-count" x="'+c.x+'" y="'+(showName?c.y+11*labelScale:c.y+3)+'" text-anchor="middle" pointer-events="none">'+s.count+'</text>';
    }
    for(const g of geometry.groups.values()){
      svg+='<path class="review-area-island" d="'+g.path+'" fill="none" stroke="#94AABD" stroke-width=".65" vector-effect="non-scaling-stroke" pointer-events="none"/>';
      const y=Math.max(...g.points.map(p=>p[1]))+20;
      svg+='<text class="review-island-label" x="'+g.x+'" y="'+y+'" text-anchor="middle"><title>'+E(g.label)+' · '+g.method+' · 最大面积误差 '+(g.error*100).toFixed(2)+'%</title>'+E(g.side==='test'?g.label:short(g.label.split('/').at(-1),Math.max(10,Math.floor((g.radius*2+16)/(7*labelScale)))))+'</text>';
    }
    if($('show-refs').checked&&state.file){
      // Detail: only a selected file's actual pairs.
      for(const e of content.fileLinks){const a=position(e.source),b=position(e.target);if(!a||!b||!stats.has(e.source)||!stats.has(e.target))continue;
        svg+='<path class="review-file-link" data-file-link="'+E(e.source+'→'+e.target)+'" data-source-file="'+E(e.source)+'" data-target-file="'+E(e.target)+'" d="'+curve([a.x,a.y],[b.x,b.y])+'" fill="none" stroke="'+palette[0]+'" stroke-width="1.6" opacity=".7" pointer-events="none"/>';
      }
    }
    svg+='</svg>';
    host.innerHTML=svg;
    $('map-legend').innerHTML=names.map((name,i)=>'<span class="key"><i class="swatch" style="background:'+colors[i]+'"></i>'+name+'</span>').join('')+'<span class="key"><i class="swatch" style="background:'+failureColor+'"></i>失败／错误</span>';
    $('map-size-key').hidden=mode==='structure';
    const sample=[25,100,400],areaScale=Math.min(1,18/Math.sqrt(geometry.minimum+geometry.unit*400));
    $('map-size-key').innerHTML='<svg viewBox="0 0 180 42" aria-label="面积比例尺">'+sample.map((n,i)=>{const size=Math.sqrt(geometry.minimum+geometry.unit*n)*areaScale;return '<rect x="'+(25+i*62-size/2)+'" y="'+(25-size)+'" width="'+size+'" height="'+size+'" fill="'+palette[0]+'"/><text x="'+(25+i*62)+'" y="39" text-anchor="middle">'+n+'</text>';}).join('')+'</svg>';
    $('map-size-key').title='地块面积 = 最小保留面积 '+geometry.minimum+' + 条目次数 × '+geometry.unit.toFixed(4)+'；不同岛和轮次使用同一尺度';
    $('map-caption').textContent=stats.size+' 文件';
    $('file-index-caption').textContent=stats.size+' 文件';
    $('file-index').innerHTML=fileTree(M,state,stats,labelScale);
    $('clear-file').hidden=!state.file&&!state.edge&&!state.bundle;
    document.querySelectorAll('[data-map-mode]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.mapMode===mode)));
    const indexHost=$('file-index'),tree=indexHost.querySelector('.review-file-tree');
    tree.scrollTop=state.treeScroll;
    tree.onscroll=()=>{state.treeScroll=tree.scrollTop;};
    indexHost.onclick=e=>{if(state.dragged)return;const toggle=e.target.closest('[data-toggle-class]');if(toggle){const key=toggle.dataset.toggleClass;if(state.openClasses.has(key))state.openClasses.delete(key);else state.openClasses.add(key);state.treeScroll=tree.scrollTop;render();return;}const expand=e.target.closest('[data-expand-tree]');if(expand){state.openClasses.clear();if(expand.dataset.expandTree==='all')for(const g of atlas.groups.filter(g=>g.side==='test'))state.openClasses.add(g.name);render();return;}const fileRow=e.target.closest('[data-tree-file]');if(fileRow){state.treeScroll=tree.scrollTop;selectFile(fileRow.dataset.treeFile);return;}};
    host.onclick=e=>{if(state.dragged)return;const bundle=e.target.closest('[data-pick-bundle]');if(bundle){selectBundle(bundle.dataset.pickBundle);return;}const file=e.target.closest('[data-file],[data-territory-file]'),topic=e.target.closest('[data-pick-topic]');if(file)selectFile(file.dataset.file??file.dataset.territoryFile);else if(topic)selectTopic(topic.dataset.pickTopic);};
    host.onpointerover=e=>{const f=e.target.closest?.('[data-triple]');if(!f)return;for(const el of host.querySelectorAll('[data-triple="'+f.dataset.triple+'"]'))el.classList.add('is-hot');};
    host.onpointerout=e=>{const f=e.target.closest?.('[data-triple]');if(!f)return;for(const el of host.querySelectorAll('[data-triple="'+f.dataset.triple+'"]'))el.classList.remove('is-hot');};
    const el=host.querySelector('svg'),setBox=box=>{state.mapBox=box;el.setAttribute('viewBox',box.join(' '));};
    el.addEventListener('wheel',e=>{if(e.target.closest('foreignObject'))return;e.preventDefault();const box=state.mapBox??atlas.box,k=e.deltaY>0?1.13:.885;if(box[2]*k<150||box[2]*k>atlas.box[2]*4)return;const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(el.getScreenCTM().inverse());setBox([p.x+(box[0]-p.x)*k,p.y+(box[1]-p.y)*k,box[2]*k,box[3]*k]);},{passive:false});
    let drag=null;
    el.onpointerdown=e=>{if(e.button!==0||e.target.closest('[data-file],[data-territory-file],[data-pick-bundle],foreignObject'))return;stopMapPlayback();drag={x:e.clientX,y:e.clientY,box:[...(state.mapBox??atlas.box)]};state.dragged=false;el.setPointerCapture(e.pointerId);};
    el.onpointermove=e=>{if(!drag)return;const m=el.getScreenCTM(),dx=(e.clientX-drag.x)/m.a,dy=(e.clientY-drag.y)/m.d;if(Math.abs(dx)+Math.abs(dy)>3)state.dragged=true;setBox([drag.box[0]-dx,drag.box[1]-dy,drag.box[2],drag.box[3]]);};
    el.onpointerup=()=>{drag=null;setTimeout(()=>{state.dragged=false;},0);};el.onpointercancel=()=>{drag=null;state.dragged=false;};
  }
  function fileTree(M,state,stats,labelScale){
    const groups=M.atlas.groups.filter(g=>g.side==='test'),max=Math.max(1,M.reviewScale.matrix);
    const cells=hist=>'<span class="tree-heat">'+hist.map((n,i)=>'<i data-tree-cell="'+i+'" data-cell-count="'+n+'" style="background:'+(n?'rgba(91,153,197,'+(.18+.82*Math.log1p(n)/Math.log1p(max))+')':'#EEF1F4')+'" title="'+E(names[i]+' · '+n)+'"></i>').join('')+'</span>';
    let html='<div class="review-tree-wrap" style="--tree-font:'+Math.max(17,15*labelScale)+'px"><div class="tree-toolbar"><span>文件</span><span class="tree-columns">'+['D0','D1','D2','D3','D4','?'].map(x=>'<b>'+x+'</b>').join('')+'</span><button data-expand-tree="all" title="展开全部">＋</button><button data-expand-tree="none" title="收起全部">−</button></div><div class="review-file-tree">';
    for(const g of groups){const h=[0,0,0,0,0,0];for(const f of g.files){const s=stats.get(f.path.toLowerCase());if(s)s.histogram.forEach((n,i)=>h[i]+=n);}
      const open=state.openClasses.has(g.name);html+='<div class="tree-class" data-tree-class="'+E(g.name)+'"><button class="tree-class-row" data-toggle-class="'+E(g.name)+'" aria-expanded="'+open+'"><span class="tree-file-name">'+(open?'▾ ':'▸ ')+E(g.label)+'<small>'+g.files.length+'</small></span>'+cells(h)+'</button>';
      if(open)for(const f of g.files){const key=f.path.toLowerCase(),s=stats.get(key),hist=s?.histogram??[0,0,0,0,0,0],count=s?.count??0;
        html+='<button class="tree-file-row'+(state.file===key?' is-selected':'')+(count?'':' no-evidence')+'" data-tree-file="'+E(key)+'" aria-pressed="'+(state.file===key)+'" title="'+E(f.path+' · '+count+' 个条目'+(!s?' · 当前时点／会话未显示此文件':!count?' · 当前范围无已定位执行条目':''))+'"><span class="tree-file-name">'+E(f.path.split('/').at(-1))+'</span>'+cells(hist)+'</button>';
      }html+='</div>';
    }
    return html+'</div></div>';
  }
  root.TestMapView={render,colors,names,palette};
})(globalThis);
