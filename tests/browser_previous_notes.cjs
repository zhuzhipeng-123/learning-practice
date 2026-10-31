const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname,'../app/static/previous_notes.js'),'utf8');
const settle = () => new Promise(resolve=>setImmediate(resolve));

function mount(observer=true) {
  const observers=[], regions=[], requests=[], draft={answer:'new answer',note:'new note'};
  let reply;
  const context={document:{querySelectorAll:()=>regions,addEventListener(type,fn){this[type]=fn;}},
    requestJSON:(url,options)=>new Promise((resolve,reject)=>{requests.push({url,options});reply={resolve,reject};}),
    localStorage:{getItem(){throw Error('prior notes must not touch drafts');},setItem(){throw Error('prior notes must not touch drafts');}}};
  context.window=context;
  if(observer) context.IntersectionObserver=class {
    constructor(callback){this.callback=callback;observers.push(this);}
    observe(region){this.region=region;} unobserve(){}
  };
  vm.createContext(context);vm.runInContext(source,context);
  function add(id) {
    const content={textContent:''},retry={hidden:true},exposure={hidden:true};
    const owner={open:false,parentElement:null};
    const region={dataset:{previousNote:id},visible:false,owner,closest(){return owner;},
      getClientRects(){return this.visible?[{}]:[];},
      querySelector(key){return {'[data-note-content]':content,'[data-note-retry]':retry,'[data-note-exposure]':exposure}[key];}};
    regions.push(region);context.learningPreviousNotes.bind();
    return {region,content,retry,exposure};
  }
  return {context,add,requests,draft,
    intersect(region){if(observer) observers[0].callback([{target:region,isIntersecting:true}]);},
    get reply(){return reply;},
    show(region){region.owner.open=true;region.visible=true;context.document.toggle();if(observer) observers[0].callback([{target:region,isIntersecting:true}]);else context.document.toggle();}};
}

(async()=>{
  const test=mount();const first=test.add('old-task');
  assert.equal(test.requests.length,0,'closed/offscreen notes stay unexposed');
  first.region.visible=true;
  test.intersect(first.region);
  assert.equal(test.requests.length,0,'even a spurious intersection cannot reveal a closed disclosure');
  test.context.learningPreviousNotes.bind();
  assert.equal(test.requests.length,0,'closed disclosure prevents fallback and observer reads');
  test.show(first.region);assert.equal(test.requests.length,1);
  test.show(first.region);assert.equal(test.requests.length,1,'one in-flight read');
  test.draft.note='newer note';
  test.reply.reject(Error('response lost after exposure'));await settle();
  assert.equal(first.retry.hidden,false);assert.match(first.content.textContent,/response lost/);
  first.retry.onclick();assert.equal(test.requests.length,2);
  assert.equal(test.requests[1].options.method,'POST');
  assert.equal(test.requests[1].options.headers['X-Requested-With'],'learning-practice');
  const unsafe='<img src=x onerror=alert(1)>\nprior note';
  test.reply.resolve({note:unsafe,exposed:true});await settle();
  assert.equal(first.content.textContent,unsafe);assert.equal(first.exposure.hidden,false);
  assert.equal(test.draft.note,'newer note');
  test.context.learningPreviousNotes.bind();test.show(first.region);assert.equal(test.requests.length,2);
  const second=test.add('replaced-task');test.show(second.region);
  test.reply.resolve({note:null,exposed:false});await settle();
  assert.match(second.content.textContent,/上次未填写备注/);assert.equal(second.exposure.hidden,true);
  const fallback=mount(false);const hidden=fallback.add('no-observer');
  assert.equal(fallback.requests.length,0);fallback.show(hidden.region);
  fallback.reply.resolve({note:'visible',exposed:true});await settle();
  assert.equal(hidden.content.textContent,'visible');
  console.log('Prior notes: visibility, response loss, retry, text safety, newer drafts and rerender passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
