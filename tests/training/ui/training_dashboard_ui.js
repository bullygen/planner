/* Training §46: готовые результаты, настоящие функции клиента, без вычислений. */
'use strict';
const G=imports.gi.GLib,B=imports.byteArray;
const read=path=>B.toString(G.file_get_contents(path)[1]);
function check(value,message){if(!value)throw new Error(message);}
function node(tag,text){return {tag,textContent:text??'',children:[],handlers:{},disabled:false,
 append(...children){this.children.push(...children);},replaceChildren(...children){this.children=[...children];},
 addEventListener(event,handler){this.handlers[event]=handler;}};}
const elements={},$=id=>elements[id]??=node('div');
const flatten=element=>[element.textContent,...element.children.flatMap(flatten)];
const section=title=>$('training-summary').children.find(item=>item.children[0]?.textContent===title);
const rows=title=>section(title).children[1].children[0].children.slice(1).map(row=>row.children.map(cell=>cell.textContent));
const state={projectId:'fixture',project:{items:{}},selected:null,user:{role:'viewer'},jobs:[],resources:{training_operations:['train','dataset','simulate_training']}};
let selected=null;
const host={$,state,node,button:(text,handler)=>Object.assign(node('button',text),{click:handler}),
 items:()=>Object.values(state.project.items),selectObject:name=>{selected=name;},projectURL:path=>'/api/projects/fixture'+path,
 formatMetric:value=>value,statuses:{RUNNING:'Выполняется',QUEUED:'В очереди',COMPLETE:'Завершён'}};
const source=read('src/mission_planner/plugins/training/core/ui/training.js');
const install=new Function(source.replace('export function install','function install')+';return install;')();
const extension=install(host);
const model={type:'ModelRegistryEntry',name:'model <img onerror=fail()>',state:'EXPERIMENTAL',contract:{weights_sha256:'a'.repeat(64),training_dataset_id:'dataset'}};
const dataset={type:'DatasetManifest',name:'data',manifest:{dataset_id:'dataset',instance_count:3,episode_count:8,expensive_rollout_count:2,
 prefix_count:21,ranking_pair_count:4,sources:{REFERENCE_SOLVER:5,NEURAL_POLICY:3},
 splits:{train:4,validation:2,test:1,ood_test:1},measured_by_split:{train:1,test:1},statistics:{full_native_calls:3}}};
state.project.items={model,data:dataset};state.selected=dataset;
const unchanged=JSON.stringify(state.project);extension.renderTraining();
check(rows('Источники планов')[0].join(',')==='REFERENCE_SOLVER,5','Exact generator counts');
check(rows('Разделение датасета')[0].join(',')==='Train,4,1','Separate episode and L3 counts');
check(rows('Разделение датасета')[1][2]==='Нет данных','Missing counter is not zero');
check(rows('Состав датасета')[2][1]==='2','L3 count not relabelled as SOAP');
check(flatten($('training-summary')).includes('Количество результатов L3 включает выбранные цифровые двойники. Оно не означает число SOAP-labelled примеров.'),'Fidelity explanation');
const modelButton=section('Реестр моделей').children[1].children[0].children[1].children[0].children[0];
check(modelButton.textContent===model.name,'Untrusted model name is plain text');modelButton.click();check(selected===model.name,'Model opens exact saved object');
check(rows('Реестр моделей')[0][1]==='Экспериментальная','No implicit promotion');
check(JSON.stringify(state.project)===unchanged,'Render does not mutate source');

state.selected=model;extension.renderSelection();check(rows('Источники планов').length===2,'Model uses matching dataset hash');
state.selected={...model,contract:{training_dataset_id:'different'}};extension.renderSelection();check(!section('Состав датасета'),'Other dataset is not used as current evidence');
state.selected={type:'TrainingRun',metrics:{history:Array.from({length:101},(_,epoch)=>({stage:'gds_imitation_pretrain',epoch,
 train:{loss:epoch===0?0:2,samples:4},validation:{loss:epoch===0?null:3,samples:2}})),best:{gds_imitation_pretrain:{epoch:17,loss:3}}}};
extension.renderTraining();
check(rows('Ошибки по эпохам').length===100,'History DOM capped at one page');
check(rows('Ошибки по эпохам')[0].slice(2,4).join(',')==='0,Нет данных','Zero and unavailable losses remain distinct');
const controls=section('Ошибки по эпохам').children[2];controls.children[2].click();
check(rows('Ошибки по эпохам').length===1&&rows('Ошибки по эпохам')[0][1]==='100','Last epoch is accessible');
controls.children[1].click();check(rows('Ошибки по эпохам')[0][1]==='0','Previous page works');
check(rows('Выбранные checkpoint')[0][1]==='17','Selected checkpoint does not become last epoch');

state.selected={type:'BenchmarkRun',name:'comparison',artifacts:[{role:'benchmark-results',relative_path:'blobs/report with space.json'}],metrics:{
 passed:true,test_instances:2,ood_instances:1,fallback_count:0,native_calls:{gds:10,learned:13},gates:{physical:true,unavailable:null},
 algorithms:{gds:{instances:2,structural_feasible_fraction:1,physical_success_fraction:1,wall_time_p50_s:4,wall_time_p95_s:5,full_native_calls:6},
 learned:{instances:2,structural_feasible_fraction:1,physical_success_fraction:.5,wall_time_p50_s:3,wall_time_p95_s:6,full_native_calls:9}},
 model_diagnostics:{splits:{test:{counts:{episodes:3,predicted:2,ood_detected:1},ranking_family_mean:{score:{families:2,mean:.75,interval:[.5,1]}},
 calibration:{p_structural_feasible:{episodes:2,brier:.1,bins:[{lower:0,upper:.5,count:0,mean_predicted:null,fraction_positive:null},
 {lower:.5,upper:1,count:2,mean_predicted:.8,fraction_positive:1}]}}},ood_test:{counts:{episodes:1,ood_detected:1},ranking_family_mean:{},calibration:{}}}}}};
extension.renderTraining();
check(rows('Вызовы симулятора и fallback')[0][1]==='-3','Extra native calls are not clipped to savings');
check(rows('Вызовы симулятора и fallback')[3][1]==='0','Measured zero fallback shown');
check(rows('Test: одинаковые исходные задачи')[1][3]==='0.5','Failure fraction remains visible despite passed field');
check(rows('Критерии benchmark')[1][1]==='Нет данных','Unknown gate not false or passed');
check(rows('Test: Spearman по семействам')[0][2]==='0.75','Saved rank correlation');
check(rows('Допустимость L2: калибровка вероятностей')[0].slice(2).join(',')==='0,Нет данных,Нет данных','Empty calibration bin not made into zero prediction');
check(flatten($('training-summary')).includes('Критерии этого benchmark пройдены. Допуск модели проверяется отдельно.'),'Benchmark does not promote model');
const link=$('training-summary').children.find(item=>item.tag==='a');check(link.href.endsWith('/files/blobs/report%20with%20space.json'),'Bounded report link escapes path');
state.selected.metrics.role='l1';state.selected.artifacts[0].role='outer-benchmark-results';extension.renderTraining();
check(rows('Test: одинаковые исходные задачи')[0][0]==='Классический поиск L1','Outer baseline is not a single GDS schedule');
check(flatten(section('Test: одинаковые исходные задачи')).includes('Физически допустимый фронт, доля'),'L1 outcome describes a front, not an individual L3 plan');
check($('training-summary').children.some(item=>item.tag==='a'),'Outer report keeps explicit download');
state.selected.metrics.native_calls.learned=null;state.selected.metrics.model_diagnostics=undefined;extension.renderTraining();
check(rows('Вызовы симулятора и fallback')[0][1]==='Нет данных','Missing native measurement is not zero');
check(!section('Test: Spearman по семействам'),'Old diagnostics cleared on next object');

// Ядро вызывает объявленные расширения при выборе и обновлении очереди.
const app=read('src/mission_planner/ui/app.js');new Function(app);
const extensions={emit:(hook,...args)=>extension[hook]?.(...args)};
const renderSource=app.slice(app.indexOf('function renderTraining('),app.indexOf('async function refreshUsers('));
const render=new Function('$','state','refreshConfigurationHelp','items','trainingTypes','button','labels','selectObject','json','operations','operationInputAllowed','canWrite','extensions',
 renderSource+';return renderTraining;')($,state,()=>{},host.items,['TrainingRun','DatasetManifest','ModelRegistryEntry','BenchmarkRun'],host.button,{},host.selectObject,JSON.stringify,{},()=>false,()=>false,extensions);
state.selected=dataset;render();check(rows('Состав датасета')[0][1]==='3','Core training render invokes installed extension');
state.selected=null;render();check(!section('Состав датасета')&&!section('Вызовы симулятора и fallback'),'Selection reset clears previous dataset/benchmark');

async function run() {
 const jobs=[
  {id:'one',project_id:'fixture',operation:'simulate_training',status:'RUNNING',progress:{stage:'simulate_training',completed:0,total:3}},
  {id:'two',project_id:'fixture',operation:'train',status:'QUEUED',progress:{}},
  {id:'foreign',project_id:'another',operation:'train',status:'RUNNING',progress:{completed:999}},
  {id:'other',project_id:'fixture',operation:'schedule',status:'RUNNING',progress:{completed:888}}];
 const code=app.slice(app.indexOf('async function refreshJobs('),app.indexOf('async function refreshFiles('));
 const refresh=new Function('$','state','api','node','button','operations','statuses','resourceSummary','json','canWrite','renderOverview','extensions',code+';return refreshJobs;')(
  $,state,async()=>jobs,node,host.button,{},host.statuses,()=>'',JSON.stringify,()=>false,()=>{},extensions);
 await refresh();
 const report=$('training-jobs-summary').children[0].children[1].children[0].children;
 check(report.length===3,'Only two training jobs of this project');
 check(report[1].children[3].textContent==='0'&&report[2].children[3].textContent==='Нет данных','Progress absent versus zero');
 check(!flatten($('training-jobs-summary')).includes('999'),'Other project progress does not leak');
 state.projectId=null;extension.renderSelection();check(!$('training-jobs-summary').children.length,'Closed project clears queue');
 print('Training dashboard: PASS (saved counters, losses, pagination, benchmark units, calibration, unknowns, registry, project queue, real core hooks)');
}
const loop=new G.MainLoop(null,false);let failure=null;run().catch(error=>{failure=error;}).finally(()=>loop.quit());loop.run();if(failure)throw failure;
