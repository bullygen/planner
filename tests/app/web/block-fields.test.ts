import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import {gunzipSync} from 'node:zlib';
import * as physical from '../../../src/app/web/src/world/world.ts';
import * as graph from '../../../src/app/web/src/workflow/graph.ts';
import {inputContract} from '../../../src/app/web/src/forms/input-contracts.ts';

function snapshot(code:string){
  const items=JSON.parse(gunzipSync(readFileSync(new URL('../../../src/app/backend/projects/scenario_inputs/'+code+'.json.gz',import.meta.url))).toString()).project.items;
  const world=Object.values(items).find((row:any)=>row.format_id==='experiment-system-1.0') as physical.World;
  return {items,world};
}

test('click the connected object to edit all its model sections, including SOAP and the selected station',()=>{
  const focus=(code:string,id:string)=>{
    const {items,world}=snapshot(code);
    const binding=world.data.model_bindings!.find(b=>b.component_id===id)!;
    const model=items[binding.input_ref];
    const sections=physical.modelSections?.(model,binding.object_id) ?? [];
    assert.deepEqual(sections.filter(row=>row.path.length===3&&row.path[1]==='config').map(row=>row.path[2]).sort(),
      Object.keys(model.scenario.config).sort());
    return {selected:sections[0],model};
  };
  const ship=focus('S02','spacecraft');
  assert.equal(ship.selected.title,'Модель SOAP');
  const antenna=focus('S03','KALYAZIN');
  const station=inputContract.read(antenna.model,antenna.selected.path);
  assert.equal(station.station_id,'KALYAZIN');
  const modified=inputContract.replace(antenna.model,[...antenna.selected.path,'max_az_speed_deg_s'],3);
  assert.equal(modified.scenario.config.stations[1].max_az_speed_deg_s,3);
  assert.equal(modified.scenario.config.stations[0].max_az_speed_deg_s,10);
  assert.equal(station.max_az_speed_deg_s,10);
  assert.equal(physical.modelSections?.(antenna.model,'station:missing')[0].path.includes(-1),false);
});

test('each MSB inspector follows the selected input type, retaining explicit arguments and declared defaults',()=>{
  const variant={properties:{configuration:{type:'object'}},required:['configuration']};
  const contract={parameters_schema:{properties:{module:{type:'string'}}},parameter_variants:{DatasetManifest:variant}};
  const step={operation:'train',obj:'@dataset',attributes:{configuration:{max_training_steps:48},extra:12}};
  const visible=graph.stepFields?.(step,contract,['DatasetManifest']) ?? [];
  assert.deepEqual(visible.map(row=>row.key),['configuration','extra']);
  assert.ok(visible[0].required);
  assert.equal(visible[0].title,'Настройки обучения');
  assert.equal(visible[1].value,12);
  const fields=graph.stepFields({operation:'solve_teacher',attributes:{restarts:2}},
    {parameters_schema:{properties:{physical_checks:{type:'boolean'},restarts:{type:'integer'},workers:{type:'integer',default:3}}}},[]);
  assert.equal(fields.find(row=>row.key==='physical_checks')!.fallback,false);
  assert.equal(fields.find(row=>row.key==='workers')!.fallback,3);
  assert.equal(fields.find(row=>row.key==='restarts')!.title,'Число запусков учителя');
  assert.ok(!Object.hasOwn(step.attributes,'module'));
});

test('world actions identify the task in the operation label',()=>{
  const {world,items}=snapshot('S07');
  const pipeline={...graph.newPipeline('training'),steps:{program:{operation:'prepare',obj:'@world'},scratch:{operation:'train',obj:'@program'},comparison:{operation:'run_task',attributes:{task:'compare_decision_policies',scratch:'@scratch'},obj:'@holdouts'}}};
  const view=physical.worldProjection(world,pipeline,{world:world.name,holdouts:'transfer-holdouts'}, {},items);
  const block=view.nodes.find(n=>n.id==='calculation:comparison')!;
  assert.match(String(block.data.label),/Сравнение методов/);
});

test('the world board includes the complete upstream training chain without unrelated control-only branches',()=>{
  const {world,items}=snapshot('S06');
  const pipeline={...graph.newPipeline('training'),steps:{
    program:{operation:'prepare',obj:'@world'},
    instances:{operation:'generate_training_instances',obj:'@families'},
    teacher:{operation:'solve_teacher',obj:'@instances'},
    training:{operation:'train',obj:'@teacher'},
    proposal:{operation:'propose',obj:'@program',attributes:{training_run:'@training'}},
    unrelated:{operation:'inspect',obj:null,after:['proposal']}
  }};
  const view=physical.worldProjection(world,pipeline,{world:world.name,families:'session-families'}, {},items);
  assert.deepEqual(view.nodes.filter(n=>String(n.id).startsWith('calculation:')).map(n=>n.data.ref),
    ['families','program','instances','teacher','training','proposal']);
});

test('all packaged model bindings expose every configuration section in each of the nine scenarios',()=>{
  for(let n=1;n<=9;n++){
    const {items}=snapshot('S0'+n);
    for(const world of Object.values(items) as any[]){
      if(world.format_id!=='experiment-system-1.0')continue;
      for(const binding of world.data.model_bindings){
        const model=items[binding.input_ref];
        const sections=physical.modelSections(model,binding.object_id);
        for(const key of Object.keys(model.scenario.config)){
          assert.ok(sections.some(row=>row.path.length===3&&row.path[1]==='config'&&row.path[2]===key),n+' '+binding.input_ref+' '+key);
        }
        for(const row of sections){
          assert.notEqual(inputContract.read(model,row.path),undefined);
          assert.ok(row.title.trim());
        }
      }
    }
  }
});
