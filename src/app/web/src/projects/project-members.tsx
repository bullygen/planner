import {PublicationAccess} from './project-history.tsx';
import {MenuButton} from '../menu-button.tsx';
import Folders from 'lucide-react/icons/folders';
import RefreshCw from 'lucide-react/icons/refresh-cw';
import Save from 'lucide-react/icons/save';
import UserMinus from 'lucide-react/icons/user-minus';
import UserPlus from 'lucide-react/icons/user-plus';
import {readableName} from '../presentation.ts';
import { useState } from 'react';
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { projectUrl, request } from '../api.ts';
import type { Access } from '../api.ts';

type Policy = Access & { role: string };
type Account = { id: string; username: string | null; account_number: number | null };
type Member = Account & { policy: Policy; etag: string };
type Page<T> = { users: T[]; next_offset: number | null; roles: Record<string, string[]> };
const roleNames: Record<string, string> = { owner: 'Владелец', editor: 'Редактор', operator: 'Оператор', reader: 'Читатель' };
const capabilities: Record<string, string> = { edit: 'Редактировать', fork: 'Создавать ветви', 'fork.project': 'Копировать в отдельный проект',
  run: 'Запускать задания', 'docs.edit': 'Править статьи' };

function accountName(person: Account) {
  const login = person.username ?? person.id;
  const label = readableName(login, 'Участник');
  return label !== login && person.account_number ? label + ' №' + person.account_number : label;
}

function PathFields({ label, paths, onChange }: { label: string; paths: string[]; onChange: (value: string[]) => void }) {
  const all = paths.length === 1 && paths[0] === '';
  return <fieldset><legend>{label}</legend>
    <label><input type="checkbox" checked={all} onChange={e => onChange(e.target.checked ? [''] : [])} /> Вся конфигурация</label>
    {!all && <label>Пути JSON Pointer, по одному в строке<textarea value={paths.join('\n')}
      placeholder="/items/receiver" onChange={e => onChange(e.target.value ? e.target.value.split('\n') : [])} /></label>}
  </fieldset>;
}

function EditMember({ person, existing, roles, root, onSaved }: {
  person: Account; existing?: Member; roles: Record<string, string[]>; root: string; onSaved: () => void }) {
  const [policy, setPolicy] = useState<Policy>(() => {
    const saved = existing?.policy;
    return saved ? { ...saved, read_paths: saved.read_paths.includes('') ? [''] : saved.read_paths,
      write_paths: saved.write_paths.includes('') ? [''] : saved.write_paths }
      : { role: 'reader', capabilities: roles.reader, read_paths: [''], write_paths: [] };
  });
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [removing, setRemoving] = useState(false);
  async function save(remove = false) {
    setBusy(true); setError('');
    try {
      const clean = (paths: string[]) => paths.length === 1 && paths[0] === '' ? [''] : paths.filter(p => p !== '');
      const body = { ...policy, read_paths: clean(policy.read_paths), write_paths: policy.capabilities.includes('edit') ? clean(policy.write_paths) : [] };
      await request(root + '/members/' + encodeURIComponent(person.id), remove ? undefined : body, undefined,
        remove ? 'DELETE' : 'PUT', existing?.etag ?? 'absent');
      onSaved();
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  return <section aria-label="Права участника"><h2>{accountName(person)}</h2>
    <label>Роль<select value={policy.role} onChange={e => { const role = e.target.value;
      setPolicy({ ...policy, role, capabilities: roles[role],
        write_paths: roles[role].includes('edit') ? policy.read_paths : [] }); }}>
      {Object.keys(roles).map(role => <option key={role} value={role}>{roleNames[role]}</option>)}</select></label>
    <fieldset><legend>Действия</legend>{Object.entries(capabilities).map(([id, title]) =>
      <label key={id}><input type="checkbox" checked={policy.capabilities.includes(id)} onChange={e => setPolicy({
        ...policy, capabilities: e.target.checked ? [...policy.capabilities, id] : policy.capabilities.filter(c => c !== id),
        write_paths: id === 'edit' && e.target.checked && !policy.write_paths.length ? policy.read_paths : policy.write_paths })} /> {title}</label>)}</fieldset>
    <PathFields label="Область чтения" paths={policy.read_paths} onChange={read_paths => setPolicy({ ...policy, read_paths })} />
    {policy.capabilities.includes('edit') && <PathFields label="Область записи" paths={policy.write_paths}
      onChange={write_paths => setPolicy({ ...policy, write_paths })} />}
    <MenuButton icon={existing ? Save : UserPlus} label={existing ? 'Сохранить права' : 'Добавить участника'} disabled={busy} onClick={() => void save()}/>
    {existing && (removing ? <><button disabled={busy} onClick={() => void save(true)}>Подтвердить отзыв доступа</button>
      <button onClick={() => setRemoving(false)}>Отмена</button></> : <MenuButton icon={UserMinus} label="Отозвать доступ" onClick={() => setRemoving(true)}/>)}
    {error && <p role="alert">{error}</p>}
  </section>;
}

export default function ProjectMembers({ project, title, onBack }: { project: string; title: string; onBack: () => void }) {
  const root = projectUrl(project), queries = useQueryClient();
  const [search, setSearch] = useState(''), [person, setPerson] = useState<Account | null>(null);
  const [editing, setEditing] = useState<Member>(), [message, setMessage] = useState('');
  const roster = useInfiniteQuery({ queryKey: ['project-members', project], initialPageParam: 0,
    queryFn: ({ pageParam }) => request<Page<Member>>(root + '/members?offset=' + pageParam), getNextPageParam: page => page.next_offset });
  const candidates = useInfiniteQuery({ queryKey: ['member-candidates', project, search], initialPageParam: 0,
    queryFn: ({ pageParam }) => request<Page<Account>>(root + '/member-candidates?' + new URLSearchParams({ search, offset: String(pageParam) })),
    getNextPageParam: page => page.next_offset });
  function refresh() {
    setEditing(undefined); setPerson(null);
    void queries.invalidateQueries({ queryKey: ['project-members', project] });
    void queries.invalidateQueries({ queryKey: ['member-candidates', project] });
  }
  return <main className="projects project-members"><header><h1>{title}, Доступ</h1><MenuButton icon={Folders} label="К проектам" onClick={onBack}/></header>
    <PublicationAccess project={project}/>
    {roster.error || candidates.error ? <p role="alert">{String(roster.error ?? candidates.error)}</p> : <>
      <h2>Участники проекта</h2>
      <ul>{roster.data?.pages.flatMap(p => p.users).map(row => <li key={row.id}>{accountName(row)}, {roleNames[row.policy.role]}
        {row.policy.role !== 'owner' && <button onClick={() => { setEditing(row); setPerson(row); setMessage(''); }}>Изменить права {accountName(row)}</button>}
      </li>)}</ul>
      {roster.hasNextPage && <button onClick={() => void roster.fetchNextPage()}>Ещё участники</button>}
      <label>Поиск пользователей APS<input type="search" value={search} onChange={e => setSearch(e.target.value)} /></label>
      <ul>{candidates.data?.pages.flatMap(p => p.users).map(row => <li key={row.id}>
        <button onClick={() => { setEditing(undefined); setPerson(row); setMessage(''); }}>Выбрать {accountName(row)}</button></li>)}</ul>
      {candidates.data && !candidates.data.pages[0].users.length && <p>Пользователей для добавления не найдено.</p>}
      {candidates.hasNextPage && <button onClick={() => void candidates.fetchNextPage()}>Ещё пользователи</button>}
      {person && roster.data && <EditMember key={person.id + (editing?.etag ?? '')} root={root} person={person} existing={editing}
        roles={roster.data.pages[0].roles} onSaved={() => { setMessage('Список участников обновлён'); refresh(); }} />}
      <MenuButton icon={RefreshCw} label="Обновить список" onClick={() => { setMessage(''); refresh(); }}/>
      {message && <p role="status">{message}</p>}
    </>}
  </main>;
}
