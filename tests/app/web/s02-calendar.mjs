import assert from 'node:assert/strict';
import {expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

export async function checkCalendarChoices(page) {
  const panel=page.getByRole('region',{name:'Расписание',exact:true});
  const compare=panel.getByRole('button',{name:'Сравнить планы',exact:true});
  await expect(compare).toBeVisible();
  const diffRequest=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/calendar/compare'));
  await compare.click();
  const diffResult=await diffRequest;
  assert.ok(diffResult.ok(),await diffResult.text());
  const diff=await diffResult.json();
  await expect(panel.getByRole('region',{name:'Различия планов'})).toContainText('Потерянные заявки');
  const first=await panel.getByLabel('Этап расчёта',{exact:true}).inputValue();
  const second=await panel.getByRole('combobox',{name:'Второй этап',exact:true}).inputValue();
  assert.notEqual(first,second);
  console.log('Сравнение',first,second,'без изменений',diff.unchanged,'переносов',diff.moved,'потери',diff.lost_requests);
  await compare.click();

  const edit=panel.getByText('Правка и проверка',{exact:true});
  const read=()=>page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/calendar/preview'));
  const ready=read();
  await edit.click();
  const response=await ready;
  assert.ok(response.ok(),await response.text());
  const preview=await response.json();
  const impact=panel.getByRole('region',{name:'Прогноз переноса'});
  const scale=panel.getByRole('region',{name:'Пригодность связанных наблюдений'});
  await expect(impact).toBeVisible();
  await expect(scale).toBeVisible();
  assert.ok(preview.group.length>=2);
  assert.ok(preview.starts.every(row=>row.forecast));
  await expect(scale.locator('svg[role="img"]')).toHaveCount(preview.group.length);
  const option=panel.locator('.start-options button[aria-pressed=false]').first();
  const update=read();
  await option.click();
  assert.ok((await update).ok());
  await expect(impact).toBeVisible();
  console.log('Прогноз',preview.starts.length,'стартов, общая шкала',
    preview.group.map(row=>[row.id,row.start_s,row.points.length]));
  const input=panel.getByLabel('Начало, с',{exact:true});
  await input.fill(String(preview.group[0].start_s));
  await edit.click();
}
