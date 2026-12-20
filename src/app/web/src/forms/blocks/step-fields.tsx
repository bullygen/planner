import {useState} from 'react';
import {FieldValue,fieldTitle} from '../../world/authoring-library.tsx';
import {diagnosticText,stepLabel,shownJson} from '../../presentation.ts';
import {blockTitle,stepFields,workflowNames,type Contract} from './fields.ts';
import {engineOptions} from '../module-model.js';
import {parseFieldJson} from '../input-contracts.ts';
import {trainingChange} from './methods.ts';
import {editParameters,type Step} from '../../workflow/graph.ts';

type Parameter=ReturnType<typeof stepFields>[number];
type Editor={operation:string;row:Parameter;options:string[];id:string;change:(value:unknown)=>void};

// Only materialize fields explicitly entered by the operator. These contracts accept
// an open dictionary, so preserve any additional provider fields in the same editor.
type Fields = {[key:string]:'number'|'text'|Fields};
const inference:Fields={mode:'text',beam_width:'number',top_k:'number',max_steps:'number',max_expansions:'number',
  max_repairs:'number',ood_range_tolerance:'number'};
const configurations:Record<string,Fields>={
  train:{profile:'text',seed:'number',max_training_steps:'number',max_validation_steps:'number'},
  propose:inference,
  benchmark:{role:'text',confidence:'number',minimum_test_families:'number',max_instances:'number',
    split_limits:{test:'number',ood_test:'number'},minimum_structural_feasible_fraction:'number',
    maximum_failure_increase:'number',minimum_cost_reduction:'number',minimum_ranking_gain:'number',
    objective_absolute_tolerance:{ut1_uncertainty:'number'},max_ranking_pairs:'number',
    ranking_preference:{'objective:ut1_uncertainty':'number'},inference},
};

function Configuration({fields,value,path='',change}:{fields:Fields;value:Record<string,unknown>;path?:string;
  change:(next:Record<string,unknown>|undefined)=>void}){
  return <>{[...new Set([...Object.keys(fields),...Object.keys(value)])].map(key=>{
    const current=value[key], type=Object.hasOwn(fields,key)?fields[key]:undefined;
    const label=key==='objective:ut1_uncertainty'?'Вес неопределённости UT1':fieldTitle(key)===key?blockTitle(key):fieldTitle(key);
    const field=path+'/'+key;
    function set(next:unknown){
      const updated={...value,[key]:next};
      if(next===undefined)delete updated[key];
      change(Object.keys(updated).length?updated:undefined);
    }
    if(typeof type==='object' && (current===undefined || current && typeof current==='object' && !Array.isArray(current)))
      return <fieldset key={key}><legend>{label}</legend>
        <Configuration fields={type} path={field} value={(current??{}) as Record<string,unknown>} change={set}/>
      </fieldset>;
    if(type==='text' || type==='number'){
      if(current===undefined || typeof current===(type==='text'?'string':'number'))
        return <label key={key}>{label}<input type={type} step={type==='number'?'any':undefined}
          data-field={field} value={String(current??'')} placeholder="Не задано"
          onChange={event=>set(!event.target.value?undefined:type==='number'?event.target.valueAsNumber:event.target.value)}/></label>;
    }
    return <FieldValue key={key} field={label} path={field} value={current} onChange={set}/>;
  })}</>;
}

function JsonArgument({row,change,id,operation}:Editor){
  const [text,setText]=useState<string>();
  const [error,setError]=useState('');
  function save(){
    try{
      const data=parseFieldJson(text!);
      if(!data || typeof data!=='object')throw Error(diagnosticText('2179_UI_STEP_STRUCTURE_REQUIRED: Укажите словарь или список.'));
      change(data);setText(undefined);setError('');
    }catch(reason){setError(String(reason));}
  }
  const {title,value,rule}=row;
  const fields=row.key==='configuration' && Object.hasOwn(configurations,operation)?configurations[operation]:undefined;
  const array=rule.type==='array'||Array.isArray(rule.type)&&rule.type.includes('array');
  return <div>
    {text!==undefined ? <>
      <label>{title} (JSON)<textarea id={id} rows={7} value={text} onChange={event=>setText(event.target.value)}/></label>
      <button type="button" onClick={save}>Применить JSON</button>
      <button type="button" onClick={()=>{setText(undefined);setError('');}}>Отменить ввод</button>
      {error && <p role="alert">{error}</p>}
    </> : <>
      {fields && (value===undefined || value && typeof value==='object' && !Array.isArray(value))?
        <details className="physical-values"><summary>{title}</summary>
          <Configuration fields={fields} value={(value??{}) as Record<string,unknown>} change={change}/>
        </details>:value && typeof value==='object' && <FieldValue field={title} value={value} onChange={change}/>}
      {shownJson(value)===JSON.stringify(value,null,2) && <button type="button" onClick={()=>setText(JSON.stringify(value ?? (array?[]:{}),null,2))}>
        {value==null?'Задать':'Открыть JSON'} «{title}»</button>}
    </>}
  </div>;
}

function ParameterControl(props:Editor){
  const {row,options,id,change}=props;
  const {rule,title,key,value,required,fallback}=row;
  const type=Array.isArray(rule.type)?rule.type.find(item=>item!=='null'):rule.type;
  const label=title+(typeof rule['x-unit']==='string'?', '+rule['x-unit']:'');
  const current=value==null?'':String(value);
  const placeholder=required?'Задайте значение':fallback===undefined?'Не задано':'По умолчанию, '+(fallback===true?'да':fallback===false?'нет':String(fallback));
  const reference=typeof value==='string' && value.startsWith('@') && !value.startsWith('@@');
  if(reference || (value==null && ['training_data','initial_model','model_entry','training_run','dataset','scratch','adapted'].includes(key)))
    return <label>{label}<select id={id} value={current} required={required} onChange={event=>change(event.target.value||undefined)}>
      <option value="">{placeholder}</option>
      {current && !options.includes(current.slice(1)) && <option value={current} disabled>{stepLabel(current)}, вне списка</option>}
      {options.map(id=><option key={id} value={'@'+id}>{stepLabel(id)}</option>)}
    </select></label>;
  const choices=rule.oneOf?.flatMap(item=>typeof item==='object' && item.const!==undefined?[{value:item.const,label:item.title??String(item.const)}]:[])
    ?? rule.enum?.map(value=>({value,label:String(value)}))
    ?? (type==='boolean'||typeof value==='boolean'?[{value:true,label:'Да'},{value:false,label:'Нет'}]:[]);
  if(choices.length)return <label>{label}<select id={id} value={value===undefined?'':JSON.stringify(value)} required={required}
    onChange={event=>change(event.target.value?JSON.parse(event.target.value):undefined)}>
    <option value="">{placeholder}</option>
    {choices.map(({value,label})=><option key={JSON.stringify(value)} value={JSON.stringify(value)}>{label}</option>)}
  </select></label>;
  if(typeof value==='number'||type==='number'||type==='integer')return <label>{label}
    <input id={id} type="number" step={rule.multipleOf ?? (type==='integer'?1:'any')} min={rule.minimum} max={rule.maximum}
      value={current} required={required} placeholder={placeholder}
      onChange={event=>change(Number.isFinite(event.target.valueAsNumber)?event.target.valueAsNumber:undefined)}/></label>;
  if((value!==null && typeof value==='object') || type==='array' || type==='object')return <JsonArgument {...props}/>;
  return <label>{label}<input id={id} value={current} required={required} placeholder={placeholder} minLength={rule.minLength}
    onChange={event=>change(event.target.value)}/></label>;
}

export function StepFields({step,contract,types,options,update,id,hasModule,trainers,model}:{
  step:Step;contract:Contract;types:string[];options:string[];update:(step:Step)=>void;id:string;hasModule:boolean;trainers:Record<string,any>[];model?:Record<string,any>
}){
  const rows=stepFields(step,contract,types).filter(({key,rule})=>!(hasModule && key==='parameters')&&!rule['x-hidden']);
  return <section className="block-settings" aria-label="Аргументы операции">
    <h3>{workflowNames[String(step.task ?? step.attributes?.task ?? step.operation)] ?? 'Настройки операции'}</h3>
    {!rows.length && !hasModule && <p>Параметры берутся из входных данных. Дополнительных аргументов у операции нет.</p>}
    {rows.map(row=>{
      const {key,title,value,fallback,required,rule}=row;
      const change=(value:unknown)=>update(key==='module'&&step.operation==='train'?
        trainingChange(step,String(value??''),model):editParameters(step,{[key]:value}));
      const fieldId=id.replace(/[^a-zA-Z0-9]/g,'_')+'_'+key;
      return <div key={key} data-argument={key}>
        <fieldset disabled={rule.readOnly||rule.const!==undefined||!!rule['x-fixed']}>
          {key==='module' && step.operation==='train'?<label>{title}
            <select id={fieldId} value={String(value??'')} onChange={event=>change(event.target.value)}>
              <option value="">Из входа{model?.snapshot?.config?.training_module?' · '+model.snapshot.config.training_module:''}</option>
              {typeof value==='string' && value && !trainers.some(e=>e.plugin_id===value)&&<option disabled value={value}>{value}, недоступно</option>}
              {engineOptions(trainers).map(({value,label})=><option key={value} value={value}>{label}</option>)}
            </select>
          </label>:<ParameterControl operation={step.operation} {...{row,options,change}} id={fieldId}/>}
          {rule.description && <small>{rule.description}</small>}
          {required && value===undefined && <small>Обязательный аргумент</small>}
          {!required && value!==undefined && <button type="button" aria-label={'Снять значение «'+title+'»'}
            onClick={()=>change(undefined)}>Убрать значение</button>}
          {fallback!==undefined && value===undefined && <button type="button" onClick={()=>change(fallback)}>Задать явно</button>}
        </fieldset>
      </div>;
    })}
  </section>;
}
