// Actual code-server inside APS through the authenticated TLS/Unix-socket gateway.
// The local runtime is a trusted fixture, not rootless container acceptance.
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdir, mkdtemp, readFile, writeFile, rename, rm, chmod, readdir, stat } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { chromium, expect, request } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import { readJson } from './browser-read.mjs';

const [pythonArg, extensionsArg, destination, mode] = process.argv.slice(2);
const prepared = mode === '--prepared';
const editRegion = mode === '--eop' || mode === '--region-edit';
const boardReceipt = editRegion ? JSON.parse(await readFile(path.join(process.argv[6], 'board-job.json'), 'utf8')) : null;
const reopenAt = process.argv.indexOf('--reopen-workspace');
const resumeRegion = reopenAt !== -1;
const applyOnly = process.argv.includes('--apply-only');
const checkDraft = process.argv.includes('--check-draft');
const generatorCase = mode === '--edit-generator' ? JSON.parse(await readFile(process.argv[6], 'utf8')) : null;
const navigate = mode === '--navigate';
const live = mode === '--live-preview';
const sdkMerge = mode === '--sdk-merge';
const sourceMerge = mode === '--source-merge' || sdkMerge;
const projectV2 = mode === '--project-v2' || sourceMerge || navigate;
const queueOnly = process.argv.includes('--queue-only');
const previousCommandTitles = new Map([
  ['APS: Сравнить принятый и личный код вычислений', ['APS: Сравнить принятый граф с личным кодом', 'APS: Сравнить принятый']],
  ['APS: Применить объединённый код вычислений', ['APS: Применить слияние графа и кода', 'APS: Применить']],
  ['APS: Проверить вычисления', ['APS: Проверить граф', 'APS: Проверить']],
  ['APS: Применить вычисления', ['APS: Применить граф', 'APS: Применить']],
  ['APS: Запустить принятые вычисления', ['APS: Запустить принятый граф на worker', 'APS: Запустить принят']],
]);
if (!pythonArg || !extensionsArg || !destination) throw new Error('usage: hosted-ide.mjs INSTALLED_PYTHON INSTALLED_EXTENSIONS FRESH_OUTPUT');
const python = path.resolve(pythonArg), output = path.resolve(destination);
await mkdir(output, { recursive: true });
const temporary = await mkdtemp(path.join(os.tmpdir(), 'aps-hosted-'));
const children = [], logs = {}, errors = [], times = {}, started = performance.now();
let browser, page, api, inspectionToken, editorLogRoot, bootstrapFile;
function start(name, command, args, options = {}) {
  const child = spawn(command, args, { detached: true, stdio: ['ignore', 'pipe', 'pipe'], ...options });
  children.push(child); logs[name] = '';
  child.stdout.on('data', data => { logs[name] += data; }); child.stderr.on('data', data => { logs[name] += data; });
  return child;
}
async function finish(child) {
  if (child.exitCode !== null || child.signalCode !== null) return;
  try { process.kill(-child.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  await Promise.race([new Promise(resolve => child.once('exit', resolve)), new Promise(resolve => setTimeout(resolve, 2000))]);
  try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  if (child.exitCode === null && child.signalCode === null) await Promise.race([
    new Promise(resolve => child.once('exit', resolve)), new Promise(resolve => setTimeout(resolve, 2000))]);
  if (child.exitCode === null && child.signalCode === null) throw new Error('Fixture process did not stop');
}
async function mark(name) { times[name] = performance.now() - started; await writeFile(path.join(output, 'timings.json'), JSON.stringify(times, null, 2)); }
try {
  const cert = path.join(temporary, 'cert.pem'), key = path.join(temporary, 'key.pem');
  const certificate = start('certificate', 'openssl', ['req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
    '-nodes', '-keyout', key, '-out', cert, '-days', '1', '-subj', '/CN=aps.localhost',
    '-addext', 'subjectAltName=DNS:aps.localhost,DNS:*.aps.localhost,IP:127.0.0.1']);
  if (await new Promise(resolve => certificate.once('exit', resolve)) !== 0) throw new Error('Certificate fixture failed');
  await chmod(cert, 0o644);
  const server = start('api', python, ['-I', 'tests/app/web/hosted_server.py', '--output', output, '--runtime', temporary,
    '--cert', cert, '--key', key, '--inputs', process.env.APS_IDE_BROWSER_INPUTS || 'build/verification/planner/antenna-instruments/browser-inputs.json',
    ...(generatorCase ? ['--scenario-workspace', generatorCase.receipt, '--fixture-data', path.join(path.dirname(generatorCase.receipt),'data')] : []),
    ...(prepared ? ['--prepared'] : []), ...(editRegion ? ['--existing-run', process.argv[6]] : []),
    ...(editRegion && process.argv[7] ? ['--fixture-data', process.argv[7]] : []),
    ...(resumeRegion ? ['--reopen-workspace', process.argv[reopenAt+1]] : []),
    ...(live ? ['--live-scenario',process.argv[6]] : []),
    ...(navigate ? ['--accept-project'] : []), ...(projectV2 ? ['--project-v2'] : []), ...(sourceMerge ? ['--source-merge'] : [])]);
  let meta;
  for (let index = 0; index < 150; index++) {
    if (server.exitCode !== null) throw new Error('API exited');
    try { meta = JSON.parse(await readFile(path.join(output, 'server.json'), 'utf8')); break; } catch {}
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  if (!meta) throw new Error('No API fixture metadata');
  bootstrapFile = meta.bootstrap;
  const portable = path.join(temporary, 'portable'), userData = path.join(portable, 'user-data');
  editorLogRoot = path.join(userData, 'logs');
  await mkdir(path.join(userData, 'User'), { recursive: true });
  await writeFile(path.join(userData, 'User/settings.json'), JSON.stringify({
    'update.mode': 'none', 'extensions.autoUpdate': false, 'extensions.autoCheckUpdates': false,
    'telemetry.telemetryLevel': 'off', 'workbench.enableExperiments': false, 'workbench.startupEditor': 'none',
    'workbench.secondarySideBar.defaultVisibility': 'hidden', 'editor.autoSurround': 'never', 'editor.autoClosingQuotes': 'never',
    'chat.disableAIFeatures': true, 'chat.agent.enabled': false,
    'github.gitAuthentication': false,
    ...(live || generatorCase ? {'git.enabled': false, 'npm.autoDetect': 'off', 'typescript.disableAutomaticTypeAcquisition': true} : {}),
    ...(live && process.argv.includes('--manual-save') ? {'files.autoSave':'off'} : {}),
    'chat.instructionsFilesLocations': { '.github/instructions': false, '.claude/rules': false },
    'chat.promptFilesLocations': { '.github/prompts': false },
  }));
  const config = path.join(temporary, 'code-server.yaml');
  await writeFile(config, 'auth: none\n');
  const ide = start('ide', path.resolve('build/tools/code-server-4.145.2-linux-amd64/bin/code-server'), [
    '--config', config, '--socket', meta.socket, '--socket-mode', '0600', '--user-data-dir', userData,
    '--extensions-dir', path.resolve(extensionsArg), '--disable-telemetry', '--disable-update-check',
    '--disable-getting-started-override', '--disable-proxy', '--disable-file-cache', '--locale', 'en', meta.folder,
  ], { env: { ...Object.fromEntries(['HOME', 'LANG', 'LC_ALL', 'TZ', 'OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'].filter(key => process.env[key]).map(key => [key, process.env[key]])),
    NODE_OPTIONS: '--max-old-space-size=192', VSCODE_PORTABLE: portable, NODE_EXTRA_CA_CERTS: cert,
    APS_WORKSPACE_CONNECTION_FILE: meta.bootstrap, APS_API_CA_FILE: cert,
    PATH: path.dirname(python) + path.delimiter + '/usr/bin:/bin', TMPDIR: temporary,
    XDG_CONFIG_HOME: path.join(temporary, 'config'), XDG_DATA_HOME: path.join(temporary, 'data'),
    XDG_CACHE_HOME: path.join(temporary, 'cache'), XDG_RUNTIME_DIR: temporary,
    GIT_CONFIG_GLOBAL: '/dev/null', GIT_CONFIG_NOSYSTEM: '1' } });
  for (let index = 0; index < 150; index++) {
    if (ide.exitCode !== null) throw new Error('code-server exited');
    if (logs.ide.includes('HTTP server listening')) break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  if (!logs.ide.includes('HTTP server listening')) throw new Error('code-server did not start');
  const record = JSON.parse(await readFile(meta.record, 'utf8')); record.state = 'READY';
  await writeFile(meta.record + '.new', JSON.stringify(record), { mode: 0o600 }); await rename(meta.record + '.new', meta.record);
  await mark('runtime_ready_ms');
  if(live){
    const {checkScenarioIDE}=await import('./scenario-ide.mjs');
    await checkScenarioIDE(meta.url,process.argv[6],process.argv[7],path.join(output,'scenario.json'));
  }else await historicalRoute();
  async function historicalRoute(){
  browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage', '--disable-gpu', '--host-resolver-rules=MAP *.localhost 127.0.0.1'] });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true });
  page = await context.newPage(); page.setDefaultTimeout(12000);
  page.on('pageerror', error => errors.push(String(error)));
  page.on('console', event => { if (event.type() === 'error') logs.browser = (logs.browser || '') + event.text() + '\n'; });
  await page.goto(meta.url + '/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  if (editRegion || generatorCase) await page.getByLabel('Рабочая ветвь').fill(meta.branch);
  await page.locator('[data-project-id="'+meta.project_id+'"]')
    .getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Вычисления', exact: true })).toBeVisible();
  const branchURL = '/api/v1/projects/' + meta.project_id + '/branches/' + meta.branch;
  const {active_workflow: workflowName} = await readJson(page,branchURL);
  assert.ok(workflowName);
  if (navigate) {
    await page.getByRole('button', { name: 'Вычисления', exact: true }).click();
    const objects = page.getByRole('tab', { name: 'Объекты', exact: true });
    if (await objects.getAttribute('aria-selected') === 'true') await objects.click();
    await page.locator('.react-flow__node[data-id="plan"]').click();
  }
  await page.getByRole('button', { name: 'IDE', exact: true }).click();
  let requestedSelection;
  if (navigate) {
    await page.getByText('Принятый код вычислений', { exact: true }).click();
    await expect(page.locator('nav[aria-label="Шаги в исходнике"]').getByRole('button', { name: 'plan', exact: true })).toHaveAttribute('aria-pressed', 'true');
    const share = page.waitForResponse(r => r.url().endsWith('/selection') && r.request().method() === 'POST');
    await page.getByRole('button', { name: 'Передать участок в IDE', exact: true }).click();
    const response = await share;
    if (!response.ok()) throw new Error('Cannot share declared range: ' + await response.text());
    requestedSelection = await response.json();
  }
  await page.getByRole('button', { name: 'Открыть code-server', exact: true }).click();
  const frame = page.frameLocator('iframe[title="code-server проекта"]');
  await expect(frame.locator('.monaco-workbench')).toBeVisible({ timeout: 18000 });
  const trust = frame.getByRole('button', { name: /Yes, I trust the authors/ });
  if (await trust.isVisible()) await trust.click();
  await expect(frame.locator('.statusbar')).toContainText(/Restricted Mode|APS:/, { timeout: 15000 });
  const restricted = frame.getByRole('button', { name: /Restricted Mode:/ });
  if (await restricted.isVisible()) { await restricted.click(); await frame.getByRole('button', { name: 'Trust', exact: true }).click(); await page.keyboard.press('Escape'); }
  await expect(frame.locator('.statusbar')).toContainText('APS: ' + meta.branch, { timeout: 20000 });
  await mark('embedded_connected_ms');
  async function workspaceSaved(version, timeout=15000) {
    const path='/api/v1/projects/'+meta.project_id+'/workspaces/'+meta.workspace_id;
    await expect.poll(()=>page.evaluate(async url=>(await (await fetch(url)).json()).version,path),{timeout}).toBe(version);
    await expect(frame.locator('.statusbar')).toContainText('APS: '+meta.branch);
  }
  async function openFile(name) {
    const openTab=frame.locator('.tabs-container [role=tab]').filter({hasText:name});
    if (await openTab.count()===1) {
      await openTab.click();
      return;
    }
    await frame.locator('.monaco-workbench').click({ position: { x: 500, y: 100 } });
    await page.keyboard.press('Control+p');
    await frame.locator('.quick-input-widget .input').fill(name);
    await frame.locator('.quick-input-widget').getByRole('option', { name: new RegExp(name.replace('.', '\\.') + ', file results') }).click();
    await expect(frame.locator('.tabs-container')).toContainText(name);
  }
  async function replaceInEditor(file, oldText, newText) {
    const filepath = path.join(meta.folder, file);
    const original = await readFile(filepath, 'utf8');
    assert.equal(original.split(oldText).length, 2, 'Edit requires one source match');
    const expected = original.replace(oldText, () => newText);
    await openFile(file);
    await frame.locator('.monaco-editor .overflow-guard:visible').first().click({ position: { x: 160, y: 30 } });
    await page.keyboard.press('Control+f');
    await frame.getByRole('textbox', { name: 'Find', exact: true }).fill(oldText);
    await expect(frame.locator('.find-widget.visible .matchesCount:visible')).toHaveText('1 of 1');
    await frame.locator('.find-widget.visible').getByRole('button',{name:/^Close/}).click();
    await expect(frame.locator('.find-widget.visible')).toHaveCount(0);
    await page.keyboard.insertText(newText);
    await page.keyboard.press('Control+s');
    await expect.poll(async () => (await readFile(filepath,'utf8'))===expected).toBe(true);
  }
  async function command(title) {
    await expect(frame.locator('.statusbar')).not.toContainText('команда…');
    const palette = frame.locator('.quick-input-widget');
    const [previous, query] = previousCommandTitles.get(title) ?? [undefined, title];
    const current = palette.getByText(title, { exact: true });
    const choice = previous ? current.or(palette.getByText(previous, { exact: true })) : current;
    await page.keyboard.press('F1');
    await palette.locator('.input').fill('>' + query);
    await expect(choice).toBeVisible();
    await choice.click();
    if (title !== 'APS: Закрепить генератор объекта') await expect(palette).not.toBeVisible();
  }
  if (mode === '--scm') {
    const base = '/api/v1/projects/' + meta.project_id + '/workspaces/' + meta.workspace_id;
    const get = suffix => page.evaluate(async address => (await (await fetch(address)).json()), base + suffix);
    const before = await get('');
    await openFile('main.py');
    await frame.locator('.monaco-editor .overflow-guard:visible').first().click({ position: { x: 190, y: 42 } });
    await page.keyboard.press('Control+Home');
    await page.keyboard.insertText('# SCM browser verification\n');
    await page.keyboard.press('Control+s');
    await expect.poll(async () => (await readFile(path.join(meta.folder, 'main.py'), 'utf8')).includes('# SCM browser verification')).toBe(true);
    await frame.getByRole('tab', { name: /Source Control/ }).click();
    const sidebar = frame.locator('.part.sidebar');
    const file = sidebar.getByRole('treeitem').filter({ hasText: 'main.py' });
    await expect(file).toBeVisible();
    await file.hover();
    await file.getByRole('button', { name: /Подготовить файл/ }).click();
    await expect(sidebar.getByText('Подготовленные изменения', { exact: true })).toBeVisible();
    const message = sidebar.getByRole('textbox').first();
    await message.focus();
    await page.keyboard.insertText('Проверка истории из IDE');
    await page.keyboard.press('Control+Enter');
    await expect.poll(async () => (await get('/history')).commits[0].message).toBe('Проверка истории из IDE');
    const latest = await get(''), commit = latest.head_commit;
    assert.equal(latest.version, before.version + 1);
    const previous = await get('/file?path=main.py&revision=' + before.head_commit);
    const saved = await get('/file?path=main.py&revision=' + commit);
    assert.equal(saved.text, '# SCM browser verification\n' + previous.text);
    await sidebar.getByRole('button', { name: /История Git/ }).first().click();
    await frame.getByRole('option', { name: /Проверка истории из IDE/ }).click();
    await frame.getByRole('option', { name: /main.py/ }).click();
    await expect(frame.locator('.monaco-diff-editor:visible').first()).toBeVisible();
    await page.screenshot({ path: path.join(output, 'git-history.png') });
    await writeFile(path.join(output, 'git.json'), JSON.stringify({ status: 'PASS', workspace: meta.workspace_id,
      project: meta.project_id, parent: before.head_commit, commit, message: 'Проверка истории из IDE', diff: true, browser: browser.version() }, null, 2));
  } else if (generatorCase) {
    const file = 'main.py';
    const receipt = JSON.parse(await readFile(generatorCase.receipt, 'utf8'));
    assert.deepEqual([meta.project_id,meta.branch,meta.workspace_id], [receipt.project_id,receipt.branch,receipt.workspace]);
    const workspace = '/api/v1/projects/'+meta.project_id+'/workspaces/'+meta.workspace_id;
    async function checkFiles(version) {
      const current = await readJson(page, workspace);
      assert.equal(current.version, version);
      const files = {};
      for (const name of [file, 'aps-project.json']) {
        const {text} = await readJson(page, workspace+'/file', {path:name,revision:current.head_commit});
        assert.ok((await readFile(path.join(meta.folder, name))).equals(Buffer.from(text)), name+' differs from Git');
        files[name] = text;
      }
      return files;
    }
    let expected = (await checkFiles(meta.version))[file];
    for (const fragment of generatorCase.expected ?? []) assert.ok(expected.includes(fragment));
    for (const [before, after] of generatorCase.replacements) {
      assert.equal(expected.split(before).length, 2, 'Expected one source location for the edit');
      expected = expected.replace(before, () => after);
    }
    const savedVersion = meta.version + (generatorCase.replacements.length ? 1 : 0);
    if (generatorCase.replacements.length) {
      // Paste the complete edit once, so intermediate inconsistent bindings are never saved.
      await openFile(file);
      await frame.locator('.monaco-editor .overflow-guard:visible').first().click({ position: { x: 160, y: 30 } });
      await context.grantPermissions(['clipboard-read', 'clipboard-write']);
      await page.evaluate(text => navigator.clipboard.writeText(text), expected);
      await page.keyboard.press('Control+a');
      await page.keyboard.press('Control+v');
      await page.keyboard.press('Control+s');
      await expect.poll(async () => (await readFile(path.join(meta.folder, file), 'utf8')) === expected).toBe(true);
      await command('APS: Сохранить файл на сервере');
      await workspaceSaved(savedVersion, 15000);
      // The Git commit is visible before the extension has reconciled the open documents.
      await expect(frame.locator('.statusbar')).not.toContainText('команда…', {timeout:20000});
    }
    const saved = (await checkFiles(savedVersion))[file];
    for (const [before, after] of generatorCase.synchronized ?? []) {
      assert.equal(expected.split(before).length, 2);
      expected = expected.replace(before, after);
    }
    assert.equal(saved===expected, true, 'Free code or comments changed on save');
    await command('APS: Закрепить генератор объекта');
    for (const [prompt,value] of [['Имя подготовленного объекта проекта',generatorCase.object],
                                   ['Название программы',generatorCase.script]]) {
      await expect(frame.getByText(prompt,{exact:false}).first()).toBeVisible();
      await frame.locator('.quick-input-widget .input').fill(value);
      await page.keyboard.press('Enter');
    }
    await workspaceSaved(savedVersion+1, 15000);
    await command('APS: Запустить принятую программу');
    let job;
    await expect.poll(async () => {
      const jobs=await page.evaluate(async addr => (await (await fetch(addr)).json()).jobs,workspace+'/jobs');
      job=jobs.find(item=>item.object_name===generatorCase.script && item.operation==='run_script');
      return job?.status;
    }, {timeout:15000, intervals:[500,1000]}).toMatch(/^(QUEUED|WAITING_RESOURCE)$/);
    if (errors.length) throw Error(errors.join('\n'));
    await page.screenshot({path:path.join(output,'generator-ide.png')});
    await writeFile(path.join(output,'submitted.json'), JSON.stringify({job_id:job.id,project_id:meta.project_id,
      workspace:meta.workspace_id,branch:meta.branch,base_revision:meta.revision}));
  } else if (editRegion) {
    const base = '/api/v1/projects/' + meta.project_id;
    const sourceUrl = base + '/branches/' + meta.branch + '/workflow?';
    assert.equal(workflowName,boardReceipt.graph);
    const board = await page.evaluate(async address => {
      const response = await fetch(address);
      if (!response.ok) throw Error('Missing board revision: ' + response.status);
      return response.json();
    }, sourceUrl + new URLSearchParams({revision:meta.revision,object_name:workflowName}));
    const original = board.source_text;
    assert.deepEqual(Object.keys(board.source_map).sort(), Object.keys(board.entity.steps).sort());
    const seedNode = boardReceipt.seed_node ?? 'measure';
    const span = board.source_map[seedNode];
    const oldSeed = boardReceipt.seed_before ?? (seedNode === 'execute' ? 42 : 43);
    const seedArgument = new RegExp('\\bseed\\s*=\\s*' + oldSeed + '\\b');
    const range = original.split('\n').slice(span.start[0]-1, span.end[0]);
    const seedLines = range.filter(line => seedArgument.test(line));
    assert.equal(seedLines.length, 1, 'Expected the seed of the selected step');
    const before = seedLines[0].trim(), after = before.replace(seedArgument, 'seed=44');
    if (!resumeRegion) {
      assert.equal(await readFile(path.join(meta.folder, 'main.py'), 'utf8'), original);
      await replaceInEditor('main.py', before, after);
      await command('APS: Сохранить файл на сервере');
      await workspaceSaved(meta.version+1);
      await command('APS: Применить вычисления');
      await workspaceSaved(meta.version+2, 18000);
      await expect(frame.locator('.statusbar')).not.toContainText('команда…', {timeout:26000});
    }
    const accepted = await page.evaluate(async address => {
      const response = await fetch(address);
      if (!response.ok) throw Error('Missing IDE revision: ' + response.status);
      return response.json();
    }, sourceUrl + new URLSearchParams({object_name:workflowName}));
    assert.equal((await readJson(page,branchURL)).active_workflow,workflowName);
    assert.notEqual(accepted.revision,meta.revision);
    assert.equal(accepted.source_text === original.replace(before, after), true, 'Code outside the edited seed changed');
    if (!checkDraft) assert.equal((await readFile(path.join(meta.folder, 'main.py'), 'utf8')) === accepted.source_text,
      true, 'Open IDE and published Python disagree after applying the graph');
    const program = JSON.parse(await readFile(path.join(meta.folder, 'aps-project.json'), 'utf8')).sections.program;
    assert.equal(accepted.region, program.region);
    assert.deepEqual(Object.keys(accepted.source_map).sort(), Object.keys(board.source_map).sort());
    if (checkDraft) {
      assert.ok(resumeRegion, 'Draft recovery requires the published workspace');
      const workspace = base + '/workspaces/' + meta.workspace_id;
      const get = address => page.evaluate(async path => {
        const response = await fetch(path);
        if (!response.ok) throw Error(String(response.status));
        return response.json();
      }, address);
      const run = (await get(workspace + '/jobs')).jobs.find(j => j.object_name === workflowName && j.status === 'COMPLETE');
      assert.ok(run, 'Expected a completed IDE calculation');
      const broken = after.replace('44)', ')');
      const current = (await get(workspace + '/file?path=main.py')).text;
      if (current === accepted.source_text) {
        await replaceInEditor('main.py', after, broken);
      } else {
        assert.equal(current, accepted.source_text.replace(after,broken));
        await openFile('main.py');
      }
      await command('APS: Проверить вычисления');
      await expect(frame.getByText(/Python содержит синтаксическую ошибку/).first()).toBeVisible({timeout:15000});
      const draft = await get(workspace);
      assert.equal((await get(workspace + '/file?path=main.py')).text, accepted.source_text.replace(after,broken));
      assert.equal((await get(base + '/branches/' + meta.branch)).revision, accepted.revision);
      assert.equal((await get(base + '/jobs/' + run.id + '/result')).revision, accepted.revision);
      await replaceInEditor('main.py', broken, after);
      await command('APS: Сохранить файл на сервере');
      await workspaceSaved(draft.version+1, 18000);
      assert.equal((await get(workspace + '/file?path=main.py')).text, accepted.source_text);
      assert.equal((await get(workspace + '/file?' + new URLSearchParams({path:'main.py',revision:draft.head_commit}))).text,
        accepted.source_text.replace(after,broken));
      console.log('Invalid draft diagnosed, Git revision retained and accepted source restored', run.id);
    } else if (!applyOnly) {
      await openFile('main.py');
      await frame.locator('.monaco-editor .overflow-guard:visible').first().click({position:{x:120,y:20}});
      await page.keyboard.press('Control+g');
      await frame.locator('.quick-input-widget .input').fill(':' + accepted.source_map[seedNode].start[0]);
      await page.keyboard.press('Enter');
      await command('APS: Запустить принятые вычисления');
      let job;
      await expect.poll(async () => {
        const jobs = await page.evaluate(async address => (await (await fetch(address)).json()).jobs, base + '/workspaces/' + meta.workspace_id + '/jobs');
        job = jobs.find(j => j.object_name === workflowName);
        return job?.status;
      }, {timeout:22000, intervals:[500,1000,2000]}).toBe('QUEUED');
      await page.screenshot({ path: path.join(output, mode === '--eop' ? 'eop-ide.png' : 'region-ide.png') });
      if (errors.length) throw Error(errors.join('\n'));
      const options = JSON.parse(await readFile(path.join(meta.folder, 'run.json'), 'utf8'));
      await writeFile(path.join(output, 'ide-job.json'), JSON.stringify({ status: 'QUEUED', project_id: meta.project_id,
        source_revision: meta.revision, revision: accepted.revision, job_id: job.id, branch: meta.branch, graph: workflowName, seed: 44, seed_node: seedNode,
        source_sha256: accepted.source_hash, source_map: accepted.source_map, graph_budget: options.graph?.budget,
        errors, times, isolated_container: false }, null, 2));
    }
  } else if (navigate) {
    await frame.locator('.monaco-workbench').click({ position: { x: 500, y: 100 } });
    await command('APS: Открыть переданное выделение');
    await expect(frame.locator('.tabs-container')).toContainText('main.py');
    const selected = requestedSelection.selection;
    const lines = (await readFile(path.join(meta.folder, 'main.py'), 'utf8')).split(/\r\n|\r|\n/);
    const line = lines[selected.range.start.line].slice(selected.range.start.character, selected.range.end.character);
    if (selected.range.start.line !== selected.range.end.line || !line.includes('planner.schedule('))
      throw new Error('Source map did not identify the schedule operation');
    await command('APS: Передать выделение в APS');
    const ws = '/api/v1/projects/' + meta.project_id + '/workspaces/' + meta.workspace_id;
    await expect.poll(async () => (await page.evaluate(async path => (await (await fetch(path)).json()).selection_id, ws)))
      .not.toBe(requestedSelection.request_id);
    const echoed = await page.evaluate(async path => (await (await fetch(path)).json()), ws + '/selection');
    assert.equal(echoed.current, true);
    assert.equal(echoed.selection.sha256, selected.sha256);
    assert.deepEqual(echoed.selection.range, selected.range);
    assert.deepEqual(errors, []);
    await page.screenshot({ path: path.join(output, 'schedule-source.png') });
    await writeFile(path.join(output, 'navigation.json'), JSON.stringify({ status: 'PASS', selected, line, errors,
      editor: 'code-server', projection: 'selected_function_region', times }, null, 2));
  } else if (prepared) {
    await openFile('tuning.json');
    const before = JSON.parse(await readFile(path.join(meta.folder, 'tuning.json'), 'utf8'));
    if (before.settle_s !== 3) throw new Error('IDE did not open the inspector data');
    await frame.locator('.monaco-editor .overflow-guard').first().click({ position: { x: 150, y: 20 } });
    await page.keyboard.press('Control+f');
    await frame.getByRole('textbox', { name: 'Find', exact: true }).fill('3');
    await expect(frame.locator('.find-widget .matchesCount')).toHaveText('1 of 1');
    await page.keyboard.press('Escape'); await page.keyboard.insertText('4');
    await command('APS: Сохранить файл на сервере');
    await workspaceSaved(meta.version+1);
    await expect.poll(async () => JSON.parse(await readFile(path.join(meta.folder, 'tuning.json'), 'utf8')).settle_s).toBe(4);
    await frame.locator('.monaco-editor .overflow-guard').first().click({ position: { x: 150, y: 20 } });
    await page.keyboard.press('Control+f');
    await frame.getByRole('textbox', { name: 'Find', exact: true }).fill('4');
    await expect(frame.locator('.find-widget .matchesCount')).toHaveText('1 of 1');
    await page.keyboard.press('Escape');
    await command('APS: Передать выделение в APS');
    const agent = page.getByRole('tab', { name: 'Агент', exact: true });
    await agent.click();
    const panel = page.getByRole('tabpanel', { name: 'Агент', exact: true });
    await panel.getByText('Контекст проекта', { exact: true }).click();
    await expect(panel.locator('pre')).toContainText('file_selection');
    const selected = JSON.parse(await panel.locator('pre').innerText()).file_selection;
    const text = await readFile(path.join(meta.folder, selected.file), 'utf8');
    if (selected.file !== 'tuning.json' || selected.version !== meta.version + 1 || selected.workspace_id !== meta.workspace_id
        || selected.range.start.line !== 0 || selected.range.end.line !== 0
        || text.slice(selected.range.start.character, selected.range.end.character) !== '4') throw new Error('Incorrect IDE selection');
    const issuedResponse = page.waitForResponse(r => r.url().endsWith('/api/v1/tokens') && r.request().method() === 'POST');
    await panel.getByRole('button', { name: 'Создать токен клиента' }).click();
    const issued = await (await issuedResponse).json();
    if (!issued.token) throw new Error('No project MCP grant');
    const mcp = await request.newContext({ baseURL: meta.api_loopback, ignoreHTTPSErrors: true,
      extraHTTPHeaders: { Authorization: 'Bearer ' + issued.token, Accept: 'application/json, text/event-stream' } });
    try {
      const reply = await mcp.post('/mcp/', { data: { jsonrpc: '2.0', id: 1, method: 'tools/call', params: {
        name: 'read_workspace_selection', arguments: { workspace_id: meta.workspace_id } } } });
      const read = (await reply.json()).result?.structuredContent;
      if (!read?.current || read.selection.sha256 !== selected.sha256 || read.selection.code_commit !== selected.code_commit
          || JSON.stringify(read.selection.range) !== JSON.stringify(selected.range)) throw new Error('MCP read a different selection');
    } finally { await mcp.dispose(); }
    await panel.getByRole('button', { name: 'Отозвать ' + issued.id.slice(0, 8) }).click();
    await expect(panel.getByRole('status')).toContainText('отозван');
    await writeFile(path.join(output, 'selection-evidence.json'), JSON.stringify({ selected, value: '4', mcp: true }, null, 2));
    await agent.click();
    await frame.locator('.monaco-editor .overflow-guard').first().click({ position: { x: 150, y: 20 } });
    await command('APS: Закрепить генератор объекта');
    for (const [prompt, value] of [['Имя подготовленного объекта проекта', 'carrier-and-instruments-v2'],
      ['Название программы', 'ide-preparation-v3']]) {
      await expect(frame.getByText(prompt, { exact: false }).first()).toBeVisible();
      await frame.locator('.quick-input-widget .input').fill(value); await page.keyboard.press('Enter');
    }
    await workspaceSaved(meta.version+2);
    await command('APS: Запустить принятую программу');
    const prior = JSON.parse(await readFile(path.join(output, 'previous-queue.json'), 'utf8'));
    const workspacePath = '/api/v1/projects/' + meta.project_id + '/workspaces/' + meta.workspace_id;
    let submitted;
    await expect.poll(async () => {
      const jobs = await page.evaluate(async path => (await (await fetch(path)).json()).jobs, workspacePath + '/jobs');
      submitted = jobs.find(job => job.object_name === 'ide-preparation-v3' && job.operation === 'run_script');
      return submitted?.status;
    }, { timeout: 10000 }).toBe('QUEUED');
    if (errors.length) throw new Error(errors.join('\n'));
    await page.screenshot({ path: path.join(output, 'ide-preparation.png'), fullPage: true });
    await writeFile(path.join(output, 'queued.json'), JSON.stringify({ ...prior, phase: 'hosted_ide_submit',
      job_id: submitted.id, input_job_id: prior.job_id, errors, browser: browser.version(), times,
      isolation: 'TRUSTED_LOCAL_FIXTURE' }, null, 2));
  } else {
    await openFile('main.py');
    const source = await readFile(path.join(meta.folder, 'main.py'), 'utf8');
    if (!projectV2) {
      await frame.locator('.monaco-editor .overflow-guard').first().click({ position: { x: 180, y: 40 } });
      await page.keyboard.press('Control+Home'); await page.keyboard.insertText('# Личная правка в IDE APS\n'); await page.keyboard.press('Control+s');
      await command('APS: Сохранить файл на сервере');
      await workspaceSaved(3, 12000);
    }
    const worldLine = source.split('\n').findIndex(line => line.startsWith('def build_world')) + (projectV2 ? 1 : 2);
    if (!sourceMerge) {
      await page.keyboard.press('Control+g'); await frame.locator('.quick-input-widget .input').fill(':' + worldLine);
      await expect(frame.locator('.quick-input-widget .monaco-list-row.focused')).toContainText(new RegExp('go to line ' + worldLine + '\\b','i'));
      await page.keyboard.press('Enter');
      await expect(frame.locator('.quick-input-widget')).not.toBeVisible();
      await expect(frame.locator('.statusbar')).toContainText('Ln ' + worldLine + ',');
    }
    await page.screenshot({ path: path.join(output, 'hosted-code.png'), fullPage: true });
    inspectionToken = await page.evaluate(async ({ project, edit }) => {
      const session = await (await fetch('/api/session')).json();
      const answer = await fetch('/api/v1/tokens', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': session.csrf_token },
        body: JSON.stringify({ project_id: project, scopes: edit ? ['read', 'edit'] : ['read'], agent_id: 'hosted-fixture-inspector' }) });
      return (await answer.json()).token;
    }, { project: meta.project_id, edit: sourceMerge });
    api = await request.newContext({ baseURL: meta.api_loopback, ignoreHTTPSErrors: true, extraHTTPHeaders: { Authorization: 'Bearer ' + inspectionToken } });
    const base = '/api/v1/projects/' + meta.project_id, workspace = base + '/workspaces/' + meta.workspace_id;
    if (!projectV2) {
      const savedFile = await (await api.get(workspace + '/file?path=main.py')).json();
      if (savedFile.text !== '# Личная правка в IDE APS\n' + source) throw new Error('Full user program was not saved from the IDE');
    }
    if (!projectV2) await openFile('workflow.py');
    const workflow = await readFile(path.join(meta.folder, projectV2 ? 'main.py' : 'workflow.py'), 'utf8');
    const edited = sourceMerge ? "# Личный комментарий вне графа\n" + workflow.replace("get='name'", "get='isactive'")
      : projectV2 ? workflow.replace('planner.simulate(plan)', 'planner.simulate(plan, seed=19)')
      : workflow.replace("'seed': 17", "'seed': 19");
    if (edited === workflow) throw new Error('No graph edit');
    await frame.locator('.monaco-editor .overflow-guard').first().click({ position: { x: 180, y: 40 } });
    if (sourceMerge) {
      await page.keyboard.press('Control+Home'); await page.keyboard.insertText('# Личный комментарий вне графа\n');
      await page.keyboard.press('Control+f');
      const find = frame.getByRole('textbox', { name: 'Find', exact: true });
      await find.fill("get='name'");
      await expect(frame.locator('.find-widget .matchesCount')).toHaveText('1 of 1');
      await page.keyboard.press('Escape'); await page.keyboard.insertText("get='isactive'");
    } else if (projectV2) {
      await replaceInEditor('main.py','planner.simulate(plan)','planner.simulate(plan, seed=19)');
    } else {
      await page.keyboard.press('Control+a'); await page.keyboard.insertText(edited);
      await page.keyboard.press('Control+s');
    }
    if (sourceMerge) {
      if (sdkMerge) {
        const result = spawnSync(python, ['-I', 'tests/app/web/sdk_graph_change.py'], { encoding: 'utf8', timeout: 12000,
          input: JSON.stringify({ origin: meta.api_loopback, ca: cert, project: meta.project_id,
            workspace: meta.workspace_id, revision: meta.revision, object_name: workflowName, token: inspectionToken }) });
        if (result.status !== 0) throw new Error('SDK graph edit: ' + (result.stderr || String(result.error)).replaceAll(inspectionToken, '[redacted]'));
        await writeFile(path.join(output, 'sdk-edit.json'), JSON.stringify(JSON.parse(result.stdout), null, 2));
      } else {
        const original = await (await api.get(base + '/branches/work/workflow?' + new URLSearchParams({object_name:workflowName}))).json();
        const graph = structuredClone(original.entity);
        graph.steps.inspect_model.attributes.get = 'provenance';
        const changed = await api.post(base + '/branches/work/configure', { data: { base_revision: meta.revision, entity: graph, source_origin: workflowName } });
        if (!changed.ok()) throw new Error('Could not publish graph edit: ' + await changed.text());
      }
      await command('APS: Сравнить принятый и личный код вычислений');
      await expect(frame.locator('.merge-editor')).toBeVisible({ timeout: 15000 });
      await page.screenshot({ path: path.join(output, 'graph-code-conflict.png'), fullPage: true });
      await command('Merge Editor: Go to Next Unhandled Conflict');
      await command('Merge Editor: Toggle Current Conflict from Right');
      await command('Merge Editor: Complete Merge');
      await command('APS: Применить объединённый код вычислений');
      await workspaceSaved(meta.version+2, 15000);
      const merged = await (await api.get(workspace + '/file?path=main.py')).json();
      if (!merged.text.includes('# Личный комментарий вне графа') || !merged.text.includes("get='provenance'") || merged.text.includes("get='isactive'"))
        throw new Error('Resolved graph edit lost the local comment or selected the wrong operation');
      await command('APS: Применить вычисления');
      await workspaceSaved(meta.version+3, 15000);
      await page.screenshot({ path: path.join(output, 'graph-code-merged.png'), fullPage: true });
    } else {
      await command('APS: Применить вычисления');
      await workspaceSaved(meta.version+(projectV2 ? 2 : 3), 20000);
    }
    if (projectV2) {
      const response = await api.get(base + '/branches/work/workflow?' + new URLSearchParams({object_name:workflowName}));
      if (!response.ok()) throw new Error('No accepted project source: ' + response.status());
      const accepted = await response.json();
      if (accepted.format_id !== 'aps-project-source-2.0' || (!sourceMerge && accepted.source_text !== edited) || accepted.region !== 'simulation'
          || Object.keys(accepted.entity.steps).sort().join(',') !== (sourceMerge ? 'bind,compile,execute,inspect_model,plan' : 'bind,compile,execute,plan')
          || Object.hasOwn(accepted.files, 'analysis.py')) throw new Error('The declared region or its owned files were not preserved');
      await writeFile(path.join(output, 'accepted-source.json'), JSON.stringify(accepted, null, 2));
    }
    assert.equal((await readJson(page,branchURL)).active_workflow,workflowName);
    await command('APS: Запустить принятые вычисления');
    await expect.poll(async () => (await (await api.get(workspace + '/jobs')).json()).jobs.length, { timeout: 15000 }).toBe(1);
    const jobs = (await (await api.get(workspace + '/jobs')).json()).jobs;
    assert.equal(jobs[0].object_name,workflowName);
    await mark('queued_ms');
    await page.screenshot({ path: path.join(output, 'hosted-queued.png'), fullPage: true });
    await browser.close(); browser = null; await finish(ide); await mark('editor_closed_ms');
    record.state = 'STOPPED'; await writeFile(meta.record + '.new', JSON.stringify(record), { mode: 0o600 }); await rename(meta.record + '.new', meta.record);
    if (queueOnly) {
      if (jobs[0].status !== 'QUEUED' || errors.length) throw new Error('The control phase did not leave one clean queued job');
      const report = { status: 'QUEUED', times, errors, workspace_id: meta.workspace_id, project_id: meta.project_id,
        job_id: jobs[0].id, embedded: true, whole_program_saved: true, whole_program_executed: false,
        projection: projectV2 ? 'selected_function_region' : 'literal_pipeline', source_merge: sourceMerge,
        native_merge_editor: sourceMerge, editor_closed: true, worker_started: false,
        isolation: 'TRUSTED_LOCAL_FIXTURE', scientific_acceptance: false, target_acceptance: false };
      await writeFile(path.join(output, 'control-report.json'), JSON.stringify(report, null, 2));
      await writeFile(path.join(output, 'report.json'), JSON.stringify(report, null, 2));
    } else {
    const worker = start('worker', python, ['-I', '-c', 'import sys; from aps_app.jobs.worker import run_worker; run_worker(sys.argv[1],once=True,job_id=sys.argv[2])', path.join(output, 'data'), jobs[0].id]);
    if (await new Promise(resolve => worker.once('exit', resolve)) !== 0) throw new Error('Worker failed');
    const response = await api.get(base + '/jobs/' + jobs[0].id + '/result');
    if (!response.ok()) throw new Error('No saved result: ' + response.status());
    const result = await response.json();
    if (Object.values(result.result.data.steps).some(step => step.status !== 'COMPLETE')) throw new Error('A physical graph step failed');
    await writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
    await mark('result_ms');
    if (errors.length) throw new Error(errors.join('\n'));
    await writeFile(path.join(output, 'report.json'), JSON.stringify({ status: 'PASS', times, errors,
      workspace_id: meta.workspace_id, job_id: jobs[0].id, embedded: true, whole_program_saved: true,
      projection: projectV2 ? 'selected_function_region' : 'literal_pipeline', whole_program_executed: false,
      source_merge: sourceMerge, native_merge_editor: sourceMerge,
      queue_survived_editor: true, isolation: 'TRUSTED_LOCAL_FIXTURE', certificate_trust: 'test CA ignored by browser; explicit CA for Node',
      scientific_acceptance: false, target_acceptance: false }, null, 2));
    }
  }
  }
} catch (error) {
  if (page && browser) {
    await page.screenshot({ path: path.join(output, 'failure.png'), fullPage: true }).catch(() => {});
    await writeFile(path.join(output, 'page.txt'), await page.locator('body').innerText().catch(() => ''));
  }
  let secret;
  try { secret = JSON.parse(await readFile(bootstrapFile, 'utf8')).token; } catch {}
  async function preserveLogs(directory, depth = 0) {
    if (depth > 8) return;
    for (const entry of await readdir(directory, { withFileTypes: true }).catch(() => [])) {
      const file = path.join(directory, entry.name);
      if (entry.isDirectory()) await preserveLogs(file, depth + 1);
      else if (entry.isFile() && /(?:APS.*|exthost|remoteagent)\.log$/.test(entry.name) && (await stat(file)).size < 1024 * 1024) {
        const content = await readFile(file, 'utf8');
        await writeFile(path.join(output, entry.name.startsWith('APS') ? 'extension-output.log' : entry.name), secret ? content.replaceAll(secret, '[REDACTED]') : content);
      }
    }
  }
  if (editorLogRoot) await preserveLogs(editorLogRoot);
  throw error;
} finally {
  if (browser) await browser.close();
  if (api) await api.dispose();
  for (const child of [...children].reverse()) await finish(child);
  for (const [name, text] of Object.entries(logs)) await writeFile(path.join(output, name + '.log'), inspectionToken ? text.replaceAll(inspectionToken, '[REDACTED]') : text);
  await rm(temporary, { recursive: true, force: true });
}
