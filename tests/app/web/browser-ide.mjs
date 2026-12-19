// Browser editing with the installed APS API, no gateway, no server terminal.
import {spawn} from 'node:child_process';
import {mkdtemp, readFile, rm, writeFile, unlink} from 'node:fs/promises';
import {resolve, sep} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {chromium, expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

const [python, dist] = process.argv.slice(2);
const compute = process.env.APS_SCRIPT_EXECUTOR === 'sandbox';
const directory=process.env.APS_IDE_FIXTURE;
const stage=process.env.APS_IDE_STAGE;
const resume=compute && stage!=='first';
if(compute && (!directory || !['first','second','analysis','report'].includes(stage))) throw Error('Для расчётов укажите каталог и этап проверки.');
const output = directory || await mkdtemp('build/checks/browser-ide-');
if(resume)await unlink(output+'/server.json').catch(()=>{});
const server = spawn(python, ['-I', 'tests/app/web/server.py', '--output', output, ...(compute?[]:['--no-worker']),...(resume?['--resume']:[])], {stdio:'inherit'});
let browser;
try {
  let origin;
  for (let i=0; i<120; ++i) {
    if (server.exitCode !== null) throw Error('APS failed to start');
    try { origin = JSON.parse(await readFile(output+'/server.json','utf8')).url; break; }
    catch { await delay(100); }
  }
  if (!origin) throw Error('APS timeout');
  browser = await chromium.launch({args:['--disable-dev-shm-usage','--host-resolver-rules=MAP 192.0.2.1 127.0.0.1']});
  const loopback = origin;
  origin=origin.replace('127.0.0.1','192.0.2.1');
  const page = await browser.newPage({viewport:{width:1366,height:768}});
  page.setDefaultTimeout(7000);
  const errors = [];
  page.on('response',r=>{
    if(r.status()>=400 && r.status()!==409 && r.request().method()==='POST') console.warn(r.status(),r.url());
  });
  if(process.env.APS_PREVIEW_SCREENSHOT_DIRECTORY)page.on('console',msg=>{if(msg.type()==='error')console.warn(msg.text());});
  page.on('pageerror',error=>errors.push(String(error)));
  if (dist) await page.route(origin+'/workbench/**', route => {
    const path = resolve(dist, new URL(route.request().url()).pathname.slice('/workbench/'.length) || 'index.html');
    return path.startsWith(resolve(dist)+sep) ? route.fulfill({path}) : route.abort();
  });
  const button = name => page.getByRole('button',{name, exact:true});
  const posted = suffix => page.waitForResponse(r => r.request().method()==='POST' && r.url().endsWith(suffix),{timeout:18000});
  let attempts = 0;
  page.on('request', r => { if (r.url().endsWith('/open')) attempts++; });
  await page.goto(origin+'/workbench/');
  expect(await page.evaluate(()=>window.isSecureContext)).toBe(false);
  let project;
  if(resume){
    project=JSON.parse(await readFile(output+'/project.json','utf8'));
    await page.getByLabel('Имя пользователя').fill('browser-ide');
    await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
    await button('Войти').click();
    await page.getByLabel('Рабочая ветвь').fill(project.branch_id);
    await page.locator('[data-project-id="'+project.project_id+'"]').getByRole('button',{name:'Открыть рабочую ветвь',exact:true}).click();
  } else {
    await button('Создать аккаунт').click();
    await page.getByLabel('Имя пользователя').fill('browser-ide');
    await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
    await button('Зарегистрироваться').click();
    await button('Загрузить готовый сценарий').click();
    const creating = posted('/api/v1/projects');
    await page.getByRole('dialog').getByRole('button',{name:/^S02\./}).click();
    project = await (await creating).json();
    if (directory)await writeFile(output+'/project.json',JSON.stringify(project));
  }
  const opening = posted('/workspaces');
  await button('IDE').click();
  const ws = await (await opening).json();
  await expect(page.locator('.hosted-ide .cm-content')).toBeVisible();
  expect(attempts).toBe(0);
  const scope = '/api/v1/projects/'+project.project_id;
  const base = scope+'/workspaces/'+ws.id;
  const read = async path => (await readJson(page,base+'/file',{path})).text;
  const editor = page.locator('.hosted-ide .cm-content');
  const edit = async (path, code) => {
    await page.getByRole('treeitem',{name:path,exact:true}).click();
    await expect(editor).toHaveAttribute('aria-label',path);
    await editor.focus();
    await page.keyboard.press('Control+a');
    await page.keyboard.insertText(code);
  };
  if(!resume){
    expect(ws.project_manifest).toBe('main.py');
    expect(ws.project_files.slice().sort()).toEqual(Object.keys(ws.files).sort());
    expect(ws.project_files.every(name=>name.endsWith('.py'))).toBe(true);
    const initial = await read('world.py');
    expect(initial).toContain('def world_inputs()');
    expect(initial).toContain('1000.0 * u.Jy');
    const settings = compute ? initial.replace("'iterations': 30, 'repair_steps': 20","'iterations': 1, 'repair_steps': 1") : initial;
    const changed = settings.replace('1000.0 * u.Jy','1.8 * u.kJy') + '\n# Комментарий физика\n';
    await edit('world.py',changed);
    if (!compute) {
      // Switch immediately, before the editor's debounce timer. No save or apply.
      await button('Конструктор').click();
      await expect(button('Предпросмотр из IDE')).toHaveAttribute('aria-pressed','true',{timeout:12000});
      await button('Мир и модели').click();
      await button('Python мира').click();
      await expect(page.getByLabel('Код мира на Python').filter({visible:true})).toHaveValue(/1\.8 \* u\.kJy/);
      expect((await readJson(page,base)).head_commit).toBe(ws.head_commit);
      expect((await readJson(page,scope+'/branches/'+project.branch_id)).revision).toBe(project.revision);
      await button('IDE').click();
      await expect(editor).toHaveAttribute('aria-label','world.py');
    }
    const old = await read('main.py');
    expect(old).toContain('def run_experiment(');
    expect(old).not.toMatch(/PROJECT_CODE|# aps:/);
    await edit('main.py',old+'\n# Первая правка\n');
    await button('Сохранить файлы').click();
    await expect.poll(()=>read('world.py')).toContain('# Комментарий физика');
    expect(await read('main.py')).toContain('# Первая правка');
    await button('Проверить код').click();
    await expect(page.locator('.hosted-ide [role=status]')).toContainText('Проверка пройдена');
    const applying = posted('/apply');
    await button('Применить вычисления').click();
    const result = await (await applying).json();
    expect(result.status).toBe('accepted');
    expect(Object.keys((await readJson(page,base)).files).sort()).toEqual(Object.keys(ws.files).sort());
    const branch = await readJson(page,scope+'/branches/'+project.branch_id);
    expect(branch.revision).toBe(result.revision);
    const {bindings} = await readJson(page,scope+'/branches/'+project.branch_id+'/workflow-bindings',
      {object_name:branch.active_workflow,revision:branch.revision});
    const items = branch.project.items;
    const detector = items[bindings.world].data.model_bindings.find(row=>row.object_id==='instrument:radiometer').input_ref;
    const parameters = items[detector].scenario.config.science.radiometer.parameter_registry.parameters;
    expect(parameters.find(p=>p.parameter_id==='sefd').value).toBeCloseTo(1800);
    expect(await read('world.py')).toContain('# Комментарий физика');
    await button('Конструктор').click();
    await expect(page.locator('.world-canvas .react-flow__node[data-id="model:'+detector+'"]')).toBeVisible();
    await button('IDE').click();
  }
  const localRun=button('Выполнить в браузере');
  const localOutput=page.locator('.local-output');
  const starts=[],downloads=[];
  page.on('request',r=>{
    if(r.url().endsWith('/local-inputs'))downloads.push(r.url());
    if(r.method()==='POST' && /\/(scripts|jobs)$/.test(r.url())) starts.push(r.url());
  });
  const tree = name=>page.getByRole('treeitem',{name,exact:true});
  if (compute && !['analysis','report'].includes(stage)) {
    const queued=posted('/jobs');
    await button('Запустить расчёт').click();
    const response=await queued;
    if(!response.ok()) throw Error(await response.text());
    const job=await response.json();
    await expect.poll(async()=> (await readJson(page,base+'/jobs/'+job.job_id)).status,{timeout:36500}).toBe('COMPLETE');
    console.log('S02',stage,'COMPLETE');
    expect(errors).toEqual([]);
  }
  if(!compute){
    await button('Новый файл').click();
    const name=page.getByLabel('Имя файла',{exact:true});
    await name.fill('draft.py');await name.press('Enter');
    await expect(editor).toHaveAttribute('aria-label','draft.py');
    await editor.focus();await page.keyboard.insertText('# Проверка проводника');
    await tree('main.py').click();
    await expect(editor).toHaveAttribute('aria-label','main.py');
    await tree('draft.py').click();
    await editor.press('Control+z');
    await expect(editor).not.toContainText('Проверка проводника');
    await editor.press('Control+y');
    await expect(editor).toContainText('Проверка проводника');
    await tree('draft.py').press('F2');
    await name.fill('sensor.py');await name.press('Enter');
    await expect(editor).toHaveAttribute('aria-label','sensor.py');
    await expect(editor).toContainText('Проверка проводника');
    await tree('sensor.py').click({button:'right'});
    await page.getByRole('menuitem',{name:'Дублировать'}).click();
    await name.fill('reports/backup.py');await name.press('Enter');
    await expect(editor).toHaveAttribute('aria-label','reports/backup.py');
    await tree('backup.py').dragTo(tree('main.py'));
    await expect(editor).toHaveAttribute('aria-label','backup.py');
    await expect(editor).toContainText('Проверка проводника');
    await tree('backup.py').press('Delete');
    await page.getByRole('alertdialog').getByRole('button',{name:'Удалить',exact:true}).click();
    await expect(tree('backup.py')).toHaveCount(0);
    await edit('sensor.py','# Проверка проводника\nimport numpy as np\nprint(int(np.arange(7).sum()))');
    await localRun.click();
    await expect(localOutput).toContainText('21',{timeout:14000});
    await edit('sensor.py','# Проверка проводника\nwhile True: pass');
    await editor.press('Control+Enter');
    await button('Остановить локальный расчёт').click();
    await expect(localOutput).toContainText('Остановлено');
    await edit('sensor.py','# Проверка проводника\nprint(7 * 6)');
    await editor.press('Control+Enter');
    await expect(localOutput).toContainText('42',{timeout:14000});
    expect(starts).toEqual([]);
  }
  const boundNames=async()=> (await page.locator('.ide-data-link code').allTextContents()).map(call=>JSON.parse(call.slice('read_result('.length,-1)));
  if(!compute||stage==='analysis'){
    await button('Создать скрипт анализа').click();
    await expect(editor).toHaveAttribute('aria-label','analysis.py');
    if(compute){
      await expect(page.locator('.ide-data-run')).toHaveCount(2);
      for(let i=0;i<2;++i){
        const run=page.locator('.ide-data-run').nth(i);
        await run.locator('.ide-data-toggle').click();
        const output=i===0 ? run.locator('.ide-data-output').filter({hasText:'Каталог, задания и сеансы'}).first()
          : run.locator('.ide-data-output').filter({hasNotText:'Каталог, задания и сеансы'}).first();
        await output.getByRole('button',{name:'Вставить в скрипт',exact:true}).click();
        await expect(page.locator('.ide-data-link')).toHaveCount(i+1);
        const names=await boundNames();
        expect(new Set(names).size).toBe(i+1);
        expect(names[i]).not.toMatch(/^опыт\d+$/);
        await expect(editor).toContainText('read_result("'+names[i]+'")');
      }
      await tree('main.py').click();
      await expect(page.locator('.ide-data-link')).toHaveCount(0);
      await page.getByRole('tab',{name:'analysis.py'}).click();
      await expect(page.locator('.ide-data-link')).toHaveCount(2);
    }
    const writing = posted('/files');
    await editor.press('Control+s');
    expect((await writing).ok()).toBe(true);
    await expect.poll(()=>read('analysis.py')).toContain('output_path');
    await expect(page.locator('.ide-status')).toContainText('Файлы сохранены');
    if (!compute)expect(await read('sensor.py')).toContain('Проверка проводника');
    if (compute) {
      await button('Конструктор').click();
      await button('IDE').click();
      await tree('analysis.py').click();
      await expect(page.locator('.ide-data-link')).toHaveCount(2);
      await localRun.click();
      await expect(localOutput).toContainText((await boundNames())[0],{timeout:14000});
      await expect(localOutput).toContainText((await boundNames())[1]);
      expect(starts).toEqual([]);
      await expect(button('Выполнить скрипт на сервере')).toBeEnabled();
      const queued=posted('/scripts/jobs');
      await button('Выполнить скрипт на сервере').click();
      const response=await queued;
      if(!response.ok()) throw Error(await response.text());
      const job=await response.json();
      await expect.poll(async()=> (await readJson(page,base+'/jobs/'+job.job_id)).status,{timeout:13000}).toBe('COMPLETE');
    }
  }
  if(compute && ['analysis','report'].includes(stage)){
    if(stage==='report'){
      await tree('analysis.py').click();
      await expect(editor).toHaveAttribute('aria-label','analysis.py');
      await expect(page.locator('.ide-data-link')).toHaveCount(2);
      for(let i=0;i<2;i++){
        await localRun.click();
        await expect(localOutput).toContainText((await boundNames())[1],{timeout:14000});
      }
      expect(downloads).toHaveLength(1);
      expect(await localOutput.locator('pre').last().textContent()).toContain('\n  "'+(await boundNames())[0]+'"');
      expect(starts).toEqual([]);
      if(process.env.APS_PREVIEW_SCREENSHOT_DIRECTORY)
        await page.screenshot({path:resolve(process.env.APS_PREVIEW_SCREENSHOT_DIRECTORY,'ide-local.png')});
      await button('Вывод').click();
    }
    await expect(page.locator('.analysis-report')).toContainText((await boundNames())[0],{timeout:15000});
    await expect(page.locator('.analysis-report')).toContainText((await boundNames())[1]);
    await expect(page.locator('.hosted-ide')).not.toContainText('Invalid Date');
    const link=page.getByRole('link',{name:'Скачать report'});
    await expect(link).toBeVisible();
    await expect(editor).toHaveAttribute('aria-label','analysis.py');
    await expect(editor).toContainText('read_result("'+(await boundNames())[1]+'")');
    await expect(page.locator('.ide-data-link')).toHaveCount(2);
    if(process.env.APS_PREVIEW_SCREENSHOT_DIRECTORY){
      const capture=name=>page.screenshot({path:resolve(process.env.APS_PREVIEW_SCREENSHOT_DIRECTORY,name)});
      await capture('ide-eda.png');
      await tree('analysis.py').click({button:'right'});
      await expect(page.getByRole('menuitem',{name:'Дублировать'})).toBeVisible();
      await capture('ide-files.png');
      await page.keyboard.press('Escape');
    }
    const [download]=await Promise.all([page.waitForEvent('download'),link.click()]);
    const saved=JSON.parse(await readFile(await (await download).path(),'utf8'));
    const names=await boundNames();
    expect(Object.keys(saved).sort()).toEqual([...names].sort());
    expect(saved[names.find(key=>key.startsWith('каталог_'))].requests).toBeGreaterThan(0);
    await tree('analysis.py').press('F2');
    const renamed=page.getByLabel('Имя файла',{exact:true});
    await renamed.fill('scripts/compare.py');await renamed.press('Enter');
    await expect(editor).toHaveAttribute('aria-label','scripts/compare.py');
    await expect(page.locator('.ide-data-link')).toHaveCount(2);
    await tree('compare.py').press('F2');
    await renamed.fill('analysis.py');await renamed.press('Enter');
    await expect(editor).toHaveAttribute('aria-label','analysis.py');
    await editor.press('Control+s');
    await expect(page.locator('.ide-status')).toContainText('Файлы сохранены');
  }
  if(!compute||stage==='analysis'||stage==='report'){
    await button('Конструктор').click();
    if(compute){
      await button('Цели').click();
      const response=page.waitForResponse(r=>r.url().includes('/calendar/catalogue'));
      await page.getByRole('tab',{name:'Исполнение',exact:true}).click();
      const report=await (await response).json();
      const region=page.getByRole('region',{name:'Исполнение каталога'});
      await expect(region).toContainText('Выполнено заданий');
      for(const [width,height] of [[1366,768],[1920,1080]]){
        await page.setViewportSize({width,height});
        await region.getByRole('button',{name:'Сеансы',exact:true}).click();
        await expect(region.locator('tbody tr')).toHaveCount(Math.min(50,report.sessions.length));
        if(report.sessions.length){
          await expect(region.locator('tbody tr').first()).toContainText(report.sessions[0].request_id);
        } else {
          expect(report.summary.scheduled_requests).toBe(0);
          expect(report.requests.length).toBeGreaterThan(0);
          await region.getByRole('button',{name:'Задания',exact:true}).click();
          await expect(region.locator('tbody tr').filter({hasText:'Вне плана'})).toHaveCount(report.requests.length);
        }
        await region.getByRole('button',{name:'Источники',exact:true}).click();
        await expect(region.locator('tbody tr')).toHaveCount(Math.min(50,report.sources.length));
      }
      console.log('S02',report.source.job,report.source.revision,report.summary);
    }
    await page.setViewportSize({width:1920,height:1080});
    await button('IDE').click();
    if(process.env.APS_PREVIEW_SCREENSHOT_DIRECTORY){
      await tree('world.py').click();
      await expect(editor).toHaveAttribute('aria-label','world.py');
      await page.screenshot({path:resolve(process.env.APS_PREVIEW_SCREENSHOT_DIRECTORY,'ide-world.png')});
    }
    await edit('main.py', (await read('main.py')) + '\n# Личный черновик\n');
    const {csrf_token} = await readJson(page,'/api/session');
    const otherEdit = await page.evaluate(async ({base,headers,data})=>(await fetch(base+'/files',{
      method:'POST',headers,body:JSON.stringify(data)})).ok,{base,
      headers:{'X-CSRF-Token':csrf_token,'Idempotency-Key':crypto.randomUUID(),'Content-Type':'application/json'},
      data:{version:(await readJson(page,base)).version, changes:{'main.py':(await read('main.py'))+'\n# Вторая вкладка\n'}},
    });
    expect(otherEdit).toBe(true);
    await button('Сохранить файлы').click();
    await expect(page.locator('.hosted-ide [role=alert]')).toContainText('в другом окне');
    expect(await read('main.py')).toContain('# Вторая вкладка');
    await editor.press('Control+End');
    await expect(editor).toContainText('# Личный черновик');
    const viewer = await browser.newContext();
    const login = await viewer.request.post(loopback+'/api/session/login',{
      data:{username:'route-other',password:'bounded-browser-route-password'}});
    expect(login.ok()).toBe(true);
    expect([403,404]).toContain((await viewer.request.get(loopback+base+'/file?path=main.py')).status());
    expect(errors).toEqual([]);
    console.log('S02. Проверены world.py и main.py, Git, 1800 Ян, доска, конфликт и права доступа.');
  }
} finally {
  await browser?.close();
  if (server.exitCode===null) { server.kill(); await new Promise(resolve=>server.once('exit',resolve)); }
  if(directory)await unlink(output+"/server.json").catch(()=>{});
  else await rm(output,{recursive:true,force:true});
}
