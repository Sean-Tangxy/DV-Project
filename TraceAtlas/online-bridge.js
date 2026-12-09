(function(root){
  'use strict';
  const $=id=>document.getElementById(id);
  const token=document.querySelector('meta[name="traceatlas-workspace-token"]')?.content??'';
  const isOnline=/^[A-Za-z0-9_-]{32,}$/.test(token)&&location.protocol.startsWith('http');

  const demoCache=new Map();
  const loadedFiles=new Map();
  let workspaces=[],currentSelection='sts2',activeWorkspaceId=null,lastSequence=null,polling=false,switchTicket=0;
  let folderState=null,currentSubdir='',workspaceSyncing=false,cancelStream=null,loading=false,fileInputEl=null;
  function ensureFileInput(){
    if(fileInputEl)return fileInputEl;
    fileInputEl=document.createElement('input');
    fileInputEl.type='file';
    fileInputEl.accept='.json,.traceatlas';
    fileInputEl.hidden=true;
    document.body.appendChild(fileInputEl);
    fileInputEl.onchange=async()=>{
      const file=fileInputEl.files?.[0];
      fileInputEl.value='';
      if(!file)return;
      try{
        root.TraceAtlasApp.setLoadProgress(20,'解析数据文件…');
        const parsed=JSON.parse(await file.text());
        const bundle=(parsed&&typeof parsed.bundle==='object'&&parsed.bundle)?parsed.bundle:parsed;
        if(!bundle||!bundle.dataset||!Array.isArray(bundle.dataset.events)){
          throw new Error('不是有效的 TraceAtlas bundle_cache.json 数据文件');
        }
        const key='file:'+file.name;
        loadedFiles.set(key,{name:file.name.replace(/\.json$/i,''),bundle});
        await selectSource(key,{preserveUrl:true});
      }catch(err){
        root.TraceAtlasApp.setStatusNote('读取文件失败：'+err.message);
        root.TraceAtlasApp.finishLoadProgress();
      }
    };
    return fileInputEl;
  }
  const sequence=value=>value.asOfSequence??value.as_of_sequence;
  const bundlePath=(wid,subdir=currentSubdir,nosync=true)=>'/api/bundle?'+new URLSearchParams({workspace:wid,subdir,...(nosync?{nosync:'1'}:{})});
  function updateUrl(){
    if(!location.protocol.startsWith('http'))return;
    const url=new URL(location.href);url.searchParams.set('dataset',currentSelection);
    if(currentSubdir)url.searchParams.set('subdir',currentSubdir);else url.searchParams.delete('subdir');
    history.replaceState(null,'',url);
  }
  function populateSubdirs(bundle){
    const select=$('review-subdir'),subdirs=bundle?.subdirs??[];
    select.replaceChildren(new Option('全部目录',''),...subdirs.map(path=>new Option(path,path)));
    currentSubdir=bundle?.activeSubdir??currentSubdir;
    if(!subdirs.includes(currentSubdir))currentSubdir='';
    select.value=currentSubdir;select.hidden=!isOnline||!activeWorkspaceId||!subdirs.length;
    updateUrl();
  }
  function streamBundle(wid,subdir,ticket){
    if(typeof root.EventSource!=='function')return api(bundlePath(wid,subdir,false));
    return new Promise((resolve,reject)=>{
      let source,timer,settled=false;
      const close=()=>{source?.close();clearTimeout(timer);if(cancelStream===cancel)cancelStream=null;};
      const cancel=()=>{if(settled)return;settled=true;close();resolve(null);};
      const fetchBundle=nosync=>{if(settled)return;settled=true;close();api(bundlePath(wid,subdir,nosync)).then(resolve,reject);};
      // An idle connection must not leave the page waiting forever.
      const arm=()=>{clearTimeout(timer);timer=setTimeout(()=>fetchBundle(false),20000);};
      cancelStream=cancel;
      try{
        source=new root.EventSource('/api/bundle-stream?'+new URLSearchParams({workspace:wid,subdir,token}));
        source.addEventListener('progress',event=>{
          if(ticket!==switchTicket)return;
          try{
            const progress=JSON.parse(event.data),percent=Math.max(0,Math.min(85,Number(progress.percent)||0));
            const phase={scan:'扫描文件',codex:'同步会话',build:'构建图谱'}[progress.phase]||'加载项目';
            const count=progress.phase==='scan'&&progress.total?' '+progress.done+'/'+progress.total:'';
            root.TraceAtlasApp.setLoadProgress(percent,phase+count+' ('+Math.round(percent)+'%)…');
            arm();
          }catch{fetchBundle(false);}
        });
        source.addEventListener('ready',()=>{if(ticket===switchTicket)root.TraceAtlasApp.setLoadProgress(85,'载入图谱…');fetchBundle(true);});
        source.onerror=()=>fetchBundle(false);arm();
      }catch{fetchBundle(false);}
    });
  }
  async function applyBundle(bundle,wid,{preserveState=false,note=''}={}){
    lastSequence=sequence(bundle);workspaceSyncing=bundle.syncing===true;
    populateSubdirs(bundle);
    await root.TraceAtlasApp.loadBundle(bundle,{key:'ws:'+wid,preserveState,note:note||(bundle.monitor_active?'实时同步中':'本地已载入')});
  }

  function parseEmbeddedJson(id){
    if(demoCache.has(id))return demoCache.get(id);
    const el=$(id);
    if(!el)return null;
    const parsed=JSON.parse(el.textContent);
    demoCache.set(id,parsed);
    return parsed;
  }

  function loadOfflineDemo(kind){
    if(kind==='sszx'){
      const dataset=root.SSZX_DATA??parseEmbeddedJson('embedded-sszx-data');
      return {dataset,pytestDepth:null,symbolEvidence:null,dialogues:null,writes:null};
    }
    const dataset=root.STS2_DATA??parseEmbeddedJson('embedded-sts2-data');
    const pytestDepth=root.PYTEST_DEPTH??parseEmbeddedJson('embedded-sts2-depth');
    const symbolEvidence=root.STS2_SYMBOL_EVIDENCE??parseEmbeddedJson('embedded-sts2-symbols');
    const dialogues=root.REVIEW_DIALOGUES??parseEmbeddedJson('embedded-sts2-dialogues');
    const writes=root.REVIEW_WRITES??parseEmbeddedJson('embedded-sts2-writes');
    return {dataset,pytestDepth,symbolEvidence,dialogues,writes};
  }

  async function api(path,body){
    const headers={'X-TraceAtlas-Token':token};
    const opts={headers,cache:'no-store'};
    if(body!==undefined){
      headers['Content-Type']='application/json';
      opts.method='POST';
      opts.body=JSON.stringify(body);
    }
    const res=await fetch(path,opts);
    const data=await res.json();
    if(!res.ok)throw new Error(data.error||'HTTP '+res.status);
    return data;
  }

  function populateSelector(){
    const select=$('review-dataset');
    select.replaceChildren();
    if(isOnline){
      const connectedList=workspaces.filter(ws=>ws.id||ws.connected);
      const discoveredList=workspaces.filter(ws=>!ws.id&&!ws.connected);

      const liveGroup=document.createElement('optgroup');
      liveGroup.label='已接入工作区';
      for(const ws of connectedList){
        const val=ws.id?'ws:'+ws.id:'path:'+ws.path;
        const opt=new Option(ws.name,val);
        opt.title=(ws.root??ws.path)+(ws.session_count?' · '+ws.session_count+' 会话':'');
        liveGroup.append(opt);
      }
      for(const [fkey,fmeta] of loadedFiles){
        liveGroup.append(new Option('📄 '+fmeta.name,fkey));
      }
      liveGroup.append(new Option('接入本机目录…','__pick__'));
      liveGroup.append(new Option('打开 .traceatlas 数据文件…','__pick_file__'));
      select.append(liveGroup);

      if(discoveredList.length){
        const discGroup=document.createElement('optgroup');
        discGroup.label='Codex 最近工作区';
        for(const ws of discoveredList){
          const val='path:'+ws.path;
          const opt=new Option(ws.name,val);
          opt.title=(ws.root??ws.path)+(ws.session_count?' · '+ws.session_count+' 会话':'');
          discGroup.append(opt);
        }
        select.append(discGroup);
      }

      const demoGroup=document.createElement('optgroup');
      demoGroup.label='离线演示';
      demoGroup.append(new Option('STS2 Agent','sts2'),new Option('sszx_vs_zz','sszx'));
      select.append(demoGroup);
    }else{
      for(const [fkey,fmeta] of loadedFiles){
        select.append(new Option('📄 '+fmeta.name,fkey));
      }
      select.append(new Option('打开 .traceatlas 数据文件…','__pick_file__'));
      select.append(new Option('STS2 Agent','sts2'),new Option('sszx_vs_zz','sszx'));
    }
    if([...select.options].some(o=>o.value===currentSelection))select.value=currentSelection;
  }

  async function selectSource(value,{preserveUrl=false,subdir='',slice=false}={}){
    if(value==='__pick__'){
      $('review-dataset').value=currentSelection;openFolderPicker();return;
    }
    if(value==='__pick_file__'){
      $('review-dataset').value=currentSelection;ensureFileInput().click();return;
    }
    const ticket=++switchTicket;
    cancelStream?.();root.TraceAtlasApp.cancelLoad();
    loading=true;activeWorkspaceId=null;lastSequence=null;workspaceSyncing=false;
    currentSelection=value;currentSubdir=subdir;
    populateSelector();$('review-subdir').hidden=true;
    if(!preserveUrl)updateUrl();
    root.TraceAtlasApp.setLoadProgress(0,'准备加载…');
    try{
      if(value.startsWith('file:')){
        const entry=loadedFiles.get(value);
        if(!entry)throw new Error('数据文件未加载');
        currentSubdir='';populateSubdirs(null);
        await root.TraceAtlasApp.loadBundle(entry.bundle,{key:value,preserveState:false,note:'单文件数据 · '+entry.name});return;
      }
      if(value==='sts2'||value==='sszx'){
        currentSubdir='';populateSubdirs(null);
        await root.TraceAtlasApp.loadBundle(loadOfflineDemo(value),{key:value,preserveState:false,note:''});return;
      }
      let wid=null;
      if(value.startsWith('ws:'))wid=value.slice(3);
      else if(value.startsWith('path:')){
        const rawPath=value.slice(5),connected=await api('/api/workspaces',{path:rawPath});
        if(ticket!==switchTicket)return;
        wid=connected.id;
        const entry=workspaces.find(w=>(w.root??w.path)===rawPath);
        if(entry){entry.id=wid;entry.connected=true;}
        currentSelection='ws:'+wid;populateSelector();updateUrl();
      }
      if(!wid)throw new Error('无效项目');
      const bundle=await (slice?api(bundlePath(wid,subdir)):streamBundle(wid,subdir,ticket));
      if(ticket!==switchTicket||!bundle)return;
      activeWorkspaceId=wid;
      await applyBundle(bundle,wid);
    }catch(err){
      if(ticket===switchTicket){root.TraceAtlasApp.setStatusNote('读取失败：'+err.message);root.TraceAtlasApp.finishLoadProgress();}
    }finally{if(ticket===switchTicket)loading=false;}
  }

  async function pollLiveWorkspace(){
    if(!isOnline||!activeWorkspaceId||loading||polling||document.hidden)return;
    polling=true;
    const wid=activeWorkspaceId,subdir=currentSubdir,ticket=switchTicket;
    const isCurrent=()=>ticket===switchTicket&&wid===activeWorkspaceId&&subdir===currentSubdir;
    try{
      const st=await api('/api/events/status?workspace='+encodeURIComponent(wid));
      if(!isCurrent())return;
      if((sequence(st)!=null&&(lastSequence==null||sequence(st)>lastSequence))||(workspaceSyncing&&st.syncing===false)){
        const bundle=await api(bundlePath(wid,subdir));
        if(!isCurrent())return;
        await applyBundle(bundle,wid,{preserveState:true});
      }
    }catch{}finally{polling=false;}
  }

  async function browseFolder(targetPath){
    const errEl=$('workspace-picker-error'),listEl=$('workspace-folders'),confirmBtn=$('workspace-confirm');
    errEl.textContent='';
    confirmBtn.disabled=true;
    try{
      const res=await api('/api/folders'+(targetPath?'?path='+encodeURIComponent(targetPath):''));
      folderState=res;
      $('workspace-path').value=res.path;
      $('workspace-parent').disabled=!res.parent;
      listEl.replaceChildren(...res.folders.map(item=>{
        const btn=document.createElement('button');
        btn.type='button';
        btn.textContent='📁 '+item.name;
        btn.onclick=()=>browseFolder(item.path);
        return btn;
      }));
      confirmBtn.disabled=false;
    }catch(err){
      errEl.textContent=err.message;
    }
  }

  function openFolderPicker(){
    const dialog=$('workspace-picker');
    if(!dialog)return;
    dialog.showModal();
    browseFolder();
  }

  function bindPicker(){
    const dialog=$('workspace-picker');
    if(!dialog)return;
    $('workspace-picker-close').onclick=()=>dialog.close();
    $('workspace-path-form').onsubmit=e=>{
      e.preventDefault();
      browseFolder($('workspace-path').value.trim());
    };
    $('workspace-path').oninput=()=>{$('workspace-confirm').disabled=!$('workspace-path').value.trim();};
    $('workspace-parent').onclick=()=>{if(folderState?.parent)browseFolder(folderState.parent);};
    $('workspace-confirm').onclick=async()=>{
      const rawPath=$('workspace-path').value.trim();
      if(!rawPath)return;
      $('workspace-confirm').disabled=true;
      $('workspace-picker-error').textContent='';
      try{
        const connected=await api('/api/workspaces',{path:rawPath});
        const refreshed=await api('/api/workspaces');
        workspaces=refreshed.workspaces||[];
        if(!workspaces.some(w=>w.id===connected.id)){
          workspaces.unshift({id:connected.id,name:connected.name,path:connected.path,connected:true,session_count:0,sessions:[]});
        }
        dialog.close();
        await selectSource('ws:'+connected.id);
      }catch(err){
        $('workspace-picker-error').textContent=err.message;
        $('workspace-confirm').disabled=false;
      }
    };
  }

  let chatFileInput=null;
  function importChatDialog(){
    if(!isOnline||!activeWorkspaceId)return;
    if(!chatFileInput){
      chatFileInput=document.createElement('input');
      chatFileInput.type='file';
      chatFileInput.accept='.json,application/json';
      chatFileInput.style.display='none';
      document.body.append(chatFileInput);
      chatFileInput.onchange=async()=>{
        const file=chatFileInput.files?.[0];
        chatFileInput.value='';
        if(!file||!activeWorkspaceId)return;
        try{
          if(file.size>16*1024*1024)throw new Error('请选择 16 MiB 以内的聊天导出文件。');
          const doc=JSON.parse(await file.text());
          const wid=activeWorkspaceId,subdir=currentSubdir,ticket=switchTicket;
          const res=await api('/api/import-chat?workspace='+encodeURIComponent(wid),doc);
          const bundle=await api(bundlePath(wid,subdir));
          if(wid!==activeWorkspaceId||ticket!==switchTicket||subdir!==currentSubdir)return;
          await applyBundle(bundle,wid,{note:'已导入 '+res.turns+' 轮对话'});
        }catch(err){
          root.TraceAtlasApp.setStatusNote('导入失败：'+err.message);
        }
      };
    }
    chatFileInput.click();
  }

  root.TraceAtlasOnline={importChatDialog};

  $('review-dataset').onchange=e=>selectSource(e.target.value);
  $('review-subdir').onchange=e=>selectSource(currentSelection,{subdir:e.target.value,slice:true});
  bindPicker();

  (async function boot(){
    const requested=new URLSearchParams(location.search).get('dataset');
    if(!isOnline){
      currentSelection=requested==='sszx'?'sszx':'sts2';
      populateSelector();
      await selectSource(currentSelection,{preserveUrl:true});
      return;
    }
    try{
      const res=await api('/api/workspaces');
      workspaces=res.workspaces||[];
    }catch{
      workspaces=[];
    }
    let initial='sts2';
    if(requested&&(['sts2','sszx'].includes(requested)||workspaces.some(w=>('ws:'+w.id)===requested||('path:'+w.path)===requested))){
      initial=requested;
    }else if(workspaces.length){
      const first=workspaces.find(w=>w.id)||workspaces[0];
      initial=first.id?'ws:'+first.id:'path:'+first.path;
    }
    currentSelection=initial;
    populateSelector();
    await selectSource(initial,{preserveUrl:true,subdir:new URLSearchParams(location.search).get('subdir')??''});
    setInterval(pollLiveWorkspace,2000);
  })();
})(globalThis);
