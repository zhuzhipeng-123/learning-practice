(() => {
const root=document.querySelector('#wiki-app');if(!root)return;
const tree=document.querySelector('[data-wiki-tree]'),graph=document.querySelector('[data-wiki-graph]');
const media=window.matchMedia('(min-width:768px)'),key='learning-wiki-navigation';
const preferences=tabLearningStore.get(key)||{};
const mode=()=>media.matches?'desktop':'mobile';
function centerGraph(){
  const frame=graph?.querySelector('.wiki-graph-scroll'),rect=graph?.querySelector('.wiki-graph-node.current rect');
  if(!frame || !rect || typeof rect.getAttribute!=='function')return;
  frame.scrollLeft=Math.max(0,Number(rect.getAttribute('x'))+110-frame.clientWidth/2);
  frame.scrollTop=Math.max(0,Number(rect.getAttribute('y'))+42-frame.clientHeight/2);
}
function apply(){for(const [name,panel] of [['tree',tree],['graph',graph]]){
  if(!panel)continue;const value=preferences[mode()+'_'+name];const open=typeof value==='boolean'?value:media.matches;
  if(!open && panel.contains(document.activeElement))panel.querySelector('summary').focus();panel.open=open;if(name==='graph' && open)centerGraph();
}}
for(const [name,panel] of [['tree',tree],['graph',graph]])if(panel)panel.querySelector('summary').addEventListener('click',()=>{
  preferences[mode()+'_'+name]=!panel.open;tabLearningStore.set(key,preferences);
});
media.addEventListener('change',apply);apply();
graph?.addEventListener('toggle',()=>{if(graph.open)centerGraph();});
for(const link of tree?.querySelectorAll('a')||[])link.addEventListener('click',()=>{
  if(!media.matches){preferences.mobile_tree=false;tabLearningStore.set(key,preferences);}
});
const search=document.querySelector('#wiki-tree-search'),clear=document.querySelector('#wiki-tree-clear'),status=document.querySelector('#wiki-tree-status');
const nodes=[...document.querySelectorAll('[data-wiki-tree-node]')];
function filter(){const needle=search.value.trim().toLocaleLowerCase();const matches=nodes.filter(node=>node.dataset.title.toLocaleLowerCase().includes(needle));
  const visible=new Set(matches.flatMap(node=>[node.dataset.topic,...(node.dataset.ancestors||'').split(' ')]));
  for(const node of nodes)node.hidden=!!needle && !visible.has(node.dataset.topic);
  clear.hidden=!needle;status.textContent=needle?`找到 ${matches.length} 个主题；同时显示上级位置。`:'';
}
if(search){search.disabled=false;search.addEventListener('input',filter);clear.onclick=()=>{search.value='';filter();search.focus();};}
const anchor=location.hash.slice(1);
if(['wiki-topic-title','wiki-relationships','wiki-backlinks','wiki-cards'].includes(anchor))document.getElementById(anchor)?.focus({preventScroll:true});
})();
