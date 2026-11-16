/* Сохранённая геометрия: выбор полей/окон, unknown instrument, сброс панели. */
'use strict';
const G=imports.gi.GLib,B=imports.byteArray;
const code=B.toString(G.file_get_contents(ARGV[0]||'src/mission_planner/plugins/experiment/spacecraft/ui/downlink.js')[1]);
const install=new Function(code.replace('export function install','function install')+';return install;')();
const nodes={};const $=id=>nodes[id]??={hidden:false,value:'',children:[],replaceChildren(...x){this.children=x;},append(...x){this.children.push(...x);}};
const node=(tag,text)=>({tag,text,children:[],append(...x){this.children.push(...x);}});
function check(value,message){if(!value)throw new Error(message);}
const state={selected:null,telemetry:null},loads=[];let selectedFields=[];
let hooks;
const host={$,state,node,formatMetric:String,current:()=>state.selected,button:(label,click)=>({label,click}),
 loadPlot:async(...args)=>loads.push(args),renderTelemetryField:()=>selectedFields.push($('plot-field').value),
 updatePlotControls:()=>hooks.plotControls($('plot-kind').value)};
hooks=install(host);
async function run(){
 for(const scenario of ['spacecraft','svlbi']){
  state.selected={type:'TwinRunResult',name:'saved-'+scenario,schedule:{scenario:{scenario}}};
  state.telemetry={fields:[{field:'virk_ground_elevation_deg'},{field:'virk_minimum_mean_direction_rate_deg_s'}]};
  hooks.telemetryLoaded();
  check(!$('downlink-telemetry').hidden,'Panel shown for saved space result');
  const buttons=$('downlink-telemetry-actions').children;
  check(buttons.length===5&&!buttons[0].disabled&&buttons[1].disabled&&buttons[2].disabled&&!buttons[3].disabled,'Only present fields enabled');
  await buttons[3].click();
  check(selectedFields.at(-1)==='virk_minimum_mean_direction_rate_deg_s'&&loads.at(-1)[1]==='resources','Rate button selects stored field');
  await buttons[4].click();
  check(loads.at(-1)[1]==='downlink_windows'&&loads.at(-1)[2]===state.selected.name,'Windows loads selected stored result');
  check(!$('downlink-window-help').hidden,'Window interpretation remains visible outside telemetry panel');
  hooks.plotControls('resources');check($('downlink-window-help').hidden,'Window-only instruction hidden for scalar field');
 }
 hooks.renderSelection();check($('downlink-telemetry').hidden&&$('downlink-telemetry-actions').children.length===0,'Selection clears stale controls');
 const twin={type:'TwinRunResult',schedule:{scenario:{scenario:'spacecraft'}},
  metrics:{downlink_a_bytes:800,downlink_b_bytes:0,downlinked_bytes:100,downlink_input_bytes:200,downlinked_input_fraction:.5},
  metric_units:{downlink_a_bytes:'bit',downlink_b_bytes:'byte',downlinked_bytes:'byte',downlink_input_bytes:'byte',downlinked_input_fraction:'1'}};
 const values=()=>$('downlink-summary-rows').children.map(row=>row.children[1].text).join(',');
 hooks.renderScience(twin);check(!$('downlink-summary').hidden&&values()==='100,0,100,200,50','Stored bytes and dimensionless fraction are rendered as percentage');
 twin.metrics.downlink_a_bytes=null;delete twin.metric_units.downlinked_bytes;twin.metrics.downlinked_input_fraction=null;
 hooks.renderSelection({type:'PlanEvaluation',schedule:twin.schedule,twin});
 check(values()==='—,0,—,200,—','Null and missing units are not false zeros, embedded L3 works without L4');
 hooks.renderSelection({type:'ScheduleCandidate',scenario:{scenario:'spacecraft'}});
 check($('downlink-summary').hidden&&$('downlink-summary-rows').children.length===0,'Schedule alone has no executed totals');
 state.selected={type:'TwinRunResult',schedule:{scenario:{scenario:'laboratory'}}};
 hooks.renderScience(state.selected);check($('downlink-summary').hidden,'Another instrument gets no BRTK summary');
 hooks.telemetryLoaded();check($('downlink-telemetry').hidden&&!hooks.plotAllowed('downlink_windows',state.selected),'No spacecraft assumptions for another instrument');
 check(hooks.plotAllowed('voltage',state.selected)===undefined,'Other plugin plots not vetoed');
 for(const type of ['ScheduleCandidate','TwinRunResult','PlanEvaluation']){
  const o={type,scenario:{scenario:'svlbi'}};check(hooks.plotAllowed('downlink_windows',o),'Saved input accepted');
 }
 check(!hooks.plotAllowed('downlink_windows',{type:'ExperimentIntent',scenario:{scenario:'spacecraft'}}),'Intent does not claim a saved trace');
 print('Downlink UI: PASS');
}
const loop=new G.MainLoop(null,false);let failure=null;run().catch(e=>failure=e).finally(()=>loop.quit());loop.run();if(failure)throw failure;
