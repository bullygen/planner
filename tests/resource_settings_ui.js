/* Малый тест GUI через GJS: DOM double, без браузера, сервера и научных задач. */
'use strict';
const GLib = imports.gi.GLib;
const ByteArray = imports.byteArray;
function source(path) {
  const installed = GLib.getenv('APS_TEST_PACKAGE_ROOT');
  if (installed && path.startsWith('src/mission_planner/')) path = installed + path.slice('src/mission_planner'.length);
  return ByteArray.toString(GLib.file_get_contents(path)[1]);
}
function check(value, message) { if (!value) throw new Error(message); }
new Function(source('src/mission_planner/ui/app.js')); // Проверка синтаксиса общего клиента.
const elements = new Map(), listeners = new Map(), persisted = new Map();
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.max = ''; this.min = ''; this.value = ''; }
  set id(value) { this.identifier = value; elements.set(value, this); }
  get id() { return this.identifier; }
  get valueAsNumber() { return this.value === '' ? NaN : Number(this.value); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  querySelector() { return this.submit || (this.submit = new Element('button')); }
  addEventListener(event, fn) { listeners.set(this.id + ':' + event, fn); }
  checkValidity() { return Number.isFinite(this.valueAsNumber) && this.valueAsNumber >= Number(this.min) &&
    (this.max === '' || this.valueAsNumber <= Number(this.max)) && (this.step !== '1' || Number.isInteger(this.valueAsNumber)); }
  reportValidity() { return this.checkValidity(); }
}
const $ = id => { if (!elements.has(id)) { const el = new Element('div'); el.id = id; } return elements.get(id); };
const node = tag => new Element(tag);
const state = {user: {username: 'admin', role: 'admin'}};
const defaults = {rss_bytes: 8 * 1024 ** 3, cpu_count: 1, wall_time_s: 86400, cpu_time_s: 345600, simulator_calls: 10000, cancel_grace_s: 30};
let settings = {policies: {worker: {...defaults}, trainer: {...defaults}},
  ceilings: {worker: {rss_bytes: 32 * 1024 ** 3, cpu_count: 8}, trainer: {rss_bytes: 64 * 1024 ** 3, cpu_count: 16}},
  heavy_operations: ['evaluate', 'train', 'run_task'], training_operations: ['train'],
  task_kinds: {laboratory_copy: 'worker', laboratory_second_pool: 'trainer'}, revision: 'initial'};
let startup;
const api = async (url, options) => {
  if (options?.method === 'PUT') {
    check(url === '/api/admin/resources' && options.json.revision === settings.revision, 'policy revision');
    settings = {...settings, policies: options.json.policies, revision: 'next'};
  }
  return JSON.parse(JSON.stringify(settings));
};
const client = new Function('state', '$', 'api', 'node', 'canWrite', 'tab', 'notify', 'guard', 'document', 'localStorage',
  source('src/mission_planner/ui/resources.js') + '\nreturn {refreshResourceSettings, resourceAttributes, resourceSummary};')(
  state, $, api, node, () => state.user.role !== 'viewer', () => {}, () => {}, fn => fn,
  {addEventListener: (event, fn) => { startup = fn; }},
  {getItem: key => persisted.get(key) || null, setItem: (key, value) => persisted.set(key, value)});
startup();
async function run() {
  await client.refreshResourceSettings();
  $('job-resource-worker-rss_bytes').value = '1';
  $('job-resource-trainer-rss_bytes').value = '2';
  await listeners.get('job-resources-form:submit')({preventDefault() {}});
  check(JSON.parse(persisted.get('aps:resources:admin')).worker.rss_bytes === 1024 ** 3, 'persist GiB as bytes');
  check(client.resourceAttributes('evaluate', {}).compute_budget.rss_bytes === 1024 ** 3, 'worker budget');
  check(client.resourceSummary(client.resourceAttributes('evaluate', {}).compute_budget).includes('1 ГиБ'), 'job card budget');
  check(client.resourceAttributes('train', {}).compute_budget.rss_bytes === 2 * 1024 ** 3, 'trainer budget');
  check(client.resourceAttributes('run_task', {task: 'laboratory_second_pool'}).compute_budget.rss_bytes === 2 * 1024 ** 3,
    'unknown plugin task selects declared trainer pool');
  check(client.resourceAttributes('run_task', {task: 'laboratory_copy'}).compute_budget.rss_bytes === 1024 ** 3,
    'generic run_task still selects worker pool for other steps');
  check(!client.resourceAttributes('configure', {}).compute_budget, 'do not modify synchronous operations');
  check(client.resourceAttributes('evaluate', {compute_budget: {wall_time_s: 3}}).compute_budget.wall_time_s === 3, 'explicit override');
  $('policy-resource-worker-rss_bytes').value = '24';
  $('policy-resource-worker-cpu_count').value = '6';
  await listeners.get('resource-policy-form:submit')({preventDefault() {}});
  check(settings.policies.worker.rss_bytes === 24 * 1024 ** 3, 'admin can increase above initial 8 GiB');
  check($('policy-resource-worker-rss_bytes').max === '32', 'worker ceiling independent of web');
  $('job-resource-worker-rss_bytes').value = '25';
  let rejected = false;
  try { client.resourceAttributes('evaluate', {}); } catch (_) { rejected = true; }
  check(rejected, 'reject requests above admin policy');
  state.user = {username: 'viewer', role: 'viewer'};
  await client.refreshResourceSettings();
  check($('resource-policy-panel').hidden && $('job-resource-worker-rss_bytes').disabled, 'viewer cannot edit');
  check($('job-resource-worker-rss_bytes').value === '24', 'do not leak previous user selection');
  state.user = {username: 'planner', role: 'planner'};
  settings.ceilings.worker = {rss_bytes: 1024 ** 3, cpu_count: 1};
  await client.refreshResourceSettings();
  check($('job-resource-worker-rss_bytes').max === '1', 'reduced container ceiling overrides saved policy maximum');
  check($('job-resource-worker-cpu_count').max === '1', 'CPU maximum follows reduced capacity');
  check($('job-resource-worker-rss_bytes').value === '24', 'do not silently rewrite saved budget');
  check($('resource-selection-status').textContent.includes('доступные ресурсы'), 'explain capacity reduction');
  rejected = false;
  try { client.resourceAttributes('evaluate', {}); } catch (_) { rejected = true; }
  check(rejected, 'old oversized form cannot launch a new job');
  const explicit = client.resourceAttributes('evaluate', {compute_budget: {rss_bytes: 1024 ** 3, cpu_count: 1}});
  check(explicit.compute_budget.rss_bytes === 1024 ** 3 && explicit.compute_budget.cpu_count === 1,
    'valid JSON overrides can correct the fields of an outdated form');
  $('job-resource-worker-rss_bytes').value = '1';
  $('job-resource-worker-cpu_count').value = '1';
  for (const compute_budget of [{rss_bytes: 2 * 1024 ** 3, cpu_count: 1}, {rss_bytes: 1.5}, {cpu_count: true},
    {wall_time_s: '3'}, {unknown: 1}, [], false]) {
    rejected = false;
    try { client.resourceAttributes('evaluate', {compute_budget}); } catch (_) { rejected = true; }
    check(rejected, 'invalid explicit budget rejected before API submission');
  }
  print('GUI resource controls: PASS (units, persistence, roles, policy, requests, syntax)');
}
const loop = GLib.MainLoop.new(null, false);
let failure;
run().catch(error => { failure = error; }).finally(() => loop.quit());
loop.run();
if (failure) throw failure;
