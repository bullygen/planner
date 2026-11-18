/* Training §30: справка реального каталога для критериев и всех вложенных полей. */
'use strict';
const GLib=imports.gi.GLib, ByteArray=imports.byteArray;
const read=path=>ByteArray.toString(GLib.file_get_contents(path)[1]);
function check(value,message){if(!value)throw new Error(message);}
new Function(read('src/app/backend/aps_app/ui/configuration_help.js'))();
const catalogue=JSON.parse(read(ARGV[0])), help=ConfigurationHelp;
const config={physical_boundary:{'resource:temperature':{bound:13,side:'upper',distance:1,unit:'K'}},
    prediction_error:{scope:'instance',thresholds:{'resource:temperature':{absolute:2,unit:'K'}}},
    pareto_improvement:{objectives:['objective:time'],scales:{'objective:time':1},
        reference_point:{'objective:time':4},units:{'objective:time':'s'},minimum_improvement:0,max_archive_points:2},
    evidence:{datasets:['measured'],max_episodes:2,max_instances:1}};
function paths(value,path=[]){
    if(value===null||typeof value!=='object'||Array.isArray(value))return [path];
    return Object.keys(value).flatMap(key=>paths(value[key],path.concat(key)));
}
for(const operation of ['collect_model_plans','dataset_aggregation']){
    const root={type:'PipelineDefinition',steps:{selection:{operation,attributes:{configuration:config}}}};
    for(const path of paths(config)){
        const context=help.contextAt(root,['steps','selection','attributes','configuration',...path],null,'',catalogue.fields,catalogue);
        const row=help.describe(catalogue,context);
        check(row&&row.description,operation+': missing '+path.join('.'));
        check(row.path.slice(-path.length).every((part,index)=>part==='*'||part===path[index]),'specific field help '+path.join('.'));
    }
}
print('Training active selection GUI help: PASS');
