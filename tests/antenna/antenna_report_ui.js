/* A25: read-only download, explicit MC/recovery/data selection, no computation. */
'use strict';
const G=imports.gi.GLib,B=imports.byteArray;
const source=B.toString(G.file_get_contents('src/mission_planner/ui/app.js')[1]);new Function(source);
function check(value,message){if(!value)throw new Error(message);}
const elements={},node=(tag,text)=>({tag,text,value:'',children:[],listeners:{},append(...items){this.children.push(...items);},replaceChildren(){this.children=[];},addEventListener(event,fn){this.listeners[event]=fn;}});
const element=id=>elements[id]||=node('div');
const state={project:{items:{
  mc:{name:'mc saved',type:'EnsembleResult',schedule_hash:'same',summary:{estimator:'stratified_monte_carlo'}},
  recovery:{name:'events',type:'EnsembleResult',schedule_hash:'same',summary:{schema:'antenna-recovery-1.0'}},
  foreign:{name:'foreign',type:'EnsembleResult',schedule_hash:'different',summary:{estimator:'stratified_monte_carlo'}},
  data:{name:'data',type:'SyntheticDataset',schedule_hash:'same'},
  run:{name:'run-1',type:'RunManifest',provenance:{evaluation_measurements:{role:'evaluation-measurements'}}}
}}};
// GJS does not provide DOM URLSearchParams; this double only encodes transport values.
class Parameters{constructor(){this.values=[];}set(k,v){this.values.push([k,v]);}toString(){return this.values.map(([k,v])=>encodeURIComponent(k)+'='+encodeURIComponent(v)).join('&');}}
const section=source.slice(source.indexOf('function renderAntennaReport('),source.indexOf('function renderScience('));
const render=new Function('$','state','node','projectURL','URLSearchParams',section+';return renderAntennaReport;')(element,state,node,p=>'/api/projects/test'+p,Parameters);
render({type:'PlanEvaluation',name:'result with space',schedule:{checked_hash:'same',scenario:{scenario:'antennaarray'}}});
const panel=element('antenna-report-export');check(!panel.hidden,'Report available for antenna evaluation');
const [mcLabel,recoveryLabel,dataLabel,runLabel,link]=panel.children;
check(mcLabel.children[0].children.length===2,'Only matching MC result is offered');
check(recoveryLabel.children[0].children[1].text==='events','Recovery separate from MC');
check(dataLabel.children[0].children[1].text==='data','Dataset reference selectable');
mcLabel.children[0].value='mc saved';mcLabel.children[0].listeners.change();
check(link.href==='/api/projects/test/objects/result%20with%20space/tasks/antenna_report?ensemble_name=mc%20saved','Encoded read-only export URL');
check(link.download==='antenna-report.json','JSON download');
check(runLabel.children[0].children[1].text==='run-1','Measured run offered');
runLabel.children[0].value='run-1';runLabel.children[0].listeners.change();
check(link.href.endsWith('&run_name=run-1'),'Explicit measurement source in download');
render({type:'PlanEvaluation',schedule:{scenario:{scenario:'spacecraft'}}});check(panel.hidden,'No antenna report for spacecraft');
render({type:'ScienceEvaluation'});check(panel.hidden,'Complete evaluation required');
print('Antenna report GUI: PASS (scope, same-plan sources, explicit choice, encoded download)');
