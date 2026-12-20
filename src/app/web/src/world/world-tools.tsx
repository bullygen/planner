import ExperimentFields from '../forms/experiment-fields.tsx';
import { useState } from 'react';
import WorldFiles from './world-files.tsx';
import {ConnectedFields} from '../forms/blocks/model-fields.tsx';
import type {ApplyPhysical} from './world-source.tsx';
import ContractForm from '../forms/contract-forms.tsx';
import type { DomainContext } from '../forms/domain-fields.tsx';
import type { Entity } from '../api.ts';
import { compatibleTargets, connectionSources, modelFormFor } from './world-composition.ts';
import type { Component, World, WorldSelection } from './world.ts';
import { instrumentBinding, receiverMode, soapSurfaces, worldScienceProfile } from './world.ts';
import { inputContract } from '../forms/input-contracts.ts';
import { diagnosticText, readableName } from '../presentation.ts';
import { twinConnection } from './twin-connection.ts';
import TwinConnectionHelp from './twin-connection-view.tsx';
import PreparedOrigin from '../forms/prepared-origin.tsx';
import SourceCollection from '../workspace/source-collection.tsx';

export type WorldActions = { highlight?:(ids:string[])=>void; highlighted?:string[]; previewModel:(input:Entity|undefined)=>void; world: World | null; selection: WorldSelection | null; context?: DomainContext; editable: boolean;privatePreview?:boolean;
  labelFor:(name:unknown,fallback?:string)=>string;
  openGoals: () => void;
  dirty: boolean; start: () => void; open: (entity: Entity) => void; update: (world: World) => void; applyPhysical: ApplyPhysical; select: (selection: WorldSelection) => void;
  addComponent: (kind: string, roles: string[], title: string, position?: {x:number;y:number}) => void; showModel: (name: string) => void;
  save: () => Promise<void>; addWorkflow: () => void; copyModel: (entity: Entity) => void; removeComponent: (id: string) => void;
  prepareModel: (component:Component) => void; connect: (source: string, target: string, kind: string) => void };

export const componentKinds = [
  { kind: 'spacecraft', roles: ['carrier'], title: 'Космический аппарат' },
  { kind: 'instrument', roles: ['instrument'], title: 'Прибор / сенсор' },
  { kind: 'antenna', roles: ['carrier'], title: 'Антенна' },
  { kind: 'sky_source', roles: ['target'], title: 'Источник / цель' },
  { kind: 'transmitter', roles: ['transmitter'], title: 'Передатчик' },
  { kind: 'receiver', roles: ['receiver'], title: 'Приёмник' },
  { kind: 'processor', roles: ['processor'], title: 'Обработчик' },
];

function ConnectedModels({actions}:{actions:WorldActions}){
  const {world,context}=actions;
  if(!world || !context) return null;
  const bindings=world.data.model_bindings ?? [];
  const carriers=world.data.components.filter(c=>c.roles?.includes('carrier'));
  return <details className="world-connections"><summary>Модели планирования и движения</summary>
    {carriers.map(carrier=><section key={carrier.id}><h4>{readableName(carrier.title ?? carrier.id,'Носитель')}</h4>
      {bindings.filter(row=>row.component_id===carrier.id).length===0 && <p>Модель не подключена.</p>}
      {bindings.map((row,i)=>{
        if(row.component_id!==carrier.id) return null;
        const input=context.project.items?.[row.input_ref], scene=input?.snapshot as Record<string,any>|undefined;
        const link=twinConnection(scene,context.catalogue,row.object_id);
        return <div key={i}><p>Вход, {actions.labelFor(row.input_ref,'Не выбран')}, {readableName(row.object_id,'Объект не выбран')}</p>
          <p>Исполнение L3. {link.model}</p><p>{link.oracle}</p>
          <button onClick={()=>actions.select({section:'binding',id:String(i)})}>Настроить привязку</button></div>;
      })}</section>)}
    {new Set(bindings.map(row=>row.input_ref).filter(Boolean)).size>1 && <p>При компиляции совместной программы общий планировщик проверяет предложенное расписание через составной L3. Строки выше описывают также источник длительностей для собственного планировщика каждого входа. Фактические вызовы зависят от запущенной программы.</p>}
  </details>;
}

export function WorldPalette({ actions }: { actions: WorldActions }) {
  const [model, setModel] = useState('');
  const [relation, setRelation] = useState('mount');
  const [source, setSource] = useState(''), [target, setTarget] = useState('');
  const worlds = Object.values(actions.context?.project.items ?? {}).filter(item => item.format_id === 'experiment-system-1.0');
  const models = actions.context ? inputContract.projectInputs(actions.context.project, actions.context.catalogue) : [];
  const selected = actions.world?.data.components.find(c=>actions.selection?.section==='component' && c.id===actions.selection.id);
  const form = selected && modelFormFor(selected);
  const targets = actions.world ? compatibleTargets(actions.world,source,relation) : [];
  return <section className="world-palette">
    <h2>Мир и физические модели</h2>
    <label htmlFor="world-open">Мир проекта</label><select id="world-open" value="" onChange={event => { const item = worlds.find(item => item.name === event.target.value); if (item) actions.open(item as Entity); }}>
      <option value="">Выберите мир</option>{worlds.map(item => <option value={item.name} key={item.name}>{actions.labelFor(item.name,'Мир')}</option>)}
    </select>
    <button disabled={!actions.editable || !actions.context?.forms['input:experiment_system']} onClick={actions.start}>Создать мир</button>
    {actions.world && <>
      <WorldFiles actions={actions}/>
      <p>{actions.labelFor(actions.world.name,'Новый состав')}, {actions.dirty ? 'черновик' : 'сохранено'}</p>
      <ConnectedModels actions={actions}/><div className="world-component-menu">{componentKinds.map(item => <button key={item.kind} disabled={!actions.editable}
        draggable={actions.editable} onDragStart={event=>event.dataTransfer.setData('application/x-aps-component', item.kind)}
        onClick={() => actions.addComponent(item.kind, item.roles, item.title)}>+ {item.title}</button>)}</div>
      {models.length>1 && <><label htmlFor="world-model">Модель аппарата или антенны</label><select id="world-model" value={model} onChange={event => setModel(event.target.value)}>
        <option value="">Выберите модель</option>{models.map(item => <option key={String(item.value)} value={String(item.value)}>{item.label}</option>)}
      </select></>}
      {selected && form && actions.context?.forms[form] && <button disabled={!actions.editable} onClick={()=>actions.prepareModel(selected)}>Подготовить вход модели для «{selected.title}»</button>}
      {!!models.length && <button disabled={models.length>1 && !models.some(row=>row.value===model)}
        onClick={() => actions.showModel(models.length===1 ? String(models[0].value) : model)}>Показать модель на доске</button>}
      <details><summary>Связать объекты</summary>
        <label htmlFor="world-relation">Вид связи</label><select id="world-relation" value={relation} onChange={event => {setRelation(event.target.value); setSource(''); setTarget('');}}>
          <option value="mount">Прибор установлен на носителе</option><option value="link-out">Передача от передатчика к приёмнику</option>
        </select>
        <label htmlFor="world-source">Начало связи</label><select id="world-source" value={source} onChange={event => {setSource(event.target.value); setTarget('');}}><option value="">Выберите объект</option>
          {connectionSources(actions.world,relation).map(item => <option key={item.id} value={item.id}>{readableName(item.title,'Объект')}</option>)}
        </select>
        <label htmlFor="world-target">Конец связи</label><select id="world-target" value={target} onChange={event => setTarget(event.target.value)}><option value="">Выберите объект</option>
          {targets.map(item => <option key={item.id} value={item.id}>{readableName(item.title,'Объект')}</option>)}
        </select>
        <button disabled={!actions.editable || !source || !targets.some(row=>row.id===target)} onClick={() => actions.connect('component:' + source, 'component:' + target, relation)}>Создать связь</button>
      </details>
      <button onClick={() => actions.select({ section: 'system', id: 'world' })}>Время, наблюдения и ограничения</button>
      <button disabled={!actions.editable} onClick={actions.addWorkflow}>Добавить планирование и исполнение</button>

    </>}
  </section>;
}

function SurfaceInspector({model}:{model?:Entity}){
  const surfaces=soapSurfaces(model);
  const [key,setKey]=useState('');
  const surface=surfaces.find(s=>s.key===key) ?? surfaces[0];
  if(!surface)return null;
  const row=surface.row;
  const value=(v:unknown)=>typeof v==='number' && Number.isFinite(v) ? String(v) : '—';
  const vector=(v:unknown)=>Array.isArray(v) && v.length===3 ? v.map(value).join(', ') : '—';
  return <section aria-label="Геометрия SOAP"><h3>Геометрия SOAP</h3>
    <label>Поверхность<select value={surface.key} onChange={e=>setKey(e.target.value)}>
      {surfaces.map(s=><option key={s.key} value={s.key}>{s.label}</option>)}</select></label>
    <dl><dt>Центр в осях корпуса, м</dt><dd>{vector(row.position)}</dd>
      <dt>Нормаль в осях корпуса</dt><dd>{vector(row.normal)}</dd>
      <dt>Площадь, м²</dt><dd>{value(row.area)}</dd><dt>Доля отражения</dt><dd>{value(row.reflectivity)}</dd>
      <dt>Зеркальная доля отражённого света</dt><dd>{value(row.specularity)}</dd></dl>
  </section>;
}

function ReceiverSettings({actions, editor}: {actions: WorldActions; editor: NonNullable<ReturnType<typeof receiverMode>>}) {
  const {modes, scans, parameters, hasOn, hasReference} = editor;
  const [mode,setMode] = useState<string>(editor.mode);
  const [on,setOn] = useState<string[]>(Array.isArray(parameters.on) ? parameters.on : []);
  const [reference,setReference] = useState<string>(parameters.reference ?? '');
  const [saving,setSaving] = useState(false);
  const [error,setError] = useState('');
  const revision = actions.context?.revision;
  async function apply() {
    if (!actions.world || !revision || saving) return;
    setSaving(true);
    setError('');
    try {
      const input = editor.apply(mode, on, reference);
      await actions.applyPhysical({world:actions.world, models:{[input.name]:input}}, revision);
    } catch (reason) { setError(String(reason)); }
    finally { setSaving(false); }
  }
  return <fieldset disabled={!actions.editable || actions.privatePreview || saving}><legend>Измерение</legend>
    <label>Режим работы{modes.length ? <select value={mode} onChange={event=>setMode(event.target.value)}>
      {!modes.some(item=>item.value===mode) && <option value={mode}>Выберите режим</option>}
      {modes.map(item=><option key={item.value} value={item.value}>{item.title}</option>)}
    </select> : <input defaultValue={readableName(editor.mode,'')} onChange={event=>setMode(event.target.value)}/>}</label>
    {hasOn && <fieldset className="receiver-scans"><legend>Рабочие экспозиции</legend>
      {scans.map(scan=><label key={scan.value}><input type="checkbox" checked={on.includes(scan.value)}
        disabled={reference===scan.value} onChange={event=>setOn(event.target.checked ?
          [...on,scan.value] : on.filter(id=>id!==scan.value))}/>{scan.title}</label>)}
      {on.some(id=>!scans.some(scan=>scan.value===id)) && <button type="button"
        onClick={()=>setOn(on.filter(id=>scans.some(scan=>scan.value===id)))}>Убрать недоступные экспозиции</button>}
    </fieldset>}
    {hasReference && <label>Опорная экспозиция<select value={reference} onChange={event=>setReference(event.target.value)}>
      <option value="">Без опоры</option>
      {reference && !scans.some(scan=>scan.value===reference) && <option value={reference} disabled>Опора недоступна</option>}
      {scans.map(scan=><option key={scan.value} value={scan.value} disabled={on.includes(scan.value)}>{scan.title}</option>)}
    </select></label>}
    {(hasOn || hasReference) && !scans.length && <p>Добавьте наблюдения с этим прибором в программу.</p>}
    <button type="button" onClick={()=>void apply()}>Применить режим</button>
    {error && <p role="alert">{readableName(error,'Проверьте параметры прибора.')}</p>}
  </fieldset>;
}

export function WorldInspector({ actions }: { actions: WorldActions }) {
  const { world, selection, context } = actions;
  if (!world || !selection || !context) return <section className="panel-content"><p>Выберите объект или связь мира на доске.</p></section>;
  if(selection.section==='science_profile'){
    const profile=worldScienceProfile(world,context.project.items ?? {},context.catalogue.engines);
    if(!profile || profile.input.name!==selection.id)return <p>Для этого мира профиль измерений недоступен.</p>;
    return <section className="panel-content"><h2>{profile.model?.title ?? profile.observation}</h2>
      <p>{profile.model?.description ?? 'Модель использует исполненные наблюдения этой программы.'}</p>
      <p>Участники, {profile.instruments.map(c=>c.title).join(', ')}</p>
      <dl><dt>Синтез измерений, synthesize</dt><dd>{profile.observation}</dd>
        {profile.model?.provider_label && <><dt>{profile.model.provider_label}</dt><dd>{profile.provider ?? 'Не задан'}</dd></>}
        <dt>Оценивание, infer</dt><dd>{profile.science ?? 'Не задано'}</dd></dl>
      {profile.estimate?.description && <p>{profile.estimate.description}</p>}
      <ConnectedFields actions={actions} input={profile.input}/>
      <WorldFiles actions={actions} owner={profile.input.name}/>
      <button disabled={!actions.editable} onClick={()=>profile.input===world ? actions.select({section:'system',id:'world'}) : actions.copyModel(profile.input)}>{profile.input===world ? 'Настройки совместной модели' : 'Изменить параметры модели'}</button>
    </section>;
  }
  if (selection.section === 'instrument_model') {
    const bound = instrumentBinding(world, selection.id, context.project.items ?? {});
    const observation = bound?.model?.observation;
    const editor = bound && receiverMode(world,selection.id,bound,context.forms['engine:observation:'+observation]?.schema);
    return <section className="panel-content"><h2>Модель измерения прибора</h2>
      <p>{readableName(bound?.definition.title,'Прибор')}</p><p>{readableName(observation,observation ? 'Модель измерения' : 'Модель не задана или недоступна')}</p>
      {bound && <p>Физический вход «{actions.labelFor(bound.input.name,'Модель')}»</p>}
      {bound?.model?.science && <p>Обработка «{readableName(bound.model.science,'Модель обработки')}»</p>}
      {editor && <ReceiverSettings key={JSON.stringify([selection.id,context.revision,editor.parameters])} actions={actions} editor={editor}/>}
      {bound && <ConnectedFields actions={actions} input={bound.input} objectId={'instrument:'+bound.id}/>}
      <p>Измерения использует отдельная операция «Получить измерения выбранного прибора». История движения носителя сохраняется общей.</p>
      <button disabled={!actions.editable || !bound?.input} onClick={() => bound && actions.copyModel(bound.input)}>Изменить параметры прибора</button>
    </section>;
  }
  if (selection.section === 'ground_drive') {
    const input=context.project.items?.[selection.id], scene=input?.snapshot as Record<string,any>|undefined;
    const stations=scene?.config?.ground_drive?.engine==='antenna' ? scene.config.stations ?? [] : [];
    return <section className="panel-content"><h2>Привод наземных антенн</h2>
      {stations.map((station:Record<string,any>)=><section key={station.station_id}><h3>{station.name ?? station.station_id}</h3>
        <p>Предел по азимуту, {station.max_az_speed_deg_s} °/с</p><p>Предел по высоте, {station.max_el_speed_deg_s} °/с</p>
        <p>Успокоение, {station.settle_s} с</p>
      </section>)}
      <ConnectedFields actions={actions} input={input}/>
      <p>Скорости во время движения доступны в календаре завершённого задания.</p>
      <button disabled={!actions.editable || !input} onClick={()=>input && actions.copyModel(input)}>Изменить параметры модели</button>
    </section>;
  }
  if (selection.section === 'model') {
    const model = context.project.items?.[selection.id];
    const description = (model?.snapshot as Record<string,any> | undefined)?.config?.description;
    return <section className="panel-content"><h2>{actions.labelFor(selection.id,'Модель')}</h2><p>{actions.privatePreview?'Параметры из открытого файла IDE.':'Параметры модели из проекта.'}</p>
      <TwinConnectionHelp scene={model?.snapshot as Record<string, any> | undefined} catalogue={context.catalogue} />
      {typeof description==='string' && <p>{description==='SOAP integration sandbox; не flight acceptance и не годовая программа'
        ? 'Учебный пример SOAP. Результаты не подтверждают готовность к полёту и не заменяют годовую программу наблюдений.'
        : description}</p>}
      <SurfaceInspector key={selection.id} model={model}/>
      {model?.type==='ExperimentIntent' && !world.data.model_bindings?.some(row=>row.input_ref===model.name)
        ? <details><summary>Численные параметры модели</summary><ExperimentFields data={model} disabled onChange={()=>{}}/></details>
        : <ConnectedFields actions={actions} input={model}/>}
      <WorldFiles actions={actions} owner={selection.id}/>
      <PreparedOrigin context={context} name={selection.id} />
      <button disabled={!actions.editable || !model} onClick={() => actions.copyModel(model as Entity)}>Изменить модель</button>
      <p>Перетащите выход модели на вход физического объекта, затем выберите соответствующий объект модели. Один вход может описывать несколько объектов.</p>
    </section>;
  }
  if (selection.section === 'system') return <section className="panel-content"><ConnectedModels actions={actions}/><h2>Состав и программа мира</h2>
    <PreparedOrigin context={context} name={world.name} />
    <ContractForm id="input:experiment_system" tagName="div" descriptor={context.forms['input:experiment_system']} data={world} disabled={!actions.editable}
      context={context} onChange={value => actions.update(value as World)} onSubmit={() => void actions.save()} submitLabel="Сохранить мир" />
  </section>;
  const section = ({ component: 'components', mount: 'mounts', connection: 'connections', binding: 'model_bindings' } as Record<string, string>)[selection.section];
  const rows = section ? world.data[section] ?? [] : [];
  const index = ['component', 'connection'].includes(selection.section) ? rows.findIndex((item: any) => item.id === selection.id) : Number(selection.id);
  const value = rows[index];
  if (!section || !value) return <section className="panel-content"><p>{diagnosticText('2196_UI_WORLD_SELECTION_STALE: Выбранный элемент изменился. Выберите его на доске снова.')}</p></section>;
  const descriptor = context.forms['part:experiment_system:' + section];
  const update = (next: Record<string, unknown>) => { const changed = structuredClone(world); changed.data[section][index] = next; actions.update(changed); };
  const bindingIndex = selection.section === 'component' ? (world.data.model_bindings ?? []).findIndex(item => item.component_id === value.id) : -1;
  const binding=selection.section==='binding'?value:world.data.model_bindings?.[bindingIndex];
  const modelForm = selection.section==='component' ? modelFormFor(value) : undefined;
  const mounted = selection.section === 'mount' && world.data.components.find(c=>c.id===value.instrument_id);
  return <section className="panel-content"><h2>{mounted ? 'Крепление '+readableName(mounted.title,'прибора') : readableName(value.title??descriptor.title,'Объект')}</h2>
    {binding && <ConnectedFields actions={actions} input={context.project.items?.[binding.input_ref]} objectId={binding.object_id}/>}
    {modelForm && context.forms[modelForm] && <button disabled={!actions.editable} onClick={()=>actions.prepareModel(value)}>Подготовить вход модели для «{value.title}»</button>}
    {selection.section === 'connection' && <>
      <p>Передача записанных экспозиций от {world.data.components.find(c=>c.id===value.transmitter_id)?.title ?? value.transmitter_id} к {world.data.components.find(c=>c.id===value.receiver_id)?.title ?? value.receiver_id}.</p>
      <details open><summary>Контакты по этой линии</summary>
        {(world.data.transfers ?? []).filter((t:any)=>t.connection_id===value.id).map((t:any)=>
          <p key={t.id}><strong>{readableName(t.id,'Передача')}</strong>{t.window_s && <>, доступно {t.window_s.join('–')} с</>}<br/>
            Записи: {t.observation_ids?.join(', ') || 'не заданы'}{t.deadline_s!=null && <>, срок доставки {t.deadline_s} с</>}</p>)}
      </details>
    </>}
    {selection.section === 'component' && value.roles?.includes('instrument') && (world.data.observations ?? []).some((o:any)=>o.instrument_ids?.includes(value.id)) &&
      <details open><summary>Цели экспозиций</summary>
        {(world.data.observations ?? []).filter((o:any)=>o.instrument_ids?.includes(value.id)).map((o:any)=>
          <p key={o.id}><strong>{readableName(world.data.components.find(c=>c.id===o.target_id)?.title ?? o.target_id,'Цель')}</strong><br/>
            {readableName(o.id,'Наблюдение')}{o.window_s && <>, доступно {o.window_s.join('–')} с</>}, экспозиция {o.duration_s ?? '…'} с</p>)}
      </details>}
    <SourceCollection context={context} name={world.name} path={['data', section]} rowId={String(value.id ?? selection.id)}
      formId={'part:experiment_system:' + section} editable={actions.editable}>
      <ContractForm id={'part:experiment_system:' + section} idPrefix={'world_part_' + section + '_' + index} descriptor={descriptor}
      data={value} disabled={!actions.editable} context={context} onChange={update} readOnlyFields={selection.section === 'component' ? ['id'] : []}
      rootData={world} rootPath={['data', section, index]} onRootChange={actions.update} />
    </SourceCollection>
    {selection.section === 'component' && <button disabled={!actions.editable} onClick={() => {
      if (bindingIndex >= 0) actions.select({ section: 'binding', id: String(bindingIndex) });
      else { const changed = structuredClone(world); changed.data.model_bindings ??= [];
        changed.data.model_bindings.push({ component_id: value.id, input_ref: '', object_id: '' });
        actions.update(changed); actions.select({ section: 'binding', id: String(changed.data.model_bindings.length - 1) }); }
    }}>{bindingIndex >= 0 ? 'Открыть привязку модели' : 'Привязать цифровой двойник'}</button>}
    {selection.section === 'component' && <button disabled={!actions.editable} onClick={() => actions.removeComponent(value.id)}>Удалить объект и его связи</button>}
    {selection.section !== 'component' && <button disabled={!actions.editable} onClick={() => {
      const changed = structuredClone(world); changed.data[section].splice(index, 1); actions.update(changed); actions.select({ section: 'system', id: 'world' });
    }}>Удалить выбранную связь</button>}
    <p className="subtle">Изменения на доске сохраняются в черновике. Планирование и исполнение проходят через очередь.</p>
  </section>;
}
