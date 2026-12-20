import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import type { ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { branchUrl, request } from '../api.ts';
import type { DomainContext } from '../forms/domain-fields.tsx';
import SourceParameters from './source-parameters.tsx';

type Origin = { status: string; bindings?: Record<string, string>; parameters?: Record<string, {
  overrides?: { binding: string; path: (string | number)[]; id_field: string };
}> };

/** A declared generated collection edits its source overlay, never a silent copy. */
export default function SourceCollection({ context, name, path, rowId, formId, editable, children }: {
  context: DomainContext; name: string; path: (string | number)[]; rowId: string; formId?: string;
  editable: boolean; children: ReactNode;
}) {
  const enabled = context.readPaths.includes('') && !!context.project.items?.[name];
  const origin = useQuery({ queryKey: ['prepared-origin', context.projectId, context.branchId, context.revision, name, context.readPaths],
    enabled,
    queryFn: () => request<Origin>(branchUrl(context.projectId, context.branchId) + '/preparation?' + new URLSearchParams({ object_name: name, revision: context.revision })) });
  if (!enabled) return children;
  if (origin.isPending) return <p role="status">Проверяется источник коллекции…</p>;
  if (origin.error) return <p role="alert">{diagnosticText('1957_UI_COLLECTION_SOURCE_UNAVAILABLE: Не удалось прочитать источник коллекции. Повторите открытие перед правкой.', origin.error)}</p>;
  const parameter = Object.entries(origin.data?.parameters ?? {}).find(([, row]) => row.overrides
    && origin.data?.bindings?.[row.overrides.binding] === name && JSON.stringify(row.overrides.path) === JSON.stringify(path));
  return parameter ? <SourceParameters key={JSON.stringify([context.revision, name, parameter[0], rowId])}
    context={context} name={name} editable={editable} collection={{ parameterId: parameter[0], rowId, formId }} /> : children;
}
