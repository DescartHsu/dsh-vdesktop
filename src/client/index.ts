import { VDesktopPanel } from './VDesktopPanel.js';
import { attachLauncher } from './launcher.js';

import { FRAME_PORTS } from '../framePorts.js';

interface FrameInfo {
  port: number;
  desktops: string[];
}

async function probeFrameServer(preferred?: number): Promise<FrameInfo | null> {
  const controllers = FRAME_PORTS.map(() => new AbortController());
  const probe = async (port: number, index: number): Promise<FrameInfo> => {
    const ctrl = controllers[index];
    const timer = setTimeout(() => ctrl.abort(), 1500);
    try {
      const r = await fetch(`http://127.0.0.1:${port}/vdesk/desktops`, {
        cache: 'no-store',
        signal: ctrl.signal,
      });
      if (!r.ok) throw new Error('Unavailable');
      const j = (await r.json()) as { desktops?: string[] };
      if (!Array.isArray(j.desktops) || !j.desktops.every(d => typeof d === 'string')) {
        throw new Error('Invalid desktop list');
      }
      return { port, desktops: j.desktops };
    } finally {
      clearTimeout(timer);
    }
  };
  try {
    if (preferred !== undefined) {
      try { return await probe(preferred, FRAME_PORTS.indexOf(preferred)); }
      catch { /* The plugin may have restarted on a different port. */ }
    }
    return await Promise.any(FRAME_PORTS.map(probe));
  } catch {
    return null;
  } finally {
    controllers.forEach(ctrl => ctrl.abort());
  }
}

interface PluginCtx {
  slots: {
    inject: (name: string, fn: () => unknown) => void;
    register: (
      meta: { name: string; id: string; locale?: string },
      render: (props: { t: (k: string) => string; useDocumentPortal?: () => unknown }) => unknown,
    ) => void;
  };
  locale: { register: (ns: string, entries: Record<string, Record<string, string>>) => void };
  effect: (fn: () => void | Promise<void>) => void;
}

export function install(loader: {
  load: (spec: { id: string; factory: (require: (m: string) => unknown) => { inject: string[]; apply: (ctx: PluginCtx) => void } }) => void;
}): void {
  loader.load({
    id: 'dsh-vdesktop',
    factory: (require: (m: string) => unknown) => {
      const React = require('react') as {
        Fragment: unknown;
        createElement: (type: unknown, props: Record<string, unknown> | null, ...children: unknown[]) => unknown;
        useState: <T>(init: T) => [T, (v: T | ((prev: T) => T)) => void];
        useEffect: (fn: () => void | (() => void), deps?: unknown[]) => void;
        useRef: <T>(init: T) => { current: T };
      };
      const h = React.createElement;

      function SwitchControl() {
        const [state, setState] = React.useState<{enabled:boolean; active:boolean; stage:string} | null>(null);
        const [confirming, setConfirming] = React.useState<'enable' | 'exit' | null>(null);
        const [busy, setBusy] = React.useState(false);
        const [error, setError] = React.useState('');
        const version = React.useRef(0);
        const update = async (enabled?: boolean | 'exit') => {
          const id = ++version.current;
          const save = enabled !== undefined;
          if (save) setBusy(true);
          try {
            const response = await fetch('/api/dsh-vdesktop/wechat-switch', {
              cache: 'no-store', signal: AbortSignal.timeout(enabled === 'exit' ? 30000 : 5000),
              ...(save ? { method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(enabled === 'exit' ? { action: 'exitPrimary' } : { enabled }) } : {}),
            });
            if (!response.ok) throw Error();
            const data = await response.json();
            if (typeof data.enabled !== 'boolean') throw Error();
            if (version.current === id) {
              setState(data); setError('');
              if (save) setConfirming(null);
            }
          } catch {
            if (version.current === id) setError(enabled === 'exit' ? '退出结果未知，请核对主桌面微信' : save ? '保存失败，请重试' : '无法读取微信设置');
          } finally { if (save) setBusy(false); }
        };
        React.useEffect(() => {
          if (busy) return;
          void update();
          const timer = setInterval(() => void update(), 6000);
          return () => clearInterval(timer);
        }, [busy]);
        const style = { color: '#eef2f7', padding: '4px 9px', border: '1px solid #555',
          borderRadius: 5, cursor: busy ? 'wait' : 'pointer', background: '#30343a', font: 'inherit' };
        const warning = '仅独立定时任务新建桌面启动微信前，正常退出主桌面微信。不会退出账号或重开主桌面微信。可能中断通话或传输，仍可能需要扫码。';
        const exitWarning = '现在退出主桌面微信？可能中断通话或传输。只退出程序，不退出账号，不重开。虚拟桌面的微信将保持原状。';
        const labels: Record<string, string> = { switching: '正在切换', virtual_started: '任务使用中',
          exiting_primary: '正在退出主桌面微信', primary_exited: '主桌面微信已退出，可刷新虚拟桌面登录页',
          primary_not_running: '未检测到主桌面微信', primary_changed: '主桌面微信实例已变化，请核对',
          primary_unavailable: '无法检查主桌面', wechat_switch_busy: '正在处理微信，请稍后再试',
          finishing: '正在退出虚拟微信', finished: '任务已结束',
          primary_busy: '请切离微信并关闭额外窗口后重试', primary_ambiguous: '无法核实唯一的微信进程或托盘，请核对主桌面',
          primary_login_unverified: '无法识别微信登录页，请核对主桌面窗口',
          primary_notice_unverified: '未识别为已退出登录提示，请手动核对弹窗',
          primary_notice_pending: '微信弹窗未关闭，请手动核对',
          primary_login_still_running: '登录窗口已请求关闭，微信进程仍未确认退出',
          virtual_exit_unconfirmed: '请核对虚拟微信是否已退出', virtual_still_running: '虚拟微信未退出，请核对',
          primary_exit_failed: '未确认退出，请在主桌面托盘手动退出微信', conflict: '已有其他微信实例', invalid_client: '请核对微信安装路径' };
        return h(React.Fragment, null,
          h('button', { type: 'button', style, disabled: busy || !state || state.active || !!confirming,
            title: exitWarning, onClick: () => setConfirming('exit') }, '退出主桌面微信'),
          h('button', { type: 'button', role: 'switch', 'aria-label': '微信自动切换',
            'aria-checked': !!state?.enabled, disabled: busy || !state || !!confirming, title: warning,
            style: { ...style, background: state?.enabled ? '#13533e' : '#30343a' },
            onClick: () => state?.enabled ? void update(false) : setConfirming('enable') },
            '微信自动切换 · ' + (state ? (state.enabled ? '开' : '关') : '…')),
          error && h('span', { role: 'alert', style: { color: '#ffc68b' } }, error),
          !error && state && state.stage !== 'idle' && h('span', { role: 'status', style: { color: '#bed6f7' } },
            labels[state.stage] ?? '请检查微信 · ' + state.stage),
          confirming && h('div', { style: { order: 1, flexBasis: '100%', display: 'flex',
            gap: 8, alignItems: 'center', flexWrap: 'wrap', background: '#212832', padding: 10, borderRadius: 6 } },
            h('span', { style: { flex: '1 1 240px', lineHeight: 1.6 } }, confirming === 'exit' ? exitWarning : warning),
            h('button', { type: 'button', style, disabled: busy, onClick: () => setConfirming(null) }, '取消'),
            h('button', { type: 'button', style: { ...style, background: '#16533e' },
              disabled: busy || (confirming === 'exit' && state?.active),
              onClick: () => void update(confirming === 'exit' ? 'exit' : true) },
              busy ? '处理中…' : confirming === 'exit' ? '确认退出' : '确认开启')));
      }

      return {
        inject: ['slots', 'locale'],
        apply(ctx: PluginCtx) {
          ctx.effect(() =>
            ctx.locale.register('vdesktop', {
              zh: {
                toggle: '虚拟桌面',
                open: '单击开关虚拟桌面，拖动可移动按钮',
                close: '收起', expand: '最大化', restore: '还原', connecting: '正在连接…', offline: '桌面服务未连接',
                refresh: '刷新桌面列表',
                noDesktop: '（无虚拟桌面，可先用 vdesk_desktop_create 创建）',
              },
              en: {
                toggle: 'Virtual Desktop',
                open: 'Click to toggle Virtual Desktop, or drag to move the button',
                close: 'Hide', expand: 'Maximize', restore: 'Restore', connecting: 'Connecting…', offline: 'Desktop service offline',
                refresh: 'Refresh desktop list',
                noDesktop: '(no virtual desktop; create one via vdesk_desktop_create)',
              },
            }),
          );

          ctx.slots.inject('shell.overlay', () =>
            ctx.slots.register(
              { name: 'shell.overlay', id: 'dsh-vdesktop', locale: 'vdesktop' },
              ({ t, useDocumentPortal }) => {
                const Portal = useDocumentPortal?.();
                const [expanded, setExpanded] = React.useState(false);
                const toggleSize = () => setExpanded((value) => !value);
                React.useEffect(() => {
                  if (!expanded) return;
                  const escape = (e: KeyboardEvent) => {
                    if (e.key !== 'Escape' || e.isComposing || e.defaultPrevented) return;
                    e.preventDefault();
                    e.stopPropagation();
                    setExpanded(false);
                  };
                  window.addEventListener('keydown', escape, true);
                  return () => window.removeEventListener('keydown', escape, true);
                }, [expanded]);
                const [open, setOpen] = React.useState(false);
                const [probed, setProbed] = React.useState(false);
                const [info, setInfo] = React.useState<FrameInfo | null>(null);
                const [desktop, setDesktop] = React.useState('');
                const [reprobe, setReprobe] = React.useState(0);
                const launcherRef = React.useRef<HTMLButtonElement | null>(null);
                const rootRef = React.useRef<HTMLElement | null>(null);
                const panelRef = React.useRef<HTMLElement | null>(null);
                const resizeHandleRef = React.useRef<HTMLElement | null>(null);

                React.useEffect(() => {
                  const button = launcherRef.current;
                  if (button) return attachLauncher(button, () => setOpen((value) => !value));
                }, []);

                React.useEffect(() => {
                  if (!open) { setExpanded(false); return; }
                  let cancel = false;
                  let timer: ReturnType<typeof setTimeout>;
                  let preferred: number | undefined;
                  const refresh = async () => {
                    const r = await probeFrameServer(preferred);
                    preferred = r?.port;
                    if (cancel) return;
                    setProbed(true);
                    setInfo(r);
                    setDesktop((current) => r?.desktops.includes(current) ? current : r?.desktops[0] || '');
                    timer = setTimeout(() => void refresh(), 3000);
                  };
                  void refresh();
                  return () => {
                    cancel = true;
                    clearTimeout(timer);
                  };
                }, [open, reprobe]);

                // 面板挂载/销毁（StrictMode 双重 effect 安全：start/destroy 幂等）
                React.useEffect(() => {
                  if (!open || !info || !desktop) return;
                  const el = rootRef.current;
                  if (!el) return;
                  const base = `http://127.0.0.1:${info.port}`;
                  const panel = new VDesktopPanel(el, {
                    desktop,
                    frameUrl: `${base}/vdesk/frame`,
                    inputUrl: `${base}/vdesk/input`,
                    scaleMode: 'contain',
                    pollMinMs: 200,
                    onDesktopClosed: () => setReprobe((value) => value + 1),
                  });
                  panel.start();
                  return () => panel.destroy();
                }, [open, info?.port, desktop]);

                // 自定义 pointer-drag 缩放（大脑 def7b21d60b0 裁决 H1(a)）：
                // CSS resize:both 的原生 grip 被 canvas(absolute 100%) 覆盖，
                // Chromium 不启动原生 resize → 右下角 18px 手柄 + setPointerCapture
                React.useEffect(() => {
                  if (!open) return;
                  const handle = resizeHandleRef.current;
                  const panel = panelRef.current;
                  if (!handle || !panel) return;
                  let dragging = false;
                  let sx = 0, sy = 0, sw = 0, sh = 0;
                  const onDown = (e: PointerEvent) => {
                    dragging = true;
                    sx = e.clientX; sy = e.clientY;
                    sw = panel.offsetWidth; sh = panel.offsetHeight;
                    try { handle.setPointerCapture(e.pointerId); } catch {}
                    e.preventDefault();
                    e.stopPropagation();
                  };
                  const onMove = (e: PointerEvent) => {
                    if (!dragging) return;
                    // b2 #8（大脑 b1 收口裁决）：硬约束——拖拽中实时把
                    // 面板宽高 clamp 进视口（右侧留 24 + 底部留 64，
                    // 左/上至少留 8），防止拖出屏幕外找不回。
                    const vw = window.innerWidth;
                    const vh = window.innerHeight;
                    const marginRight = 24;
                    const marginBottom = 64;
                    const marginLeftMin = 8;
                    const marginTopMin = 8;
                    const maxW = Math.max(240, vw - marginRight - marginLeftMin);
                    const maxH = Math.max(160, vh - marginBottom - marginTopMin);
                    // 大脑 20b070b78ff7：grip 迁移左上角后 delta 反向——
                    // 拖左/上（clientX 减小）= 面板变大。
                    const w = Math.max(420, Math.min(sw - (e.clientX - sx), maxW));
                    const h = Math.max(300, Math.min(sh - (e.clientY - sy), maxH));
                    panel.style.setProperty('--vd-width', w + 'px');
                    panel.style.setProperty('--vd-height', h + 'px');
                    // VDesktopPanel 的 ResizeObserver 100ms 防抖后重绘并同步 backing store
                  };
                  const onUp = (e: PointerEvent) => {
                    dragging = false;
                    try { handle.releasePointerCapture(e.pointerId); } catch {}
                  };
                  handle.addEventListener('pointerdown', onDown);
                  handle.addEventListener('pointermove', onMove);
                  handle.addEventListener('pointerup', onUp);
                  handle.addEventListener('pointercancel', onUp);
                  return () => {
                    handle.removeEventListener('pointerdown', onDown);
                    handle.removeEventListener('pointermove', onMove);
                    handle.removeEventListener('pointerup', onUp);
                    handle.removeEventListener('pointercancel', onUp);
                  };
                }, [open]);

                const overlay = h(
                  'div',
                  {
                    style: {
                      position: 'fixed',
                      inset: 0,
                      pointerEvents: 'none',
                      zIndex: Portal ? 65 : 2147483000,
                    },
                  },
                  h(
                    'button',
                    {
                      type: 'button',
                      title: t('open'),
                      ref: launcherRef,
                      style: {
                        position: 'fixed',
                        right: 24,
                        bottom: 24,
                        pointerEvents: 'auto',
                        padding: '8px 14px',
                        background: '#1b1b1b',
                        color: '#ddd',
                        border: '1px solid #444',
                        borderRadius: 6,
                        cursor: 'grab',
                        WebkitAppRegion: 'no-drag',
                        touchAction: 'none',
                        userSelect: 'none',
                        font: '13px/1.4 system-ui',
                      },
                    },
                    `🖥 ${t('toggle')}`,
                  ),
                  open &&
                    h(
                      'div',
                      {
                        ref: panelRef as unknown as (el: HTMLElement | null) => void,
                        style: {
                          position: 'fixed',
                          right: expanded ? 0 : 'min(24px, 3vw)',
                          bottom: expanded ? 0 : 'min(64px, 12vh)',
                          width: expanded ? '100vw' : 'min(var(--vd-width, 840px), 96vw)',
                          height: expanded ? 'calc(100dvh - var(--vd-top))' : 'min(var(--vd-height, 560px), calc(100dvh - var(--vd-top) - min(64px, 12vh) - 6px))',
                          '--vd-top': 'max(0px, var(--dsh-frame-chrome-top, var(--dsh-windows-titlebar-height, 0px)))',
                          boxSizing: 'border-box',
                          WebkitAppRegion: 'no-drag',
                          borderRadius: expanded ? 0 : 10,
                          boxShadow: '0 12px 48px #0007',
                          overflow: 'hidden',
                          border: '1px solid #444',
                          background: '#111',
                          pointerEvents: 'auto',
                          display: 'flex',
                          flexDirection: 'column',
                        },
                      },
                      h(
                        'div',
                        {
                          style: {
                            display: 'flex',
                            gap: 6,
                            flexWrap: 'wrap',
                            userSelect: 'none',
                            alignItems: 'center',
                            padding: '6px 8px 6px 18px',
                            background: '#1b1b1b',
                            borderBottom: '1px solid #333',
                            color: '#ddd',
                            font: '12px/1.4 system-ui',
                          },
                        },
                        info && info.desktops.length > 0
                          ? h('select', {
                              value: desktop,
                              onChange: (e: { target: { value: string } }) =>
                                setDesktop(e.target.value),
                              style: {
                                maxWidth: '44%', minWidth: 0, background: '#222',
                                color: '#ddd',
                                border: '1px solid #444',
                                borderRadius: 3,
                                padding: '2px 4px',
                              },
                            },
                              info.desktops.map((d: string) =>
                                h('option', { key: d, value: d }, d),
                              ))
                          : h('span', { style: { color: '#888' } }, t(!probed ? 'connecting' : !info ? 'offline' : 'noDesktop')),
                        h(
                          'button',
                          {
                            type: 'button',
                            title: t('refresh'),
                            onClick: () => setReprobe((n: number) => n + 1),
                            style: {
                              background: '#333',
                              color: '#eee',
                              border: '1px solid #444',
                              borderRadius: 3,
                              padding: '2px 8px',
                              cursor: 'pointer',
                            },
                          },
                          '⟳',
                        ),
                        h(SwitchControl, null),
                        h('span', { style: { flex: 1, alignSelf: 'stretch' }, onDoubleClick: toggleSize }),
                        h('button', {
                          type: 'button', onClick: toggleSize, 'aria-pressed': expanded,
                          title: expanded ? t('restore') + ' (Esc)' : t('expand'),
                          style: {
                            background: '#244c75', color: '#fff', border: '1px solid #45739e',
                            borderRadius: 5, padding: '4px 12px', cursor: 'pointer',
                          },
                        }, expanded ? '❐ ' + t('restore') : '⛶ ' + t('expand')),
                        h(
                          'button',
                          {
                            type: 'button',
                            onClick: () => setOpen(false),
                            style: {
                              background: '#333',
                              color: '#eee',
                              border: '1px solid #444',
                              borderRadius: 3,
                              padding: '2px 8px',
                              cursor: 'pointer',
                            },
                          },
                          `✕ ${t('close')}`,
                        ),
                      ),
                      // VDesktopPanel 挂载点（flex 1）
                      h('div', {
                        ref: rootRef as unknown as (el: HTMLElement | null) => void,
                        style: {
                          flex: 1,
                          minHeight: 0,
                          minWidth: 0,
                          position: 'relative',
                        },
                      }),
                      // 自定义缩放手柄（大脑 20b070b78ff7：迁移左上角方便拖拽；
                      // 用户裁决：光标 nwse-resize；斜纹保持 315deg 原样式）
                      h('div', {
                        ref: resizeHandleRef as unknown as (el: HTMLElement | null) => void,
                        style: {
                          position: 'absolute',
                          top: 0,
                          left: 0,
                          width: 18,
                          height: 18,
                          display: expanded ? 'none' : 'block', touchAction: 'none', cursor: 'nwse-resize',
                          pointerEvents: 'auto',
                          zIndex: 2147483647,
                          background:
                            'linear-gradient(315deg, transparent 50%, #666 50%)',
                        },
                      }),
                    ),
                );
                return Portal ? h(Portal, null, overlay) : overlay;
              },
            ),
          );
        },
      };
    },
  });
}

declare global {
  interface Window {
    __ModuleLoader__?: {
      load: (spec: {
        id: string;
        factory: (require: (m: string) => unknown) => {
          inject: string[];
          apply: (ctx: PluginCtx) => void;
        };
      }) => void;
    };
  }
}

if (typeof window !== 'undefined' && window.__ModuleLoader__) {
  install(window.__ModuleLoader__);
}
