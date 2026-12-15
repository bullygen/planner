import X from 'lucide-react/icons/x';
import {MenuButton} from '../menu-button.tsx';
import Download from 'lucide-react/icons/download';
import ListChecks from 'lucide-react/icons/list-checks';
import PanelRightClose from 'lucide-react/icons/panel-right-close';
import Telescope from 'lucide-react/icons/telescope';
import {downloadText, readableName, shownJson} from '../presentation.ts';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { Entity } from '../api.ts';
import type { WorldActions } from './world-tools.tsx';
import { editWorldRow, filterGoals, goalRows, sourceRows } from './goals.ts';
import ContractForm from '../forms/contract-forms.tsx';
import SourceCollection from '../workspace/source-collection.tsx';

export default function GoalsTable({ entity, close, actions, labelFor=actions?.labelFor ?? readableName }: {
  entity: Entity; close: () => void; actions?: WorldActions; labelFor?:WorldActions['labelFor'] }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState(''), [kind, setKind] = useState(''), [page, setPage] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<'goals' | 'sources'>('goals');
  const [sourceQuery, setSourceQuery] = useState(''), [sourceId, setSourceId] = useState<string | null>(null);
  const [targetFilter, setTargetFilter] = useState<string | null>(null);
  const rows = useMemo(() => goalRows(entity), [entity]);
  const sources = useMemo(() => sourceRows(entity, rows), [entity, rows]);
  const bySource = useMemo(() => new Map(sources.map(source => [source.id, source])), [sources]);
  const matches = useMemo(() => filterGoals(rows, query, kind).filter(row => targetFilter === null || row.value.target_id === targetFilter), [rows, query, kind, targetFilter]);
  const sourceMatches = useMemo(() => sources.filter(source => [source.id, source.title, source.kind,
    ...source.bindings.flatMap(binding => [binding.input_ref,labelFor(binding.input_ref)])].join(' ').toLocaleLowerCase().includes(sourceQuery.trim().toLocaleLowerCase())), [sources, sourceQuery,labelFor]);
  const pages = Math.max(1, Math.ceil((tab === 'goals' ? matches.length : sourceMatches.length) / 50)), current = Math.min(page, pages - 1);
  const chosen = rows.find(row => row.key === selected);
  const chosenSource = sources.find(source => source.id === sourceId);
  function editRow(section:string,id:string,value:Record<string,unknown>) {
    const world=actions?.world, context=actions?.context, formId='part:experiment_system:'+section;
    const descriptor=context?.forms[formId];
    const index=world?.data[section]?.findIndex((row:{id:string})=>row.id===id) ?? -1;
    if (!world || !context || !descriptor || index<0) return <pre>{shownJson(value)}</pre>;
    const origin=(world.provenance as {derived_from?:{object_name:string}}|undefined)?.derived_from;
    const name=actions.dirty && origin ? origin.object_name : world.name;
    return <SourceCollection key={section+':'+id} context={context} name={name}
      path={['data',section]} rowId={id} formId={formId} editable={actions.editable}>
      <ContractForm id={formId} idPrefix={'goal_'+section+'_'+index} descriptor={descriptor} data={value}
        context={context} disabled={!actions.editable} readOnlyFields={['id']}
        rootData={world} rootPath={['data',section,index]} onRootChange={actions.update}
        onChange={next=>actions.update(editWorldRow(world,section,id,next))}/>
    </SourceCollection>;
  }
  useEffect(() => {
    dialog.current?.showModal();
    return () => dialog.current?.close();
  }, []);
  function download() {
    const data = tab === 'goals' ? { source: entity.name, rows: matches.map(row => ({ section: row.section, value: row.value })) }
      : { source: entity.name, sources: sourceMatches };
    downloadText(tab === 'goals' ? 'goals.json' : 'sources.json', JSON.stringify(data, null, 2), 'application/json');
  }
  return <dialog ref={dialog} className="goals-dialog" aria-labelledby="goals-title" onCancel={event => { event.preventDefault(); close(); }}>
    <header><div><h2 id="goals-title">Список целей</h2><span>{labelFor(entity.name,'Мир')}, заданий {rows.length}, источников {sources.length}</span></div>
      <MenuButton icon={X} label="Закрыть таблицу целей" compact autoFocus onClick={close}/></header>
    <nav className="board-modes" role="tablist" aria-label="Программа и каталог">
      <MenuButton icon={ListChecks} label="Задания" role="tab" aria-selected={tab === 'goals'} aria-pressed={tab === 'goals'} onClick={() => { setTab('goals'); setPage(0); }}/>
      <MenuButton icon={Telescope} label="Источники" role="tab" aria-selected={tab === 'sources'} aria-pressed={tab === 'sources'} onClick={() => { setTab('sources'); setPage(0); }}/>
    </nav>
    <div className="goals-toolbar">{tab === 'goals' ? <><label>Поиск целей<input value={query} onChange={event => { setQuery(event.target.value); setPage(0); }} /></label>
      <label>Вид цели<select value={kind} onChange={event => { setKind(event.target.value); setPage(0); }}><option value="">Все виды</option>
        {[...new Set(rows.map(row => row.kind))].map(value => <option key={value}>{value}</option>)}</select></label>
      {targetFilter && <button onClick={() => setTargetFilter(null)}>Снять фильтр источника: {readableName(targetFilter,'Источник')}</button>}</>
      : <label>Поиск источников<input value={sourceQuery} onChange={event => { setSourceQuery(event.target.value); setPage(0); }} /></label>}
      <MenuButton icon={Download} label="Скачать выбранную таблицу JSON" onClick={download}/></div>
    {tab === 'goals' ? <>
    <div className="goals-body"><div className="goals-table-scroll"><table><caption>Наблюдения и другие цели, найдено {matches.length}</caption>
      <thead><tr><th>ID / описание</th><th>Вид</th><th>Объект</th><th>Приборы / ресурсы</th><th className="numeric">Окно, с</th><th className="numeric">Длительность, с</th></tr></thead>
      <tbody>{matches.slice(current * 50, current * 50 + 50).map(row => <tr key={row.key} aria-selected={selected === row.key} onClick={()=>setSelected(row.key)}>
        <td><button onClick={() => setSelected(row.key)} aria-label={'Открыть цель ' + readableName(row.id,'Действие')}>{readableName(row.id,'Действие')}</button>
          {row.description !== '—' && <small>{row.description}</small>}</td>
        <td>{row.kind}</td><td>{typeof row.value.target_id === 'string' ? <button aria-label={'Источник ' + readableName(row.value.target_id,'Без имени')}
          onClick={() => { setSelected(row.key); setSourceId(row.value.target_id); }}>
            {readableName(bySource.get(row.value.target_id)?.title ?? row.target,'Источник')}</button> : row.target}</td><td>{row.participants}</td><td className="numeric">{row.window}</td><td className="numeric">{row.duration}</td>
      </tr>)}</tbody></table>{!matches.length && <p>Нет целей, соответствующих фильтру.</p>}</div>
      {chosen && <aside className="goal-details window-content"><header><h3>{readableName(chosen.id,'Действие')}</h3><MenuButton icon={PanelRightClose} label="Скрыть описание" onClick={() => setSelected(null)}/></header>
        {chosenSource && chosen.value.target_id === chosenSource.id && <section aria-label="Объект наблюдения">
          <h4>{readableName(chosenSource.title,'Источник')}, {readableName(chosenSource.id,'Источник')}</h4>
          {chosenSource.component ? <pre>{shownJson(chosenSource.component)}</pre> : <p>Описание объекта недоступно.</p>}
          {chosenSource.bindings.map((binding, index) => <p key={index}>Вход модели: {labelFor(binding.input_ref,'Модель')}, {readableName(binding.object_id,'Объект')}</p>)}
          <button onClick={() => { setSourceQuery(chosenSource.id); setTab('sources'); setPage(0); }}>Открыть в каталоге источников</button>
        </section>}
        {editRow(chosen.section,chosen.id,chosen.value)}
      </aside>}
    </div></> : <div className="goals-body"><div className="goals-table-scroll"><table><caption>Каталог объектов, найдено {sourceMatches.length}</caption>
      <thead><tr><th>ID</th><th>Название</th><th>Вид</th><th>Вход модели / object_id</th><th>Задания</th></tr></thead>
      <tbody>{sourceMatches.slice(current * 50, current * 50 + 50).map(source => <tr key={source.id} aria-selected={source.id === sourceId} onClick={()=>setSourceId(source.id)}>
        <td><button onClick={() => setSourceId(source.id)}>{readableName(source.id,'Источник')}</button></td><td>{readableName(source.title,'Источник')}</td><td>{source.kind}</td>
        <td>{source.bindings.length ? source.bindings.map((binding, i) => <div key={i}>{labelFor(binding.input_ref,'Модель')} / {readableName(binding.object_id,'Объект')}</div>) : 'Описание не входит в выбранную коллекцию'}</td>
        <td><button aria-label={'Задания источника ' + readableName(source.id,'Без имени')} onClick={() => { setTargetFilter(source.id); setQuery(''); setKind(''); setTab('goals'); setPage(0); }}>{source.requests}</button></td>
      </tr>)}</tbody></table>{!sourceMatches.length && <p>Нет источников, соответствующих фильтру.</p>}</div>
      {chosenSource && <aside className="goal-details window-content"><header><h3>{readableName(chosenSource.title,'Источник')}</h3><MenuButton icon={PanelRightClose} label="Скрыть описание" onClick={() => setSourceId(null)}/></header>
        <p>ID: {readableName(chosenSource.id,'Источник')}, заданий: {chosenSource.requests}</p>
        {chosenSource.component ? editRow('components',chosenSource.id,chosenSource.component)
          : <p>Есть ссылка из задания; описание объекта не входит в выбранную коллекцию или недоступно.</p>}
        {actions && chosenSource.component && <button onClick={() => { close(); actions.select({ section: 'component', id: chosenSource.id }); }}>Описание объекта мира</button>}
        {actions && [...new Set(chosenSource.bindings.map(binding => binding.input_ref))].map(input => <button key={input}
          onClick={() => { close(); actions.select({ section: 'model', id: input }); }}>Вход модели: {labelFor(input,'Модель')}</button>)}
      </aside>}
    </div>}
    <footer>{actions?.dirty && <button disabled={!actions.editable} onClick={()=>{ close(); void actions.save(); }}>Сохранить мир</button>}
      <button disabled={current === 0} onClick={() => setPage(current - 1)}>Предыдущие 50</button>
      <span aria-live="polite">Страница {current + 1} из {pages}</span>
      <button disabled={current + 1 >= pages} onClick={() => setPage(current + 1)}>Следующие 50</button></footer>
  </dialog>;
}
