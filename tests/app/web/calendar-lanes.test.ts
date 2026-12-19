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

function slot(id:string,kind:string,actor:string,start_s:number,duration_s:number) {
  return {id,kind,goal:id,resources:[actor],start_s,duration_s,start_utc:'',target:null,locked:false};
}

function checkRows({rows,bars}:ReturnType<typeof calendarLanes>,actors:string[],lanes:number[],drives:number[]=[]) {
  assert.deepEqual(rows.map(r=>r.actor),actors);
  assert.deepEqual(bars.map(b=>b.y),lanes);
  assert.deepEqual(rows.flatMap((r,i)=>r.drive?[i]:[]),drives);
}

test('an adjacent service and scan share a lane; an overlapping edit gets its own lane',()=>{
  const actions=[slot('service','service_scan','spacecraft',20,2),
    {...slot('scan','expose','spacecraft',22,10),resources:['spacecraft','antenna']}];
  const base=calendarLanes(actions,{},false);
  checkRows(base,['spacecraft','antenna'],[0,0,1]);
  const edit=calendarLanes(actions,{scan:{start_s:21,duration_s:10}},true);
  checkRows(edit,['Обзор','spacecraft','spacecraft','antenna'],[1,2,3]);
  assert.equal(calendarLanes([{...actions[0],resources:[]}],{},false).rows[0].actor,'Без ресурса');
});

test('declared antenna motion and two overlapping transmissions keep selectable rows in any input order',()=>{
  const intervals = [slot('follow','mount_track','tx',8,9),slot('a','transmit','tx',8,4),
    slot('b','transmit','tx',9,5),slot('c','transmit','tx',12,3)];
  for(const slots of [intervals,intervals.toReversed()]){
    const layout=calendarLanes(slots,{},false);
    const {bars,rows}=layout;
    checkRows(layout,['tx','tx','tx'],slots===intervals?[2,0,1,0]:[0,1,0,2],[2]);
    assert.deepEqual(bars.map(b=>b.activity.parent),slots.map(s=>s.id));
    assert.deepEqual(rows.map(row=>row.bars.map(b=>b.activity.parent)),[['a','c'],['b'],['follow']]);
    assert.deepEqual(rows.map(r=>r.contact),['Передача (TX)','Передача (TX)',undefined]);
  }
});

test('concurrent transmitter contacts and drive intervals have stable, separately selectable lanes',()=>{
  const slots=[slot('tx-2','transmit','radio',20,2),slot('tx-1','transmit','radio',5,2)];
  const drive=(action_id:string,start_s:number,duration_s:number)=>({action_id,start_s,duration_s,actor:'radio',
    mode:'track',basis:'mount_trace',target:'A',scan_start_s:5});
  const traces=[drive('tx-1',2,5),drive('tx-2',17,5),drive('tx-1',0,2)];
  const lanes=calendarLanes(slots,{},false,new Set(),{},traces);
  checkRows(lanes,['radio','radio'],[0,0,1,1,1],[1]);
  const adjacent=calendarLanes(slots,{},false,new Set(),{},[drive('tx-1',0,5)]);
  checkRows(adjacent,['radio'],[0,0,0]);
  const changes={'tx-1':{start_s:6,duration_s:2}};
  const moved=calendarLanes(slots,changes,false,new Set(),{},traces);
  assert.deepEqual(moved.bars.map(b=>[b.activity.parent,b.draft]),[['tx-2',false],['tx-1',true],['tx-2',false]]);
  assert.equal(calendarLanes([],changes,false,new Set(),{},traces).bars.length,1);
});

test('hiding a drive keeps both transmissions, the receiver and the other drive selectable',()=>{
  const slots=[slot('tx:contact','transmit','a',10,8),slot('rx:contact','receive','ground',10,8),
    slot('drive:contact','mount_track','a',10,8),slot('tx:other','transmit','b',10,8),slot('drive:other','mount_track','b',10,8)];
  const body={...slot('keep','hold','body',10,8),activities:[{actor:'body',role:'spacecraft',mode:'hold',basis:'plan'}]};
  assert.equal(calendarLanes([body],{},false,new Set(),{body:'КА-1'}).choices[0].title,'Ориентация, КА-1');
  const labels={a:'Антенна',b:'Антенна',ground:'Станция'};
  const hidden=new Set(['drive:a']);
  const filtered=calendarLanes(slots,{},false,hidden,labels);
  checkRows(filtered,['a','ground','b','b'],[0,1,2,3],[3]);
  assert.deepEqual(filtered.bars.map(b=>b.activity.parent),['tx:contact','rx:contact','tx:other','drive:other']);
  assert.equal(filtered.rows[0].contact,'Передача (TX)');
  assert.deepEqual(filtered.choices.filter(x=>x.title.startsWith('Привод')).map(x=>x.title),
    ['Привод, Антенна','Привод, Антенна (2)']);
  const afterMove=calendarLanes(slots.toReversed(),{'tx:contact':{start_s:20,duration_s:8}},true,hidden,labels);
  assert.deepEqual(afterMove.choices,filtered.choices);
  assert.equal(afterMove.bars.some(b=>b.activity.parent==='drive:contact'),false);
  assert.deepEqual(calendarLanes([slots[2]],{},false,hidden,labels).rows,[]);
  const allHidden=calendarLanes(slots,{},false,new Set(filtered.choices.map(x=>x.id)),labels);
  assert.deepEqual(allHidden.rows,[]);
  assert.deepEqual(allHidden.choices,filtered.choices);
  assert.equal(calendarLanes(slots,{},false).bars[2].y,1);
});

test('drag snaps the start to the L2 grid and keeps the optimized exposure unless resized',()=>{
  const slot={start_s:60,duration_s:25.123};
  assert.deepEqual(dragInterval(slot,64.12,89.243,5),{start_s:65,duration_s:25.123});
  assert.deepEqual(dragInterval(slot,60,88.8,5),{start_s:60,duration_s:30});
  assert.deepEqual(dragInterval(slot,60,60.1,5),{start_s:60,duration_s:5});
});

test('observation tooltip identifies the request, source and position across pages',()=>{
  const scan={...slot('scan','point','rx',20,10),target:'s',target_label:'Vega',goal:'native',request_id:'Q-2',session_number:101};
  const activity=calendarLanes([scan],{},false).bars[0].activity;
  assert.match(activity.target,/Сеанс 101.*Q-2.*Vega/);
  assert.doesNotMatch(calendarLanes([scan],{scan:{start_s:5,duration_s:10}},false).bars[0].activity.target,/Сеанс 101/);
});
