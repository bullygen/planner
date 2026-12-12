import {distinctTitles} from '../../../ide_extension/presentation.cjs';

// Installed engine selection; no DOM adapters or global state.
const roles = [
  {kind: 'outer', title: 'L1. Оптимизация'},
  {kind: 'scheduler', title: 'L2. Расписание'},
  {kind: 'twin', title: 'L3. Цифровой двойник'},
  {kind: 'observation', title: 'L4. Измерения', optional: true},
  {kind: 'science', title: 'L4. Обработка', optional: true},
  {kind: 'training', title: 'L5. Обучение', optional: true},
];

export function engineOptions(engines) {
  return distinctTitles(engines.map(engine => ({
    value: engine.plugin_id,
    title: engine.capabilities?.title || engine.capabilities?.description?.split('\n')[0] || engine.name || engine.plugin_id,
  })), 'Модуль').map(({value, title}) => ({value, label: title}));
}
function scene(value) {
  return value?.type === 'ExperimentIntent' ? value.scenario : value?.type === 'ScenarioSnapshot' ? value : null;
}
function replaceScene(value, next) {
  return value.type === 'ExperimentIntent' ? {...value, scenario: next} : next;
}
function choices(value, catalogue, kind) {
  const current = scene(value);
  return current ? (catalogue?.engines || []).filter(engine => engine.kind === kind && engine.scenarios.includes(current.scenario)) : [];
}
function select(value, catalogue, kind, id) {
  const current = scene(value);
  const role = roles.find(item => item.kind === kind);
  if (!current || !role) throw new Error('Выберите научную задачу.');
  if (id && !choices(value, catalogue, kind).some(engine => engine.plugin_id === id)) throw new Error('Модуль не поддерживает эту задачу.');
  if (!id && !role.optional) throw new Error('Выберите установленный модуль.');
  if (kind === 'training') {
    const config = {...current.config};
    if (id) config.training_module = id; else delete config.training_module;
    return replaceScene(value, {...current, config});
  }
  const profile = {...current.profile, [kind]: id};
  if (!id && ['observation', 'science'].includes(kind)) Object.assign(profile, {observation: '', science: ''});
  return replaceScene(value, {...current, profile});
}
function settingsSchema(rule, value, catalogue) {
  const spec=rule['x-module-settings']; if(!spec)return rule;
  const properties={...rule.properties}, available=(catalogue?.engines || []).filter(engine=>
    engine.kind===spec.kind && engine.scenarios.includes(spec.scenario) &&
    (properties[spec.mode]?.enum || Object.keys(engine.capabilities?.optimizer_modes || {}))
      .some(mode=>Object.hasOwn(engine.capabilities?.optimizer_modes || {},mode)));
  const selected=value?.[spec.engine] ?? properties[spec.engine]?.default;
  const engine=available.find(item=>item.plugin_id===selected);
  properties[spec.engine]={...properties[spec.engine],enum:available.map(item=>item.plugin_id),
    'x-enum-labels':Object.fromEntries(engineOptions(available).map(item=>[item.value,item.label]))};
  const modes=engine?.capabilities?.optimizer_modes || {};
  properties[spec.mode]={...properties[spec.mode],enum:(properties[spec.mode]?.enum || Object.keys(modes)).filter(mode=>Object.hasOwn(modes,mode))};
  const mode=value?.[spec.mode] ?? properties[spec.mode]?.default;
  properties[spec.parameters]={...properties[spec.parameters],...(modes[mode] || {properties:{}})};
  return {...rule,properties};
}
export const moduleModel = {roles, choices, select, settingsSchema};
