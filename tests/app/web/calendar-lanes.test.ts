import test from 'node:test';
import assert from 'node:assert/strict';
import {calendarLanes} from '../../../src/app/web/src/calendar-lanes.ts';

test('an adjacent service and scan share a lane; an overlapping edit gets its own lane',()=>{
  const actions=[{id:'service',resources:['spacecraft'],start_s:20,duration_s:2},
    {id:'scan',resources:['spacecraft','antenna'],start_s:22,duration_s:10}];
  const base=calendarLanes(actions,[],{},false);
  assert.deepEqual(base.rows,['spacecraft','antenna']);
  assert.equal(base.assigned.get('spacecraft')?.get('scan'),0);
  const edit=calendarLanes(actions,[{resources:['antenna']}],{scan:{start_s:21,duration_s:10}},true);
  assert.deepEqual(edit.rows,['Обзор','spacecraft','spacecraft','antenna']);
  assert.equal(edit.assigned.get('spacecraft')?.get('scan'),2);
  assert.equal(edit.assigned.get('antenna')?.get('scan'),3);
});
