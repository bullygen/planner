import {moduleContract} from '../input-contracts.ts';
import {engineOptions} from '../module-model.js';
import ContractForm from '../contract-forms.tsx';
import type {DomainContext} from '../domain-fields.tsx';
import TwinConnectionHelp from '../../world/twin-connection-view.tsx';
import {readableName} from '../../presentation.ts';
import {updateParameters} from './methods.ts';

type Props={data:Record<string,any>;context:DomainContext;disabled:boolean;idPrefix:string;
  onChange:(value:Record<string,any>)=>void};

export function ModulePanel({data,context,disabled,onChange,idPrefix}:Props){
  const scene=data.scenario;
  if(!scene)return null;
  const instruments=scene.config?.system_instruments??{};
  return <details className="module-panel"><summary>Вычислительные модули входа</summary>
    <p>Показаны установленные модули для модели «{scene.scenario}». Явные параметры операции имеют приоритет.</p>
    {moduleContract.roles.map(({kind,title,optional})=>{
      const engines=moduleContract.choices(data,context.catalogue,kind).filter(
        engine=>kind!=='observation'||!engine.capabilities?.instrument_selection);
      const available=engineOptions(engines);
      const selected=(kind==='training'?scene.config?.training_module:scene.profile?.[kind])??'';
      const id='engine:'+kind+':'+selected,descriptor=context.forms[id];
      return <fieldset key={kind} disabled={disabled}><legend>{title}</legend>
        <label>{kind==='twin'?'Внешний цифровой двойник динамики (L3)':title+': модуль'}
          <select data-engine-role={kind} value={selected}
            onChange={event=>onChange(moduleContract.select(data,context.catalogue,kind,event.target.value))}>
            <option value="" disabled={!optional}>{optional?'Выключено':'Выберите модуль'}</option>
            {selected && !available.some(engine=>engine.value===selected) &&
              <option value={selected} disabled>{readableName(selected,'Модель')}, недоступно</option>}
            {available.map(({value,label})=><option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        {selected && <small>Идентификатор Python · <code>{selected}</code></small>}
        {kind==='twin' && <TwinConnectionHelp scene={scene} catalogue={context.catalogue}/>}
        {descriptor && <ContractForm key={id} id={id} idPrefix={idPrefix+'_'+kind} tagName="div" descriptor={descriptor}
          data={scene.config?.module_parameters?.[selected]??{}} disabled={disabled} context={context}
          onChange={value=>onChange(updateParameters(data,selected,value))}/>}
      </fieldset>;
    })}
    {Object.keys(instruments).map(key=>{
      const entry=instruments[key], model=entry?.measurement_model??{};
      const attachable=moduleContract.choices(data,context.catalogue,'observation').some(
        engine=>engine.capabilities?.instrument_selection);
      if(!entry || !Object.hasOwn(entry,'measurement_model') || (!entry.measurement_model&&!attachable))return null;
      function update(change:Record<string,unknown>){
        const measurement_model={...model,...change};
        if(measurement_model.science==='')delete measurement_model.science;
        const instrument={...entry,measurement_model};
        onChange({...data,scenario:{...scene,config:{...scene.config,system_instruments:{...instruments,[key]:instrument}}}});
      }
      return <fieldset key={key} disabled={disabled}><legend>L4 · прибор {entry.title??key}</legend>
        {['observation','science'].map(role=>{
          const engines=moduleContract.choices(data,context.catalogue,role).filter(
            engine=>role!=='observation'||engine.capabilities?.instrument_selection);
          const id='engine:'+role+':'+model[role],descriptor=context.forms[id];
          return <div key={role}>
            <label>{role==='observation'?'Измерения прибора':'Обработка измерений'}
              <select data-instrument-role={role} disabled={role==='science'&&!model.observation} value={model[role]??''} onChange={e=>update({[role]:e.target.value,
                ...(role==='observation'?{parameters:{}}:{})})}>
                <option value="" disabled={role==='observation'}>Не выбрано</option>
                {model[role]&&!engines.some(e=>e.plugin_id===model[role])&&<option disabled value={model[role]}>{model[role]}</option>}
                {engineOptions(engines).map(({value,label})=><option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            {role==='observation' && descriptor && <ContractForm key={id} id={id} descriptor={descriptor}
              idPrefix={idPrefix+'_instrument_'+key} tagName="div" data={model.parameters??{}} disabled={disabled}
              context={context} onChange={parameters=>update({parameters})}/>}
          </div>;
        })}
      </fieldset>;
    })}
  </details>;
}
