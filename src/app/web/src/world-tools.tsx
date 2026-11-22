import { useState } from 'react';
import ContractForm from './contract-forms.tsx';
import type { DomainContext } from './domain-fields.tsx';
import type { Entity } from './api.ts';
import type { World, WorldSelection } from './world.ts';
import { instrumentBinding, worldScienceProfile } from './world.ts';
import { inputContract } from './input-contracts.ts';
import { readableName } from './presentation.ts';
import { twinConnection } from './twin-connection.ts';
import TwinConnectionHelp from './twin-connection-view.tsx';
import PreparedOrigin from './prepared-origin.tsx';
import SourceCollection from './source-collection.tsx';

export type WorldActions = { world: World | null; selection: WorldSelection | null; context?: DomainContext; editable: boolean;
  dirty: boolean; start: () => void; open: (entity: Entity) => void; update: (world: World) => void; select: (selection: WorldSelection) => void;
  addComponent: (kind: string, roles: string[], title: string) => void; showModel: (name: string) => void;
  save: () => Promise<void>; addWorkflow: () => void; copyModel: (entity: Entity) => void; removeComponent: (id: string) => void;
  connect: (source: string, target: string, kind: string) => void };

const kinds = [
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
  return <details className="world-connections"><summary>Подключения L2 и L3</summary>
    {carriers.map(carrier=><section key={carrier.id}><h4>{readableName(carrier.title ?? carrier.id,'Носитель')}</h4>
      {bindings.filter(row=>row.component_id===carrier.id).length===0 && <p>Модель не подключена.</p>}
      {bindings.map((row,i)=>{
        if(row.component_id!==carrier.id) return null;
        const input=context.project.items?.[row.input_ref], scene=input?.scenario as Record<string,any>|undefined;
        const link=twinConnection(scene,context.catalogue,row.object_id);
        return <div key={i}><p>Вход · {readableName(row.input_ref,'Не выбран')} · {readableName(row.object_id,'Объект не выбран')}</p>
          <p>Исполнение L3 · {link.model}</p><p>{link.oracle}</p>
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
  return <section className="world-palette">
    <h2>Мир и физические модели</h2>
    <label htmlFor="world-open">Сохранённый состав</label><select id="world-open" value="" onChange={event => { const item = worlds.find(item => item.name === event.target.value); if (item) actions.open(item as Entity); }}>
      <option value="">Открыть состав проекта</option>{worlds.map(item => <option key={item.name}>{item.name}</option>)}
    </select>
    <button disabled={!actions.editable} onClick={actions.start}>Создать мир</button>
    {actions.world && <>
      <p>{actions.world.name || 'Новый состав'} · {actions.dirty ? 'черновик' : 'сохранённая версия'}</p>
      <ConnectedModels actions={actions}/><div className="world-component-menu">{kinds.map(item => <button key={item.kind} disabled={!actions.editable}
        onClick={() => actions.addComponent(item.kind, item.roles, item.title)}>+ {item.title}</button>)}</div>
      <label htmlFor="world-model">Вход внешнего цифрового двойника</label><select id="world-model" value={model} onChange={event => setModel(event.target.value)}>
        <option value="">Выберите вход модели</option>{models.map(item => <option key={String(item.value)} value={String(item.value)}>{item.label}</option>)}
      </select>
      <button disabled={!model} onClick={() => actions.showModel(model)}>Показать модель на доске</button>
      <details><summary>Связать объекты</summary>
        <label htmlFor="world-relation">Вид связи</label><select id="world-relation" value={relation} onChange={event => setRelation(event.target.value)}>
          <option value="mount">Прибор установлен на носителе</option><option value="link-out">Передатчик → приёмник</option>
        </select>
        <label htmlFor="world-source">Начало связи</label><select id="world-source" value={source} onChange={event => setSource(event.target.value)}><option value="">Выберите объект</option>
          {actions.world.data.components.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>
        <label htmlFor="world-target">Конец связи</label><select id="world-target" value={target} onChange={event => setTarget(event.target.value)}><option value="">Выберите объект</option>
          {actions.world.data.components.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>
        <button disabled={!actions.editable || !source || !target} onClick={() => actions.connect('component:' + source, 'component:' + target, relation)}>Создать связь</button>
      </details>
      <button onClick={() => actions.select({ section: 'system', id: 'world' })}>Программа и общие настройки мира</button>
      <button disabled={!actions.editable || !actions.dirty} onClick={() => void actions.save()}>Сохранить мир</button>
      <button disabled={!actions.editable || actions.dirty} onClick={actions.addWorkflow}>Добавить цепочку L2 → L3</button>
      <p className="subtle">Новые объекты не получают выдуманной физики. Привяжите их к объектам подготовленных моделей; геометрию размещения задайте явно.</p>
    </>}
  </section>;
}

export function WorldInspector({ actions }: { actions: WorldActions }) {
  const { world, selection, context } = actions;
  if (!world || !selection || !context) return <section className="panel-content"><p>Выберите объект или связь мира на доске.</p></section>;
  if(selection.section==='science_profile'){
    const profile=worldScienceProfile(world,context.project.items ?? {});
    if(!profile || profile.input.name!==selection.id)return <p>Профиль измерений недоступен в этой версии мира.</p>;
    return <section className="panel-content"><h2>{profile.eop?'Межстанционные задержки':'Профиль наблюдений'}</h2>
      <p>{profile.eop?'Каждая пара приёмников совместного скана даёт одну задержку в секундах.':'Модель использует исполненные наблюдения этой программы.'}</p>
      <p>Участники · {profile.instruments.map(c=>c.title).join(', ')}</p>
      <dl><dt>Синтез измерений · synthesize</dt><dd>{profile.observation}</dd>
        {profile.eop && <><dt>Расчёт задержек</dt><dd>{profile.delayEngine==='ariadna'?'ARIADNA':profile.delayEngine ?? 'Не задан'}</dd></>}
        <dt>Оценивание · infer</dt><dd>{profile.science ?? 'Не задано'}</dd></dl>
      {profile.eop && profile.science==='fisher' && <p>По базовым задержкам оцениваются поправки xp, yp (рад) и UT1 (с) вместе с параметрами часов и атмосферы. В результате доступны оценка, ранг данных и неопределённости.</p>}
      <button disabled={!actions.editable} onClick={()=>actions.copyModel(profile.input)}>Новая версия физического входа</button>
    </section>;
  }
  if (selection.section === 'instrument_model') {
    const bound = instrumentBinding(world, selection.id, context.project.items ?? {});
    return <section className="panel-content"><h2>Модель измерения прибора</h2>
      <p>{bound?.definition.title ?? selection.id}</p><p>{bound?.model?.observation ?? 'Модель не задана или недоступна'}</p>
      {bound && <p>Прибор: <code>{bound.id}</code> · Вход: <code>{bound.input.name}</code></p>}
      {bound?.model?.science && <p>Обработка: {bound.model.science}</p>}
      <p>Измерения использует отдельная операция «Получить измерения выбранного прибора». История движения носителя сохраняется общей.</p>
      <button disabled={!actions.editable || !bound?.input} onClick={() => bound && actions.copyModel(bound.input)}>Новая версия входа с параметрами прибора</button>
    </section>;
  }
  if (selection.section === 'ground_drive') {
    const input=context.project.items?.[selection.id], scene=input?.scenario as Record<string,any>|undefined;
    const stations=scene?.config?.ground_drive?.engine==='antenna' ? scene.config.stations ?? [] : [];
    return <section className="panel-content"><h2>Привод наземных антенн</h2>
      {stations.map((station:Record<string,any>)=><section key={station.station_id}><h3>{station.name ?? station.station_id}</h3>
        <p>Предел по азимуту · {station.max_az_speed_deg_s} °/с</p><p>Предел по высоте · {station.max_el_speed_deg_s} °/с</p>
        <p>Успокоение · {station.settle_s} с</p>
      </section>)}
      <p>Скорости во время движения доступны в календаре завершённого задания.</p>
      <button disabled={!actions.editable || !input} onClick={()=>input && actions.copyModel(input)}>Новая версия физического входа</button>
    </section>;
  }
  if (selection.section === 'model') {
    const model = context.project.items?.[selection.id];
    return <section className="panel-content"><h2>{selection.id}</h2><p>Сохранённый вход внешнего цифрового двойника.</p>
      <TwinConnectionHelp scene={model?.scenario as Record<string, any> | undefined} catalogue={context.catalogue} />
      <PreparedOrigin context={context} name={selection.id} />
      <button disabled={!actions.editable || !model} onClick={() => actions.copyModel(model as Entity)}>Новая версия модели</button>
      <p>Перетащите выход модели на вход физического объекта, затем выберите его object_id. Один вход может описывать несколько объектов.</p>
    </section>;
  }
  if (selection.section === 'system') return <section className="panel-content"><ConnectedModels actions={actions}/><h2>Состав и программа мира</h2>
    <PreparedOrigin context={context} name={world.name} />
    <ContractForm id="input:experiment_system" descriptor={context.forms['input:experiment_system']} data={world} disabled={!actions.editable}
      context={context} onChange={value => actions.update(value as World)} onSubmit={() => void actions.save()} submitLabel="Сохранить мир" />
  </section>;
  const section = ({ component: 'components', mount: 'mounts', connection: 'connections', binding: 'model_bindings' } as Record<string, string>)[selection.section];
  const rows = section ? world.data[section] ?? [] : [];
  const index = ['component', 'connection'].includes(selection.section) ? rows.findIndex((item: any) => item.id === selection.id) : Number(selection.id);
  const value = rows[index];
  if (!section || !value) return <section className="panel-content"><p>Выбранный элемент изменился. Выберите его на доске снова.</p></section>;
  const descriptor = context.forms['part:experiment_system:' + section];
  const update = (next: Record<string, unknown>) => { const changed = structuredClone(world); changed.data[section][index] = next; actions.update(changed); };
  const bindingIndex = selection.section === 'component' ? (world.data.model_bindings ?? []).findIndex(item => item.component_id === value.id) : -1;
  return <section className="panel-content"><h2>{value.title ?? descriptor.title}</h2>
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
    <p className="subtle">Изменение на доске создаёт черновик новой версии; планирование и физическое исполнение запускаются через очередь.</p>
  </section>;
}
