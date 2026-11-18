/* Настоящая metadata catalogue → курсор/owner/scenario; без физических расчётов. */
'use strict';
const GLib = imports.gi.GLib, ByteArray = imports.byteArray;
const read = path => ByteArray.toString(GLib.file_get_contents(path)[1]);
function check(value, message) { if (!value) throw new Error(message); }
new Function(read('src/app/backend/aps_app/ui/configuration_help.js'))();
const help = ConfigurationHelp, catalogue = JSON.parse(read(ARGV[0]));
const root = {type: 'ExperimentIntent', scenario: {type: 'ScenarioSnapshot', scenario: 'spacecraft', config: {
  calibration: {selection_order: ['omitted_priority', 'slew_s'], contracts: {cal: {required_exposure_s: 20}}},
  momentum_management: {template: {policy: 'nominal', wheel_residual_limits_nms: [0.01, 0.02, 0.03, 0.04]}},
}}, goals: {type: 'Goals', items: {science: {type: 'ObservationGoal', parameters: {
  calibration_request: {minimum_flux_jy: {GP2: 1}, min_gap_s: 2},
}}}}};
function at(value, path, scenario = '', owner = null) {
  const text = JSON.stringify(value, null, 2), location = help.locate(text, 0, path);
  check(location, 'existing JSON cursor target');
  const located = help.locate(text, location.start).path;
  check(JSON.stringify(located) === JSON.stringify(path), 'cursor resolves exact field');
  return help.describe(catalogue, help.contextAt(value, located, owner, scenario, catalogue.fields));
}
let row = at(root, ['scenario', 'config', 'calibration', 'selection_order', 1]);
check(row.coverage === 'documented' && row.description.includes('omitted_priority'), 'Single Dish selection policy');
row = at(root, ['scenario', 'config', 'calibration', 'contracts', 'cal', 'required_exposure_s']);
check(row.unit === 's' && row.scenarios.join(',') === 'spacecraft', 'dynamic source ID and Single Dish scope');
row = at(root, ['goals', 'items', 'science', 'parameters', 'calibration_request', 'minimum_flux_jy', 'GP2']);
check(row.owner === 'ObservationGoal' && row.unit === 'Jy', 'nearest typed goal and keyed flux threshold');
row = at(root, ['goals', 'items', 'science', 'parameters', 'calibration_request', 'min_gap_s']);
check(row.unit === 's' && row.scenarios.join(',') === 'spacecraft', 'Single Dish gap');
row = at(root, ['scenario', 'config', 'momentum_management', 'template', 'wheel_residual_limits_nms', 2]);
check(row.unit === 'N·m·s' && row.scenarios.includes('svlbi'), 'vector element inherits physical unit');
row = at(root, ['scenario', 'config', 'momentum_management', 'template', 'policy']);
check(row.description.includes('правило задания') && row.description.includes('mm/s'), 'project policy retains units and origin');
row = at(root, ['scenario', 'config', 'momentum_management', 'template', 'policy'], 'antennaarray');
check(row.coverage !== 'documented', 'antenna does not acquire spacecraft dump policy');

const svlbi = {type: 'ScenarioSnapshot', scenario: 'svlbi', config: {
  svlbi_calibration: {selection_order: ['slew_s'], contracts: {cal: {duration_s: 30}}},
}};
row = at(svlbi, ['config', 'svlbi_calibration', 'selection_order', 0]);
check(row.description.includes("['slew_s']") && !row.description.includes('omitted_priority'), 'independent SVLBI policy');
row = at(svlbi, ['config', 'svlbi_calibration', 'contracts', 'cal', 'duration_s']);
check(row.unit === 's' && row.scenarios.join(',') === 'svlbi', 'SVLBI scan contract');

const standalone = {type: 'DataProduct', format_id: 'calibration-catalogue-1.0', data: {sources: [{measurements: {GP2: {
  quantity_evidence: {flux_jy: {support_epochs_utc: ['2026-10-01T00:00:00Z']}},
}}}]}};
row = at(standalone, ['data','sources', 0, 'measurements', 'GP2', 'quantity_evidence', 'flux_jy', 'support_epochs_utc', 0], 'spacecraft');
check(row.owner === 'DataProduct' && row.unit === 'UTC', 'standalone catalogue with explicit scenario');
row = at({requests: [{frequency_hz: 4e10}]}, ['requests', 0, 'frequency_hz'], 'svlbi', 'task:refresh_calibration_flux');
check(row.unit === 'Hz' && row.coverage === 'documented', 'operation field uses actual catalogue metadata');
root.scenario.config.momentum_management.invented_score = 12;
row = at(root, ['scenario', 'config', 'momentum_management', 'invented_score']);
check(row.coverage === 'section', 'unknown key still has no invented definition');
for (const scenario of ['spacecraft', 'svlbi']) {
  const value = {type: 'ScenarioSnapshot', scenario, config: {resources: {solar_array: {
    area_m2: 8.17, solar_irradiance_w_m2: 1361, illumination_model: 'sun_tracking_unshadowed'
  }}}};
  const area = at(value, ['config', 'resources', 'solar_array', 'area_m2']);
  const flux = at(value, ['config', 'resources', 'solar_array', 'solar_irradiance_w_m2']);
  const model = at(value, ['config', 'resources', 'solar_array', 'illumination_model']);
  check(area.unit === 'm²' && flux.unit === 'W/m²', 'solar physical units');
  check(model.description.includes('отсутствие затенения'), 'sun tracking assumption is visible');
  check(!area.scenarios.includes('antennaarray'), 'solar model belongs only to spacecraft');
  value.config.orientation = {max_anti_body_angle_deg: {Sun: 80, Earth: 80, Moon: 80},
    shield_face_constraints: [{name: 'face', body: 'Sun', normal_body: [0, 1, 0], minimum_incidence_angle_deg: 30}]};
  const bodyLimit = at(value, ['config', 'orientation', 'max_anti_body_angle_deg', 'Sun']);
  const faceLimit = at(value, ['config', 'orientation', 'shield_face_constraints', 0, 'minimum_incidence_angle_deg']);
  check(bodyLimit.unit === 'deg' && faceLimit.unit === 'deg', 'orientation and shield angle units');
  check(faceLimit.guide === 'L3_simulator/spacecraft/simulator.md', 'orientation guide is linked');
  const goal = {type: 'ObservationGoal', parameters: {roll_offset_rad: .3}};
  const roll = at(goal, ['parameters', 'roll_offset_rad'], scenario);
  check(roll.unit === 'rad' && roll.guide === 'L3_simulator/spacecraft/simulator.md', 'roll metadata and physical guide');
}
const fieldGoal = {type: 'ObservationGoal', parameters: {instrument_contract: {scan: {
  position_angle_rad: .8, field_axis_body: [0, 0, 1], position_angle_frame: 'ICRF_north_through_east',
}}, ground_links: [{mount: {max_direction_rate_deg_s: .25}}]}};
row = at(fieldGoal, ['parameters', 'instrument_contract', 'scan', 'position_angle_rad'], 'spacecraft');
check(row.unit === 'rad' && row.description.includes('севера к востоку'), 'BKNA celestial angle');
row = at(fieldGoal, ['parameters', 'ground_links', 0, 'mount', 'max_direction_rate_deg_s'], 'svlbi');
check(row.unit === 'deg/s' && row.description.includes('результирующей') && row.guide.endsWith('DOWNLINK.md'), 'VIRK resultant rate');
row = at(fieldGoal, ['parameters', 'ground_links', 0, 'mount', 'max_direction_rate_deg_s'], 'antennaarray');
check(row.coverage !== 'documented', 'VIRK is not a ground antenna axis limit');
row = at({type:'ObservationGoal',parameters:{routine_clock_origin_s:10}}, ['parameters','routine_clock_origin_s'], 'laboratory.detector');
check(row.unit === 's' && row.guide === 'L2_scheduler/README.md', 'generic routine clock supports unknown instruments');
print('Calibration/propulsion/field help: PASS (backend metadata, nested owners, keyed contracts, scenario isolation, units, operations)');

check(help.contextAt({type:"ScenarioSnapshot",scenario:"laboratory",config:{voltage:2}},["config","voltage"]).scenario==="laboratory","Unknown scenario context remains available without adding a core label");
