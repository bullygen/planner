/* §22 antennaarray: небольшой DOM double, без браузера и вычислений сети. */
'use strict';
const GLib = imports.gi.GLib;
const ByteArray = imports.byteArray;
const source = ByteArray.toString(GLib.file_get_contents('src/app/backend/aps_app/ui/app.js')[1]);
new Function(source);
function check(value, message) { if (!value) throw new Error(message); }
const box = {children: [], replaceChildren() { this.children = []; }, append(...items) { this.children.push(...items); }};
const functions = ['operationAllowed', 'renderMissionEvent'].map(name => source.split('\n').find(line => line.startsWith('function ' + name + '(')));
check(functions.every(Boolean), 'GUI functions found');
let selected;
const ui = new Function('$', 'node', 'button', 'formatMetric', 'selectObject', functions.join('\n') + '\nreturn {operationAllowed, renderMissionEvent};')(
  () => box, (tag, text) => ({tag, text}), (text, callback) => ({text, callback}), value => String(value), value => { selected = value; });
const plan = {type: 'ScheduleCandidate', scenario: {scenario: 'antennaarray', config: {antenna_execution: {
  history: {}, history_summary: {completed_actions: 4, interrupted_scans: 1}, payload_refs: {history: {sha256: 'fixture'}}
}}}, diagnostics: {antenna_event: {outcome: 'repaired', event: {at_utc: '2026-10-09T00:00:11Z'}, resume_s: 11.1, optimization_ref: 'pareto'}}};
check(ui.operationAllowed('apply_antenna_event', plan), 'antenna plan allowed');
check(!ui.operationAllowed('apply_antenna_event', {...plan, type: 'ExperimentIntent'}), 'intent rejected');
check(!ui.operationAllowed('apply_antenna_event', {...plan, scenario: {scenario: 'spacecraft'}}), 'spacecraft rejected');
ui.renderMissionEvent(plan);
check(box.children.some(item => item.text.includes('4 выполненных сканов; 1 прерванных')), 'summary without loading history');
check(box.children.some(item => item.text.includes('неоценённым качеством')), 'partial exposure is not science success');
box.children.find(item => item.callback).callback();
check(selected === 'pareto', 'open Pareto result');
plan.diagnostics.antenna_event.outcome = 'unconfirmed';
ui.renderMissionEvent(plan);
check(box.children[0].text.includes('требует проверки'), 'unconfirmed stays unconfirmed');
print('Antenna event GUI: PASS (syntax, scenario boundary, lazy summary, status, Pareto link)');
