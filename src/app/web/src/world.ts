import type { Edge, Node } from '@xyflow/react';
import { dependencyDepths, projection } from './graph.ts';
import type { Pipeline, Positions } from './graph.ts';
import type { Entity } from './api.ts';
import { catalogueTarget } from './goals.ts';

export type Component = { id: string; title: string; kind: string; roles: string[]; input_ref?: string };
export type World = Entity & { data: { system_id: string; components: Component[]; mounts: Record<string, any>[];
  connections: Record<string, any>[]; model_bindings?: Record<string, any>[]; [key: string]: any } };
export type WorldSelection = { section: string; id: string };
export const componentNode = (id: string) => 'component:' + id;
export const modelNode = (name: string) => 'model:' + name;
export const instrumentModelNode = (id: string) => 'instrument-model:' + id;

export function instrumentBinding(world: World, componentId: string, items: Record<string, Entity>) {
  const binding = (world.data.model_bindings ?? []).find(row => row.component_id === componentId && String(row.object_id).startsWith('instrument:'));
  if (!binding) return null;
  const input = items[binding.input_ref] as any;
  const id = String(binding.object_id).slice('instrument:'.length);
  const definition = input?.scenario?.config?.system_instruments?.[id];
  if (!definition || !Object.hasOwn(definition, 'measurement_model')) return null;
  return { input, id, definition, model: definition.measurement_model };
}

export function worldProjection(world: World, pipeline: Pipeline, bindings: Record<string, string>, positions: Positions,
  items: Record<string, Entity>, visibleModels: string[] = []) {
  const nodes: Node[] = [], edges: Edge[] = [];
  const data = world.data ?? {};
  const components = (Array.isArray(data.components) ? data.components : []).filter(row => row && typeof row.id === 'string');
  const modelBindings = (Array.isArray(data.model_bindings) ? data.model_bindings : []).filter(row => row && typeof row === 'object');
  const mounts = (Array.isArray(data.mounts) ? data.mounts : []).filter(row => row && typeof row === 'object');
  const connections = (Array.isArray(data.connections) ? data.connections : []).filter(row => row && typeof row === 'object');
  const physicalRelations = new Set([...mounts.flatMap(row => [row.instrument_id, row.carrier_id]),
    ...connections.flatMap(row => [row.transmitter_id, row.receiver_id])]);
  const catalogueIds = new Set(components.filter(row => catalogueTarget(row) && !physicalRelations.has(row.id)).map(row => row.id));
  const physicalComponents = components.filter(row => !catalogueIds.has(row.id));
  const componentIds = new Set(components.map(row => row.id));
  const modelNames = [...new Set([...visibleModels, ...modelBindings.filter(item => !catalogueIds.has(item.component_id))
    .map(item => item.input_ref).filter(Boolean)])] as string[];
  for (const [index, name] of modelNames.entries()) {
    const model = items[name] as any;
    nodes.push({ id: modelNode(name), type: 'world', position: positions[modelNode(name)] ?? { x: 10, y: 60 + index * 170 },
      data: { kind: 'model', ref: name, label: name, subtitle: model?.scenario?.profile?.twin ? 'L3 · ' + model.scenario.profile.twin : 'Вход внешней модели',
        description: model?.scenario?.scenario ?? model?.format_id ?? 'Вход недоступен' } });
  }
  for (const [index, component] of physicalComponents.entries()) {
    const bound = modelBindings.some(item => item.component_id === component.id && item.input_ref && item.object_id);
    nodes.push({ id: componentNode(component.id), type: 'world', position: positions[componentNode(component.id)] ?? { x: 360 + (index % 2) * 280, y: 30 + Math.floor(index / 2) * 170 },
      data: { kind: 'component', ref: component.id, label: component.title, subtitle: component.kind,
        roles: component.roles, description: bound ? 'Задана привязка модели' : 'Модель не привязана' } });
    edges.push({ id: 'member:' + component.id, source: componentNode(component.id), target: 'world', sourceHandle: 'member', targetHandle: 'member',
      label: 'состав', className: 'world-edge-member', deletable: false });
  }
  let measurementIndex = 0;
  for (const component of physicalComponents) {
    const instrument = instrumentBinding(world, component.id, items);
    if (!instrument) continue;
    const id = instrumentModelNode(component.id);
    nodes.push({ id, type: 'world', position: positions[id] ?? { x: 10, y: 60 + (modelNames.length + measurementIndex++) * 170 },
      data: { kind: 'instrument_model', ref: component.id,
        label: instrument.model?.observation ?? 'Модель измерения не задана',
        subtitle: 'Прибор · ' + component.title, description: 'L4.generate · ' + instrument.id } });
    const node = nodes.find(row => row.id === componentNode(component.id));
    if (node) node.data.description = 'Состояние носителя · отдельный прибор';
    edges.push({ id: 'measurement:' + component.id, source: id, target: componentNode(component.id),
      sourceHandle: 'measurement', targetHandle: 'model', label: 'модель измерения',
      className: 'world-edge-measurement', deletable: false });
  }
  nodes.push({ id: 'world', type: 'world', position: positions.world ?? { x: 1000, y: 70 },
    data: { kind: 'system', label: data.system_id || world.name || 'Мир', subtitle: 'Общий состав и программа', description: 'DataProduct · ' + world.name } });
  const goalCount = (Array.isArray(data.observations) ? data.observations.length : 0) + (Array.isArray(data.transfers) ? data.transfers.length : 0);
  const sourceCount = new Set((Array.isArray(data.observations) ? data.observations : [])
    .map((row: any) => row?.target_id).filter((id: unknown) => typeof id === 'string')).size;
  nodes.push({ id: 'goal-collection', type: 'world', position: positions['goal-collection'] ?? { x: 1000, y: 270 },
    data: { kind: 'goals', label: 'Программа действий', subtitle: `Задания: ${goalCount} · Источники: ${sourceCount}`, description: 'Задания и связанные источники' } });
  edges.push({ id: 'program-goals', source: 'goal-collection', target: 'world', sourceHandle: 'goals', targetHandle: 'goals',
    label: 'цели', className: 'world-edge-data', deletable: false });
  for (const [index, row] of modelBindings.entries()) {
    if (catalogueIds.has(row.component_id) || !modelNames.includes(row.input_ref) || !componentIds.has(row.component_id)) continue;
    edges.push({ id: 'binding:' + index, source: modelNode(row.input_ref), target: componentNode(row.component_id), sourceHandle: 'model', targetHandle: 'model',
      label: row.object_id || 'выбрать объект модели', className: 'world-edge-model', deletable: false });
  }
  for (const [index, row] of mounts.entries()) edges.push({ id: 'mount:' + index,
    source: componentNode(row.instrument_id), target: componentNode(row.carrier_id), sourceHandle: 'mount', targetHandle: 'carrier',
    label: 'установлен на', className: 'world-edge-mount', deletable: false });
  for (const row of connections) edges.push({ id: 'connection:' + row.id, source: componentNode(row.transmitter_id), target: componentNode(row.receiver_id),
    sourceHandle: 'link-out', targetHandle: 'link-in', label: row.id, className: 'world-edge-link', deletable: false });
  const aliases = Object.entries(bindings).filter(([, name]) => name === world.name).map(([alias]) => alias);
  if (aliases.length) {
    const graph = projection(pipeline, bindings, {});
    const depths = dependencyDepths(graph.nodes, graph.edges), lanes = new Map<number, number>();
    const visible = graph.nodes.filter(node => !aliases.includes(node.id));
    const firstDepth = visible.length ? Math.min(...visible.map(node => depths.get(node.id) ?? 0)) : 0;
    const remap = (id: string) => aliases.includes(id) ? 'world' : 'calculation:' + id;
    for (const node of graph.nodes) {
      if (aliases.includes(node.id)) continue;
      const depth = depths.get(node.id) ?? 0, lane = lanes.get(depth) ?? 0;
      lanes.set(depth, lane + 1);
      const step = pipeline.steps[node.id];
      const task = step?.attributes?.task ?? step?.task;
      const level = step?.operation === 'schedule' ? 'L2' : step?.operation === 'simulate' ? 'L3'
        : ['synthesize', 'infer'].includes(step?.operation) || task === 'synthesize_instrument' ? 'L4' : '';
      nodes.push({ ...node, id: remap(node.id), type: 'world', position: positions[remap(node.id)] ?? { x: 1320 + lane * 280, y: 20 + (depth - firstDepth) * 140 },
        data: { kind: step ? 'operation' : 'input', ref: node.id, label: step ? `${level} ${step.operation}`.trim() : node.id,
          subtitle: task ?? (step ? 'Операция MSB' : bindings[node.id]), description: node.id } });
    }
    edges.push(...graph.edges.map(edge => ({ ...edge, id: 'calculation:' + edge.id, source: remap(edge.source), target: remap(edge.target),
      sourceHandle: 'data-out', targetHandle: 'data-in', className: 'world-edge-data' })));
  }
  const known = new Set(nodes.map(node => node.id));
  const visibleEdges = edges.filter(edge => known.has(edge.source) && known.has(edge.target));
  if (visibleEdges.length !== edges.length) nodes.find(node => node.id === 'world')!.data.description += ' · Не разрешены связи: ' + (edges.length - visibleEdges.length);
  return { nodes, edges: visibleEdges };
}

export function attachModel(world: World, componentId: string, inputRef: string) {
  const result = structuredClone(world);
  result.data.model_bindings ??= [];
  const existing = result.data.model_bindings.findIndex(row => row.component_id === componentId);
  const binding = { component_id: componentId, input_ref: inputRef, object_id: '' };
  if (existing >= 0) result.data.model_bindings[existing] = binding;
  else result.data.model_bindings.push(binding);
  return result;
}

export function mountComponent(world: World, instrumentId: string, carrierId: string) {
  const instrument = world.data.components.find(item => item.id === instrumentId);
  const carrier = world.data.components.find(item => item.id === carrierId);
  if (!instrument?.roles.some(role => ['instrument', 'transmitter', 'receiver'].includes(role)) || !carrier?.roles.includes('carrier') || instrumentId === carrierId) {
    throw new Error('Размещение связывает прибор с отдельным носителем.');
  }
  const result = structuredClone(world);
  if (result.data.mounts.some(row => row.instrument_id === instrumentId)) throw new Error('Размещение этого прибора уже задано; измените существующую связь.');
  result.data.mounts.push({ instrument_id: instrumentId, carrier_id: carrierId, position_m: [null, null, null], quaternion_wxyz: [null, null, null, null] });
  return result;
}

export function addL2L3(pipeline: Pipeline, alias: string) {
  const result = structuredClone(pipeline);
  const ids: string[] = [];
  for (const base of ['bind_models', 'compile_program', 'plan_L2', 'execute_L3']) {
    let id = base, index = 2;
    while (result.steps[id] || ids.includes(id) || id === alias) id = base + '_' + index++;
    ids.push(id);
  }
  result.steps[ids[0]] = { operation: 'run_task', obj: '@' + alias, attributes: { task: 'bind_experiment_system' } };
  result.steps[ids[1]] = { operation: 'run_task', obj: '@' + ids[0], attributes: { task: 'compile_experiment_system' } };
  result.steps[ids[2]] = { operation: 'schedule', obj: '@' + ids[1] };
  result.steps[ids[3]] = { operation: 'simulate', obj: '@' + ids[2] };
  return result;
}

export function removeComponent(world: World, id: string) {
  const connectionIds = new Set(world.data.connections.filter(row => row.transmitter_id === id || row.receiver_id === id).map(row => row.id));
  if ((world.data.observations ?? []).some((row: any) => row.target_id === id || row.instrument_ids?.includes(id))
      || (world.data.transfers ?? []).some((row: any) => row.instrument_ids?.includes(id) || connectionIds.has(row.connection_id))
      || (world.data.state_conditions ?? []).some((row: any) => row.component_id === id)
      || (world.data.optimization?.variables ?? []).some((row: any) => row.component_id === id)) {
    throw new Error('Объект используется в программе или условиях. Сначала измените эти явные ссылки.');
  }
  const result = structuredClone(world);
  result.data.components = result.data.components.filter(row => row.id !== id);
  result.data.mounts = result.data.mounts.filter(row => row.instrument_id !== id && row.carrier_id !== id);
  result.data.connections = result.data.connections.filter(row => !connectionIds.has(row.id));
  result.data.model_bindings = (result.data.model_bindings ?? []).filter(row => row.component_id !== id);
  return result;
}
