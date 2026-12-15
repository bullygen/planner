import assert from 'node:assert/strict';
import test from 'node:test';
import { changesOf, editsOf, insertions, nextSlotId, repairScopes, selectedAction, slotKey, slotTime } from '../../../src/app/web/src/calendar/calendar-draft.ts';

test('a project block keeps its members and fixed length when moved or reloaded', () => {
  const insert = {block_name:'Сеанс',block_hash:'internal-value'};
  const block = {...insert,kind:'block' as const,duration_s:30,resources:['east'],windows:[[0,200]],
    members:[{kind:'science_scan',start_s:5,duration_s:25,resources:['east'],target_id:'A'}]};
  const changes = [{action_id:'slot-1',insert,patch:{start_s:40,duration_s:30}}];
  assert.equal(slotKey(block),'block:Сеанс');
  assert.notEqual(slotKey(block),slotKey({goal_id:'block:Сеанс'}));
  const edits = editsOf(changes);
  edits['slot-1'].start_s = 90;
  assert.deepEqual(changesOf(edits), [{action_id:'slot-1',insert,patch:{start_s:90,duration_s:30}}]);
  const [action] = insertions(edits, [block]);
  assert.equal(action.kind, 'block');
  assert.equal(action.block_id,'slot-1');
  assert.equal(action.target,'Сеанс');
  assert.equal(action.start_s,90);
  assert.deepEqual(action.members,block.members);
  assert.ok(!JSON.stringify(action).includes(insert.block_hash));
  assert.deepEqual(insertions(edits, [{...block,block_hash:'other'}]), []);
  assert.deepEqual(insertions(edits, [{...block,duration_s:25}]), []);
  delete edits['slot-1'];
  assert.deepEqual(insertions(edits,[block]), []);
});

test('repair scopes follow the selected action and the scheduling capability', () => {
  const hold = {id:'hold',title:'Измерение',locked:true};
  const scan = {id:'scan',title:'Измерение',locked:false};
  assert.equal(selectedAction([hold,scan],''),scan);
  assert.equal(selectedAction([hold,scan],'hold'),hold);
  assert.equal(selectedAction([hold],'another-page'),hold);
  assert.equal(selectedAction([],''),undefined);
  assert.deepEqual(repairScopes({local_window:true}), ['local','window','suffix','global']);
  assert.deepEqual(repairScopes({local_window:true},'slot-1'), ['window','suffix','global']);
  assert.deepEqual(repairScopes({local_window:true,global_repair:false}), ['local','window','suffix']);
  assert.deepEqual(repairScopes({local_window:false,global_repair:false}), []);
  assert.deepEqual(repairScopes({local_window:false}), ['global']);
  assert.deepEqual(repairScopes({local_window:false,program_source:'world'}), []);
});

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

test('auto-open the last completed branch job with an available schedule, including paged variants', async () => {
  const { latestCalendar } = await import('../../../src/app/web/src/calendar/calendar-draft.ts');
  const runs = [
    {id:'busy',status:'RUNNING'}, {id:'bad',status:'FAILED'}, {id:'empty',status:'COMPLETE'},
    {id:'best',status:'COMPLETE'}, {id:'older',status:'COMPLETE'}
  ];
  const calls:string[] = [];
  const found = await latestCalendar(runs, async (id:string,offset:number) => {
    calls.push(id + ':' + offset);
    if (id === 'empty') return {outputs:[],next_offset:null};
    if (!offset) return {outputs:[{available:false}],next_offset:50};
    return {outputs:[{available:true}],next_offset:null};
  });
  assert.equal(found,'best');
  assert.deepEqual(calls,['empty:0','best:0','best:50']);
  assert.equal(await latestCalendar(runs, async () => ({outputs:[],next_offset:null})), null);
});

test('upload removes only JSON whitespace and preserves exact numbers, quoted punctuation and duplicate keys', async () => {
  const { scheduleUpload } = await import('../../../src/app/web/src/calendar/calendar-draft.ts');
  const text = String.raw`{
    "id": 9007199254740993,
    "delta": 1.23000000000000007e-30,
    "title": "Источник:  \" A \\",
    "id": 9007199254740994
  }`;
  assert.equal(await scheduleUpload(new Blob([text])),
    String.raw`{"id":9007199254740993,"delta":1.23000000000000007e-30,"title":"Источник:  \" A \\","id":9007199254740994}`);
  const large = new Blob(['[\n', ' '.repeat(4 * 1024**2), '42\n]']);
  assert.equal(await scheduleUpload(large),'[42]');
  await assert.rejects(scheduleUpload(new Blob(['"','я'.repeat(2 * 1024**2),'"'])),/4 МиБ/);
  await assert.rejects(scheduleUpload(new Blob(['[1 2]'])));
});

test('reopening a calendar follows the newest valid job without overriding a selection or draft', async () => {
  const { latestCalendar, followCalendar } = await import('../../../src/app/web/src/calendar/calendar-draft.ts');
  assert.equal(followCalendar('auto',false),true);
  assert.equal(followCalendar('manual',false),false);
  assert.equal(followCalendar('auto',true),false);
  const runs=[{id:'gone',status:'COMPLETE'},{id:'valid',status:'COMPLETE'}];
  assert.equal(await latestCalendar(runs,async id=>{
    if(id==='gone')throw Object.assign(new Error('gone'),{status:404});
    return {outputs:[{}],next_offset:null};
  }), 'valid');
  await assert.rejects(latestCalendar(runs,async ()=>{throw Object.assign(new Error('forbidden'),{status:403});}),/forbidden/);
});

test('linked start samples share an absolute scale across separated windows including fixed scans',async()=>{
  const {startScale}=await import('../../../src/app/web/src/calendar/calendar-draft.ts');
  const scale=startScale([{start_s:90,points:[{start_s:60},{start_s:120}]},{start_s:300,points:[]}]);
  assert.equal(scale.percent(60),0);
  assert.equal(scale.percent(120),25);
  assert.equal(scale.percent(300),100);
  assert.equal(startScale([{start_s:20,points:[]}]).percent(20),50);
});
