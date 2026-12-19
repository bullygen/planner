import {useState} from 'react';
import {FieldValue} from '../../world/authoring-library.tsx';
import {stepLabel,shownJson} from '../../presentation.ts';
import {stepFields,workflowNames,type Contract} from './fields.ts';
import {editParameters,type Step} from '../../workflow/graph.ts';

type Parameter=ReturnType<typeof stepFields>[number];
type Editor={row:Parameter;options:string[];id:string;change:(value:unknown)=>void};

function JsonArgument({row,change,id}:Editor){
  const [text,setText]=useState<string>();
  const [error,setError]=useState('');
  function save(){
    try{
      const data=JSON.parse(text!);
      if(!data || typeof data!=='object')throw Error('Укажите словарь или список.');
      change(data);setText(undefined);setError('');
    }catch(reason){setError('Проверьте JSON. '+String(reason));}
  }
  const {title,value,rule}=row;
  const array=rule.type==='array'||Array.isArray(rule.type)&&rule.type.includes('array');
  return <div>
    {text!==undefined ? <>
      <label>{title} (JSON)<textarea id={id} rows={7} value={text} onChange={event=>setText(event.target.value)}/></label>
      <button type="button" onClick={save}>Применить JSON</button>
      <button type="button" onClick={()=>{setText(undefined);setError('');}}>Отменить ввод</button>
      {error && <p role="alert">{error}</p>}
    </> : <>
      {value && typeof value==='object' && <FieldValue field={title} value={value} onChange={change}/>}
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

export function StepFields({step,contract,types,options,update,id,hasModule}:{
  step:Step;contract:Contract;types:string[];options:string[];update:(step:Step)=>void;id:string;hasModule:boolean
}){
  const rows=stepFields(step,contract,types).filter(({key,rule})=>!(hasModule && key==='parameters')&&!rule['x-hidden']);
  return <section className="block-settings" aria-label="Аргументы операции">
    <h3>{workflowNames[String(step.task ?? step.attributes?.task ?? step.operation)] ?? 'Настройки операции'}</h3>
    {!rows.length && !hasModule && <p>Параметры берутся из входных данных. Дополнительных аргументов у операции нет.</p>}
    {rows.map(row=>{
      const {key,title,value,fallback,required,rule}=row;
      const change=(value:unknown)=>update(editParameters(step,{[key]:value}));
      const fieldId=id.replace(/[^a-zA-Z0-9]/g,'_')+'_'+key;
      return <div key={key} data-argument={key}>
        <fieldset disabled={rule.readOnly||rule.const!==undefined||!!rule['x-fixed']}>
          <ParameterControl {...{row,options,change}} id={fieldId}/>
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
