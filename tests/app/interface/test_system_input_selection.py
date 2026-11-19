"""Поздний ответ описателя не меняет выбранный вход и не создаёт повторные запросы."""
import subprocess
from pathlib import Path


def test_async_model_object_choices_preserve_current_selection():
    script = Path('src/app/backend/aps_app/ui/input_form.js').resolve()
    program = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
class Element {
  constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.listeners={};this.dataset={};this.value='';this.validity='';}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  addEventListener(name,fn){(this.listeners[name]??=[]).push(fn);}
  dispatchEvent(event){for(const fn of this.listeners[event.type]||[])fn(event);}
  setAttribute(name,value){this[name]=value;}
  setCustomValidity(value){this.validity=value;}
  reportValidity(){return !this.validity && (!this.required || !!this.value);}
  querySelectorAll(query){const all=this.children.flatMap(c=>[c,...c.querySelectorAll('*')]);return query==='input, select'?all.filter(c=>['INPUT','SELECT'].includes(c.tagName)):all;}
  querySelector(query){return this.querySelectorAll('*').find(el=>query.includes('binding-loading')&&el.dataset.bindingLoading==='true')||null;}
}
const document={createElement:tag=>new Element(tag)};
const context={document,structuredClone,Promise,Event:class{constructor(type){this.type=type;}},ConfigurationHelp:{parseEditor:el=>JSON.parse(el.value)}};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
const api=context.InputFormEditor, host=new Element('section'),editor=new Element('textarea');
let project={items:{first:{name:'first',type:'ExperimentIntent',scenario:{scenario:'network'}},second:{name:'second',type:'ExperimentIntent',scenario:{scenario:'network'}}}};
const catalogue={system_inputs:{network:{input_type:'ExperimentIntent',scenarios:['network'],formats:[]}},input_forms:{form:{title:'Bindings',schema:{type:'object',properties:{
  source:{type:'string','x-project-input':true},target:{type:'string','x-input-objects-from':'source'}},required:['source','target']}}}};
editor.value=JSON.stringify({provenance:{input_form:'form'},source:'first',target:'old-object'});
const replies={},calls=[];
const picker=api.attach({host,editor,catalogue:()=>catalogue,canWrite:()=>true,project:()=>project,
  describeInput:name=>{calls.push(name);return new Promise(resolve=>{replies[name]=resolve;});}});
const field=name=>host.querySelectorAll('input, select').find(el=>el.dataset.inputPath===JSON.stringify([name]));
const flush=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 picker.refresh();await flush();assert.deepStrictEqual(calls,['first']);assert.throws(()=>picker.validate());
 assert(!field('target').children.some(row=>(row.textContent||'').includes('недоступно')));
 field('source').value=JSON.stringify('second');field('source').dispatchEvent({type:'input'});
 await flush();assert.deepStrictEqual(calls,['first','second']);
 replies.second({objects:[{id:'new-object',title:'New object'}]});await flush();
 assert(field('target').validity);assert.strictEqual(JSON.parse(editor.value).target,'old-object');
 field('target').value=JSON.stringify('new-object');field('target').dispatchEvent({type:'input'});
 replies.first({objects:[{id:'old-object',title:'Old object'}]});await flush();
 assert.strictEqual(JSON.parse(editor.value).source,'second');assert.strictEqual(JSON.parse(editor.value).target,'new-object');
 assert.strictEqual(field('target').value,JSON.stringify('new-object'));picker.validate();
 picker.refresh();await flush();assert.deepStrictEqual(calls,['first','second']);
 project={items:{}};picker.refresh();assert(field('source').validity);
 assert.strictEqual(JSON.parse(editor.value).source,'second');
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
    subprocess.run(['node','-e',program,str(script)],check=True)
