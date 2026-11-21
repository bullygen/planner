import { useQuery } from '@tanstack/react-query';
import { branchUrl, projectUrl, request } from './api.ts';
import type { DomainContext } from './domain-fields.tsx';
import SourceParameters from './source-parameters.tsx';
import GeneratorControls from './generator-controls.tsx';

type Origin = { status: string; job_id?: string; entrypoint?: string; code_commit?: string; generator_id?: string | null; parameters?: Record<string, unknown>;
  execution_binding?: string; runtime?: { id?: string; revision?: number; manifest_digest?: string };
  execution?: { seed: number; inputs: Record<string, { sha256: string }> } };

export default function PreparedOrigin({ context, name }: { context: DomainContext; name: string }) {
  const origin = useQuery({ queryKey: ['prepared-origin', context.projectId, context.branchId, context.revision, name, context.readPaths],
    enabled: context.readPaths.includes(''),
    placeholderData: (previous, query) => query?.queryKey[1] === context.projectId && query.queryKey[2] === context.branchId
      && query.queryKey[4] === name && JSON.stringify(query.queryKey[5]) === JSON.stringify(context.readPaths) ? previous : undefined,
    queryFn: () => request<Origin>(branchUrl(context.projectId, context.branchId) + '/preparation?' + new URLSearchParams({ object_name: name, revision: context.revision })) });
  if (origin.error) return <p role="alert">Не удалось прочитать происхождение подготовленного снимка.</p>;
  if (origin.data?.status !== 'prepared_snapshot') return null;
  return <aside className="prepared-origin" aria-label="Происхождение подготовленного снимка">
    <p><strong>Подготовлено пользовательским Python</strong>: {origin.data.generator_id && <>генератор {origin.data.generator_id} · </>}{origin.data.entrypoint} · код {origin.data.code_commit?.slice(0, 12)}</p>
    <a href={projectUrl(context.projectId) + '/jobs/' + encodeURIComponent(origin.data.job_id!) + '/result'} target="_blank" rel="noreferrer">Протокол подготовки</a>
    <p>Это сохранённый снимок. Изменение генератора требует нового задания; правка объекта не переписывает произвольный Python.</p>
    {origin.data.execution && <details><summary>Данные и окружение подготовки</summary>
      <p>{origin.data.execution_binding === 'declared' ? 'Входы и окружение связаны с объявлением генератора.'
        : 'Сохранены параметры этого запуска. Их соответствие текущему объявлению генератора не заявлено.'}</p>
      <p>Окружение: {origin.data.runtime?.id ?? 'Не записано'} · версия {origin.data.runtime?.revision ?? '—'}
        {origin.data.runtime?.manifest_digest && <> · {origin.data.runtime.manifest_digest.slice(0, 12)}</>} · seed {origin.data.execution.seed}</p>
      {Object.entries(origin.data.execution.inputs).map(([key, ref]) => <p key={key}>Вход {key} · <code>{ref.sha256.slice(0, 16)}</code></p>)}
    </details>}
    {!!Object.keys(origin.data.parameters ?? {}).length && <SourceParameters key={context.projectId + ':' + context.branchId + ':' + name + ':' + context.revision}
      context={context} name={name} editable={!!context.capabilities?.includes('edit') && !context.protected} />}
    <GeneratorControls key={context.projectId + ':' + context.branchId + ':' + name} context={context} name={name} />
  </aside>;
}
