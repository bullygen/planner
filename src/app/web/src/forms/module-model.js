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
function choices(catalogue, domain, kind, instrument = false) {
  return engineOptions(catalogue.engines.filter(engine =>
    engine.kind === kind && engine.domains.includes(domain) &&
    (kind !== 'observation' || Boolean(engine.capabilities?.instrument_selection) === instrument)));
}

function select(value, kind, id) {
  const current = value.snapshot;
  if (kind === 'training') {
    const config = {...current.config};
    if (id) config.training_module = id; else delete config.training_module;
    return {...value, snapshot: {...current, config}};
  }
  const profile = {...current.profile, [kind]: id};
  if (!id && ['observation', 'science'].includes(kind)) Object.assign(profile, {observation: '', science: ''});
  return {...value, snapshot: {...current, profile}};
}

function settingsSchema(rule, value, catalogue) {
  const spec=rule['x-module-settings']; if(!spec)return rule;
  const properties={...rule.properties}, available=(catalogue?.engines || []).filter(engine=>
    engine.kind===spec.kind && engine.domains.includes(spec.domain) &&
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
