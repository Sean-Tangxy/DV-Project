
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
    for(const {key,r,seed,index} of files){
      const angle=index*2.39996323;
      const sx=seed.x*.52+3*Math.cos(angle),sy=seed.y*.52+3*Math.sin(angle);
      const clear=(x,y)=>nodes.every(node=>Math.hypot(x-node.x,y-node.y)>=r+node.r+gap);
      let x=sx,y=sy;
      if(!clear(x,y)){
        search: for(let distance=4;;distance+=4){
          const steps=Math.ceil(2*Math.PI*distance/5);
          for(let step=0;step<steps;step++){
            const a=angle+step*2*Math.PI/steps;
            x=sx+distance*Math.cos(a);y=sy+distance*Math.sin(a);
            if(clear(x,y))break search;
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

  function staggerIslands(islands,routes,history,layout,aspect){
    const byName=new Map(islands.map(island=>[island.group.name,island]));
    function setPosition(island,x,y){
      island.x=x;island.y=y;
      const {width,height,slotWidth}=island;
      const margin=(slotWidth-width)/2;
      island.slot=[x-margin-4,y-4,x+width+margin+4,y+height+19];
      island.footprint=island.shape.map(([a,b])=>[x+a,y+b]);
      island.obstacles=[
        {id:island.group.name,box:[x-1,y-1,x+width+1,y+height+1],polygon:island.footprint},
        {id:island.group.name,box:[x-margin,y+height-3,x+width+margin,y+height+16]}
      ];
    }
    const overlap=(a,b)=>a[0]<b[2]&&a[2]>b[0]&&a[1]<b[3]&&a[3]>b[1];
    const hasTerminal=routes.some(route=>route.to==='unmapped');
    const terminal=()=>[layout.terminalX-2,layout.terminalY-11,layout.terminalX+84,layout.terminalY+11];
    for(const island of islands)setPosition(island,island.baseX,island.baseY);
    if(islands.length>24){
      const left=Math.min(...islands.map(i=>i.slot[0]));
      const right=Math.max(...islands.map(i=>i.slot[2]),...(hasTerminal?[terminal()[2]]:[]));
      const bottom=Math.max(90,...islands.map(i=>i.slot[3]),...(hasTerminal?[terminal()[3]]:[]));
      return {coast:layout.coast,box:[left-16,-44,right-left+32,bottom+58]};
    }
    const flow=root.MapDepthFlow;
    function clear(coast){
      if(!routes.length)return true;
      const footprints=new Map(islands.map(i=>[i.group.name,{coastline:i.footprint}]));
      const obstacles=islands.flatMap(i=>i.obstacles);
      if(hasTerminal)obstacles.push({id:'unmapped',box:terminal()});
      return flow.clear(flow.geometry(routes,layout,footprints),obstacles,coast);
    }
    const coast=clear(null)?null:layout.coast;
    const fits=island=>!islands.some(other=>other!==island&&overlap(island.slot,other.slot))&&
      (!hasTerminal||!overlap(island.slot,terminal()));
    const weights=new Map(islands.map(island=>[island,[]]));
    for(const route of history){
      const a=byName.get(route.from),b=byName.get(route.to);
      if(a&&b){weights.get(a).push({other:b,weight:route.weight});weights.get(b).push({other:a,weight:route.weight});}
    }
    const strongest=Math.max(1,...history.map(route=>route.weight));
    function score(island){
      const sign=island.group.side==='test'?1:-1;
      const dx=(island.x-island.baseX)*sign,dy=island.y-island.baseY;
      let cost=(dx-island.preferredX)**2+(dy-island.preferredY)**2*1.1;
      for(const {other,weight} of weights.get(island)){
        const distance=island.y+island.height/2-other.y-other.height/2;
        cost+=weight/strongest*distance**2*.75;
      }
      return cost;
    }
    for(let pass=0;pass<2;pass++)for(const island of islands){
      const sign=island.group.side==='test'?1:-1;
      const {baseX,baseY,preferredX,preferredY}=island;
      const choices=[];
      const dxs=new Set([preferredX,0,-44,-84,-124,28,54]);
      const dys=new Set([preferredY,0,-22,22,-44,44]);
      const original=[island.x,island.y];
      const best=score(island);
      for(const dx of dxs)for(const dy of dys){
        const x=baseX+dx*sign,y=baseY+dy;
        if(y<-3)continue;
        setPosition(island,x,y);
        const value=score(island);
        if(value<best&&fits(island))choices.push({x,y,value});
      }
      choices.sort((a,b)=>a.value-b.value);
      setPosition(island,...original);
      for(const {x,y} of choices){
        setPosition(island,x,y);
        if(clear(coast))break;
        setPosition(island,...original);
      }
    }
    const fitCoast=coast&&clear(null)?null:coast;
    const initialTerminalY=layout.terminalY;
    const anchors=new Map(islands.map(i=>[i,[i.x,i.y]]));
    const divide=(layout.coast[0]+layout.coast[1])/2;
    const fitOrder=[...islands].sort((a,b)=>b.y-a.y);

    let terminalY=null;
    function bounds(fixedTerminalY){
      const contentBottom=Math.max(90,...islands.map(i=>i.slot[3]));
      layout.terminalY=fixedTerminalY??Math.min(terminalY??Infinity,contentBottom+15);
      const left=Math.min(...islands.map(i=>i.slot[0]),...(hasTerminal?[terminal()[0]]:[]));
      const right=Math.max(...islands.map(i=>i.slot[2]),...(hasTerminal?[terminal()[2]]:[]));
      return [left-28,-56,right-left+56,56+Math.max(contentBottom,hasTerminal?layout.terminalY+11:0)+16];
    }
    function fitScore(box){
      const width=box[2]/aspect,height=box[3];
      let displacement=0,flowSlope=0,vertical=0;
      for(const island of islands){
        const [anchorX,anchorY]=anchors.get(island);
        displacement+=Math.abs(island.x-anchorX)+Math.abs(island.y-anchorY);
        vertical+=island.y+island.height/2;
        for(const {other,weight} of weights.get(island)){
          flowSlope+=weight/strongest*Math.abs(island.y+island.height/2-other.y-other.height/2);
        }
      }
      return Math.max(width,height)-.12*Math.min(width,height)+.60*vertical/islands.length+
        .08*displacement/islands.length+.08*flowSlope;
    }
    if(!islands.length)return {coast:fitCoast,box:[0,-44,260,180]};
    // Place islands alongside neighboring footprints and compare the resulting SVG fit.
    let box=bounds();
    const pairs=history.filter(route=>byName.has(route.from)&&byName.has(route.to))
      .sort((a,b)=>b.weight-a.weight).slice(0,5)
      .map(route=>[byName.get(route.from),byName.get(route.to)]);
    const onSide=(island,x)=>island.group.side==='test'?x+island.width/2<=divide-20:x+island.width/2>=divide+20;
    function settleTerminal(){
      if(!hasTerminal)return false;
      const original=terminalY,score=fitScore(box);
      for(const y of [layout.terminalY-36,layout.terminalY-60,layout.terminalY-96,layout.terminalY-132]){
        if(y<40)continue;
        terminalY=y;
        const trialBox=bounds();
        if(fitScore(trialBox)<score-.5&&islands.every(i=>!overlap(i.slot,terminal()))&&clear(fitCoast)){
          box=trialBox;return true;
        }
      }
      terminalY=original;bounds();
      return false;
    }
    function settlePair(source,target){
      const sx=source.x,sy=source.y,tx=target.x,ty=target.y,score=fitScore(box),choices=[];
      // A linked pair can move up together when either endpoint alone would steepen its band.
      for(const dy of [64,128,192,256])for(const dx of [0,52,104,156])for(const ex of [-36,0,52,104]){
        if(Math.min(sy,ty)<dy||!onSide(source,sx-dx)||!onSide(target,tx+ex))continue;
        setPosition(source,sx-dx,sy-dy);
        setPosition(target,tx+ex,ty-dy);
        const trialBox=bounds();
        if(!fits(source)||!fits(target))continue;
        const value=fitScore(trialBox);
        if(value<score-.5)choices.push({dx,ex,dy,value});
      }
      choices.sort((a,b)=>a.value-b.value);
      for(const {dx,ex,dy} of choices){
        setPosition(source,sx-dx,sy-dy);
        setPosition(target,tx+ex,ty-dy);
        const trialBox=bounds();
        if(clear(fitCoast)){box=trialBox;return true;}
      }
      setPosition(source,sx,sy);setPosition(target,tx,ty);
      bounds();
      return false;
    }
    function placeAlongside(a,b){
      const ax=a.x,ay=a.y,bx=b.x,by=b.y,score=fitScore(box),choices=[];
      const aPad=(a.slotWidth-a.width)/2+4,bPad=(b.slotWidth-b.width)/2+4;
      for(const first of [a,b]){
        const separation=first.width+aPad+bPad+10;
        for(const left of [Math.min(ax,bx),Math.min(ax,bx)-55,Math.min(ax,bx)-110]){
          const x1=first===a?left:left+separation,x2=first===b?left:left+separation;
          if(!onSide(a,x1)||!onSide(b,x2))continue;
          for(const y of [Math.min(ay,by),Math.min(ay,by)-56,Math.min(ay,by)-112]){
            if(y<0)continue;
            for(const shift of [20,64,108]){
              setPosition(a,x1,y);setPosition(b,x2,y+shift);
              const trialBox=bounds(),value=fitScore(trialBox);
              if(value<score-.5&&fits(a)&&fits(b))choices.push({x1,x2,y,shift,value});
            }
          }
        }
      }
      choices.sort((p,q)=>p.value-q.value);
      for(const {x1,x2,y,shift} of choices){
        setPosition(a,x1,y);setPosition(b,x2,y+shift);
        const trialBox=bounds();
        if(clear(fitCoast)){box=trialBox;return true;}
      }
      setPosition(a,ax,ay);setPosition(b,bx,by);
      bounds();
      return false;
    }
    for(let pass=0;pass<4;pass++){
      let moved=settleTerminal();
      for(const [source,target] of pairs)if(settlePair(source,target))moved=true;
      for(const [i,island] of fitOrder.entries()){
        for(const neighbor of fitOrder.slice(i+1)){
          if(neighbor.group.side===island.group.side&&placeAlongside(island,neighbor))moved=true;
        }
      }
      for(const island of fitOrder){
        const {x,y,slotWidth,width,height,group}=island,margin=(slotWidth-width)/2+4;
        const boundary=divide+(group.side==='test'?-20:20)-width/2;
        const xs=new Set([x,island.baseX,x-72,x-36,x+36,x+72,boundary]),
          ys=new Set([y,0,y-84,y-42,y+42]);
        for(const other of islands){
          if(other===island)continue;
          ys.add(other.y+(other.height-height)/2);
          if(other.group.side!==group.side)continue;
          xs.add(other.slot[0]-width-margin-8);
          xs.add(other.slot[2]+margin+8);
          ys.add(other.y);
          ys.add(other.slot[3]+10);
          ys.add(other.slot[1]-height-25);
        }
        const score=fitScore(box),choices=[];
        for(const left of xs){
          if(!onSide(island,left))continue;
          for(const top of ys){
            if(top<0||(left===x&&top===y))continue;
            setPosition(island,left,top);
            const trialBox=bounds();
            if(!fits(island))continue;
            const value=fitScore(trialBox);
            if(value<score-.5)choices.push({left,top,value});
          }
        }
        setPosition(island,x,y);
        box=bounds();
        choices.sort((a,b)=>a.value-b.value);
        for(const choice of choices){
          setPosition(island,choice.left,choice.top);
          const trialBox=bounds();
          if(clear(fitCoast)){box=trialBox;moved=true;break;}
          setPosition(island,x,y);
          bounds();
        }
      }
      if(!moved)break;
    }
    if(!clear(fitCoast)){
      for(const [island,[x,y]] of anchors)setPosition(island,x,y);
      return {coast:fitCoast,box:bounds(initialTerminalY)};
    }
    return {coast:fitCoast&&clear(null)?null:fitCoast,box};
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
  function layoutFlatDepth(atlas,skeletonStats,skeletonRoutes,aspect){
    // Only terminal activity/topology can invalidate geometry (including live append).
    const signature=JSON.stringify([[...skeletonStats].map(([key,s])=>[key,s.count]),skeletonRoutes.map(r=>[r.from,r.to,r.weight])]);
    let cached=flatLayouts.get(atlas);
    if(cached?.signature!==signature){cached={signature,aspects:new Map()};flatLayouts.set(atlas,cached);}
    if(cached.aspects.has(aspect))return cached.aspects.get(aspect);
    const layout=buildFlatDepth(atlas,skeletonStats,skeletonRoutes,aspect);
    cached.aspects.set(aspect,layout);
    return layout;
  }
  function buildFlatDepth(atlas,stats,routes,aspect){
    const history=routes;
    const positions=new Map(),regions=new Map();
    const minRadius=9.5,maxRadius=32;
    const maxCount=[...stats.values()].reduce((max,entry)=>Math.max(max,entry.count),1);
    const islands=[];
    for(const group of atlas.groups){
      const files=[];
      for(const [index,file] of group.files.entries()){
        const key=file.path.toLowerCase(),entry=stats.get(key);
        if(!entry)continue;
        const areaFraction=(entry.count/maxCount)**.75;
        const r=Math.sqrt(minRadius**2+(maxRadius**2-minRadius**2)*areaFraction);
        files.push({key,r,seed:group.cells[index],index});
      }
      if(!files.length)continue;
      const packed=packIslandFiles(files,atlas.groups.length>24);
      const label=group.label.length>19?'…'+group.label.split('/').at(-1).slice(-17):group.label;
      const labelWidth=[...label].reduce((w,c)=>w+(/[^\x00-\x7f]/.test(c)?14:8.5),30);
      const shape=hull(packed.nodes.flatMap(n=>hex(n.x-packed.x0,n.y-packed.y0,n.r+8)));
      islands.push({group,...packed,label,shape,slotWidth:Math.max(packed.width,labelWidth,72)});
    }
    if(!islands.length)return {positions,regions,footprints:new Map(),lanes:{test:{left:0,right:170},product:{left:390,right:560}},terminalX:402,terminalY:13,box:[0,-40,600,320],coast:[170,390]};
    const connected=new Set(history.flatMap(route=>[route.from,route.to]));
    const tests=islands.filter(i=>i.group.side==='test'),products=islands.filter(i=>i.group.side!=='test');
    const [leftShore,rightShore]=orderShore(tests.filter(i=>connected.has(i.group.name)),products.filter(i=>connected.has(i.group.name)),history);
    const testWidth=Math.max(170,...tests.map(i=>i.slotWidth)),productWidth=Math.max(170,...products.map(i=>i.slotWidth));
    const coast=[testWidth,testWidth+220];
    const right=coast[1]+productWidth,gap=24;
    const shoreHeight=shore=>shore.reduce((h,i)=>h+i.height+gap,0);
    const height=Math.max(shoreHeight(leftShore),shoreHeight(rightShore));
    function placeShore(shore,side){
      let y=(height-shoreHeight(shore))/2;
      const stagger=side==='test'?[-102,26,-42,50,-82]:[40,-98,28,-63,50];
      for(const [i,island] of shore.entries()){
        const margin=(island.slotWidth-island.width)/2;
        island.baseX=side==='test'?coast[0]-island.width-margin:coast[1]+margin;
        island.baseY=y;
        island.preferredX=stagger[i%stagger.length];
        island.preferredY=[0,22,-17,9,-26][i%5];
        y+=island.height+gap;
      }
    }
    placeShore(leftShore,'test');placeShore(rightShore,'product');
    const flowLayout={coast,terminalY:height+13,terminalX:coast[1]+12};
    function placeShelf(shelf,left,width){
      let x=left,y=0,rowHeight=0;
      for(const island of shelf){
        if(x>left&&x+island.slotWidth>left+width){x=left;y+=rowHeight;rowHeight=0;}
        island.baseX=x+(island.slotWidth-island.width)/2;
        island.baseY=y;
        island.preferredX=island.preferredY=0;
        x+=island.slotWidth+12;rowHeight=Math.max(rowHeight,island.height+gap);
      }
    }
    const testShelf=tests.filter(i=>!connected.has(i.group.name)),productShelf=products.filter(i=>!connected.has(i.group.name));
    function shelfWidth(items){
      return items.length?Math.max(...items.map(i=>i.slotWidth),Math.sqrt(items.reduce((area,i)=>area+(i.slotWidth+12)*(i.height+gap),0))*1.22):0;
    }
    const extraLeft=shelfWidth(testShelf),extraRight=shelfWidth(productShelf);
    const leftEdge=leftShore.length&&extraLeft?-extraLeft-18:0;
    const rightShelf=rightShore.length?right+18:coast[1];
    placeShelf(testShelf,leftEdge,extraLeft);placeShelf(productShelf,rightShelf,extraRight);
    const fit=staggerIslands(islands,routes,history,flowLayout,aspect);
    const footprints=new Map();
    for(const island of islands){
      const {x,y,width,height,label,group,footprint}=island;
      for(const node of island.nodes)positions.set(node.key,{x:x+(node.x-island.x0),y:y+(node.y-island.y0),maxR:node.r,maxCount:stats.get(node.key).count});
      regions.set(group.name,{x:x+width/2,y:y+height+12,label});
      footprints.set(group.name,{coastline:footprint});
    }
    const lane=(items,left,right)=>items.length?
      {left:Math.min(...items.map(i=>i.slot[0])),right:Math.max(...items.map(i=>i.slot[2]))}:{left,right};
    const lanes={test:lane(tests,0,coast[0]),product:lane(products,coast[1],right)};
    return {positions,regions,footprints,lanes,terminalX:flowLayout.terminalX,terminalY:flowLayout.terminalY,...fit};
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
    const layout=fastSelection?previous.layout:flatDepth?layoutFlatDepth(atlas,history.stats,history.routes,state.flatAspect):null;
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
    const testStats=[...stats.values()].filter(s=>s.file.side==='test'),productStats=[...stats.values()].filter(s=>s.file.side!=='test');
    const selected=state.file,focused=selected?activeRefs.filter(e=>e.source.toLowerCase()===selected||e.target.toLowerCase()===selected):[];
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
      const visible=g.files.filter(f=>stats.has(f.path.toLowerCase()));if(!visible.length)continue;
      const coastline=hull(visible.flatMap(f=>{const p=position(f.path);return hex(p.x,p.y,layout?p.maxR+8:21).map(a=>project(...a));}));
      islandFootprints.set(g.name,{coastline,center:mean(coastline)});
      const islandAction=flatDepth?' data-depth-island="'+E(g.name)+'" class="depth-island" role="button" tabindex="0" aria-label="'+E(g.label)+' 执行深度"':'';
      const pickedIsland=flatDepth&&state.depthSelection?.kind==='island'&&state.depthSelection.key===g.name;
      ground+='<polygon'+islandAction+' points="'+pts(coastline)+'" fill="'+(g.side==='test'?'#e1efe8':'#e6f0e5')+'" stroke="none" stroke-linejoin="round" stroke-width="0"/>';
      const region=layout?.regions.get(g.name);
      const p=[region?.x??g.x,Math.max(...coastline.map(point=>point[1]))+(layout?12:17)];
      const label=region?.label??(g.label.length>20?'…/'+g.label.split('/').at(-1).slice(-17):g.label);
      islandLabels+='<text class="island-label"'+(flatDepth?' data-depth-island="'+E(g.name)+'"':'')+' text-anchor="middle" x="'+p[0]+'" y="'+p[1]+'"><title>'+E(g.label)+'</title>'+E(label)+'<tspan class="island-count"> '+visible.length+'</tspan></text>';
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
    const cells=[...stats].sort((a,b)=>at(a[0])[1]-at(b[0])[1]);
    for(const [key,s] of cells){
      const f=s.file,p=at(key),isTest=f.side==='test',level=s.depth.level;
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
        const minR=Math.max(5,r*.42),ratio=s.count>0?Math.min(1,Math.max(0,s.count/Math.max(1,world.maxCount))):0;
        const nodeR=s.count>0?minR+(r-minR)*ratio**.55:(isEdited?Math.max(6.2,r*.52):Math.max(4.4,r*.38));
        const nodeFill=s.count>0?topFill:'#d7e3dc';
        const nodeStroke=hasFailure?'#c8372d':isEdited?'#d97706':'rgba(255,255,255,0.75)';
        const nodeStrokeWidth=(hasFailure||isEdited)?2.3:1;
        svg+='<polygon class="file-cell file-slot'+(hasFailure?' is-fail-border':isEdited?' is-edited-border':'')+'" points="'+pts(hex(...top,nodeR))+'" fill="'+nodeFill+'" stroke="'+nodeStroke+'" stroke-width="'+nodeStrokeWidth+'"/>';
      }else svg+='<polygon class="file-cell" points="'+pts(hex(...top,r,flat))+'" fill="'+topFill+'" stroke="'+(usingWebGL?'transparent':stroke)+'" stroke-width="'+(selected===key?2.3:roles.length?1.7:.9)+'"/>';
      const pin=M.runById.get(state.pin);
      if(!flatDepth&&pin&&(eventIndex.get(pin.event.id)??Infinity)<=info.index&&pin.files.some(x=>x.path.toLowerCase()===key))svg+='<circle cx="'+top[0]+'" cy="'+(top[1]-(usingWebGL?12:0))+'" r="2.1" fill="#fff" stroke="#327da5"/>';
      if(mode==='count'&&s.count)svg+='<text x="'+top[0]+'" y="'+(top[1]+3)+'" text-anchor="middle" class="cell-count">'+s.count+'</text>';
      if(selected===key&&!raised&&!flatDepth)svg+='<circle cx="'+top[0]+'" cy="'+(top[1]-17)+'" r="2.7" fill="#4758a2"/>';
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
    host.querySelectorAll('[data-file]').forEach(node=>{
      const key=node.dataset.file,group=stats.get(key)?.file.atlasGroup;
      const dimmed=Boolean(state.file)?(key!==state.file&&!relevant.has(key)):Boolean(pickedIslandKey)&&(group!==pickedIslandKey);
      node.classList.toggle('is-selected',key===state.file);
      node.classList.toggle('is-hovered',key===state.hoveredFile);
      node.classList.toggle('is-active',key===state.file||relevant.has(key));
      node.classList.toggle('is-dimmed',dimmed);
      node.setAttribute('aria-pressed',String(key===state.file));
    });
    host.querySelectorAll('[data-depth-island]').forEach(node=>{
      const picked=pickedIslandKey&&node.dataset.depthIsland===pickedIslandKey;
      const dimmed=Boolean(pickedIslandKey)&&!picked;
      node.classList.toggle('is-selected',Boolean(picked));
      node.classList.toggle('is-dimmed',dimmed);
      node.setAttribute('aria-pressed',String(Boolean(picked)));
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
    const edgeClick=ids=>{stopMapPlayback();state.edge=ids;state.selected=null;state.file=null;render();};
    if(instances){
      const h=selectedStats?.histogram??testStats.reduce((bins,s)=>bins.map((n,i)=>n+s.histogram[i]),[0,0,0,0,0,0]);
      $('map-profile').innerHTML='<div class="profile-label">'+E(selectedStats?.file.path??(instances.sourceOnly?'源码关联层级分布':'验证条目深度分布'))+'<strong>'+h.reduce((a,b)=>a+b,0)+' 个实例</strong></div><div class="depth-strip">'+h.map((n,i)=>n?'<span style="flex:'+n+';background:'+colors[i]+'" title="'+names[i]+' × '+n+'">'+n+'</span>':'').join('')+'</div>';
      $('map-caption').textContent=testStats.length+' 测试文件 · '+productStats.length+' 项目文件 · '+activeRefs.reduce((n,e)=>n+e.count,0)+(instances.sourceOnly?' 条源码关联':' 条执行条目关联');
    }
    $('file-map').querySelectorAll('[data-file]').forEach(el=>el.onclick=e=>{if(state.dragged)return;e.stopPropagation();selectFile(el.dataset.file);});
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
      if(key){e.stopPropagation();selectFile(key);}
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
