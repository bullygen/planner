/* Сводка и отдельные события: DOM double, без сети и научных вычислений. */
'use strict';
const GLib=imports.gi.GLib, ByteArray=imports.byteArray;
const source=ByteArray.toString(GLib.file_get_contents('src/app/backend/aps_app/ui/app.js')[1]);
new Function(source);
function check(value,message){if(!value)throw new Error(message);}
const node=(tag,text)=>({tag,text,hidden:false,children:[],append(...items){this.children.push(...items);},replaceChildren(){this.children=[];}});
const elements={},element=id=>elements[id]||=(node('div'));
const state={projectId:'first',selected:null};
let resolve;
const api=()=>new Promise(r=>{resolve=r;});
const section=source.slice(source.indexOf('function formatMetric('),source.indexOf('async function refreshJobs('));
const ui=new Function('$','state','node','button','card','api','projectURL','json','updatePlotControls',
  section+'\nreturn {renderScience,renderAntennaRecovery,loadAntennaRecovery};')(
  element,state,node,(text,action)=>Object.assign(node('button',text),{action}),
  (label,value)=>({label,value}),api,path=>path,JSON.stringify,()=>{});
const data={name:'recovery',summary:{schema:'antenna-recovery-1.0',estimator:'finite_weighted_event_scenarios',
  configuration_hash:'private-technical-hash',quality_status:'evaluated',applicability:['Пределы модели'],
  confirmed_repair_probability:0.7,mean_science_retention:null,
  metric_units:{confirmed_repair_probability:'1',mean_science_retention:'1'}},samples:[
    {case:'перерыв',weight:0.7,repair_success:true,science_retention:0.5,quality_pass:true,changed_goal_count:1,time_to_first_science_s:4,replanning_wall_s:0.01},
    {case:'неизвестно',weight:0.3,repair_success:false,science_retention:null,quality_pass:null,error:{message:'Нет допустимого окна'}}]};
state.selected=data;ui.renderScience();
check(element('science-metrics').children.length===2,'Only declared metric cards, no hashes or schema slogans');
check(element('science-metrics').children[0].label.startsWith('Вероятность'),'Russian metric labels');
check(element('applicability').textContent==='Пределы модели','Summary applicability visible');
const rows=element('antenna-recovery').children[1].children[0].children[1].children;
check(rows.length===2 && rows[0].children[6].text===4,'Physical time distinct from wall time');
check(rows[1].children[3].text==='Не определено' && rows[1].children[4].text==='Не определено','Unknown never rendered as zero or failed quality');
check(rows[1].children[8].text==='Нет допустимого окна','Actionable failure displayed');
const loop=new GLib.MainLoop(null,false);
(async()=>{
  state.selected={...data,samples:[],payload_refs:{samples:{path:'artifact'}}};ui.renderScience();
  check(element('antenna-recovery').children[2].tag==='button','Explicit loading for archived cases');
  const loading=ui.loadAntennaRecovery();resolve(data);await loading;
  check(element('antenna-recovery').children[1].tag==='div','Archived cases render table');
  const stale=ui.loadAntennaRecovery();state.selected={name:'different'};ui.renderScience();resolve(data);await stale;
  check(element('antenna-recovery').hidden && !element('antenna-recovery').children.length,'Old request cannot overwrite another result');
  print('Recovery GUI: PASS (metrics, unknown values, physical time, archived cases, stale request)');
})().catch(error=>{printerr(error.stack);imports.system.exit(1);}).finally(()=>loop.quit());
loop.run();
