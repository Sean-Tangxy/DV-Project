
(function(root){
  'use strict';

  function add(weights,key,value){
    weights.set(key,(weights.get(key)??0)+value);
  }

  function testProfiles(scope,runs){
    const byFile=new Map();
    for(const run of runs)for(const item of run.items){
      const source=item.file.toLowerCase();
      if(scope.files.get(source)?.side!=='test')continue;
      if(!byFile.has(source))byFile.set(source,new Map());
      const identities=byFile.get(source);
      if(!identities.has(item.identity))identities.set(item.identity,new Set());
      const targets=identities.get(item.identity);
      for(const path of Object.keys(item.targets)){
        const target=path.toLowerCase();
        if(scope.files.get(target)?.side==='product')targets.add(target);
      }
    }
    const profiles=[];
    for(const [source,identities] of [...byFile].sort(([a],[b])=>a.localeCompare(b))){
      const files=new Map(),modules=new Map();
      const mapped=[...identities.values()].filter(targets=>targets.size);
      if(!mapped.length)continue;
      // All mapped identities contribute equally, regardless of how often they ran.
      for(const targets of mapped)for(const target of targets){
        const weight=1/(mapped.length*targets.size);
        add(files,target,weight);
        add(modules,scope.files.get(target).group,weight);
      }
      profiles.push({source,files,modules});
    }
    return profiles;
  }

  function distance(a,b){
    let shared=0;
    for(const [key,value] of a)shared+=Math.min(value,b.get(key)??0);
    return 1-shared/(2-shared);
  }

  function cluster(profiles){
    const n=profiles.length,groups=profiles.map(profile=>[profile]);
    if(n<=4)return groups;
    // Average linkage with a lazy pair heap: O(P^2 log P), rather than
    // rescanning every remaining pair after each merge (O(P^3)).
    const distances=Array.from({length:n},()=>new Float64Array(n));
    const active=new Uint8Array(n).fill(1),versions=new Uint32Array(n),heap=[];
    const before=(a,b)=>a.d<b.d-1e-12||(Math.abs(a.d-b.d)<=1e-12&&(a.a<b.a||a.a===b.a&&a.b<b.b));
    function push(a,b,d){
      if(a>b)[a,b]=[b,a];
      const pair={a,b,d,va:versions[a],vb:versions[b]};
      let i=heap.length;heap.push(pair);
      while(i){const parent=(i-1)>>>1;if(!before(pair,heap[parent]))break;heap[i]=heap[parent];i=parent;}
      heap[i]=pair;
    }
    function pop(){
      const first=heap[0],last=heap.pop();
      if(heap.length){
        let i=0;
        while(i*2+1<heap.length){
          let child=i*2+1;
          if(child+1<heap.length&&before(heap[child+1],heap[child]))child++;
          if(!before(heap[child],last))break;
          heap[i]=heap[child];i=child;
        }
        heap[i]=last;
      }
      return first;
    }
    for(let a=0;a<n;a++)for(let b=a+1;b<n;b++){
      const d=.75*distance(profiles[a].files,profiles[b].files)+.25*distance(profiles[a].modules,profiles[b].modules);
      distances[a][b]=distances[b][a]=d;push(a,b,d);
    }
    for(let remaining=n;remaining>4;remaining--){
      let pair;
      do{pair=pop();}while(!active[pair.a]||!active[pair.b]||pair.va!==versions[pair.a]||pair.vb!==versions[pair.b]);
      const {a,b}=pair,na=groups[a].length,nb=groups[b].length;
      versions[a]++;active[b]=0;
      for(let i=0;i<n;i++)if(active[i]&&i!==a){
        const d=(distances[a][i]*na+distances[b][i]*nb)/(na+nb);
        distances[a][i]=distances[i][a]=d;push(a,i,d);
      }
      groups[a].push(...groups[b]);
    }
    return groups.filter((_,i)=>active[i]);
  }

  function labelsFor(groups,scope){
    function leaders(group,key){
      const weights=new Map();
      for(const profile of group)for(const [name,weight] of profile[key])add(weights,name,weight);
      return [...weights].sort(([a,av],[b,bv])=>bv-av||a.localeCompare(b));
    }
    const modules=groups.map(group=>leaders(group,'modules')[0][0]);
    return groups.map((group,i)=>{
      const module=modules[i];
      if(modules.indexOf(module)===modules.lastIndexOf(module))return module;
      const dominant=leaders(group,'files').find(([file])=>scope.files.get(file).group===module)?.[0];
      return scope.files.get(dominant)?.path??module;
    });
  }

  function assign(scope,data){
    if(data.unit!=='instance')return null;
    const groups=cluster(testProfiles(scope,data.runs));
    if(!groups.length)return null;
    const labels=labelsFor(groups,scope);
    const missing='test::cluster::unmapped',byGroup=new Map([[missing,'缺少映射']]);
    for(const file of scope.files.values())if(file.side==='test')file.atlasGroup=missing;
    for(const [i,group] of groups.entries()){
      const id='test::cluster::'+i;
      byGroup.set(id,labels[i]);
      for(const {source} of group)scope.files.get(source).atlasGroup=id;
    }
    return byGroup;
  }

  root.TestIslandClusters={assign};
})(globalThis);
