/* Render model text as a bounded set of Markdown elements and evidence controls. */
(() => {
  'use strict';
  const allowed=new Set(['P','BR','STRONG','EM','DEL','CODE','PRE','UL','OL','LI','BLOCKQUOTE','H1','H2','H3','H4','H5','H6','HR','TABLE','THEAD','TBODY','TR','TH','TD','A']);
  const discard=new Set(['SCRIPT','STYLE','IFRAME','OBJECT','EMBED','SVG','MATH','IMG','INPUT','FORM','VIDEO','AUDIO','LINK','META']);
  function normalize(value){
    let text=String(value??'').replace(/\r\n/g,'\n');
    // Some relays return a whole answer escaped as Markdown. Restore only that shape.
    if(/^\s*\\\*\\\*[^\n]+\\\*\\\*/m.test(text)){
      text=text.replace(/\\([*`_#>\-])/g,'$1').replace(/\\\n/g,'\n');
    }
    return text;
  }
  function render(value,{references=true,jump=()=>{},describe=(kind,id)=>kind+': '+id}={}){
    const host=document.createElement('div');host.className='ai-answer ai-prose';
    const text=normalize(value),citations=new Map();
    const parsed=globalThis.marked?.parse(text,{gfm:true,breaks:false});
    if(typeof parsed!=='string'){host.textContent=text;return host;}
    // Parse inertly, then build fresh elements. No model-supplied attributes or HTML reach the live DOM.
    const doc=new DOMParser().parseFromString(parsed,'text/html');
    function appendText(parent,value,insideCode){
      if(insideCode||!references){parent.append(document.createTextNode(value));return;}
      const re=/\[(run|execution|file|event):([^\]\r\n]+)\]/g;let previous=0;
      for(const m of value.matchAll(re)){
        parent.append(document.createTextNode(value.slice(previous,m.index)));
        const kind=m[1],id=m[2].trim(),key=kind+':'+id;
        if(!citations.has(key))citations.set(key,citations.size+1);
        const b=document.createElement('button');b.type='button';b.className='ai-evidence-ref';
        b.dataset.evidenceKind=kind;b.dataset.evidenceId=id;
        b.textContent='['+citations.get(key)+']';b.title=describe(kind,id);
        b.setAttribute('aria-label','查看证据 '+citations.get(key)+'：'+b.title);
        b.onclick=()=>jump(kind,id);parent.append(b);previous=m.index+m[0].length;
      }
      parent.append(document.createTextNode(value.slice(previous)));
    }
    function copy(node,parent,insideCode=false){
      if(node.nodeType===Node.TEXT_NODE){appendText(parent,node.textContent,insideCode);return;}
      if(node.nodeType!==Node.ELEMENT_NODE||discard.has(node.tagName))return;
      if(!allowed.has(node.tagName)){for(const child of node.childNodes)copy(child,parent,insideCode);return;}
      let tag=node.tagName.toLowerCase();
      if(/^h[1-6]$/.test(tag))tag='h3';
      const out=document.createElement(tag);
      if(tag==='a'){
        const raw=node.getAttribute('href')||'';
        try{const url=new URL(raw);if(['https:','http:'].includes(url.protocol)&&!url.username&&!url.password){out.href=url.href;out.target='_blank';out.rel='noopener noreferrer';}}catch{}
      }
      if(tag==='ol'&&/^\d+$/.test(node.getAttribute('start')||''))out.start=Number(node.getAttribute('start'));
      for(const child of node.childNodes)copy(child,out,insideCode||tag==='code'||tag==='pre'||tag==='a');
      parent.append(out);
    }
    for(const child of doc.body.childNodes)copy(child,host);
    return host;
  }
  globalThis.AtlasAIAnswer={render,normalize};
})();
