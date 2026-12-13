const assert = require('node:assert/strict');
const { mkdtemp, readFile, rm, chmod } = require('node:fs/promises');
const { execFileSync } = require('node:child_process');
const https = require('node:https');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { tlsTransport } = require('../../../src/app/ide_extension/tls.cjs');

test('private CA enables verified LAN TLS and rejects an unrelated certificate', async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'aps-ca-'));
  let server, transport, wrong;
  try {
    for (const name of ['right', 'wrong']) execFileSync('openssl', ['req', '-x509', '-newkey', 'ec',
      '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-keyout', path.join(root, name + '.key'),
      '-out', path.join(root, name + '.pem'), '-days', '1', '-subj', '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1'], { stdio: 'ignore' });
    for (const name of ['right', 'wrong']) await chmod(path.join(root, name + '.pem'), 0o644);
    server = https.createServer({ key: await readFile(path.join(root, 'right.key')), cert: await readFile(path.join(root, 'right.pem')) },
      (req, response) => {
        if (req.url === '/binary') { req.pipe(response); return; }
        response.setHeader('Content-Type', 'application/json'); response.end('{"verified":true}'); });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const url = 'https://127.0.0.1:' + server.address().port;
    transport = tlsTransport(path.join(root, 'right.pem'));
    assert.deepEqual(await (await transport(url, { signal: AbortSignal.timeout(3000) })).json(), { verified: true });
    const large = Buffer.alloc(9 * 1024 ** 2, 0xab);
    const streamed = await transport(url + '/binary', { method: 'PUT', headers: { Accept: 'application/octet-stream' },
      body: require('node:stream').Readable.from([large]), signal: AbortSignal.timeout(3000) });
    let count = 0;
    for await (const chunk of streamed.body) count += chunk.length;
    assert.equal(count, large.length);
    wrong = tlsTransport(path.join(root, 'wrong.pem'));
    await assert.rejects(wrong(url, { signal: AbortSignal.timeout(3000) }));
  } finally {
    transport?.dispose(); wrong?.dispose();
    if (server) await new Promise(resolve => server.close(resolve));
    await rm(root, { recursive: true, force: true });
  }
});
