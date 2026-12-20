'use strict';

// Explicit private CA support for LAN deployments. Certificate verification stays on.
const fs = require('node:fs');
const https = require('node:https');

function tlsTransport(filename) {
  const fd = fs.openSync(filename, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
  let ca;
  try {
    const info = fs.fstatSync(fd);
    if (!info.isFile() || (info.mode & 0o022) || info.size > 1024 * 1024) throw new Error('1995_UI_IDE_CA_FILE_INVALID: Недопустимый CA-файл APS.');
    const buffer = Buffer.alloc(1024 * 1024 + 1), length = fs.readSync(fd, buffer, 0, buffer.length, 0);
    if (length > 1024 * 1024) throw new Error('1996_UI_IDE_CA_FILE_TOO_LARGE: CA-файл APS слишком большой.');
    ca = buffer.subarray(0, length);
  } finally { fs.closeSync(fd); }
  const agent = new https.Agent({ ca, rejectUnauthorized: true, keepAlive: true });
  const transport = (url, options = {}) => new Promise((resolve, reject) => {
    if (new URL(url).protocol !== 'https:') { reject(new Error('1997_UI_IDE_CA_REQUIRES_HTTPS: Для настроенного CA нужен HTTPS.')); return; }
    const request = https.request(url, { agent, method: options.method || 'GET', headers: options.headers, signal: options.signal }, response => {
      if (options.headers?.Accept === 'application/octet-stream' && response.statusCode === 200) {
        resolve({ ok: true, status: 200, body: response });
        return;
      }
      const chunks = []; let size = 0;
      response.on('data', chunk => {
        size += chunk.length;
        if (size > 8 * 1024 * 1024) response.destroy(new Error('2049_UI_IDE_RESPONSE_TOO_LARGE: Ответ APS превышает 8 MiB.'));
        else chunks.push(chunk);
      });
      response.on('error', reject);
      response.on('end', () => resolve({ ok: response.statusCode >= 200 && response.statusCode < 300,
        status: response.statusCode, headers: new Headers(response.headers),
        json: async () => {
          try { return JSON.parse(Buffer.concat(chunks).toString('utf8')); }
          catch { throw new Error('2048_UI_IDE_RESPONSE_NOT_JSON: APS вернул ответ, который не является JSON.'); }
        } }));
    });
    request.on('error', reject);
    if (options.body?.pipe) require('node:stream/promises').pipeline(options.body, request).catch(reject);
    else request.end(options.body);
  });
  transport.dispose = () => agent.destroy();
  return transport;
}

module.exports = { tlsTransport };
