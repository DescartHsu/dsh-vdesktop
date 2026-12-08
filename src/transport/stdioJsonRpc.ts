import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { createInterface } from 'node:readline';
import { EventEmitter } from 'node:events';

export interface StdioJsonRpcOptions {
  command: string;
  args: string[];
  cwd?: string;
  env?: NodeJS.ProcessEnv;
  defaultTimeoutMs?: number;
}

interface Pending {
  resolve: (v: unknown) => void;
  reject: (e: Error) => void;
  timer: NodeJS.Timeout;
}

let seq = 0;

export class StdioJsonRpc extends EventEmitter {
  private proc: ChildProcessWithoutNullStreams | null = null;
  private pending = new Map<number, Pending>();
  private opts: StdioJsonRpcOptions;
  private starting: Promise<void> | null = null;
  private closing: Promise<void> | null = null;
  private stopping: Promise<void> | null = null;
  private stopped = false;

  constructor(opts: StdioJsonRpcOptions) {
    super();
    this.opts = opts;
  }

  get alive(): boolean {
    return !!this.proc && !this.proc.killed && this.proc.exitCode === null && this.proc.signalCode === null;
  }

  async start(): Promise<void> {
    if (this.stopped) throw new Error('sidecar transport is closed');
    if (this.starting) return this.starting;
    if (this.alive) return;
    const starting = this.launch();
    this.starting = starting;
    try {
      await starting;
    } finally {
      if (this.starting === starting) this.starting = null;
    }
  }

  private async launch(): Promise<void> {
    // A previous process's exit does not imply its pipe handles have closed.
    if (this.closing) await this.closing;
    if (this.stopped) throw new Error('sidecar transport is closed');
    await new Promise<void>((resolve, reject) => {
      const proc = spawn(this.opts.command, this.opts.args, {
        cwd: this.opts.cwd,
        env: { ...process.env, ...(this.opts.env ?? {}) },
        windowsHide: true,
        stdio: ['pipe', 'pipe', 'pipe'],
      });
      this.proc = proc;
      const rl = createInterface({ input: proc.stdout });
      this.closing = new Promise<void>((closed) => {
        proc.once('close', () => {
          rl.close();
          if (this.proc === proc) this.proc = null;
          closed();
        });
      });
      proc.once('error', (e) => {
        this.rejectPending(e);
        reject(e);
      });
      proc.once('spawn', () => { resolve(); });
      proc.once('exit', (code, signal) => {
        this.rejectPending(new Error(`sidecar exited code=${code} signal=${signal}`));
        this.emit('exit', { code, signal });
      });
      proc.stdin.on('error', (error) => this.rejectPending(error));
      rl.on('line', (line) => {
        const trimmed = line.trim();
        if (!trimmed) return;
        let msg: any;
        try { msg = JSON.parse(trimmed); } catch { this.emit('stderr', `bad json: ${trimmed}`); return; }
        if (typeof msg.id === 'number') {
          const p = this.pending.get(msg.id);
          if (!p) return;
          this.pending.delete(msg.id);
          clearTimeout(p.timer);
          if (msg.error) p.reject(new Error(`${msg.error.code ?? ''} ${msg.error.message ?? 'rpc error'}`));
          else p.resolve(msg.result);
        } else {
          this.emit('notify', msg);
        }
      });
      proc.stderr.on('data', (b) => this.emit('stderr', String(b)));
    });
  }

  private rejectPending(error: Error): void {
    for (const pending of this.pending.values()) {
      clearTimeout(pending.timer);
      pending.reject(error);
    }
    this.pending.clear();
  }

  async call<T = unknown>(method: string, params?: unknown, timeoutMs?: number): Promise<T> {
    if (this.stopped) throw new Error('sidecar transport is closed');
    await this.start();
    // Disposal may have started while the spawn event was pending.
    if (this.stopped) throw new Error('sidecar transport is closed');
    const proc = this.proc;
    if (!proc) throw new Error('sidecar not started');
    const id = ++seq;
    const payload = JSON.stringify({ jsonrpc: '2.0', id, method, params: params ?? {} }) + '\n';
    const wait = timeoutMs ?? this.opts.defaultTimeoutMs ?? 60000;
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`rpc timeout: ${method} after ${wait}ms`));
      }, wait);
      this.pending.set(id, { resolve: resolve as (v: unknown) => void, reject, timer });
      proc.stdin.write(payload, (err) => {
        if (err) {
          this.pending.delete(id);
          clearTimeout(timer);
          reject(err);
        }
      });
    });
  }

  stop(): Promise<void> {
    this.stopped = true;
    return this.stopping ??= this.finishStop();
  }

  private async finishStop(): Promise<void> {
    this.rejectPending(new Error('sidecar transport is closed'));
    const proc = this.proc;
    if (proc) {
      const killTimer = setTimeout(() => proc.kill('SIGKILL'), 2000);
      try {
        if (!proc.stdin.destroyed && !proc.stdin.writableEnded) proc.stdin.end();
        await this.closing;
      } finally {
        clearTimeout(killTimer);
      }
    }
    if (this.starting) await Promise.allSettled([this.starting]);
  }
}
