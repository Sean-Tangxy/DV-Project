/* Lazy Markdown for recorded dialogue; original text and navigation stay intact. */
(() => {
  'use strict';
  const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e;};
  function prose(source){const result=AtlasAIAnswer.render(source,{references:false});result.classList.add('turn-prose');return result;}
  function capture(host,key){
    const saved=host.dataset.shown===key?new Map([...host.querySelectorAll('.turn-disclosure')].map(section=>[section.id,section])):new Map();
    if(saved.size)saved.scrollTop=host.scrollTop;return saved;
  }
  function mount(host,entries,saved=new Map()){
    for(const [id,label,source] of entries){
      const placeholder=host.querySelector('#'+id),previous=saved.get(id);if(!placeholder)continue;
      if(previous&&previous._turnSource===source){placeholder.replaceWith(previous);continue;}
      const section=placeholder;section._turnSource=source;
      const content=node('div',null,'turn-message-content');section.append(content);
      let rendered=false;
      const render=()=>{if(!section.open||rendered)return;rendered=true;content.append(prose(source));};
      section.addEventListener('toggle',render);render();
    }
    if(saved.size)host.scrollTop=saved.scrollTop;
  }
  globalThis.TurnContent={capture,mount};
})();
