import { test } from 'node:test';
import assert from 'node:assert/strict';
import { compatibleTargets, missingWorldFields, modelFormFor } from '../../../src/app/web/src/world/world-composition.ts';
import type {World} from '../../../src/app/web/src/world/world.ts';

const world = { data: { horizon_s: 500, components: [
  {id:'dish', kind:'antenna', roles:['carrier'], title:'Станция'},
  {id:'feed', kind:'instrument', roles:['instrument'], title:'Радиометр'},
  {id:'send', kind:'transmitter',roles:['transmitter']}, {id:'receive', kind:'receiver',roles:['receiver']}
], mounts:[], connections:[] }} as unknown as World;

test('connections follow component roles and respect an existing mount', () => {
  assert.deepEqual(compatibleTargets(world, 'feed', 'mount').map(c=>c.id), ['dish']);
  assert.deepEqual(compatibleTargets(world, 'send', 'link-out').map(c=>c.id), ['receive']);
  const mounted=structuredClone(world);
  mounted.data.mounts.push({instrument_id:'feed', carrier_id:'dish'});
  assert.equal(compatibleTargets(mounted, 'feed', 'mount').length,0);
  assert.equal(modelFormFor(world.data.components[0]), 'input:antenna_model');
  assert.equal(modelFormFor(world.data.components[1]), undefined);
});
test('all missing physical values identify their editor fields and instrument',()=>{
  const edited=structuredClone(world);
  edited.data.mounts.push({instrument_id:'feed',carrier_id:'dish',position_m:[0,null,0],quaternion_wxyz:[1,0,0,0]});
  const issues=missingWorldFields(edited);
  assert.deepEqual(issues.map(x=>x.field),['input_experiment_system_data_epoch_utc','world_part_mounts_0_position_m_1']);
  assert.match(issues[1].label,/Радиометр.*Y/);
});

test('dropping on a card resolves the matching mount or radio port without guessing',async()=>{
  const {worldWire}=await import('../../../src/app/web/src/world/world-composition.ts');
  assert.equal(worldWire(world,'component:feed','component:dish','mount'),true);
  assert.equal(worldWire(world,'component:feed','component:dish','mount','model'),false);
  assert.equal(worldWire(world,'component:send','component:receive','link-out'),true);
  assert.equal(worldWire(world,'component:receive','component:send','link-out'),false);
  assert.equal(worldWire(world,'component:feed','component:receive','mount'),false);
  assert.equal(worldWire(world,'component:send','component:send','mount'),false);
});

test('mounts cannot close a cycle when two components also act as carriers',()=>{
  const combined=structuredClone(world);
  combined.data.components[0].roles.push('instrument');
  combined.data.components[1].roles.push('carrier');
  combined.data.mounts.push({instrument_id:'feed',carrier_id:'dish'});
  assert.deepEqual(compatibleTargets(combined,'dish','mount'),[]);
});
