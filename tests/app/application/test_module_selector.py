"""Выпадающие списки используют реестр и меняют только рабочую копию, не исходный объект."""
from pathlib import Path
import subprocess


def test_selector_preserves_source_filters_domains_and_decodes_parameters():
    script = Path('src/app/backend/aps_app/ui/module_selector.js').resolve()
    program = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const context = {}; vm.createContext(context); vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
const api = context.ModuleSelector;
const source = {type:'ExperimentIntent', name:'original', scenario:{scenario:'antennaarray',
  profile:{scheduler:'gds', twin:'antenna', observation:'obs', science:'science'}, config:{physical:{x:1}}}};
const catalogue = {engines:[
  {kind:'scheduler',plugin_id:'external',scenarios:['antennaarray']},
  {kind:'scheduler',plugin_id:'wrong-domain',scenarios:['spacecraft']},
  {kind:'training',plugin_id:'external-ppo',scenarios:['antennaarray']}]};
const original = JSON.stringify(source);
assert.strictEqual(api.choices(source,catalogue,'scheduler').length,1);
const changed = api.select(source,catalogue,'scheduler','external');
assert.strictEqual(changed.scenario.profile.scheduler,'external');
assert.strictEqual(JSON.stringify(source), original);
const training = api.select(source,catalogue,'training','external-ppo');
assert.strictEqual(training.scenario.config.training_module,'external-ppo');
assert.strictEqual(JSON.stringify(training.scenario.profile),JSON.stringify(source.scenario.profile));
assert.strictEqual(api.select(training,catalogue,'training','').scenario.config.training_module,undefined);
assert.throws(()=>api.select(source,catalogue,'scheduler','wrong-domain'));
assert.throws(()=>api.select(source,catalogue,'scheduler',''));
const scienceOff = api.select(source,catalogue,'observation','');
assert.strictEqual(scienceOff.scenario.profile.observation,'');
assert.strictEqual(scienceOff.scenario.profile.science,'');
const configured = api.parameter(changed,'external','start_s',60);
assert.strictEqual(configured.scenario.config.module_parameters.external.start_s,60);
assert.strictEqual(changed.scenario.config.module_parameters,undefined);
assert.strictEqual(api.decode('0', {type:'integer'}),0);
assert.strictEqual(api.decode('', {type:'number'}),undefined);
assert.strictEqual(api.decode('false', {type:'boolean'}),false);
assert.throws(()=>api.decode('1.5',{type:'integer'}));
assert.throws(()=>api.decode('"2"',{type:'number'}));
assert.strictEqual(api.scene({type:'ScienceEvaluation'}),null);
'''
    subprocess.run(['node', '-e', program, str(script)], check=True)


def test_selector_dom_change_updates_editor_without_saving_or_losing_original():
    script = Path('src/app/backend/aps_app/ui/module_selector.js').resolve()
    program = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
class Element {
  constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.dataset={};this.listeners={};this.value='';}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  addEventListener(name,cb){(this.listeners[name]??=[]).push(cb);}
  dispatchEvent(event){for(const cb of this.listeners[event.type]||[])cb(event);}
  setAttribute(name,value){this[name]=value;}
  querySelectorAll(){return this.children.flatMap(c=>[...(c.dataset.moduleField?[c]:[]),...c.querySelectorAll()]);}
  focus(){document.activeElement=this;}
}
const document={createElement:tag=>new Element(tag),activeElement:null};
const context={document,Event:class{constructor(type){this.type=type;}},ConfigurationHelp:{parseEditor:el=>JSON.parse(el.value)}};
vm.createContext(context); vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
const host=new Element('section'),editor=new Element('textarea');
const source={type:'ExperimentIntent',scenario:{scenario:'antennaarray',profile:{scheduler:'gds'},config:{}}};
editor.value=JSON.stringify(source);let changed=0;
const catalogue={configuration_types:['ExperimentIntent'],engines:[
  {kind:'scheduler',plugin_id:'gds',scenarios:['antennaarray'],capabilities:{}},
  {kind:'scheduler',plugin_id:'custom',scenarios:['antennaarray'],capabilities:{parameters_schema:{
    properties:{start_s:{type:'number',default:60,title:'Начало',minimum:0}}}}}]};
const picker=context.ModuleSelector.attach({host,editor,catalogue:()=>catalogue,canWrite:()=>true,changed:()=>changed++});
picker.refresh(); assert.strictEqual(host.hidden,false);
const select=host.querySelectorAll().find(el=>el.dataset.moduleField==='scheduler');
select.value='custom'; select.dispatchEvent({type:'change'});
assert.strictEqual(JSON.parse(editor.value).scenario.profile.scheduler,'custom');
assert.strictEqual(source.scenario.profile.scheduler,'gds'); assert.strictEqual(changed,1);
const input=host.querySelectorAll().find(el=>el.dataset.moduleField==='scheduler:start_s');
assert.strictEqual(input.value,'60'); input.value='75';input.dispatchEvent({type:'change'});
assert.strictEqual(JSON.parse(editor.value).scenario.config.module_parameters.custom.start_s,75);
assert.strictEqual(source.scenario.config.module_parameters,undefined);
'''
    subprocess.run(['node', '-e', program, str(script)], check=True)
