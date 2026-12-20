import { spawn } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

export function startServer(python, output, args = []) {
  const child = spawn(resolve(python), ['-I', 'tests/app/web/server.py', '--output', output, ...args],
    { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
  let log = '';
  for (const stream of [child.stdout, child.stderr]) stream.on('data', chunk => { log += chunk; });

  async function ready() {
    for (let attempt = 0; attempt < 120; attempt++) {
      if (child.exitCode !== null || child.signalCode !== null) throw Error('Server exited: ' + log);
      try {
        const {url} = JSON.parse(await readFile(join(output, 'server.json'), 'utf8'));
        if ((await fetch(url + '/health')).ok) return url;
      } catch { /* Wait for the new listener, including on resume. */ }
      await delay(100);
    }
    throw Error('Server did not become ready: ' + log);
  }

  function signal(groupSignal) {
    try { process.kill(-child.pid, groupSignal); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  }

  async function stop(timeout = 7000) {
    signal('SIGTERM');
    if (child.exitCode === null && child.signalCode === null)
      await Promise.race([new Promise(done => child.once('exit', done)), delay(timeout, undefined, {ref:false})]);
    // The supervisor can exit before its workers release inherited pipes.
    signal('SIGKILL');
    child.stdout.destroy();
    child.stderr.destroy();
    await writeFile(join(output, args.includes('--resume') ? 'server-resume.log' : 'server.log'), log);
  }
  return {ready, stop};
}
