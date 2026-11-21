// Test-only protocol runtime: one real RunScript child, no container acceptance.
import { spawn } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';

export async function runPreparation({ request, python, output, workspaceURL, projectURL, headers, configuration, label }) {
  const ws = await (await request.get(workspaceURL)).json();
  const branch = await (await request.get(projectURL + '/branches/work')).json();
  const post = async (url, data, suffix) => {
    const response = await request.post(url, { headers: { ...headers, 'Idempotency-Key': label + '-' + suffix }, data });
    if (!response.ok()) throw new Error(await response.text());
    return response.json();
  };
  const applied = await post(workspaceURL + '/scripts', { version: ws.version, base_revision: branch.revision, name: label, configuration }, 'apply');
  const queued = await post(workspaceURL + '/scripts/jobs', { version: applied.workspace_version, script_request: applied.script_request,
    budget: { cpu_count: 1, rss_bytes: 536870912, wall_time_s: 25, cpu_time_s: 25 }, environment: { id: 'browser-script', revision: 1 } }, 'run');
  const child = spawn(path.resolve(python), ['-I', 'tests/app/web/script_worker.py', '--output', output,
    '--job', queued.job_id, '--output-name', 'project'], { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
  let logs = '';
  child.stdout.on('data', data => { logs += data; }); child.stderr.on('data', data => { logs += data; });
  try {
    if (await new Promise(resolve => child.once('exit', resolve)) !== 0) throw new Error('Preparation worker failed');
  } finally {
    if (child.exitCode === null && child.signalCode === null) {
      try { process.kill(-child.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
      await Promise.race([new Promise(resolve => child.once('exit', resolve)), new Promise(resolve => setTimeout(resolve, 2000))]);
      try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
    }
    await writeFile(path.join(output, label + '-worker.log'), logs);
  }
  await writeFile(path.join(output, label + '-worker.json'), await readFile(path.join(output, 'script-worker.json')));
  const before = await (await request.get(projectURL + '/branches/work')).json();
  const preview = await post(workspaceURL + '/preparations', { version: applied.workspace_version, base_revision: before.revision,
    job_id: queued.job_id, output_name: 'project' }, 'preview');
  if (preview.status !== 'ready') throw new Error('Preparation preview is not ready');
  const unchanged = await (await request.get(projectURL + '/branches/work')).json();
  if (unchanged.revision !== before.revision) throw new Error('Preview published configurations');
  const adopted = await post(workspaceURL + '/preparations/' + preview.request_id + '/apply', { version: applied.workspace_version }, 'adopt');
  return { ...adopted, job_id: queued.job_id };
}
