import X from 'lucide-react/icons/x';
import {MenuButton} from '../menu-button.tsx';
import FlaskConical from 'lucide-react/icons/flask-conical';
import Library from 'lucide-react/icons/library';
import { useId, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { request } from '../api.ts';

type Scenario = { id: string; title: string };
export type CreatedScenario = { project_id: string; branch_id: string; graph: string; world: string };

export default function ScenarioPicker({ onOpen }: { onOpen: (project: CreatedScenario) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [opened, setOpened] = useState(false);
  const [loading, setLoading] = useState('');
  const [error, setError] = useState('');
  const catalogue = useQuery({ queryKey: ['target-scenarios'], enabled: opened,
    queryFn: () => request<Scenario[]>('/api/v1/scenarios'), staleTime: Infinity });

  async function create(id: string) {
    setLoading(id); setError('');
    try {
      const project = await request<CreatedScenario>('/api/v1/projects', { scenario: id });
      dialog.current?.close(); onOpen(project);
    } catch (reason) { setError(String(reason)); }
    finally { setLoading(''); }
  }

  return <>
    <MenuButton icon={Library} label="Загрузить готовый сценарий" type="button" onClick={() => { setError(''); setOpened(true); dialog.current?.showModal(); }}/>
    <dialog ref={dialog} className="scenario-picker" aria-labelledby={titleId}
      onCancel={event => { if (loading) event.preventDefault(); }} onClose={() => setOpened(false)}>
      <h2 id={titleId}>Новый проект из сценария</h2>
      <p>Выберите опыт, чтобы открыть личную рабочую копию в конструкторе.</p>
      {catalogue.isPending && <p role="status">Загрузка сценариев…</p>}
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
