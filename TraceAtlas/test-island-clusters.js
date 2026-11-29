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
    const groups=profiles.map(profile=>[profile]);
    const distances=profiles.map(a=>profiles.map(b=>.75*distance(a.files,b.files)+.25*distance(a.modules,b.modules)));
    while(groups.length>4){
      let first=0,second=1,closest=Infinity;
      for(let a=0;a<groups.length;a++)for(let b=a+1;b<groups.length;b++){
        if(distances[a][b]<closest-1e-12){first=a;second=b;closest=distances[a][b];}
      }
      const firstSize=groups[first].length,secondSize=groups[second].length;
      for(let i=0;i<groups.length;i++){
        if(i===first||i===second)continue;
        distances[first][i]=distances[i][first]=(distances[first][i]*firstSize+distances[second][i]*secondSize)/(firstSize+secondSize);
      }
      groups[first].push(...groups[second]);
      groups.splice(second,1);
      distances.splice(second,1);
      for(const row of distances)row.splice(second,1);
    }
    return groups;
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
