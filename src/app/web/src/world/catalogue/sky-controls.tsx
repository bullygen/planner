import {diagnosticText} from '../../../../ide_extension/presentation.cjs';
import CurveEditor from './curve-editor.tsx';
import {readCurve} from './curve.ts';
import {useState} from 'react';
import {useQueries} from '@tanstack/react-query';
import {branchUrl,request} from '../../api.ts';
import type {Description} from '../../forms/input-contracts.ts';
import type {WorldActions} from '../world-tools.tsx';
import {addSourceRule,removeSourceRule,sourceLinks} from '../goals.ts';
import {addObservation,directionChange,generateSources,type SkySpec} from './sky.ts';

type Props={actions:WorldActions;id:string};
const numeric=(form:FormData,key:string)=>Number(form.get(key));
const errorText=(error:unknown)=>error instanceof Error?error.message:String(error);

export function Coordinates({actions,id,ra,dec,fixed}:Props & {ra:number;dec:number;fixed:boolean}) {
  const [message,setMessage]=useState(''),[busy,setBusy]=useState(false);
  const {world,context}=actions;
  if(!world || !context)return null;
  return <form className="source-form" onSubmit={async event=>{
    event.preventDefault();
    const data=new FormData(event.currentTarget);
    setBusy(true);setMessage('');
    try {
      const change=directionChange(world,context.project.items??{},id,numeric(data,'ra'),numeric(data,'dec'));
      await actions.applyPhysical(change,context.revision);
      setMessage('Координаты применены. Сохраните мир.');
    }catch(error){setMessage(errorText(error));}finally{setBusy(false);}
  }}>
    <fieldset disabled={busy || fixed || !actions.editable}><legend>Координаты ICRF</legend>
      <label>Прямое восхождение, °<input required name="ra" type="number" step="any" min={0} defaultValue={ra}/></label>
      <label>Склонение, °<input required name="dec" type="number" step="any" min={-90} max={90} defaultValue={dec}/></label>
      {!fixed && <button>Применить координаты</button>}
    </fieldset>
    {fixed && <p>Направление закреплено в научном каталоге.</p>}
    {message && <p role="status">{message}</p>}
  </form>;
}

export function Generate({actions,id,done}:Props & {done:(id:string)=>void}) {
  const [error,setError]=useState(''),[busy,setBusy]=useState(false),[observe,setObserve]=useState(false);
  const {context,world}=actions;
  if(!context || !world)return null;
  const example=world.data.observations.find((r:{target_id:string})=>r.target_id===id);
  return <form className="source-form" onSubmit={async event=>{
    event.preventDefault();
    const form=new FormData(event.currentTarget);
    const spec:SkySpec={prefix:String(form.get('prefix')),distribution:form.get('distribution') as SkySpec['distribution'],
      seed:numeric(form,'seed'),count:numeric(form,'count'),raLow:numeric(form,'raLow'),raHigh:numeric(form,'raHigh'),
      decLow:numeric(form,'decLow'),decHigh:numeric(form,'decHigh'),...(observe?{exposure:numeric(form,'exposure')}:{})};
    setBusy(true);setError('');
    try{
      const change=generateSources(world,context.project.items??{},id,spec);
      await actions.applyPhysical(change,context.revision);
      done(change.first);
    }catch(reason){setError(errorText(reason));}finally{setBusy(false);}
  }}>
    <fieldset disabled={!actions.editable || busy}><legend>Синтетический каталог ICRF</legend>
      <label>Имя серии<input name="prefix" defaultValue="sky" required/></label>
      <label>Число источников<input type="number" name="count" required min={1} max={10000} defaultValue={10}/></label>
      <label>Начальное число<input type="number" name="seed" required min={0} max={4294967295} defaultValue={42}/></label>
      <label>Распределение<select name="distribution"><option value="solid">Равномерно по площади неба</option><option value="coordinates">Равномерно по RA и Dec</option></select></label>
      <label>RA от, °<input type="number" step="any" name="raLow" min={0} max={360} defaultValue={0} required/></label>
      <label>RA до, °<input type="number" step="any" name="raHigh" min={0} max={360} defaultValue={360} required/></label>
      <label>Dec от, °<input type="number" step="any" name="decLow" min={-90} max={90} defaultValue={-90} required/></label>
      <label>Dec до, °<input type="number" step="any" name="decHigh" min={-90} max={90} defaultValue={90} required/></label>
      <small>Новые направления дополнят модели источника «{id}». Для перехода через 0° задайте, например, 350–10°.</small>
      {example && <label className="sky-check"><input type="checkbox" checked={observe} onChange={e=>setObserve(e.target.checked)}/>Создать наблюдения с приборами «{example.instrument_ids.join(', ')}»</label>}
      {observe && <label>Экспозиция каждого, с<input type="number" name="exposure" step="any" required defaultValue={example.duration_s}/></label>}
      <button>Добавить в каталог</button>
    </fieldset>
    {error && <p role="alert">{error}</p>}
  </form>;
}

function StateChoice({actions,id}:Props) {
  const {world,context}=actions;
  const requests=world!.data.observations.filter((r:any)=>r.target_id===id);
  const owners=(world!.data.model_bindings??[]).filter(binding=>requests.length && requests.every((r:any)=>
    r.instrument_ids?.includes(binding.component_id) || world!.data.mounts.some(m=>m.carrier_id===binding.component_id && r.instrument_ids?.includes(m.instrument_id))));
  const models=[...new Set(owners.map(b=>b.input_ref))];
  const queries=useQueries({queries:models.map(input=>({
    queryKey:['input-description',context!.projectId,context!.branchId,context!.revision,input,undefined,context!.readPaths],
    enabled:!!context!.project.items?.[input] && context!.readPaths.includes(''),
    queryFn:()=>request<Description>(branchUrl(context!.projectId,context!.branchId)+'/input-description?'+new URLSearchParams({revision:context!.revision,object_name:input})),
    staleTime:Infinity
  }))});
  const fields=owners.flatMap(binding=>{
    const description=queries[models.indexOf(binding.input_ref)]?.data?.objects.find(r=>r.id===binding.object_id);
    return Object.entries(description?.state_sources??{}).flatMap(([source,entry])=>
      Object.entries(entry.fields as Record<string,{title:string;unit:string}>).map(([field,row])=>({
        text:description!.title+' · '+row.title+', '+row.unit,value:JSON.stringify([binding.component_id,source,field,row.unit])})));
  });
  return <>
    <label>Поле модели<select required name="field" defaultValue=""><option value="">Выберите величину</option>
      {fields.map(r=><option key={r.value} value={r.value}>{r.text}</option>)}</select></label>
    {!fields.length && <small>{queries.some(q=>q.isLoading)?'Читаем поля модели…':'Для этих наблюдений нет доступных общих полей исполнителя.'}</small>}
    <label>Когда проверять<select name="phase"><option value="precondition">Для допуска к началу</option><option value="abort">Прервать прогноз при выполнении</option></select></label>
    <label>Сравнение<select name="operator">{['>=','>','<=','<','==','!='].map(op=><option key={op}>{op}</option>)}</select></label>
    <label>Порог в единицах поля<input type="number" step="any" name="value" required/></label>
    <small>Угловой запас показывает, сколько градусов осталось до предела ориентации с учётом защитного интервала. Проверка идёт по отсчётам модели.</small>
  </>;
}

export function Conditions({actions,id}:Props) {
  const [kind,setKind]=useState('window'),[error,setError]=useState('');
  const {world,context}=actions;
  if(!world || !context)return null;
  const links=sourceLinks(world).filter(link=>link.source===id);
  const requests=world.data.observations.filter((row:any)=>row.target_id===id);
  const goalIds=requests.map((row:any)=>row.id);
  let number=1;
  const occupied=new Set([...world.data.constraints??[],...world.data.state_conditions??[],...sourceLinks(world)].map(r=>r.name));
  while(occupied.has(id+'-'+number))number++;
  const conditions=[...world.data.constraints??[],...world.data.state_conditions??[]];
  const curve=readCurve(world,id);
  const applicable=conditions.filter(rule=>{
    if(rule.name===curve?.name)return false;
    const expr=rule.expression, ids=rule.goal_ids??expr.goal_ids??(expr.kind==='precedence'?[expr.before,expr.after]:goalIds);
    return ids.some((key:string)=>goalIds.includes(key));
  });
  const dormant=links.flatMap(l=>l.inactive && l.name!==curve?.name?[l.inactive]:[]);
  return <>
    <CurveEditor actions={actions} id={id}/>
    <details className="source-form"><summary>Условия наблюдения ({applicable.length+dormant.length})</summary>
      <p>Источник «{id}». Наблюдений — {requests.length}. {kind==='order'?'Порядок задаётся для пары.':'Новое условие применяется ко всем наблюдениям источника.'}</p>
      {[...applicable,...dormant].map(rule=><div className="source-rule" key={rule.name}>
        <strong>{rule.name}</strong> · {rule.kind==='soft'?'Предпочтительно':rule.phase==='abort'?'Прервать прогноз':'Обязательно'}
        <small>{rule.expression.source ?? (rule.expression.kind==='precedence'?'Сначала '+rule.expression.before+', затем '+rule.expression.after+', перерыв от '+(rule.expression.min_gap_s??0)+' с'+(rule.expression.max_gap_s!=null?' до '+rule.expression.max_gap_s+' с':''):
          [links.find(l=>l.name===rule.name)?.fieldTitle??rule.expression.field,rule.expression.operator,rule.expression.value,rule.expression.unit].join(' '))}</small>
        {links.some(l=>l.name===rule.name) && <button disabled={!actions.editable} onClick={()=>actions.update(removeSourceRule(world,rule.name))}>Снять условие</button>}
      </div>)}
      <form onSubmit={event=>{
        event.preventDefault();
        const form=new FormData(event.currentTarget);
        try {
          const name=String(form.get('name')).trim();
          let rule,fieldTitle;
          if(kind==='order'){
            const max=form.get('max_gap');
            const soft=!!form.get('soft');
            rule={name,kind:soft?'soft':'hard',units:{min_gap_s:'s',max_gap_s:'s',...(soft?{suitability:'1'}:{})},
              expression:{kind:'precedence',before:form.get('before'),after:form.get('after'),min_gap_s:numeric(form,'min_gap'),
                ...(max?{max_gap_s:Number(max)}:{}),...(soft?{unsatisfied_suitability:numeric(form,'order_weight')}:{})}};
          }else if(kind==='state'){
            fieldTitle=event.currentTarget.querySelector<HTMLSelectElement>('select[name=field]')?.selectedOptions[0]?.textContent?.split(', ').slice(0,-1).join(', ');
            const [component_id,state_source,field,unit]=JSON.parse(String(form.get('field')));
            rule={name,component_id,state_source,phase:form.get('phase'),expression:{kind:'threshold',field,unit,operator:form.get('operator'),value:numeric(form,'value')}};
          }else{
            const soft=kind==='early'||kind==='prefer'||kind==='score';
            const begin=numeric(form,'start'),end=numeric(form,'end');
            if((kind==='window'||kind==='prefer') && (!(begin<end) || (!soft && requests.some((row:any)=>row.duration_s>end-begin))))
              throw Error(diagnosticText('2185_UI_WINDOW_ORDER: Конец окна должен быть позже начала. Проверьте длительность экспозиции.'));
            const source=kind==='early'?'1 / (1 + start / '+world.data.horizon_s+')':kind==='formula'||kind==='score'?String(form.get('source')):
              'start >= '+begin+' and start + duration <= '+end;
            rule={name,kind:soft?'soft':'hard',units:{start:'s',duration:'s',...(soft?{suitability:'1'}:{})},
              expression:{kind:kind==='early'||kind==='score'?'suitability':'formula',source,...(kind==='prefer'?{unsatisfied_suitability:numeric(form,'penalty')}:{})}};
          }
          actions.update(addSourceRule(world,id,kind==='state'?'state_conditions':'constraints',rule,fieldTitle));
          setError('');
        }catch(reason){setError(errorText(reason));}
      }}>
        <fieldset disabled={!actions.editable}><legend>Новое условие</legend>
          <label>Тип условия<select value={kind} onChange={e=>setKind(e.target.value)}>
            <option value="window">Только в заданном окне</option><option value="prefer">Предпочтительное окно</option>
            <option value="early">Чем раньше, тем лучше</option><option value="state">По состоянию прибора или носителя</option>
            {requests.length>0 && world.data.observations.length>1 && <option value="order">После другого наблюдения</option>}
            <option value="formula">Обязательная формула времени</option><option value="score">Плавное предпочтение</option>
          </select></label>
          {(kind==='window'||kind==='prefer') && <>
            <label>Начало окна, с<input type="number" step="any" name="start" min={0} defaultValue={0} required/></label>
            <label>Конец окна, с<input type="number" step="any" name="end" max={world.data.horizon_s} defaultValue={world.data.horizon_s} required/></label>
            <small>Время от начала опыта, вся экспозиция внутри окна.</small>
            {kind==='prefer' && <label>Пригодность вне окна<input type="number" step="any" name="penalty" min={0.000001} max={0.999999} required defaultValue={0.5}/></label>}
          </>}
          {kind==='order' && <>
            <label>Сначала<select name="before" required>{world.data.observations.map((r:any)=><option key={r.id}>{r.id}</option>)}</select></label>
            <label>Затем<select name="after" defaultValue={requests.at(-1)?.id} required>{requests.map((r:any)=><option key={r.id}>{r.id}</option>)}</select></label>
            <label>Минимальный перерыв, с<input type="number" step="any" name="min_gap" min={0} defaultValue={0} required/></label>
            <label>Максимальный перерыв, с<input type="number" step="any" name="max_gap" min={0}/></label>
            <label className="sky-check"><input type="checkbox" name="soft"/>Допустить нарушение порядка</label>
            <label>Пригодность при нарушении<input type="number" step="any" name="order_weight" min={0.000001} max={0.999999} required defaultValue={0.5}/></label>
          </>}
          {kind==='state' && <StateChoice actions={actions} id={id}/>}
          {(kind==='formula'||kind==='score') && <label>Формула (start и duration в секундах)<input name="source" placeholder={kind==='score'?'1 / (1 + start / 60)':'start >= 30'} required/></label>}
          <label>Имя условия<input name="name" key={number} defaultValue={id+'-'+number} required/></label>
          <button>Добавить условие</button>
        </fieldset>
      </form>
    </details>
    <details className="source-form"><summary>Добавить наблюдение</summary>
      <form onSubmit={event=>{
        event.preventDefault();
        const form=new FormData(event.currentTarget);
        try {
          const draft=structuredClone(world);
          let n=1;
          const names=new Set([...world.data.observations,...world.data.transfers??[]].map(row=>row.id));
          while(names.has('observe-'+id+'-'+n))n++;
          addObservation(draft,context.project.items??{},id,String(form.get('template')),numeric(form,'exposure'),'observe-'+id+'-'+n);
          actions.update(draft);setError('');
        }catch(reason){setError(errorText(reason));}
      }}><fieldset disabled={!actions.editable}>
        <label>Приборы как у задания<select required name="template">{world.data.observations.map((r:any)=><option key={r.id} value={r.id}>{r.id} · {r.instrument_ids.join(', ')}</option>)}</select></label>
        <label>Экспозиция, с<input name="exposure" type="number" min={0} step="any" defaultValue={world.data.observations[0]?.duration_s} required/></label>
        <button>Добавить задание</button>
      </fieldset></form>
    </details>
    {error && <p role="alert">{error}</p>}
  </>;
}
