// Pass an installed app Python and a dist directory for an isolated test, or a running APS URL.
import {spawn} from 'node:child_process';
import {randomBytes} from 'node:crypto';
import {mkdtemp, mkdir, copyFile, readFile, rm} from 'node:fs/promises';
import {resolve, sep} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

const [code,target,dist]=process.argv.slice(2);
const hosted=/^https?:/.test(target);
const desktop=process.env.APS_DESKTOP==='1';
let server,output,browser;
try{
  let origin=hosted?target:null;
  if(!hosted){
    output=await mkdtemp('build/checks/block-forms-');
    if(code!=='S02'){
      const models='projects/model-inputs/models/ariadna', file=models+'/linux_p1550p2650.440t';
      await mkdir(output+'/data/'+models,{recursive:true});
      await copyFile('build/aps/'+file,output+'/data/'+file);
    }
    server=spawn(target,['-I','tests/app/web/server.py','--output',output,'--no-worker'],{stdio:'inherit'});
    for(let i=0;i<130 && server.exitCode===null;i++){
      try{origin=JSON.parse(await readFile(output+'/server.json','utf8')).url;break;}catch{await delay(100);}
    }
    if(!origin)throw Error('Не запустился локальный сервер');
  }
  browser=await chromium.launch({args:['--disable-dev-shm-usage']});
  const context=await browser.newContext({viewport:desktop?{width:1920,height:1080}:{width:1366,height:768}});
  const page=await context.newPage();
  page.setDefaultTimeout(9500);
  const errors=[];
  page.on('pageerror',error=>errors.push(String(error)));
  if(dist && !hosted)await page.context().route(origin+'/workbench/**',route=>{
    const file=resolve(dist,new URL(route.request().url()).pathname.slice('/workbench/'.length)||'index.html');
    return file.startsWith(resolve(dist)+sep)?route.fulfill({path:file}):route.abort();
  });
  const button=(name,root=page)=>root.getByRole('button',{name,exact:true});
  const posted=path=>page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith(path),{timeout:15000});
  async function accepted(pending){
    const response=await pending;
    if(!response.ok())throw Error(String(response.status())+' '+await response.text());
    return response.json();
  }
  await page.goto(origin+'/workbench/');
  await button('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('blocks-'+randomBytes(6).toString('hex'));
  await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(24).toString('hex'));
  await button('Зарегистрироваться').click();
  await button('Загрузить готовый сценарий').click();
  const created=posted('/api/v1/projects');
  await page.getByRole('dialog').getByRole('button',{name:new RegExp('^'+code+'[.]')}).click();
  const project=await accepted(created);
  const base='/api/v1/projects/'+project.project_id+'/branches/'+project.branch_id;
  const canvas=page.locator('.world-canvas:visible');
  await expect(canvas).toBeVisible();
  let save;
  if(code==='S02'||code==='S03'){
    let editor;
    if(code==='S02'){
      editor=await page.context().newPage();
      await editor.goto(origin+'/workbench/');
      await editor.getByLabel('Рабочая ветвь').fill(project.branch_id);
      await button('Открыть рабочую ветвь',editor.locator('[data-project-id="'+project.project_id+'"]')).click();
      await button('IDE',editor).click();
      await expect(editor.locator('.hosted-ide .cm-content')).toBeVisible({timeout:14000});
      await editor.getByRole('treeitem',{name:'world.py',exact:true}).click();
    }
    const id=code==='S02'?'spacecraft':'KALYAZIN';
    await canvas.locator('.react-flow__node[data-id="component:'+id+'"]').click();
    const region=page.getByRole('region',{name:'Конфигурация входа'});
    if(code==='S02'){
      await button('Открыть JSON раздела',region).click();
      const area=region.getByLabel('Модель SOAP (JSON)');
      const model=JSON.parse(await area.inputValue());
      model.geometry.polygons.parameters[0].reflectivity=0.317;
      await area.fill(JSON.stringify(model));
      await button('Применить JSON',region).click();
      await expect(editor.locator('.editor-proposal')).toContainText('world.py',{timeout:9000});
      await expect(button('Сохранить файлы',editor)).toBeEnabled({timeout:9000});
      expect((await readJson(page,base)).revision).toBe(project.revision);
      await editor.close();
    }else{
      await region.getByLabel('Скорость по азимуту, °/с',{exact:true}).fill('8.75');
      await region.getByText('Координаты ECEF, м',{exact:true}).click();
      const coordinate=region.locator('[data-field$="/ecef_m/0"]');
      await coordinate.fill(String(Number(await coordinate.inputValue())+0.125));
    }
    const model=posted('/configure');
    await button('Сохранить и подключить копию',region).click();
    await accepted(model);
    const world=posted('/configure');
    await button('Сохранить мир',page.locator('.board-tools')).click();
    await accepted(world);
    const graph=posted('/configure');
    save=await accepted(graph);
  }else if(code==='S06'||code==='S07'){
    await button('Вычисления').click();
    const flow=page.locator('.canvas[aria-label="Схема вычислений"]');
    await button('Обучение',flow).click();
    if(code==='S07')await flow.getByLabel('Шаг этапа').selectOption('adapt');
    await expect(page.getByRole('region',{name:'Аргументы операции'})).toHaveCount(1);
    await page.getByText('Настройки обучения',{exact:true}).click();
    const count=page.getByRole('spinbutton',{name:code==='S06'?'Предел шагов обучения':'Число обновлений',exact:true});
    const old=code==='S06'?48:16;
    await expect(count).toHaveValue(String(old));
    const graph=posted('/configure');
    await count.fill(String(old+1));
    save=await accepted(graph);
  }else throw Error('Укажите S02, S03, S06 или S07');
  const current=await readJson(page,base+'/workflow',{object_name:project.graph,revision:save.revision});
  if(code==='S02'||code==='S03'){
    const data=await readJson(page,base);
    const world=data.project.items[current.bindings.world];
    const model=data.project.items[world.data.model_bindings[0].input_ref];
    const config=model.scenario.config;
    if(code==='S02')expect(config.soap_payload.geometry.polygons.parameters[0].reflectivity).toBe(0.317);
    else{
      expect(config.stations[1].max_az_speed_deg_s).toBe(8.75);
      expect(config.stations[0].max_az_speed_deg_s).toBe(10);
    }
    expect(current.files['world.py']).toContain(code==='S02'?'0.317':'8.75');
  }else{
    const steps=current.entity.steps;
    if(code==='S06')expect(steps.train.attributes.configuration.max_training_steps).toBe(49);
    else{
      expect(steps.adapt.attributes.parameters.updates).toBe(17);
      expect(steps.pretrain.attributes.parameters.updates).toBe(16);
      expect(steps.adapt.attributes.initial_model).toBe('@pretrain');
    }
    expect(current.source_text).toMatch(code==='S06'?/['"]max_training_steps['"]:\s*49/:/['"]updates['"]:\s*17/);
  }
  expect(errors).toEqual([]);
  console.log(code,project.project_id,project.revision,save.revision,'Проверены блок, сохранение и исходник',page.viewportSize());
}finally{
  await browser?.close();
  if(server&&server.exitCode===null){
    const closed=new Promise(resolve=>server.once('close',resolve));
    server.kill();await closed;
  }
  if(output)await rm(output,{recursive:true,force:true});
}
