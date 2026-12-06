/* Lazy Markdown for recorded dialogue; original text and navigation stay intact. */
(() => {
  'use strict';
  const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e;};
  const dialog=node('dialog',null,'integration-dialog turn-reading-dialog');
  const head=node('div',null,'dialog-heading'),heading=node('h2','对话正文'),close=node('button','关闭');
  close.type='button';close.onclick=()=>dialog.close();head.append(heading,close);
  const body=node('div',null,'dialog-content');dialog.append(head,body);document.body.append(dialog);
  function prose(source){const result=AtlasAIAnswer.render(source,{references:false});result.classList.add('turn-prose');return result;}
  function reader(label,source){
    heading.textContent=label;body.replaceChildren();
    const toolbar=node('div',null,'turn-message-tools'),rawButton=node('button','查看原文');rawButton.type='button';
    const formatted=prose(source),raw=node('pre',source,'turn-raw');raw.hidden=true;
    rawButton.onclick=()=>{raw.hidden=!raw.hidden;formatted.hidden=!raw.hidden;rawButton.textContent=raw.hidden?'查看原文':'返回排版';};
    toolbar.append(rawButton);body.append(toolbar,formatted,raw);dialog.showModal();body.scrollTop=0;
  }
  function capture(host,key){
    const saved=host.dataset.shown===key?new Map([...host.querySelectorAll('.turn-disclosure')].map(section=>[section.id,section])):new Map();
    if(saved.size)saved.scrollTop=host.scrollTop;return saved;
  }
  function mount(host,entries,saved=new Map()){
    for(const [id,label,source] of entries){
      const placeholder=host.querySelector('#'+id),previous=saved.get(id);if(!placeholder)continue;
      if(previous&&previous._turnSource===source){placeholder.replaceWith(previous);continue;}
      const section=placeholder;section._turnSource=source;
      const summary=section.querySelector('summary'),expand=node('button','展开','turn-read-full');
      expand.type='button';expand.title='展开阅读'+label;expand.setAttribute('aria-label','展开阅读'+label);
      expand.onclick=e=>{e.preventDefault();e.stopPropagation();reader(label,source);};summary.append(expand);
      const content=node('div',null,'turn-message-content');section.append(content);
      let rendered=false;
      const render=()=>{if(!section.open||rendered)return;rendered=true;content.append(prose(source));};
      section.addEventListener('toggle',render);render();
    }
    if(saved.size)host.scrollTop=saved.scrollTop;
  }
  globalThis.TurnContent={capture,mount};
})();
