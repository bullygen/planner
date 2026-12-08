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
  return world.data.components.filter(row => row.id !== source && row.roles.includes(targetRole));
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
