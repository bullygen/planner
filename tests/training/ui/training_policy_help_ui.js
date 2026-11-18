/* Training §47: реальные GUI descriptions сохранённых параметров, без jobs. */
'use strict';
const GLib=imports.gi.GLib, ByteArray=imports.byteArray;
const read=path=>ByteArray.toString(GLib.file_get_contents(path)[1]);
function check(value,message){if(!value)throw new Error(message);}
new Function(read('src/app/backend/aps_app/ui/configuration_help.js'))();
const catalogue=JSON.parse(read(ARGV[0])), help=ConfigurationHelp;
const source={type:'ScenarioGeneratorConfig',config:{generation:{version_policy:{mode:'pinned',adapters:{laboratory:'a'.repeat(64)},engines:{twin:{example:'b'.repeat(64)}}}},selection:{sampling_mix:{REFERENCE_SOLVER:{dataset:2,simulation:1}}}}};
function description(root,path){return help.describe(catalogue,help.contextAt(root,path,null,'',catalogue.fields,catalogue));}
check(description(source,['config','selection','sampling_mix','REFERENCE_SOLVER','dataset']).description.includes('до L3'),'dataset quota explained before outcomes');
check(description(source,['config','selection','sampling_mix','REFERENCE_SOLVER','simulation']).description.includes('per_instance'),'rollout limits explained');
check(description(source,['config','generation','version_policy','adapters','laboratory']).description.includes('digest'),'adapter digest explained');
check(description(source,['config','generation','version_policy','engines','twin','example']).description.includes('scenario_inputs'),'version and scenario input separated');
const inherited={type:'TeacherPlans',configuration:{version_policy:source.config.generation.version_policy}};
check(description(inherited,['configuration','version_policy','mode']).description.includes('pinned'),'inherited policy help');
const pipeline={type:'PipelineDefinition',steps:{selection:{operation:'select_simulation_batch',attributes:{sampling_mix:source.config.selection.sampling_mix}}}};
check(description(pipeline,['steps','selection','attributes','sampling_mix','REFERENCE_SOLVER','dataset']).description.includes('до L3'),'saved pipeline quota help');
print('Training sampling/version policy GUI help: PASS');
