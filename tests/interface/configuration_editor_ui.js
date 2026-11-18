/* Малые случаи working-copy/diff, без вычислений сценария и materialize. */
'use strict';
const GLib = imports.gi.GLib, ByteArray = imports.byteArray;
const read = path => ByteArray.toString(GLib.file_get_contents(path)[1]);
function check(value, message) { if (!value) throw new Error(message); }
new Function(read('src/app/backend/aps_app/ui/configuration_help.js'))();
new Function(read('src/app/backend/aps_app/ui/configuration_editor.js'))();
new Function(read('src/app/backend/aps_app/ui/app.js'));
const diff = ConfigurationEditor;
check(diff.page({a: 1, b: 2}, {b: 2, a: 1}).total === 0, 'key ordering ignored');
const before = {kept: null, removed: false, 'a/~': {x: [1, 2]}, empty: []};
const after = {kept: null, 'a/~': {x: [1, 3, 4]}, empty: {}, added: {value: 5}};
const result = diff.page(before, after);
check(result.total === 5 && result.counts.added === 2 && result.counts.removed === 1 && result.counts.changed === 2, 'structural difference counts');
check(result.rows.some(row => row.pointer === '/a~1~0/x/1' && row.before === 2 && row.after === 3), 'pointer escaping and array index');
check(result.rows.some(row => row.pointer === '/empty' && row.kind === 'changed'), 'empty object differs from empty array');
check(diff.page([0, 0, 0, 0, 0], [1, 1, 1, 1, 1], 1, 2).rows.map(row => row.path[0]).join(',') === '2,3', 'pagination does not drop changes');
check(diff.preview(null) === 'null' && diff.preview(diff.missing).includes('отсутствует'), 'null distinct from absent');
check(diff.preview('x'.repeat(210)).includes('210 символов'), 'long string bounded preview');
check(diff.page(JSON.parse('{"__proto__": 1}'), JSON.parse('{"__proto__": 2}')).rows[0].pointer === '/__proto__', 'prototype key is ordinary data');

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.value = ''; this.open = false; this.textContent = ''; }
  append(...values) { this.children.push(...values); }
  replaceChildren(...values) { this.children = values; }
  addEventListener(event, fn) { this.listeners[event] = fn; }
  setAttribute(key, value) { this[key] = value; }
  focus() {}
  setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
}
globalThis.document = {createElement: tag => new Element(tag)};
globalThis.fetch = () => { throw new Error('Diff must not fetch or materialize'); };
const editor = new Element('textarea'), host = new Element('div'), save = new Element('button');
let canWrite = true;
const widget = diff.attach({editor, host, saveButton: save, catalogue: () => ({configuration_types: ['ScenarioGeneratorConfig']}), canWrite: () => canWrite});
const original = Object.freeze({type: 'ScenarioGeneratorConfig', name: 'config', config: Object.freeze({limit: 2}),
  payload_refs: Object.freeze({arrays: Object.freeze({sha256: 'lazy-ref'})})});
widget.load(original);
check(save.disabled && !widget.dirty(), 'unchanged disabled');
const changed = JSON.parse(editor.value); changed.config.limit = 3;
editor.value = JSON.stringify(changed); widget.refresh();
check(widget.dirty() && !save.disabled, 'changed editable configuration');
check(ConfigurationHelp.parseEditor(editor) === ConfigurationHelp.parseEditor(editor), 'shared parse cache');
const prepared = widget.prepareSave(['config'], 123);
check(prepared.name === 'config-v123' && prepared.config.limit === 3, 'new version payload');
check(original.config.limit === 2 && JSON.parse(editor.value).name === 'config', 'snapshot and working name unchanged');
check(prepared.payload_refs.arrays.sha256 === 'lazy-ref', 'artifact remains reference');
const details = host.children.find(child => child.tag === 'details'); details.open = true; details.listeners.toggle();
const tbody = details.children[1].children[0].children[1];
check(tbody.children.length === 1, 'one changed value rendered');
tbody.children[0].children[0].children[0].listeners.click();
check(editor.value.slice(editor.selectionStart, editor.selectionEnd) === '3', 'diff row navigates to working value');
widget.load({...original}, {preserve: true});
check(JSON.parse(editor.value).config.limit === 3, 'server refresh preserves draft');
widget.load({...original, config: {limit: 4}}, {preserve: true});
check(save.disabled && host.children[1].textContent.includes('изменилась на сервере'), 'stale original cannot be silently saved');
const reset = host.children[2].children[0]; reset.listeners.click();
check(JSON.parse(editor.value).config.limit === 4 && !widget.dirty(), 'reset loads updated original');
editor.value = JSON.stringify({...original, config: {limit: 5}}); widget.refresh();
widget.load({...original, config: {limit: 6}}, {preserve: true});
editor.value = JSON.stringify({...original, config: {limit: 4}}); widget.refresh();
check(!reset.disabled && save.disabled, 'reverting draft still allows loading changed server baseline');
reset.listeners.click();
check(JSON.parse(editor.value).config.limit === 6, 'updated baseline available after manual revert');
editor.value = '{"broken":'; widget.refresh(); check(save.disabled && widget.dirty(), 'syntax error blocks save, remains dirty');
reset.listeners.click(); check(!widget.dirty(), 'recover source after invalid JSON');
widget.load({type: 'ScenarioGeneratorConfig', name: 'new', config: {}}, {template: true});
check(!save.disabled && widget.prepareSave([], 123).name === 'new', 'new template has no stored baseline');
check(widget.load(original, {preserve: true}) === false && widget.prepareSave([], 123).name === 'new', 'refresh preserves new template');
check(widget.load(null, {preserve: true}) === false && widget.prepareSave([], 123).name === 'new', 'refresh with no selection preserves new template');
canWrite = false; widget.refresh(); check(save.disabled, 'viewer cannot save');
canWrite = true; widget.load({type: 'TwinRunResult', name: 'result', success: true});
editor.value = JSON.stringify({type: 'ScenarioGeneratorConfig', name: 'forged', config: {}}); widget.refresh();
check(save.disabled, 'computed original stays read-only even after changing type');
widget.load(null); check(!widget.dirty() && save.disabled, 'cleared selection releases active copy');
print('Configuration editor GUI: PASS (diff, pagination, original immutability, drafts, stale versions, roles, lazy refs, no fetch)');

// Отключение learned L1/L2 — две обычные правки EngineProfile. Физика,
// ссылки на модель и её статус не перезаписываются редактором.
const modelEditor=new Element('textarea'),modelHost=new Element('div'),modelSave=new Element('button');
const modelWidget=ConfigurationEditor.attach({editor:modelEditor,host:modelHost,saveButton:modelSave,
 catalogue:()=>({configuration_types:['ExperimentIntent']}),canWrite:()=>true});
const learnedInput={type:'ExperimentIntent',name:'learned-input',scenario:{type:'ScenarioSnapshot',scenario:'laboratory',
 profile:{type:'EngineProfile',scheduler:'learned',outer:'learned',twin:'instrument-twin',observation:'instrument-data',science:'instrument-science'},
 config:{initial_state:{temperature_k:20},resources:{remaining:5},learned_scheduler:{model_entry:'production-model'},learned_outer:{model_entry:'production-model'}}},
 goals:{items:{measurement:{duration_s:1}}}};
const originalLearned=JSON.stringify(learnedInput);modelWidget.load(learnedInput);
const classicalInput=JSON.parse(modelEditor.value);classicalInput.scenario.profile.scheduler='gds';classicalInput.scenario.profile.outer='nsga';
modelEditor.value=JSON.stringify(classicalInput);modelWidget.refresh();
const profileDiff=ConfigurationEditor.page(learnedInput,classicalInput);
check(profileDiff.total===2&&profileDiff.rows.every(row=>['/scenario/profile/scheduler','/scenario/profile/outer'].includes(row.pointer)),'Only selected engine IDs changed');
const savedClassical=modelWidget.prepareSave(['learned-input'],123);
check(savedClassical.name==='learned-input-v123'&&JSON.stringify(savedClassical.scenario.config)===JSON.stringify(learnedInput.scenario.config),'Physical inputs and inactive model settings preserved');
check(JSON.stringify(learnedInput)===originalLearned,'Previous execution input unchanged');

