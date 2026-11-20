'use strict';

const fs = require('node:fs/promises');
const { constants } = require('node:fs');
const path = require('node:path');
const { connection } = require('./client.cjs');

async function loadBootstrap(filename, folder) {
  if (!path.isAbsolute(filename) || !path.isAbsolute(folder)) throw new Error('Нужна серверная конфигурация рабочей области.');
  let handle;
  try {
    handle = await fs.open(filename, constants.O_RDONLY | constants.O_NOFOLLOW);
    const info = await handle.stat();
    if (!info.isFile() || info.uid !== process.getuid() || (info.mode & 0o077) || info.size > 4096)
      throw new Error('unsafe');
    const buffer = Buffer.alloc(4097);
    const { bytesRead } = await handle.read(buffer, 0, buffer.length, 0);
    if (bytesRead > 4096) throw new Error('oversize');
    const value = JSON.parse(buffer.subarray(0, bytesRead).toString('utf8'));
    if (Object.keys(value).sort().join(',') !== 'folder,origin,project,token,workspace'
        || await fs.realpath(value.folder) !== await fs.realpath(folder)) throw new Error('wrong scope');
    return connection(value);
  } catch {
    // JSON parser diagnostics must not quote even part of the credential.
    throw new Error('Серверное подключение IDE недоступно или относится к другой папке.');
  } finally {
    if (handle) await handle.close();
  }
}

module.exports = { loadBootstrap };
