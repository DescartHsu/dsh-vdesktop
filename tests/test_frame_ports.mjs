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
      supervisor: { call: async (method, params) => method === 'desktop.list'
        ? { desktops: ['dshv-test'] } : { method, ...params } }, log() {},
    });
    const url = 'http://127.0.0.1:' + server.port + '/vdesk/desktops';
    const response = await fetch(url, { headers: { Origin: 'dsh-app://app' } });
    assert.equal(response.headers.get('Access-Control-Allow-Origin'), 'dsh-app://app');
    assert.deepEqual(await response.json(), { desktops: ['dshv-test'] });
    assert.equal((await fetch(url, { headers: { Origin: 'https://example.com' } })).status, 403);
    const exit = await fetch(url.replace('/desktops', '/wechat_exit'), {
      method: 'POST', headers: { Origin: 'dsh-app://app', 'Content-Type': 'application/json' },
      body: JSON.stringify({ desktop: 'dshv-test', pid: 123 }),
    });
    assert.deepEqual(await exit.json(), { method: 'desktop.wechat_exit', desktop: 'dshv-test', pid: 123 });
  } finally {
    FrameServer.prototype.listenOne = listen;
    await server?.close();
    await rmdir(frameDir);
  }
});

test('WeChat exit tool forwards the exact desktop and PID and preserves failure', async () => {
  const { outputFiles } = await build({
    entryPoints: ['src/tools/index.ts'], write: false, bundle: true, platform: 'node', format: 'esm',
  });
  const { registerTools } = await import('data:text/javascript;base64,' +
    Buffer.from(outputFiles[0].contents).toString('base64'));
  const tools = new Map();
  const args = { desktop: 'dshv-test', pid: 123 };
  const failure = { exited: false, stage: 'still_running' };
  registerTools({ ctx: { tools: { register(t) { tools.set(t.name, t); } } },
    supervisor: { call: async (method, params) => {
      assert.equal(method, 'desktop.wechat_exit');
      assert.deepEqual(params, args);
      return failure;
    } } });
  const tool = tools.get('vdesk_wechat_exit');
  assert.deepEqual(tool.parameters.required, ['desktop', 'pid']);
  assert.deepEqual(await tool.execute(args), failure);
});
