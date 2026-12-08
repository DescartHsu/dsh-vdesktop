// Run with: node --test tests/test_runtime_install.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cp, mkdir, mkdtemp, readdir, rename, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { once } from 'node:events';

const repo = fileURLToPath(new URL('../', import.meta.url));

test('running sidecar and launched apps do not lock the installed package', { skip: process.platform !== 'win32' }, async () => {
  const root = await mkdtemp(join(tmpdir(), 'dsh-vdesktop-install-test-'));
  const pkg = join(root, 'package');
  const moved = join(root, 'package-moved');
  let supervisor;
  const desktop = `dshv-test-install-${Date.now()}`;
  try {
    await mkdir(join(pkg, 'lib'), { recursive: true });
    await cp(join(repo, 'sidecar', 'dshv'), join(pkg, 'sidecar', 'dshv'), { recursive: true });
    const entry = join(pkg, 'lib', 'supervisor.mjs');
    await build({ entryPoints: [join(repo, 'src/supervisor.ts')], bundle: true, platform: 'node', format: 'esm', outfile: entry });
    const { SidecarSupervisor } = await import(pathToFileURL(entry).href);
    supervisor = new SidecarSupervisor({});
    await supervisor.call('desktop.list', {});
    const runtime = supervisor.runtimeDir;
    assert.ok(runtime && runtime !== join(pkg, 'sidecar'));
    assert.ok((await readdir(join(runtime, 'dshv'))).includes('rpc_stdio.py'));
    const resultFile = join(root, 'app-cwd.txt');
    // python inherits the sidecar's cwd; it must not hold either code directory.
    const childCode = `import os,time;open(${JSON.stringify(resultFile)},'w').write(os.getcwd());time.sleep(90)`;
    const childScript = join(root, 'child.py');
    await writeFile(childScript, childCode);
    await supervisor.call('desktop.create', { name: desktop, exe: 'python', args: `"${childScript}"`, withShell: false });
    const { readFile } = await import('node:fs/promises');
    assert.equal(resolve((await readFile(resultFile, 'utf8')).trim()), resolve(tmpdir()));
    await rename(pkg, moved);
    // Simulate package replacement with unusable new source. The running copy
    // must continue answering RPC and be able to restart without that source.
    await mkdir(join(pkg, 'sidecar', 'dshv'), { recursive: true });
    await writeFile(join(pkg, 'sidecar', 'dshv', '__init__.py'), 'raise RuntimeError("wrong version")');
    assert.ok((await supervisor.call('desktop.list', {})).desktops.includes(desktop));
    assert.equal((await supervisor.call('desktop.close', { name: desktop })).closed, true);
    const child = supervisor.rpc.proc;
    const exited = once(child, 'close');
    child.kill();
    await exited;
    assert.ok(!(await supervisor.call('desktop.list', {})).desktops.includes(desktop));
    await supervisor.shutdown();
    await assert.rejects(readdir(runtime), { code: 'ENOENT' });
    await assert.rejects(supervisor.call('desktop.list', {}), /closed/);
  } finally {
    if (supervisor) {
      await supervisor.call('desktop.close', { name: desktop }).catch(() => {});
      await supervisor.shutdown();
    }
    assert.equal(dirname(resolve(root)), resolve(tmpdir()));
    assert.ok(basename(root).startsWith('dsh-vdesktop-install-test-'));
    await rm(root, { recursive: true, force: true, maxRetries: 3 });
  }
});
