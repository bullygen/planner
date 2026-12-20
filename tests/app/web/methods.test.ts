import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleContract} from '../../../src/app/web/src/forms/input-contracts.ts';
import {methodInput, trainingMethod, trainingChange, rowsOf, updateParameters} from '../../../src/app/web/src/forms/blocks/methods.ts';

const original={name:'dish',type:'ExperimentIntent',snapshot:{domain:'antennaarray',
  profile:{scheduler:'gds',outer:'nsga',twin:'antenna'},config:{training_module:'ppo',module_parameters:{ppo:{steps:4}}}}};
const engines=['outer','scheduler','twin','observation','science','training'].map(kind=>({
  kind,plugin_id:kind==='training'?'ppo':'demo-'+kind,domains:['antennaarray']}));
const catalogue={input_forms:{},system_inputs:{},engines:[...engines,
  {kind:'twin',plugin_id:'pendulum',domains:['mechanism']},
  {kind:'observation',plugin_id:'receiver',domains:['antennaarray'],capabilities:{instrument_selection:true}},
]};

test('one model offers installed roles separately from its instrument and retains independent inputs',()=>{
  const domain=original.snapshot.domain;
  let model:any=original;
  const before=structuredClone(model);
  for(const entry of engines){
    const choices=moduleContract.choices(catalogue,domain,entry.kind);
    assert.deepEqual(choices.map(option=>option.value),[entry.plugin_id]);
    model=moduleContract.select(model,entry.kind,choices[0].value);
  }
  assert.deepEqual(moduleContract.choices(catalogue,domain,'observation',true).map(row=>row.value),['receiver']);
  assert.deepEqual(model.snapshot.profile,{outer:'demo-outer',scheduler:'demo-scheduler',twin:'demo-twin',
    observation:'demo-observation',science:'demo-science'});
  assert.equal(model.snapshot.config.training_module,'ppo');
  assert.equal(moduleContract.select(model,'training','').snapshot.config.training_module,undefined);
  assert.deepEqual(moduleContract.select(model,'observation','').snapshot.profile,
    {...model.snapshot.profile,observation:'',science:''});
  assert.deepEqual(original,before);
  const changed=updateParameters(model,'demo-scheduler',{slots_s:[12,34],preferred_start_s:{a:12}});
  assert.deepEqual(changed.snapshot.config.module_parameters,{ppo:{steps:4},'demo-scheduler':{slots_s:[12,34],preferred_start_s:{a:12}}});
  assert.deepEqual(model.snapshot.config.module_parameters,{ppo:{steps:4}});
});

test('training and optimization resolve the same direct intent or a single prepared model',()=>{
  const project={dish:original,world:{type:'DataProduct',format_id:'experiment-system-1.0',
    data:{model_bindings:[{input_ref:'dish'},{input_ref:'dish'}]}}};
  const bindings={scope:'dish',setup:'world'};
  const steps={program:{operation:'prepare',obj:'@setup'}};
  assert.equal(methodInput('scope',bindings,steps,project),original);
  assert.equal(methodInput('program',bindings,steps,project),original);
  project.world.data.model_bindings.push({input_ref:'other'});
  assert.equal(methodInput('program',bindings,steps,project),undefined);
  assert.equal(trainingMethod({},original),'ppo');
  assert.equal(trainingMethod({module:'other'},original),'other');
  const step={operation:'train',attributes:{module:'other',training_data:'@cases',parameters:{alpha:0.1}}};
  assert.deepEqual(trainingChange(step,'',original).attributes,{training_data:'@cases'});
  assert.deepEqual(trainingChange(step,'other',original),step);
  assert.equal(step.attributes.parameters.alpha,0.1);
});

test('schema identifies typed lists and numeric dictionaries without inventing fields',()=>{
  assert.equal(rowsOf({type:'array',items:{type:'number'},minItems:2}),'array');
  assert.equal(rowsOf({type:'array',items:{type:'string'}}),'array');
  assert.equal(rowsOf({type:'object',additionalProperties:{type:'integer'}}),'map');
  assert.equal(rowsOf({type:'object',properties:{x:{type:'number'}}}),undefined);
  assert.equal(rowsOf({type:'array',items:{type:'object'}}),undefined);
});
