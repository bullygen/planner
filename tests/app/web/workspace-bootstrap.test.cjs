const assert = require('node:assert/strict');
const { mkdtemp, writeFile, mkdir, symlink, rm } = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { loadBootstrap } = require('../../../src/app/ide_extension/bootstrap.cjs');

test('controller bootstrap binds a private regular file to its exact folder and hides secrets on failure', async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'aps-bootstrap-'));
  try {
    const folder = path.join(root, 'project'), other = path.join(root, 'other');
    await mkdir(folder); await mkdir(other);
    const file = path.join(root, 'connection.json');
    const value = { origin: 'https://aps.example', project: 'aps_' + 'a'.repeat(32), workspace: 'b'.repeat(32),
      token: 'aps_never-in-error', folder };
    await writeFile(file, JSON.stringify(value), { mode: 0o600 });
    const connected = await loadBootstrap(file, folder);
    assert.equal(connected.workspace, value.workspace);
    assert.equal(connected.token, value.token);
    await assert.rejects(loadBootstrap(file, other), error => !error.message.includes(value.token));
    const link = path.join(root, 'link.json'); await symlink(file, link);
    await assert.rejects(loadBootstrap(link, folder));
    await writeFile(file, '{"token":"aps_never-in-error",broken');
    await assert.rejects(loadBootstrap(file, folder), error => !error.message.includes(value.token));
  } finally { await rm(root, { recursive: true, force: true }); }
});
