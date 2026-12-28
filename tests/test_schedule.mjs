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

function fixture(call, switching) {
  const tools = new Map();
  let observe;
  const ctx = {
    tools: { register(t) { tools.set(t.name, t); } },
    on(event, cb) { assert.equal(event, 'session/event'); observe = cb; },
  };
  registerTools({ ctx, supervisor: { call }, switching });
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

test('owner setting is off by default, persists, and only applies to an isolated scheduled turn', async () => {
  const { mkdtemp, unlink, rmdir } = await import('node:fs/promises');
  const { tmpdir } = await import('node:os');
  const { outputFiles } = await build({ entryPoints: ['src/wechatSwitch.ts'], write: false, bundle: true,
    platform: 'node', format: 'esm' });
  const { WechatSwitch, registerWechatSettings } = await import('data:text/javascript;base64,' +
    Buffer.from(outputFiles[0].contents).toString('base64'));
  const dir = await mkdtemp(join(tmpdir(), 'dshv-settings-'));
  const calls = [];
  let route;
  const call = async (method, args) => {
    calls.push([method, args]);
    if (method === 'wechat.exit_primary') return { stage: 'primary_exited' };
    if (method === 'wechat.switch_start') return { name: args.name, created: true, cleanupToken: 'cleanup',
      wechatSwitch: { active: true, stage: 'virtual_started' } };
    if (method === 'wechat.switch_finish') return { stage: 'finished', virtualExited: true };
    if (method === 'desktop.task_finish') return { closed: true };
    if (method === 'desktop.create') return { name: args.name, created: false };
    if (method === 'desktop.list') return {};
    throw new Error(method);
  };
  const settings = new WechatSwitch({ call }, dir);
  let release;
  const pending = new WechatSwitch({ call: () => new Promise(resolve => { release = resolve; }) }, dir);
  const first = pending.exitPrimary();
  assert.equal(pending.status().active, true);
  assert.equal((await pending.exitPrimary()).stage, 'wechat_switch_busy');
  const stopping = pending.stop();
  release({ stage: 'primary_not_running' });
  assert.equal((await first).stage, 'primary_not_running');
  await stopping;
  assert.equal(pending.status().active, false);
  assert.equal((await pending.exitPrimary()).stage, 'wechat_switch_busy');
  const { invoke, emit } = fixture(call, settings);
  const args = { exe: 'C:\\Weixin\\Weixin.exe', name: 'dshv-auto', _scheduled: true };
  const session = {};
  const start = (kind = 'schedule') => {
    emit(session, 'turn/start', 1);
    emit(session, 'user/message', 1, kind);
  };
  registerWechatSettings({ inject: (_, cb) => cb({ connection: { fetch: { register(r) { route = r; } } } }) }, settings);
  const request = enabled => route.fetch(new Request('https://local' + route.path,
    enabled === undefined ? {} : { method: 'POST', body: JSON.stringify({ enabled }), headers: { 'Content-Type': 'application/json' } }));
  try {
    assert.equal((await (await request()).json()).enabled, false);
    assert.equal((await request('true')).status, 400);
    const direct = (extra = {}) => route.fetch(new Request('https://local' + route.path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'exitPrimary', ...extra }),
    }));
    for (const extra of [{ pid: 22 }, { enabled: true }, { action: 'bad' }, { desktop: 'Default' }]) {
      assert.equal((await direct(extra)).status, 400);
    }
    assert.deepEqual(await (await direct()).json(), { enabled: false, active: false, stage: 'primary_exited' });
    assert.deepEqual(calls.splice(0), [['wechat.exit_primary', {}]]);
    start();
    await invoke(session, 'create', args);
    assert.equal(calls.pop()[0], 'desktop.create');
    assert.equal((await request(true)).status, 200);
    assert.equal(new WechatSwitch({ call }, dir).status().enabled, true);
    start('user');
    await invoke(session, 'create', args);
    assert.equal(calls.pop()[1]._scheduled, false);
    start();
    emit(session, 'subagent/catalog', 1);
    await invoke(session, 'create', args);
    assert.equal(calls.pop()[0], 'desktop.create');
    start();
    await invoke(session, 'create', { ...args, keepDesktop: true });
    await invoke(session, 'create', { ...args, reuseOnly: true });
    assert.deepEqual(calls.splice(0).map(([m]) => m), ['desktop.create','desktop.create']);
    assert.equal((await invoke(session, 'create', { ...args, args: 'bad' })).launched, false);
    const result = await invoke(session, 'create', args);
    assert.equal(result.cleanupToken, undefined);
    assert.equal(result.wechatSwitch.active, true);
    assert.equal((await invoke(session, 'create', args)).stage, 'wechat_switch_busy');
    assert.equal((await (await direct()).json()).stage, 'wechat_switch_busy');
    await request(false);
    await emit({}, 'turn/end', 1);
    await emit(session, 'turn/end', 2);
    assert.equal(calls.length, 1);
    await emit(session, 'turn/end', 1);
    await emit(session, 'turn/end', 1);
    assert.deepEqual(calls.map(([m]) => m), ['wechat.switch_start', 'wechat.switch_finish', 'desktop.task_finish']);
    assert.ok(calls[0][1].token && calls[0][1].token === calls[1][1].token);
    const status = await invoke(session, 'list');
    assert.equal(status.wechatSwitch.enabled, false);
    assert.equal(status.recentTaskChecks[0].wechatSwitch.virtualExited, true);
  } finally {
    await unlink(join(dir, 'wechat-switch.json')).catch(() => {});
    await rmdir(dir);
  }
});
