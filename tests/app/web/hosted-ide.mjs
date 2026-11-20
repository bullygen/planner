// Actual code-server inside APS through the authenticated TLS/Unix-socket gateway.
// The local runtime is a trusted fixture, not rootless container acceptance.
import { spawn } from 'node:child_process';
import { mkdir, mkdtemp, readFile, writeFile, rename, rm, chmod, readdir, stat } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { chromium, expect, request } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [pythonArg, extensionsArg, destination, mode] = process.argv.slice(2);
const sourceMerge = mode === '--source-merge';
const projectV2 = mode === '--project-v2' || sourceMerge;
const queueOnly = process.argv.includes('--queue-only');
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
    '--cert', cert, '--key', key, '--inputs', 'build/verification/planner/antenna-instruments/browser-inputs.json',
    ...(projectV2 ? ['--project-v2'] : []), ...(sourceMerge ? ['--source-merge'] : [])]);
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
    'workbench.secondarySideBar.defaultVisibility': 'hidden',
    'chat.disableAIFeatures': true, 'chat.agent.enabled': false,
    'github.gitAuthentication': false,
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
  browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage', '--disable-gpu', '--host-resolver-rules=MAP *.localhost 127.0.0.1'] });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true });
  page = await context.newPage(); page.setDefaultTimeout(12000);
  page.on('pageerror', error => errors.push(String(error)));
  page.on('console', event => { if (event.type() === 'error') logs.browser = (logs.browser || '') + event.text() + '\n'; });
  await page.goto(meta.url + '/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  await page.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
  await page.getByRole('button', { name: 'Код', exact: true }).click();
  await page.getByRole('button', { name: 'Открыть code-server', exact: true }).click();
  const frame = page.frameLocator('iframe[title="code-server проекта"]');
  await expect(frame.locator('.monaco-workbench')).toBeVisible({ timeout: 18000 });
  const trust = frame.getByRole('button', { name: /Yes, I trust the authors/ });
  if (await trust.isVisible()) await trust.click();
  await expect(frame.locator('.statusbar')).toContainText(/Restricted Mode|APS:/, { timeout: 15000 });
  const restricted = frame.getByRole('button', { name: /Restricted Mode:/ });
  if (await restricted.isVisible()) { await restricted.click(); await frame.getByRole('button', { name: 'Trust', exact: true }).click(); await page.keyboard.press('Escape'); }
  await expect(frame.locator('.statusbar')).toContainText('APS: work', { timeout: 20000 });
  await mark('embedded_connected_ms');
  async function openFile(name) {
    await frame.locator('.monaco-workbench').click({ position: { x: 500, y: 100 } });
    await page.keyboard.press('Control+p');
    await frame.locator('.quick-input-widget .input').fill(name);
    await frame.locator('.quick-input-widget').getByRole('option', { name: new RegExp(name.replace('.', '\\.') + ', file results') }).click();
    await expect(frame.locator('.tabs-container')).toContainText(name);
  }
  async function command(title, answer) {
    await expect(frame.locator('.statusbar')).not.toContainText('команда…');
    await page.keyboard.press('F1'); await frame.locator('.quick-input-widget .input').fill('>' + title);
    await expect(frame.locator('.quick-input-widget').getByText(title, { exact: true })).toBeVisible();
    await frame.locator('.quick-input-widget').getByText(title, { exact: true }).click();
    if (answer !== undefined) {
      await expect(frame.getByText(/Имя принятого графа для сравнения с личным кодом/)).toBeVisible();
      await frame.locator('.quick-input-widget .input').fill(answer); await page.keyboard.press('Enter');
    }
    await expect(frame.locator('.quick-input-widget')).not.toBeVisible();
  }
  await openFile('main.py');
  const source = await readFile(path.join(meta.folder, 'main.py'), 'utf8');
  if (!projectV2) {
    await frame.locator('.monaco-editor .overflow-guard').first().click({ position: { x: 180, y: 40 } });
    await page.keyboard.press('Control+Home'); await page.keyboard.insertText('# Личная правка в IDE APS\n'); await page.keyboard.press('Control+s');
    await command('APS: Сохранить файл на сервере');
    await expect(frame.locator('.statusbar')).toContainText('APS: work · v3', { timeout: 12000 });
  }
  const worldLine = source.split('\n').findIndex(line => line.startsWith('def build_world')) + (projectV2 ? 1 : 2);
  if (!sourceMerge) {
    await page.keyboard.press('Control+g'); await frame.locator('.quick-input-widget .input').fill(':' + worldLine);
    await expect(frame.locator('.quick-input-widget .monaco-list-row.focused')).toContainText('Go to line ' + worldLine);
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
    : projectV2 ? '# Личная правка в IDE APS\n' + workflow.replace('bound = planner.run_task', 'bound_world = planner.run_task').replace('planner.run_task(bound,', 'planner.run_task(bound_world,')
    : workflow.replace("'name': 'instrument-workflow'", "'name': 'from_hosted_ide'").replace("'seed': 17", "'seed': 19");
  if (edited === workflow) throw new Error('No graph edit');
  await frame.locator('.monaco-editor .overflow-guard').first().click({ position: { x: 180, y: 40 } });
  if (sourceMerge) {
    await page.keyboard.press('Control+Home'); await page.keyboard.insertText('# Личный комментарий вне графа\n');
    await page.keyboard.press('Control+f');
    const find = frame.getByRole('textbox', { name: 'Find', exact: true });
    await find.fill("get='name'");
    await expect(frame.locator('.find-widget .matchesCount')).toHaveText('1 of 1');
    await page.keyboard.press('Escape'); await page.keyboard.insertText("get='isactive'");
  } else { await page.keyboard.press('Control+a'); await page.keyboard.insertText(edited); }
  if (!projectV2) await page.keyboard.press('Control+s');
  if (sourceMerge) {
    const original = await (await api.get(base + '/branches/work/workflow?object_name=from_project_ide')).json();
    const graph = structuredClone(original.entity); graph.name = 'graph_edit';
    graph.steps.inspect_model.attributes.get = 'provenance';
    const changed = await api.post(base + '/branches/work/configure', { data: { base_revision: meta.revision, entity: graph, source_origin: 'from_project_ide' } });
    if (!changed.ok()) throw new Error('Could not publish graph edit: ' + await changed.text());
    await command('APS: Сравнить принятый граф с личным кодом', 'graph_edit');
    await expect(frame.locator('.merge-editor')).toBeVisible({ timeout: 15000 });
    await page.screenshot({ path: path.join(output, 'graph-code-conflict.png'), fullPage: true });
    await command('Merge Editor: Go to Next Unhandled Conflict');
    await command('Merge Editor: Toggle Current Conflict from Right');
    await command('Merge Editor: Complete Merge');
    await command('APS: Применить слияние графа и кода');
    await expect(frame.locator('.statusbar')).toContainText('APS: work · v5', { timeout: 15000 });
    const merged = await (await api.get(workspace + '/file?path=main.py')).json();
    if (!merged.text.includes('# Личный комментарий вне графа') || !merged.text.includes("get='provenance'") || merged.text.includes("get='isactive'"))
      throw new Error('Resolved graph edit lost the local comment or selected the wrong operation');
    await openFile('aps-project.json');
    await frame.locator('.monaco-editor .overflow-guard').first().click({ position: { x: 180, y: 40 } });
    await page.keyboard.press('Control+f');
    await frame.getByRole('textbox', { name: 'Find', exact: true }).fill('graph_edit');
    await expect(frame.locator('.find-widget .matchesCount')).toHaveText('1 of 1');
    await page.keyboard.press('Escape'); await page.keyboard.insertText('merged_from_ide');
    await command('APS: Применить граф');
    await expect(frame.locator('.statusbar')).toContainText('APS: work · v7', { timeout: 15000 });
    await page.screenshot({ path: path.join(output, 'graph-code-merged.png'), fullPage: true });
  } else {
    await command('APS: Применить граф');
    await expect(frame.locator('.statusbar')).toContainText('APS: work · v' + (projectV2 ? 4 : 5), { timeout: 20000 });
  }
  if (projectV2) {
    const response = await api.get(base + '/branches/work/workflow?object_name=' + (sourceMerge ? 'merged_from_ide' : 'from_project_ide'));
    if (!response.ok()) throw new Error('No accepted project source: ' + response.status());
    const accepted = await response.json();
    if (accepted.format_id !== 'aps-project-source-2.0' || (!sourceMerge && accepted.source_text !== edited) || accepted.region !== 'simulation'
        || Object.keys(accepted.entity.steps).sort().join(',') !== (sourceMerge ? 'bind,compile,execute,inspect_model,plan' : 'bind,compile,execute,plan')
        || Object.hasOwn(accepted.files, 'analysis.py')) throw new Error('The declared region or its owned files were not preserved');
    await writeFile(path.join(output, 'accepted-source.json'), JSON.stringify(accepted, null, 2));
  }
  await command('APS: Запустить принятый граф на worker');
  await expect.poll(async () => (await (await api.get(workspace + '/jobs')).json()).jobs.length, { timeout: 15000 }).toBe(1);
  const jobs = (await (await api.get(workspace + '/jobs')).json()).jobs;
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
