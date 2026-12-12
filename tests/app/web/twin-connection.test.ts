import assert from 'node:assert/strict';
import test from 'node:test';
import { twinConnection } from '../../../src/app/web/src/world/twin-connection.ts';

const catalogue = { input_forms: {}, system_inputs: {}, engines: [
  { kind: 'twin', plugin_id: 'soap', scenarios: ['spacecraft'], name: 'SOAP' },
  { kind: 'twin', plugin_id: 'antenna', scenarios: ['antennaarray'], name: 'Antenna' },
  { kind: 'scheduler', plugin_id: 'gds', scenarios: ['spacecraft', 'antennaarray'], capabilities: {
    external_durations: true, physical_checks: true, selected_twin: true, external_dynamics_adapter: false } },
] };

test('physical twin menu distinguishes a selected spacecraft oracle from antenna shared kinematics', () => {
  const space = twinConnection({ scenario: 'spacecraft', profile: { twin: 'soap', scheduler: 'gds' } }, catalogue);
  assert.equal(space.available, true);
  assert.match(space.oracle, /Обмен L2 с внешним двойником/);
  const antenna = twinConnection({ scenario: 'antennaarray', profile: { twin: 'antenna', scheduler: 'gds' } }, catalogue);
  assert.match(antenna.oracle, /общей кинематики/);
  assert.match(antenna.oracle, /не заменяет.*автоматически/);
  const custom = structuredClone(catalogue);
  custom.engines[2].plugin_id = 'external-scheduler';
  assert.match(twinConnection({ scenario: 'antennaarray', profile: { twin: 'antenna', scheduler: 'external-scheduler' } }, custom).oracle, /Обмен L2 с внешним двойником/);
  custom.engines.push({...custom.engines[0],name:'SOAP-abcdef01',plugin_id:'other'});
  assert.equal(twinConnection({scenario:'spacecraft', profile:{twin:'other'}}, custom).model,'SOAP (2)');
});

test('unknown and structure-only providers never claim a physical duration result', () => {
  assert.match(twinConnection({ scenario: 'spacecraft', profile: { twin: 'missing', scheduler: 'missing' } }, catalogue).oracle, /не заявлено/);
  const modified = structuredClone(catalogue);
  modified.engines[2].capabilities!.physical_checks = false;
  assert.match(twinConnection({ scenario: 'spacecraft', profile: { twin: 'soap', scheduler: 'gds' } }, modified).oracle, /отключена/);
  assert.equal(twinConnection({ scenario: 'antennaarray', profile: { twin: 'soap' } }, catalogue).available, false);
});
