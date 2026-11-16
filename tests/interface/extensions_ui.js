/* Установленные клиенты и новый лабораторный прибор: без запуска моделей. */
'use strict';
const G=imports.gi.GLib,B=imports.byteArray;
const packageRoot=G.getenv('APS_TEST_PACKAGE_ROOT')||'src/mission_planner';
const read=path=>B.toString(G.file_get_contents(path.replace(/^src\/mission_planner(?=\/)/,packageRoot))[1]);
function check(x,message){if(!x)throw new Error(message);}
for(const name of ['app','extensions','configuration_help','resources'])new Function(read('src/mission_planner/ui/'+name+'.js'));
const create=new Function(read('src/mission_planner/ui/extensions.js')+';return UIExtensions.create;')();
function node(tag,text){return {tag,text,children:[],handlers:{},dataset:{},hidden:false,value:'',append(...items){this.children.push(...items);},replaceChildren(...items){this.children=[...items];},addEventListener(name,fn){this.handlers[name]=fn;},querySelector(){return node('div');},closest(){return node('div');},remove(){this.removed=true;}};}
const nodes={},$=id=>nodes[id]??=node('div'),state={selected:null,project:{items:{}},projectId:'fixture',catalogue:{tasks:{}}};
let apiReply=null;
const host={$,state,node,button:(label,action)=>Object.assign(node('button',label),{click:action}),card:(label,value)=>({label,value}),bind:(id,action)=>$(id).handlers.click=action,
  api:async()=>apiReply?apiReply():({text:async()=>'<p>Прибор</p>'}),projectURL:x=>x,formatMetric:String,canWrite:()=>true,current:()=>state.selected,items:()=>[],runOperation:()=>{},selectObject:()=>{},loadPlot:()=>Promise.resolve(),renderTelemetryField:()=>{},updatePlotControls:()=>{},operationInputAllowed:()=>true,statuses:{},notify:()=>{}};
globalThis.document={createElement:tag=>{const x=node(tag);if(tag==='template')x.content=node('fragment');return x;}};
const modules={};
const moduleFiles={antenna:'experiment/antenna/ui/antenna.js',spacecraft:'experiment/spacecraft/ui/spacecraft.js',
 svlbi:'experiment/ui/svlbi.js',training:'training/core/ui/training.js',
 failure_comparison:'twin/ui/failure-comparison.js',downlink:'experiment/spacecraft/ui/downlink.js'};
for(const [name,path] of Object.entries(moduleFiles)){const code=read('src/mission_planner/plugins/'+path);modules[name]={install:new Function(code.replace('export function install','function install')+';return install;')()};}
async function run(){
 const extensions=create({importModule:async name=>modules[name]});
 await extensions.load(Object.keys(modules).map(name=>({name,module:name,fragments:{}})),host);
 await extensions.load([{name:'antenna',module:'antenna'}],host);
 check(Object.keys(extensions.mapping('plots')).length===15,'All saved physical plot types registered once');
 check(extensions.mapping('operations').training_project==='Сохранить состав учебного проекта','TrainingProject action provided by installed plugin');
 check(extensions.mapping('operations').training_project_files==='Создать файловую структуру проекта','Training file layout action provided by installed plugin');
 state.selected={type:'EnsembleResult',summary:{inference:{error_distributions:{schema:'eop-error-ecdf-1.0',parameters:{},payload_refs:{parameters:{path:'separate'}}}}}};
 check(extensions.value('defaultPlot',state.selected)==='eop_errors','Archived error distributions remain selected without samples');
 state.selected={type:'ScienceEvaluation',inference:{information_accumulation:{curve:[{time_s:0}]}}};
 check(extensions.value('defaultPlot',state.selected)==='eop_information','Absolute precision without thresholds');
 check(!extensions.allow('operationAllowed','import_icrf3',{type:'ExperimentIntent',scenario:{scenario:'laboratory'}}),'Antenna action excluded from other instrument');
 check(extensions.allow('operationAllowed','laboratory_measure',{type:'DataProduct'}),'Unknown task needs no core condition');
 check(extensions.any('operationDisabled','apply_antenna_event',{status:'FEASIBLE',diagnostics:{check_level:'structure'}}),'Structure-only plan cannot trigger dynamic event');
 extensions.emit('renderOperations',{type:'DataProduct',name:'catalogue',format_id:'spacecraft-synthetic-catalogue-1.0'});check(!$('spacecraft-catalogue-export').hidden&&$('spacecraft-catalogue-download').href.endsWith('/tasks/export_science_catalogue'),'Saved catalogue download uses generic task endpoint');
 check(!extensions.allow('operationAllowed','generate_science_catalogue',{type:'ExperimentIntent',scenario:{scenario:'laboratory'}}),'Catalogue generator belongs to spacecraft');
 check(extensions.mapping('operations').create_catalogue_intent==='Создать задачу из каталога','Catalogue input action comes from scenario plugin');
 check(extensions.allow('operationAllowed','create_catalogue_intent',{type:'DataProduct',format_id:'spacecraft-synthetic-catalogue-1.0'}),'Saved Single Dish catalogue can create intent');
 check(!extensions.allow('operationAllowed','create_catalogue_intent',{type:'DataProduct',format_id:'laboratory-data'}),'Unrelated instrument does not receive catalogue action');
 extensions.emit('renderPlan',null,null);extensions.emit('renderScience',{});extensions.emit('renderSelection',null);
 check($('calibration-details').hidden&&$('svlbi-chain-details').hidden&&$('mission-tab').hidden,'Selection reset clears scenario panels');
 state.telemetry={scenario:'laboratory',fields:[]};extensions.emit('telemetryLoaded');check($('spacecraft-resource-cards').hidden,'No spacecraft resource assumptions for unknown instrument');
 // Минимальный запас ищется по всем роторам; кнопка открывает именно опасный ряд.
 for(const scenario of ['spacecraft','svlbi']){
  state.telemetry={scenario,fields:[1,8,12].map(i=>({field:'wheel_'+i+'_margin_nms',label:'Маховик '+i,unit:'Н·м·с',model_status:[],groups:[{minimum:i===12?-1:3,maximum:4}]}))};
  extensions.emit('telemetryLoaded');
  const wheelCard=$('spacecraft-resource-cards').children[1];
  check(!wheelCard.disabled&&wheelCard.children[1].text==='-1'&&wheelCard.children[2].text==='Маховик 12','Extra rotor violation is visible in '+scenario);
  await wheelCard.click();check($('plot-field').value==='wheel_12_margin_nms','Resource card opens the limiting rotor');
 }
 state.telemetry={scenario:'spacecraft',fields:[]};extensions.emit('telemetryLoaded');
 check($('spacecraft-resource-cards').children[1].disabled,'No fabricated wheel margin when telemetry is empty');
 state.telemetry={scenario:'laboratory',fields:[]};extensions.emit('telemetryLoaded');
 check($('spacecraft-resource-cards').hidden&&$('spacecraft-resource-cards').children.length===0,'Other instrument clears spacecraft cards');

 // Сценарная панель статусов: страницы и поздний ответ после смены объекта.
 state.selected={type:'ExperimentIntent',name:'program',scenario:{scenario:'spacecraft',config:{}},goals:{items:{}}};
 extensions.emit('renderSelection',state.selected);
 check(!$('spacecraft-observations-tab').hidden,'Observation view belongs to declared scenario');
 apiReply=async()=>({offset:0,limit:100,total:101,epoch_utc:'2026-01-01T00:00:00Z',observations:[{id:'g0',obs_type:{name:'point',status:'FEASIBLE'},checks:{l2_checked:true,l3_validated:false,stage:'schedule'},interval:{moment_start:0,moment_end:2}}]});
 await $('spacecraft-observations-load').handlers.click();
 check($('spacecraft-observations-rows').children.length===1&&!$('spacecraft-observations-next').disabled&&$('spacecraft-observations-prev').disabled,'Bounded first page and next control');
 check($('spacecraft-observations-rows').children[0].children[3].text.includes('L3 не подтверждён'),'L2 status does not claim L3 validation');
 apiReply=async()=>({offset:100,limit:100,total:101,epoch_utc:'2026-01-01T00:00:00Z',observations:[]});
 await $('spacecraft-observations-next').handlers.click();
 check($('spacecraft-observations-next').disabled&&!$('spacecraft-observations-prev').disabled,'Last page controls');
 let release;apiReply=()=>new Promise(resolve=>{release=resolve;});
 const loading=$('spacecraft-observations-load').handlers.click();
 state.selected={type:'DataProduct',name:'foreign'};extensions.emit('renderSelection',state.selected);
 release({offset:0,limit:100,total:1,observations:[]});await loading;
 check($('spacecraft-observations-tab').hidden&&$('spacecraft-observations-rows').children.length===0,'Late report does not overwrite new selection');
 apiReply=null;

 // Общий рендерер использует те же расширения; JSON неизвестного прибора не получает физические подписи.
 const source=read('src/mission_planner/ui/app.js');
 const choices=source.slice(source.indexOf('function renderPlotChoices('),source.indexOf('async function preparePlot('));
 const renderChoices=new Function('$','node','extensions',choices+';return renderPlotChoices;')($,node,extensions);
 const section=source.slice(source.indexOf('function formatMetric('),source.indexOf('async function refreshJobs('));
 // This test isolates domain plot selectors; the common execution summary has its own tests.
 const renderScience=new Function('$','state','node','card','json','updatePlotControls','extensions','renderPlotChoices','ExecutionSummary',section+';return renderScience;')($,state,node,host.card,JSON.stringify,()=>{},extensions,renderChoices,{render(){},renderConditions(){}});
 state.selected={type:'ScienceEvaluation',fidelity:'laboratory',metrics:{voltage:2},metric_units:{voltage:'V'}};
 renderScience();check($('science-metrics').children[0].label==='voltage, V','Unknown quantity keeps its declared unit');
 check($('plot-kind').children.length===2,'Unknown instrument sees only common plots');
 state.selected={type:'ScienceEvaluation',fidelity:'geometry_only',inference:{uv_lambda:[[1,2]],dirty_beam:[[1]]},metrics:{}};
 renderScience();
 check($('plot-kind').value==='uv','Geometry-only starts with UV coverage');
 check($('plot-kind').children.some(x=>x.value==='beam')&&!$('plot-kind').children.some(x=>x.value==='image'),'Geometry-only offers beam without a fabricated image');
 check(extensions.allow('plotAllowed','image',{fidelity:'visibility_and_image'}),'Visibility reconstruction still offers image');
 state.selected={type:'ScienceEvaluation',fidelity:'proxy',metrics:{completed_priority:1.1},metric_units:{completed_priority:'1'}};renderScience();check($('science-metrics').children[0].label==='Выполненный приоритет, 1','Single Dish component labels belong to the scenario extension');
 state.selected={type:'ScienceEvaluation',metrics:{'completion_by_survey:field-A':.5},metric_units:{'completion_by_survey:field-A':'1'}};
 renderScience();check($('science-metrics').children[0].label.includes('field-A'),'Survey label preserves configured identity');
 check(extensions.value('metricLabel',{},'minimum_wheel_12_margin_nms').includes('12'),'Wheel labels are produced dynamically by scenario');
 state.selected={type:'ScienceEvaluation',inference:{information_accumulation:{curve:[{time_s:0}]}}};
 renderScience();check($('plot-kind').value==='eop_information','Core renderer uses extension default');
 const lab=create({importModule:async()=>({install:()=>({plots:{voltage:'Напряжение'},defaultPlot:o=>o.format_id==='lab'?'voltage':undefined,metricLabel:(o,key)=>key==='voltage'?'Измеренное напряжение':undefined})})});
 await lab.load([{name:'lab',module:'installed/lab.js',fragments:{'science-details':'installed/lab.html'}}],host);
 check(lab.value('defaultPlot',{format_id:'lab'})==='voltage','New instrument loaded via same contract');
 check(lab.value('metricLabel',{},'voltage')==='Измеренное напряжение','Custom metric label needs no core branch');
 check(Object.keys(lab.mapping('plots')).join(',')==='voltage','Custom composition contains no builtin plots');
 let calls=0;const bad=create({importModule:async()=>{calls++;throw new Error('module failed');}});
 let failed=false;try{await bad.load([{name:'bad',module:'bad',fragments:{'science-details':'panel'}}],host);}catch{failed=true;}
 check(failed&&calls===1&&$('extension-science-details').children.at(-1).removed,'Failed extension removes inserted fragment');
 print('UI extensions: PASS (three scenarios, empty selection, new instrument, menu, reset, failed load)');
}
const loop=new G.MainLoop(null,false);let failure=null;run().catch(error=>{failure=error;}).finally(()=>loop.quit());loop.run();if(failure)throw failure;
