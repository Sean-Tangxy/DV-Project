
(function(root){
  'use strict';
  const E=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const colors=['#c6d0db','#8faac6','#567da8','#2d5584','#173357','#dfd9cc'];
  const names=['静态','单元','模拟','系统','端到端','未知'];
  const baseline=2.5;
  const testHeight=level=>4+(level??0)*12;
  const productHeight=(sum,ceiling)=>baseline+Map3D.maxHeight*sum/ceiling;
  const rgbHex=color=>'#'+color.map(v=>Math.round(v*255).toString(16).padStart(2,'0')).join('');
  const depthRGB=colors.map(color=>[1,3,5].map(i=>parseInt(color.slice(i,i+2),16)/255));
  function blendedDepth(histogram,count){
    if(!count)return '#c9d2dd';
    return rgbHex([0,1,2].map(channel=>histogram.reduce((sum,n,i)=>sum+n*depthRGB[i][channel],0)/count));
  }
  let renderer,createAttempted=false;
  const hex=(x,y,r,flat=1)=>Array.from({length:6},(_,i)=>{const a=(i*60-30)*Math.PI/180;return [x+r*Math.cos(a),y+r*Math.sin(a)*flat];});
  const pts=a=>a.map(p=>p.join(',')).join(' ');
  function hull(ps){
    ps.sort((a,b)=>a[0]-b[0]||a[1]-b[1]);const cross=(a,b,c)=>(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
    const half=xs=>{const h=[];for(const p of xs){while(h.length>1&&cross(h.at(-2),h.at(-1),p)<=0)h.pop();h.push(p);}return h.slice(0,-1);};
    return half(ps).concat(half([...ps].reverse()));
  }
  const mean=points=>[0,1].map(axis=>points.reduce((sum,p)=>sum+p[axis],0)/points.length);
  function packIslandFiles(files,regular=false){
    const nodes=[];
    const gap=4.5,padding=9;
    if(regular||files.length>64){
      const radius=Math.max(...files.map(f=>f.r)),pitch=2*radius+gap,columns=Math.ceil(Math.sqrt(files.length));
      for(const [i,{key,r}] of files.entries()){
        const row=Math.floor(i/columns);
        nodes.push({key,r,x:(i%columns+row%2/2)*pitch,y:row*pitch*Math.sqrt(3)/2});
      }
      const width=Math.max(...nodes.map(n=>n.x+n.r))+padding+radius;
      const height=Math.max(...nodes.map(n=>n.y+n.r))+padding+radius;
      return {nodes,x0:-radius-padding,y0:-radius-padding,width:width+padding,height:height+padding};
    }
    // Use only the stable relative direction from seed (recentered to current subset),
    // and pack tightly from origin so partial-turn islands never have internal voids.
    const cx=files.reduce((s,f)=>s+(f.seed?.x??0),0)/files.length;
    const cy=files.reduce((s,f)=>s+(f.seed?.y??0),0)/files.length;
    const ordered=[...files].sort((a,b)=>b.r-a.r||a.index-b.index);
    const clear=(x,y,r)=>nodes.every(node=>Math.hypot(x-node.x,y-node.y)>=r+node.r+gap);
    for(const {key,r,seed,index} of ordered){
      const dx=(seed?.x??0)-cx,dy=(seed?.y??0)-cy;
      const prefAngle=(dx||dy)?Math.atan2(dy,dx):index*2.39996323;
      let x=0,y=0;
      if(nodes.length&&!clear(0,0,r)){
        search: for(let dist=r+gap;dist<600;dist+=3.5){
          const steps=Math.max(12,Math.ceil(2*Math.PI*dist/5));
          for(let s=0;s<steps;s++){
            // Sweep symmetrically outward from preferred direction to preserve relative orientation
            const dir=(s%2===0?1:-1)*Math.ceil(s/2);
            const a=prefAngle+dir*(2*Math.PI/steps);
            const tx=dist*Math.cos(a),ty=dist*Math.sin(a);
            if(clear(tx,ty,r)){x=tx;y=ty;break search;}
          }
        }
      }
      nodes.push({key,x,y,r});
    }
    const x0=Math.min(...nodes.map(n=>n.x-n.r))-padding,y0=Math.min(...nodes.map(n=>n.y-n.r))-padding;
    const width=Math.max(...nodes.map(n=>n.x+n.r))+padding-x0;
    const height=Math.max(...nodes.map(n=>n.y+n.r))+padding-y0;
    return {nodes,x0,y0,width,height};
  }

  function orderShore(test,product,routes){
    const left=test.slice(),right=product.slice();
    // Weighted barycentric sweeps avoid pairwise crossing counts per swap.
    const neighbors=new Map();
    for(const route of routes){
      for(const [a,b] of [[route.from,route.to],[route.to,route.from]]){
        if(!neighbors.has(a))neighbors.set(a,[]);
        neighbors.get(a).push({id:b,weight:route.weight});
      }
    }
    for(let pass=0;pass<5;pass++)for(const [order,opposite] of [[left,right],[right,left]]){
      const ranks=new Map(opposite.map((island,i)=>[island.group.name,i]));
      const scores=new Map(order.map((island,i)=>{
        let sum=0,weight=0;
        for(const edge of neighbors.get(island.group.name)??[])if(ranks.has(edge.id)){
          sum+=ranks.get(edge.id)*edge.weight;weight+=edge.weight;
        }
        return [island,weight?sum/weight:i];
      }));
      order.sort((a,b)=>scores.get(a)-scores.get(b));
    }
    return [left,right];
  }

  const mapAspect=host=>host.clientHeight?Math.max(.45,Math.min(3,Math.round(host.clientWidth/host.clientHeight*20)/20)):1;
  const hash01=str=>{let h=2166136261>>>0;for(let i=0;i<str.length;i++){h^=str.charCodeAt(i);h=Math.imul(h,16777619);}return (h>>>0)/4294967296;};

  function relaxArchipelago(islands,routes,history,coast,hasTerminal,layout){
    const byName=new Map(islands.map(island=>[island.group.name,island]));
    function setPosition(island,x,y){
      island.x=x;island.y=y;
      const {width,height,slotWidth}=island;
      const margin=(slotWidth-width)/2;
      island.slot=[x-margin-8,y-8,x+width+margin+8,y+height+25];
      island.footprint=island.shape.map(([a,b])=>[x+a,y+b]);
    }
    const overlap=(a,b)=>a[0]<b[2]&&a[2]>b[0]&&a[1]<b[3]&&a[3]>b[1];
    for(const island of islands)setPosition(island,island.targetX,island.targetY);
    if(!islands.length)return {coast,box:[0,-44,260,180]};

    const activeEdges=routes.length?routes:history;
    const weights=new Map(islands.map(island=>[island,[]]));
    const edgeMap=new Map();
    for(const r of history){const k=r.from+'|'+r.to;edgeMap.set(k,(edgeMap.get(k)??0)+r.weight*0.25);}
    for(const r of routes){const k=r.from+'|'+r.to;edgeMap.set(k,(edgeMap.get(k)??0)+r.weight);}
    let maxW=1;
    for(const [k,w] of edgeMap){
      const [from,to]=k.split('|'),a=byName.get(from),b=byName.get(to);
      if(a&&b){weights.get(a).push({other:b,weight:w});weights.get(b).push({other:a,weight:w});if(w>maxW)maxW=w;}
    }

    const leftIslands=islands.filter(i=>i.group.side==='test');
    const rightIslands=islands.filter(i=>i.group.side!=='test');
    const clampShore=island=>{
      const margin=(island.slotWidth-island.width)/2;
      if(island.group.side==='test'){
        const maxX=coast[0]-island.width-Math.max(0,margin*0.4);
        if(island.x>maxX)island.x=maxX;
      }else{
        const minX=coast[1]+Math.max(0,margin*0.4);
        if(island.x<minX)island.x=minX;
      }
      if(island.y<0)island.y=0;
    };

    // Fast 24-step 2D organic relaxation: barycenter alignment + organic depth spring + 2D overlap repulsion + corridor clearance.
    for(let iter=0;iter<24;iter++){
      const damp=iter<14?0.34:0.2;
      // 1. Cross-shore Y attraction + organic target anchor spring
      for(const island of islands){
        let fy=(island.targetY-island.y)*0.16;
        let fx=(island.targetX-island.x)*0.22;
        const links=weights.get(island);
        if(links.length){
          let sumY=0,sumW=0;
          for(const {other,weight} of links){sumY+=(other.y+other.height/2)*weight;sumW+=weight;}
          const desiredY=sumY/sumW-island.height/2;
          fy+=(desiredY-island.y)*0.32;
        }
        island.x+=fx*damp;
        island.y+=fy*damp;
        clampShore(island);
        setPosition(island,island.x,island.y);
      }

      // 2. Same-shore 2D overlap repulsion
      for(const shore of [leftIslands,rightIslands]){
        for(let i=0;i<shore.length;i++){
          for(let j=i+1;j<shore.length;j++){
            const a=shore[i],b=shore[j];
            if(!overlap(a.slot,b.slot))continue;
            const ox=Math.min(a.slot[2],b.slot[2])-Math.max(a.slot[0],b.slot[0]);
            const oy=Math.min(a.slot[3],b.slot[3])-Math.max(a.slot[1],b.slot[1]);
            const acx=a.x+a.width/2,acy=a.y+a.height/2;
            const bcx=b.x+b.width/2,bcy=b.y+b.height/2;
            if(oy<=ox*1.15){
              const push=(oy/2+2)*(acy<=bcy?-1:1);
              a.y+=push;b.y-=push;
            }else{
              const push=(ox/2+2)*(acx<=bcx?-1:1);
              a.x+=push;b.x-=push;
            }
            clampShore(a);clampShore(b);
            setPosition(a,a.x,a.y);setPosition(b,b.x,b.y);
          }
        }
      }

      // 3. Zero-occlusion ribbon exit corridor clearance (O(E * N) fast AABB check)
      for(const r of activeEdges){
        const a=byName.get(r.from),b=byName.get(r.to);
        const halfBand=Math.min(18,Math.max(4,r.weight/maxW*14))+5;
        if(a&&a.x+a.width<coast[0]-4){
          const cy=a.y+a.height/2,corr=[a.x+a.width+2,cy-halfBand,coast[0],cy+halfBand];
          for(const other of leftIslands){
            if(other===a||!overlap(corr,other.slot))continue;
            const ocy=other.y+other.height/2;
            const shift=ocy>=cy?(corr[3]-other.slot[1]+4):-(other.slot[3]-corr[1]+4);
            other.y+=shift*0.65;
            if(Math.abs(shift)>24)a.x=Math.min(coast[0]-a.width,a.x+14);
            clampShore(other);clampShore(a);
            setPosition(other,other.x,other.y);setPosition(a,a.x,a.y);
          }
        }
        if(b&&b.x>coast[1]+4){
          const cy=b.y+b.height/2,corr=[coast[1],cy-halfBand,b.x-2,cy+halfBand];
          for(const other of rightIslands){
            if(other===b||!overlap(corr,other.slot))continue;
            const ocy=other.y+other.height/2;
            const shift=ocy>=cy?(corr[3]-other.slot[1]+4):-(other.slot[3]-corr[1]+4);
            other.y+=shift*0.65;
            if(Math.abs(shift)>24)b.x=Math.max(coast[1],b.x-14);
            clampShore(other);clampShore(b);
            setPosition(other,other.x,other.y);setPosition(b,b.x,b.y);
          }
        }
      }
    }

    // Final overlap cleanup pass so no two island polygons or labels ever touch
    for(let pass=0;pass<20;pass++){
      let dirty=false;
      for(const shore of [leftIslands,rightIslands]){
        for(let i=0;i<shore.length;i++)for(let j=i+1;j<shore.length;j++){
          const a=shore[i],b=shore[j];
          if(!overlap(a.slot,b.slot))continue;
          dirty=true;
          const oy=Math.min(a.slot[3],b.slot[3])-Math.max(a.slot[1],b.slot[1]);
          const dir=(a.y+a.height/2)<=(b.y+b.height/2)?-1:1;
          a.y+=dir*(oy/2+4);b.y-=dir*(oy/2+4);
          clampShore(a);clampShore(b);
          setPosition(a,a.x,a.y);setPosition(b,b.x,b.y);
        }
      }
      if(!dirty)break;
    }

    // Normalize top padding neatly to y >= 0
    const minY=Math.min(...islands.map(i=>i.y));
    if(minY>10||minY<0){
      const dy=minY<0?-minY:-(minY-6);
      for(const island of islands)setPosition(island,island.x,island.y+dy);
    }

    const contentBottom=Math.max(90,...islands.map(i=>i.slot[3]));
    layout.terminalY=contentBottom+14;
    const termBox=[layout.terminalX-2,layout.terminalY-11,layout.terminalX+84,layout.terminalY+11];
    const left=Math.min(...islands.map(i=>i.slot[0]),...(hasTerminal?[termBox[0]]:[]));
    const right=Math.max(...islands.map(i=>i.slot[2]),...(hasTerminal?[termBox[2]]:[]));
    const bottom=Math.max(contentBottom,hasTerminal?layout.terminalY+12:0);
    return {coast,box:[left-24,-52,right-left+48,52+bottom+16]};
  }

  const flatLayouts=new WeakMap(),flatSkeletons=new WeakMap(),flowScopes=new WeakMap();
  function cachedFlow(aggregate,stats){
    if(!flowScopes.has(aggregate))flowScopes.set(aggregate,root.MapDepthFlow.prepare(aggregate.rows,stats));
    return flowScopes.get(aggregate);
  }
  function terminalSkeleton(ctx){
    if(ctx.flatHistory?.stats)return ctx.flatHistory;
    const {M,eventIndex}=ctx;
    if(!flatSkeletons.has(M)){
      const stats=TestEvidence.metrics(M,{index:Infinity,event:{time:new Date(8640000000000000).toISOString()}},eventIndex,'all').stats;
      for(const [key,file] of M.files)if(!stats.has(key))stats.set(key,{file,count:0});
      flatSkeletons.set(M,{stats,routes:[],groups:new Set(M.atlas.groups.map(group=>group.name))});
    }
    return flatSkeletons.get(M);
  }
  function layoutFlatDepth(atlas,currentStats,skeletonStats,skeletonRoutes,currentRoutes,turnFilePeak=1){
    const cur=currentStats??skeletonStats;
    const activeRoutes=currentRoutes??skeletonRoutes;
    const signature=JSON.stringify([
      [...cur].map(([key,s])=>[key,s.count]),
      activeRoutes.map(r=>[r.from,r.to,Math.round(r.weight*10)]),
      skeletonRoutes.length,
      turnFilePeak
    ]);
    let cached=flatLayouts.get(atlas);
    if(cached?.signature===signature)return cached.layout;
    const layout=buildFlatDepth(atlas,cur,skeletonStats,skeletonRoutes,activeRoutes,turnFilePeak);
    flatLayouts.set(atlas,{signature,layout});
    return layout;
  }
  function buildFlatDepth(atlas,currentStats,historyStats,historyRoutes,currentRoutes,turnFilePeak=1){
    const positions=new Map(),regions=new Map(),islandMeta=new Map();
    const minRadius=5.2,maxRadius=28;
    const scaleCeiling=Math.max(40,turnFilePeak||1);
    const islands=[];
    for(const group of atlas.groups){
      if(group.name==='test::cluster::unmapped')continue;
      const files=[];
      for(const [index,file] of group.files.entries()){
        const key=file.path.toLowerCase(),entry=currentStats.get(key);
        if(!entry)continue;
        const frac=entry.count>0?Math.min(1,entry.count/scaleCeiling):0;
        const r=entry.count>0?Math.sqrt(minRadius**2+(maxRadius**2-minRadius**2)*frac):5.0;
        files.push({key,r,seed:group.cells[index],index,count:entry.count});
      }
      if(!files.length)continue;
      const packed=packIslandFiles(files,atlas.groups.length>24);
      const label=group.label.length>19?'…'+group.label.split('/').at(-1).slice(-17):group.label;
      const labelWidth=[...label].reduce((w,c)=>w+(/[^\x00-\x7f]/.test(c)?14:8.5),28);
      const shape=hull(packed.nodes.flatMap(n=>hex(n.x-packed.x0,n.y-packed.y0,n.r+8)));
      islands.push({group,...packed,label,shape,slotWidth:Math.max(packed.width,labelWidth,68),satellite:false,unmappedCluster:group.name==='test::cluster::unmapped'});
    }
    if(!islands.length)return {positions,regions,islandMeta,footprints:new Map(),lanes:{test:{left:0,right:170},product:{left:350,right:520}},terminalX:362,terminalY:13,box:[0,-40,600,320],coast:[170,350]};

    // Use full-history topology for connected vs satellite membership so islands never
    // jump between main shore and satellite pockets when switching turns.
    const topoRoutes=historyRoutes.length?historyRoutes:currentRoutes;
    const connectedSet=new Set(topoRoutes.flatMap(route=>[route.from,route.to]));
    const tests=islands.filter(i=>i.group.side==='test'),products=islands.filter(i=>i.group.side!=='test');
    const unmappedIsland=tests.find(i=>i.unmappedCluster)??null;
    const leftConnRaw=tests.filter(i=>!i.unmappedCluster&&connectedSet.has(i.group.name));
    const rightConnRaw=products.filter(i=>connectedSet.has(i.group.name));
    const [leftShore,rightShore]=orderShore(leftConnRaw,rightConnRaw,topoRoutes);
    const leftSat=tests.filter(i=>!i.unmappedCluster&&!connectedSet.has(i.group.name));
    const rightSat=products.filter(i=>!connectedSet.has(i.group.name));
    leftSat.forEach(i=>{i.satellite=true;});
    rightSat.forEach(i=>{i.satellite=true;});

    const maxLeftW=Math.max(110,...tests.map(i=>i.slotWidth));
    const maxRightW=Math.max(110,...products.map(i=>i.slotWidth));
    const straitW=Math.max(150,Math.min(220,165+Math.max(leftShore.length,rightShore.length)*6));
    const coast=[maxLeftW+120,maxLeftW+120+straitW];
    const gap=28;
    const shoreHeight=shore=>shore.reduce((h,i)=>h+i.height+gap,0);
    const mainHeight=Math.max(120,shoreHeight(leftShore),shoreHeight(rightShore));

    // Organic 2D staggered placement for connected shores (never a rigid vertical line!)
    const staggerPattern=[0.24,0.96,0.46,0.08,0.82,0.34,0.68];
    function placeConnectedShore(shore,side){
      let y=(mainHeight-shoreHeight(shore))/2;
      const n=shore.length;
      const maxStagger=n<=1?18:Math.min(115,62+n*10);
      for(const [i,island] of shore.entries()){
        const h=hash01(island.group.name);
        const arc=n>2?Math.sin(i/(n-1)*Math.PI)*20:0;
        const tier=staggerPattern[i%staggerPattern.length]*maxStagger;
        const depth=tier+(h-0.5)*28+(i%2===0?arc*0.35:-arc*0.2);
        const margin=(island.slotWidth-island.width)/2;
        island.targetX=side==='test'
          ?coast[0]-island.width-Math.max(0,margin*0.4)-Math.max(4,depth)
          :coast[1]+Math.max(0,margin*0.4)+Math.max(4,depth);
        island.targetY=Math.max(0,y+(h-0.5)*12);
        y+=island.height+gap;
      }
    }
    placeConnectedShore(leftShore,'test');
    placeConnectedShore(rightShore,'product');

    // Tuck satellite (unreferenced) islands into compact wrapped pockets above/below the main cluster
    function placeSatellites(satellites,shore,side){
      if(!satellites.length)return;
      const maxBandW=Math.max(220,(side==='test'?maxLeftW:maxRightW)*2.1);
      const anchorTop=shore.length?Math.min(...shore.map(i=>i.targetY)):12;
      const anchorBottom=shore.length?Math.max(...shore.map(i=>i.targetY+i.height+gap)):12;
      const topGroup=satellites.filter((_,idx)=>idx%2===0);
      const botGroup=satellites.filter((_,idx)=>idx%2===1);
      const layoutPocket=(group,startY,growUp)=>{
        let cx=0,rowH=0,cy=startY;
        for(const island of group){
          const stepW=island.slotWidth+16;
          if(cx>0&&cx+stepW>maxBandW){
            cx=0;
            cy+=growUp?-(rowH+gap):(rowH+gap);
            rowH=0;
          }
          const jitter=(hash01(island.group.name)-0.5)*10;
          island.targetX=side==='test'
            ?coast[0]-28-cx-island.width
            :coast[1]+22+cx;
          island.targetY=Math.max(0,(growUp?cy-island.height-gap:cy)+jitter);
          cx+=stepW;
          rowH=Math.max(rowH,island.height);
        }
      };
      layoutPocket(topGroup,anchorTop,true);
      layoutPocket(botGroup,anchorBottom,false);
    }
    placeSatellites(leftSat,leftShore,'test');
    placeSatellites(rightSat,rightShore,'product');

    // Place "缺少映射" neatly at the lower-left bay of the test shore
    if(unmappedIsland){
      const leftBottom=leftShore.length?Math.max(...leftShore.map(i=>i.targetY+i.height+gap)):mainHeight*0.5;
      unmappedIsland.targetX=coast[0]-unmappedIsland.width-42;
      unmappedIsland.targetY=leftBottom+6;
    }

    const hasTerminal=currentRoutes.some(r=>r.to==='unmapped');
    const flowLayout={coast,terminalY:mainHeight+14,terminalX:coast[1]+12};
    const fit=relaxArchipelago(islands,currentRoutes,historyRoutes,coast,hasTerminal,flowLayout);

    const footprints=new Map();
    for(const island of islands){
      const {x,y,width,height,label,group,footprint,satellite,unmappedCluster}=island;
      for(const node of island.nodes){
        positions.set(node.key,{x:x+(node.x-island.x0),y:y+(node.y-island.y0),r:node.r,maxR:node.r,maxCount:currentStats.get(node.key)?.count??0});
      }
      regions.set(group.name,{x:x+width/2,y:y+height+12,label});
      islandMeta.set(group.name,{satellite,unmappedCluster});
      footprints.set(group.name,{coastline:footprint,center:[x+width/2,y+height/2]});
    }
    const lane=(items,left,right)=>items.length?
      {left:Math.min(...items.map(i=>i.slot[0])),right:Math.max(...items.map(i=>i.slot[2]))}:{left,right};
    const lanes={test:lane(tests,0,coast[0]),product:lane(products,coast[1],coast[1]+maxRightW)};
    return {positions,regions,islandMeta,footprints,lanes,terminalX:flowLayout.terminalX,terminalY:flowLayout.terminalY,...fit};
  }

  function shore(polygon,center,toward){
    const [dx,dy]=toward.map((value,i)=>value-center[i]);
    for(let i=0;i<polygon.length;i++){
      const a=polygon[i],b=polygon[(i+1)%polygon.length];
      const ex=b[0]-a[0],ey=b[1]-a[1];
      const determinant=dx*ey-dy*ex;
      if(Math.abs(determinant)<1e-7)continue;
      const x=a[0]-center[0],y=a[1]-center[1];
      const t=(x*ey-y*ex)/determinant,u=(x*dy-y*dx)/determinant;
      if(t>=0&&u>=0&&u<=1)return [center[0]+t*dx,center[1]+t*dy];
    }
    return center;
  }
  function arrowPath(a,b){
    const lift=Math.max(14,Math.min(35,Math.abs(b[0]-a[0])*.16));
    const crest=Math.min(a[1],b[1])-lift;
    return 'M'+a+' C'+[a[0],crest,b[0],crest,...b].join(',');
  }
  // Patch selection attributes in place. Keyed file/island nodes retain focus and handlers.
  function patchSelectionTree(current,next){
    if(current.nodeType!==next.nodeType||current.nodeName!==next.nodeName){current.replaceWith(next.cloneNode(true));return;}
    if(current.nodeType!==1){if(current.nodeValue!==next.nodeValue)current.nodeValue=next.nodeValue;return;}
    for(const attr of [...current.attributes])if(!next.hasAttribute(attr.name))current.removeAttribute(attr.name);
    for(const attr of next.attributes)if(current.getAttribute(attr.name)!==attr.value)current.setAttribute(attr.name,attr.value);
    const key=node=>node.nodeType===1?['data-file','data-depth-island','data-depth-route','data-file-edge','data-channel-from'].map(name=>node.getAttribute(name)??'').join('|')+'|'+node.nodeName:node.nodeName;
    const existing=[...current.childNodes],existingSet=new Set(existing),used=new Set();
    let cursor=current.firstChild;
    for(const desired of next.childNodes){
      let node=cursor;
      if(!node||key(node)!==key(desired))node=existing.find(candidate=>!used.has(candidate)&&key(candidate)===key(desired));
      if(!node||!existingSet.has(node)){node=desired.cloneNode(true);current.insertBefore(node,cursor);}
      else{if(node!==cursor)current.insertBefore(node,cursor);patchSelectionTree(node,desired);}
      used.add(node);cursor=node.nextSibling;
    }
    while(cursor){const nextNode=cursor.nextSibling;cursor.remove();cursor=nextNode;}
  }

  function render(ctx){
    const {M,state,selectFile,selectDepth,render,stopMapPlayback,mapCutoffInfo,eventIndex,depthCeiling}=ctx;
    const $=id=>document.getElementById(id),atlas=M.atlas,info=mapCutoffInfo();
    const mode=state.mapMode??'structure',raised=mode==='depth',flatDepth=mode==='depth-flat';
    const show=!flatDepth&&$('show-refs').checked;
    const instances=root.PytestDepth?.update(ctx);
    const snapshot=instances??TestEvidence.metrics(M,info,eventIndex,state.session),{activeRefs}=snapshot;
    const history=flatDepth&&terminalSkeleton(ctx);
    const stats=snapshot.stats;
    const flowScope=flatDepth&&instances&&root.MapDepthFlow&&cachedFlow(instances.aggregate,stats);
    const host=$('file-map');
    if(flatDepth)state.flatAspect=mapAspect(host);
    const structuralSignature=()=>JSON.stringify([
      ctx.mapSignature,mode,state.evidenceMode,info.index,info.event?.time,state.session,state.run,state.pin,state.depthFilter,
      state.mapBox,host.clientWidth,host.clientHeight,document.documentElement.dataset.theme,document.documentElement.className,document.body.className,
      $('show-refs').checked,$('show-types').checked,depthCeiling,
      atlas.groups.length,M.files.size,
      [...(ctx.scopeEdits??[])].map(([key,e])=>[key,e.added,e.removed,e.lines,e.events]),
      [...stats].map(([key,s])=>[key,s.count,s.sum,s.depth.level,s.histogram,s.sources.size]),
      activeRefs.map(edge=>[edge.id,edge.source,edge.target,edge.count])
    ]);
    const signature=structuralSignature(),previous=host._mapRender;
    const fastSelection=!(raised&&renderer)&&previous?.model===M&&previous.atlas===atlas&&previous.signature===signature&&previous.svg===host.querySelector('.map-interaction');
    const layout=fastSelection?previous.layout:flatDepth?layoutFlatDepth(atlas,stats,history.stats,history.routes,flowScope?.routes??[],history.turnFilePeak):null;
    const project=(x,y,z=0)=>raised?Map3D.project([x,y,z]):[x,y];
    const position=f=>(layout?.positions??atlas.positions).get(f.toLowerCase());
    const at=f=>{const p=position(f);return project(p.x,p.y);};
    const heights=new Map([...stats].map(([key,s])=>[key,!raised?0:instances?productHeight(s.sum,instances.ceiling):s.file.side==='test'?
      (s.depth.level==null?baseline:testHeight(s.depth.level)):productHeight(s.sum,depthCeiling)]));
    const topOf=f=>{const key=f.toLowerCase(),p=atlas.positions.get(key);return project(p.x,p.y,heights.get(key));};
    const b=atlas.box,headroom=(Map3D.maxHeight+baseline)*Map3D.vertical;
    const defaultBox=layout?.box??(raised?[b[0],b[1]*Map3D.slope-headroom-20,b[2],b[3]*Map3D.slope+headroom+40]:[b[0],b[1]-28,b[2],b[3]+28]);
    if(layout){
      const key=defaultBox.join(' ');
      if(state.flatBounds!==key){state.mapBox=null;state.flatBounds=key;}
    }
    const fit=state.mapBox??defaultBox;
    if(raised&&!createAttempted&&typeof document.createElement==='function'){
      createAttempted=true;
      try{renderer=Map3D.create(host);}catch(error){console.warn('TraceAtlas: WebGL initialization failed',error);}
      if(renderer)host.addEventListener('map3dcontextlost',()=>{renderer=null;render();});
    }
    const usingWebGL=raised&&Boolean(renderer),meshFaces=[],titles=new Map();
    const svgBox=' viewBox="'+fit.join(' ')+'" preserveAspectRatio="xMidYMid meet"';
    const islandFootprints=new Map();
    let ground='',groundLinks='',groundCounts='',groundHits='',islandLabels='',arrows='';
    const testStats=[...stats.values()].filter(s=>s.file.side==='test'&&(!flatDepth||s.file.atlasGroup!=='test::cluster::unmapped')),productStats=[...stats.values()].filter(s=>s.file.side!=='test');
    const selected=state.file,selectedKeys=new Set(state.files?.length?state.files:selected?[selected]:[]),focused=selectedKeys.size?activeRefs.filter(e=>selectedKeys.has(e.source.toLowerCase())||selectedKeys.has(e.target.toLowerCase())):[];
    const relevant=new Set(focused.flatMap(e=>[e.source.toLowerCase(),e.target.toLowerCase()]));
    const groups=new Map();
    for(const edge of show?activeRefs:[]){
      const source=M.files.get(edge.source.toLowerCase()).atlasGroup,target=M.files.get(edge.target.toLowerCase()).atlasGroup;
      if(source===target)continue;
      const key=source+'→'+target;
      if(!groups.has(key))groups.set(key,{source,target,edges:[]});groups.get(key).edges.push(edge);
    }
    let svg='<svg class="map-interaction'+(raised?' map-raised':flatDepth?' map-flat-depth':'')+'"'+svgBox+' role="group" aria-label="文件群岛引用地图"><defs><marker id="map-arrow" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="7" markerHeight="7" markerUnits="userSpaceOnUse" orient="auto"><path d="M0 0L10 5L0 10Z" fill="#6876ad"/></marker><pattern id="depth-unknown" width="4" height="4" patternUnits="userSpaceOnUse"><rect width="4" height="4" fill="#f2f4f8"/><path d="M0 4L4 0" stroke="#c3cad8" stroke-width="1"/></pattern></defs>';
    for(const side of ['test','product']){
      const gs=atlas.groups.filter(g=>g.side===side&&(!layout||layout.regions.has(g.name)));if(!gs.length)continue;
      const left=Math.min(...gs.map(g=>g.x-g.radius)),right=Math.max(...gs.map(g=>g.x+g.radius)),y=Math.min(...gs.map(g=>g.y-g.radius))-35;
      const lane=layout?.lanes[side];
      const p=lane?[(lane.left+lane.right)/2,-28]:project((left+right)/2,y);
      svg+='<text class="map-region-label '+side+'" x="'+p[0]+'" y="'+p[1]+'" text-anchor="middle">'+(side==='test'?'测试文件 · '+testStats.length:'项目文件 · '+productStats.length)+'</text>';
    }
    // Anchor island references to the currently visible ground footprints.
    for(const g of atlas.groups){
      if(flatDepth&&g.name==='test::cluster::unmapped')continue;
      const visible=g.files.filter(f=>stats.has(f.path.toLowerCase()));if(!visible.length)continue;
      const coastline=hull(visible.flatMap(f=>{const p=position(f.path);return hex(p.x,p.y,layout?p.maxR+8:21).map(a=>project(...a));}));
      islandFootprints.set(g.name,{coastline,center:mean(coastline)});
      const meta=layout?.islandMeta?.get(g.name);
      const isSat=Boolean(meta?.satellite),isUnmapped=Boolean(meta?.unmappedCluster);
      const islandCls='depth-island'+(isSat?' is-satellite':'')+(isUnmapped?' is-unmapped-island':'');
      const islandAction=flatDepth?' data-depth-island="'+E(g.name)+'" class="'+islandCls+'" role="button" tabindex="0" aria-label="'+E(g.label)+' 执行深度"':'';
      const islandFill=isSat?(g.side==='test'?'#e7f0ec':'#ebf2ea'):(g.side==='test'?'#e1efe8':'#e6f0e5');
      const islandStroke=isUnmapped?'#9ab0a5':'none';
      const islandDash=isUnmapped?' stroke-dasharray="3 3" stroke-width="1"':' stroke-width="0"';
      ground+='<polygon'+islandAction+' points="'+pts(coastline)+'" fill="'+islandFill+'" stroke="'+islandStroke+'" stroke-linejoin="round"'+islandDash+'/>';
      const region=layout?.regions.get(g.name);
      const p=[region?.x??g.x,Math.max(...coastline.map(point=>point[1]))+(layout?12:17)];
      const label=region?.label??(g.label.length>20?'…/'+g.label.split('/').at(-1).slice(-17):g.label);
      islandLabels+='<text class="island-label'+(isSat?' is-satellite':'')+'"'+(flatDepth?' data-depth-island="'+E(g.name)+'"':'')+' text-anchor="middle" x="'+p[0]+'" y="'+p[1]+'"><title>'+E(g.label)+'</title>'+E(label)+'<tspan class="island-count"> '+visible.length+'</tspan></text>';
    }
    const islandLinks=[...groups.values()];
    if(show&&!instances)islandLinks.forEach((link,i)=>{
      const source=islandFootprints.get(link.source),target=islandFootprints.get(link.target);
      const start=shore(source.coastline,source.center,target.center);
      const end=shore(target.coastline,target.center,source.center);
      const dx=end[0]-start[0],dy=end[1]-start[1],length=Math.hypot(dx,dy)||1;
      const crowded=islandLinks.some(other=>{
        if(other===link||other.source!==link.source)return false;
        const [ox,oy]=islandFootprints.get(other.target).center.map((value,axis)=>value-source.center[axis]);
        const [sx,sy]=target.center.map((value,axis)=>value-source.center[axis]);
        return Math.hypot(ox,oy)<Math.hypot(sx,sy)&&
          (ox*sx+oy*sy)/(Math.hypot(ox,oy)*Math.hypot(sx,sy))>.99;
      });
      const bend=crowded?-66:groups.has(link.target+'→'+link.source)?16:0;
      const control=[(start[0]+end[0])/2-dy/length*bend,(start[1]+end[1])/2+dx/length*bend];
      const [x,y]=start.map((value,axis)=>(value+2*control[axis]+end[axis])/4);
      const d='M'+start+' Q'+control+' '+end;
      const count=link.edges.length, width=Math.min(5,1.2+Math.log2(count+1)*.48);
      const title=E(atlas.byGroup.get(link.source).label+' → '+atlas.byGroup.get(link.target).label+' · '+count+' 个引用对');
      const labelWidth=14+String(count).length*7;
      groundLinks+='<path d="'+d+'" fill="none" stroke="#8999bd" stroke-width="'+width+'"'+(selected?' opacity=".48"':'')+'/>';
      groundCounts+='<g class="map-ground-link"'+(selected?' opacity=".6"':'')+'>'+
        '<rect x="'+(x-labelWidth/2)+'" y="'+(y-9)+'" width="'+labelWidth+'" height="18" rx="8" fill="#fcfcfe" stroke="#d6deee"/>'+
        '<text x="'+x+'" y="'+(y+4)+'" class="map-island-count" text-anchor="middle">'+count+'</text></g>';
      groundHits+='<g class="click map-island-link" tabindex="0" role="button" data-island-link="'+i+'" aria-label="'+title+'"><title>'+title+'</title>'+
        '<path d="'+d+'" fill="none" stroke="transparent" stroke-width="12"/>'+
        '<rect x="'+(x-labelWidth/2)+'" y="'+(y-9)+'" width="'+labelWidth+'" height="18" fill="transparent"/></g>';
    });
    const flow=flowScope?root.MapDepthFlow.render({
      scope:flowScope,stats,state,layout,footprints:islandFootprints,atlas,colors,scopeEdits:ctx.scopeEdits,escape:E,show:$('show-refs').checked
    }):null;
    if(!usingWebGL)svg+=(flow?.lines??'')+ground+groundLinks+groundCounts;
    svg+=groundHits;
    if(show)for(const edge of instances&&!selected?activeRefs:focused){
      const d=arrowPath(topOf(edge.source),topOf(edge.target));
      const title=E(edge.source+' → '+edge.target+(instances?' · '+edge.count+(instances.sourceOnly?' 条源码关联':' 条执行条目关联'):'')+'\n'+edge.evidence[0].excerpt);
      arrows+='<g class="click map-file-link" tabindex="0" role="button" data-file-edge="'+E(edge.id)+'"><title>'+title+'</title>'+
        '<path class="map-link-stroke" d="'+d+'" fill="none" stroke="#5366ad" stroke-width="1.65" opacity="'+(instances&&!selected?.08:.86)+'" marker-end="url(#map-arrow)"/>'+
        '<path d="'+d+'" fill="none" stroke="transparent" stroke-width="8"/></g>';
    }
    let coreIndex=0;
    const cells=[...stats].filter(([key,s])=>(!flatDepth||s.file.atlasGroup!=='test::cluster::unmapped')&&position(key)).sort((a,b)=>at(a[0])[1]-at(b[0])[1]);
    for(const [key,s] of cells){
      const f=s.file;
      const p=at(key),isTest=f.side==='test',level=s.depth.level;
      const height=heights.get(key);
      const world=position(key),top=project(world.x,world.y,height);
      const r=layout?world.maxR:10.3;
      const flat=raised?Map3D.slope:1;
      const fill=isTest?(mode==='count'?(colors[level]??'url(#depth-unknown)'):($('show-types').checked&&level!=null?colors[level]:'#8995d0')):'#c8d5df';
      const edit=ctx.scopeEdits?.get(key),coupling=edit?(s.count>0?'is-verified-edit':'is-unverified-edit'):'';
      const edited=flatDepth?Boolean(edit):[...f.events].some(([id,roles])=>roles.has('edit')&&(eventIndex.get(id)??Infinity)<=info.index&&(state.session==='all'||M.byId.get(id)?.session===state.session));
      const run=M.runById.get(state.run),roles=run?.files.filter(x=>x.path.toLowerCase()===key).map(x=>x.role)??[];
      const stroke=selected===key?'#253563':flatDepth?'none':roles.includes('diagnostic')?'#c78d3e':roles.includes('target')?'#4d54b6':edited?'#8a83b7':'#fff';
      const opacity=!flatDepth&&selected&&selected!==key&&!relevant.has(key)?.36:1;
      const distribution=s.histogram.map((n,i)=>n?names[i]+' × '+n:'').filter(Boolean).join(' · ');
      const title=f.path+(flatDepth?'\n'+(edit?(s.count>0?'已改·已测':'已改·未测')+' · +'+edit.added+' / -'+edit.removed+(edit.known===false?' · 行数未知':''):'未改·回归'):'')+'\n'+(instances?s.count+(instances.sourceOnly?' 个关联文件（源码候选）':' 个 pytest 实例')+(flatDepth?'':' · 深度和 '+s.sum)+(distribution?'\n'+distribution:''):isTest?
        '测试文件；'+s.count+' 个直接关联项目文件\n'+(TestEvidence.labels[level]??'深度未知')+'\n'+s.depth.reason:
        '项目文件；'+s.count+' 个不同关联测试文件\n深度和 '+s.sum+' / '+depthCeiling+(distribution?'\n'+distribution:'\n无可见关联测试'));
      titles.set(key,title);
      svg+='<g class="click map-file'+(flatDepth&&coupling?' '+coupling:'')+(usingWebGL?' map-file-mesh':'')+'" role="button" tabindex="0" data-file="'+E(key)+'" data-depth="'+(level??'unknown')+'" data-depth-sum="'+s.sum+'" data-test-count="'+s.sources.size+'" opacity="'+(usingWebGL?1:opacity)+'"><title>'+E(title)+'</title>';
      let topFill=flatDepth?(instances?blendedDepth(s.histogram,s.count):(isTest?fill:blendedDepth(s.histogram,s.count))):fill;
      if(raised){
        let fraction=0;
        const segments=instances?[{color:s.histogram[0]?colors[0]:colors[5],top:baseline},...s.histogram.slice(1,5).flatMap((count,j)=>{
          if(!count)return [];
          fraction+=count*(j+1);
          return [{color:colors[j+1],top:productHeight(fraction,instances.ceiling)}];
        })]:isTest?[{color:colors[level]??colors[5],top:height}]:
          s.count?s.histogram.flatMap((n,i)=>{
            if(!n)return [];
            fraction+=n/s.count;
            return [{color:colors[i],top:height*fraction}];
          }):[{color:'#c8d5df',top:height}];
        segments.at(-1).top=height;
        const faces=Map3D.columnFaces({key,x:world.x,y:world.y,segments,stroke,selected:selected===key,opacity:usingWebGL?opacity:1});
        meshFaces.push(...faces);
        topFill=usingWebGL?'transparent':segments.at(-1).color;
        for(const face of faces.filter(face=>face.front&&face.points.length===4)){
          svg+='<polygon points="'+pts(face.points.map(Map3D.project))+'" fill="'+(usingWebGL?'transparent':rgbHex(face.color))+'"/>';
        }
      }
      if(flatDepth){
        const hasFailure=Boolean(s.failures?.some(n=>n>0));
        const isEdited=Boolean(edited);
        const isDeleteOnly=isEdited&&Boolean(edit)&&edit.known&&edit.added===0&&edit.removed>0;
        const hasAddedEdit=isEdited&&!isDeleteOnly;
        const nodeR=s.count>0?r:(isEdited?Math.max(7.2,r):Math.max(5.4,r*0.86));
        const nodeFill=s.count>0?topFill:(hasAddedEdit?'#fcfbf8':'#d7e3dc');
        const nodeStroke=hasFailure?'#c8372d':hasAddedEdit?'#d97706':isDeleteOnly?'#b9b1a3':'rgba(255,255,255,0.75)';
        const nodeStrokeWidth=(hasFailure||hasAddedEdit)
          ?+Math.max(1.6,Math.min(2.6,nodeR*0.16)).toFixed(2)
          :isDeleteOnly?+Math.max(1.1,Math.min(1.8,nodeR*0.12)).toFixed(2)
          :+Math.max(0.55,Math.min(1.05,nodeR*0.06)).toFixed(2);
        svg+='<polygon class="file-cell file-slot'+(hasFailure?' is-fail-border':hasAddedEdit?' is-edited-border':'')+'" points="'+pts(hex(...top,nodeR))+'" fill="'+nodeFill+'" stroke="'+nodeStroke+'" stroke-width="'+nodeStrokeWidth+'"/>';
      }else svg+='<polygon class="file-cell" points="'+pts(hex(...top,r,flat))+'" fill="'+topFill+'" stroke="'+(usingWebGL?'transparent':stroke)+'" stroke-width="'+(selected===key?2.3:roles.length?1.7:.9)+'"/>';
      const pin=M.runById.get(state.pin);
      if(!flatDepth&&pin&&(eventIndex.get(pin.event.id)??Infinity)<=info.index&&pin.files.some(x=>x.path.toLowerCase()===key))svg+='<circle cx="'+top[0]+'" cy="'+(top[1]-(usingWebGL?12:0))+'" r="2.1" fill="#fff" stroke="#327da5"/>';
      if(mode==='count'&&s.count)svg+='<text x="'+top[0]+'" y="'+(top[1]+3)+'" text-anchor="middle" class="cell-count">'+s.count+'</text>';
      if(selected===key&&!raised&&!flatDepth)svg+='<circle cx="'+top[0]+'" cy="'+(top[1]-17)+'" r="2.7" fill="#4758a2"/>';
      const selectionRadius=flatDepth?(s.count>0?r:(edited?Math.max(7.2,r):Math.max(5.4,r*0.86))):r;
      svg+='<polygon class="file-selection-outline" points="'+pts(hex(...top,selectionRadius+3.2,flat))+'" fill="none"/>';
      svg+='</g>';
    }
    svg+=arrows+islandLabels+(flow?.terminal??'')+'</svg>';
    const underlay=usingWebGL?'<svg class="map-ground"'+svgBox+' aria-hidden="true">'+ground+groundLinks+groundCounts+'</svg>':'';
    if(fastSelection){
      const template=document.createElement('template');template.innerHTML=svg;
      patchSelectionTree(previous.svg,template.content.firstElementChild);
    }else host.innerHTML=underlay+svg+(raised?'<div class="map-hover-label" hidden></div>':'');
    const renderedSvg=host.querySelector('.map-interaction');
    renderedSvg.dataset.structuralSignature=structuralSignature();
    host._mapRender={model:M,atlas,signature:structuralSignature(),layout,svg:renderedSvg};
    const pickedIslandKey=state.depthSelection?.kind==='island'?state.depthSelection.key:null;
    let pickedRoute=null;
    if(state.depthSelection?.kind==='route'){try{const p=JSON.parse(state.depthSelection.key);if(Array.isArray(p)&&p.length===2)pickedRoute=p;}catch{}}
    const hasSelectedFile=[...selectedKeys].some(k=>stats.has(k));
    const selectedFileGroup=hasSelectedFile?stats.get(state.file)?.file.atlasGroup??null:null;
    const relevantGroups=new Set([...relevant].map(k=>stats.get(k)?.file.atlasGroup).filter(Boolean));
    for(const key of selectedKeys){const group=stats.get(key)?.file.atlasGroup;if(group)relevantGroups.add(group);}
    host.querySelectorAll('[data-file]').forEach(node=>{
      const key=node.dataset.file,group=stats.get(key)?.file.atlasGroup;
      const dimmed=hasSelectedFile?(!selectedKeys.has(key)&&!relevant.has(key)):pickedRoute?(group!==pickedRoute[0]&&group!==pickedRoute[1]):Boolean(pickedIslandKey)&&(group!==pickedIslandKey);
      node.classList.toggle('is-selected',selectedKeys.has(key));node.classList.toggle('is-primary',key===state.file);
      node.classList.toggle('is-hovered',key===state.hoveredFile);
      node.classList.toggle('is-active',selectedKeys.has(key)||relevant.has(key));
      node.classList.toggle('is-dimmed',dimmed);
      node.setAttribute('aria-pressed',String(selectedKeys.has(key)));
    });
    host.querySelectorAll('[data-depth-island]').forEach(node=>{
      const id=node.dataset.depthIsland;
      const picked=pickedIslandKey?id===pickedIslandKey:pickedRoute?(id===pickedRoute[0]||id===pickedRoute[1]):false;
      const dimmed=pickedRoute?!picked:Boolean(pickedIslandKey)?!picked:Boolean(selectedFileGroup)&&!relevantGroups.has(id);
      node.classList.toggle('is-selected',Boolean(picked));
      node.classList.toggle('is-dimmed',dimmed);
      node.setAttribute('aria-pressed',String(Boolean(picked)));
    });
    host.querySelectorAll('[data-channel-from]').forEach(ch=>{
      const {channelFrom,channelTo}=ch.dataset;
      const dimmed=pickedRoute
        ?!(channelFrom===pickedRoute[0]&&channelTo===pickedRoute[1])
        :Boolean(pickedIslandKey)
          ?(channelFrom!==pickedIslandKey&&channelTo!==pickedIslandKey)
          :Boolean(selectedFileGroup)&&!(relevantGroups.has(channelFrom)&&relevantGroups.has(channelTo));
      ch.classList.toggle('is-dimmed',dimmed);
    });
    const scene=raised?Map3D.scene(meshFaces):null;
    if(usingWebGL){host.append(renderer.canvas);renderer.set(scene,fit);}
    $('map-caption').textContent=testStats.length+' 测试文件 · '+productStats.length+' 项目文件 · '+activeRefs.length+' 条引用';
    $('map-metric-caption').textContent=instances?'柱高：实例深度和 / '+instances.ceiling+' · 同层级合并着色':raised?
      (usingWebGL?'':'SVG 预览 · ')+'测试柱高：层级 · 项目柱高：深度和 / '+depthCeiling+' · 分段：测试文件占比':
      mode==='count'?'数字：不同文件数':'左：测试 · 右：项目';
    if(!$('map-legend').hasChildNodes())$('map-legend').innerHTML='<div class="legend-group">'+names.map((n,i)=>'<span class="key"><i class="swatch" style="background:'+colors[i]+'"></i>'+n+'</span>').join('')+'</div><div class="legend-group"><span class="key"><i class="swatch-fail-border"></i>测试失败</span><span class="key"><i class="swatch-untested-border"></i>本轮修改</span></div>';
    document.querySelectorAll('[data-map-mode]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.mapMode===mode)));
    $('clear-file').hidden=!state.file&&!state.edge;
    const selectedStats=stats.get(selected),hist=selectedStats?.file.side==='product'?selectedStats.histogram:selectedStats?[0,1,2,3,4,5].map(i=>i===(selectedStats.depth.level??5)?1:0):testStats.reduce((a,s)=>{a[s.depth.level??5]++;return a;},[0,0,0,0,0,0]);
    const total=hist.reduce((a,b)=>a+b,0);
    $('map-profile').innerHTML='<div class="profile-label">'+E(selectedStats?selectedStats.file.path.split('/').at(-1):'测试源码层级构成')+'<strong>'+total+(selectedStats?.file.side==='product'?' 个关联测试文件':' 个测试文件')+'</strong></div><div class="depth-strip">'+hist.map((n,i)=>n?'<span style="flex:'+n+';background:'+colors[i]+'" title="'+names[i]+' · '+n+' 个文件">'+(n/total>.12?n:'')+'</span>':'').join('')+'</div>';
    const edgeClick=ids=>{stopMapPlayback();state.edge=ids;state.selected=null;state.file=null;state.files=[];render();};
    if(instances){
      const h=selectedStats?.histogram??testStats.reduce((bins,s)=>bins.map((n,i)=>n+s.histogram[i]),[0,0,0,0,0,0]);
      $('map-profile').innerHTML='<div class="profile-label">'+E(selectedStats?.file.path??(instances.sourceOnly?'源码关联层级分布':'验证条目深度分布'))+'<strong>'+h.reduce((a,b)=>a+b,0)+' 个实例</strong></div><div class="depth-strip">'+h.map((n,i)=>n?'<span style="flex:'+n+';background:'+colors[i]+'" title="'+names[i]+' × '+n+'">'+n+'</span>':'').join('')+'</div>';
      $('map-caption').textContent=testStats.length+' 测试文件 · '+productStats.length+' 项目文件 · '+activeRefs.reduce((n,e)=>n+e.count,0)+(instances.sourceOnly?' 条源码关联':' 条执行条目关联');
    }
    $('file-map').querySelectorAll('[data-file]').forEach(el=>el.onclick=e=>{if(state.dragged)return;e.stopPropagation();selectFile(el.dataset.file,{additive:e.ctrlKey||e.metaKey});});
    host.querySelectorAll('[data-island-link]').forEach(el=>el.onclick=()=>edgeClick(islandLinks[Number(el.dataset.islandLink)].edges.map(e=>e.id)));
    $('file-map').querySelectorAll('[data-file-edge]').forEach(el=>el.onclick=e=>{e.stopPropagation();if(instances)selectFile(activeRefs.find(edge=>edge.id===el.dataset.fileEdge).source.toLowerCase());else edgeClick([el.dataset.fileEdge]);});
    const svgEl=host.querySelector('.map-interaction'),groundEl=usingWebGL?host.querySelector('.map-ground'):null;
    if(flatDepth)svgEl.querySelectorAll('[data-depth-island]').forEach(el=>el.onclick=()=>selectDepth('island',el.dataset.depthIsland));
    if(flow){
      svgEl.querySelectorAll('[data-depth-route]').forEach(el=>el.onclick=()=>selectDepth('route',el.dataset.depthRoute));
      if(!fastSelection){
        let hoveredIsland=null;
        svgEl._resetPreview=()=>{hoveredIsland=null;};
        function preview(id){
          if(state.file||state.depthSelection)return;
          if(id===hoveredIsland)return;
          hoveredIsland=id;
          const channels=[...svgEl.querySelectorAll('[data-channel-from]')],terminal=svgEl.querySelector('.flat-depth-missing');
          let hasUnmapped=false;
          for(const channel of channels){
            const {channelFrom,channelTo,channelPrimary}=channel.dataset;
            const visible=id?channelFrom===id||channelTo===id:channelPrimary==='true';
            channel.classList.toggle('is-hidden',!visible);
            hasUnmapped||=visible&&channelTo==='unmapped';
          }
          terminal?.classList.toggle('is-hidden',!hasUnmapped);
        }
        svgEl.addEventListener('pointermove',event=>{
          const node=event.target.closest('[data-file],[data-depth-island]');
          preview(node?.dataset.depthIsland??stats.get(node?.dataset.file)?.file.atlasGroup??null);
        });
        svgEl.addEventListener('pointerleave',()=>preview(null));
      }
    }
    if(fastSelection){svgEl._resetPreview?.();return flow?.composition;}
    const view=box=>{
      state.mapBox=box;
      svgEl.setAttribute('viewBox',box.join(' '));
      groundEl?.setAttribute('viewBox',box.join(' '));
      if(usingWebGL)renderer.view(box);
    };
    const pick=e=>{
      const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svgEl.getScreenCTM().inverse());
      return Map3D.pick(scene,p.x,p.y);
    };
    let hovered=null;
    const tooltip=raised?host.querySelector('.map-hover-label'):null;
    function hover(key,event){
      if(key!==hovered){
        if(usingWebGL)renderer.hover(hovered,key);
        hovered=key;
        svgEl.classList.toggle('over-column',Boolean(key));
        tooltip.hidden=!key;
        tooltip.textContent=titles.get(key)??'';
      }
      if(key&&event){
        const rect=host.getBoundingClientRect();
        tooltip.style.left=Math.max(4,Math.min(event.clientX-rect.left+13,rect.width-tooltip.offsetWidth-5))+'px';
        tooltip.style.top=Math.max(4,Math.min(event.clientY-rect.top+15,rect.height-tooltip.offsetHeight-5))+'px';
      }
    }
    if(scene)svgEl.addEventListener('click',e=>{
      if(!e.detail||state.dragged)return;
      const key=pick(e);
      if(key){e.stopPropagation();selectFile(key,{additive:e.ctrlKey||e.metaKey});}
    },true);
    if(scene)svgEl.addEventListener('pointerleave',()=>hover(null));
    svgEl.addEventListener('wheel',e=>{e.preventDefault();const box=state.mapBox??defaultBox,k=e.deltaY>0?1.13:.885;if(box[2]*k<120||box[2]*k>defaultBox[2]*4)return;const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svgEl.getScreenCTM().inverse());view([p.x+(box[0]-p.x)*k,p.y+(box[1]-p.y)*k,box[2]*k,box[3]*k]);if(scene)hover(pick(e),e);},{passive:false});
    let drag;
    svgEl.addEventListener('pointerdown',e=>{if(e.button!==0||e.target.closest('[data-file],[data-island-link],[data-file-edge],[data-depth-island],[data-depth-route]')||(scene&&pick(e)))return;drag={x:e.clientX,y:e.clientY,box:[...(state.mapBox??defaultBox)]};state.dragged=false;svgEl.setPointerCapture(e.pointerId);});
    svgEl.addEventListener('pointermove',e=>{
      if(!drag){if(scene)hover(pick(e),e);return;}
      if(scene)hover(null);
      const m=svgEl.getScreenCTM(),dx=(e.clientX-drag.x)/m.a,dy=(e.clientY-drag.y)/m.d;
      if(Math.abs(dx)+Math.abs(dy)>3)state.dragged=true;
      view([drag.box[0]-dx,drag.box[1]-dy,drag.box[2],drag.box[3]]);
    });
    svgEl.addEventListener('pointercancel',()=>{drag=null;state.dragged=false;if(scene)hover(null);});
    svgEl.addEventListener('pointerup',()=>{drag=null;setTimeout(()=>{state.dragged=false;},0);});
    return flow?.composition;
  }
  root.TestMapView={render,colors,names,mapAspect};
})(globalThis);
