import test from 'node:test';
import assert from 'node:assert/strict';
import {actionTitles,activityStyle,calendarLanes,dragInterval} from '../../../src/app/web/src/calendar/calendar-lanes.ts';

test('moving an action preserves its key and distinguishes simultaneous manoeuvres',()=>{
  const activities=[{actor:'КА',mode:'slew',role:'drive',basis:'plan'}];
  const actions=['slew-to-point-1','slew-to-point-2'].map((id,i)=>({id,start_s:i*5,duration_s:2,activities}));
  const titles=actionTitles(actions,{'slew-to-point-1':{start_s:5,duration_s:2}});
  assert.deepEqual(titles,[
    {id:'slew-to-point-1',title:'5 с, Поворот'},
    {id:'slew-to-point-2',title:'5 с, Поворот (2)'},
  ]);
  assert.deepEqual(['hold','track','slew','scan_motion','stop','dump'].map(mode=>activityStyle(mode).short),
    ['Удерж.','Вед.','Пов.','Скан.','Гаш.','Разгр.']);
  const member={id:'slot-1:second',block_id:'slot-1',kind:'science_scan',start_s:85,duration_s:20};
  assert.equal(actionTitles([member],{})[0].title,'85 с, действие блока');
  const point={id:'point-2',kind:'point',start_s:48,duration_s:4,activities:[
    {actor:'spacecraft',role:'spacecraft',mode:'hold',basis:'plan'},
    {actor:'radiometer',role:'instrument',mode:'reference',basis:'plan'},
  ]};
  assert.equal(actionTitles([point],{})[0].title,'48 с, Опорная экспозиция (OFF)');
  assert.equal(activityStyle('Ведение_'+ 'a'.repeat(64)).short,'Ведение');
});

test('an adjacent service and scan share a lane; an overlapping edit gets its own lane',()=>{
  const actions=[{id:'service',resources:['spacecraft'],start_s:20,duration_s:2},
    {id:'scan',resources:['spacecraft','antenna'],start_s:22,duration_s:10}];
  const base=calendarLanes(actions,{},false);
  assert.deepEqual(base.rows,['spacecraft','antenna']);
  assert.equal(base.assigned.get('spacecraft')?.get('scan'),0);
  const edit=calendarLanes(actions,{scan:{start_s:21,duration_s:10}},true);
  assert.deepEqual(edit.rows,['Обзор','spacecraft','spacecraft','antenna']);
  assert.equal(edit.assigned.get('spacecraft')?.get('scan'),2);
  assert.equal(edit.assigned.get('antenna')?.get('scan'),3);
});

test('declared antenna motion and two overlapping transmissions keep selectable rows in any input order',()=>{
  const intervals = [
    {id:'follow',mode:'mount_track',start_s:8,duration_s:9},
    {id:'a',mode:'transmit',start_s:8,duration_s:4},
    {id:'b',mode:'transmit',start_s:9,duration_s:5},
    {id:'c',mode:'transmit',start_s:12,duration_s:3},
  ].map(slot=>({...slot,resources:['tx']}));
  for(const slots of [intervals,intervals.toReversed()]){
    const {assigned,motionRows,contactLabels}=calendarLanes(slots,{},false);
    const rows=assigned.get('tx')!;
    assert.deepEqual(['a','b','c','follow'].map(k=>rows.get(k)),[0,1,0,2]);
    assert.deepEqual([...motionRows],[2]);
    assert.deepEqual([...contactLabels],[[0,'Передача (TX)'],[1,'Передача (TX)']]);
  }
});

test('concurrent transmitter contacts and drive intervals have stable, separately selectable lanes',()=>{
  const slot=(id:string,start_s:number,duration_s:number,motion=false)=>({id,resources:['radio'],start_s,duration_s,motion});
  const slots=[slot('tx-2',20,2),slot('track-1',2,5,true),slot('tx-1',5,2),slot('track-2',17,5,true),slot('acquire',0,2,true)];
  const lanes=calendarLanes(slots,{},false);
  const y=lanes.assigned.get('radio')!;
  assert.deepEqual(lanes.rows,['radio','radio']);
  assert.deepEqual([...lanes.motionRows],[1]);
  for(const id of ['tx-1','tx-2']) assert.equal(y.get(id),0);
  for(const id of ['acquire','track-1','track-2']) assert.equal(y.get(id),1);
  const adjacent=calendarLanes([slot('track',0,5,true),slot('tx',5,2)],{},false);
  assert.deepEqual(adjacent.rows,['radio']);
  assert.equal(adjacent.motionRows.size,0);
});

test('hiding a drive keeps both transmissions, the receiver and the other drive selectable',()=>{
  const slots=[
    {id:'tx:contact',resources:['a'],mode:'transmit'},
    {id:'rx:contact',resources:['ground'],mode:'receive'},
    {id:'drive:contact',resources:['a'],mode:'mount_track',motion:true},
    {id:'tx:other',resources:['b'],mode:'transmit'},
    {id:'drive:other',resources:['b'],mode:'mount_track'},
  ].map(item=>({...item,start_s:10,duration_s:8}));
  const body={id:'keep',resources:['body'],role:'spacecraft',mode:'hold',start_s:10,duration_s:8};
  assert.equal(calendarLanes([body],{},false,new Set(),{body:'КА-1'}).choices[0].title,'Ориентация, КА-1');
  const labels={a:'Антенна',b:'Антенна',ground:'Станция'};
  const hidden=new Set(['drive:a']);
  const filtered=calendarLanes(slots,{},false,hidden,labels);
  assert.equal(filtered.assigned.get('a')?.has('drive:contact'),false);
  assert.deepEqual(filtered.rows,['a','ground','b','b']);
  assert.equal(filtered.assigned.get('a')?.get('tx:contact'),0);
  assert.equal(filtered.contactLabels.get(0),'Передача (TX)');
  assert.equal(filtered.assigned.get('ground')?.get('rx:contact'),1);
  assert.equal(filtered.assigned.get('b')?.get('drive:other'),3);
  assert.deepEqual([...filtered.motionRows],[3]);
  assert.deepEqual(filtered.choices.filter(x=>x.title.startsWith('Привод')).map(x=>x.title),
    ['Привод, Антенна','Привод, Антенна (2)']);
  const afterMove=calendarLanes(slots.toReversed(),{'tx:contact':{start_s:20,duration_s:8}},true,hidden,labels);
  assert.deepEqual(afterMove.choices,filtered.choices);
  assert.equal(afterMove.assigned.get('a')?.has('drive:contact'),false);
  assert.deepEqual(calendarLanes([slots[2]],{},false,hidden,labels).rows,[]);
  const allHidden=calendarLanes(slots,{},false,new Set(filtered.choices.map(x=>x.id)),labels);
  assert.deepEqual(allHidden.rows,[]);
  assert.deepEqual(allHidden.choices,filtered.choices);
  assert.equal(calendarLanes(slots,{},false).assigned.get('a')?.get('drive:contact'),1);
});

test('drag snaps the start to the L2 grid and keeps the optimized exposure unless resized',()=>{
  const slot={start_s:60,duration_s:25.123};
  assert.deepEqual(dragInterval(slot,64.12,89.243,5),{start_s:65,duration_s:25.123});
  assert.deepEqual(dragInterval(slot,60,88.8,5),{start_s:60,duration_s:30});
  assert.deepEqual(dragInterval(slot,60,60.1,5),{start_s:60,duration_s:5});
});
