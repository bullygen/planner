/* Общий MSB pipeline: реальные descriptions каталога, без запуска операций. */
'use strict';
const GLib=imports.gi.GLib, ByteArray=imports.byteArray;
const read=path=>ByteArray.toString(GLib.file_get_contents(path)[1]);
function check(value,message){if(!value)throw new Error(message);}
new Function(read('src/app/backend/aps_app/ui/configuration_help.js'))();
const help=ConfigurationHelp, catalogue=JSON.parse(read(ARGV[0]));
const root={type:'PipelineDefinition',name:'research',steps:{
 trainA:{operation:'train',obj:'@dataset',configuration:{batch_size:3,architecture:{hidden_size:128}}},
 trainB:{operation:'train',obj:'@dataset',attributes:{configuration:{optimizer:{name:'sgd'},learning_rate:.01}}},
 compare:{operation:'benchmark',obj:'@trainA',attributes:{dataset:'@dataset',configuration:{role:'L2'}}},
 configure:{operation:'configure',obj:null,attributes:{entity:{type:'ScenarioGeneratorConfig',config:{generation:{families:[{
   parameters:[{target:'options',path:['N'],distribution:'uniform_integer',bounds:[2,3]}]
 }]}}}}},
 typed:{operation:'configure',obj:null,entity:{type:'ExperimentIntent',scenario:{type:'ScenarioSnapshot',scenario:'spacecraft',
   config:{momentum_management:{template:{wheel_residual_limits_nms:[.01,.02]}}}}}},
 unknown:{operation:'not-installed',configuration:{batch_size:3}}
}};
function context(path,owner=null){return help.contextAt(root,path,owner,'',catalogue.fields,catalogue);}
function describe(path,owner=null){return help.describe(catalogue,context(path,owner));}
let path=['steps','trainA','configuration','batch_size'];
check(context(path).owner==='operation:train','flat operation recognized');
check(context(path).base.join('/')==='steps/trainA','flat operation base');
check(describe(path).coverage==='documented'&&describe(path).description.includes('пакет'),'batch has Russian help');
check(describe(['steps','trainA','operation']).description.includes('операции'),'MSB operation control');
check(describe(['steps','trainA','obj']).description.includes('Вход операции'),'MSB input reference');
check(describe(['steps','trainB','attributes']).description.includes('Аргументы операции'),'MSB attributes control');
path=['steps','trainB','attributes','configuration','learning_rate'];
check(context(path).owner==='operation:train'&&context(path).base.join('/')==='steps/trainB/attributes','attributes container');
check(describe(path,'PipelineDefinition').coverage==='documented','explicit editor owner delegates too');
path=['steps','configure','attributes','entity','config','generation','families',0,'parameters',0,'distribution'];
check(context(path).owner==='ScenarioGeneratorConfig','typed parameter takes precedence');
check(describe(path).description.includes('обе границы включены'),'integer distribution meaning');
check(describe([...path.slice(0,-1),'target']).description.includes('до создания'),'factory parameter meaning');
path=['steps','typed','entity','scenario','config','momentum_management','template','wheel_residual_limits_nms',1];
check(context(path).owner==='ScenarioSnapshot'&&context(path).scenario==='spacecraft','nested physics remains scenario-owned');
check(describe(path).unit==='N·m·s','nested units preserved');
check(describe(['steps','unknown','configuration','batch_size']).coverage!=='documented','unknown operation does not claim valid fields');
const all=help.searchable(catalogue,root,context([]));
for(const [name,base]of [['trainA','steps/trainA'],['trainB','steps/trainB/attributes']]){
 const row=all.find(row=>row.owner==='operation:train'&&row.path.join('/')==='configuration/batch_size'&&row.base.join('/')===base);
 check(row,'separate searchable metadata for '+name);
}
const size=all.find(row=>row.owner==='ScenarioGeneratorConfig'&&row.path.at(-1)==='distribution');
check(size&&size.base.join('/')==='steps/configure/attributes/entity','nested input indexed');
const local=help.searchable(catalogue,root,context(['steps','trainB','attributes','configuration','learning_rate']));
const rate=local.find(row=>row.path.join('/')==='configuration/learning_rate');
check(rate.base.join('/')==='steps/trainB/attributes','search keeps selected pipeline step');
const selectedPath=help.firstPath(root,[...rate.base,...rate.path]);
const text=JSON.stringify(root),span=help.locate(text,0,selectedPath);
check(text.slice(span.start,span.end)==='0.01','search navigation reaches saved value');
root.steps.mixed={operation:'train',configuration:{learning_rate:.02},attributes:{configuration:{learning_rate:.8}}};
const shadow=context(['steps','mixed','attributes','configuration','learning_rate']);
check(shadow.shadowed&&help.describe(catalogue,shadow).description.includes('перекрыт'),'ignored argument is identified');
const effective=help.searchable(catalogue,root,shadow).find(row=>row.path.join('/')==='configuration/learning_rate');
check(effective.base.join('/')==='steps/mixed','MSB flat argument takes precedence in search');
// Произвольный JSON с operation не получает прав/контекста MSB шага.
const unrelated={type:'ScenarioGeneratorConfig',config:{fake:{operation:'train',configuration:{learning_rate:1}}}};
check(help.contextAt(unrelated,['config','fake','configuration','learning_rate'],null,'',catalogue.fields,catalogue).owner==='ScenarioGeneratorConfig','free JSON not mistaken for DAG');
// Проверка любого установленного task через общий run_task, без сценарных ID в UI.
const [task, metadata]=Object.entries(catalogue.tasks)[0];
const taskRoot={type:'PipelineDefinition',steps:{task:{operation:'run_task',attributes:{task}}}};
check(help.contextAt(taskRoot,['steps','task','attributes','task'],null,'',catalogue.fields,catalogue).owner==='operation:run_task','task selector uses generic operation help');
check(help.contextAt(taskRoot,['steps','task','attributes','parameter'],null,'',catalogue.fields,catalogue).owner==='task:'+task,'installed task argument delegation');
const otherTask=Object.keys(catalogue.tasks).find(name=>name!==task);
taskRoot.steps.task.task=otherTask;
check(help.contextAt(taskRoot,['steps','task','attributes','parameter'],null,'',catalogue.fields,catalogue).owner==='task:'+otherTask,'direct task overrides attributes task');
print('Pipeline configuration help: PASS (flat/attributes, typed inputs, tasks, search paths, scenario units, generator ranges)');
