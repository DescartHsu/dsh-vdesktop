import { test } from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { randomUUID } from 'node:crypto';

const { outputFiles } = await build({
  entryPoints: ['src/tools/index.ts'], write: false, bundle: true, platform: 'node', format: 'esm',
});
const { registerTools } = await import('data:text/javascript;base64,' +
  Buffer.from(outputFiles[0].contents).toString('base64'));

function fixture(call) {
  const tools = new Map();
  let observe;
  const ctx = {
    tools: { register(t) { tools.set(t.name, t); } },
    on(event, cb) { assert.equal(event, 'session/event'); observe = cb; },
  };
  registerTools({ ctx, supervisor: { call } });
  return {
    invoke: (session, name, args = {}) => tools.get('vdesk_desktop_' + name).execute(args, { agent: { session } }),
    emit: (session, type, turn, kind) => observe(session, { type, data: { turn, source: { kind } } }),
  };
}

test('checks follow their own session and turn, never a mixed, delegated or retained desktop', async () => {
  const checks = [];
  const { invoke, emit } = fixture(async (method, p) => {
    if (method === 'desktop.create') return {
      created: !p.reuseOnly, name: p.name, cleanupToken: p._scheduled ? 'secret' : undefined,
    };
    if (method === 'desktop.task_finish') {
      checks.push(p);
      return { name: p.name, closed: false, stage: 'in_use' };
    }
    if (method === 'desktop.list') return { desktops: [] };
    throw Error(method);
  });
  for (const kind of ['schedule', 'user', 'mixed', 'delegated', 'keep', 'reuse']) {
    const session = {};
    emit(session, 'turn/start', 3);
    emit(session, 'user/message', 3, 'runtime-context');
    emit(session, 'user/message', 3, kind === 'user' ? 'user' : 'schedule');
    const args = { name: 'dshv-' + kind, keepDesktop: kind === 'keep', reuseOnly: kind === 'reuse' };
    const result = await invoke(session, 'create', args);
    assert.equal('cleanupToken' in result, false);
    if (kind === 'mixed') emit(session, 'user/message', 3, 'user');
    if (kind === 'delegated') emit(session, 'subagent/catalog', 3);
    await emit({}, 'turn/end', 3);
    await emit(session, 'turn/end', 2);
    await emit(session, 'turn/end', 3);
    await emit(session, 'turn/end', 3);
  }
  assert.deepEqual(checks, [{ name: 'dshv-schedule', token: 'secret' }]);
  assert.equal((await invoke({}, 'list')).recentTaskChecks[0].stage, 'in_use');
});

test('scheduled tool call through bundled sidecar releases a finished job', { skip: process.platform !== 'win32' }, async () => {
  const path = join(process.cwd(), 'tests', 'schedule-test-' + randomUUID() + '.mjs');
  const { unlink } = await import('node:fs/promises');
  await build({ entryPoints: ['src/supervisor.ts'], bundle: true, platform: 'node', format: 'esm', outfile: path });
  const { SidecarSupervisor } = await import(pathToFileURL(path).href);
  const supervisor = new SidecarSupervisor({});
  const name = 'dshv-test-窗口-' + randomUUID();
  const session = {};
  try {
    const { invoke, emit } = fixture(supervisor.call.bind(supervisor));
    emit(session, 'turn/start', 1);
    emit(session, 'user/message', 1, 'schedule');
    const result = await invoke(session, 'create', { name, exe: 'pythonw.exe',
      args: '-c "pass"', waitWindowMs: 1200 });
    assert.equal(result.created, true);
    assert.equal(result.withShell, false);
    assert.equal(result.name, name);
    assert.ok((await invoke(session, 'inspect', { desktop: name })).desktops.includes(name));
    await emit(session, 'turn/end', 1);
    const list = await invoke(session, 'list');
    assert.ok(!list.desktops.includes(name));
    assert.equal(list.recentTaskChecks[0].closed, true);
  } finally {
    await supervisor.call('desktop.close', { name }).catch(() => {});
    await supervisor.shutdown();
    await unlink(path);
  }
});
