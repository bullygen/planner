import assert from 'node:assert/strict';
import test from 'node:test';
import { changesOf, editsOf, insertions, nextSlotId, slotTime } from '../../../src/app/web/src/calendar/calendar-draft.ts';

test('added slots keep their template and their own times across edit, export and import', () => {
  const changes = [
    { action_id:'first', patch:{ start_s:10, duration_s:5, locked:true as const } },
    { action_id:'slot-1', insert:{goal_id:'scan'}, patch:{ start_s:35, duration_s:12.5 } },
  ];
  const edits = editsOf(changes);
  assert.deepEqual(changesOf(edits), changes);
  assert.equal(nextSlotId(['slot-3','slot-2','first'], edits), 'slot-4');
  edits['slot-1'] = {...edits['slot-1'], start_s:40};
  assert.deepEqual(changesOf(edits)[1], {...changes[1],patch:{start_s:40,duration_s:12.5}});
  const slots = [{ goal_id:'scan', kind:'science_scan', target_id:'A', duration_s:25, repeat:true,
    resources:['west','east'], windows:[[0,100]] }];
  const [action] = insertions(edits, slots);
  assert.equal(action.id, 'slot-1');
  assert.equal(action.goal, action.id);
  assert.equal(insertions(edits, [{...slots[0],repeat:false}])[0].goal, 'scan');
  assert.deepEqual(action.resources, slots[0].resources);
  assert.equal(action.target, 'A');
  assert.equal(action.start_s, 40);
  assert.equal(action.duration_s, 12.5);
  assert.deepEqual(action.windows, [[0,100]]);
  delete edits['slot-1'];
  assert.deepEqual(insertions(edits, slots), []);
  assert.deepEqual(changesOf(edits), [changes[0]]);
});

test('a free tap uses the current zoom and L2 grid, never another plot or an occupied bar', () => {
  const plot = { xaxis:{_offset:100,_length:500,range:[60,160]}, yaxis:{_offset:40,_length:100,range:[1.5,-.5]} };
  const bars = [{ y:0, start:60, duration:20 }];
  assert.equal(slotTime(plot, 180, 65, 5, bars), null);
  assert.equal(slotTime(plot, 180, 115, 5, bars), 75);
  assert.equal(slotTime(plot, 200, 65, 5, bars), 80);
  assert.equal(slotTime(plot, 185, 175, 5, bars), null);
  assert.equal(slotTime(plot, 80, 65, 5, bars), null);
});
