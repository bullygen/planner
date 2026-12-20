const {test}=require('node:test');
const assert=require('node:assert/strict');
const {acceptedSearch,runSearch}=require('../../../src/app/web/src/forms/population.ts');

const search={variables:{x:'train/configuration/steps'},metrics:{m:'score/metrics/q'},
  generations:2,execution_kind:'trainer',initial:[{x:2},{x:7}],algorithm:'def next_population(rows): return []'};
const graph={type:'PipelineDefinition',name:'g',steps:{
  train:{operation:'train',attributes:{configuration:{steps:3}}},
  score:{operation:'benchmark'}},provenance:{l1_search:search}};
test('a malformed last candidate or a path without a numerical field cannot open an L1 branch',async()=>{
  for(const [x,point,code] of [['train',{x:2},2092],['train/operation',{x:2},2092],
    ['train/unknown',{x:2},2087],['train/configuration',{x:2},2086],
    [search.variables.x,{x:Infinity},2092],[search.variables.x,{other:2},2092],[search.variables.x,{x:2,extra:3},2091]]){
    const l1_search={...search,variables:{x},initial:[{x:1},point]};
    const entity={...graph,provenance:{l1_search}};
    await assert.rejects(runSearch({entity},{signal:new AbortController().signal,request:assert.fail}),
      error=>error.message.startsWith('['+code+']'));
  }
});
test('controller submits before waiting, checks job identity, uses feedback and never mutates source',async()=>{
  let rev=0,waiting=true;
  const requests=[],results=[];
  const request=async(url,body,key)=>{
    requests.push({url,body,key});
    if(url.endsWith('/branches'))return {};
    if(url.endsWith('/configure')){
      assert.equal(body.base_revision,'r'+rev);
      return {revision:'r'+(++rev),status:'accepted'};
    }
    if(url.endsWith('/jobs')){
      assert.equal(body.operation,'run_training_pipeline');
      return {revision:body.revision,job_id:'j'+rev};
    }
    const i=Number(url.match(/jobs\/j(\d+)/)[1]);
    if(url.includes('/value?'))return {job_id:'j'+i,revision:'r'+i,step:'score',path:'/metrics/q',value:100/i};
    const status=i===1 && waiting?'RUNNING':'COMPLETE';
    waiting=false;
    return {id:'j'+i,revision:'r'+i,status};
  };
  await runSearch({entity:graph,bindings:{},revision:'r0'},{
    base:'/api/v1/projects/p',branch:'l1-abc',request,
    advance:async(_,rows)=>[{x:rows[0].values.x+1}],onRow:row=>results.push(row),pause:async()=>{},
    signal:new AbortController().signal,
  });
  assert.deepEqual(results.map(r=>r.job_id),['j2','j1','j3']);
  assert.deepEqual(results.map(r=>r.values.x),[7,2,8]);
  const configured=requests.filter(r=>r.url.endsWith('/configure'));
  assert.deepEqual(configured.map(r=>r.body.entity.steps.train.attributes.configuration.steps),[2,7,8]);
  assert.equal(graph.steps.train.attributes.configuration.steps,3);
  assert.equal(requests.filter(r=>r.url.endsWith('/branches')).length,1);
  assert.ok(requests.filter(r=>r.body).every(r=>r.key));
});

test('L1 runs against the saved variants file, independent of the measurement program',()=>{
  const code='L1_SEARCH = {}\n'+search.algorithm;
  const workflow={entity:graph,revision:'r0',source_text:'def run_experiment(planner, project): pass',
    files:{'variants.py':code}};
  assert.equal(acceptedSearch(workflow,code),search);
  assert.equal(acceptedSearch(workflow,workflow.source_text),undefined);
  assert.equal(acceptedSearch(workflow,code+'# draft'),undefined);
  assert.equal(acceptedSearch({...workflow,files:{}},code),undefined);
});
