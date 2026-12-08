// Build the computation from an empty board. Read the original solely to compare connections and scientific settings.
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [id,root='http://127.0.0.1:8080']=process.argv.slice(2);
assert.match(id,/^S0[1-9]$/);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const btn=name=>page.getByRole('button',{name,exact:true});
const palette=page.locator('#edge-palette'), inspector=page.locator('#edge-inspector');
const results={scenario:id,operations:0,mainLinks:0,parameterLinks:0,scientificFields:0};
async function openPalette(){
  const tab=page.getByRole('tab',{name:'Объекты',exact:true});if(await tab.getAttribute('aria-selected')!=='true')await tab.click();
}
async function details(label){
  const summary=inspector.getByText(label,{exact:true});
  if(!await summary.evaluate(el=>el.parentElement.open))await summary.click();
}
async function get(path){
  const r=await page.request.get(new URL(path,page.url()).href);assert.ok(r.ok(),await r.text());return r.json();
}
function params(step){
  return {...step.attributes,...Object.fromEntries(Object.entries(step).filter(([key])=>!['operation','obj','attributes','after'].includes(key)))};
}
try{
  await page.goto(root+'/workbench/');await btn('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('workflow-'+randomBytes(6).toString('hex'));
  await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(24).toString('hex'));
  await btn('Зарегистрироваться').click();await btn('Загрузить готовый сценарий').click();
  const created=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/v1/projects');
  await page.getByRole('dialog').getByRole('button',{name:new RegExp('^'+id+'\\.')}).click();
  const creation=await created;assert.ok(creation.ok(),await creation.text());const scenario=await creation.json();
  await expect(page.getByLabel('Название графа')).toHaveValue(scenario.graph);
  const base='/api/v1/projects/'+scenario.project_id+'/branches/'+scenario.branch_id;
  const branch=await get(base);
  const {bindings}=await get(base+'/workflow-bindings?'+new URLSearchParams({object_name:scenario.graph,revision:branch.revision}));
  const catalogue=Object.values((await get('/api/catalogue')).public_operations);
  const original=branch.project.items[scenario.graph].steps,ordered=[];
  while(ordered.length<Object.keys(original).length){
    const ready=Object.entries(original).filter(([name,s])=>!ordered.includes(name) && [s.after ?? []].flat().every(prev=>ordered.includes(prev)));
    assert.equal(ready.length,1,'порядок вызовов исходной программы');ordered.push(ready[0][0]);
  }
  await btn('Новый граф').click();const name=await page.getByLabel('Название графа').inputValue();
  await expect(page.locator('.canvas .react-flow__node')).toHaveCount(0);
  const names={};const started=performance.now();
  for(const alias of Object.keys(bindings)){
    await palette.getByLabel('Имя входа').fill(alias);await btn('Добавить вход').click();names[alias]=alias;
  }
  for(const [index,old] of ordered.entries()){
    const step=original[old],fields=params(step),identity='step_'+(index+1);
    const op=catalogue.find(op=>op.operation===step.operation && (op.task??null)===(fields.task??null));assert.ok(op,old);
    await openPalette();
    await palette.locator('[data-operation="'+op.id+'"]').click();results.operations++;
    const source=(step.obj || '').replace(/^@/,'');
    if(source){
      assert.ok(names[source],old+' primary '+source);
      const input=inspector.locator('#step-source');
      const from=names[source];
      // The palette links to the previous result. Assign each branch point and each independent input explicitly.
      if(await input.inputValue()!==from){
        await input.selectOption(from);
        const remote=!Object.hasOwn(bindings,from);
        const checked=remote?page.waitForResponse(r=>r.url().endsWith('/connections/check')):null;
        await btn('Проверить и связать').click();
        if(checked){
          const res=await checked;assert.ok(res.ok(),await res.text());const test=await res.json();
          if(test.status==='UNKNOWN')await btn('Оставить непроверенную связь в черновике').click();
          else assert.equal(test.status,'COMPATIBLE',old+' '+from);
        }
      }
      await expect(page.locator('[data-id="data:'+from+':'+identity+'"]')).toHaveCount(1);results.mainLinks++;
    }
    for(const [key,value] of Object.entries(fields)){
      if(typeof value!=='string' || !value.startsWith('@') || value.startsWith('@@'))continue;
      const from=names[value.slice(1)];assert.ok(from,old+' '+key+' '+value);
      await details('Связать параметр с результатом');
      await inspector.getByLabel('Параметр операции').fill(key);
      await inspector.getByLabel('Вход или результат').selectOption(from);
      await btn('Связать параметр').click();
      await expect(page.locator('[data-id="data:'+from+':'+identity+'"]')).toHaveCount(1);results.parameterLinks++;
    }
    names[old]=identity;
  }
  results.sketchSeconds=Number(((performance.now()-started)/1000).toFixed(2));
  await expect(btn('Сохранить граф')).toBeDisabled();
  // Only after every scientific block and port is connected, choose real project objects.
  for(const [alias,object] of Object.entries(bindings)){
    await openPalette();await palette.getByLabel('Имя входа').fill(alias);await palette.locator('#input-object').selectOption(object);
    await btn('Изменить вход').click();
  }
  // Fill the same scientific settings through each step editor. Structural fields and all port connections stay as drawn.
  for(const old of ordered){
    const literals=Object.fromEntries(Object.entries(params(original[old])).filter(([key,value])=>key!=='task' && !(typeof value==='string' && value.startsWith('@') && !value.startsWith('@@'))));
    if(!Object.keys(literals).length)continue;
    const active=page.locator('.activity-tab[aria-selected=true]');if(await active.count())await active.click();
    await page.locator('.canvas .react-flow__node[data-id="'+names[old]+'"]').click();
    await details('Все поля шага (JSON)');
    const editor=inspector.locator('#step-json'), current=JSON.parse(await editor.inputValue());
    current.attributes={...current.attributes,...literals};await editor.fill(JSON.stringify(current,null,2));
    await btn('Применить поля').click();results.scientificFields+=Object.keys(literals).length;
  }
  const saving=page.waitForResponse(r=>r.url().endsWith('/configure') && r.request().method()==='POST');
  await btn('Сохранить граф').click();const response=await saving;assert.ok(response.ok(),await response.text());
  const saved=(await get(base)).project.items[name];assert.ok(saved,name);
  for(const old of ordered){
    const expected=original[old],actual=saved.steps[names[old]];
    assert.equal(actual.operation,expected.operation);
    assert.equal(actual.obj,expected.obj?'@'+names[expected.obj.slice(1)]:null);
    const fields=Object.fromEntries(Object.entries(params(expected)).map(([key,v])=>[key,typeof v==='string' && v.startsWith('@') && !v.startsWith('@@')?'@'+names[v.slice(1)]:v]));
    assert.deepEqual(params(actual),fields,old);
  }
  const rebound=await get(base+'/workflow-bindings?'+new URLSearchParams({object_name:name}));
  assert.deepEqual(rebound.bindings,bindings);
  const source=await get(base+'/workflow?'+new URLSearchParams({object_name:name}));
  assert.ok(source.source_text.includes('planner.prepare('));console.log(JSON.stringify(results));
}finally{await browser.close();}
