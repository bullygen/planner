import {useState} from 'react';
import type {RJSFSchema} from '@rjsf/utils';

// A pending row stays local until a value is supplied. Removing all rows is
// an explicit empty collection, distinct from inheriting the module defaults.
export function MethodRows({label,field,kind,value,disabled,change}:{label:string;field:RJSFSchema;
  kind:'array'|'map';value:unknown;disabled:boolean;change:(value:unknown)=>void}){
  const [key,setKey]=useState(''),[pending,setPending]=useState('');
  const list=kind==='array';
  const item=(list?field.items:field.additionalProperties) as RJSFSchema;
  const rows=Object.entries((value??{}) as Record<string,string|number>);
  const numeric=item.type!=='string';
  const attrs={type:numeric?'number':'text',min:item.minimum,max:item.maximum,
    step:numeric?(item.multipleOf??(item.type==='integer'?1:'any')):undefined};
  const name=key.trim();
  const validKey=list || (name && !['__proto__','constructor','prototype'].includes(name) && !rows.some(([id])=>id===name));
  const parsed=(v:string)=>numeric?Number(v):v;
  function save(entries:[string,number|string][]){
    change(list?entries.map(([,v])=>v):Object.fromEntries(entries));
  }
  return <fieldset disabled={disabled}>
    <legend>{label}</legend>
    {value===undefined && field.default!==undefined && <small>По умолчанию {Array.isArray(field.default)?
      field.default.join(', '):Object.keys(field.default??{}).length?'из настроек модуля':'нет записей'}</small>}
    {rows.map(([id,current],index)=><div key={id} className="method-row">
      <label>{list?'Значение '+(index+1):id}
        <input {...attrs} value={current} onChange={event=>{
          if(event.target.value!==''){rows[index]=[id,parsed(event.target.value)];save(rows);}
        }}/>
      </label>
      <button type="button" onClick={()=>save(rows.filter((_,i)=>i!==index))}>Удалить</button>
    </div>)}
    {!list && <label>Имя записи<input value={key} onChange={event=>setKey(event.target.value)}/></label>}
    <div className="method-row">
      <label>Новое значение<input {...attrs} value={pending} onChange={event=>setPending(event.target.value)}/></label>
      <button type="button" disabled={!validKey||pending===''||list&&rows.length>=(field.maxItems??Infinity)}
        onClick={()=>{save([...rows,[name,parsed(pending)]]);setPending('');setKey('');}}>Добавить</button>
    </div>
    {value!==undefined && <button type="button" onClick={()=>change(undefined)}>Убрать параметр</button>}
  </fieldset>;
}
