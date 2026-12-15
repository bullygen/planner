import type { Component, World, WorldSelection } from './world.ts';

export function modelFormFor(component: Component) {
  if (!component.roles.includes('carrier')) return;
  if (component.kind === 'spacecraft') return 'input:spacecraft_model';
  if (component.kind === 'antenna') return 'input:antenna_model';
}

const mountRoles = ['instrument','transmitter','receiver'];

export function connectionSources(world:World, relation:string) {
  const mounted = new Set((world.data.mounts ?? []).map(row=>row.instrument_id));
  return world.data.components.filter(component=>relation==='mount' ?
    component.roles.some(role=>mountRoles.includes(role)) && !mounted.has(component.id) :
    relation==='link-out' && component.roles.includes('transmitter'));
}

export function compatibleTargets(world: World, source: string, relation: string) {
  if (!connectionSources(world,relation).some(component=>component.id===source)) return [];
  const targetRole = relation==='mount' ? 'carrier' : 'receiver';
  const excluded=new Set([source]);
  if (relation==='mount') {
    // A component may act as both carrier and instrument. Its own payload
    // and all payloads below it are invalid mounting points.
    const children=new Map<string,string[]>();
    for (const mount of world.data.mounts ?? []) {
      const ids=children.get(mount.carrier_id) ?? [];
      ids.push(mount.instrument_id);
      children.set(mount.carrier_id,ids);
    }
    for (const id of excluded) for (const child of children.get(id) ?? []) excluded.add(child);
  }
  return world.data.components.filter(row => !excluded.has(row.id) && row.roles.includes(targetRole));
}

export type WorldIssue = { label: string; field: string; selection: WorldSelection };

export function missingWorldFields(world: World): WorldIssue[] {
  const issues: WorldIssue[] = [];
  const common = { section:'system', id:'world' };
  if (!world.data.epoch_utc) issues.push({ label:'Начало общей шкалы времени, UTC', field:'input_experiment_system_data_epoch_utc', selection:common });
  if (!Number.isFinite(world.data.horizon_s) || world.data.horizon_s <= 0) issues.push({ label:'Длительность опыта, с', field:'input_experiment_system_data_horizon_s', selection:common });
  const titles = new Map((world.data.components ?? []).map(c=>[c.id,c.title]));
  for (const [index, mount] of (world.data.mounts ?? []).entries()) {
    for (const [key, axes, quantity] of [['position_m','XYZ','положение'], ['quaternion_wxyz','WXYZ','ориентация']]) {
      [...axes].forEach((axis, i) => {
        if (!Number.isFinite(mount[key]?.[i])) issues.push({ label:(titles.get(mount.instrument_id) || mount.instrument_id) + ', ' + quantity + ' ' + axis + (key==='position_m'?' (м)':''),
          field:'world_part_mounts_' + index + '_' + key + '_' + i, selection:{ section:'mount', id:String(index) } });
      });
    }
  }
  return issues;
}

export function worldWire(world:World, source:string, target:string, kind:string, targetHandle?:string|null){
  if (!target.startsWith('component:')) return false;
  const id=target.slice('component:'.length);
  if (kind==='model') return source.startsWith('model:') && (!targetHandle || targetHandle==='model')
    && world.data.components.some(component=>component.id===id);
  if (!source.startsWith('component:') || !['mount','link-out'].includes(kind)) return false;
  const expected=kind==='mount' ? 'carrier' : 'link-in';
  return (!targetHandle || targetHandle.split(':')[0]===expected) &&
    compatibleTargets(world,source.slice('component:'.length),kind).some(component=>component.id===id);
}
