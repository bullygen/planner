// Installed engine selection; no DOM adapters or global state.
const roles = [['outer', 'L1 · Оптимизация'], ['scheduler', 'L2 · Расписание'],
  ['twin', 'L3 · Цифровой двойник'], ['observation', 'L4 · Измерения'], ['science', 'L4 · Обработка'],
  ['training', 'L5 · Обучение']];
const own = (value, key) => Object.prototype.hasOwnProperty.call(value || {}, key);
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
  if (!current || !roles.some(role => role[0] === kind)) throw new Error('Выберите научную задачу.');
  if (id && !choices(value, catalogue, kind).some(engine => engine.plugin_id === id)) throw new Error('Модуль не поддерживает эту задачу.');
  if (!id && !['observation', 'science', 'training'].includes(kind)) throw new Error('Выберите установленный модуль.');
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
    'x-enum-labels':Object.fromEntries(available.map(item=>[item.plugin_id,
      item.capabilities?.title || item.capabilities?.description?.split('\n')[0] || item.name || item.plugin_id]))};
  const modes=engine?.capabilities?.optimizer_modes || {};
  properties[spec.mode]={...properties[spec.mode],enum:(properties[spec.mode]?.enum || Object.keys(modes)).filter(mode=>Object.hasOwn(modes,mode))};
  const mode=value?.[spec.mode] ?? properties[spec.mode]?.default;
  properties[spec.parameters]={...properties[spec.parameters],...(modes[mode] || {properties:{}})};
  return {...rule,properties};
}
export const moduleModel = {choices, select, settingsSchema};
