import assert from 'node:assert/strict';
import test from 'node:test';
import {newPipeline, projection, type Pipeline} from '../../../src/app/web/src/workflow/graph.ts';
import {worldProjection,type World} from '../../../src/app/web/src/world/world.ts';
import {duplicateBlock,duplicateComponent,disconnectBlock,disconnectWorld} from '../../../src/app/web/src/workflow/block-actions.ts';

const graph:Pipeline={...newPipeline('test'),steps:{
  end:{operation:'simulate',obj:'@plan',after:['plan']},
  plan:{operation:'schedule',obj:'@start',after:'start',attributes:{options:{seed:15}}},
  start:{operation:'prepare',obj:'@input',after:[]},
}};
const bindings={input:'world',step_1:'spare'};

test('a copied operation keeps its own data source, deep-copies settings and follows the actual Python tail',()=>{
  const before=structuredClone(graph);
  const {pipeline,id,bindings:next}=duplicateBlock(graph,bindings,'plan');
  assert.equal(id,'step_2');
  assert.deepEqual(pipeline.steps[id],{...graph.steps.plan,after:['end']});
  assert.deepEqual(next,bindings);
  pipeline.steps[id].attributes!.options.seed=25;
  assert.deepEqual(graph,before);
  assert.throws(()=>duplicateBlock(graph,bindings,'input'),/IDE/);
  assert.throws(()=>duplicateBlock(graph,bindings,'missing'), /\[\d{4}\] Выберите операцию на схеме/);
});

test('MSB steps resolve their implicit input before being duplicated or disconnected',()=>{
  const chain={...newPipeline('chain'),steps:{first:{operation:'inspect'},second:{operation:'inspect',after:['first']}}};
  const copy=duplicateBlock(chain,{sensor:'source'},'first');
  assert.equal(copy.pipeline.steps[copy.id].obj,'@sensor');
  assert.deepEqual(copy.pipeline.steps[copy.id].after,['second']);
  assert.equal(disconnectBlock(chain,{},'data:first:second').steps.second.obj,null);
});

test('disconnecting data on either board preserves Python order, parameters and unrelated inputs',()=>{
  const before=structuredClone(graph);
  for(const key of ['data:start:plan','order:start:plan','calculation:data:start:plan']){
    const next=disconnectBlock(graph,bindings,key);
    assert.deepEqual(next.steps.plan,{...graph.steps.plan,obj:null});
    const links=projection(next,bindings,{}).edges.map(e=>e.id);
    assert.ok(links.includes('order:start:plan') && !links.includes('data:start:plan'));
    assert.throws(()=>disconnectBlock(next,bindings,'order:start:plan'),/порядок/i);
  }
  assert.deepEqual(graph,before);
  const param=structuredClone(graph);
  param.steps.plan.attributes!.weights='@start.value';
  assert.throws(()=>disconnectBlock(param,bindings,'data:start:plan'),/параметр/);
  assert.throws(()=>disconnectBlock(graph,bindings,'data:start:end'));
});

const model:World={type:'DataProduct',name:'world',data:{system_id:'w',components:[
  {id:'platform',kind:'spacecraft',roles:['carrier'],title:'Аппарат'},
  {id:'instrument_1',kind:'instrument',roles:['instrument'],title:'Прибор'},
  {id:'tx',kind:'transmitter',roles:['transmitter'],title:'Передатчик'},
  {id:'rx',kind:'receiver',roles:['receiver'],title:'Приёмник'},
],mounts:[
  {instrument_id:'instrument_1',carrier_id:'platform',position_m:[1,2,3],quaternion_wxyz:[1,0,0,0]},
  {instrument_id:'tx',carrier_id:'platform',position_m:[2,3,4],quaternion_wxyz:[1,0,0,0]},
],connections:[{id:'line:x',transmitter_id:'tx',receiver_id:'rx'}],
model_bindings:[{component_id:'instrument_1',input_ref:'physical',object_id:'instrument:feed'},
                {component_id:'rx',input_ref:'station',object_id:'receiver:0'}],
observations:[{id:'scan',instrument_ids:['instrument_1'],target_id:'source'}],transfers:[]}};

test('copying a mounted instrument preserves geometry without sharing a physical model or duplicating requests',()=>{
  const before=structuredClone(model);
  const {id,world}=duplicateComponent(model,'instrument_1');
  assert.equal(id,'instrument_2');
  assert.deepEqual(world.data.mounts.at(-1),{...model.data.mounts[0],instrument_id:id});
  assert.deepEqual(world.data.model_bindings,model.data.model_bindings);
  assert.deepEqual(world.data.observations,model.data.observations);
  world.data.components.at(-1)!.roles.push('carrier');
  world.data.mounts.at(-1)!.position_m[0]=77;
  assert.deepEqual(model,before);
  assert.notEqual(duplicateComponent(world,'instrument_1').id,id);
  assert.throws(()=>duplicateComponent(model,'not-found'));
});

test('only explicit removable relations are deleted, using actual world edge identities',()=>{
  const before=structuredClone(model);
  const edges=worldProjection(model,graph,bindings,{},{}).edges.map(e=>e.id);
  for (const id of ['mount:1','connection:line:x','binding:1']) assert.ok(edges.includes(id));
  assert.equal(disconnectWorld(model,'mount:1').data.mounts.length,1);
  assert.equal(disconnectWorld(model,'connection:line:x').data.connections.length,0);
  assert.equal(disconnectWorld(model,'binding:1').data.model_bindings!.length,1);
  for(const id of ['mount:0','mount:','mount:-1','binding:9','binding:0','member:rx','program-goals','measurement:instrument_1'])
    assert.throws(()=>disconnectWorld(model,id));
  const active=structuredClone(model);
  active.data.transfers.push({id:'send',connection_id:'line:x',instrument_ids:['instrument_1'],observation_ids:['scan']});
  assert.throws(()=>disconnectWorld(active,'connection:line:x'),/передач/i);
  assert.throws(()=>disconnectWorld(active,'mount:1'),/передач/i);
  assert.throws(()=>disconnectWorld(active,'binding:1'),/передач/i);
  assert.deepEqual(model,before);
});
