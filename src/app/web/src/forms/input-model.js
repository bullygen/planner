// Pure InputForm data projection used by the React fields.
import {engineOptions} from './module-model.js';
import {diagnosticText,projectLabels,technicalField} from '../../../ide_extension/presentation.cjs';
const clone = value => value === undefined ? undefined : structuredClone(value);
const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
function variantSchema(rule,value) {
  const key=rule?.['x-discriminator'];if(!key || rule._resolvedVariant)return rule;
  const selected=value?.[key] ?? rule.properties?.[key]?.default;
  const branch=rule.oneOf?.find(item=>item.properties?.[key]?.const===selected);
  if(!branch)return rule;
  const properties={...rule.properties,...branch.properties};properties[key]=rule.properties[key];
  return {...rule,_resolvedVariant:true,_excludedProperties:Object.keys(properties).filter(key=>properties[key]===false),
    properties:Object.fromEntries(Object.entries(properties).filter(([,child])=>child!==false)),
    required:[...new Set([...(rule.required || []),...(branch.required || [])])]};
}
function initial(rule) {
  if (!rule || typeof rule !== 'object') return undefined;
  rule=variantSchema(rule,{});
  if (rule.default !== undefined) return clone(rule.default);
  if (rule.const !== undefined) return clone(rule.const);
  if (rule.type === 'array') return Array.from({length: rule.minItems || 0}, (_,i) =>
    initial(rule.prefixItems?.[i] || (Array.isArray(rule.items) ? rule.items[i] || rule.additionalItems : rule.items)) ?? null);
  if (rule.type === 'object') {
    const result = {};
    for (const [key, child] of Object.entries(rule.properties || {})) {
      if (!(rule.required || []).includes(key) && child.default === undefined && child.const === undefined) continue;
      const value = initial(child); if (value !== undefined) result[key] = value;
    }
    return result;
  }
  return undefined;
}
function switchVariant(rule, value, key, next) {
  function conform(schema,current) {
    if(!schema || typeof schema!=='object')return clone(current);
    const shape=variantSchema(schema,current);
    if(shape.type==='object' && current && typeof current==='object' && !Array.isArray(current)){
      const supplied={...initial(shape),...current}, result={};
      for(const [name,item] of Object.entries(supplied)){
        const child=shape.properties?.[name];
        if(shape._excludedProperties?.includes(name) || child===false || child===undefined && shape.additionalProperties===false)continue;
        result[name]=conform(child || shape.additionalProperties,item);
      }
      return result;
    }
    if(shape.type==='array' && Array.isArray(current))return current.map((item,index)=>conform(shape.prefixItems?.[index] || shape.items,item));
    return clone(current);
  }
  return conform(rule,{...value,[key]:next});
}
function read(value, path) { return path.reduce((current, key) => current && Object.hasOwn(current, key) ? current[key] : undefined, value); }
function choices(value, rule) {
  const source=rule['x-options-from'], rows=source
    ? (source.paths || [source.path]).flatMap(path=>{const rows=read(value,path);return Array.isArray(rows)?rows:[];}) : null;
  return Array.isArray(rows) ? [...new Map(rows.filter(row=>typeof row?.[source.value]==='string' && row[source.value].trim()
    && (!source.where || Array.isArray(row[source.where.field]) && row[source.where.field].includes(source.where.contains)))
    .map(row=>({value:row[source.value], label:source.label && row[source.label]
      ? row[source.label]+', '+row[source.value] : row[source.value]})).map(row=>[row.value,row])).values()] : [];
}
function parameterChoices(value,path,rule,project,catalogue) {
  const spec=rule['x-parameter-path'], target=read(value,path.slice(0,-1)), name=target?.[spec.input_field];
  const root=name?project?.items?.[name]:read(value,spec.system_path), policy=spec.policy;
  if(!root)return {options:[],error:diagnosticText('2073_UI_INPUT_REQUIRED: Сначала выберите существующий вход.')};
  const form=name ? catalogue?.input_forms?.[root.provenance?.input_form] || Object.values(catalogue?.input_forms || {}).find(form=>
    form.draft?.type===root.type && (root.snapshot?.domain?form.draft?.snapshot?.domain===root.snapshot.domain:form.draft?.format_id===root.format_id))
    : catalogue?.input_forms?.[value.provenance?.input_form];
  const schema=name ? form?.schema || (root.data_schema?{properties:{data:root.data_schema}}:{})
    : read(form?.schema,spec.system_path.flatMap(key=>['properties',key])) || {};
  const prefixes=name?policy.input_prefixes:policy.system_prefixes, options=[];
  const profile=read(root,policy.profile_path) || {}, modules=policy.module_roles.map(role=>profile[role]).filter(Boolean);
  let visited=0,truncated=false;
  function visit(item,keys,definition,labels) {
    if(++visited>20000){truncated=true;return;}
    if(keys.some(key=>policy.protected.includes(key) || technicalField(String(key))))return;
    const moduleIndex=keys.indexOf(policy.module_field);
    if(moduleIndex>=0 && keys.length>moduleIndex+1 && !modules.includes(keys[moduleIndex+1]))return;
    if(typeof item==='boolean' || typeof item==='number' && Number.isFinite(item)){
      if(!prefixes.some(prefix=>same(keys.slice(0,prefix.length),prefix)))return;
      const unit=definition?.['x-unit'], current=typeof item==='boolean'?(item?'Да':'Нет'):String(item);
      options.push({value:keys,label:labels.join(', ')+' = '+current+(unit?' '+unit:''),unit,current:item});return;
    }
    if(!item || typeof item!=='object')return;
    for(const [key,child] of Object.entries(item)){
      if(truncated)break;
      const part=Array.isArray(item)?Number(key):key, next=[...keys,part];
      if(!prefixes.some(prefix=>same(next.slice(0,prefix.length),prefix)||same(prefix.slice(0,next.length),next)))continue;
      const childRule=Array.isArray(item)?definition?.prefixItems?.[part] || definition?.items
        : definition?.properties?.[key] || definition?.additionalProperties;
      const title=Array.isArray(item)?child?.title || child?.name || child?.id || child?.[definition?.['x-unique-key']] || String(part+1):childRule?.title || key;
      visit(child,next,childRule,[...labels,title]);
    }
  }
  visit(root,[],schema,[]);
  return {options,truncated,error:''};
}
function inputAdapters(item, catalogue) {
  return Object.entries(catalogue?.system_inputs || {}).filter(([name,adapter])=>item &&
    item.type===adapter.input_type && (!adapter.domains.length || adapter.domains.includes(item.snapshot?.domain)) &&
    (!adapter.formats.length || adapter.formats.includes(item.format_id)))
    .map(([name])=>({value:name,label:name}));
}
function projectInputs(project, catalogue) {
  const label=projectLabels(project?.items);
  return Object.values(project?.items || {}).filter(item=>inputAdapters(item,catalogue).length)
    .map(item=>({value:item.name,label:label(item.name)}));
}
function projectEntities(project, types) {
  const label=projectLabels(project?.items);
  return Object.values(project?.items || {}).filter(item=>types.includes(item.type))
    .map(item=>({value:item.name,label:label(item.name)}));
}
function engineChoices(catalogue, kind) {
  return engineOptions((catalogue?.engines || []).filter(engine=>engine.kind===kind));
}
function adapterSelection(value,path,inputField,adapterField){
  const current=read(value,path.slice(0,-1)), siblings=read(value,path.slice(0,-2));
  const rows=Array.isArray(siblings)?siblings:[current];
  const selected=new Set(rows.filter(row=>row?.[inputField]===current?.[inputField])
    .map(row=>row?.[adapterField]).filter(item=>typeof item==='string'&&item));
  return {adapter:selected.size===1?[...selected][0]:undefined,conflict:selected.size>1};
}
function stateChoices(value,path,rule,project,description) {
  const spec=rule['x-state-choice'], owner=read(value,path.slice(0,-spec.owner_up)) || {};
  const bindings=read(value,spec.bindings_path) || [], components=read(value,spec.components_path) || [];
  const selected=owner[spec.component_field], sources=[];let pending=false,error='';
  for(const binding of bindings){
    if(spec.kind!=='component' && binding.component_id!==selected)continue;
    const name=binding.input_ref;if(!project?.items?.[name])continue;
    const adapters=[...new Set(bindings.filter(row=>row.input_ref===name).map(row=>row.adapter).filter(Boolean))];
    if(adapters.length>1){error=diagnosticText('2068_UI_INPUT_ADAPTER_CONFLICT: Для одного входа выберите один способ подключения.');continue;}
    const entry=description(name,adapters[0]);pending ||= !!entry?.pending;
    if(entry?.error){error=entry.error;continue;}
    const object=entry?.result?.objects?.find(item=>item.id===binding.object_id);
    if(object && Object.keys(object.state_sources || {}).length)sources.push({component:binding.component_id,object});
  }
  if(spec.kind==='component')return {pending,error,options:[...new Map(sources.map(item=>{
    const component=components.find(row=>row.id===item.component);return [item.component,{value:item.component,label:component?.title || item.component}];})).values()]};
  if(!selected)return {pending:false,error:'',options:[]};
  if(!pending && sources.length!==1)return {pending,error:error || diagnosticText('2171_UI_STATE_PROVIDER_AMBIGUOUS: Нужен один исполнитель с объявленными состояниями этого объекта.'),options:[]};
  if(!sources.length)return {pending,error,options:[]};
  const declared=sources[0].object.state_sources;
  if(spec.kind==='source')return {pending,error,options:Object.entries(declared).map(([value,item])=>({value,label:item.title,hint:item.sampling}))};
  const source=declared[owner[spec.source_field]];
  return {pending,error,options:Object.entries(source?.fields || {}).map(([value,item])=>({value,label:item.title+', '+item.unit,unit:item.unit}))};
}
function replace(value, path, next) {
  if (!path.length || path.some(part => ['__proto__','constructor','prototype'].includes(part)))
    throw new Error(diagnosticText('1983_UI_FIELD_PATH_INVALID: Недопустимый путь поля.'));
  const result = clone(value); let current = result;
  for (let i = 0; i < path.length - 1; i++) {
    const key = path[i];
    if (current[key] === undefined || current[key] === null) current[key] = typeof path[i + 1] === 'number' ? [] : {};
    current = current[key];
  }
  if (next === undefined) delete current[path.at(-1)]; else current[path.at(-1)] = next;
  return result;
}
export const inputModel = {initial, read, replace, choices, parameterChoices, stateChoices, variantSchema, switchVariant, projectInputs, projectEntities, engineChoices, inputAdapters, adapterSelection};
