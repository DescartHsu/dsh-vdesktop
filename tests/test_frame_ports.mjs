import { test } from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdtemp, rmdir } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

test('reserved Windows port block falls back and serves the DSH client', async () => {
  const { outputFiles } = await build({
    entryPoints: ['src/frameServer.ts'], write: false, bundle: true, platform: 'node', format: 'esm',
  });
  const { FrameServer } = await import('data:text/javascript;base64,' +
    Buffer.from(outputFiles[0].contents).toString('base64'));
  const frameDir = await mkdtemp(join(tmpdir(), 'dshv-ports-'));
  const listen = FrameServer.prototype.listenOne;
  FrameServer.prototype.listenOne = function (port) {
    if (port >= 8790 && port <= 8889) throw Object.assign(new Error('reserved'), { code: 'EACCES' });
    return listen.call(this, 0);
  };
  let server;
  try {
    server = await FrameServer.start({
      cfg: { framePort: 8790, framePortMax: 8799, frameDir },
      supervisor: { call: async () => ({ desktops: ['dshv-test'] }) }, log() {},
    });
    const url = 'http://127.0.0.1:' + server.port + '/vdesk/desktops';
    const response = await fetch(url, { headers: { Origin: 'dsh-app://app' } });
    assert.equal(response.headers.get('Access-Control-Allow-Origin'), 'dsh-app://app');
    assert.deepEqual(await response.json(), { desktops: ['dshv-test'] });
    assert.equal((await fetch(url, { headers: { Origin: 'https://example.com' } })).status, 403);
  } finally {
    FrameServer.prototype.listenOne = listen;
    await server?.close();
    await rmdir(frameDir);
  }
});
