/* Training §35: точные описания публичного запроса в сохранённом MSB pipeline. */
'use strict';
const GLib=imports.gi.GLib, ByteArray=imports.byteArray;
const read=path=>ByteArray.toString(GLib.file_get_contents(path)[1]);
function check(value,message){if(!value)throw new Error(message);}
new Function(read('src/app/backend/aps_app/ui/configuration_help.js'))();
const catalogue=JSON.parse(read(ARGV[0])), help=ConfigurationHelp;
const request={schema_version:'planner-inference-request-1.0',model_id:'literal',scenario:{},partial_plan:[],
    current_state:{schema_version:'planning-graph-1.2',context_sha256:'a'.repeat(64),features:{temperature_k:null}},
    valid_action_mask:{schema_version:'planner-action-mask-1.0',context_sha256:'a'.repeat(64),goal_ids:['a'],allowed:[true,false]},
    search:{mode:'beam',beam_width:2,top_k:2,max_steps:3,max_expansions:12,max_nodes:20,max_repairs:1},
    fallback:{engine:'literal',on_ood:true,on_failure:true}};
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
print('Training public L2 request GUI help: PASS');
