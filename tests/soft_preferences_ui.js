/* Малый DOM contract: вывод предпочтений без научных расчётов и браузера. */
'use strict';
const GLib = imports.gi.GLib, ByteArray = imports.byteArray;
const read = path => ByteArray.toString(GLib.file_get_contents(path)[1]);
new Function(read('src/mission_planner/ui/app.js'));
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.textContent = ''; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
}
const document = {createElement: tag => new Element(tag)};
const view = new Function('document', read('src/mission_planner/ui/preferences.js') + '\nreturn SoftPreferences;')(document);
const check = (condition, message) => { if (!condition) throw new Error(message); };
const host = new Element('div');
view.render(host, {diagnostics: {}});
check(host.hidden && host.children.length === 0, 'empty report is hidden');
view.render(host, {diagnostics: {soft_constraints: {rules: [{constraint_name: '<img src=x>', constraint_ref: 'blocks/a:rule',
  evaluated_count: 2, penalized_count: 1, not_applicable_count: 0, negative_log_suitability: Math.log(4)}]}}});
const all = node => [node, ...node.children.flatMap(all)];
check(!host.hidden, 'report is visible');
check(all(host).some(n => n.tag === 'td' && n.textContent === '<img src=x>'), 'rule name is plain text');
check(!all(host).some(n => n.tag === 'img'), 'no HTML interpreted');
check(all(host).some(n => n.textContent === '1.38629'), 'score is formatted');
check(all(host).some(n => n.href === '/reference/manual/docs/planning/SOFT_CONSTRAINTS.html'), 'guide is linked');
view.render(host, {diagnostics: {}});
check(host.hidden && host.children.length === 0, 'switching plans clears old scores');
print('Soft preferences GUI: PASS (syntax, values, text safety, guide, reset)');
