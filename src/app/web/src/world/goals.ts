import type { Entity } from '../api.ts';
import type { World } from './world.ts';

export type GoalRow = { key: string; section: string; index: number; id: string; kind: string;
  target: string; participants: string; window: string; duration: string; description: string; value: Record<string, any> };

export type SourceRow = { id: string; title: string; kind: string; requests: number;
  component: Record<string, any> | null; bindings: Record<string, any>[] };

/** Catalog-only targets are shown through the program, while a target carrier stays physical. */
export function catalogueTarget(component: { roles?: string[] }) {
  return Array.isArray(component.roles) && component.roles.includes('target')
    && !component.roles.some(role => ['carrier', 'instrument', 'transmitter', 'receiver'].includes(role));
}

export function sourceRows(entity: Entity, requests = goalRows(entity)): SourceRow[] {
  const data = entity.data as Record<string, any> | undefined;
  const counts = new Map<string, number>();
  for (const row of requests) {
    const id = row.value.target_id;
    if (typeof id === 'string') counts.set(id, (counts.get(id) ?? 0) + 1);
  }
  const bindings = new Map<string, Record<string, any>[]>();
  for (const row of Array.isArray(data?.model_bindings) ? data.model_bindings : []) {
    if (!row || typeof row.component_id !== 'string') continue;
    bindings.set(row.component_id, [...(bindings.get(row.component_id) ?? []), row]);
  }
  const result: SourceRow[] = (Array.isArray(data?.components) ? data.components : [])
    .filter((row: any) => row && typeof row.id === 'string' && Array.isArray(row.roles) && row.roles.includes('target'))
    .map((row: any) => ({ id: row.id, title: row.title ?? row.id, kind: row.kind ?? '—',
      requests: counts.get(row.id) ?? 0, component: row, bindings: bindings.get(row.id) ?? [] }));
  const known = new Set(result.map(row => row.id));
  // A reference is useful even when its catalog is outside the authorized view.
  for (const [id, count] of counts) if (!known.has(id)) result.push({ id, title: id, kind: 'Описание недоступно',
    requests: count, component: null, bindings: [] });
  return result;
}

const shown = (value: unknown): string => value == null ? '—' : typeof value === 'object' ? JSON.stringify(value) : String(value);
const names = (value: unknown) => Array.isArray(value) ? value.map(shown).join(', ') : shown(value);

/** Read only the existing authorized projection; no extra goals or scientific values. */
export function goalRows(entity: Entity): GoalRow[] {
  const rows: GoalRow[] = [];
  function add(section: string, values: Record<string, any>[], keys?: string[]) {
    values.forEach((value, index) => {
      if (!value || typeof value !== 'object' || Array.isArray(value)) return;
      const windows = Array.isArray(value.windows) ? value.windows.map((window: any) =>
        `${shown(window?.start_s)} … ${shown(window?.end_s)}`).join('; ') : Array.isArray(value.window_s)
        ? value.window_s.map(shown).join(' … ') : shown(value.window_s);
      const identity = value.id ?? value.name ?? keys?.[index];
      rows.push({ key: JSON.stringify([section, typeof identity === 'string' ? identity : index]), section, index, id: shown(identity),
        kind: section === 'observations' ? 'Наблюдение' : section === 'transfers' ? 'Передача' : shown(value.kind ?? value.type),
        target: shown(value.target_id ?? value.connection_id ?? value.component_id),
        participants: names(value.instrument_ids ?? value.resources), window: windows,
        duration: shown(value.duration_s), description: shown(value.description ?? value.title ?? value.parameters?.description), value });
    });
  }
  const data = entity.data as Record<string, any> | undefined;
  if (entity.format_id === 'experiment-system-1.0' && data) {
    for (const section of ['observations', 'transfers']) if (Array.isArray(data[section])) add(section, data[section]);
  }
  const goals = (entity.type === 'Goals' ? entity : entity.goals) as Entity | undefined;
  if (goals?.type === 'Goals' && goals.items && typeof goals.items === 'object') {
    add('goals', Object.values(goals.items), Array.isArray(goals.items) ? undefined : Object.keys(goals.items));
  }
  return rows;
}

export function hasGoalCollection(entity?: Entity): boolean {
  return !!entity && (entity.type === 'Goals' || (entity.goals as Entity | undefined)?.type === 'Goals'
    || entity.format_id === 'experiment-system-1.0');
}

export function filterGoals(rows: GoalRow[], query: string, kind = '') {
  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  return rows.filter(row => (!kind || row.kind === kind) && terms.every(term =>
    [row.id, row.kind, row.target, row.participants, row.description, row.window, row.duration]
      .join(' ').toLocaleLowerCase().includes(term)));
}

/** Target rows are filtered and paged, so update the source collection by stable ID. */
export function editWorldRow(world:World, section:string, id:string, value:Record<string,unknown>) {
  const draft=structuredClone(world);
  const rows=draft.data[section];
  const index=rows.findIndex((row:{id:string})=>row.id===id);
  if(index<0) throw new Error('Строка больше не входит в мир. Откройте список целей заново.');
  rows[index]={...value,id};
  return draft;
}
