/* Выбор карты/станции: DOM double, без браузера, сети и научных расчётов. */
'use strict';
const GLib = imports.gi.GLib;
const ByteArray = imports.byteArray;
const source = ByteArray.toString(GLib.file_get_contents('src/app/backend/aps_app/ui/app.js')[1]);
new Function(source);
function check(value, message) { if (!value) throw new Error(message); }
const elements = {};
const element = id => elements[id] ||= {value: '', children: [], hidden: false, disabled: false,
  replaceChildren() { this.children = []; }, append(...items) { this.children.push(...items); }};
const state = {tab: 'science', projectId: 'project', selected: {name: 'science'}, telemetry: null};
element('plot-kind').value = 'antenna_sky';
let resolve;
const pending = () => new Promise(r => { resolve = r; });
const controls = source.slice(source.indexOf('function updatePlotControls(){'), source.indexOf('async function loadTelemetry(){'));
const load = source.slice(source.indexOf('async function loadAntennaQuality(){'), source.indexOf('function renderTelemetryField(){'));
const ui = new Function('$','state','api','projectURL','node', controls + load + '\nreturn {updatePlotControls,loadAntennaQuality};')(
  element, state, pending, path => path, (tag, text) => ({tag, text, value: ''}));
const loop = new GLib.MainLoop(null, false);
(async () => {
  ui.updatePlotControls();
  check(!element('antenna-sky-field-label').hidden && element('show-plot').disabled, 'No stale chart before metadata');
  const first = ui.loadAntennaQuality();
  resolve({sky_status: 'computed', station_ids: ['A', 'B']});
  await first;
  check(element('antenna-sky-field').children.map(x => x.value).join(',') === 'celestial,station:A,station:B', 'ICRF and station choices');
  check(!element('show-plot').disabled && element('antenna-sky-field').value === 'celestial', 'Choose saved coordinates');
  state.antennaQuality = null; state.antennaQualityObject = null;
  const stale = ui.loadAntennaQuality();
  state.selected = {name: 'other'};
  resolve({sky_status: 'computed', station_ids: ['stale']});
  await stale;
  check(state.antennaQuality === null, 'Old result cannot replace selected object');
  const missing = ui.loadAntennaQuality();
  resolve({sky_status: 'not_configured', station_ids: []});
  let rejected = false;
  try { await missing; } catch(error) { rejected = error.message.includes('sky_coverage'); }
  check(rejected, 'Instruction for missing science configuration');
  element('plot-kind').value = 'resources'; ui.updatePlotControls();
  check(element('antenna-sky-field-label').hidden && !element('plot-field-label').hidden, 'Independent telemetry control');
  print('Antenna quality GUI: PASS (syntax, saved coordinates, request race, missing configuration)');
})().catch(error => { printerr(error.stack); imports.system.exit(1); }).finally(() => loop.quit());
loop.run();
