import assert from 'node:assert/strict';
import test from 'node:test';
import { catalogueTarget, filterGoals, goalRows, hasGoalCollection, sourceRows } from '../../../src/app/web/src/world/goals.ts';
import { worldProjection } from '../../../src/app/web/src/world/world.ts';
import { newPipeline } from '../../../src/app/web/src/workflow/graph.ts';
import type { World } from '../../../src/app/web/src/world/world.ts';

test('large observing program remains one collection node; row projection does not change raw data', () => {
  const world: World = { type: 'DataProduct', name: 'world', format_id: 'experiment-system-1.0', data: {
    system_id: 'large', components: [], mounts: [], connections: [], observations: Array.from({ length: 10000 }, (_, i) => ({
      id: 'scan-' + i, target_id: 'source-' + i, instrument_ids: ['receiver'], duration_s: 20,
      window_s: [i * 60, i * 60 + 30], extension: { raw: i } })), transfers: [],
  } };
  const before = JSON.stringify(world), graph = worldProjection(world, newPipeline('workflow'), {}, {}, {});
  assert.equal(graph.nodes.filter(node => node.data.kind === 'goals').length, 1);
  assert.equal(graph.nodes.find(node => node.data.kind === 'goals')?.data.label, 'Список целей');
  assert.equal(graph.nodes.length, 2);
  const rows = goalRows(world);
  assert.equal(rows.length, 10000);
  assert.equal(filterGoals(rows, 'source-9999 receiver')[0].id, 'scan-9999');
  assert.deepEqual(rows[9999].value.extension, { raw: 9999 });
  assert.equal(JSON.stringify(world), before);
});

test('native Goals and non-observation actions retain explicit zero and unknown values', () => {
  const input = { type: 'ExperimentIntent', name: 'intent', goals: { type: 'Goals', items: {
    service: { type: 'ObservationGoal', name: 'service', kind: 'maintenance', duration_s: 0,
      resources: ['dish'], windows: [{ start_s: 10, end_s: 20 }], description: 'Проверить привод' },
    unknown: { type: 'ObservationGoal', name: 'unknown', kind: 'transfer', duration_s: null },
  } } };
  assert.ok(hasGoalCollection(input));
  const rows = goalRows(input);
  assert.equal(rows[0].duration, '0');
  assert.equal(rows[1].duration, '—');
  assert.equal(rows[0].window, '10 … 20');
  assert.equal(filterGoals(rows, 'привод', 'maintenance').length, 1);
  assert.equal(goalRows({ type: 'DataProduct', name: 'unrelated', data: { observations: ['not goals'] } }).length, 0);
});

test('selection follows the goal ID when a generated collection changes order', () => {
  const entity = { type: 'DataProduct', name: 'world', format_id: 'experiment-system-1.0', data: {
    observations: [{ id: 'a', duration_s: 20 }, { id: 'b', duration_s: 30 }],
  } };
  const selected = goalRows(entity)[0].key;
  entity.data.observations.reverse();
  const row = goalRows(entity).find(row => row.key === selected);
  assert.equal(row?.id, 'a');
  assert.equal(row?.index, 1);
  assert.equal(row?.value.duration_s, 20);
});

test('catalog targets stay in source tables and references, not individual graph nodes or model-only nodes', () => {
  const world: World = { type: 'DataProduct', name: 'world', format_id: 'experiment-system-1.0', data: {
    system_id: 'catalogue', components: Array.from({ length: 10000 }, (_, i) => ({
      id: 'source-' + i, title: 'Источник ' + i, kind: 'sky_source', roles: ['target'] })),
    mounts: [], connections: [], model_bindings: Array.from({ length: 10000 }, (_, i) => ({
      component_id: 'source-' + i, input_ref: 'catalogue', object_id: 'source:' + i })),
    observations: [{ id: 'a', target_id: 'source-7' }, { id: 'b', target_id: 'source-7' }], transfers: [],
  } };
  const before = JSON.stringify(world);
  const graph = worldProjection(world, newPipeline('workflow'), {}, {}, {});
  assert.equal(graph.nodes.length, 2);
  assert.equal(graph.edges.length, 1);
  assert.ok(!graph.nodes.some(node => node.id === 'component:source-7' || node.id === 'model:catalogue'));
  const sources = sourceRows(world);
  assert.equal(sources.length, 10000);
  assert.equal(sources.find(row => row.id === 'source-7')?.requests, 2);
  assert.equal(sources[7].bindings[0].object_id, 'source:7');
  assert.equal(JSON.stringify(world), before);
});

test('an observed spacecraft stays a physical carrier; missing source descriptions are explicit', () => {
  assert.equal(catalogueTarget({ roles: ['carrier', 'target'] }), false);
  const world: World = { type: 'DataProduct', name: 'world', format_id: 'experiment-system-1.0', data: {
    system_id: 'tracking', components: [{ id: 'ship', title: 'Observed spacecraft', kind: 'spacecraft', roles: ['carrier', 'target'] }],
    mounts: [], connections: [], observations: [], model_bindings: [],
  } };
  assert.ok(worldProjection(world, newPipeline('workflow'), {}, {}, {}).nodes.some(node => node.id === 'component:ship'));
  assert.equal(sourceRows(world)[0].id, 'ship');
  const entity = { type: 'Goals', name: 'goals', items: { a: { name: 'a', kind: 'science_scan', target_id: 'unavailable' } } };
  const rows = sourceRows(entity);
  assert.equal(rows[0].id, 'unavailable');
  assert.equal(rows[0].component, null);
  assert.equal(rows[0].requests, 1);
});

test('edits in the target list update the source in the world, not the filtered row number', async () => {
  const { editWorldRow } = await import('../../../src/app/web/src/world/goals.ts');
  const world:World={type:'DataProduct',format_id:'experiment-system-1.0',name:'test',data:{
    system_id:'test',mounts:[],connections:[],components:[
      {id:'dish',title:'Антенна',roles:['carrier'],kind:'antenna'},
      {id:'sky',title:'Цель',roles:['target'],kind:'sky_source'}
    ],observations:[{id:'obs',target_id:'sky',duration_s:12}]}};
  const source=sourceRows(world)[0];
  const draft=editWorldRow(world,'components',source.id,{...source.component,title:'Квазар'});
  assert.equal(world.data.components[1].title,'Цель');
  assert.equal(draft.data.components[0].title,'Антенна');
  assert.equal(sourceRows(draft)[0].title,'Квазар');
  const goal=goalRows(draft)[0];
  const updated=editWorldRow(draft,goal.section,goal.id,{...goal.value,duration_s:17});
  assert.equal(goalRows(updated)[0].duration,'17');
  assert.equal(sourceRows(updated)[0].requests,1);
});

function skyFixture() {
  const world:World={type:'DataProduct',format_id:'experiment-system-1.0',name:'test',data:{
    system_id:'test',mounts:[{instrument_id:'receiver',carrier_id:'dish'}],connections:[],horizon_s:100,
    components:[{id:'sky',title:'Цель',roles:['target'],kind:'sky_source'}],
    model_bindings:[{component_id:'sky',input_ref:'model',object_id:'source:qso'}],
    observations:[{id:'obs',target_id:'sky',instrument_ids:['receiver'],duration_s:12},
      {id:'again',target_id:'sky',instrument_ids:['receiver'],duration_s:6}],
    constraints:[{name:'prior',kind:'hard',expression:{kind:'formula',source:'start >= 0'}}]}};
  const items={model:{name:'model',type:'ExperimentIntent',scenario:{scenario:'spacecraft',time_quantum_s:1,
    config:{sources:[{source_id:'qso',frame:'ICRF',ra_rad:1,dec_rad:0,mode:'point',provenance:{synthetic:true}}]}}}};
  return {world,items};
}

test('world source coordinates resolve by binding, preserve the original and never overwrite a signed catalogue', async ()=>{
  const { directionChange, sourceDirections }=await import('../../../src/app/web/src/world/catalogue/sky.ts');
  const {world,items}=skyFixture();
  const next=directionChange(world,items,'sky',180,-30);
  const position=sourceDirections(world,next.models).get('sky');
  assert.equal(position.ra,180);
  assert.ok(Math.abs(position.dec+30)<1e-10);
  assert.equal(items.model.scenario.config.sources[0].ra_rad,1);
  assert.throws(()=>directionChange(world,items,'sky',360,0));
  assert.throws(()=>directionChange(world,{},'sky',22,4));
  Object.assign(items.model.scenario.config.sources[0].provenance,{science_catalogue:{}});
  assert.throws(()=>directionChange(world,items,'sky',12,12));
});

test('generated rows respect wrapped RA, seeded equal area, collision-free bindings and the model clock', async ()=>{
  const { generateSources, sourceDirections }=await import('../../../src/app/web/src/world/catalogue/sky.ts');
  const {world,items}=skyFixture();
  const spec={seed:0,count:2000,distribution:'solid' as const,prefix:'qso',raLow:350,raHigh:10,decLow:0,decHigh:90};
  const change=generateSources(world,items,'sky',spec);
  const directions=[...sourceDirections(change.world,change.models).values()].slice(1);
  assert.equal(directions.length,2000);
  assert.ok(directions.every(d=>(d.ra<10 || d.ra>=350) && d.dec>=0 && d.dec<=90));
  assert.ok(Math.abs(directions.reduce((sum,d)=>sum+Math.sin(d.dec*Math.PI/180),0)/directions.length-.5)<.03);
  assert.deepEqual(change,generateSources(world,items,'sky',spec));
  const other=generateSources(world,items,'sky',{...spec,distribution:'coordinates',count:3,exposure:2});
  assert.equal(other.world.data.observations.length,5);
  assert.notDeepEqual(other.models.model.scenario.config.sources[1].dec_rad,change.models.model.scenario.config.sources[1].dec_rad);
  assert.equal(items.model.scenario.config.sources.length,1);
  assert.equal(world.data.components.length,1);
  assert.throws(()=>generateSources(world,items,'sky',{...spec,count:1,exposure:1.5}));
  assert.throws(()=>generateSources(other.world,other.models,'sky',{...spec,count:1}));
});

test('source conditions bind every matching request, retarget with the observation and preserve independent rules',async()=>{
  const {syncSourceRules,addSourceRule,removeSourceRule}=await import('../../../src/app/web/src/world/goals.ts');
  const {world}=skyFixture();
  const first=addSourceRule(world,'sky','constraints',{name:'visible',kind:'hard',expression:{kind:'formula',source:'start >= 1'}});
  const second=addSourceRule(first,'sky','state_conditions',{name:'reserve',component_id:'dish',phase:'abort',
    state_source:'soap_ephemeris',expression:{kind:'threshold',field:'anti_sun_margin_deg',operator:'<',value:1,unit:'deg'}});
  assert.deepEqual(second.data.constraints[1].expression.goal_ids,['obs','again']);
  assert.deepEqual(second.data.state_conditions[0].goal_ids,['obs','again']);
  assert.deepEqual(second.data.observations[0].predicates.env,['visible']);
  assert.throws(()=>addSourceRule(world,'sky','constraints',{name:'prior',kind:'hard',expression:{kind:'formula',source:'start >= 1'}}));
  second.data.observations[0].target_id='other';
  const synced=syncSourceRules(second);
  assert.deepEqual(synced.data.constraints[1].expression.goal_ids,['again']);
  assert.deepEqual(synced.data.state_conditions[0].goal_ids,['again']);
  assert.ok(!synced.data.observations[0].predicates?.env?.length);
  assert.equal(synced.data.observations[1].predicates.env[0],'visible');
  const removed=removeSourceRule(synced,'visible');
  assert.deepEqual(removed.data.constraints,world.data.constraints);
  assert.ok(!removed.data.observations[1].predicates?.env?.length);
  assert.ok(!world.data.state_conditions);
});

test('source precedence keeps a single selected pair and never adds formula goal_ids',async()=>{
  const {addSourceRule}=await import('../../../src/app/web/src/world/goals.ts');
  const {world}=skyFixture();
  const expression={kind:'precedence',before:'obs',after:'again',min_gap_s:5};
  const timed=addSourceRule(world,'sky','constraints',{name:'order',kind:'hard',expression});
  assert.deepEqual(timed.data.constraints[1].expression,expression);
  assert.throws(()=>addSourceRule(world,'sky','constraints',{name:'invalid',kind:'hard',expression:{...expression,before:'again'}}));
});

test('one source curve follows its observations and can be reopened without replacing other preferences',async()=>{
  const {curveSource,readCurve,saveCurve}=await import('../../../src/app/web/src/world/catalogue/curve.ts');
  const {world}=skyFixture();
  const knots=[[0,.25],[40,1],[100,.5]];
  const draft=saveCurve(world,'sky',knots);
  const reopened=JSON.parse(JSON.stringify(draft));
  assert.deepEqual(readCurve(reopened,'sky')?.points,knots);
  assert.equal(readCurve(reopened,'unrelated'),undefined);
  assert.deepEqual(draft.data.constraints[1].expression.goal_ids,['obs','again']);
  const edited=saveCurve(reopened,'sky',[[1,.3],[90,.7]]);
  assert.equal(edited.data.constraints.length,2);
  assert.equal(edited.data.constraints[1].name,draft.data.constraints[1].name);
  assert.deepEqual(edited.data.constraints[0],world.data.constraints[0]);
  assert.deepEqual(readCurve(reopened,'sky')?.points,knots);
  assert.equal(edited.data.constraints[1].expression.source,curveSource([[1,.3],[90,.7]]));
  edited.data.constraints[1].expression.source='1 / (1 + start)';
  assert.equal(readCurve(edited,'sky'),undefined);
  for(const invalid of [[[0,.5]],[[0,0],[4,1]],[[2,.1],[2,1]],[[4,1],[3,.1]],[[0,1],[101,.5]],[[0,1],[5,NaN]],[[0,1.01],[1,.2]]])
    assert.throws(()=>saveCurve(world,'sky',invalid));
});
