/* Unknown installed operations use the existing constructor and its schema renderer. */
'use strict';
const GLib=imports.gi.GLib, ByteArray=imports.byteArray;
const read=path=>ByteArray.toString(GLib.file_get_contents(path)[1]);
function check(value,message){if(!value)throw new Error(message);}
new Function(read('src/app/backend/aps_app/ui/input_form.js'))();
const descriptor={id:'laboratory__analysis',operation:'laboratory__analysis',task:null,
  description:'Анализ измерения',input_types:['DataProduct'],input_formats:['sensor-1.0'],
  interfaces:['python','cli','http'],side_effect_class:'publish',permissions:['write'],
  parameters_schema:{type:'object',properties:{duration_s:{type:'number','x-unit':'s'},
    settings:{type:'object'}},required:['duration_s'],additionalProperties:false},
  parameter_variants:{MissionProject:{type:'object',properties:{selection:{type:'string'}},additionalProperties:false}}};
const catalogue={public_operations:{[descriptor.id]:descriptor}};
const before=JSON.stringify(catalogue);
const form=InputFormEditor.operationForm(catalogue,descriptor.id,{type:'DataProduct'});
check(form.title==='Анализ измерения','provider title');
check(form.schema.properties.duration_s.type==='number'&&form.schema.properties.duration_s['x-unit']==='s','units and typed control');
check(form.schema.properties.settings['x-json']===true,'opaque payload stays explicit JSON, without invented fields');
check(form.schema.required[0]==='duration_s','required parameter retained');
check(InputFormEditor.operationForm(catalogue,descriptor.id,{type:'MissionProject'}).schema.properties.selection.type==='string','input overload');
check(JSON.stringify(catalogue)===before,'form construction never mutates installed metadata');
const source=read('src/app/backend/aps_app/ui/app.js');
new Function(source);
const line=source.split('\n').find(value=>value.startsWith('function operationInputAllowed('));
const allowed=new Function('state',line+';return operationInputAllowed;')({catalogue});
check(allowed(descriptor.id,{type:'DataProduct',format_id:'sensor-1.0'}),'unknown installed action visible');
check(!allowed(descriptor.id,{type:'DataProduct',format_id:'sensor-2.0'}),'incompatible format excluded');
check(!allowed(descriptor.id,{type:'ExperimentIntent'}),'incompatible input excluded');
check(!allowed('not-installed',{type:'DataProduct',format_id:'sensor-1.0'}),'no invented action');
descriptor.interfaces=['python'];
check(!allowed(descriptor.id,{type:'DataProduct',format_id:'sensor-1.0'}),'local-only operation hidden from HTTP UI');
print('Operation contracts UI: PASS');
