"use strict";
(() => {
  var __defProp = Object.defineProperty;
  var __defNormalProp = (obj, key, value) => key in obj ? __defProp(obj, key, { enumerable: true, configurable: true, writable: true, value }) : obj[key] = value;
  var __publicField = (obj, key, value) => __defNormalProp(obj, typeof key !== "symbol" ? key + "" : key, value);

  // src/client/VDesktopPanel.ts
  var SCALE_MODES = ["contain", "cover", "original"];
  var VDesktopPanel = class {
    constructor(root, opts) {
      __publicField(this, "root");
      __publicField(this, "desktop");
      __publicField(this, "frameUrl");
      __publicField(this, "inputUrl");
      __publicField(this, "scaleMode");
      __publicField(this, "pollMinMs");
      __publicField(this, "onDesktopClosed");
      __publicField(this, "running", false);
      __publicField(this, "currentBitmap", null);
      __publicField(this, "frameW", 0);
      __publicField(this, "frameH", 0);
      __publicField(this, "srcW", 0);
      __publicField(this, "srcH", 0);
      __publicField(this, "_resizeTimer", null);
      __publicField(this, "_inFlight", false);
      __publicField(this, "_unavailable", false);
      __publicField(this, "modeBar");
      __publicField(this, "container");
      __publicField(this, "canvas");
      __publicField(this, "ctx");
      __publicField(this, "_ro");
      __publicField(this, "zoom", 1);
      __publicField(this, "panX", 0);
      __publicField(this, "panY", 0);
      __publicField(this, "zoomLabel");
      __publicField(this, "events", new AbortController());
      __publicField(this, "clickSequence", 0);
      __publicField(this, "dragged", false);
      __publicField(this, "inputEl", null);
      __publicField(this, "lastInputStatusTs", 0);
      // b1（大脑 50bee53c19f6 段 A）：双槽状态 + 画面滞后灰点 + 追加模式
      __publicField(this, "statusFrameEl", null);
      __publicField(this, "statusInputEl", null);
      __publicField(this, "lagDotEl", null);
      __publicField(this, "lastOkFrameTs", 0);
      // M5a: cursor overlay
      __publicField(this, "cursorX", -1);
      __publicField(this, "startMenuEl", null);
      __publicField(this, "cursorY", -1);
      __publicField(this, "cursorVisible", false);
      __publicField(this, "appendMode", true);
      // M7（用户裁决）：完整 Windows 桌面帧（壁纸+任务栏+窗口），默认开；
      // 关闭 = 旧行为（黑底+仅应用窗口，channel=printwindow）
      __publicField(this, "fullDesktop", true);
      __publicField(this, "channelBtn", null);
      __publicField(this, "lagTimer", null);
      // b2（大脑 b1 收口裁决 #7）：dpr 变化（浏览器缩放/跨 DPI）matchMedia 监听
      __publicField(this, "dprMediaQuery", null);
      __publicField(this, "dprListener", null);
      this.root = root;
      this.desktop = opts.desktop;
      this.frameUrl = opts.frameUrl || "/vdesk/frame";
      this.inputUrl = opts.inputUrl || "/vdesk/input";
      this.scaleMode = opts.scaleMode || "contain";
      this.pollMinMs = opts.pollMinMs || 200;
      this.onDesktopClosed = opts.onDesktopClosed;
      this._build();
      this._buildStatusPills();
      this._buildInputBar();
      this._installStartMenuKeys();
      this._watchDpr();
    }
    _build() {
      this.root.innerHTML = "";
      Object.assign(this.root.style, {
        display: "flex",
        flexDirection: "column",
        minWidth: "0",
        minHeight: "0"
      });
      const bar = document.createElement("div");
      Object.assign(bar.style, {
        display: "flex",
        gap: "6px",
        padding: "5px 8px",
        flexWrap: "wrap",
        alignItems: "center",
        borderBottom: "1px solid #333",
        background: "#1b1b1b",
        color: "#ddd",
        font: "12px/1.4 system-ui"
      });
      const mk = (label, val) => {
        const b = document.createElement("button");
        b.textContent = label;
        b.dataset.mode = val;
        Object.assign(b.style, {
          padding: "2px 8px",
          background: "#333",
          color: "#eee",
          border: "1px solid #444",
          borderRadius: "3px",
          cursor: "pointer"
        });
        b.onclick = () => {
          this.setScaleMode(val);
        };
        return b;
      };
      bar.appendChild(mk("\u9002\u5E94\u7A97\u53E3", "contain"));
      bar.appendChild(mk("\u586B\u6EE1", "cover"));
      bar.appendChild(mk("\u539F\u59CB\u5C3A\u5BF8", "original"));
      const action = (label, title, run) => {
        const button = mk(label, "");
        delete button.dataset.mode;
        button.type = "button";
        button.title = title;
        button.setAttribute("aria-label", title);
        button.onclick = run;
        return button;
      };
      this.zoomLabel = document.createElement("span");
      this.zoomLabel.style.cssText = "min-width:42px;text-align:center;font-variant-numeric:tabular-nums";
      this.zoomLabel.textContent = "100%";
      bar.append(
        action("\u2212", "\u7F29\u5C0F\u753B\u9762", () => this._zoomBy(0.8)),
        this.zoomLabel,
        action("+", "\u653E\u5927\u753B\u9762", () => this._zoomBy(1.25)),
        action("\u5F00\u59CB", "\u865A\u62DF\u684C\u9762\u5F00\u59CB\u83DC\u5355", () => this._toggleStartMenu())
      );
      {
        const cb = document.createElement("button");
        cb.textContent = "\u5B8C\u6574\u684C\u9762";
        Object.assign(cb.style, {
          padding: "2px 8px",
          background: "#4a7",
          color: "#111",
          border: "1px solid #4a7",
          borderRadius: "3px",
          cursor: "pointer",
          marginLeft: "auto"
        });
        cb.onclick = () => {
          this.fullDesktop = !this.fullDesktop;
          cb.style.background = this.fullDesktop ? "#4a7" : "#333";
          cb.style.color = this.fullDesktop ? "#111" : "#eee";
          cb.textContent = this.fullDesktop ? "\u5B8C\u6574\u684C\u9762" : "\u4EC5\u7A97\u53E3";
          void this._fetchOne();
        };
        this.channelBtn = cb;
        bar.appendChild(cb);
      }
      this.modeBar = bar;
      this.container = document.createElement("div");
      Object.assign(this.container.style, {
        flex: "1 1 auto",
        position: "relative",
        overflow: "hidden",
        background: "#000"
      });
      this.canvas = document.createElement("canvas");
      Object.assign(this.canvas.style, {
        position: "absolute",
        left: "0",
        top: "0",
        width: "100%",
        height: "100%",
        display: "block",
        cursor: "crosshair"
      });
      this.container.appendChild(this.canvas);
      this.startMenuEl = document.createElement("div");
      this.startMenuEl.id = "vdesk-start-menu";
      Object.assign(this.startMenuEl.style, {
        display: "none",
        position: "absolute",
        left: "8px",
        bottom: "8px",
        maxHeight: "90%",
        overflowY: "auto",
        minWidth: "200px",
        background: "#202020",
        color: "#eee",
        border: "1px solid #444",
        borderRadius: "6px",
        boxShadow: "0 6px 24px rgba(0,0,0,0.55)",
        padding: "6px",
        font: "12px/1.4 system-ui",
        zIndex: "20"
      });
      this.container.appendChild(this.startMenuEl);
      this._buildStartMenuContent();
      this.ctx = this.canvas.getContext("2d");
      this.root.appendChild(bar);
      this.root.appendChild(this.container);
      this._ro = new ResizeObserver(() => {
        if (this._resizeTimer) clearTimeout(this._resizeTimer);
        this._resizeTimer = setTimeout(() => this._redrawCurrent(), 100);
      });
      this._ro.observe(this.container);
      this._installPan();
      this.canvas.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        e.stopPropagation();
        void this._onClick(e);
      });
      this.canvas.addEventListener("click", (e) => {
        if (this.dragged) return;
        e.stopPropagation();
        this._onClick(e);
      });
      this._refreshModeButtons();
    }
    _refreshModeButtons() {
      for (const b of Array.from(this.modeBar.querySelectorAll("button[data-mode]"))) {
        b.style.background = b.dataset.mode === this.scaleMode ? "#4a7" : "#333";
      }
    }
    setScaleMode(mode) {
      if (!SCALE_MODES.includes(mode)) return;
      this.zoom = 1;
      this.panX = this.panY = 0;
      this.zoomLabel.textContent = "100%";
      this.scaleMode = mode;
      this._refreshModeButtons();
      this._redrawCurrent();
    }
    _buildStatusPills() {
      const wrap = document.createElement("div");
      wrap.style.cssText = [
        "display:flex",
        "flex-wrap:wrap",
        "max-width:100%",
        "overflow-wrap:anywhere",
        "align-items:center",
        "gap:8px",
        "font:12px system-ui,sans-serif",
        "margin-left:auto"
      ].join(";");
      const dot = document.createElement("span");
      dot.style.cssText = [
        "display:inline-block",
        "width:8px",
        "height:8px",
        "border-radius:50%",
        "background:#666",
        "flex:0 0 auto"
      ].join(";");
      dot.title = "\u753B\u9762\u72B6\u6001";
      const frameEl = document.createElement("span");
      frameEl.textContent = "\u5E27 --";
      frameEl.style.cssText = "color:#8a8a8a;flex:0 0 auto;";
      const inputEl = document.createElement("span");
      inputEl.textContent = "";
      inputEl.style.cssText = "color:#7bbf7b;min-width:0;";
      wrap.appendChild(dot);
      wrap.appendChild(frameEl);
      wrap.appendChild(inputEl);
      this.modeBar.appendChild(wrap);
      this.lagDotEl = dot;
      this.statusFrameEl = frameEl;
      this.statusInputEl = inputEl;
      this.lagTimer = window.setInterval(() => this._updateLagDot(), 1e3);
    }
    _updateLagDot() {
      if (!this.lagDotEl) return;
      const age = Date.now() - this.lastOkFrameTs;
      if (age < 5e3 && this.lastOkFrameTs > 0) {
        this.lagDotEl.style.background = "#4caf50";
        this.lagDotEl.title = "\u753B\u9762\u5B9E\u65F6";
      } else {
        this.lagDotEl.style.background = "#666";
        this.lagDotEl.title = "\u753B\u9762\u53EF\u80FD\u6EDE\u540E\uFF08DWM \u51BB\u7ED3\u9650\u5236\uFF09";
      }
    }
    start() {
      if (this.running) return;
      this.running = true;
      void this._loop();
    }
    stop() {
      this.running = false;
    }
    destroy() {
      this.stop();
      this.events.abort();
      if (this._ro) this._ro.disconnect();
      if (this._resizeTimer) clearTimeout(this._resizeTimer);
      if (this.lagTimer !== null) {
        window.clearInterval(this.lagTimer);
        this.lagTimer = null;
      }
      if (this.dprMediaQuery && this.dprListener) {
        this.dprMediaQuery.removeEventListener("change", this.dprListener);
        this.dprMediaQuery = null;
        this.dprListener = null;
      }
      if (this.currentBitmap && this.currentBitmap.close) this.currentBitmap.close();
      this.currentBitmap = null;
      this.root.innerHTML = "";
    }
    async _loop() {
      while (this.running) {
        const t0 = performance.now();
        await this._fetchOne();
        const dt = performance.now() - t0;
        const wait = Math.max(0, this.pollMinMs - dt);
        await new Promise((r) => setTimeout(r, wait));
      }
    }
    async _fetchOne() {
      if (this._inFlight) return;
      this._inFlight = true;
      try {
        const url = this.frameUrl + "?desktop=" + encodeURIComponent(this.desktop) + "&edge=" + (this.zoom > 1 || this.scaleMode !== "contain" ? 3840 : Math.ceil(Math.max(this.container.clientWidth, this.container.clientHeight) * window.devicePixelRatio / 320) * 320) + "&channel=" + (this.fullDesktop ? "desktop" : "printwindow") + "&t=" + Date.now();
        const resp = await fetch(url, { cache: "no-store", signal: this.events.signal });
        if (!this.running) return;
        if (resp.status === 204) {
          this._unavailable = true;
          this._markUnavailable();
          if (this.statusFrameEl) this.statusFrameEl.textContent = "204 \u89C6\u89C9\u4E0D\u53EF\u7528";
          return;
        }
        if (!resp.ok) {
          if (this.statusFrameEl) this.statusFrameEl.textContent = `\u5E27\u9519\u8BEF HTTP ${resp.status}`;
          this._markUnavailable();
          return;
        }
        const bmp = await createImageBitmap(await resp.blob());
        if (!this.running) {
          bmp.close();
          return;
        }
        this.frameW = bmp.width;
        this.frameH = bmp.height;
        this.srcW = Number(resp.headers.get("X-Source-Width")) || bmp.width;
        this.srcH = Number(resp.headers.get("X-Source-Height")) || bmp.height;
        this.cursorX = Number(resp.headers.get("X-Cursor-X"));
        this.cursorY = Number(resp.headers.get("X-Cursor-Y"));
        this.cursorVisible = resp.headers.get("X-Cursor-Visible") === "1";
        if (this.currentBitmap && this.currentBitmap.close) {
          this.currentBitmap.close();
        }
        this.currentBitmap = bmp;
        this._unavailable = false;
        if (this.statusFrameEl) this.statusFrameEl.textContent = `\u5E27 OK ${this.frameW}x${this.frameH}`;
        this.lastOkFrameTs = Date.now();
        this.draw();
      } catch (e) {
        if (!this.running) return;
        this._markUnavailable();
        if (this.statusFrameEl) this.statusFrameEl.textContent = `\u5E27\u9519\u8BEF\uFF08\u7F51\u7EDC\uFF09${e instanceof Error ? e.message.slice(0, 40) : ""}`;
      } finally {
        this._inFlight = false;
      }
    }
    /**
     * canvas backing store 同步（大脑 def7b21d60b0 根因修复 H4）：
     * canvas 默认 backing store 为 300x150，若从不按显示尺寸设置，CSS
     * 100%x100% 会把 300x150 拉伸到整个舞台，按 clientWidth 计算的目标
     * 矩形落到越界区域被裁 → 整片黑 + 左上角小残影。凡绘制/覆盖层之前
     * 必须先同步 backing store = container 显示尺寸 × dpr。
     */
    syncCanvasBackingSize() {
      const dpr = window.devicePixelRatio || 1;
      const cw = this.container.clientWidth | 0;
      const ch = this.container.clientHeight | 0;
      if (cw <= 0 || ch <= 0) return;
      const w = Math.max(1, Math.round(cw * dpr));
      const h = Math.max(1, Math.round(ch * dpr));
      if (this.canvas.width !== w) this.canvas.width = w;
      if (this.canvas.height !== h) this.canvas.height = h;
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    // b2（大脑 b1 收口裁决 #7）：浏览器缩放/跨 DPI 切换时 devicePixelRatio 变化
    // 不触发 ResizeObserver；用 matchMedia('(resolution: Xdppx)') 监听，
    // 变化时重新注册新 dpr 的监听（旧 mq 只在变化时 fire 一次），
    // 并立即同步 backing store + 重绘当前帧。
    _watchDpr() {
      const setup = () => {
        const dpr = window.devicePixelRatio || 1;
        const mq = window.matchMedia(`(resolution: ${dpr}dppx)`);
        const onchange = () => {
          if (this.dprMediaQuery && this.dprListener) {
            this.dprMediaQuery.removeEventListener("change", this.dprListener);
          }
          this.syncCanvasBackingSize();
          this._redrawCurrent();
          setup();
        };
        this.dprMediaQuery = mq;
        this.dprListener = onchange;
        mq.addEventListener("change", onchange);
      };
      setup();
    }
    _markUnavailable() {
      this._unavailable = true;
      this.currentBitmap?.close();
      this.currentBitmap = null;
      const c = this.canvas;
      const ctx = this.ctx;
      this.syncCanvasBackingSize();
      const dpr = window.devicePixelRatio || 1;
      const Wc = c.width / dpr;
      const Hc = c.height / dpr;
      ctx.fillStyle = "#111";
      ctx.fillRect(0, 0, Wc, Hc);
      ctx.fillStyle = "#888";
      ctx.font = "14px system-ui";
      ctx.fillText("\u4F1A\u8BDD\u89C6\u89C9\u4E0D\u53EF\u7528\uFF08DWM/\u684C\u9762\u51BB\u7ED3\uFF09", 12, 24);
    }
    _redrawCurrent() {
      if (this.currentBitmap) this._draw();
      else if (this._unavailable) this._markUnavailable();
    }
    _computeScaleOffset(Wc, Hc) {
      const Wd = this.frameW || 1;
      const Hd = this.frameH || 1;
      const base = this.scaleMode === "original" ? this.srcW / Wd : (this.scaleMode === "cover" ? Math.max : Math.min)(Wc / Wd, Hc / Hd);
      const scale = base * this.zoom;
      const dx = (Wc - Wd * scale) / 2;
      const dy = (Hc - Hd * scale) / 2;
      const limit = (v, margin) => margin >= 0 ? 0 : Math.max(margin, Math.min(-margin, v));
      this.panX = limit(this.panX, dx);
      this.panY = limit(this.panY, dy);
      this.canvas.style.cursor = dx < -1 || dy < -1 ? "grab" : "crosshair";
      return { scale, ox: dx + this.panX, oy: dy + this.panY };
    }
    _zoomBy(factor) {
      const next = Math.max(1, Math.min(4, this.zoom * factor));
      this.panX *= next / this.zoom;
      this.panY *= next / this.zoom;
      this.zoom = next;
      this.zoomLabel.textContent = Math.round(next * 100) + "%";
      this._redrawCurrent();
    }
    _installPan() {
      const canvas = this.canvas;
      canvas.style.touchAction = "none";
      canvas.title = "\u5355\u51FB\u64CD\u4F5C\u684C\u9762\uFF0C\u653E\u5927\u540E\u53EF\u62D6\u52A8\u753B\u9762";
      let drag;
      canvas.addEventListener("pointerdown", (e) => {
        if (!e.isPrimary || e.button !== 0) return;
        this.dragged = false;
        drag = { id: e.pointerId, x: e.clientX, y: e.clientY, left: this.panX, top: this.panY };
        canvas.setPointerCapture(e.pointerId);
      });
      canvas.addEventListener("pointermove", (e) => {
        if (drag?.id !== e.pointerId) return;
        const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (!this.dragged && Math.hypot(dx, dy) < 5) return;
        this.dragged = true;
        this.panX = drag.left + dx;
        this.panY = drag.top + dy;
        this._redrawCurrent();
      });
      canvas.addEventListener("lostpointercapture", () => {
        drag = void 0;
      });
    }
    draw() {
      this._draw();
    }
    _draw() {
      this.syncCanvasBackingSize();
      const bmp = this.currentBitmap;
      if (!bmp) return;
      const dpr = window.devicePixelRatio || 1;
      const c = this.canvas;
      const ctx = this.ctx;
      const Wc = c.width / dpr;
      const Hc = c.height / dpr;
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, Wc, Hc);
      const { scale, ox, oy } = this._computeScaleOffset(Wc, Hc);
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(bmp, ox, oy, this.frameW * scale, this.frameH * scale);
      this._drawCursor(ctx, scale, ox, oy);
    }
    _drawCursor(ctx, scale, ox, oy) {
      if (!this.cursorVisible || this.cursorX < 0 || this.cursorY < 0) return;
      if (this.srcW <= 0 || this.srcH <= 0 || this.frameW <= 0 || this.frameH <= 0) return;
      const px = this.cursorX * this.frameW / this.srcW * scale + ox;
      const py = this.cursorY * this.frameH / this.srcH * scale + oy;
      ctx.save();
      ctx.shadowColor = "rgba(255,120,0,0.95)";
      ctx.shadowBlur = 14;
      ctx.beginPath();
      ctx.arc(px, py, 10, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(255,180,40,0.95)";
      ctx.lineWidth = 3;
      ctx.stroke();
      ctx.shadowBlur = 0;
      ctx.strokeStyle = "rgba(255,255,255,0.95)";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(px - 14, py);
      ctx.lineTo(px + 14, py);
      ctx.moveTo(px, py - 14);
      ctx.lineTo(px, py + 14);
      ctx.stroke();
      ctx.fillStyle = "rgba(255,80,20,0.95)";
      ctx.beginPath();
      ctx.arc(px, py, 4, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
    _toggleStartMenu() {
      if (!this.startMenuEl) return;
      if (this.startMenuEl.style.display === "block") {
        this._hideStartMenu();
      } else {
        this.startMenuEl.style.display = "block";
        void this._refreshProcessList();
      }
    }
    _hideStartMenu() {
      if (this.startMenuEl) this.startMenuEl.style.display = "none";
    }
    _buildStartMenuContent() {
      const el = this.startMenuEl;
      if (!el) return;
      el.innerHTML = "";
      const mk = (label, onClick) => {
        const b = document.createElement("div");
        b.textContent = label;
        Object.assign(b.style, { padding: "6px 10px", cursor: "pointer", borderRadius: "3px" });
        b.onmouseenter = () => {
          b.style.background = "#2f5f9f";
        };
        b.onmouseleave = () => {
          b.style.background = "";
        };
        b.onclick = (ev) => {
          ev.stopPropagation();
          onClick();
        };
        return b;
      };
      const header = (t) => {
        const h = document.createElement("div");
        h.textContent = t;
        Object.assign(h.style, { padding: "4px 10px", color: "#888", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.5px" });
        return h;
      };
      el.appendChild(header("\u8FD0\u884C\u4E2D\u7A0B\u5E8F"));
      const list = document.createElement("div");
      list.id = "vdesk-start-menu-procs";
      list.textContent = "\uFF08\u52A0\u8F7D\u4E2D\u2026\uFF09";
      Object.assign(list.style, { padding: "4px 10px", color: "#aaa", fontSize: "11px" });
      el.appendChild(list);
      el.appendChild(header("\u5E38\u7528\u7A0B\u5E8F"));
      el.appendChild(mk("\u8BB0\u4E8B\u672C", () => void this._menuAction("launch", { exe: "C:\\Windows\\System32\\notepad.exe" })));
      el.appendChild(mk("\u8D44\u6E90\u7BA1\u7406\u5668", () => void this._menuAction("launch", { exe: "C:\\Windows\\explorer.exe" })));
      el.appendChild(mk("\u547D\u4EE4\u63D0\u793A\u7B26", () => void this._menuAction("launch", { exe: "C:\\Windows\\System32\\cmd.exe" })));
      el.appendChild(header("\u64CD\u4F5C"));
      el.appendChild(mk("\u5173\u95ED\u6B64\u865A\u62DF\u684C\u9762", () => this._closeDesktop()));
    }
    async _refreshProcessList() {
      const el = this.startMenuEl;
      if (!el) return;
      const listEl = el.querySelector("#vdesk-start-menu-procs");
      if (!listEl) return;
      listEl.textContent = "\uFF08\u52A0\u8F7D\u4E2D\u2026\uFF09";
      try {
        const url = this.frameUrl.replace("/vdesk/frame", "/vdesk/processes");
        const r = await fetch(url + "?desktop=" + encodeURIComponent(this.desktop) + "&t=" + Date.now(), { cache: "no-store" });
        if (!r.ok) {
          listEl.textContent = "\uFF08HTTP " + r.status + "\uFF09";
          return;
        }
        const j = await r.json();
        const procs = Array.isArray(j.processes) ? j.processes : [];
        listEl.innerHTML = "";
        for (const pid of j.wechatPids ?? []) {
          const button = document.createElement("button");
          button.textContent = "\u9000\u51FA\u5FAE\u4FE1 \xB7 PID " + pid;
          button.title = "\u901A\u8FC7\u6258\u76D8\u6216\u4E3B\u83DC\u5355\u6B63\u5E38\u9000\u51FA\u5FAE\u4FE1\uFF0C\u4E0D\u9000\u51FA\u767B\u5F55";
          Object.assign(button.style, {
            display: "block",
            width: "100%",
            padding: "6px",
            marginBottom: "4px",
            color: "#baf0d2",
            background: "#214136",
            border: "1px solid #38624a",
            borderRadius: "4px",
            cursor: "pointer"
          });
          button.onclick = async (ev) => {
            ev.stopPropagation();
            if (button.disabled) return;
            button.disabled = true;
            button.textContent = "\u6B63\u5728\u786E\u8BA4\u5FAE\u4FE1\u9000\u51FA\u2026";
            try {
              await this._menuAction("wechat_exit", { pid });
            } finally {
              button.disabled = false;
              button.textContent = "\u9000\u51FA\u5FAE\u4FE1 \xB7 PID " + pid;
            }
          };
          listEl.appendChild(button);
        }
        if (!procs.length && !listEl.childElementCount) {
          listEl.textContent = "\uFF08\u65E0\uFF09";
          return;
        }
        for (const p of procs) {
          const item = document.createElement("div");
          Object.assign(item.style, { padding: "6px 10px", cursor: "pointer", borderRadius: "3px", display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" });
          const label = document.createElement("span");
          const _cnMap = { CabinetWClass: "\u8D44\u6E90\u7BA1\u7406\u5668" };
          const _disp = p.title || _cnMap[p.class || ""] || p.class || "(\u65E0\u6807\u9898)";
          label.textContent = _disp + (p.iconic ? " [\u6700\u5C0F\u5316]" : "");
          label.style.flex = "1";
          label.style.overflow = "hidden";
          label.style.textOverflow = "ellipsis";
          label.style.whiteSpace = "nowrap";
          const xbtn = document.createElement("span");
          xbtn.textContent = "\xD7";
          Object.assign(xbtn.style, { padding: "2px 6px", borderRadius: "3px", color: "#ccc", fontWeight: "bold", cursor: "pointer" });
          xbtn.onmouseenter = () => {
            xbtn.style.background = "#a33";
            xbtn.style.color = "#fff";
          };
          xbtn.onmouseleave = () => {
            xbtn.style.background = "";
            xbtn.style.color = "#ccc";
          };
          xbtn.onclick = (ev) => {
            ev.stopPropagation();
            if (xbtn._busy) return;
            xbtn._busy = true;
            xbtn.style.opacity = "0.4";
            window.setTimeout(() => {
              xbtn._busy = false;
              xbtn.style.opacity = "";
            }, 400);
            void this._menuAction("close_window", { hwnd: p.hwnd });
          };
          item.appendChild(label);
          item.appendChild(xbtn);
          item.onmouseenter = () => {
            item.style.background = "#2f5f9f";
          };
          item.onmouseleave = () => {
            item.style.background = "";
          };
          item.onclick = (ev) => {
            ev.stopPropagation();
            void this._menuAction("activate", { hwnd: p.hwnd });
          };
          listEl.appendChild(item);
        }
      } catch (e) {
        listEl.textContent = "\uFF08\u9519\u8BEF " + String(e).slice(0, 40) + "\uFF09";
      }
    }
    async _menuAction(action, params) {
      const status = this.statusInputEl;
      if (!status) return;
      ++this.clickSequence;
      status.textContent = "\u5904\u7406\u4E2D\u2026";
      try {
        const response = await fetch(this.frameUrl.replace("/vdesk/frame", "/vdesk/" + action), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ desktop: this.desktop, ...params }),
          signal: AbortSignal.timeout(action === "wechat_exit" ? 27e3 : 1e4)
        });
        const result = await response.json();
        if (action === "wechat_exit" && result.exited !== true) {
          const menuReasons = {
            disabled: "\u9000\u51FA\u9879\u5F53\u524D\u4E0D\u53EF\u7528",
            ambiguous: "\u6709\u591A\u4E2A\u9000\u51FA\u9009\u9879\uFF0C\u5DF2\u505C\u6B62",
            label_missing: "\u672A\u8BFB\u5230\u5B8C\u6574\u7684\u300C\u9000\u51FA\u5FAE\u4FE1\u300D",
            label_incomplete: "\u9000\u51FA\u9879\u6587\u5B57\u4E0D\u5B8C\u6574\uFF0C\u5DF2\u505C\u6B62",
            context_missing: "\u65E0\u6CD5\u786E\u8BA4\u8FD9\u662F\u5FAE\u4FE1\u83DC\u5355",
            conflicting_text: "\u83DC\u5355\u6587\u5B57\u8BC6\u522B\u7ED3\u679C\u4E0D\u4E00\u81F4",
            frame_changed: "\u5FAE\u4FE1\u83DC\u5355\u53D1\u751F\u53D8\u5316\uFF0C\u8BF7\u91CD\u65B0\u68C0\u67E5",
            ocr_unavailable: "\u672C\u673A\u6587\u5B57\u8BC6\u522B\u4E0D\u53EF\u7528\uFF0C\u8BF7\u68C0\u67E5 Windows \u8BED\u8A00\u5305",
            main_menu_unavailable: "\u8BF7\u8FD8\u539F\u865A\u62DF\u5FAE\u4FE1\u4E3B\u7A97\u53E3\u540E\u91CD\u8BD5"
          };
          const reasons = {
            confirmation_required: "\u8BF7\u6838\u5BF9\u5FAE\u4FE1\u5F39\u7A97",
            still_running: "\u5FAE\u4FE1\u4ECD\u5728\u8FD0\u884C",
            menu_not_opened: result.mainMenu === "not_visible" ? "\u8BF7\u5728\u865A\u62DF\u684C\u9762\u8FD8\u539F\u5FAE\u4FE1\u4E3B\u7A97\u53E3\u540E\u91CD\u8BD5" : "\u672A\u6253\u5F00\u5FAE\u4FE1\u83DC\u5355\uFF0C\u8BF7\u5728\u5FAE\u4FE1\u4E3B\u7A97\u53E3\u5DE6\u4E0B\u89D2\u7684\u83DC\u5355\u4E2D\u9009\u62E9\u300C\u9000\u51FA\u5FAE\u4FE1\u300D",
            unexpected_popup: "\u51FA\u73B0\u5176\u4ED6\u5FAE\u4FE1\u7A97\u53E3\uFF0C\u8BF7\u6838\u5BF9\u5F39\u7A97\u540E\u91CD\u8BD5",
            tray_post_failed: "\u5FAE\u4FE1\u6258\u76D8\u672A\u63A5\u6536\u53F3\u952E\u8BF7\u6C42\uFF0C\u8BF7\u68C0\u67E5\u5FAE\u4FE1\u7A97\u53E3",
            exit_item_not_verified: menuReasons[result.menuReason] ?? "\u672A\u8BC6\u522B\u5230\u5B89\u5168\u7684\u9000\u51FA\u9009\u9879",
            tray_missing_or_ambiguous: "\u65E0\u6CD5\u786E\u5B9A\u5FAE\u4FE1\u6258\u76D8\u56FE\u6807",
            tray_missing: "\u672A\u627E\u5230\u5FAE\u4FE1\u6258\u76D8\u56FE\u6807\u6216\u53EF\u7528\u7684\u4E3B\u83DC\u5355",
            tray_ambiguous: "\u627E\u5230\u591A\u4E2A\u5FAE\u4FE1\u6258\u76D8\u56FE\u6807\uFF0C\u672A\u6267\u884C\u9000\u51FA",
            wrong_desktop: "\u6B64\u865A\u62DF\u684C\u9762\u6CA1\u6709\u5BF9\u5E94\u7684\u5FAE\u4FE1\u7A97\u53E3",
            instance_changed: "\u5FAE\u4FE1\u8FDB\u7A0B\u6216\u684C\u9762\u5DF2\u53D8\u5316\uFF0C\u8BF7\u91CD\u65B0\u68C0\u67E5",
            unsafe_desktop: "\u65E0\u6CD5\u6392\u9664\u4E3B\u684C\u9762\u5FAE\u4FE1\uFF0C\u5DF2\u505C\u6B62\u64CD\u4F5C",
            menu_changed: "\u5FAE\u4FE1\u83DC\u5355\u5DF2\u53D8\u5316\uFF0C\u8BF7\u91CD\u65B0\u68C0\u67E5"
          };
          this._hideStartMenu();
          throw new Error(reasons[result.stage] ?? "\u5FAE\u4FE1\u9000\u51FA\u672A\u786E\u8BA4 \xB7 " + (result.stage || response.status));
        }
        if (!response.ok || result.ok === false || result.error || result.posted === false) {
          throw new Error(result.error?.message || result.error || "\u7A97\u53E3\u672A\u63A5\u6536\u64CD\u4F5C");
        }
        status.style.color = "#9ad9b2";
        if (action === "launch") {
          status.textContent = result.windowReady ? "\u5E94\u7528\u7A97\u53E3\u5DF2\u5C31\u7EEA" : "\u672A\u786E\u8BA4\u65B0\u7A97\u53E3 \xB7 " + (result.stage ?? "\u8BF7\u68C0\u67E5\u5DF2\u6709\u7A97\u53E3");
          if (!result.windowReady) status.style.color = "#f4c579";
        } else {
          status.textContent = action === "wechat_exit" ? "\u5FAE\u4FE1\u5DF2\u9000\u51FA" : "\u64CD\u4F5C\u5DF2\u53D1\u9001";
        }
        if (action === "close_window") {
          window.setTimeout(() => {
            if (this.running) void this._refreshProcessList();
          }, 400);
        } else {
          this._hideStartMenu();
        }
      } catch (error) {
        status.style.color = "#ff9685";
        status.textContent = "\u64CD\u4F5C\u5931\u8D25 \xB7 " + error.message.slice(0, 60);
      }
    }
    async _closeDesktop() {
      this._hideStartMenu();
      if (this.statusInputEl) this.statusInputEl.textContent = "\u6B63\u5728\u5173\u95ED\u865A\u62DF\u684C\u9762\u2026";
      try {
        const url = this.frameUrl.replace("/vdesk/frame", "/vdesk/close_desktop");
        const response = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ desktop: this.desktop }),
          signal: AbortSignal.timeout(25e3)
        });
        const result = await response.json();
        if (!response.ok || result.closed !== true) {
          throw new Error(result.errors?.join("; ") || result.error?.message || result.error || `\u5173\u95ED\u672A\u5B8C\u6210 (HTTP ${response.status})`);
        }
        this.stop();
        if (this.statusInputEl) this.statusInputEl.textContent = "\u865A\u62DF\u684C\u9762\u5DF2\u5173\u95ED";
        this.onDesktopClosed?.();
      } catch (error) {
        if (this.statusInputEl) this.statusInputEl.textContent = `\u5173\u95ED\u5931\u8D25\uFF1A${error.message}`;
      }
    }
    _installStartMenuKeys() {
      window.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && this.startMenuEl && this.startMenuEl.style.display !== "none") {
          this._hideStartMenu();
        }
      }, { signal: this.events.signal });
    }
    async _onClick(ev) {
      if (!this.currentBitmap || !this.running) return;
      const rect = this.canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const dpr = window.devicePixelRatio || 1;
      const w = this.canvas.width / dpr, h = this.canvas.height / dpr;
      const { scale, ox, oy } = this._computeScaleOffset(w, h);
      const x = ((ev.clientX - rect.left) * w / rect.width - ox) / scale;
      const y = ((ev.clientY - rect.top) * h / rect.height - oy) / scale;
      this._hideStartMenu();
      if (x < 0 || y < 0 || x >= this.frameW || y >= this.frameH) return;
      const sequence = ++this.clickSequence;
      const status = (text, failed = false) => {
        if (!this.statusInputEl || !this.running || sequence !== this.clickSequence) return;
        this.statusInputEl.textContent = text;
        this.statusInputEl.style.color = failed ? "#ff9685" : "#9ad9b2";
      };
      this.cursorX = x * this.srcW / this.frameW;
      this.cursorY = y * this.srcH / this.frameH;
      this.cursorVisible = true;
      this._redrawCurrent();
      status("\u6B63\u5728\u53D1\u9001\u70B9\u51FB\u2026");
      try {
        const response = await fetch(this.inputUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            desktop: this.desktop,
            kind: "click",
            x,
            y,
            frameWidth: this.frameW,
            frameHeight: this.frameH,
            srcWidth: this.srcW,
            srcHeight: this.srcH,
            button: ev.button === 2 ? "right" : "left"
          }),
          signal: AbortSignal.timeout(15e3)
        });
        const result = await response.json();
        if (!this.running || sequence !== this.clickSequence) return;
        if (!response.ok || !result.ok || result.action === "error") {
          const reason = result.error || result.detail;
          throw new Error(reason === "no target window" ? "\u6B64\u5904\u6CA1\u6709\u53EF\u64CD\u4F5C\u7684\u7A97\u53E3" : reason || (response.ok ? "\u7A97\u53E3\u672A\u63A5\u6536\u6D88\u606F" : "HTTP " + response.status));
        }
        if (result.action === "start" || result.action === "choose_window") {
          this._toggleStartMenu();
          status(result.action === "start" ? "" : "\u8BF7\u9009\u62E9\u8981\u5207\u6362\u7684\u7A97\u53E3");
          return;
        }
        status("\u70B9\u51FB\u5DF2\u53D1\u9001");
        void this._fetchOne();
      } catch (error) {
        status("\u70B9\u51FB\u5931\u8D25 \xB7 " + (error.name === "TimeoutError" ? "\u7B49\u5F85\u8D85\u65F6" : error.message.slice(0, 65)), true);
      }
    }
    _buildInputBar() {
      const bar = document.createElement("div");
      bar.style.cssText = [
        "display:flex",
        "gap:6px",
        "padding:6px 8px",
        "background:#1a1a1a",
        "border-top:1px solid #2a2a2a",
        "flex:0 0 auto"
      ].join(";");
      const input = document.createElement("input");
      input.type = "text";
      input.placeholder = "\u8F93\u5165\u5230\u865A\u62DF\u684C\u9762\uFF08Enter \u53D1\u9001\uFF09";
      input.style.cssText = [
        "flex:1 1 auto",
        "min-width:0",
        "background:#0f0f0f",
        "color:#e0e0e0",
        "border:1px solid #333",
        "border-radius:3px",
        "padding:4px 8px",
        "font:13px system-ui,sans-serif",
        "outline:none"
      ].join(";");
      const btn = document.createElement("button");
      btn.textContent = "\u53D1\u9001";
      btn.style.cssText = [
        "flex:0 0 auto",
        "background:#2a4d7a",
        "color:#fff",
        "border:none",
        "border-radius:3px",
        "padding:4px 12px",
        "cursor:pointer",
        "font:13px system-ui,sans-serif"
      ].join(";");
      const doSend = async () => {
        const text = input.value;
        if (!text) return;
        input.value = "";
        let payload = text;
        if (this.appendMode) {
          try {
            const rr = await fetch(this.inputUrl, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ desktop: this.desktop, kind: "read_text" })
            });
            const rj = await rr.json().catch(() => ({}));
            const oldText = rj && rj.ok && rj.source === "child_edit" && rj.text ? String(rj.text) : "";
            payload = oldText ? oldText + "\r\n" + text : text;
          } catch (_e) {
            payload = text;
          }
        }
        try {
          const r = await fetch(this.inputUrl, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              desktop: this.desktop,
              kind: "type",
              text: payload
            })
          });
          const j = await r.json().catch(() => ({}));
          if (!r.ok || !j.ok) {
            this.lastInputStatusTs = Date.now();
            if (this.statusInputEl) this.statusInputEl.textContent = `\u8F93\u5165\u5931\u8D25 HTTP ${r.status}`;
          } else {
            this.lastInputStatusTs = Date.now();
            if (this.statusInputEl) this.statusInputEl.textContent = `\u8F93\u5165 OK (${text.length} \u5B57\u7B26)`;
            window.setTimeout(() => {
              if (this.statusInputEl) this.statusInputEl.textContent = "";
            }, 3e3);
          }
        } catch (e) {
          this.lastInputStatusTs = Date.now();
          if (this.statusInputEl) this.statusInputEl.textContent = `\u8F93\u5165\u9519\u8BEF ${e.message}`;
        }
      };
      input.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Enter") {
          e.preventDefault();
          doSend();
        }
      });
      input.addEventListener("pointerdown", (e) => e.stopPropagation());
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        doSend();
      });
      bar.appendChild(input);
      bar.appendChild(btn);
      const cb = document.createElement("label");
      cb.style.cssText = [
        "display:flex",
        "align-items:center",
        "gap:4px",
        "color:#b0b0b0",
        "font:12px system-ui,sans-serif",
        "flex:0 0 auto",
        "cursor:pointer"
      ].join(";");
      const cbox = document.createElement("input");
      cbox.type = "checkbox";
      cbox.checked = true;
      cbox.style.cssText = "margin:0;cursor:pointer;";
      cbox.addEventListener("change", () => {
        this.appendMode = cbox.checked;
      });
      const cbl = document.createElement("span");
      cbl.textContent = "\u8FFD\u52A0";
      cb.appendChild(cbox);
      cb.appendChild(cbl);
      bar.insertBefore(cb, btn);
      this.root.appendChild(bar);
      this.inputEl = input;
    }
  };

  // src/client/launcher.ts
  var positionKey = "dsh-vdesktop.launcher-position";
  function attachLauncher(button, toggle) {
    let position = null;
    let drag = null;
    let moved = false;
    function place(point) {
      const { width, height } = button.getBoundingClientRect();
      const x = Math.max(0, Math.min(point.x, window.innerWidth - width));
      const y = Math.max(0, Math.min(point.y, window.innerHeight - height));
      const top = `max(${y}px, var(--dsh-frame-chrome-top, var(--dsh-windows-titlebar-height, 0px)))`;
      Object.assign(button.style, { left: x + "px", top, right: "auto", bottom: "auto" });
      position = { x, y };
    }
    try {
      const saved = JSON.parse(localStorage.getItem(positionKey) ?? "null");
      if (Number.isFinite(saved?.x) && Number.isFinite(saved?.y)) place(saved);
    } catch {
    }
    function onDown(event) {
      if (drag || !event.isPrimary || event.button !== 0) return;
      const rect = button.getBoundingClientRect();
      drag = { id: event.pointerId, start: { x: event.clientX, y: event.clientY }, origin: rect };
      moved = false;
      button.setPointerCapture(event.pointerId);
    }
    function onMove(event) {
      if (drag?.id !== event.pointerId) return;
      const dx = event.clientX - drag.start.x;
      const dy = event.clientY - drag.start.y;
      if (!moved && Math.hypot(dx, dy) < 5) return;
      moved = true;
      button.style.cursor = "grabbing";
      place({ x: drag.origin.x + dx, y: drag.origin.y + dy });
    }
    function onEnd(event) {
      if (drag?.id !== event.pointerId) return;
      if (event.type === "pointerup") onMove(event);
      drag = null;
      button.style.cursor = "grab";
      if (moved && position) {
        try {
          localStorage.setItem(positionKey, JSON.stringify(position));
        } catch {
        }
      }
    }
    function onClick(event) {
      if (!moved || event.detail === 0) toggle();
    }
    function constrain() {
      if (position) place(position);
    }
    const events = new AbortController();
    const options = { signal: events.signal };
    button.addEventListener("pointerdown", onDown, options);
    button.addEventListener("pointermove", onMove, options);
    button.addEventListener("pointerup", onEnd, options);
    button.addEventListener("pointercancel", onEnd, options);
    button.addEventListener("lostpointercapture", onEnd, options);
    button.addEventListener("click", onClick, options);
    window.addEventListener("resize", constrain, options);
    const observer = new ResizeObserver(constrain);
    observer.observe(button);
    return () => {
      events.abort();
      observer.disconnect();
    };
  }

  // src/framePorts.ts
  var FRAME_PORTS = [...Array.from({ length: 10 }, (_, i) => 8790 + i), 18790, 28790, 38790];

  // src/client/index.ts
  async function probeFrameServer(preferred) {
    const controllers = FRAME_PORTS.map(() => new AbortController());
    const probe = async (port, index) => {
      const ctrl = controllers[index];
      const timer = setTimeout(() => ctrl.abort(), 1500);
      try {
        const r = await fetch(`http://127.0.0.1:${port}/vdesk/desktops`, {
          cache: "no-store",
          signal: ctrl.signal
        });
        if (!r.ok) throw new Error("Unavailable");
        const j = await r.json();
        if (!Array.isArray(j.desktops) || !j.desktops.every((d) => typeof d === "string")) {
          throw new Error("Invalid desktop list");
        }
        return { port, desktops: j.desktops };
      } finally {
        clearTimeout(timer);
      }
    };
    try {
      if (preferred !== void 0) {
        try {
          return await probe(preferred, FRAME_PORTS.indexOf(preferred));
        } catch {
        }
      }
      return await Promise.any(FRAME_PORTS.map(probe));
    } catch {
      return null;
    } finally {
      controllers.forEach((ctrl) => ctrl.abort());
    }
  }
  function install(loader) {
    loader.load({
      id: "dsh-vdesktop",
      factory: (require2) => {
        const React = require2("react");
        const h = React.createElement;
        function SwitchControl() {
          const [state, setState] = React.useState(null);
          const [confirming, setConfirming] = React.useState(null);
          const [busy, setBusy] = React.useState(false);
          const [error, setError] = React.useState("");
          const version = React.useRef(0);
          const update = async (enabled) => {
            const id = ++version.current;
            const save = enabled !== void 0;
            if (save) setBusy(true);
            try {
              const response = await fetch("/api/dsh-vdesktop/wechat-switch", {
                cache: "no-store",
                signal: AbortSignal.timeout(enabled === "exit" ? 3e4 : 5e3),
                ...save ? {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify(enabled === "exit" ? { action: "exitPrimary" } : { enabled })
                } : {}
              });
              if (!response.ok) throw Error();
              const data = await response.json();
              if (typeof data.enabled !== "boolean") throw Error();
              if (version.current === id) {
                setState(data);
                setError("");
                if (save) setConfirming(null);
              }
            } catch {
              if (version.current === id) setError(enabled === "exit" ? "\u9000\u51FA\u7ED3\u679C\u672A\u77E5\uFF0C\u8BF7\u6838\u5BF9\u4E3B\u684C\u9762\u5FAE\u4FE1" : save ? "\u4FDD\u5B58\u5931\u8D25\uFF0C\u8BF7\u91CD\u8BD5" : "\u65E0\u6CD5\u8BFB\u53D6\u5FAE\u4FE1\u8BBE\u7F6E");
            } finally {
              if (save) setBusy(false);
            }
          };
          React.useEffect(() => {
            if (busy) return;
            void update();
            const timer = setInterval(() => void update(), 6e3);
            return () => clearInterval(timer);
          }, [busy]);
          const style = {
            color: "#eef2f7",
            padding: "4px 9px",
            border: "1px solid #555",
            borderRadius: 5,
            cursor: busy ? "wait" : "pointer",
            background: "#30343a",
            font: "inherit"
          };
          const warning = "\u4EC5\u72EC\u7ACB\u5B9A\u65F6\u4EFB\u52A1\u65B0\u5EFA\u684C\u9762\u542F\u52A8\u5FAE\u4FE1\u524D\uFF0C\u6B63\u5E38\u9000\u51FA\u4E3B\u684C\u9762\u5FAE\u4FE1\u3002\u4E0D\u4F1A\u9000\u51FA\u8D26\u53F7\u6216\u91CD\u5F00\u4E3B\u684C\u9762\u5FAE\u4FE1\u3002\u53EF\u80FD\u4E2D\u65AD\u901A\u8BDD\u6216\u4F20\u8F93\uFF0C\u4ECD\u53EF\u80FD\u9700\u8981\u626B\u7801\u3002";
          const exitWarning = "\u73B0\u5728\u9000\u51FA\u4E3B\u684C\u9762\u5FAE\u4FE1\uFF1F\u53EF\u80FD\u4E2D\u65AD\u901A\u8BDD\u6216\u4F20\u8F93\u3002\u53EA\u9000\u51FA\u7A0B\u5E8F\uFF0C\u4E0D\u9000\u51FA\u8D26\u53F7\uFF0C\u4E0D\u91CD\u5F00\u3002\u865A\u62DF\u684C\u9762\u7684\u5FAE\u4FE1\u5C06\u4FDD\u6301\u539F\u72B6\u3002";
          const labels = {
            switching: "\u6B63\u5728\u5207\u6362",
            virtual_started: "\u4EFB\u52A1\u4F7F\u7528\u4E2D",
            exiting_primary: "\u6B63\u5728\u9000\u51FA\u4E3B\u684C\u9762\u5FAE\u4FE1",
            primary_exited: "\u4E3B\u684C\u9762\u5FAE\u4FE1\u5DF2\u9000\u51FA\uFF0C\u53EF\u5237\u65B0\u865A\u62DF\u684C\u9762\u767B\u5F55\u9875",
            primary_not_running: "\u672A\u68C0\u6D4B\u5230\u4E3B\u684C\u9762\u5FAE\u4FE1",
            primary_changed: "\u4E3B\u684C\u9762\u5FAE\u4FE1\u5B9E\u4F8B\u5DF2\u53D8\u5316\uFF0C\u8BF7\u6838\u5BF9",
            primary_unavailable: "\u65E0\u6CD5\u68C0\u67E5\u4E3B\u684C\u9762",
            wechat_switch_busy: "\u6B63\u5728\u5904\u7406\u5FAE\u4FE1\uFF0C\u8BF7\u7A0D\u540E\u518D\u8BD5",
            finishing: "\u6B63\u5728\u9000\u51FA\u865A\u62DF\u5FAE\u4FE1",
            finished: "\u4EFB\u52A1\u5DF2\u7ED3\u675F",
            primary_busy: "\u8BF7\u5207\u79BB\u5FAE\u4FE1\u5E76\u5173\u95ED\u989D\u5916\u7A97\u53E3\u540E\u91CD\u8BD5",
            primary_ambiguous: "\u65E0\u6CD5\u6838\u5B9E\u552F\u4E00\u7684\u5FAE\u4FE1\u8FDB\u7A0B\u6216\u6258\u76D8\uFF0C\u8BF7\u6838\u5BF9\u4E3B\u684C\u9762",
            primary_login_unverified: "\u65E0\u6CD5\u8BC6\u522B\u5FAE\u4FE1\u767B\u5F55\u9875\uFF0C\u8BF7\u6838\u5BF9\u4E3B\u684C\u9762\u7A97\u53E3",
            primary_notice_unverified: "\u672A\u8BC6\u522B\u4E3A\u5DF2\u9000\u51FA\u767B\u5F55\u63D0\u793A\uFF0C\u8BF7\u624B\u52A8\u6838\u5BF9\u5F39\u7A97",
            primary_notice_pending: "\u5FAE\u4FE1\u5F39\u7A97\u672A\u5173\u95ED\uFF0C\u8BF7\u624B\u52A8\u6838\u5BF9",
            primary_login_still_running: "\u767B\u5F55\u7A97\u53E3\u5DF2\u8BF7\u6C42\u5173\u95ED\uFF0C\u5FAE\u4FE1\u8FDB\u7A0B\u4ECD\u672A\u786E\u8BA4\u9000\u51FA",
            virtual_exit_unconfirmed: "\u8BF7\u6838\u5BF9\u865A\u62DF\u5FAE\u4FE1\u662F\u5426\u5DF2\u9000\u51FA",
            virtual_still_running: "\u865A\u62DF\u5FAE\u4FE1\u672A\u9000\u51FA\uFF0C\u8BF7\u6838\u5BF9",
            primary_exit_failed: "\u672A\u786E\u8BA4\u9000\u51FA\uFF0C\u8BF7\u5728\u4E3B\u684C\u9762\u6258\u76D8\u624B\u52A8\u9000\u51FA\u5FAE\u4FE1",
            conflict: "\u5DF2\u6709\u5176\u4ED6\u5FAE\u4FE1\u5B9E\u4F8B",
            invalid_client: "\u8BF7\u6838\u5BF9\u5FAE\u4FE1\u5B89\u88C5\u8DEF\u5F84"
          };
          return h(
            React.Fragment,
            null,
            h("button", {
              type: "button",
              style,
              disabled: busy || !state || state.active || !!confirming,
              title: exitWarning,
              onClick: () => setConfirming("exit")
            }, "\u9000\u51FA\u4E3B\u684C\u9762\u5FAE\u4FE1"),
            h(
              "button",
              {
                type: "button",
                role: "switch",
                "aria-label": "\u5FAE\u4FE1\u81EA\u52A8\u5207\u6362",
                "aria-checked": !!state?.enabled,
                disabled: busy || !state || !!confirming,
                title: warning,
                style: { ...style, background: state?.enabled ? "#13533e" : "#30343a" },
                onClick: () => state?.enabled ? void update(false) : setConfirming("enable")
              },
              "\u5FAE\u4FE1\u81EA\u52A8\u5207\u6362 \xB7 " + (state ? state.enabled ? "\u5F00" : "\u5173" : "\u2026")
            ),
            error && h("span", { role: "alert", style: { color: "#ffc68b" } }, error),
            !error && state && state.stage !== "idle" && h(
              "span",
              { role: "status", style: { color: "#bed6f7" } },
              labels[state.stage] ?? "\u8BF7\u68C0\u67E5\u5FAE\u4FE1 \xB7 " + state.stage
            ),
            confirming && h(
              "div",
              { style: {
                order: 1,
                flexBasis: "100%",
                display: "flex",
                gap: 8,
                alignItems: "center",
                flexWrap: "wrap",
                background: "#212832",
                padding: 10,
                borderRadius: 6
              } },
              h("span", { style: { flex: "1 1 240px", lineHeight: 1.6 } }, confirming === "exit" ? exitWarning : warning),
              h("button", { type: "button", style, disabled: busy, onClick: () => setConfirming(null) }, "\u53D6\u6D88"),
              h(
                "button",
                {
                  type: "button",
                  style: { ...style, background: "#16533e" },
                  disabled: busy || confirming === "exit" && state?.active,
                  onClick: () => void update(confirming === "exit" ? "exit" : true)
                },
                busy ? "\u5904\u7406\u4E2D\u2026" : confirming === "exit" ? "\u786E\u8BA4\u9000\u51FA" : "\u786E\u8BA4\u5F00\u542F"
              )
            )
          );
        }
        return {
          inject: ["slots", "locale"],
          apply(ctx) {
            ctx.effect(
              () => ctx.locale.register("vdesktop", {
                zh: {
                  toggle: "\u865A\u62DF\u684C\u9762",
                  open: "\u5355\u51FB\u5F00\u5173\u865A\u62DF\u684C\u9762\uFF0C\u62D6\u52A8\u53EF\u79FB\u52A8\u6309\u94AE",
                  close: "\u6536\u8D77",
                  expand: "\u6700\u5927\u5316",
                  restore: "\u8FD8\u539F",
                  connecting: "\u6B63\u5728\u8FDE\u63A5\u2026",
                  offline: "\u684C\u9762\u670D\u52A1\u672A\u8FDE\u63A5",
                  refresh: "\u5237\u65B0\u684C\u9762\u5217\u8868",
                  noDesktop: "\uFF08\u65E0\u865A\u62DF\u684C\u9762\uFF0C\u53EF\u5148\u7528 vdesk_desktop_create \u521B\u5EFA\uFF09"
                },
                en: {
                  toggle: "Virtual Desktop",
                  open: "Click to toggle Virtual Desktop, or drag to move the button",
                  close: "Hide",
                  expand: "Maximize",
                  restore: "Restore",
                  connecting: "Connecting\u2026",
                  offline: "Desktop service offline",
                  refresh: "Refresh desktop list",
                  noDesktop: "(no virtual desktop; create one via vdesk_desktop_create)"
                }
              })
            );
            ctx.slots.inject(
              "shell.overlay",
              () => ctx.slots.register(
                { name: "shell.overlay", id: "dsh-vdesktop", locale: "vdesktop" },
                ({ t, useDocumentPortal }) => {
                  const Portal = useDocumentPortal?.();
                  const [expanded, setExpanded] = React.useState(false);
                  const toggleSize = () => setExpanded((value) => !value);
                  React.useEffect(() => {
                    if (!expanded) return;
                    const escape = (e) => {
                      if (e.key !== "Escape" || e.isComposing || e.defaultPrevented) return;
                      e.preventDefault();
                      e.stopPropagation();
                      setExpanded(false);
                    };
                    window.addEventListener("keydown", escape, true);
                    return () => window.removeEventListener("keydown", escape, true);
                  }, [expanded]);
                  const [open, setOpen] = React.useState(false);
                  const [probed, setProbed] = React.useState(false);
                  const [info, setInfo] = React.useState(null);
                  const [desktop, setDesktop] = React.useState("");
                  const [reprobe, setReprobe] = React.useState(0);
                  const launcherRef = React.useRef(null);
                  const rootRef = React.useRef(null);
                  const panelRef = React.useRef(null);
                  const resizeHandleRef = React.useRef(null);
                  React.useEffect(() => {
                    const button = launcherRef.current;
                    if (button) return attachLauncher(button, () => setOpen((value) => !value));
                  }, []);
                  React.useEffect(() => {
                    if (!open) {
                      setExpanded(false);
                      return;
                    }
                    let cancel = false;
                    let timer;
                    let preferred;
                    const refresh = async () => {
                      const r = await probeFrameServer(preferred);
                      preferred = r?.port;
                      if (cancel) return;
                      setProbed(true);
                      setInfo(r);
                      setDesktop((current) => r?.desktops.includes(current) ? current : r?.desktops[0] || "");
                      timer = setTimeout(() => void refresh(), 3e3);
                    };
                    void refresh();
                    return () => {
                      cancel = true;
                      clearTimeout(timer);
                    };
                  }, [open, reprobe]);
                  React.useEffect(() => {
                    if (!open || !info || !desktop) return;
                    const el = rootRef.current;
                    if (!el) return;
                    const base = `http://127.0.0.1:${info.port}`;
                    const panel = new VDesktopPanel(el, {
                      desktop,
                      frameUrl: `${base}/vdesk/frame`,
                      inputUrl: `${base}/vdesk/input`,
                      scaleMode: "contain",
                      pollMinMs: 200,
                      onDesktopClosed: () => setReprobe((value) => value + 1)
                    });
                    panel.start();
                    return () => panel.destroy();
                  }, [open, info?.port, desktop]);
                  React.useEffect(() => {
                    if (!open) return;
                    const handle = resizeHandleRef.current;
                    const panel = panelRef.current;
                    if (!handle || !panel) return;
                    let dragging = false;
                    let sx = 0, sy = 0, sw = 0, sh = 0;
                    const onDown = (e) => {
                      dragging = true;
                      sx = e.clientX;
                      sy = e.clientY;
                      sw = panel.offsetWidth;
                      sh = panel.offsetHeight;
                      try {
                        handle.setPointerCapture(e.pointerId);
                      } catch {
                      }
                      e.preventDefault();
                      e.stopPropagation();
                    };
                    const onMove = (e) => {
                      if (!dragging) return;
                      const vw = window.innerWidth;
                      const vh = window.innerHeight;
                      const marginRight = 24;
                      const marginBottom = 64;
                      const marginLeftMin = 8;
                      const marginTopMin = 8;
                      const maxW = Math.max(240, vw - marginRight - marginLeftMin);
                      const maxH = Math.max(160, vh - marginBottom - marginTopMin);
                      const w = Math.max(420, Math.min(sw - (e.clientX - sx), maxW));
                      const h2 = Math.max(300, Math.min(sh - (e.clientY - sy), maxH));
                      panel.style.setProperty("--vd-width", w + "px");
                      panel.style.setProperty("--vd-height", h2 + "px");
                    };
                    const onUp = (e) => {
                      dragging = false;
                      try {
                        handle.releasePointerCapture(e.pointerId);
                      } catch {
                      }
                    };
                    handle.addEventListener("pointerdown", onDown);
                    handle.addEventListener("pointermove", onMove);
                    handle.addEventListener("pointerup", onUp);
                    handle.addEventListener("pointercancel", onUp);
                    return () => {
                      handle.removeEventListener("pointerdown", onDown);
                      handle.removeEventListener("pointermove", onMove);
                      handle.removeEventListener("pointerup", onUp);
                      handle.removeEventListener("pointercancel", onUp);
                    };
                  }, [open]);
                  const overlay = h(
                    "div",
                    {
                      style: {
                        position: "fixed",
                        inset: 0,
                        pointerEvents: "none",
                        zIndex: Portal ? 65 : 2147483e3
                      }
                    },
                    h(
                      "button",
                      {
                        type: "button",
                        title: t("open"),
                        ref: launcherRef,
                        style: {
                          position: "fixed",
                          right: 24,
                          bottom: 24,
                          pointerEvents: "auto",
                          padding: "8px 14px",
                          background: "#1b1b1b",
                          color: "#ddd",
                          border: "1px solid #444",
                          borderRadius: 6,
                          cursor: "grab",
                          WebkitAppRegion: "no-drag",
                          touchAction: "none",
                          userSelect: "none",
                          font: "13px/1.4 system-ui"
                        }
                      },
                      `\u{1F5A5} ${t("toggle")}`
                    ),
                    open && h(
                      "div",
                      {
                        ref: panelRef,
                        style: {
                          position: "fixed",
                          right: expanded ? 0 : "min(24px, 3vw)",
                          bottom: expanded ? 0 : "min(64px, 12vh)",
                          width: expanded ? "100vw" : "min(var(--vd-width, 840px), 96vw)",
                          height: expanded ? "calc(100dvh - var(--vd-top))" : "min(var(--vd-height, 560px), calc(100dvh - var(--vd-top) - min(64px, 12vh) - 6px))",
                          "--vd-top": "max(0px, var(--dsh-frame-chrome-top, var(--dsh-windows-titlebar-height, 0px)))",
                          boxSizing: "border-box",
                          WebkitAppRegion: "no-drag",
                          borderRadius: expanded ? 0 : 10,
                          boxShadow: "0 12px 48px #0007",
                          overflow: "hidden",
                          border: "1px solid #444",
                          background: "#111",
                          pointerEvents: "auto",
                          display: "flex",
                          flexDirection: "column"
                        }
                      },
                      h(
                        "div",
                        {
                          style: {
                            display: "flex",
                            gap: 6,
                            flexWrap: "wrap",
                            userSelect: "none",
                            alignItems: "center",
                            padding: "6px 8px 6px 18px",
                            background: "#1b1b1b",
                            borderBottom: "1px solid #333",
                            color: "#ddd",
                            font: "12px/1.4 system-ui"
                          }
                        },
                        info && info.desktops.length > 0 ? h(
                          "select",
                          {
                            value: desktop,
                            onChange: (e) => setDesktop(e.target.value),
                            style: {
                              maxWidth: "44%",
                              minWidth: 0,
                              background: "#222",
                              color: "#ddd",
                              border: "1px solid #444",
                              borderRadius: 3,
                              padding: "2px 4px"
                            }
                          },
                          info.desktops.map(
                            (d) => h("option", { key: d, value: d }, d)
                          )
                        ) : h("span", { style: { color: "#888" } }, t(!probed ? "connecting" : !info ? "offline" : "noDesktop")),
                        h(
                          "button",
                          {
                            type: "button",
                            title: t("refresh"),
                            onClick: () => setReprobe((n) => n + 1),
                            style: {
                              background: "#333",
                              color: "#eee",
                              border: "1px solid #444",
                              borderRadius: 3,
                              padding: "2px 8px",
                              cursor: "pointer"
                            }
                          },
                          "\u27F3"
                        ),
                        h(SwitchControl, null),
                        h("span", { style: { flex: 1, alignSelf: "stretch" }, onDoubleClick: toggleSize }),
                        h("button", {
                          type: "button",
                          onClick: toggleSize,
                          "aria-pressed": expanded,
                          title: expanded ? t("restore") + " (Esc)" : t("expand"),
                          style: {
                            background: "#244c75",
                            color: "#fff",
                            border: "1px solid #45739e",
                            borderRadius: 5,
                            padding: "4px 12px",
                            cursor: "pointer"
                          }
                        }, expanded ? "\u2750 " + t("restore") : "\u26F6 " + t("expand")),
                        h(
                          "button",
                          {
                            type: "button",
                            onClick: () => setOpen(false),
                            style: {
                              background: "#333",
                              color: "#eee",
                              border: "1px solid #444",
                              borderRadius: 3,
                              padding: "2px 8px",
                              cursor: "pointer"
                            }
                          },
                          `\u2715 ${t("close")}`
                        )
                      ),
                      // VDesktopPanel 挂载点（flex 1）
                      h("div", {
                        ref: rootRef,
                        style: {
                          flex: 1,
                          minHeight: 0,
                          minWidth: 0,
                          position: "relative"
                        }
                      }),
                      // 自定义缩放手柄（大脑 20b070b78ff7：迁移左上角方便拖拽；
                      // 用户裁决：光标 nwse-resize；斜纹保持 315deg 原样式）
                      h("div", {
                        ref: resizeHandleRef,
                        style: {
                          position: "absolute",
                          top: 0,
                          left: 0,
                          width: 18,
                          height: 18,
                          display: expanded ? "none" : "block",
                          touchAction: "none",
                          cursor: "nwse-resize",
                          pointerEvents: "auto",
                          zIndex: 2147483647,
                          background: "linear-gradient(315deg, transparent 50%, #666 50%)"
                        }
                      })
                    )
                  );
                  return Portal ? h(Portal, null, overlay) : overlay;
                }
              )
            );
          }
        };
      }
    });
  }
  if (typeof window !== "undefined" && window.__ModuleLoader__) {
    install(window.__ModuleLoader__);
  }
})();
//# sourceMappingURL=client.js.map
