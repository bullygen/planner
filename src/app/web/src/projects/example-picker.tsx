import X from 'lucide-react/icons/x';
import {MenuButton} from '../menu-button.tsx';
import FlaskConical from 'lucide-react/icons/flask-conical';
import Library from 'lucide-react/icons/library';
import { useId, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { request } from '../api.ts';

type Model = { id: string; title: string };
export type CreatedExample = { project_id: string; branch_id: string; graph: string; world: string };

export default function ExamplePicker({ onOpen }: { onOpen: (project: CreatedExample) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [opened, setOpened] = useState(false);
  const [loading, setLoading] = useState('');
  const [error, setError] = useState('');
  const catalogue = useQuery({ queryKey: ['target-examples'], enabled: opened,
    queryFn: () => request<Model[]>('/api/v1/examples'), staleTime: Infinity });

  async function create(id: string) {
    setLoading(id); setError('');
    try {
      const project = await request<CreatedExample>('/api/v1/projects', { example: id });
      dialog.current?.close(); onOpen(project);
    } catch (reason) { setError(String(reason)); }
    finally { setLoading(''); }
  }

  return <>
    <MenuButton icon={Library} label="Открыть учебный пример" type="button" onClick={() => { setError(''); setOpened(true); dialog.current?.showModal(); }}/>
    <dialog ref={dialog} className="example-picker" aria-labelledby={titleId}
      onCancel={event => { if (loading) event.preventDefault(); }} onClose={() => setOpened(false)}>
      <h2 id={titleId}>Новый проект из учебного примера</h2>
      <p>Выберите опыт, чтобы открыть личную рабочую копию в конструкторе.</p>
      {catalogue.isPending && <p role="status">Загрузка примеров…</p>}
      {catalogue.error && <p role="alert">{String(catalogue.error)}</p>}
      <ul>{catalogue.data?.map(item => <li key={item.id}>
        <MenuButton icon={FlaskConical} label={item.id+'. '+item.title} type="button" disabled={!!loading} onClick={() => void create(item.id)}/>
      </li>)}</ul>
      {loading && <p role="status">Подготовка проекта {loading}…</p>}
      {error && <p role="alert">{error}</p>}
      <MenuButton icon={X} label="Отмена" type="button" disabled={!!loading} onClick={() => dialog.current?.close()}/>
    </dialog>
  </>;
}
