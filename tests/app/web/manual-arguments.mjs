// Enter actual calculation values through the operation inspector, including a Python L1 controller.
import assert from 'node:assert/strict';
import {expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

async function enter(field,value) {
  await expect(field).toBeVisible();
  const kind=await field.evaluate(node=>node.tagName);
  if(kind==='SELECT'){
    const options=await field.locator('option').evaluateAll(nodes=>nodes.map(node=>node.value));
    await field.selectOption(options.includes(String(value))?String(value):JSON.stringify(value));
  }else{
    assert.equal(kind,'INPUT');
    await field.fill(String(value));
    await expect(field).toHaveValue(String(value));
  }
}

async function settings(root,values,path=''){
  for(const [key,value] of Object.entries(values)){
    const name=path+'/'+key;
    if(typeof value==='object')await settings(root,value,name);
    else await enter(root.locator('[data-field="'+name+'"]'),value);
  }
}

export async function enterOperation(inspect,row){
  for(const [name,value] of Object.entries(row.params)){
    const argument=inspect.locator('[data-argument="'+name+'"]');
    if(name==='configuration'){
      await argument.locator('summary').first().click();
      await settings(argument,value);
    }else if(name==='parameters' && row.task==='optimize_experiment_system'){
      await enter(inspect.getByLabel('Размер популяции'),value.population);
      await enter(inspect.getByLabel('Число поколений'),value.generations);
    }else if(name==='parameters' && row.op==='train'){
      const training=inspect.locator('details').filter({has:inspect.page().getByText('Настройки обучения',{exact:true})});
      await training.locator('summary').first().click();
      for(const [key,item] of Object.entries(value)){
        const labels={family:'Семейство сеансов',updates:'Число обновлений',learning_rate:'Скорость обучения',desired_return:'Целевая награда',contrast_return:'Награда для сравнения'};
        await enter(training.getByLabel(labels[key]),item);
      }
    }else await enter(argument.locator('input, select').first(),value);
  }
}

export async function enterSearch(page,recipe,names){
  const button=name=>page.getByRole('button',{name,exact:true});
  await button('+ Поиск L1').click();
  const ref=path=>path.replace(/^[^/]+/,id=>names[id]);
  const l1=structuredClone(recipe.l1);
  await page.locator('#edge-inspector').getByRole('combobox',{name:'Очередь'}).selectOption(l1.execution_kind);
  await page.getByLabel('Максимум поколений').fill(String(l1.generations));
  for(const [field,title,action] of [['variables','Переменные решения','Добавить переменную'],['metrics','Метрики для алгоритма','Добавить метрику']]){
    const group=page.getByRole('group',{name:title,exact:true});
    for(const [index,[name,path]] of Object.entries(l1[field]).entries()){
      if(index)await button(action).click();
      await group.getByLabel('Имя в Python').nth(index).fill(name);
      l1[field][name]=ref(path);
      if(field==='metrics')await group.getByLabel('Шаг и путь к числу').nth(index).fill(ref(path));
      else await group.getByLabel('Параметр шага').nth(index).selectOption(ref(path));
    }
  }
  for(const [index,point] of l1.initial.entries()){
    if(index)await button('Добавить вариант').click();
    for(const [name,value] of Object.entries(point))await page.getByLabel('Вариант '+(index+1)+' · '+name).fill(String(value));
  }
  await page.getByLabel('Алгоритм Python').fill(recipe.algorithm);
  await button('Применить поиск L1').click();
  return l1;
}

export async function editRightSection(page,model,position){
  const button=(root,name)=>root.getByRole('button',{name,exact:true});
  await page.locator('.world-canvas .react-flow__node[data-id="model:'+model+'"]').click();
  await button(page,'Изменить модель').click();
  const fields=page.locator('#edge-palette');
  await fields.getByLabel('Параметры модели').selectOption('Геометрия SOAP');
  await fields.getByRole('combobox',{name:'Поверхность',exact:true}).selectOption('Грань 2');
  const y=fields.getByLabel('Грань 2, Y (м)',{exact:true});
  await expect(y).toHaveValue('4');
  await y.fill(String(position));
  for(const [root,name] of [[page,'Сохранить конфигурацию'],[page.locator('.board-tools'),'Сохранить мир'],[page,'Вычисления']]){
    const next=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/configure'));
    await button(root,name).click();
    const response=await next;
    assert.ok(response.ok(),await response.text());
    if(name==='Вычисления')return response;
  }
}
