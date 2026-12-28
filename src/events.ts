import type { Context } from '@deepseek-ai/cordis';
import type { SidecarSupervisor } from './supervisor.js';
import type { WechatSwitch } from './wechatSwitch.js';
import { win32 } from 'node:path';

type Turn = {
  number: number;
  scheduled: boolean;
  mixed: boolean;
  desktops: Map<string, string>;
  lease?: Parameters<WechatSwitch['finish']>[0];
  pending?: Promise<any>;
};

// Associate creation with the session object and exact turn. A name alone
// cannot distinguish a recycled desktop, a different job or an older run.
export function attachEvents(ctx: Context, supervisor: SidecarSupervisor, switching?: WechatSwitch) {
  const turns = new WeakMap<object, Turn>();
  const checks = new Map<string, unknown>();
  const record = (name: string, value: unknown) => {
    checks.delete(name);
    checks.set(name, value);
    if (checks.size > 32) checks.delete(checks.keys().next().value!);
  };
  async function finish(turn: Turn) {
    if (turn.pending) await turn.pending.catch(() => {});
    const wechatSwitch = turn.lease && await switching?.finish(turn.lease);
    if (wechatSwitch) record(turn.lease!.name, { name: turn.lease!.name, wechatSwitch });
    if (turn.mixed) return;
    for (const [name, token] of turn.desktops) {
      try {
        const result = await supervisor.call<{ closed: boolean; stage: string }>(
          'desktop.task_finish', { name, token }, 30000);
        record(name, name === turn.lease?.name ? { ...result, wechatSwitch } : result);
        if (!result.closed) ctx.logger?.warn?.('[dsh-vdesktop] ' + name + ' retained: ' + result.stage);
      } catch (e) {
        record(name, { name, stage: 'check_failed', closed: false });
        ctx.logger?.warn?.('[dsh-vdesktop] task cleanup check failed: ' + String(e));
      }
    }
  }
  ctx.on?.('session/event', (session: object, event: any) => {
    if (!session || typeof session !== 'object') return;
    const { type, data } = event;
    if (type === 'turn/start') {
      const previous = turns.get(session);
      if (previous?.lease) void finish(previous);
      turns.set(session, { number: data.turn, scheduled: false, mixed: false, desktops: new Map() });
      return;
    }
    const turn = turns.get(session);
    if (!turn) return;
    if (type === 'user/message') {
      const kind = data.source?.kind;
      if (kind === 'schedule') turn.scheduled = true;
      else if (!['memory', 'context', 'harness-context', 'working-directory', 'runtime-context',
        'time-context', 'skill-catalog', 'agent-instructions', 'skill-invocation', 'todo-reminder',
        'ptc-mode', 'tmux-context', 'model-selection', 'plan-mode'].includes(kind)) turn.mixed = true;
    }
    if (type === 'subagent/catalog') turn.mixed = true;
    if (type === 'turn/end' && data.turn === turn.number) {
      turns.delete(session);
      if (turn.lease || (turn.scheduled && !turn.mixed)) return finish(turn);
    }
  });
  return {
    async create(p: any, exec: any) {
      const turn = turns.get(exec?.agent?.session);
      const scheduled = !!turn?.scheduled && !turn.mixed && p.keepDesktop !== true;
      const client = typeof p.exe === 'string' && /^(weixin|wechat)\.exe$/i.test(win32.basename(p.exe));
      if (client && switching?.status().active) {
        return { stage: 'wechat_switch_busy', created: false, launched: false, windowReady: false };
      }
      const eligible = scheduled && client && !p.reuseOnly && switching?.status().enabled;
      if (eligible && (p.args || !/^dshv-[^\\/\0]+$/i.test(p.name) || !win32.isAbsolute(p.exe))) {
        return { stage: 'wechat_switch_invalid_request', created: false, launched: false, windowReady: false };
      }
      const response = eligible
        ? await (turn!.pending = switching!.create(p, lease => { turn!.lease = lease; }))
        : await supervisor.call<any>('desktop.create', { ...p, _scheduled: scheduled });
      const { cleanupToken, ...result } = response;
      if (scheduled && cleanupToken && result.created) turn!.desktops.set(result.name, cleanupToken);
      return result;
    },
    async list() {
      const result = await supervisor.call<object>('desktop.list', {});
      return { ...result, wechatSwitch: switching?.status(), recentTaskChecks: Array.from(checks.values()) };
    },
  };
}
