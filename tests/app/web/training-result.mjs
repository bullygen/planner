// View weights in the authorized project of a completed S06/S07 run.
// Arguments: Playwright storage state, project ID, branch ID, optional base URL.
import assert from 'node:assert/strict';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [state,project,branch,base='http://127.0.0.1:8080']=process.argv.slice(2);
assert.ok(state && project && branch);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({storageState:state,viewport:{width:1600,height:1000}});
page.setDefaultTimeout(6000);
try {
  await page.goto(base+'/workbench/');
  await page.getByLabel('Найти проект').fill(project);
  const card=page.locator('.project-list li').filter({has:page.getByRole('button',{name:'Открыть рабочую ветвь',exact:true})});
  await expect(card).toHaveCount(1);
  await page.getByLabel('Рабочая ветвь').fill(branch);
  await card.getByRole('button',{name:'Открыть рабочую ветвь'}).click();
  const data=await page.evaluate(async path=>{
    const response=await fetch(path);
    if (!response.ok) throw Error('HTTP '+response.status);
    return response.json();
  },'/api/v1/projects/'+encodeURIComponent(project)+'/branches/'+encodeURIComponent(branch));
  const training=Object.values(data.project.items).find(v=>v.type==='TrainingRun' &&
    v.artifacts?.some(ref=>['model-weights','external-state:weights'].includes(ref.role)));
  assert.ok(training,'В выбранной ревизии нет результата с весами');
  const weights=training.artifacts.find(ref=>['model-weights','external-state:weights'].includes(ref.role));
  const graph=Object.values(data.project.items).find(v=>v.type==='PipelineDefinition' && Object.values(v.steps).some(s=>s.operation==='propose'));
  assert.ok(graph);
  await page.getByRole('button',{name:'Вычисления',exact:true}).click();
  if (await page.getByLabel('Название графа').inputValue()!==graph.name) {
    await page.getByRole('tab',{name:'Объекты',exact:true}).click();
    await page.locator('.object-list').getByRole('button',{name:graph.name+' PipelineDefinition',exact:true}).click();
    await expect(page.getByLabel('Название графа')).toHaveValue(graph.name);
    await page.getByRole('tab',{name:'Объекты',exact:true}).click();
  }
  const [id]=Object.entries(graph.steps).find(([,s])=>s.operation==='propose');
  await page.locator('.canvas[aria-label="Схема вычислений"] .react-flow__node[data-id="'+id+'"]').click();
  const section=page.getByRole('region',{name:'Входы обучения'});
  await section.locator('summary').filter({hasText:'Сохранённые результаты обучения'}).click();
  const summary=section.locator('summary').filter({hasText:training.name});
  await summary.click();
  const selected=summary.locator('..');
  await expect(selected).not.toContainText(data.revision);
  await expect(selected).not.toContainText(weights.sha256);
  await expect(selected).toContainText(weights.size_bytes+' байт');
  console.log(JSON.stringify({project,branch,revision:data.revision,training:training.name,weights:weights.sha256,size:weights.size_bytes}));
} finally {await browser.close();}
