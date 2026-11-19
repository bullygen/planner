/* Training §36: помощь публичного L1 запроса в общем редакторе pipeline. */
'use strict';
const GLib=imports.gi.GLib, ByteArray=imports.byteArray;
const read=path=>ByteArray.toString(GLib.file_get_contents(path)[1]);
function check(value,message){if(!value)throw new Error(message);}
new Function(read('src/app/backend/aps_app/ui/configuration_help.js'))();
const catalogue=JSON.parse(read(ARGV[0])), help=ConfigurationHelp;
const request={schema_version:'outer-planner-inference-1.0',model_id:'literal',
    instance:{intent:{},goal_order:['z','a'],variables:[],
        configuration:{offspring_multiplier:4,exploration_fraction:0,ood_range_tolerance:0,use_pareto_archive:true},
        budgets:{max_candidates:4,max_archive_points:4,max_nodes:20,max_parameters:100,max_weight_bytes:1024},
        generation:0,generation_budget:2},
    population:[],pareto_archive:[],objective_preferences:{score:1},n_proposals:1};
const root={type:'PipelineDefinition',steps:{proposal:{operation:'propose',attributes:{request}}}};
function paths(value,path=[]){
    if(value===null||typeof value!=='object'||Array.isArray(value)||Object.keys(value).length===0)return [path];
    return Object.keys(value).flatMap(key=>paths(value[key],path.concat(key)));
}
for(const path of paths(request)){
    const context=help.contextAt(root,['steps','proposal','attributes','request',...path],null,'',catalogue.fields,catalogue);
    const row=help.describe(catalogue,context);
    check(row.coverage==='documented','missing exact help: '+path.join('.'));
}
print('Training public L1 request GUI help: PASS');
