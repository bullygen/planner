'use strict';
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const path=require('path');
class Element {
  constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.dataset={};this.style={};this.attrs={};this.events={};this.className='';this.ownText='';}
  set textContent(value){this.ownText=String(value);this.children=[];}
  get textContent(){return this.ownText+this.children.map(child=>child.textContent).join('');}
  get lastChild(){return this.children.at(-1);}
  get classList(){return {contains:name=>this.className.split(' ').includes(name)};}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=[...children];this.ownText='';}
  setAttribute(key,value){this.attrs[key]=String(value);}
  addEventListener(type,handler){(this.events[type]??=[]).push(handler);}
  removeEventListener(type,handler){this.events[type]=(this.events[type]||[]).filter(fn=>fn!==handler);}
  all(){return [this,...this.children.flatMap(child=>child.all())];}
  querySelector(query){const index=query.match(/data-request-index="(\d+)"/)?.[1];return this.all().find(node=>node.dataset.requestIndex===index);}
  getBoundingClientRect(){return {width:1000};}
  setPointerCapture(id){this.pointer=id;}
  hasPointerCapture(id){return this.pointer===id;}
  releasePointerCapture(){this.pointer=null;}
  focus(){document.activeElement=this;}
  async trigger(type,values={}){for(const fn of [...(this.events[type]||[])])await fn({type,target:this,preventDefault(){},...values});}
}
const document={createElement:tag=>new Element(tag),activeElement:null};
const context={document};vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[2]||'src/app/backend/aps_app/ui/program_calendar.js','utf8'),context);
const C=context.ProgramCalendar;
const source={type:'DataProduct',name:'program',format_id:'experiment-system-1.0',data:{
  epoch_utc:'2026-01-01T00:00:00Z',horizon_s:200,components:[{id:'source',title:'Источник'}],
  model_bindings:[{input_ref:'physical'}],observations:[{id:'scan',target_id:'source',window_s:[60,90],duration_s:20}],transfers:[]}};
const ctx={projectId:'p',fingerprint:'original',project:{items:{physical:{scenario:{time_quantum_s:5}}}}};
const host=new Element('section');let writable=true,fail=true,requests=[],saved=[],calculations=[];
const ui=C.attach({host,context:()=>ctx,canWrite:()=>writable,
  persist:async (entity,origin)=>{requests.push({entity,origin});if(fail)throw Error('Конфликт версии');return entity;},
  saved:async (...args)=>saved.push(args),properties(){},openSource(){},calculate:name=>calculations.push(name)});
const button=text=>host.all().find(node=>node.tagName==='BUTTON'&&node.textContent===text);
const event=()=>host.all().find(node=>node.classList.contains('program-event'));
async function main(){
  assert(ui.load(source));assert(!ui.dirty());
  await button('Рассчитать опыт').trigger('click');assert.deepStrictEqual(calculations,['program']);
  assert(event().classList.contains('automatic'));
  await event().trigger('keydown',{key:'ArrowRight',shiftKey:false});
  assert(ui.dirty());assert(!event().classList.contains('automatic'));
  await button('Рассчитать опыт').trigger('click');assert.strictEqual(calculations.length,1);
  assert.strictEqual(document.activeElement,event());
  ctx.fingerprint='changed';
  await button('Сохранить новую версию').trigger('click');
  assert(ui.dirty());assert(host.textContent.includes('Конфликт версии'));
  assert.strictEqual(requests[0].origin.fingerprint,'original');
  assert.strictEqual(requests[0].entity.data.observations[0].start_s,65);
  assert.strictEqual(JSON.stringify(requests[0].entity.data.observations[0].window_s),'[60,90]');
  assert(!Object.hasOwn(source.data.observations[0],'start_s'));
  ui.load(source);fail=false;await button('Сохранить новую версию').trigger('click');assert(!ui.dirty());assert.strictEqual(saved.length,1);
  assert.strictEqual(requests.at(-1).origin.fingerprint,'changed');
  ui.load(source);writable=false;
  await event().trigger('keydown',{key:'ArrowRight'});assert(!ui.dirty());
  writable=true;ui.load(source);
  const bar=event();await bar.trigger('pointerdown',{pointerId:1,button:0,clientX:300});
  await bar.trigger('pointermove',{clientX:325});await bar.trigger('pointercancel',{pointerId:1});assert(!ui.dirty());
  const resize=event();await resize.trigger('pointerdown',{pointerId:2,button:0,clientX:300,target:resize.lastChild});
  await resize.trigger('pointermove',{clientX:325});await resize.trigger('pointerup',{pointerId:2});
  assert(ui.dirty());await button('Сохранить новую версию').trigger('click');
  assert.strictEqual(requests.at(-1).entity.data.observations[0].duration_s,25);
  const released=C.revise(requests.at(-1).entity,'scan',{start:null});
  assert(!Object.hasOwn(released.data.observations[0],'start_s'));
  assert.strictEqual(released.data.observations[0].duration_s,25);
  assert.throws(()=>C.revise(source,'scan',{start:85}),/окно/);
  assert.throws(()=>C.revise(source,'scan',{duration:NaN}),/длительность/);
  assert.strictEqual(C.shift({window_s:[61,90],duration_s:20},0,false,5).start,65);
  assert.strictEqual(C.shift({window_s:[61,90],duration_s:20},-100,false,5).start,65);
  assert.throws(()=>C.shift({window_s:[61,64],duration_s:2},0,false,5),/сетке/);
  assert.strictEqual(C.sourceName({schedule:{scenario:{provenance:{system_program:{system_name:'program'}}}}}),'program');
  let finish,called=false;
  // Изменение проекта во время сохранения не должно выбирать объект другого проекта.
  const staleHost=new Element('section');
  const pending=C.attach({host:staleHost,context:()=>ctx,canWrite:()=>true,
    persist:()=>new Promise(resolve=>finish=resolve),saved:()=>{called=true;},properties(){},openSource(){}});
  pending.load(source);
  await staleHost.all().find(node=>node.classList.contains('program-event')).trigger('keydown',{key:'ArrowRight'});
  const promise=staleHost.all().find(node=>node.textContent==='Сохранить новую версию').trigger('click');
  ctx.projectId='other';pending.load({...source,name:'other-program'});finish({name:'saved'});await promise;
  assert(!called);assert(!pending.dirty());
  // Оболочка выбирает именно сохранённую версию, без второго сетевого чтения.
  const app=fs.readFileSync(path.join(path.dirname(process.argv[2]||'src/app/backend/aps_app/ui/program_calendar.js'),'app.js'),'utf8');
  let apiCalls=0;
  const shell={state:{projectId:'p',fingerprint:'old',project:{items:{}},selected:{name:'source'}},
    ProgramCalendar:{attach:options=>options},$:()=>({}),configurationEditor:{dirty:()=>false},canWrite:()=>true,
    api:async()=>{apiCalls++;return {result:{name:'new-program'},fingerprint:'new'};},
    selectObject:name=>{shell.state.selected={name};},tab(){},notify(){},renderObjects(){},runOperation:()=>null};
  vm.createContext(shell);
  vm.runInContext(app.slice(app.indexOf('const programCalendar ='),app.indexOf('function openProgramCalendar')),shell);
  const callbacks=vm.runInContext('programCalendar',shell),origin={projectId:'p',fingerprint:'old',sourceName:'source'};
  const returned=await callbacks.persist({name:'new-program'},origin);await callbacks.saved(returned,origin);
  assert.strictEqual(apiCalls,1);assert.strictEqual(shell.state.selected.name,'new-program');
  assert.strictEqual(shell.state.fingerprint,'new');assert(shell.state.project.items['new-program']);
  shell.state.projectId='different';shell.state.project={items:{}};shell.state.fingerprint='different';
  await callbacks.persist({name:'new-program'},origin);await callbacks.saved(returned,origin);
  assert.strictEqual(shell.state.fingerprint,'different');assert.deepStrictEqual(shell.state.project.items,{});
  console.log('Calendar: keyboard, pointer cancel/resize, immutable draft, conflicts, permissions and stale save passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
