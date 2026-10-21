const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../app/plugins/wiki/static/wiki_navigation.js'),'utf8');
function mount(wide=true,session=new Map(),hash=''){
 const document={activeElement:null};
 const node=()=>({dataset:{},hidden:false,disabled:true,value:'',textContent:'',addEventListener(type,handler){this['on'+type]=handler;},focus(){document.activeElement=this;}});
 const media={matches:wide,addEventListener(type,handler){this.onchange=handler;}};
 const panel=()=>{const summary=node(),link=node(),inside=node();return {open:false,summary,link,inside,querySelector:()=>summary,querySelectorAll:()=>[link],contains:value=>[summary,link,inside].includes(value),addEventListener(type,handler){this['on'+type]=handler;}};};
 const tree=panel(),graph=panel(),search=node(),clear=node(),status=node(),heading=node();
 const rows=[{topic:'root',title:'RAG',ancestors:''},{topic:'child',title:'Embedding',ancestors:'root'},{topic:'other',title:'SQL',ancestors:''}].map(value=>Object.assign(node(),{dataset:value}));
 const nodes={'#wiki-app':node(),'[data-wiki-tree]':tree,'[data-wiki-graph]':graph,'#wiki-tree-search':search,'#wiki-tree-clear':clear,'#wiki-tree-status':status};
 document.querySelector=key=>nodes[key]||null;document.querySelectorAll=()=>rows;document.getElementById=()=>heading;
 const context={document,location:{hash},matchMedia:()=>media,tabLearningStore:{get:key=>session.get(key),set:(key,value)=>session.set(key,JSON.parse(JSON.stringify(value)))}};context.window=context;vm.createContext(context);vm.runInContext(script,context);
 return {tree,graph,search,clear,status,rows,document,heading,session,
  resize(value){media.matches=value;media.onchange();},click(panel){panel.summary.onclick();panel.open=!panel.open;},filter(value){search.value=value;search.oninput();}};
}
const desktop=mount();assert.equal(desktop.tree.open,true);assert.equal(desktop.graph.open,true);assert.equal(desktop.search.disabled,false);
desktop.filter('Embedding');assert.equal(desktop.rows[0].hidden,false);assert.equal(desktop.rows[1].hidden,false);assert.equal(desktop.rows[2].hidden,true);assert.match(desktop.status.textContent,/1/);
desktop.clear.onclick();assert.equal(desktop.rows.some(row=>row.hidden),false);assert.equal(desktop.document.activeElement,desktop.search);
desktop.document.activeElement=desktop.graph.inside;desktop.resize(false);assert.equal(desktop.tree.open,false);assert.equal(desktop.graph.open,false);assert.equal(desktop.document.activeElement,desktop.graph.summary);
desktop.click(desktop.graph);assert.equal(desktop.graph.open,true);const reopened=mount(false,desktop.session);assert.equal(reopened.graph.open,true);
reopened.click(reopened.tree);reopened.tree.link.onclick();assert.equal(mount(false,reopened.session).tree.open,false);
const mobile=mount(false);assert.equal(mobile.tree.open,false);assert.equal(mobile.graph.open,false);mobile.resize(true);assert.equal(mobile.tree.open,true);
const focused=mount(true,new Map(),'#wiki-topic-title');assert.equal(focused.document.activeElement,focused.heading);
console.log('Wiki navigation: mobile defaults, explicit preferences, focus restoration and title-only tree search passed');
