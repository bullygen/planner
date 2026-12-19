import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import {gunzipSync} from 'node:zlib';
import * as fields from '../../../src/app/web/src/forms/blocks/fields.ts';
import {worldProjection,type World} from '../../../src/app/web/src/world/world.ts';
import {newPipeline} from '../../../src/app/web/src/workflow/graph.ts';
import {technicalField} from '../../../src/app/web/src/presentation.ts';

function inputs(code:string){
  const path=new URL('../../../tests/app/fixtures/benchmarks/'+code+'.json.gz',import.meta.url);
  return JSON.parse(gunzipSync(readFileSync(path)).toString()).project.items;
}

for(let n=1;n<=9;n++)test('S0'+n+' visible input values and world links',()=>{
  const models=inputs('S0'+n);
  const title=fields.blockTitle;
  const missing=new Set<string>();
  let count=0;
  function scan(item:any){
    if(!item||typeof item!=='object'||item.type==='ArtifactRef')return;
    if(Array.isArray(item)){item.forEach(scan);return;}
    const rows=fields.valueFields(item);
    for(const [key,value] of Object.entries(item)){
      if(technicalField(key)||['provenance','artifacts','schema','parameter_registry_binding'].includes(key))continue;
      assert.ok(rows.some(([name,child])=>name===key&&child===value),key);
      if(/^[A-Za-z][a-z0-9_]*$/.test(key)&&!/[а-яА-Я]/.test(title(key)))missing.add(key);
      count++;
      scan(value);
    }
  }
  for(const entry of Object.values(models) as any[]){
    scan(entry);
    if(entry.format_id!=='experiment-system-1.0')continue;
    const world=entry as World;
    const graph=worldProjection(world,newPipeline('empty'),{world:world.name},{},models);
    const visible=new Set(graph.nodes.map(n=>n.id));
    for(const section of ['components','model_bindings','mounts','connections','observations','transfers','constraints']){
      for(const row of world.data[section]??[]){
        const selected=fields.recordNodes(world,section,row);
        assert.ok(selected.some(id=>visible.has(id)),section+' '+JSON.stringify(row));
        if(section==='mounts')assert.deepEqual(selected.sort(),['component:'+row.carrier_id,'component:'+row.instrument_id].sort());
        if(section==='connections')assert.ok(selected.includes('component:'+row.receiver_id));
        if(section==='model_bindings')assert.ok(selected.includes('model:'+row.input_ref));
      }
    }
  }
  assert.ok(count>30);
  assert.deepEqual([...missing],[]);
});

test('source file names and sizes are visible before applying an individual input',()=>{
  const models=inputs('S06');
  const files=fields.recordFiles(models['earth-rotation-session']);
  assert.ok(files.some(row=>row.key==='ephemeris'&&row.bytes>0));
  assert.equal(files.length,5);
  assert.equal(fields.recordFiles(models['session-families']).length,5);
  assert.equal(JSON.stringify(files).includes('sha256'),false);
});
