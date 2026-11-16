/* Сохранённые JSON-ответы, без браузера, сети или вычислений. */
'use strict';
const G=imports.gi.GLib,B=imports.byteArray;
const read=p=>B.toString(G.file_get_contents(p)[1]);
const install=new Function(read(ARGV[0]||'src/mission_planner/plugins/twin/ui/failure-comparison.js').replace('export function install','function install')+';return install;')();
function check(value,message){if(!value)throw new Error(message);}
function node(tag,text){return {tag,text,children:[],handlers:{},value:'',hidden:false,disabled:false,
 append(...items){this.children.push(...items);},replaceChildren(...items){this.children=[...items];}};}
const nodes={},$=id=>nodes[id]??=node('div');
const state={selected:null,projectId:'one',project:{items:{}}};
let reply,requested;
const extension=install({$,state,node,bind:(id,fn,event='click')=>$(id).handlers[event]=fn,
 api:async url=>{requested=url;return await reply();},projectURL:x=>'/project'+x,formatMetric:String});
const click=id=>$(id).handlers.click();
function result(){return {status:'recorded',method:'stratified_monte_carlo',offset:0,limit:20,total:21,
 metrics:[{name:'metric & one',metric:'duration',direction:'min',unit:'s'}],selected_metric:{name:'metric & one',unit:'s'},
 rows:[{name:'<fault>',probability:0,samples:2,conditional_success_interval:[0,1],
 status_counts:{success:{known:2,successes:0},execution_success:{known:2,successes:2},observation_success:{known:0,successes:0}},
 failure_counts:{LOST:1},science:{reference_mean:0,realized_mean:null,signed_loss_mean:null,paired_samples:1,samples:2}}]};}
async function run(){
 state.selected={type:'EnsembleResult',name:'mc & one'};extension.renderScience(state.selected);
 check(!$('failure-comparison').hidden,'Ensemble exposes comparison');
 reply=async()=>result();await click('failure-comparison-load');
 check(requested.includes('/objects/mc%20%26%20one/tasks/failure_comparison?offset=0&limit=20'),'Generic read-only route and encoded ID');
 const cells=$('failure-comparison-rows').children[0].children;
 check(cells[0].text==='<fault>','Names inserted as text');
 check(cells[1].text==='0'&&cells[6].text==='0','Recorded zero preserved');
 check(cells[7].text==='—'&&cells[8].text==='—'&&cells[5].text==='—','Unknown values never become zero');
 check(!$('failure-comparison-next').disabled,'Page navigation enabled');
 await click('failure-comparison-next');check(requested.includes('offset=20')&&requested.endsWith('metric=metric%20%26%20one'),'Paging retains escaped selected metric');
 state.selected={type:'PlanEvaluation',name:'eval',schedule:{checked_hash:'same',scenario:{scenario:'new_instrument'}}};
 state.project.items={right:{type:'EnsembleResult',name:'right & one',schedule_hash:'same'},wrong:{type:'EnsembleResult',name:'wrong',schedule_hash:'other'}};
 extension.renderScience(state.selected);
 check($('failure-comparison-source').children.length===2,'Only same-version ensemble offered');
 $('failure-comparison-source').value='right & one';await click('failure-comparison-load');
 check(requested.includes('ensemble_name=right%20%26%20one'),'Selected compatible ensemble sent');
 reply=async()=>({...result(),method:'finite_weighted_event_scenarios',total:1,rows:[{...result().rows[0],conditional_success_interval:null,
 status_counts:{repair_success:{successes:0,known:1},execution_success:{successes:0,known:0},observation_success:{successes:0,known:0}}}]});
 await click('failure-comparison-load');check($('failure-comparison-message').textContent.includes('восстановление'),'Finite recovery not mislabeled Monte Carlo');
 check($('failure-comparison-rows').children[0].children[3].text==='—','No fabricated MC interval for finite case');
 reply=async()=>{throw new Error('SOURCE_MISMATCH');};await click('failure-comparison-load');
 check($('failure-comparison-message').textContent==='SOURCE_MISMATCH'&&!$('failure-comparison-rows').children.length,'Error clears old results');
 reply=async()=>({status:'not_recorded',reason:'Нет сохранённой сводки',offset:0});await click('failure-comparison-load');
 check(!$('failure-comparison-load').disabled&&$('failure-comparison-metric').disabled,'Missing old data remains explicit and reloadable');
 let release;reply=()=>new Promise(resolve=>release=resolve);const pending=click('failure-comparison-load');
 state.selected={type:'DataProduct'};extension.renderSelection(state.selected);release(result());await pending;
 check($('failure-comparison').hidden&&!$('failure-comparison-rows').children.length,'Late response after selection change discarded');
 state.selected={type:'EnsembleResult',name:'other'};extension.renderScience(state.selected);
 const second=click('failure-comparison-load');state.projectId='two';release(result());await second;
 check(!$('failure-comparison-rows').children.length,'Late response after project change discarded');
 print('Failure comparison UI: passed');
}
const loop=G.MainLoop.new(null,false);let failure=null;
run().catch(error=>{failure=error;}).finally(()=>loop.quit());loop.run();if(failure)throw failure;
