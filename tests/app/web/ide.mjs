// Trusted local code-server fixture, all processes in the same local_check cgroup.
// This does not certify container isolation or a hosted multi-user IDE.
import { spawn } from 'node:child_process';
import { mkdir, mkdtemp, readFile, writeFile, cp, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { chromium, expect, request } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import { chooseDurations, studyFiles } from './ide-study.mjs';

// ide.mjs PYTHON OUTPUT docker LOCAL_URL ACCOUNT_JSON series|all|noise|pause|cancel
// For replay add the previous job.json. For durations pass {project_id, revision,
// results: {опыт1: {job_id, revision, step}, опыт2: {job_id, revision, step}}}.
const [pythonArg, destination, route = 'graph', target, account, study, input] = process.argv.slice(2);
const docker = route === 'docker';
const mode = docker ? 'script' : route;
const program = docker ? 'study_' + study : 'from_ide';
if (docker && (!/^http:\/\/127\.0\.0\.1:\d+\/?$/.test(target) || !account ||
    !['series', 'all', 'noise', 'pause', 'cancel', 'durations', 'replay'].includes(study))) {
  throw new Error('Expected local APS URL, account file and study mode');
}
const previous = docker && ['replay', 'durations'].includes(study) ? JSON.parse(await readFile(input, 'utf8')) : null;
const analysis = docker && study === 'durations';
const branchId = analysis ? previous.analysis_branch ?? 'durations' : previous ? study : 'work';
if (!['graph', 'script'].includes(mode)) throw new Error('Unknown IDE fixture mode');
if (!pythonArg || !destination) throw new Error('usage: ide.mjs INSTALLED_PYTHON FRESH_OUTPUT');
const python = path.resolve(pythonArg), output = path.resolve(destination);
await mkdir(output, { recursive: true });
const processes = [], logs = {};
function start(name, program, args, options = {}) {
  const child = spawn(program, args, { detached: true, stdio: ['ignore', 'pipe', 'pipe'], ...options });
  processes.push(child); logs[name] = '';
  child.stdout.on('data', data => { logs[name] += data; }); child.stderr.on('data', data => { logs[name] += data; });
  return child;
}
async function stop(child) {
  if (child.exitCode !== null) return;
  try { process.kill(-child.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  await Promise.race([new Promise(resolve => child.once('exit', resolve)), new Promise(resolve => setTimeout(resolve, 2000))]);
  try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
}
let browser, api, page, runtime, credential;
const redact = value => credential ? String(value).replaceAll(credential, '[REDACTED]') : String(value);
const started = performance.now(), errors = [];
const timings = {};
async function mark(name) {
  timings[name] = performance.now() - started;
  await writeFile(path.join(output, 'timings.json'), JSON.stringify(timings, null, 2));
}
try {
  let apiUrl = docker ? target : undefined;
  if (!docker) {
    if (mode === 'script') start('usage', '/usr/bin/python3', ['-I', 'tests/app/web/usage_sampler.py', path.join(output, 'memory.jsonl')]);
    const server = start('api', python, ['-I', 'tests/app/web/server.py', '--output', output, '--no-worker',
      ...(mode === 'script' ? ['--script-environment'] : [])]);
    for (let i = 0; i < 120; i++) {
      if (server.exitCode !== null) throw new Error('API stopped: ' + logs.api);
      try { apiUrl = JSON.parse(await readFile(path.join(output, 'server.json'), 'utf8')).url; if ((await fetch(apiUrl + '/health')).ok) break; }
      catch { /* wait for actual readiness */ }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    if (!apiUrl) throw new Error('No API listener');
  }
  api = await request.newContext({ baseURL: apiUrl, failOnStatusCode: docker });
  const credentials = docker ? JSON.parse(await readFile(account, 'utf8')) :
    { username: 'route-owner', password: 'bounded-browser-route-password' };
  const login = await api.post('/api/session/login', { data: credentials, maxRedirects: 0 });
  const headers = { 'X-CSRF-Token': (await login.json()).csrf_token };
  const project = previous ?? await (await api.post('/api/v1/projects', {
    headers, data: { title: docker ? 'IDE ' + study : 'IDE route' } })).json();
  const projectPath = '/api/v1/projects/' + project.project_id;
  await api.post(projectPath + '/branches', { headers, data: { revision: project.revision, branch_id: branchId } });
  let revision = project.revision;
  const entities = [
    { type: 'DataProduct', name: 'input', format_id: 'fixture', data: { value: 7 } },
    { type: 'PipelineDefinition', name: 'graph', profile: { type: 'EngineProfile', name: 'explicit' }, steps: {
      read: { operation: 'inspect', obj: '@input', get: 'data' },
    } },
  ];
  for (const entity of docker ? [] : mode === 'script' ? entities.slice(0, 1) : entities) {
    const response = await api.post(projectPath + '/branches/work/configure', { headers, data: { base_revision: revision, entity } });
    if (!response.ok()) throw new Error(await response.text()); revision = (await response.json()).revision;
  }
  const created = await api.post(projectPath + '/workspaces', { headers, data: { branch_id: branchId, revision, graph_name: mode === 'script' ? '' : 'graph' } });
  if (!created.ok()) throw new Error(await created.text());
  const ws = await created.json(), wsPath = projectPath + '/workspaces/' + ws.id;
  const token = await (await api.post(wsPath + '/credential', { headers })).json();
  if (!token.token) throw new Error('Credential was not issued');
  credential = token.token;
  const fileName = docker ? (study === 'durations' ? 'durations.py' : 'study.py') :
    mode === 'script' ? 'main.py' : 'workflow.py';
  let source, files;
  if (mode === 'graph') source = await (await api.get(wsPath + '/file?' + new URLSearchParams({ path: fileName }))).json();
  const folder = path.join(output, 'editor-project');
  runtime = await mkdtemp(path.join(os.tmpdir(), 'aps-ide-'));
  await mkdir(path.join(folder, '.vscode'), { recursive: true }); await mkdir(runtime, { recursive: true });
  if (docker) {
    files = await studyFiles(study, api, projectPath, headers, previous);
    source = { text: files[fileName] };
  } else if (mode === 'script') {
    source = { text: `import json, os\nfrom pathlib import Path\nfrom planner import MissionPlanner\nfrom planner.storage.local_project_store import ProjectStore\nctx = json.loads(Path(os.environ['APS_SCRIPT_CONTEXT']).read_text())\nstore = ProjectStore(ctx['data_root'])\nwith MissionPlanner(store.open(ctx['project_id']), artifact_store=store) as api:\n    value = api.inspect(api.project.get_item('input'), get='data')['value'] * 2 + ctx['seed']\nPath(ctx['outputs']['answer']).write_text(json.dumps({'value': value}))\nprint('script finished')\n` };
    const configuration = { files: ['main.py'], entrypoint: 'main.py', argv: [], environment: {}, inputs: {},
      outputs: { answer: { path: 'answer.json', media_type: 'application/json', max_bytes: 1024,
        json_schema: { type: 'object', required: ['value'], properties: { value: { type: 'integer' } }, additionalProperties: false } } },
      seed: 3, network: 'none', disk_bytes: 32 * 1024 ** 2, log_bytes: 4096 };
    const run = { environment: { id: 'browser-script', revision: 1 },
      budget: { wall_time_s: 15, cpu_time_s: 15, rss_bytes: 256 * 1024 ** 2, cpu_count: 1, simulator_calls: 0, cancel_grace_s: 1 } };
    files = { 'main.py': source.text, 'script.json': JSON.stringify(configuration, null, 2), 'run.json': JSON.stringify(run, null, 2), 'private.txt': 'Not selected for publication' };
  }
  if (files) {
    const changes = analysis ? { 'run.json': files['run.json'] } : files;
    const saved = await api.post(wsPath + '/files', { headers: { ...headers, 'Idempotency-Key': 'seed-files' }, data: { version: 1, changes } });
    if (!saved.ok()) throw new Error(await saved.text());
    for (const [name, text] of Object.entries(files)) await writeFile(path.join(folder, name), text);
  }
  if (!files) await writeFile(path.join(folder, fileName), source.text);
  if (!docker) await writeFile(path.join(folder, 'bindings.json'), JSON.stringify({ input: 'input' }));
  await writeFile(path.join(folder, '.vscode/settings.json'), JSON.stringify({
    'python.defaultInterpreterPath': python, 'git.openRepositoryInParentFolders': 'never',
    'git.autoRepositoryDetection': false, 'workbench.startupEditor': 'none',
    'editor.minimap.enabled': false, 'editor.autoIndent': 'none',
    'terminal.integrated.profiles.linux': { APS: { path: '/bin/bash', args: ['--noprofile', '--norc'] } },
    'terminal.integrated.defaultProfile.linux': 'APS',
  }, null, 2));
  const portable = path.join(runtime, 'portable'), userData = path.join(portable, 'user-data');
  await mkdir(path.join(userData, 'User'), { recursive: true });
  await writeFile(path.join(userData, 'User', 'settings.json'), JSON.stringify({
    'update.mode': 'none', 'extensions.autoUpdate': false, 'extensions.autoCheckUpdates': false,
    'telemetry.telemetryLevel': 'off', 'workbench.enableExperiments': false,
    'workbench.tips.enabled': false, 'workbench.startupEditor': 'none',
    'chat.disableAIFeatures': true, 'chat.agent.enabled': false,
    'chat.instructionsFilesLocations': { '.github/instructions': false, '.claude/rules': false },
    'chat.promptFilesLocations': { '.github/prompts': false },
  }));
  await mkdir(path.join(runtime, 'run'), { mode: 0o700 }); await mkdir(path.join(runtime, 'tmp'));
  const extensions = docker ? path.join(runtime, 'extensions') :
    path.resolve(target || 'build/verification/app/g4/workspaces/installed-extensions');
  if (docker) await cp('src/app/ide_extension', path.join(extensions, 'aps.aps-workspace'), {
    recursive: true, filter: file => path.basename(file) !== 'node_modules',
  });
  const config = path.join(runtime, 'config.yaml'); await writeFile(config, 'auth: none\nbind-addr: 127.0.0.1:0\n');
  const ide = start('ide', path.resolve('build/tools/code-server-4.145.2-linux-amd64/bin/code-server'), [
    '--config', config, '--user-data-dir', userData, '--extensions-dir', extensions,
    '--disable-telemetry', '--disable-update-check', '--disable-getting-started-override', '--locale', 'en', folder,
  ], { env: { ...Object.fromEntries(['HOME', 'LANG', 'LC_ALL', 'TZ', 'OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'].filter(key => process.env[key]).map(key => [key, process.env[key]])),
    NODE_OPTIONS: '--max-old-space-size=192', VSCODE_PORTABLE: portable,
    PATH: path.dirname(python) + path.delimiter + '/usr/local/bin:/usr/bin:/bin', TMPDIR: path.join(runtime, 'tmp'), XDG_RUNTIME_DIR: path.join(runtime, 'run'),
    XDG_CONFIG_HOME: path.join(runtime, 'xdg-config'), XDG_DATA_HOME: path.join(runtime, 'xdg-data'), XDG_CACHE_HOME: path.join(runtime, 'xdg-cache'),
    GIT_CONFIG_GLOBAL: '/dev/null', GIT_CONFIG_NOSYSTEM: '1' } });
  let ideUrl;
  for (let i = 0; i < 150; i++) {
    if (ide.exitCode !== null) throw new Error('IDE stopped: ' + logs.ide);
    const match = logs.ide.match(/HTTP server listening on http:\/\/127\.0\.0\.1:(\d+)/);
    if (match && Number(match[1]) > 0) { ideUrl = 'http://localhost:' + match[1]; break; }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  if (!ideUrl) throw new Error('No IDE listener: ' + logs.ide);
  browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
  const context = await browser.newContext({ viewport: { width: 1366, height: docker ? 768 : 900 } });
  page = await context.newPage(); page.setDefaultTimeout(10000);
  page.on('pageerror', error => errors.push(String(error)));
  await page.goto(ideUrl + '/?folder=' + encodeURIComponent(folder));
  await expect(page.locator('.monaco-workbench')).toBeVisible({ timeout: 15000 });
  async function command(title) {
    await expect(page.locator('.statusbar')).toContainText('APS:', { timeout: 15000 });
    await expect(page.locator('.statusbar')).not.toContainText('команда…');
    await page.keyboard.press('F1');
    const input = page.locator('.quick-input-widget .input');
    await input.fill(typeof title === 'string' ? '>' + title : '>APS');
    await page.locator('.quick-input-widget').getByText(title, { exact: true }).click();
  }
  const trust = page.getByRole('button', { name: /Yes, I trust the authors/ });
  if (await trust.isVisible()) await trust.click();
  await expect(page.locator('.statusbar')).toContainText(/Restricted Mode|APS: подключить/, { timeout: 15000 });
  if (await page.getByRole('button', { name: /Restricted Mode:/ }).isVisible()) {
    await page.getByRole('button', { name: /Restricted Mode:/ }).click();
    await page.getByRole('button', { name: 'Trust', exact: true }).click();
    await page.keyboard.press('Escape');
  }
  await command('APS: Подключить рабочую область');
  await expect(page.locator('.quick-input-widget')).toContainText('Вставьте подключение редактора');
  const input = page.locator('.quick-input-widget .input');
  await input.fill(JSON.stringify({ origin: apiUrl, project: project.project_id, workspace: ws.id, token: token.token }));
  await page.keyboard.press('Enter');
  await expect(page.locator('.statusbar')).toContainText('APS: ' + branchId, { timeout: 15000 });
  await mark('connected_ms');
  // Open the real local document through VS Code's file picker.
  await page.keyboard.press('Control+p');
  await page.locator('.quick-input-widget .input').fill(fileName);
  await page.locator('.quick-input-widget').getByRole('option', { name: new RegExp(fileName.replace('.', '\\.') + ', file results') }).click();
  await expect(page.locator('.tabs-container')).toContainText(fileName);
  const editor = page.locator('.monaco-editor .view-lines').first();
  await editor.click({ position: { x: 120, y: 20 } });
  await page.keyboard.press(docker ? 'Control+Home' : 'Control+a');
  const comment = '# Edited in code-server\n';
  const edited = comment + (docker ? source.text : mode === 'script' ?
    source.text.replace('* 2', '* 3') : source.text.replace("'read':", "'measurement':"));
  await page.keyboard.insertText(docker ? comment : edited); await page.keyboard.press('Control+s');
  await expect.poll(() => readFile(path.join(folder, fileName), 'utf8')).toBe(edited);
  if (analysis) {
    await command('APS: Сохранить файл на сервере');
    await expect.poll(async () => (await (await api.get(wsPath)).json()).version, { timeout: 15000 }).toBe(3);
    await mark('saved_ms');
    await command('APS: Запустить анализ');
    await chooseDurations(page, api, wsPath, previous.results, mark);
  } else {
    await command(mode === 'script' ? 'APS: Применить программу' : /^APS: Применить (?:вычисления|граф)$/);
    if (mode === 'script') {
      await expect(page.locator('.quick-input-widget')).toContainText('Название программы', { timeout: 15000 });
      await page.locator('.quick-input-widget .input').fill(program);
      await page.keyboard.press('Enter');
    }
  }
  const definition = items => analysis ? Object.values(items).find(item =>
    item.provenance?.workspace?.workspace_id === ws.id && item.artifacts?.['code/durations.py']) : items[program];
  await expect.poll(async () => {
    const branch = await (await api.get(projectPath + '/branches/' + branchId)).json();
    return mode === 'script' ? definition(branch.project.items)?.type : branch.project.items.graph?.steps?.measurement?.operation;
  }, { timeout: 15000 }).toBe(mode === 'script' ? 'DataProduct' : 'inspect');
  // The HTTP commit can precede receipt delivery to the extension. Wait for
  // its acknowledged state before issuing the next interactive command.
  await expect.poll(async () => (await (await api.get(wsPath)).json()).version).toBe(mode === 'script' ? 4 : 3);
  await expect(page.locator('.statusbar')).toContainText('APS: ' + branchId);
  await mark('applied_ms');
  if (!analysis) await command(mode === 'script' ? 'APS: Запустить принятую программу' : /^APS: Запустить (?:принятые вычисления|принятый граф на worker)$/);
  await expect.poll(async () => (await (await api.get(wsPath + '/jobs')).json()).jobs.length, { timeout: 20000 }).toBe(1);
  await mark('queued_ms');
  const jobs = (await (await api.get(wsPath + '/jobs')).json()).jobs;
  await page.screenshot({ path: docker ? path.join('build/screenshots', 'ide-' + study + '.png') :
    path.join(output, 'ide.png'), fullPage: true });
  const applied = await (await api.get(projectPath + '/branches/' + branchId)).json();
  await browser.close(); browser = null; await mark('browser_closed_ms'); await stop(ide); await mark('ide_stopped_ms');
  if (docker) {
    // The operator starts the real queue worker separately after the IDE exits.
    const accepted = definition(applied.project.items);
    expect(Object.keys(accepted.artifacts)).toEqual(['code/' + fileName]);
    if (analysis) {
      expect(Object.keys(accepted.provenance.results).sort()).toEqual(['опыт1', 'опыт2']);
      expect(accepted.provenance.results).toMatchObject(previous.results);
    }
    expect(jobs[0].id).toBeTruthy();
    expect(applied.revision).toBeTruthy();
    const receipt = { job_id: jobs[0].id, project_id: project.project_id, branch_id: branchId,
      workspace_id: ws.id, revision: applied.revision, study };
    await writeFile(path.join(output, 'job.json'), JSON.stringify(receipt, null, 2));
  } else {
    // Accepted work survives the editor, and executes in the existing separate worker.
    const worker = start('worker', python, mode === 'script' ? ['-I', 'tests/app/web/script_worker.py', '--output', output, '--job', jobs[0].id] : ['-I', '-c',
      'import os,sys; os.environ.pop("APS_DATABASE_URL",None); from aps_app.jobs.worker import run_worker; run_worker(sys.argv[1],once=True,job_id=sys.argv[2])',
      path.join(output, 'data'), jobs[0].id]);
    await new Promise(resolve => worker.once('exit', resolve));
    await mark('worker_stopped_ms');
    if (worker.exitCode !== 0) throw new Error('Worker failed: ' + logs.worker);
    const result = await api.get(wsPath + '/jobs/' + jobs[0].id + '?result=true');
    if (!result.ok()) throw new Error(await result.text());
    const saved = await result.json();
    if (mode === 'graph' && saved.result.data.steps.measurement.output.value.value !== 7) throw new Error('Wrong worker result');
    if (mode === 'script') {
      const checked = JSON.parse(await readFile(path.join(output, 'script-worker.json'), 'utf8'));
      if (checked.output.value !== 24 || checked.starts !== 1) throw new Error('Wrong script output');
      if (Object.keys(applied.project.items.from_ide.artifacts).join() !== 'code/main.py') throw new Error('Unselected personal file was published');
    }
    if (saved.manifest.provenance.experiment_revision.workspace.workspace_id !== ws.id) throw new Error('Missing workspace provenance');
    await writeFile(path.join(output, 'result.json'), JSON.stringify(saved, null, 2));
    await writeFile(path.join(output, 'report.json'), JSON.stringify({ status: 'PASS', apiUrl, ideUrl,
      workspace: ws.id, project: project.project_id, applied_revision: applied.revision,
      duration_ms: performance.now() - started, editor_stopped_before_worker: true,
      pinned_planner_interpreter: python, errors, mode, container_acceptance: false, scientific_acceptance: false,
      container_transport: mode === 'script' ? 'fixture; Python child and collector are real' : null }, null, 2));
  }
} catch (error) {
  if (page && browser) {
    await page.screenshot({ path: path.join(output, 'failure.png'), fullPage: true }).catch(() => {});
    await writeFile(path.join(output, 'page.txt'), redact(await page.locator('body').innerText().catch(() => '')));
  }
  throw new Error(redact(error.stack || error.message));
} finally {
  if (browser) await browser.close();
  if (api) await api.dispose();
  for (const child of processes.reverse()) { await stop(child); child.stdout.destroy(); child.stderr.destroy(); }
  if (!docker) for (const [name, log] of Object.entries(logs)) await writeFile(path.join(output, name + '.log'), redact(log));
  await writeFile(path.join(output, 'timings.json'), JSON.stringify(timings, null, 2));
  if (runtime && !docker) await cp(path.join(runtime, 'portable/user-data/logs'), path.join(output, 'ide-logs'), { recursive: true }).catch(() => {});
  if (runtime) await rm(runtime, { recursive: true, force: true });
}
