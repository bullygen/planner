import {diagnosticText} from '../../../ide_extension/presentation.cjs';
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
  if(index<0) throw new Error(diagnosticText('1989_UI_GOAL_ROW_STALE: Строка больше не входит в мир. Откройте список целей заново.'));
  rows[index]={...value,id};
  return draft;
}

export type RuleSection='constraints'|'state_conditions';
type Rule=Record<string,any>;
type Link={source:string;section:RuleSection;name:string;inactive?:Rule;fieldTitle?:string};
export function sourceLinks(world:World):Link[]{
  const rows=(world.provenance as Record<string,any>|undefined)?.source_rules;
  return Array.isArray(rows)?rows.filter(row=>row && ['constraints','state_conditions'].includes(row.section)
    && typeof row.name==='string' && typeof row.source==='string'):[];
}
function setLinks(world:World,links:Link[]) {
  world.provenance={...world.provenance as object,source_rules:links};
}

function scopeRule(world:World,link:Link,remove=false) {
  const {name,source,section}=link;
  const rows:Rule[]=world.data[section]??=[];
  const index=rows.findIndex(row=>row.name===name);
  const rule=rows[index] ?? link.inactive;
  if(!rule)return;
  const pair=rule.expression?.kind==='precedence'?rule.expression:null;
  const ids:string[]=[];
  for(const obs of world.data.observations as Rule[]){
    const applies=!remove && obs.target_id===source && (!pair || pair.after===obs.id);
    if(applies) ids.push(obs.id);
    if(section==='state_conditions') continue;
    const group=rule?.kind==='soft'?'urgency':'env';
    const names:string[]=obs.predicates?.[group] ?? [];
    if(applies && !names.includes(name)) {
      obs.predicates??={};
      obs.predicates[group]=[...names,name];
    }else if(!applies && names.includes(name)) {
      obs.predicates[group]=names.filter(key=>key!==name);
      if(!obs.predicates[group].length)delete obs.predicates[group];
      if(!Object.keys(obs.predicates).length) delete obs.predicates;
    }
  }
  if(!ids.length) {
    if(index>=0)rows.splice(index,1);
    link.inactive=rule;
  }else{
    if(section==='state_conditions')rule.goal_ids=ids;
    else if(!pair)rule.expression.goal_ids=ids;
    if(index<0)rows.push(rule);
    delete link.inactive;
  }
}

/** Only the rules explicitly attached in the source editor follow a reassigned observation. */
export function syncSourceRules(world:World) {
  if(!sourceLinks(world).length)return world;
  const draft=structuredClone(world);
  const links=sourceLinks(draft);
  for(const link of links)scopeRule(draft,link);
  return draft;
}

export function addSourceRule(world:World,source:string,section:RuleSection,rule:Rule,fieldTitle?:string) {
  const links=sourceLinks(world);
  if(!rule.name?.trim() || [...world.data.constraints??[],...world.data.state_conditions??[],...links].some(r=>r.name===rule.name))
    throw Error(diagnosticText('1963_UI_CONDITION_NAME_REQUIRED: Укажите новое имя условия.'));
  const draft=structuredClone(world);
  if(rule.expression.kind==='precedence'){
    const {before,after,min_gap_s,max_gap_s}=rule.expression;
    const available=world.data.observations as Rule[];
    if(before===after || !available.some(o=>o.id===after && o.target_id===source) || !available.some(o=>o.id===before))
      throw Error(diagnosticText('1972_UI_DISTINCT_OBSERVATIONS_REQUIRED: Выберите два разных наблюдения.'));
    if(max_gap_s!==undefined && max_gap_s<min_gap_s)throw Error(diagnosticText('1988_UI_GAP_ORDER_INVALID: Максимальный разрыв меньше минимального.'));
  }
  const link={name:rule.name,source,section,...(fieldTitle?{fieldTitle}:{})};
  setLinks(draft,[...sourceLinks(draft),link]);
  (draft.data[section]??=[]).push(structuredClone(rule));
  scopeRule(draft,link);
  return draft;
}

export function removeSourceRule(world:World,name:string) {
  const draft=structuredClone(world);
  const links=sourceLinks(draft),link=links.find(r=>r.name===name);
  if(link)scopeRule(draft,link,true);
  setLinks(draft,links.filter(r=>r.name!==name));
  return draft;
}
