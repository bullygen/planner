/* Малые проверки JSON navigation и сценарной справки; без сервера и расчётов. */
'use strict';
const GLib = imports.gi.GLib, ByteArray = imports.byteArray;
const read = path => ByteArray.toString(GLib.file_get_contents(path)[1]);
function check(value, message) { if (!value) throw new Error(message); }
new Function(read('src/app/backend/aps_app/ui/app.js'));
new Function(read('src/app/backend/aps_app/ui/configuration_help.js'))();
const help = ConfigurationHelp;
const root = {type: 'ExperimentIntent', scenario: {type: 'ScenarioSnapshot', scenario: 'antennaarray', config: {
  stations: [{station_id: 'one', settle_s: 2}, {station_id: 'two', settle_s: 3}],
  science: {type: 'gaussian', value: 5}, 'escaped/~': {text: 'строка с \\" и скобкой }'}
}}};
const text = JSON.stringify(root, null, 2);
const path = ['scenario', 'config', 'stations', 1, 'settle_s'];
const span = help.locate(text, 0, path);
check(JSON.stringify(help.locate(text, span.start).path) === JSON.stringify(path), 'exact second station, value cursor');
check(text.slice(span.start, span.end) === '3', 'exact value range');
check(JSON.stringify(help.locate(text, span.keyStart + 2).path) === JSON.stringify(path), 'key cursor');
const escaped = ['scenario', 'config', 'escaped/~', 'text'];
const escapedSpan = help.locate(text, 0, escaped);
check(JSON.parse(text.slice(escapedSpan.start, escapedSpan.end)) === root.scenario.config['escaped/~'].text, 'escaped strings');
const known = {ExperimentIntent: {}, ScenarioSnapshot: {}};
let context = help.contextAt(root, path, null, '', known);
check(context.owner === 'ScenarioSnapshot' && context.scenario === 'antennaarray', 'nested MSB owner/scenario');
check(JSON.stringify(context.path) === JSON.stringify(['config', 'stations', 1, 'settle_s']), 'relative path');
check(help.contextAt(root, ['scenario', 'config', 'science', 'value'], null, '', known).owner === 'ScenarioSnapshot', 'physical type is not MSB type');
check(help.contextAt({type: 1}, []).owner === '', 'invalid MSB type does not masquerade as JSON syntax error');
const row = {owner: 'ScenarioSnapshot', scenarios: ['antennaarray'], path: ['config', 'stations', '*', 'settle_s'],
  description: 'Время установления', unit: 's', layer: 'L3', guide: 'L3_simulator/antenna/simulator.md'};
const spacecraft = {...row, path: ['config', 'resources', 'battery', 'capacity_ah'], scenarios: ['spacecraft', 'svlbi'], description: 'Ёмкость АКБ'};
const catalogue = {manual_url: '/reference/manual/README.html', fields: known,
  configuration_help: {entries: [row, spacecraft]}, field_descriptions: {ScenarioSnapshot: {config: 'Физические входы'}}};
check(help.describe(catalogue, context).unit === 's', 'unit and explicit description');
check(help.relevant(catalogue, context).length === 1, 'no spacecraft resources for antenna');
check(help.describe(catalogue, {...context, scenario: 'svlbi'}).coverage === 'section', 'do not call antenna kinematics spacecraft model');
check(help.describe(catalogue, {...context, path: ['config', 'undocumented']}).coverage === 'section', 'unknown key does not inherit full coverage');
check(help.describe(catalogue, {...context, path: ['unknown']}).coverage === 'missing', 'missing description explicit');
check(help.firstPath(root, ['scenario', 'config', 'stations', '*', 'settle_s']).join('/') === 'scenario/config/stations/0/settle_s', 'wildcard locates existing value');
check(help.firstPath(root, ['scenario', '__proto__']) === null, 'no prototype traversal');
check(help.searchable(catalogue, root, help.contextAt(root, [], null, '', known))[0].base.join('/') === 'scenario', 'find nested scenario fields from root');

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.value = ''; this.selectionStart = 0; this.textContent = ''; }
  append(...values) { this.children.push(...values); if (this.tag === 'select' && !this.value && values.length) this.value = values[0].value; }
  replaceChildren(...values) { this.children = values; if (this.tag === 'select') this.value = ''; }
  addEventListener(event, fn) { this.listeners[event] = fn; }
  focus() {}
  setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
}
globalThis.document = {createElement: tag => new Element(tag)};
const editor = new Element('textarea'), host = new Element('div');
editor.value = text; editor.selectionStart = span.start;
const ui = help.attach({editor, host, catalogue: () => catalogue});
ui.refresh();
check(host.children.some(child => child.textContent.includes('Время установления')), 'render selected description');
check(host.children.some(child => child.textContent.includes('Единицы: s')), 'render units');
check(host.children.some(child => child.tag === 'a' && child.href === '/reference/manual/docs/planner/L3_simulator/antenna/simulator.html'), 'library guide uses planner documentation root');
const list = host.children.find(child => child.className === 'parameter-list');
list.children[0].listeners.click();
check(editor.value === text && text.slice(editor.selectionStart, editor.selectionEnd) === '2', 'navigation does not modify input');
editor.value = '{"broken":'; ui.refresh();
check(host.children.some(child => child.textContent.includes('Исправьте синтаксис JSON')), 'invalid working copy has no stale help');
check(list.children.length === 0, 'invalid JSON clears search matches');
editor.value = text; editor.selectionStart = span.start; ui.refresh();
check(list.children.length === 1, 'recover after fixing JSON');
const training = new Element('textarea'), trainingHost = new Element('div'); training.value = '{"configuration": {"cpu_threads": 2}}';
let available = [['train', 'Обучить модель']];
const opUI = help.attach({editor: training, host: trainingHost, catalogue: () => catalogue, operations: () => available});
opUI.refresh(); available = [['benchmark', 'Сравнить модель']]; opUI.refresh();
check(trainingHost.children[0].children[0].value === 'benchmark', 'operation choices follow current MSB catalogue');
print('Configuration help GUI: PASS (paths, arrays, escaping, scopes, units, unknown keys, invalid JSON, navigation, operations)');
