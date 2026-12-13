import test from 'node:test';
import assert from 'node:assert/strict';
import {stepLabel, fileChoices, inputFilename, distinctTitles, solverTitles, readableName, shownJson} from '../../../src/app/web/src/presentation.ts';
import {inputModel} from '../../../src/app/web/src/forms/input-model.js';

test('display retains scientific values and removes technical fields from nested records',()=>{
  const text=shownJson({source:{version:2, fingerprint:'1234567890abcdef', passport_id:'laboratory-core',
    revision:'550e8400-e29b-41d4-a716-446655440000', sefd_jy:1000, source:'Каталог'}});
  assert.deepEqual(JSON.parse(text),{source:{sefd_jy:1000,source:'Каталог'}});
  assert.equal(readableName('Радиометр 550e8400-e29b-41d4-a716-446655440000'),'Радиометр');
  assert.equal(readableName('deadbeef','Скан'), 'Скан');
  const files = ['a', 'b'].map(c => ({filename: 'апрель/' + c.repeat(64) + '.cat'}));
  const options = fileChoices(files);
  assert.deepEqual(options.map(row => row.title), ['апрель/Данные.cat', 'апрель/Данные.cat (2)']);
  assert.equal(options[1].filename, files[1].filename);
  assert.equal(inputFilename('эфемериды/linux_p1550p2650.440t'),'эфемериды/linux_p1550p2650.440t');
  assert.equal(readableName('Калибровка 20140823'), 'Калибровка 20140823');
  assert.equal(readableName('S02 (1.42 ГГц)'), 'S02 (1.42 ГГц)');
  const projects = [{id:'first',title:'Приёмник-abcdef01'}, {id:'second',title:'Приёмник-1234abcd'}];
  assert.deepEqual(distinctTitles(projects), [{id:'first',title:'Приёмник'}, {id:'second',title:'Приёмник (2)'}]);
  const keys=['alpha','Подбор-abcdef01','Подбор-1234abcd','deadbeef','Подбор-1234abcd'];
  const titles=solverTitles(keys,{oneOf:[{const:'alpha',title:'Метод из описания'}]});
  assert.deepEqual(keys.map(key=>titles.get(key)),['Метод из описания','Подбор','Подбор (2)','Внешний алгоритм','Подбор (2)']);
  assert.equal(projects[0].title, 'Приёмник-abcdef01');
  const measured = {revision:1, sefd_jy:1800};
  const choices = inputModel.parameterChoices({parameter_registry:measured}, ['choice','path'],
    {'x-parameter-path':{input_field:'input',system_path:[],policy:{system_prefixes:[[]],profile_path:[],module_roles:[],protected:[]}}},
    {}, {});
  assert.deepEqual(choices.options.map(option => option.value), [['parameter_registry','sefd_jy']]);
  assert.equal(stepLabel('step_12'), 'Шаг 12');
  assert.equal(stepLabel('@step_2'), 'Шаг 2');
  assert.equal(stepLabel('estimate_step_2'), 'estimate_step_2');
  assert.equal(inputFilename('step_2.py'), 'step_2.py');
  assert.equal(readableName('capture_parameter_passport_2'), 'Сохранить параметры модели 2');
  const required={properties:{passport_name:{type:'string'},mass_kg:{type:'number'}},required:['passport_name','mass_kg']};
  assert.deepEqual(JSON.parse(shownJson(required)),{properties:{mass_kg:{type:'number'}},required:['mass_kg']});
  const savedWorld={data_schema:{properties:{workflow_ref:{description:'Сохранённые версии шагов'}}},
    data:{exposure_s:4,source:'3C 273'}};
  assert.deepEqual(JSON.parse(shownJson(savedWorld)),{data:savedWorld.data});
});
