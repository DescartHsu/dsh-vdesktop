import { StdioJsonRpc } from './transport/stdioJsonRpc.js';
import { defaultConfig, type VDesktopConfig } from './config.js';
import { cpSync, lstatSync, mkdtempSync, rmSync } from 'node:fs';
import { rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';

const RUNTIME_PREFIX = 'dsh-vdesktop-runtime-';
const PYTHON_BOOTSTRAP = 'import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module("dshv",run_name="__main__",alter_sys=True)';

function checkRuntimePath(directory: string): void {
  if (dirname(resolve(directory)) !== resolve(tmpdir()) || !basename(directory).startsWith(RUNTIME_PREFIX)) {
    throw new Error('Refusing to remove an unexpected sidecar runtime directory');
  }
}

export class SidecarSupervisor {
  private rpc: StdioJsonRpc;
  private runtimeDir?: string;

  constructor(cfg: VDesktopConfig) {
    const c = { ...defaultConfig, ...cfg };
    let cwd = c.sidecarCwd;
    let args = c.sidecarArgs;
    // Windows locks a process's working directory, including when an application
    // inherits it. Keep both Python and its applications out of node_modules.
    // A private code copy also lets the old sidecar finish calls while pnpm
    // replaces the installed package. Explicit custom commands/cwds are preserved.
    if (resolve(cwd) === resolve(defaultConfig.sidecarCwd) && args[0] === '-m' && args[1] === 'dshv') {
      const directory = mkdtempSync(join(tmpdir(), RUNTIME_PREFIX));
      this.runtimeDir = directory;
      try {
        cpSync(join(cwd, 'dshv'), join(directory, 'dshv'), {
          recursive: true,
          filter: (source) => {
            const stat = lstatSync(source);
            return stat.isDirectory() ? basename(source) !== '__pycache__' : stat.isFile() && source.endsWith('.py');
          },
        });
      } catch (error) {
        checkRuntimePath(directory);
        rmSync(directory, { recursive: true, force: true });
        throw error;
      }
      cwd = tmpdir();
      args = ['-c', PYTHON_BOOTSTRAP, directory, ...args.slice(2)];
    }
    this.rpc = new StdioJsonRpc({
      command: c.sidecarPath,
      args,
      cwd,
      defaultTimeoutMs: c.callTimeoutMs,
    });
  }

  async call<T = unknown>(method: string, params?: unknown, timeoutMs?: number): Promise<T> {
    if (!this.rpc.alive) await this.rpc.start();
    try {
      return await this.rpc.call<T>(method, params, timeoutMs);
    } catch (e) {
      if (!this.rpc.alive) {
        await this.rpc.start();
        return this.rpc.call<T>(method, params, timeoutMs);
      }
      throw e;
    }
  }

  async shutdown(): Promise<void> {
    await this.rpc.stop();
    if (this.runtimeDir) {
      const directory = this.runtimeDir;
      checkRuntimePath(directory);
      // Temporary cache cleanup must not prevent installing a plugin update.
      await rm(directory, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 })
        .catch((error) => this.rpc.emit('stderr', `temporary sidecar cleanup failed: ${String(error)}`));
      this.runtimeDir = undefined;
    }
  }
}
