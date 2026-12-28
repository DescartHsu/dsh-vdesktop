import { randomUUID } from 'node:crypto';
import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import type { SidecarSupervisor } from './supervisor.js';

type Lease = { token: string; name: string; ending?: Promise<any> };

// The setting is local to this Windows user, never supplied by tool arguments.
export class WechatSwitch {
  private active?: Lease;
  private exiting?: Promise<void>;
  private stage = 'idle';
  private stopping = false;
  private readonly file: string;
  constructor(private readonly supervisor: SidecarSupervisor,
              dir = join(homedir(), '.dsh', 'dsh-vdesktop')) {
    this.file = join(dir, 'wechat-switch.json');
  }

  status() {
    let enabled = false;
    try { enabled = JSON.parse(readFileSync(this.file, 'utf8')).enabled === true; }
    catch { /* Missing or unreadable settings never opt in. */ }
    return { enabled, active: !!this.active || !!this.exiting, stage: this.stage };
  }

  set(enabled: boolean) {
    if (typeof enabled !== 'boolean') throw new Error('expected boolean');
    mkdirSync(dirname(this.file), { recursive: true, mode: 0o700 });
    const temp = this.file + '.' + randomUUID();
    writeFileSync(temp, JSON.stringify({ enabled }) + '\n', { mode: 0o600, flag: 'wx' });
    renameSync(temp, this.file);
    return this.status();
  }

  async exitPrimary() {
    if (this.status().active || this.stopping) return { ...this.status(), stage: 'wechat_switch_busy' };
    this.stage = 'exiting_primary';
    this.exiting = this.supervisor.call<{stage: string}>('wechat.exit_primary', {}, 25000)
      .then(result => { this.stage = result.stage; })
      .catch(() => { this.stage = 'primary_exit_failed'; })
      .finally(() => { this.exiting = undefined; });
    await this.exiting;
    return this.status();
  }

  async create(p: any, onStart: (lease: Lease) => void) {
    if (!this.status().enabled || this.active || this.exiting || this.stopping) {
      return { name: p.name, stage: 'wechat_switch_busy', created: false, launched: false, windowReady: false };
    }
    const lease = this.active = { token: randomUUID(), name: p.name };
    onStart(lease);
    this.stage = 'switching';
    try {
      const result = await this.supervisor.call<any>('wechat.switch_start',
        { name: p.name, exe: p.exe, token: lease.token, withShell: p.withShell, waitWindowMs: p.waitWindowMs }, 85000);
      if (this.active === lease) {
        this.stage = result.wechatSwitch?.stage ?? result.stage;
        if (!result.wechatSwitch?.active) this.active = undefined;
      }
      return result;
    } catch (error) {
      await this.finish(lease);
      throw error;
    }
  }

  async finish(lease: Lease) {
    if (lease !== this.active) return;
    return lease.ending ??= (async () => {
      this.stage = 'finishing';
      try {
        const result = await this.supervisor.call<any>('wechat.switch_finish',
          { name: lease.name, token: lease.token }, 60000);
        this.stage = result.stage;
        return result;
      } catch {
        this.stage = 'virtual_exit_unconfirmed';
        return { stage: this.stage, virtualExited: false };
      } finally {
        if (this.active === lease) this.active = undefined;
      }
    })();
  }

  async stop() {
    this.stopping = true;
    await this.exiting;
    if (this.active) await this.finish(this.active);
  }
}

// This is deliberately not an endpoint on the unauthenticated frame port.
// Only the DSH owner's settings UI can opt in. Tool callers can read status.
export function registerWechatSettings(ctx: any, switching: WechatSwitch) {
  ctx.inject?.(['connection'], (child: any) => {
    const service = child.connection;
    const path = '/api/dsh-vdesktop/wechat-switch';
    const respond = async (method: string, type: string, body: any) => {
      if (method === 'GET') return { code: 200, value: switching.status() };
      if (method !== 'POST' || !/^application\/json(?:;|$)/i.test(type)) return { code: 415 };
      try {
        let raw = '';
        for await (const chunk of body) {
          raw += Buffer.from(chunk).toString();
          if (raw.length > 256) return { code: 413 };
        }
        const input = JSON.parse(raw);
        if (!input || Object.keys(input).length !== 1) return { code: 400 };
        if (input.action === 'exitPrimary') return { code: 200, value: await switching.exitPrimary() };
        if (typeof input?.enabled !== 'boolean') return { code: 400 };
        return { code: 200, value: switching.set(input.enabled) };
      } catch { return { code: 400 }; }
    };
    const headers = { 'content-type': 'application/json', 'cache-control': 'no-store' };
    if (!service.requestRejection && service.fetch?.register) {
      service.fetch.register({
        path, methods: ['GET', 'POST'], requestBody: 'streaming',
        async fetch(request: Request) {
          const result = await respond(request.method, request.headers.get('content-type') ?? '', request.body);
          return new Response(JSON.stringify(result.value ?? {}), { status: result.code, headers });
        },
      });
    } else {
      child.inject(['webServer'], (web: any) => {
        web.effect(() => web.webServer.register({
          kind: 'exact', path, auth: 'required',
          async handler(req: any, res: any, peer: any) {
            const legacy = typeof service.requestRejection === 'function';
            if (legacy && service.requestRejection(req) !== undefined) { res.writeHead(403).end(); return; }
            const principal = legacy ? service.admit?.(req)?.peer?.principal : peer?.principal;
            if (principal?.kind !== 'owner') { res.writeHead(403).end(); return; }
            const result = await respond(req.method, req.headers?.['content-type'] ?? '', req);
            res.writeHead(result.code, headers);
            res.end(JSON.stringify(result.value ?? {}));
          },
        }), 'dsh-vdesktop: wechat switch');
      });
    }
  });
}
