// Exercise a generated world through the same parameter and row editors available to a project member.
import assert from 'node:assert/strict';
import {expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const button=(root,name)=>root.getByRole('button',{name,exact:true});

async function openModel(page,world,graph,modelName) {
  const objects=page.getByRole('tab',{name:'Объекты',exact:true});
  await button(page,'Вычисления').click();
  if(await objects.getAttribute('aria-selected')!=='true') await objects.click();
  await button(page.locator('.object-list'),graph+' PipelineDefinition').click();
  await expect(page.getByLabel('Название графа')).toHaveValue(graph);
  await button(page,'Мир и модели').click();
  if(await objects.getAttribute('aria-selected')!=='true') await objects.click();
  await page.getByLabel('Сохранённый состав').selectOption(world);
  await objects.click();
  const model=page.locator('.world-canvas .react-flow__node[data-id="model:'+modelName+'"]');
  await model.click();
  return model;
}

export async function editPreparedWorld(page, edit, {world,graph,branch,project_id}) {
  const model=await openModel(page,world,graph,edit.model);
  const params=page.locator('.source-parameters');
  await button(params,'Параметры генератора').click();
  for (const [label,oldValue,newValue] of edit.parameters) {
    const input=params.getByLabel(label,{exact:true});
    await expect(input).toHaveValue(oldValue); await input.fill(newValue);
  }
  await button(params,'Сохранить параметры в код').click();
  await expect(params.getByRole('status')).toContainText('Параметры сохранены в личном коде');
  await button(page,'Скрыть панель: Настройки').click();
  await button(page,'Программа действий').click();
  const table=page.getByRole('dialog',{name:'Программа действий',exact:true});
  await button(table,'Открыть цель '+edit.row).click();
  await button(table,'Переопределить строку в коде').click();
  const input=table.locator('input[id$="_duration_s"]');
  await expect(input).toHaveValue(String(edit.before));
  await input.fill(String(edit.after));
  const saving=page.waitForResponse(r=>r.url().endsWith('/parameters') && r.request().method()==='POST');
  await button(table,'Сохранить параметры в код').click();
  const saved=await saving;
  assert.ok(saved.ok(), await saved.text());
  const patch=saved.request().postDataJSON().values[edit.parameterId];
  assert.equal(patch.length,1);
  assert.equal(patch[0].id,edit.row);
  assert.equal(patch[0].value.duration_s,edit.after);
  assert.match(patch[0].base,/^[0-9a-f]{64}$/);
  await expect(table.getByRole('status')).toContainText('Параметры сохранены в личном коде');
  const base=new URL('/api/v1/projects/'+project_id,page.url());
  const prior=await (await page.request.get(base+'/branches/'+branch)).json();
  assert.equal(prior.project.items[world].data.observations.find(r=>r.id===edit.row).duration_s,edit.before);
  await button(table,'Закрыть таблицу целей').click();
  await model.click();
  const controls=page.locator('.generator-controls');
  await button(controls,'Подготовить новую версию из кода').click();
  await controls.getByText('Окружение и бюджет подготовки',{exact:true}).click();
  const env=controls.getByLabel('Вычислительное окружение',{exact:true});
  if(await env.inputValue()!==edit.environment) await env.selectOption(edit.environment);
  await controls.getByLabel('Число CPU',{exact:true}).fill('1');
  await controls.getByLabel('Память, MiB',{exact:true}).fill('512');
  await controls.getByLabel('Время задания, с',{exact:true}).fill('40');
  await controls.getByLabel('Процессорное время, с',{exact:true}).fill('35');
  await button(controls,'Закрепить сохранённую программу').click();
  const submitting=page.waitForResponse(r=>r.url().endsWith('/scripts/jobs') && r.request().method()==='POST');
  await button(controls,'Запустить подготовку').click();
  const response=await submitting;
  assert.ok(response.ok(),await response.text());
  const receipt=await response.json();
  console.log('Подготовка строки',edit.row,edit.before,'стало',edit.after,receipt.job_id);
  return receipt;
}

export async function inspectFailedPreparation(page, check, {world,graph}) {
  const reads=[];
  page.on('request', r=>{ if(r.url().includes('/jobs/'+check.job+'/logs?')) reads.push(r.url()); });
  await openModel(page,world,graph,check.model);
  const controls=page.locator('.generator-controls');
  await button(controls,'Подготовить новую версию из кода').click();
  await controls.getByLabel('Сохранённое задание подготовки',{exact:true}).selectOption(check.job);
  const log=controls.locator('details').filter({has:page.getByText('Конец журнала задания (до 8 КиБ)',{exact:true})});
  await expect(log).toBeVisible();
  assert.deepEqual(reads,[]);
  await log.locator('summary').click();
  for(const value of check.messages) await expect(log.locator('pre')).toContainText(value);
  assert.ok(reads.length >= 1 && reads.length <= 2);
  console.log('Displayed diagnostics of',check.job);
}
