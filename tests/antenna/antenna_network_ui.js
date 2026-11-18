/* A31: смысл резерва в фактическом renderer; DOM double, без сети. */
'use strict';
const G=imports.gi.GLib,B=imports.byteArray;
const source=B.toString(G.file_get_contents('src/app/backend/aps_app/ui/app.js')[1]);
const section=source.slice(source.indexOf('function formatMetric('),source.indexOf('async function refreshJobs('));
function check(value,message){if(!value)throw new Error(message);}
const node=(tag,text)=>({tag,text,hidden:false,children:[],append(...items){this.children.push(...items);},replaceChildren(){this.children=[];}});
const elements={},element=id=>elements[id]||=node('div');
const state={selected:null};
const ui=new Function('$','state','node','card','json','updatePlotControls',section+';return {renderScience,renderAntennaNetwork};')(element,state,node,(label,value)=>({label,value}),JSON.stringify,()=>{});
const report={schema:'antenna-network-availability-1.0',minimum_available_stations:3,minimum_stations_per_science_scan:3,structural_redundancy:0,
 intervals:[{start_s:0,end_s:10,n_available:3,structural_redundancy:0}]};
const text=n=>[n.text||'',...n.children.map(text)].join(' ');
state.selected={summary:{network_availability:report,strata:[{name:'отказ',sample_minimum_redundancy_range:[-1,0],unknown_samples:0}]}};
ui.renderScience();
let panel=element('antenna-network');
check(!panel.hidden && text(panel).includes('Резерва нет'),'Zero reserve is explicit');
check(text(panel).includes('Видимость, движение антенн'),'Necessary count condition distinct from physics');
check(text(panel).includes('-1 … 0'),'Actual fault-stratum reserve visible');
state.selected={robustness:{network_availability:{...report,structural_redundancy:-1}}};ui.renderScience();
check(text(panel).includes('недостаточно даже без'),'Negative reserve distinct from zero');
ui.renderAntennaNetwork({summary:{network_availability:{...report,structural_redundancy:1,legacy_two_station_mode:true},schema:'antenna-recovery-1.0'},samples:[{case:'доступно',network_availability:{structural_redundancy:0}},{case:'ошибка'}]});
check(text(panel).includes('двухстанционный режим') && text(panel).includes('Не определено'),'Mode and missing case never invented');
ui.renderAntennaNetwork({summary:{network_availability:{...report,intervals:Array(203).fill(report.intervals[0])}}});
check(text(panel).includes('первые 200'),'Large interval table bounded without dropping saved data');
state.selected={type:'ScienceEvaluation',metrics:{sigma:1}};ui.renderScience();
check(panel.hidden && panel.children.length===0,'No stale network diagnostics on another object');
check(B.toString(G.file_get_contents('src/app/backend/aps_app/ui/index.html')[1]).includes('id="antenna-network"'),'Renderer has actual HTML target');
print('Antenna network GUI: PASS (zero/negative/positive reserve, mode, strata/cases, unknown, bounded table, reset)');
