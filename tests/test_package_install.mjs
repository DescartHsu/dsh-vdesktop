// Set DSHV_PNPM_CLI to pnpm's JavaScript entry point to run the real installer.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { cp, mkdir, mkdtemp, readFile, realpath, rename, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const execute = promisify(execFile);
const repo = fileURLToPath(new URL('../', import.meta.url));
const pnpm = process.env.DSHV_PNPM_CLI;

for (const linker of ['hoisted', 'isolated']) {
  test(`packed plugin survives live replacement and missing-package repair (${linker})`, {
    skip: process.platform !== 'win32' || !pnpm,
    timeout: 180_000,
  }, async () => {
    // Windows runners expose TEMP as RUNNER~1; pnpm compares persisted store
    // paths with canonical paths on its next install. Use one spelling throughout.
    const temp = await realpath(tmpdir());
    const root = await mkdtemp(join(temp, 'dsh-vdesktop-package-test-'));
    const profile = join(root, 'profile');
    let supervisor;
    const run = async (args, cwd = profile) => {
      try {
        return await execute(process.execPath, [pnpm, ...args], {
          cwd, windowsHide: true, timeout: 60_000, maxBuffer: 4 * 1024 * 1024,
        });
      } catch (error) {
        throw new Error(`${error.message}\n${error.stdout ?? ''}\n${error.stderr ?? ''}`, { cause: error });
      }
    };
    const install = (archive, force = false) => run([
      'add', archive, `--node-linker=${linker}`, '--ignore-scripts',
      '--registry=https://registry.npmjs.org', ...(force ? ['--force'] : []),
    ]);
    const checkPackage = async (expectedVersion) => {
      const pkg = join(profile, 'node_modules', 'dsh-vdesktop');
      const manifest = JSON.parse(await readFile(join(pkg, 'package.json'), 'utf8'));
      assert.equal(manifest.version, expectedVersion);
      assert.equal(manifest.dsh.bundle.patch, './cordis.patch.yml');
      for (const file of ['lib/index.js', 'lib/client.js', 'cordis.patch.yml',
        'sidecar/dshv/__main__.py', 'sidecar/dshv/rpc_stdio.py', 'sidecar/dshv/win32/wechat_exit.py',
        'sidecar/dshv/win32/menu_ocr.py', 'sidecar/dshv/win32/popup_access.py',
        'sidecar/dshv/win32/instances.py', 'sidecar/dshv/win32/wechat_tray.py',
        'sidecar/dshv/win32/wechat_switch.py', 'sidecar/dshv/win32/wechat_nav.py',
        'sidecar/dshv/win32/wechat_glyphs.py']) {
        assert.ok((await stat(join(pkg, file))).isFile(), `missing published file: ${file}`);
      }
      const plugin = await import(pathToFileURL(join(pkg, 'lib/index.js')).href + `?check=${Date.now()}`);
      assert.equal(typeof plugin.apply, 'function');
      return pkg;
    };
    try {
      await mkdir(profile);
      await writeFile(join(profile, 'package.json'), JSON.stringify({
        name: 'isolated-vdesktop-regression', private: true,
        dsh: { profile: { bundles: ['dsh-vdesktop'] } },
      }));
      const archive = join(root, 'current.tgz');
      await run(['pack', '--out', archive], repo);
      await install(archive);
      const version = JSON.parse(await readFile(join(repo, 'package.json'), 'utf8')).version;
      const pkg = await checkPackage(version);

      // Build the same supervisor next to the installed entry so its default
      // source path is the package pnpm is about to replace, not the checkout.
      const helper = join(pkg, 'lib', 'supervisor-test.mjs');
      await build({ entryPoints: [join(repo, 'src/supervisor.ts')], bundle: true,
        platform: 'node', format: 'esm', outfile: helper });
      const { SidecarSupervisor } = await import(pathToFileURL(helper).href);
      supervisor = new SidecarSupervisor({});
      await supervisor.call('desktop.list', {});

      const next = join(root, 'next');
      await cp(pkg, next, { recursive: true, dereference: true });
      const manifest = JSON.parse(await readFile(join(next, 'package.json'), 'utf8'));
      manifest.version = `${version}-install-test.1`;
      await writeFile(join(next, 'package.json'), JSON.stringify(manifest));
      const replacement = join(root, 'replacement.tgz');
      await run(['pack', '--out', replacement], next);
      await install(replacement);
      await checkPackage(manifest.version);
      assert.ok(Array.isArray((await supervisor.call('desktop.list', {})).desktops));

      // Reproduce the reported state: selection/dependency still recorded but
      // the public package directory is missing after an interrupted install.
      await rename(pkg, join(root, 'missing-package-backup'));
      await assert.rejects(stat(join(pkg, 'package.json')), { code: 'ENOENT' });
      const recorded = JSON.parse(await readFile(join(profile, 'package.json'), 'utf8'));
      assert.ok(recorded.dependencies['dsh-vdesktop']);
      assert.ok(recorded.dsh.profile.bundles.includes('dsh-vdesktop'));
      await install(replacement, true);
      await checkPackage(manifest.version);
      assert.ok(Array.isArray((await supervisor.call('desktop.list', {})).desktops));
    } finally {
      if (supervisor) await supervisor.shutdown();
      assert.equal(dirname(resolve(root)), resolve(temp));
      assert.ok(basename(root).startsWith('dsh-vdesktop-package-test-'));
      await rm(root, { recursive: true, force: true, maxRetries: 3 });
    }
  });
}
