// src/config.ts
import { fileURLToPath } from "node:url";
var defaultConfig = {
  sidecarPath: "python",
  sidecarArgs: ["-m", "dshv", "--rpc", "stdio"],
  sidecarCwd: fileURLToPath(new URL("../sidecar/", import.meta.url)),
  callTimeoutMs: 6e4,
  framePort: 8790,
  framePortMax: 8799,
  webOrigin: "http://127.0.0.1:3080",
  frameDir: ""
};

// src/transport/stdioJsonRpc.ts
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { EventEmitter } from "node:events";
var seq = 0;
var StdioJsonRpc = class extends EventEmitter {
  proc = null;
  pending = /* @__PURE__ */ new Map();
  opts;
  starting = null;
  closing = null;
  stopping = null;
  stopped = false;
  constructor(opts) {
    super();
    this.opts = opts;
  }
  get alive() {
    return !!this.proc && !this.proc.killed && this.proc.exitCode === null && this.proc.signalCode === null;
  }
  async start() {
    if (this.stopped) throw new Error("sidecar transport is closed");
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
  async launch() {
    if (this.closing) await this.closing;
    if (this.stopped) throw new Error("sidecar transport is closed");
    await new Promise((resolve2, reject) => {
      const proc = spawn(this.opts.command, this.opts.args, {
        cwd: this.opts.cwd,
        env: { ...process.env, ...this.opts.env ?? {} },
        windowsHide: true,
        stdio: ["pipe", "pipe", "pipe"]
      });
      this.proc = proc;
      const rl = createInterface({ input: proc.stdout });
      this.closing = new Promise((closed) => {
        proc.once("close", () => {
          rl.close();
          if (this.proc === proc) this.proc = null;
          closed();
        });
      });
      proc.once("error", (e) => {
        this.rejectPending(e);
        reject(e);
      });
      proc.once("spawn", () => {
        resolve2();
      });
      proc.once("exit", (code, signal) => {
        this.rejectPending(new Error(`sidecar exited code=${code} signal=${signal}`));
        this.emit("exit", { code, signal });
      });
      proc.stdin.on("error", (error) => this.rejectPending(error));
      rl.on("line", (line) => {
        const trimmed = line.trim();
        if (!trimmed) return;
        let msg;
        try {
          msg = JSON.parse(trimmed);
        } catch {
          this.emit("stderr", `bad json: ${trimmed}`);
          return;
        }
        if (typeof msg.id === "number") {
          const p = this.pending.get(msg.id);
          if (!p) return;
          this.pending.delete(msg.id);
          clearTimeout(p.timer);
          if (msg.error) p.reject(new Error(`${msg.error.code ?? ""} ${msg.error.message ?? "rpc error"}`));
          else p.resolve(msg.result);
        } else {
          this.emit("notify", msg);
        }
      });
      proc.stderr.on("data", (b) => this.emit("stderr", String(b)));
    });
  }
  rejectPending(error) {
    for (const pending of this.pending.values()) {
      clearTimeout(pending.timer);
      pending.reject(error);
    }
    this.pending.clear();
  }
  async call(method, params, timeoutMs) {
    if (this.stopped) throw new Error("sidecar transport is closed");
    await this.start();
    if (this.stopped) throw new Error("sidecar transport is closed");
    const proc = this.proc;
    if (!proc) throw new Error("sidecar not started");
    const id = ++seq;
    const payload = JSON.stringify({ jsonrpc: "2.0", id, method, params: params ?? {} }) + "\n";
    const wait = timeoutMs ?? this.opts.defaultTimeoutMs ?? 6e4;
    return new Promise((resolve2, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`rpc timeout: ${method} after ${wait}ms`));
      }, wait);
      this.pending.set(id, { resolve: resolve2, reject, timer });
      proc.stdin.write(payload, (err) => {
        if (err) {
          this.pending.delete(id);
          clearTimeout(timer);
          reject(err);
        }
      });
    });
  }
  stop() {
    this.stopped = true;
    return this.stopping ??= this.finishStop();
  }
  async finishStop() {
    this.rejectPending(new Error("sidecar transport is closed"));
    const proc = this.proc;
    if (proc) {
      const killTimer = setTimeout(() => proc.kill("SIGKILL"), 2e3);
      try {
        if (!proc.stdin.destroyed && !proc.stdin.writableEnded) proc.stdin.end();
        await this.closing;
      } finally {
        clearTimeout(killTimer);
      }
    }
    if (this.starting) await Promise.allSettled([this.starting]);
  }
};

// src/supervisor.ts
import { cpSync, lstatSync, mkdtempSync, rmSync } from "node:fs";
import { rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
var RUNTIME_PREFIX = "dsh-vdesktop-runtime-";
var PYTHON_BOOTSTRAP = 'import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module("dshv",run_name="__main__",alter_sys=True)';
function checkRuntimePath(directory) {
  if (dirname(resolve(directory)) !== resolve(tmpdir()) || !basename(directory).startsWith(RUNTIME_PREFIX)) {
    throw new Error("Refusing to remove an unexpected sidecar runtime directory");
  }
}
var SidecarSupervisor = class {
  rpc;
  runtimeDir;
  constructor(cfg) {
    const c = { ...defaultConfig, ...cfg };
    let cwd = c.sidecarCwd;
    let args = c.sidecarArgs;
    if (resolve(cwd) === resolve(defaultConfig.sidecarCwd) && args[0] === "-m" && args[1] === "dshv") {
      const directory = mkdtempSync(join(tmpdir(), RUNTIME_PREFIX));
      this.runtimeDir = directory;
      try {
        cpSync(join(cwd, "dshv"), join(directory, "dshv"), {
          recursive: true,
          filter: (source) => {
            const stat = lstatSync(source);
            return stat.isDirectory() ? basename(source) !== "__pycache__" : stat.isFile() && source.endsWith(".py");
          }
        });
      } catch (error) {
        checkRuntimePath(directory);
        rmSync(directory, { recursive: true, force: true });
        throw error;
      }
      cwd = tmpdir();
      args = ["-c", PYTHON_BOOTSTRAP, directory, ...args.slice(2)];
    }
    this.rpc = new StdioJsonRpc({
      command: c.sidecarPath,
      args,
      cwd,
      defaultTimeoutMs: c.callTimeoutMs
    });
  }
  async call(method, params, timeoutMs) {
    return this.rpc.call(method, params, timeoutMs);
  }
  async shutdown() {
    await this.rpc.stop();
    if (this.runtimeDir) {
      const directory = this.runtimeDir;
      checkRuntimePath(directory);
      await rm(directory, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 }).catch((error) => this.rpc.emit("stderr", `temporary sidecar cleanup failed: ${String(error)}`));
      this.runtimeDir = void 0;
    }
  }
};

// src/framePorts.ts
var FRAME_PORTS = [...Array.from({ length: 10 }, (_, i) => 8790 + i), 18790, 28790, 38790];

// src/frameServer.ts
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { mkdir, readFile } from "node:fs/promises";
var PORT_BASE_DEFAULT = 8790;
var FrameServer = class _FrameServer {
  constructor(server, supervisor, webOrigin, frameDir, log) {
    this.server = server;
    this.supervisor = supervisor;
    this.webOrigin = webOrigin;
    this.frameDir = frameDir;
    this.log = log;
  }
  /** 探测端口并启动；全占则 fail fast（不降端口、不随机）。 */
  static async start(opts) {
    const base = opts.cfg.framePort || PORT_BASE_DEFAULT;
    const max = opts.cfg.framePortMax || base + 9;
    const frameDir = opts.cfg.frameDir ? path.resolve(opts.cfg.frameDir) : path.join(os.tmpdir(), "dshv", "frames");
    await mkdir(frameDir, { recursive: true });
    const fs = new _FrameServer(
      null,
      opts.supervisor,
      opts.cfg.webOrigin,
      frameDir,
      opts.log
    );
    let lastErr = null;
    const candidates = base === PORT_BASE_DEFAULT && max === 8799 ? FRAME_PORTS : Array.from({ length: max - base + 1 }, (_, i) => base + i);
    for (const port of candidates) {
      try {
        fs.server = await fs.listenOne(port);
        opts.log(`[dsh-vdesktop] frame server listening on 127.0.0.1:${port}`);
        return fs;
      } catch (e) {
        lastErr = e;
        if (!["EADDRINUSE", "EACCES"].includes(e?.code ?? "")) throw e;
      }
    }
    throw new Error(
      `frame server: no available port (${String(lastErr)})`
    );
  }
  get port() {
    return this.server.address()?.port ?? 0;
  }
  close() {
    return new Promise((resolve2, reject) => {
      this.server.close((error) => error ? reject(error) : resolve2());
      this.server.closeAllConnections();
    });
  }
  listenOne(port) {
    return new Promise((resolve2, reject) => {
      const server = http.createServer((req, res) => {
        this.dispatch(req, res).catch((e) => {
          this.log(`[dsh-vdesktop] frame dispatch error: ${String(e)}`);
          if (!res.headersSent) {
            res.writeHead(500, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: String(e) }));
          } else {
            res.end();
          }
        });
      });
      server.requestTimeout = 15e3;
      server.once("error", (e) => {
        if (e.code === "EADDRINUSE") {
          server.close();
          reject(e);
        } else {
          reject(e);
        }
      });
      server.listen(port, "127.0.0.1");
      server.once("listening", () => resolve2(server));
    });
  }
  // 跨域 fetch 只暴露 safelisted 响应头；帧/输入面的自定义头必须显式
  // Expose，否则浏览器端 resp.headers.get('X-Frame-Width') = null →
  // 客户端 0x0 + 黑屏（大脑 6eab42eb5c8a 确认主因）。服务端实际产出的
  // 全部自定义头白名单（不产的头不加；X-Frame-Format 当前不产）。
  static EXPOSE_HEADERS = [
    "X-Frame-Width",
    "X-Frame-Height",
    "X-Source-Width",
    "X-Source-Height",
    "X-Channel",
    "X-Total-Ms",
    "X-Black",
    "X-Black-Reason",
    "X-Cursor-X",
    "X-Cursor-Y",
    "X-Cursor-Visible"
  ].join(", ");
  corsHeaders(origin) {
    const h = {};
    if (origin === this.webOrigin || origin === "dsh-app://app") {
      h["Access-Control-Allow-Origin"] = origin;
      h["Vary"] = "Origin";
      h["Access-Control-Expose-Headers"] = _FrameServer.EXPOSE_HEADERS;
    }
    return h;
  }
  async dispatch(req, res) {
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    const cors = this.corsHeaders(req.headers.origin);
    if (req.headers.host !== `127.0.0.1:${this.port}` || req.headers.origin !== void 0 && !cors["Access-Control-Allow-Origin"] || !req.headers.origin && req.headers["sec-fetch-site"] === "cross-site") {
      res.writeHead(403);
      res.end();
      return;
    }
    if (req.method === "OPTIONS") {
      Object.assign(cors, {
        "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Max-Age": "600"
      });
      res.writeHead(204, cors);
      res.end();
      return;
    }
    if (req.method === "GET" && url.pathname === "/vdesk/desktops") {
      return this.handleDesktops(cors, res);
    }
    if (req.method === "GET" && url.pathname === "/vdesk/frame") {
      return this.handleFrame(url, cors, res);
    }
    if (req.method === "POST" && url.pathname === "/vdesk/input") {
      return this.handleInput(req, cors, res);
    }
    if (req.method === "GET" && url.pathname === "/vdesk/processes") {
      return this.handleProcesses(url, cors, res);
    }
    if (req.method === "POST" && url.pathname === "/vdesk/launch") {
      return this.handleForward(req, cors, res, "desktop.launch");
    }
    if (req.method === "POST" && url.pathname === "/vdesk/activate") {
      return this.handleForward(req, cors, res, "desktop.activate");
    }
    if (req.method === "POST" && url.pathname === "/vdesk/close_window") {
      return this.handleForward(req, cors, res, "desktop.close_window");
    }
    if (req.method === "POST" && url.pathname === "/vdesk/wechat_exit") {
      return this.handleForward(req, cors, res, "desktop.wechat_exit");
    }
    if (req.method === "POST" && url.pathname === "/vdesk/close_desktop") {
      return this.handleForward(req, cors, res, "desktop.close");
    }
    res.writeHead(404, { ...cors, "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: "not found" }));
  }
  async handleDesktops(cors, res) {
    try {
      const r = await this.supervisor.call("desktop.list", {});
      const desktops = Array.isArray(r?.desktops) ? r.desktops : [];
      res.writeHead(200, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify({ desktops }));
    } catch (e) {
      res.writeHead(500, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: String(e) }));
    }
  }
  async handleFrame(url, cors, res) {
    const desktop = url.searchParams.get("desktop");
    if (!desktop) {
      res.writeHead(400, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "desktop required" }));
      return;
    }
    const slug = desktop.replace(/[^A-Za-z0-9._-]/g, "_");
    const dirResolved = path.resolve(this.frameDir);
    const out = path.resolve(dirResolved, `vdesk-${slug}.png`);
    if (!out.startsWith(dirResolved)) {
      res.writeHead(400, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "bad desktop slug" }));
      return;
    }
    let result;
    let cursorInfo = {};
    try {
      const c = await this.supervisor.call("capture.cursor", { desktop }, 3e3);
      if (c && typeof c.x === "number" && typeof c.y === "number") {
        cursorInfo = { x: c.x, y: c.y, visible: c.visible !== false };
      }
    } catch {
    }
    try {
      result = await this.supervisor.call("capture.shot", {
        desktop,
        out,
        fmt: "png",
        maxLongEdge: Math.max(1280, Math.min(
          3840,
          Math.round(Number(url.searchParams.get("edge")) || 1280)
        )),
        // M7（用户裁决）：完整 Windows 桌面（壁纸+任务栏）为默认帧；
        // 旧行为可用 ?channel=printwindow 请求
        channel: url.searchParams.get("channel") || "desktop"
      }, 3e4);
    } catch (e) {
      res.writeHead(500, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: String(e) }));
      return;
    }
    if (result.black) {
      res.writeHead(204, {
        ...cors,
        "Cache-Control": "no-store",
        "X-Black": "1",
        "X-Black-Reason": String(result.blackInfo?.reason ?? ""),
        "X-Cursor-X": String(cursorInfo.x ?? -1),
        "X-Cursor-Y": String(cursorInfo.y ?? -1),
        "X-Cursor-Visible": cursorInfo.visible ? "1" : "0"
      });
      res.end();
      return;
    }
    const file = result.out ?? out;
    if (!file) {
      res.writeHead(500, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "no frame on disk" }));
      return;
    }
    let data;
    try {
      data = await readFile(file);
    } catch {
      res.writeHead(500, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "no frame on disk" }));
      return;
    }
    const t = result.timing ?? {};
    res.writeHead(200, {
      ...cors,
      "Content-Type": "image/png",
      "Content-Length": data.length,
      "Cache-Control": "no-store",
      "X-Frame-Width": String(result.width ?? 0),
      "X-Frame-Height": String(result.height ?? 0),
      "X-Source-Width": String(result.sourceWidth || result.width || 0),
      "X-Source-Height": String(result.sourceHeight || result.height || 0),
      "X-Channel": String(result.channel ?? ""),
      "X-Total-Ms": String(t.totalMs ?? 0),
      "X-Cursor-X": String(cursorInfo.x ?? -1),
      "X-Cursor-Y": String(cursorInfo.y ?? -1),
      "X-Cursor-Visible": cursorInfo.visible ? "1" : "0"
    });
    res.end(data);
  }
  async handleProcesses(url, cors, res) {
    const desktop = url.searchParams.get("desktop");
    if (!desktop) {
      res.writeHead(400, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "desktop required" }));
      return;
    }
    try {
      const r = await this.supervisor.call("desktop.processes", { desktop }, 15e3);
      res.writeHead(200, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify(r));
    } catch (e) {
      res.writeHead(500, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: String(e) }));
    }
  }
  async handleForward(req, cors, res, method) {
    let body = "";
    req.on("data", (c) => {
      body += c;
      if (body.length > 65536) req.destroy();
    });
    req.on("end", async () => {
      let params;
      try {
        params = JSON.parse(body || "{}");
      } catch {
        res.writeHead(400, { ...cors, "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: "invalid JSON body" }));
        return;
      }
      try {
        const r = await this.supervisor.call(
          method,
          params,
          method === "desktop.wechat_exit" ? 25e3 : 2e4
        );
        res.writeHead(200, { ...cors, "Content-Type": "application/json" });
        res.end(JSON.stringify(r));
      } catch (e) {
        res.writeHead(500, { ...cors, "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: String(e) }));
      }
    });
  }
  async handleInput(req, cors, res) {
    let body = "";
    req.on("data", (c) => {
      body += c;
      if (body.length > 65536) req.destroy();
    });
    req.on("end", async () => {
      let params;
      try {
        params = JSON.parse(body || "{}");
      } catch {
        res.writeHead(400, { ...cors, "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: "invalid JSON body" }));
        return;
      }
      try {
        const r = await this.supervisor.call("input_event", params, 15e3);
        res.writeHead(200, { ...cors, "Content-Type": "application/json" });
        res.end(JSON.stringify(r));
      } catch (e) {
        res.writeHead(500, { ...cors, "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: String(e) }));
      }
    });
  }
};

// src/events.ts
import { win32 } from "node:path";
function attachEvents(ctx, supervisor, switching) {
  const turns = /* @__PURE__ */ new WeakMap();
  const checks = /* @__PURE__ */ new Map();
  const record = (name2, value) => {
    checks.delete(name2);
    checks.set(name2, value);
    if (checks.size > 32) checks.delete(checks.keys().next().value);
  };
  async function finish(turn) {
    if (turn.pending) await turn.pending.catch(() => {
    });
    const wechatSwitch = turn.lease && await switching?.finish(turn.lease);
    if (wechatSwitch) record(turn.lease.name, { name: turn.lease.name, wechatSwitch });
    if (turn.mixed) return;
    for (const [name2, token] of turn.desktops) {
      try {
        const result = await supervisor.call(
          "desktop.task_finish",
          { name: name2, token },
          3e4
        );
        record(name2, name2 === turn.lease?.name ? { ...result, wechatSwitch } : result);
        if (!result.closed) ctx.logger?.warn?.("[dsh-vdesktop] " + name2 + " retained: " + result.stage);
      } catch (e) {
        record(name2, { name: name2, stage: "check_failed", closed: false });
        ctx.logger?.warn?.("[dsh-vdesktop] task cleanup check failed: " + String(e));
      }
    }
  }
  ctx.on?.("session/event", (session, event) => {
    if (!session || typeof session !== "object") return;
    const { type, data } = event;
    if (type === "turn/start") {
      const previous = turns.get(session);
      if (previous?.lease) void finish(previous);
      turns.set(session, { number: data.turn, scheduled: false, mixed: false, desktops: /* @__PURE__ */ new Map() });
      return;
    }
    const turn = turns.get(session);
    if (!turn) return;
    if (type === "user/message") {
      const kind = data.source?.kind;
      if (kind === "schedule") turn.scheduled = true;
      else if (![
        "memory",
        "context",
        "harness-context",
        "working-directory",
        "runtime-context",
        "time-context",
        "skill-catalog",
        "agent-instructions",
        "skill-invocation",
        "todo-reminder",
        "ptc-mode",
        "tmux-context",
        "model-selection",
        "plan-mode"
      ].includes(kind)) turn.mixed = true;
    }
    if (type === "subagent/catalog") turn.mixed = true;
    if (type === "turn/end" && data.turn === turn.number) {
      turns.delete(session);
      if (turn.lease || turn.scheduled && !turn.mixed) return finish(turn);
    }
  });
  return {
    async create(p, exec) {
      const turn = turns.get(exec?.agent?.session);
      const scheduled = !!turn?.scheduled && !turn.mixed && p.keepDesktop !== true;
      const client = typeof p.exe === "string" && /^(weixin|wechat)\.exe$/i.test(win32.basename(p.exe));
      if (client && switching?.status().active) {
        return { stage: "wechat_switch_busy", created: false, launched: false, windowReady: false };
      }
      const eligible = scheduled && client && !p.reuseOnly && switching?.status().enabled;
      if (eligible && (p.args || !/^dshv-[^\\/\0]+$/i.test(p.name) || !win32.isAbsolute(p.exe))) {
        return { stage: "wechat_switch_invalid_request", created: false, launched: false, windowReady: false };
      }
      const response = eligible ? await (turn.pending = switching.create(p, (lease) => {
        turn.lease = lease;
      })) : await supervisor.call("desktop.create", { ...p, _scheduled: scheduled });
      const { cleanupToken, ...result } = response;
      if (scheduled && cleanupToken && result.created) turn.desktops.set(result.name, cleanupToken);
      return result;
    },
    async list() {
      const result = await supervisor.call("desktop.list", {});
      return { ...result, wechatSwitch: switching?.status(), recentTaskChecks: Array.from(checks.values()) };
    }
  };
}

// src/tools/index.ts
var renderJson = (_args, value) => [
  { type: "text", text: JSON.stringify(value ?? null) }
];
var OUTPUT_SPEC = { schema: { type: "object" }, render: renderJson };
function buildTools(supervisor, tasks) {
  return [
    {
      name: "vdesk_desktop_inspect",
      description: "\u53EA\u8BFB\u68C0\u67E5 dshv-* \u684C\u9762\u548C\u5DF2\u6709\u5B9E\u4F8B\uFF0C\u5305\u62EC\u9690\u85CF\u8FDB\u7A0B\u3001\u7A97\u53E3 PID\u3001HWND\u3001\u6700\u5C0F\u5316\u72B6\u6001\u3002\u5B9A\u65F6\u4EFB\u52A1\u6216\u706B\u7ED2\u7B49\u5355\u5B9E\u4F8B\u7A0B\u5E8F\u542F\u52A8\u524D\u5148\u67E5 exe\u3002\u53EA\u6709\u5DF2\u6838\u5B9E\u5C5E\u4E8E\u672C\u4EFB\u52A1\u7684\u552F\u4E00\u53EF\u89C1\u5B9E\u4F8B\u624D\u53EF\u7528\u539F\u684C\u9762\u540D\u548C reuseOnly \u590D\u7528\u3002defaultMatch \u4EC5\u63D0\u793A\u4E3B\u684C\u9762\u6709\u540C\u540D\u8FDB\u7A0B\uFF0C\u4E0D\u80FD\u4F5C\u4E3A\u5355\u5B9E\u4F8B\u8BC1\u636E\u3002\u65E0\u7A97\u53E3\u6216\u8EAB\u4EFD\u4E0D\u660E\u786E\u65F6\u4E0D\u8981\u8F93\u5165\u3001\u63D0\u4EA4\u6216\u6E05\u626B\u65E7\u684C\u9762\u3002",
      parameters: {
        type: "object",
        properties: {
          exe: { type: "string", description: "\u76EE\u6807\u7A0B\u5E8F\u5B8C\u6574\u8DEF\u5F84\uFF1B\u4EC5\u6587\u4EF6\u540D\u5339\u914D\u4E0D\u53EF\u4F5C\u4E3A\u590D\u7528\u4F9D\u636E" },
          desktop: { type: "string", description: "\u53EA\u68C0\u67E5\u6307\u5B9A dshv- \u684C\u9762\uFF1B\u7701\u7565\u65F6\u67E5\u5168\u90E8\u865A\u62DF\u684C\u9762" }
        }
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("desktop.inspect", p)
    },
    {
      name: "vdesk_desktop_create",
      description: "\u521B\u5EFA\u865A\u62DF\u684C\u9762\u5E76\u542F\u52A8\u5E94\u7528\u3002\u5B9A\u65F6\u4EFB\u52A1\u5148\u7528 vdesk_desktop_inspect \u68C0\u67E5\u65E7\u5B9E\u4F8B\uFF0C\u786E\u8BA4\u5C5E\u4E8E\u672C\u4EFB\u52A1\u540E\u53EF\u6307\u5B9A\u539F name \u548C reuseOnly=true\u3002\u5FAE\u4FE1\u81EA\u52A8\u5207\u6362\u5F00\u542F\u65F6\uFF0C\u72EC\u7ACB\u5B9A\u65F6\u4EFB\u52A1\u7528\u65B0\u7684 dshv- \u684C\u9762\u540D\u548C\u5FAE\u4FE1\u5B8C\u6574\u8DEF\u5F84\uFF0C\u4E0D\u4F20\u542F\u52A8\u53C2\u6570\u3002\u68C0\u67E5 wechatSwitch \u548C\u5B9E\u9645\u9875\u9762\uFF0C\u8FDB\u5165\u5FAE\u4FE1\u70B9\u51FB\u4E0D\u4EE3\u8868\u767B\u5F55\u6210\u529F\uFF0C\u9700\u626B\u7801\u3001\u786E\u8BA4\u6216\u6709\u51B2\u7A81\u65F6\u505C\u6B62\u3002\u9047\u5230\u300C\u6B64\u8D26\u53F7\u5DF2\u767B\u5F55\u300D\u53EF\u63D0\u793A\u7528\u6237\u5728\u865A\u62DF\u684C\u9762\u9762\u677F\u70B9\u300C\u9000\u51FA\u4E3B\u684C\u9762\u5FAE\u4FE1\u300D\uFF0C\u786E\u8BA4\u9000\u51FA\u540E\u5237\u65B0\u767B\u5F55\u9875\u3002\u81EA\u52A8\u5207\u6362\u7ED3\u675F\u53EA\u5C1D\u8BD5\u6B63\u5E38\u9000\u51FA\u672C\u8F6E\u865A\u62DF\u5FAE\u4FE1\uFF0C\u4E0D\u767B\u51FA\u8D26\u53F7\uFF0C\u4E0D\u91CD\u5F00\u4E3B\u684C\u9762\u5FAE\u4FE1\u3002pid \u4E3A\u542F\u52A8\u5668\uFF0CwindowPid \u4E3A\u5B9E\u9645\u7A97\u53E3\u8FDB\u7A0B\u3002windowReady=false \u65F6\u67E5 stage\uFF0C\u52FF\u91CD\u590D\u542F\u52A8\u6216\u76F2\u8F93\u3002",
      timeoutMs: 9e4,
      parameters: {
        type: "object",
        properties: {
          name: { type: "string", description: "\u684C\u9762\u540D\uFF0C\u5EFA\u8BAE\u4EE5 dshv- \u524D\u7F00\uFF0C\u5982 dshv-e2e" },
          exe: { type: "string", description: "\u53EF\u6267\u884C\u6587\u4EF6\u5B8C\u6574\u8DEF\u5F84\uFF0C\u4F8B\u5982 C:\\Windows\\System32\\notepad.exe" },
          reuseOnly: { type: "boolean", description: "\u53EA\u590D\u7528\u6307\u5B9A\u684C\u9762\u7684\u552F\u4E00\u53EF\u89C1\u5339\u914D\u7A97\u53E3\uFF0C\u4E0D\u521B\u5EFA\u684C\u9762\u6216\u542F\u52A8\u7A0B\u5E8F" },
          expectedPid: { type: "integer", minimum: 1, description: "\u590D\u7528\u65F6\u6838\u5BF9\u4E4B\u524D\u67E5\u5230\u7684\u7A97\u53E3 PID" },
          expectedStart: { type: "string", description: "\u590D\u7528\u65F6\u4F20\u5165\u5148\u524D\u67E5\u5230\u7684 started\uFF0C\u9632\u6B62 PID \u88AB\u56DE\u6536\u590D\u7528" },
          waitWindowMs: { type: "integer", minimum: 0, maximum: 2e4, description: "\u7B49\u5F85\u7A97\u53E3\u7684\u6BEB\u79D2\u6570\uFF0C\u9ED8\u8BA4 5000" },
          withShell: { type: "boolean", description: "\u5B9A\u65F6\u4EFB\u52A1\u9ED8\u8BA4\u4E0D\u542F\u52A8\u8D44\u6E90\u7BA1\u7406\u5668\uFF0C\u5FAE\u4FE1\u9664\u5916\u3002\u9700\u8981\u4EFB\u52A1\u680F\u3001\u6258\u76D8\u6216\u684C\u9762\u56FE\u6807\u65F6\u8BBE\u4E3A true" },
          keepDesktop: { type: "boolean", description: "\u5B9A\u65F6\u4EFB\u52A1\u8981\u6C42\u4FDD\u7559\u65B0\u684C\u9762\u65F6\u8BBE\u7F6E\u4E3A true" },
          args: { type: "string", description: "\u53EF\u9009\u547D\u4EE4\u884C\u53C2\u6570\uFF08\u5355\u4E2A\u5B57\u7B26\u4E32\uFF09" }
        },
        required: ["name", "exe"]
      },
      output: OUTPUT_SPEC,
      execute: (p, exec) => tasks.create(p, exec)
    },
    {
      name: "vdesk_wechat_exit",
      description: "\u6B63\u5E38\u9000\u51FA\u672C\u6B21\u865A\u62DF\u684C\u9762\u5FAE\u4FE1\u3002\u6838\u5BF9\u4E3B\u8FDB\u7A0B\u3001\u5173\u8054\u8FDB\u7A0B\u548C\u6258\u76D8\uFF08\u542B\u6298\u53E0\u56FE\u6807\uFF09\uFF0C\u5FC5\u8981\u65F6\u5C1D\u8BD5\u5FAE\u4FE1\u4E3B\u83DC\u5355\uFF0C\u9000\u51FA\u540E\u590D\u67E5\u8FDB\u7A0B\u3002\u4EC5 exited=true \u53EF\u62A5\u544A\u6210\u529F\u3002\u5931\u8D25\u65F6\u5728\u56DE\u590D\u672B\u5C3E\u539F\u6837\u9644\u4E0A version\u3001stage\u3001attempts\u3001receiver\u3001registeredIcons\u3001customMenu\u3001mainMenu\u3001menuSource\u3001menuReason\u3001trayMenuReason\u3001exitClicked\u3002\u82E5 menu_not_opened \u4E14 mainMenu=not_visible\uFF0C\u53EF\u5148\u5728\u540C\u4E00\u865A\u62DF\u684C\u9762\u8FD8\u539F\u672C\u6B21\u5FAE\u4FE1\u4E3B\u7A97\u53E3\u518D\u91CD\u8BD5\u4E00\u6B21\u3002\u56FE\u6807\u4E0D\u552F\u4E00\u6216\u5F39\u7A97\u5F85\u6838\u5B9E\u65F6\u505C\u6B62\uFF0C\u4E0D\u5F97\u9000\u51FA\u767B\u5F55\u3001\u5F3A\u6740\u6216\u5173\u95ED\u684C\u9762\u4EE3\u66FF\u3002",
      parameters: {
        type: "object",
        properties: {
          desktop: { type: "string", description: "\u672C\u6B21\u4EFB\u52A1\u7684 dshv- \u865A\u62DF\u684C\u9762\u540D" },
          pid: { type: "integer", minimum: 1, description: "\u672C\u6B21\u542F\u52A8\u7684 Weixin.exe \u6216 WeChat.exe \u4E3B\u8FDB\u7A0B PID" }
        },
        required: ["desktop", "pid"]
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("desktop.wechat_exit", p, 25e3)
    },
    {
      name: "vdesk_desktop_close",
      description: "\u5173\u95ED\u6307\u5B9A\u865A\u62DF\u684C\u9762\u5E76\u7EC8\u6B62\u5176\u8FDB\u7A0B\u3002\u4EC5\u5728\u7528\u6237\u8981\u6C42\u5173\u95ED\u6574\u4E2A\u684C\u9762\u65F6\u4F7F\u7528\u3002\u82E5\u8FD8\u9700\u6B63\u5E38\u9000\u51FA\u5FAE\u4FE1\uFF0C\u5148\u7528 vdesk_wechat_exit\uFF0C\u672A\u786E\u8BA4\u5FAE\u4FE1\u9000\u51FA\u65F6\u505C\u6B62\u3002\u53EA\u6709 closed=true \u624D\u8868\u793A\u684C\u9762\u5DF2\u6D88\u5931\uFF1B\u5426\u5219\u8BFB\u53D6 errors \u5E76\u544A\u77E5\u7528\u6237\u3002",
      parameters: {
        type: "object",
        properties: {
          name: { type: "string", description: "\u8981\u5173\u95ED\u7684\u684C\u9762\u540D" }
        },
        required: ["name"]
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("desktop.close", p)
    },
    {
      name: "vdesk_desktop_list",
      description: "\u5217\u51FA\u5F53\u524D\u6240\u6709 dshv-* \u865A\u62DF\u684C\u9762\u53CA\u6700\u8FD1\u7684\u5B9A\u65F6\u4EFB\u52A1\u56DE\u6536\u68C0\u67E5\u3002lastPrimaryExit \u8BB0\u5F55\u6700\u8FD1\u4E00\u6B21\u4E3B\u684C\u9762\u5FAE\u4FE1\u9000\u51FA\u68C0\u67E5\uFF0ClastWechatExit \u8BB0\u5F55\u6700\u8FD1\u4E00\u6B21\u865A\u62DF\u5FAE\u4FE1\u9000\u51FA\u3002\u6392\u67E5\u65F6\u6838\u5BF9\u7248\u672C\u548C UTC \u65F6\u95F4\uFF0C\u65E0\u9700\u91CD\u8DD1\u4EFB\u52A1\u3002\u8BB0\u5F55\u5728\u63D2\u4EF6\u91CD\u542F\u540E\u6E05\u7A7A\u3002in_use \u8868\u793A\u4ECD\u6709\u8FDB\u7A0B\uFF0C\u5148\u7528 vdesk_desktop_inspect \u6838\u5B9E\u3002",
      parameters: { type: "object", properties: {} },
      output: OUTPUT_SPEC,
      execute: async () => tasks.list()
    },
    {
      name: "vdesk_screenshot",
      description: "\u5BF9\u6307\u5B9A\u865A\u62DF\u684C\u9762\u622A\u56FE\u5E76\u4FDD\u5B58\u5230 out \u8DEF\u5F84\uFF0C\u8FD4\u56DE\u56FE\u50CF\u6587\u4EF6\u4FE1\u606F\uFF1B\u6A21\u578B\u53EF\u636E\u8FD4\u56DE\u503C\u8BFB\u53D6\u753B\u9762\u3002",
      parameters: {
        type: "object",
        properties: {
          desktop: { type: "string" },
          out: { type: "string", description: "\u622A\u56FE\u8F93\u51FA\u6587\u4EF6\u8DEF\u5F84\uFF08\u5EFA\u8BAE jpg\uFF09" },
          fmt: { type: "string", description: "\u53EF\u9009 jpeg \u6216 png\uFF0C\u9ED8\u8BA4 jpeg" },
          quality: { type: "number", description: "\u53EF\u9009 JPEG \u8D28\u91CF 1-100\uFF0C\u9ED8\u8BA4 80" }
        },
        required: ["desktop", "out"]
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("capture.shot", p, 12e4)
    },
    {
      name: "vdesk_type",
      description: "\u5411\u865A\u62DF\u684C\u9762\u7684\u76EE\u6807\u7A97\u53E3\u5199\u5165\u6587\u672C\uFF08\u5F53\u524D\u73AF\u5883\u4E3A SetWindowTextW \u66FF\u6362\u6574\u6BB5\u6587\u672C\uFF09\u3002",
      parameters: {
        type: "object",
        properties: {
          desktop: { type: "string" },
          text: { type: "string" }
        },
        required: ["desktop", "text"]
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("input.type", p)
    },
    {
      name: "vdesk_click",
      description: "\u5411\u865A\u62DF\u684C\u9762\u7684\u76EE\u6807\u7A97\u53E3\u53D1\u9001\u9F20\u6807\u70B9\u51FB\uFF08\u5F53\u524D\u73AF\u5883\u4E3A postmessage \u5BA2\u6237\u533A\u5750\u6807\uFF09\u3002",
      parameters: {
        type: "object",
        properties: {
          desktop: { type: "string" },
          x: { type: "number" },
          y: { type: "number" },
          button: { type: "string", description: "left \u6216 right\uFF0C\u9ED8\u8BA4 left" }
        },
        required: ["desktop", "x", "y"]
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("input.click", p)
    },
    {
      name: "vdesk_read_text",
      description: "\u8BFB\u53D6\u865A\u62DF\u684C\u9762\u76EE\u6807\u7A97\u53E3\u7684\u6587\u672C\uFF08\u4F18\u5148\u8BFB Edit \u5B50\u7A97\uFF09\u3002",
      parameters: {
        type: "object",
        properties: {
          desktop: { type: "string" }
        },
        required: ["desktop"]
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("input.read_text", p)
    },
    {
      name: "vdesk_save_file",
      description: "\u8BFB\u53D6\u5F53\u524D\u684C\u9762\u76EE\u6807\u7A97\u53E3\u6587\u672C\u5E76\u5199\u5165\u5230\u6307\u5B9A\u6587\u4EF6\u8DEF\u5F84\u3002",
      parameters: {
        type: "object",
        properties: {
          desktop: { type: "string" },
          path: { type: "string", description: "\u76EE\u6807\u6587\u4EF6\u8DEF\u5F84\uFF0C\u4F8B\u5982 D:	est.txt" }
        },
        required: ["desktop", "path"]
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("save.file", p)
    },
    {
      name: "vdesk_orphan_sweep",
      description: "\u4EC5\u56DE\u6536\u7A7A\u95F2 dshv-* \u684C\u9762\uFF0C\u4FDD\u7559\u4ECD\u6709\u7A0B\u5E8F\u7684\u684C\u9762\u5E76\u8FD4\u56DE remaining \u548C killErrors\u3002",
      parameters: { type: "object", properties: {} },
      output: OUTPUT_SPEC,
      execute: async () => supervisor.call("desktop.sweep", {})
    },
    {
      name: "vdesk_keyboard",
      description: "\u952E\u76D8\u52A8\u4F5C\uFF1Atype \u5199\u5165\u6587\u672C\uFF1Bpress \u6309\u4E0B\u5355\u952E\uFF08\u5982 Enter/F5/F12\uFF09\uFF1Bhotkey \u7EC4\u5408\u952E\uFF08\u5982 ctrl+s / ctrl+shift+i\uFF09\u3002",
      parameters: {
        type: "object",
        properties: {
          desktop: { type: "string" },
          action: { type: "string", description: "type \u6216 press \u6216 hotkey" },
          text: { type: "string", description: "\u4EC5 type \u7528" },
          key: { type: "string", description: "\u4EC5 press \u7528\uFF0C\u5982 enter/escape/f5/f12" },
          keys: { type: "array", items: { type: "string" }, description: '\u4EC5 hotkey \u7528\uFF0C\u5982 ["ctrl","s"]' },
          repeat: { type: "number" },
          perCharDelayMs: { type: "number" }
        },
        required: ["desktop", "action"]
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("input.keyboard", p, 3e4)
    },
    {
      name: "vdesk_mouse",
      description: "\u9F20\u6807\u52A8\u4F5C\uFF1Amove/click/double_click/right_click/middle_click/drag/scroll\u3002\u5750\u6807\u4E3A\u684C\u9762\u7269\u7406\u50CF\u7D20\u3002",
      parameters: {
        type: "object",
        properties: {
          desktop: { type: "string" },
          action: { type: "string" },
          x: { type: "number" },
          y: { type: "number" },
          x2: { type: "number", description: "drag \u7EC8\u70B9 x" },
          y2: { type: "number", description: "drag \u7EC8\u70B9 y" },
          steps: { type: "number" },
          delta: { type: "number", description: "scroll \u6EDA\u52A8\u91CF\uFF0C\u6B63\u4E3A\u5411\u4E0A" }
        },
        required: ["desktop", "action"]
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("input.mouse", p, 3e4)
    },
    {
      name: "vdesk_zoom",
      description: "\u5BF9\u6307\u5B9A\u684C\u9762\u533A\u57DF\u505A 1x-4x \u653E\u5927\u622A\u56FE\u5E76\u843D\u76D8\uFF0C\u8FD4\u56DE\u56FE\u50CF\u6587\u4EF6\u4FE1\u606F\u3002region=[x,y,w,h] \u4E3A\u684C\u9762\u7269\u7406\u50CF\u7D20\u77E9\u5F62\u3002",
      parameters: {
        type: "object",
        properties: {
          desktop: { type: "string" },
          out: { type: "string", description: "\u8F93\u51FA\u6587\u4EF6\u8DEF\u5F84\uFF08\u5EFA\u8BAE png\uFF09" },
          region: { type: "array", items: { type: "number" }, description: "[x,y,w,h]" },
          scale: { type: "number", description: "1.0-4.0\uFF0C\u9ED8\u8BA4 2.0" },
          fmt: { type: "string", description: "png \u6216 jpeg\uFF0C\u9ED8\u8BA4 png" }
        },
        required: ["desktop", "out", "region"]
      },
      output: OUTPUT_SPEC,
      execute: async (p) => supervisor.call("capture.zoom", p, 3e4)
    }
  ];
}
function registerTools({ ctx, supervisor, switching }) {
  try {
    const computerUse = ctx.computerUse;
    if (computerUse && typeof computerUse.register === "function") {
      computerUse.register("vdesktop");
    }
  } catch (e) {
    ctx.logger?.warn?.("[dsh-vdesktop] computerUse slot skipped: " + String(e));
  }
  const tools = ctx.tools;
  if (!tools || typeof tools.register !== "function") {
    throw new Error("ctx.tools.register unavailable");
  }
  for (const t of buildTools(supervisor, attachEvents(ctx, supervisor, switching))) {
    tools.register(t);
  }
}

// src/modelGuard.ts
var TEXT_ONLY_CODE = -32070;
var TEXT_ONLY_MSG = "\u5F53\u524D preset \u4E3A\u7EAF\u6587\u672C\u6A21\u578B\uFF0C\u4E0D\u652F\u6301\u622A\u56FE\uFF1B\u8BF7\u5207\u6362\u5230 deepseek-official/deepseek-flash \u540E\u91CD\u8BD5\u3002";
function attachModelGuard(ctx) {
  const ev = ctx.events ?? ctx;
  ev.on?.("model.before-call", (e) => {
    if (e?.provider === "vdesktop" && e?.capability === "image") {
      if (e?.modelPreset === "local-qwen") {
        const err = new Error(TEXT_ONLY_MSG);
        err.code = TEXT_ONLY_CODE;
        throw err;
      }
    }
  });
}

// src/orphanSweep.ts
async function sweepOnBoot(supervisor) {
  try {
    await supervisor.call("desktop.sweep", {});
  } catch {
  }
}

// src/guidance.ts
var GUIDANCE = "vdesktop\uFF1A\u865A\u62DF\u684C\u9762\u63D2\u4EF6\u3002\u652F\u6301\u521B\u5EFA/\u5173\u95ED\u684C\u9762\u3001\u622A\u56FE\u3001\u8F93\u5165\u3001\u70B9\u51FB\u3001\u8BFB\u6587\u672C\u3001\u5B64\u513F\u6E05\u626B\u3002\u622A\u56FE\u8FD4\u56DE\u56FE\u50CF\uFF1B\u7EAF\u6587\u672C preset \u4E0B\u4F1A\u8FD4\u56DE -32070\u3002";

// src/wechatSwitch.ts
import { randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname as dirname2, join as join2 } from "node:path";
var WechatSwitch = class {
  constructor(supervisor, dir = join2(homedir(), ".dsh", "dsh-vdesktop")) {
    this.supervisor = supervisor;
    this.file = join2(dir, "wechat-switch.json");
  }
  active;
  exiting;
  stage = "idle";
  stopping = false;
  file;
  status() {
    let enabled = false;
    try {
      enabled = JSON.parse(readFileSync(this.file, "utf8")).enabled === true;
    } catch {
    }
    return { enabled, active: !!this.active || !!this.exiting, stage: this.stage };
  }
  set(enabled) {
    if (typeof enabled !== "boolean") throw new Error("expected boolean");
    mkdirSync(dirname2(this.file), { recursive: true, mode: 448 });
    const temp = this.file + "." + randomUUID();
    writeFileSync(temp, JSON.stringify({ enabled }) + "\n", { mode: 384, flag: "wx" });
    renameSync(temp, this.file);
    return this.status();
  }
  async exitPrimary() {
    if (this.status().active || this.stopping) return { ...this.status(), stage: "wechat_switch_busy" };
    this.stage = "exiting_primary";
    this.exiting = this.supervisor.call("wechat.exit_primary", {}, 25e3).then((result) => {
      this.stage = result.stage;
    }).catch(() => {
      this.stage = "primary_exit_failed";
    }).finally(() => {
      this.exiting = void 0;
    });
    await this.exiting;
    return this.status();
  }
  async create(p, onStart) {
    if (!this.status().enabled || this.active || this.exiting || this.stopping) {
      return { name: p.name, stage: "wechat_switch_busy", created: false, launched: false, windowReady: false };
    }
    const lease = this.active = { token: randomUUID(), name: p.name };
    onStart(lease);
    this.stage = "switching";
    try {
      const result = await this.supervisor.call(
        "wechat.switch_start",
        { name: p.name, exe: p.exe, token: lease.token, withShell: p.withShell, waitWindowMs: p.waitWindowMs },
        85e3
      );
      if (this.active === lease) {
        this.stage = result.wechatSwitch?.stage ?? result.stage;
        if (!result.wechatSwitch?.active) this.active = void 0;
      }
      return result;
    } catch (error) {
      await this.finish(lease);
      throw error;
    }
  }
  async finish(lease) {
    if (lease !== this.active) return;
    return lease.ending ??= (async () => {
      this.stage = "finishing";
      try {
        const result = await this.supervisor.call(
          "wechat.switch_finish",
          { name: lease.name, token: lease.token },
          6e4
        );
        this.stage = result.stage;
        return result;
      } catch {
        this.stage = "virtual_exit_unconfirmed";
        return { stage: this.stage, virtualExited: false };
      } finally {
        if (this.active === lease) this.active = void 0;
      }
    })();
  }
  async stop() {
    this.stopping = true;
    await this.exiting;
    if (this.active) await this.finish(this.active);
  }
};
function registerWechatSettings(ctx, switching) {
  ctx.inject?.(["connection"], (child) => {
    const service = child.connection;
    const path2 = "/api/dsh-vdesktop/wechat-switch";
    const respond = async (method, type, body) => {
      if (method === "GET") return { code: 200, value: switching.status() };
      if (method !== "POST" || !/^application\/json(?:;|$)/i.test(type)) return { code: 415 };
      try {
        let raw = "";
        for await (const chunk of body) {
          raw += Buffer.from(chunk).toString();
          if (raw.length > 256) return { code: 413 };
        }
        const input = JSON.parse(raw);
        if (!input || Object.keys(input).length !== 1) return { code: 400 };
        if (input.action === "exitPrimary") return { code: 200, value: await switching.exitPrimary() };
        if (typeof input?.enabled !== "boolean") return { code: 400 };
        return { code: 200, value: switching.set(input.enabled) };
      } catch {
        return { code: 400 };
      }
    };
    const headers = { "content-type": "application/json", "cache-control": "no-store" };
    if (!service.requestRejection && service.fetch?.register) {
      service.fetch.register({
        path: path2,
        methods: ["GET", "POST"],
        requestBody: "streaming",
        async fetch(request) {
          const result = await respond(request.method, request.headers.get("content-type") ?? "", request.body);
          return new Response(JSON.stringify(result.value ?? {}), { status: result.code, headers });
        }
      });
    } else {
      child.inject(["webServer"], (web) => {
        web.effect(() => web.webServer.register({
          kind: "exact",
          path: path2,
          auth: "required",
          async handler(req, res, peer) {
            const legacy = typeof service.requestRejection === "function";
            if (legacy && service.requestRejection(req) !== void 0) {
              res.writeHead(403).end();
              return;
            }
            const principal = legacy ? service.admit?.(req)?.peer?.principal : peer?.principal;
            if (principal?.kind !== "owner") {
              res.writeHead(403).end();
              return;
            }
            const result = await respond(req.method, req.headers?.["content-type"] ?? "", req);
            res.writeHead(result.code, headers);
            res.end(JSON.stringify(result.value ?? {}));
          }
        }), "dsh-vdesktop: wechat switch");
      });
    }
  });
}

// src/index.ts
var name = "dsh-vdesktop";
var inject = ["tools"];
function apply(ctx, raw = {}) {
  const cfg = { ...defaultConfig, ...raw };
  const supervisor = new SidecarSupervisor(cfg);
  const switching = new WechatSwitch(supervisor);
  registerWechatSettings(ctx, switching);
  registerTools({ ctx, supervisor, switching });
  attachModelGuard(ctx);
  void sweepOnBoot(supervisor);
  const frameReady = FrameServer.start({
    supervisor,
    cfg,
    log: (m) => ctx.logger?.info?.(m)
  }).then((f) => {
    ctx.logger?.info?.(`[dsh-vdesktop] frame data plane ready: 127.0.0.1:${f.port}`);
    return f;
  }).catch((e) => {
    ctx.logger?.error?.(`[dsh-vdesktop] frame data plane unavailable: ${String(e)}`);
  });
  ctx.effect(() => async () => {
    const frame = await frameReady;
    await switching.stop();
    await Promise.all([frame?.close(), supervisor.shutdown()]);
  });
  ctx.logger?.info?.(
    `[dsh-vdesktop] provider=vdesktop sidecar=${cfg.sidecarPath} guidance=${GUIDANCE.length}B`
  );
}
var src_default = Object.assign(apply, { inject });
export {
  apply,
  src_default as default,
  inject,
  name
};
//# sourceMappingURL=index.js.map
