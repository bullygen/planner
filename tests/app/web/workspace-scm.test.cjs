'use strict';
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { localFile } = require('../../../src/app/ide_extension/scm.cjs');

test('SCM compares Git blobs and never stages a symlink or binary as a deletion', async t => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'aps-scm-files-'));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const content = Buffer.from('Проверка\n');
  await fs.writeFile(path.join(root, 'file'), content);
  assert.deepEqual(await localFile(root, 'file'), { text: content.toString(),
    hash: createHash('sha1').update('blob ' + content.length + '\0').update(content).digest('hex') });
  await fs.symlink('missing', path.join(root, 'link'));
  for (const name of ['link', 'link/child']) assert.equal(await localFile(root, name), undefined);
  await fs.writeFile(path.join(root, 'binary'), Buffer.of(0, 1));
  assert.equal(await localFile(root, 'binary'), undefined);
  assert.equal(await localFile(root, 'missing/child'), null);
});
