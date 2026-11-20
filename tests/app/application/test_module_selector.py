"""Выпадающие списки используют реестр и меняют только рабочую копию, не исходный объект."""
from pathlib import Path
import subprocess


def test_selector_preserves_source_filters_domains_and_parameters():
    script = Path('src/app/web/src/module-model.js').resolve()
    program = r'''
import assert from 'node:assert';
import {pathToFileURL} from 'node:url';
const {moduleModel:api} = await import(pathToFileURL(process.argv[1]).href);
const source = {type:'ExperimentIntent', name:'original', scenario:{scenario:'antennaarray',
  profile:{scheduler:'gds', twin:'antenna', observation:'obs', science:'science'}, config:{physical:{x:1}}}};
const catalogue = {engines:[
  {kind:'scheduler',plugin_id:'external',scenarios:['antennaarray']},
  {kind:'scheduler',plugin_id:'wrong-domain',scenarios:['spacecraft']},
  {kind:'training',plugin_id:'external-ppo',scenarios:['antennaarray']}]};
const original = JSON.stringify(source);
assert.strictEqual(api.choices(source,catalogue,'scheduler').length,1);
const changed = api.select(source,catalogue,'scheduler','external');
assert.strictEqual(changed.scenario.profile.scheduler,'external');
assert.strictEqual(JSON.stringify(source), original);
const training = api.select(source,catalogue,'training','external-ppo');
assert.strictEqual(training.scenario.config.training_module,'external-ppo');
assert.strictEqual(JSON.stringify(training.scenario.profile),JSON.stringify(source.scenario.profile));
assert.strictEqual(api.select(training,catalogue,'training','').scenario.config.training_module,undefined);
assert.throws(()=>api.select(source,catalogue,'scheduler','wrong-domain'));
assert.throws(()=>api.select(source,catalogue,'scheduler',''));
const scienceOff = api.select(source,catalogue,'observation','');
assert.strictEqual(scienceOff.scenario.profile.observation,'');
assert.strictEqual(scienceOff.scenario.profile.science,'');
'''
    subprocess.run(['node', '--input-type=module', '-e', program, str(script)], check=True)
