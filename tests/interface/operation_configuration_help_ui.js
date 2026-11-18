/* Фактический catalogue: аргументы операций, typed JSON, сценарные события. */
'use strict';
const GLib = imports.gi.GLib, ByteArray = imports.byteArray;
const read = path => ByteArray.toString(GLib.file_get_contents(path)[1]);
function check(value, message) { if (!value) throw new Error(message); }
new Function(read('src/app/backend/aps_app/ui/configuration_help.js'))();
const help = ConfigurationHelp, catalogue = JSON.parse(read(ARGV[0]));
function describe(root, path, operation, scenario = '') {
  const context = help.contextAt(root, path, (catalogue.tasks?.[operation]?'task:':'operation:') + operation, scenario, catalogue.fields);
  return help.describe(catalogue, context);
}
for (const operation of ['schedule', 'infer', 'dataset', 'generate_training_instances', 'refine_mission']) {
  const row = describe({}, [], operation);
  check(row.coverage === 'documented' && row.description.includes('Аргументы не требуются'), 'parameterless ' + operation);
}
check(describe({}, [], 'register_model').description.includes('успешного benchmark'), 'registration requires comparison');
check(describe({benchmark:'saved'}, ['benchmark'], 'register_model').coverage === 'documented', 'registration evidence has field help');
const operationFunction=read('src/app/backend/aps_app/ui/app.js').split('\n').find(line=>line.startsWith('function operationInputAllowed('));
const allowed=new Function('state',operationFunction+';return operationInputAllowed;')({catalogue});
check(allowed('benchmark',{type:'TrainingRun'}), 'GUI compares TrainingRun before registry');
check(allowed('register_model',{type:'TrainingRun'}), 'GUI registers checked TrainingRun');
check(!allowed('benchmark',{type:'DataProduct'}), 'unrelated product is not a model');
const typed = {entity: {type: 'ExperimentIntent', scenario: {type: 'ScenarioSnapshot', scenario: 'spacecraft', config: {
  momentum_management: {template: {wheel_residual_limits_nms: [0.01, 0.02]}}
}}}};
const path = ['entity', 'scenario', 'config', 'momentum_management', 'template', 'wheel_residual_limits_nms', 1];
let context = help.contextAt(typed, path, 'operation:configure', '', catalogue.fields);
check(context.owner === 'ScenarioSnapshot' && context.base.join('/') === 'entity/scenario', 'nearest typed argument');
check(help.describe(catalogue, context).unit === 'N·m·s', 'typed argument physical units');
const candidates = help.searchable(catalogue, typed, context);
check(candidates.some(row => row.base.join('/') === 'entity/scenario' && row.path.at(-1) === 'wheel_residual_limits_nms'), 'search navigates typed operation argument');
check(!candidates.some(row => row.scenarios.includes('antennaarray') && !row.scenarios.includes('spacecraft')), 'typed context excludes antenna-only fields');
typed.entity.scenario.config.untyped = {type: 'gaussian', value: 1};
context = help.contextAt(typed, ['entity','scenario','config','untyped','value'], 'operation:configure', '', catalogue.fields);
check(context.owner === 'ScenarioSnapshot', 'arbitrary model type is not MSB type');
const event = {event: {type: 'station_outage', station_ids: ['A'], at_utc: '2026-10-09T00:00:00Z', end_utc: '2026-10-09T00:01:00Z'}};
let row = describe(event, ['event','type'], 'apply_antenna_event', 'antennaarray');
check(row.coverage === 'documented' && row.description.includes('привод управляем'), 'station outage semantics');
check(describe(event, ['event','type'], 'apply_antenna_event', 'spacecraft').coverage !== 'documented', 'event scenario isolation');
const window = {windows: [{quantum_s: 60, allowed_modes: ['point']}]};
check(describe(window, ['windows',0,'quantum_s'], 'allocate_mission', 'spacecraft').unit === 's', 'delegated mission argument');
check(describe(window, ['windows',0,'allowed_modes'], 'allocate_antenna_windows', 'antennaarray').coverage !== 'documented', 'no spacecraft modes in antenna calendar');
check(describe({proposal:{cadence_s: 60}}, ['proposal','cadence_s'], 'generate_antenna_candidates', 'antennaarray').unit === 's', 'nested forwarded proposal');
check(describe({max_mean_projection_m: 1e8}, ['max_mean_projection_m'], 'search_orbit_windows', 'svlbi').unit === 'm', 'orbital projection units');
check(describe({changes:[{patch:{start_s:30}}]}, ['changes',0,'patch','start_s'], 'edit').unit === 's', 'manual edit is seconds');
check(describe({variables:[{bounds:[1,3]}]}, ['variables',0,'bounds',1], 'optimize').unit === 'единица переменной', 'L1 bounds preserve quantity-specific units');
check(describe({invented: 1}, ['invented'], 'schedule').coverage === 'missing', 'operation summary does not legitimize unknown arguments');
print('Operation help: PASS (MSB kwargs, typed inputs/search, no-argument operations, scenario isolation, event semantics, units)');
