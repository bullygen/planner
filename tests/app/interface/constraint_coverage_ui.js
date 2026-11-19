/* DOM fixture: чтение, страницы и смена контекста, без сервера/моделей. */
'use strict';
const GLib = imports.gi.GLib, ByteArray = imports.byteArray;
const source = ByteArray.toString(GLib.file_get_contents('src/app/backend/aps_app/ui/constraint_coverage.js')[1]);
const app = ByteArray.toString(GLib.file_get_contents('src/app/backend/aps_app/ui/app.js')[1]);
new Function(app);
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.textContent = ''; this.events = {}; }
  append(...values) { this.children.push(...values); }
  replaceChildren(...values) { this.children = values; }
  addEventListener(name, fn) { this.events[name] = fn; }
}
const document = {createElement: tag => new Element(tag)};
const coverage = new Function('document', source + ';return ConstraintCoverage;')(document);
function check(value, message) { if (!value) throw new Error(message); }
const root = new Element('div'), requests = [];
let context = {projectId: 'project space', selected: {type: 'ScenarioSnapshot', name: 'snapshot/one'}};
const pending = [];
const view = coverage.attach({host: root, context: () => context, request: url => {
  requests.push(url); return new Promise((resolve, reject) => pending.push({resolve, reject}));
}});
const [, status, refresh, previous, next, output] = root.children;
const report = (offset = 0) => ({context_ref: context.selected.name, offset, page_size: 100,
  counts: {without_owner: 101}, items: {without_owner: [{name: '<unsafe>', reference: 'rule'}]}});

async function run() {
  check(requests.length === 0, 'no automatic scan on selection');
  const first = refresh.events.click();
  check(requests[0].includes('project%20space') && requests[0].includes('snapshot%2Fone'), 'encoded context');
  pending.shift().resolve(report()); await first;
  check(!next.disabled && previous.disabled, 'pagination boundaries');
  check(output.children.some(x => x.textContent.includes('<unsafe>')), 'user data stays text');
  const page = next.events.click();
  check(requests[1].includes('offset=100'), 'next offset');
  pending.shift().resolve(report(100)); await page;
  check(next.disabled && !previous.disabled, 'last page');
  const stale = refresh.events.click();
  context = {projectId: 'new-project', selected: {type: 'ConstraintSpec', name: 'library-rule'}};
  view.reset();
  pending.shift().resolve(report()); await stale;
  check(output.children.length === 0 && !status.textContent.includes('Сохранённый объект:'), 'stale response discarded');
  const library = refresh.events.click();
  check(!requests.at(-1).includes('object_name='), 'library view has no guessed scenario');
  pending.shift().reject(new Error('read failed')); await library;
  check(status.textContent === 'read failed' && !refresh.disabled, 'error can be retried');
  print('constraint_coverage_ui: 6 cases passed');
}
const loop = new GLib.MainLoop(null, false);
let failed = false;
run().catch(error => { failed = true; printerr(error.stack || error); }).finally(() => loop.quit());
loop.run();
if (failed) imports.system.exit(1);
