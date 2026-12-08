import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, dirname, resolve } from 'node:path';
import { once } from 'node:events';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const repo = fileURLToPath(new URL('../', import.meta.url));

async function fixture(t) {
  const root = await mkdtemp(join(tmpdir(), 'dsh-vdesktop-transport-test-'));
  const entry = join(root, 'transport.mjs');
  const supervisorEntry = join(root, 'supervisor.mjs');
  await build({ entryPoints: [join(repo, 'src/transport/stdioJsonRpc.ts')], bundle: true, platform: 'node', format: 'esm', outfile: entry });
  await build({ entryPoints: [join(repo, 'src/supervisor.ts')], bundle: true, platform: 'node', format: 'esm', outfile: supervisorEntry });
  const script = join(root, 'child.cjs');
  await writeFile(script, `
    const rl = require('node:readline').createInterface({ input: process.stdin });
    rl.on('line', line => {
      const request = JSON.parse(line);
      if (request.method === 'quit') process.exit(0);
      else console.log(JSON.stringify({ id: request.id, result: process.pid }));
    });
  `);
  const { StdioJsonRpc } = await import(pathToFileURL(entry).href);
  const { SidecarSupervisor } = await import(pathToFileURL(supervisorEntry).href);
  const rpc = new StdioJsonRpc({ command: process.execPath, args: [script], defaultTimeoutMs: 2000 });
  t.after(async () => {
    await rpc.stop();
    assert.equal(dirname(resolve(root)), resolve(tmpdir()));
    await rm(root, { recursive: true, force: true, maxRetries: 3 });
  });
  return { rpc, SidecarSupervisor, script };
}

test('shutdown waits for stdio close even when called from the child exit event', async (t) => {
  const { rpc } = await fixture(t);
  await rpc.call('ping');
  const child = rpc.proc;
  let closed = false;
  child.once('close', () => { closed = true; });
  const exited = once(rpc, 'exit');
  const request = assert.rejects(rpc.call('quit'), /exited/);
  await exited;
  await rpc.stop();
  assert.equal(closed, true, 'shutdown returned before the child released its stdio handles');
  await request;
});

test('a disconnect does not replay a possibly completed desktop mutation', async (t) => {
  const { SidecarSupervisor, script } = await fixture(t);
  const supervisor = new SidecarSupervisor({ sidecarPath: process.execPath, sidecarArgs: [script], sidecarCwd: tmpdir() });
  let calls = 0;
  let starts = 0;
  supervisor.rpc = {
    alive: true,
    async start() { starts++; this.alive = true; },
    async call() { calls++; this.alive = false; throw new Error('sidecar exited after launching the application'); },
  };
  await assert.rejects(supervisor.call('desktop.create', { name: 'test' }), /exited/);
  assert.equal(calls, 1, 'the same create request must not be submitted twice');
  assert.equal(starts, 0);
});

test('stop racing startup rejects the pending call and all later calls', async (t) => {
  const { rpc } = await fixture(t);
  const pending = assert.rejects(rpc.call('ping'), /closed|exited|write after end/);
  await Promise.all([rpc.stop(), rpc.stop(), pending]);
  assert.equal(rpc.alive, false);
  await assert.rejects(rpc.call('ping'), /closed/);
});

test('concurrent calls share a child and the next call reconnects after an exit', async (t) => {
  const { rpc } = await fixture(t);
  const pids = await Promise.all(Array.from({ length: 8 }, () => rpc.call('ping')));
  assert.equal(new Set(pids).size, 1);
  await assert.rejects(rpc.call('quit'), /exited/);
  const restarted = await rpc.call('ping');
  assert.notEqual(restarted, pids[0]);
  assert.equal(await rpc.call('ping'), restarted);
});
