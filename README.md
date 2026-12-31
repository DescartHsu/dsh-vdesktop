# dsh-vdesktop

**dsh-vdesktop** 是 [DSH（DeepSeek Harness）](https://github.com/) 的一个 cordis 插件：它在你本机上开一个**用户看不见的 Win32 虚拟桌面**（`CreateDesktopW`），把 GUI 应用跑进这个隔离桌面里，然后——

- **给模型**：提供 14 个 `vdesk_*` 工具，让 Agent 对虚拟桌面上的应用截图、点击、打字、读文本、存文件；
- **给人**：DSH 的 Web GUI 里提供一个 **VDesktopPanel** 面板，实时看到虚拟桌面的画面，并直接用鼠标点击操作（标准窗口的标题栏 ×/最小化/最大化、任务栏按钮都是真的）。

面板截图（本机 Windows 10 1809 LTSC 实测，均为 DSH Web GUI 中的 VDesktopPanel）：

| VDesktopPanel 面板 |  |
| --- | --- |
| ![](screenshots/vdesktop-panel-1.jpg)<br>面板总览：桌面切换、实时帧（1280×720）、底部「输入到虚拟桌面」直发通道 | ![](screenshots/vdesktop-panel-2.jpg)<br>虚拟桌面里正在运行的浏览器（DeepSeek 官网），右上角橙色为叠加光标 |
| ![](screenshots/vdesktop-panel-3.jpg)<br>画面细节可放大看清：桌面内浏览器的 DevTools 控制台 | ![](screenshots/vdesktop-panel-4.jpg)<br>点任务栏打开的资源管理器窗口，光标叠加在客户区 |

## 主桌面微信退出与定时任务（0.2.15）

**已经提示「此账号已登录」时**，打开 DSH 的「虚拟桌面」面板，点击「退出主桌面微信」→「确认退出」。等面板显示「主桌面微信已退出」，再刷新虚拟桌面里的微信登录页并重试。无需开启自动切换或新建桌面。这个按钮只处理主桌面，不关闭已有虚拟微信，也不自动重试登录。

**定时任务**可在面板顶部点击「微信自动切换 · 关」并确认开启。默认关闭，每台电脑按 Windows 用户保存到 `~/.dsh/dsh-vdesktop/wechat-switch.json`。升级保留原开关。开启后，独立定时任务新建桌面启动微信前先退出主桌面微信并核对进程。本轮结束只尝试正常退出本次虚拟微信。任务结束、失败或插件停用后，均不会重开主桌面微信或尝试恢复登录。

**主桌面仍显示「已退出微信登录」时**，先切离微信。0.2.15 会在手动请求退出或已开启自动切换的定时任务中检查主桌面。若微信没有可用的托盘入口，仅有可核实的登录窗口和同一进程的「已退出微信登录」提示，插件会点唯一可用的「OK」或「确定」。提示消失后，再次核实原登录窗口，正常请求关闭。若只剩登录窗，也可直接处理。仅在原进程结束且复查无其他微信实例后，定时任务才会继续创建虚拟桌面。

两种方式均不选择「退出账号」，不清除登录数据，不强杀。能否免扫码由微信决定。请先结束通话、传输并保存工作。微信在前台、窗口无法识别、正在询问是否退出登录、出现额外窗口或实例不唯一时会停止。已登录的微信仍通过可核实的托盘菜单「退出微信」正常退出。

- 若看到 `primary_notice_unverified` 或 `primary_notice_pending`，请核对主桌面。仅当弹窗确实在告知「已退出微信登录」时，点「OK」再关登录窗口的「×」。`primary_login_still_running` 表示还没有确认进程退出。请先核实进程，避免重复启动。
- 排查启动失败时，可告诉 DSH「只调用 `vdesk_desktop_list`，原样返回 `lastPrimaryExit` 和 `wechatSwitch`，不要重跑任务」。`lastPrimaryExit` 是插件本次运行中最近一次主桌面退出检查的记录，含 UTC 时间、插件版本、来源和结果。成功时 `method` 区分托盘（`tray`）、已退出提示（`signed_out_notice`）和登录窗口（`login_window`）。不记录弹窗内容、账号或截图。请核对时间和来源，重启插件后记录清空。

定时任务可使用以下说明

> 在本轮直接调用 `vdesk_desktop_create`，使用未占用的 `dshv-` 桌面名和已安装的 Weixin.exe 或 WeChat.exe 完整路径，不传启动参数，不委派。检查返回的 `wechatSwitch` 和虚拟桌面画面。确认进入聊天列表再开始工作，遇到扫码、手机确认、账号冲突或启动失败时报告并停止。不要退出账号、强杀或关闭整个桌面。

- 手动创建、复用已有桌面、`keepDesktop=true`、混入其他请求或已委派的任务不会自动切换。微信路径须匹配 Windows 的腾讯安装记录。同一 Windows 会话一次只接受一个退出或切换操作。
- 自动切换仅在虚拟桌面尝试点击明确的「进入微信」。`enter_clicked` 只表示已点击，`check_window` 表示需要核对画面。插件不保存凭据。
- 面板和 `vdesk_desktop_list` 显示最近一次结果。`primaryExited` 表示本次自动切换是否已退出主桌面微信。`virtual_still_running` 或 `virtual_exit_unconfirmed` 时请检查虚拟微信。普通 `vdesk_wechat_exit` 仍限于虚拟桌面。

## 定时任务与已有窗口（0.2.9）

- 先用 `vdesk_desktop_inspect` 传入应用的完整 `exe` 路径。返回虚拟桌面名、进程号、启动时间、可见窗口和最小化状态。主桌面仅返回同名进程提示 `defaultMatch`，不提供主桌面窗口或操作入口。路径不可验证时不复用。
- 确认旧窗口属于这个任务后，用原桌面名调用 `vdesk_desktop_create`，传入相同的 `exe`、`reuseOnly: true`、上次查询到的 `expectedPid` 和 `expectedStart`。不会重新启动程序或新建桌面。定时任务用相同桌面名、完整路径且不带参数再次启动时，也会检查已有实例。只有唯一可见且未最小化的匹配窗口才会返回 `reused: true`。仍须通过截图核对页面和输入框。
- 新建时 `pid` 是启动进程，`windowPid` 是实际窗口进程。默认等待 5 秒，可用 `waitWindowMs` 调整至 20 秒。定时任务默认不额外启动资源管理器，微信除外。需要任务栏、托盘或桌面图标时设置 `withShell: true`。如 `windowReady` 为假，请检查 `stage`、`exitCode`、`instances` 和 `unavailable`，不要直接重试。发现同名实例只能说明可能存在冲突。权限不足或需要提升权限会返回 Windows 错误，不会调整 UAC。
- DSH 标记为定时任务的单一会话轮次结束时，插件检查本轮新建的 `dshv-*` 桌面，跳过复用桌面、混合输入、子任务委派和 `keepDesktop: true`。仍有应用或后台任务时保留桌面。用 `vdesk_desktop_list` 查看最近 32 条检查，`in_use` 表示进程仍在，`remaining` 表示 Windows 尚未释放桌面。仅 `closed: true` 代表已回收。

## 正常退出虚拟桌面微信（0.2.14）

在虚拟桌面面板点「开始」，选择「退出微信 · PID …」。× 只关闭窗口，微信可能继续在后台运行。

定时任务可写「记住本次微信主进程 PID 和虚拟桌面名。完成后调用 `vdesk_wechat_exit` 正常退出微信，仅在 `exited=true` 时报告成功」。参数示例为 `{"desktop":"dshv-work","pid":12345}`。请传入本次实际运行的微信进程号，勿照抄示例或使用已经退出的启动器 PID。

- 插件识别标准 Qt 和微信专用的托盘窗口。只检查指定桌面中目标微信及经程序路径、启动时间和直接父子关系核对的关联进程。不会操作主桌面微信。
- 插件检查系统托盘和已展开的隐藏图标区。图标折叠时可通过已识别的托盘接收窗口请求菜单。已注册的图标按实际编号发送请求。虚拟桌面也会尝试完整的右键按下和释放。
- 托盘没有响应时，尝试从微信主窗口左下角打开菜单。没有文字标签时，仅在两次识别到同一个三横线图标后操作。主菜单必须出现完整的「退出微信」。自绘弹窗还需核对其他微信菜单项。菜单文字优先通过辅助功能读取，必要时用 Windows 本机 OCR 识别，需对应语言包。
- 0.2.14 仅在核实完整的「退出微信」或对应英文选项后点击。如果系统文字识别漏字，会尝试用本机字体逐字核对中文菜单。遇到已确认的标准托盘菜单但没有可核实的退出项时，收起菜单，尝试一次微信主窗口菜单。出现冲突、禁用、多个候选或未知弹窗时停止。
- 如果返回 `menu_not_opened` 且 `mainMenu=not_visible`，请在同一虚拟桌面还原微信主窗口再重试。`unexpected_popup` 表示出现未识别的弹窗，请先人工核对。
- **无需重跑定时任务即可排查**。在运行任务的电脑上告诉 DSH「只调用 `vdesk_desktop_list`，原样返回 `lastWechatExit`，不要重新运行任务」。该字段记录当前插件进程内最近一次虚拟微信退出的 UTC 时间、版本、操作步骤、菜单识别方式和结果。它可能属于另一项任务，请核对时间。重启插件后记录清空，不保存截图、识别文字或聊天内容。
- 只有核对的进程都已结束才返回 `exited=true`。工具不会选择「退出登录」、强制结束进程或关闭整个桌面。遇到备份或通话提示，请先人工核对。下次能否免扫码由微信决定。

失败时查看 `attempts`（尝试的菜单入口）、`exitClicked`（是否发出菜单点击）、`checkedPids`（核对的进程）和 `stage`。旧错误 `tray_missing_or_ambiguous` 已拆分。

| stage | 含义 |
| --- | --- |
| tray_missing | 未找到可用的托盘或主菜单入口 |
| tray_ambiguous | 存在多个无法区分的候选，未点击 |
| menu_not_opened | 请求后未确认菜单打开 |
| exit_item_not_verified | 未能唯一识别安全的退出选项 |
| confirmation_required | 需要核对弹窗 |
| still_running | 退出未确认，详见 remainingPids |

## 放大与操作（0.2.7）

点击「最大化」铺满 DSH 可用区域，点击「还原」或按 Esc 返回小窗。可拖动小窗左上角调整大小。用「+」放大到当前模式的 4 倍，拖动画面查看边缘，点「适应窗口」复位。大窗口和放大模式会按需请求更清晰的画面，长边最多 3840 像素。

单击、右键会发送到画面中的目标窗口或子控件，黑边不会触发点击。「点击已发送」表示 Windows 已接受消息，部分依赖前台输入的应用仍可能忽略它。用工具栏「开始」可直接打开虚拟桌面菜单。

## 特性

- **虚拟桌面生命周期**：创建 / 附着 / 列表 / 关闭 / 孤儿清理（`dshv-` 前缀的桌面在 DSH 启动时自动 sweep）。
- **Agent 工具面（14 个 `vdesk_*` 工具）**：桌面生命周期、整桌截图、区域放大（1x–4x zoom）、鼠标（move/click/double/right/middle/drag/scroll）、键盘（type/press/hotkey，含中文与 emoji）、写文本、读文本、把窗口文本存成文件。
- **帧数据面**：插件内置一个 `frameServer`（HTTP，`127.0.0.1:8790` 到 8799，系统保留或占用时自动尝试 18790、28790、38790），Web 面板通过它低频轮询 PNG 帧；光标位置经响应头（`X-Cursor-X/Y`）随帧下发，由面板叠加绘制。
- **真实窗口语义的点击**（面板/Agent 共用同一执行面）：
  - 标准 DWM 标题栏的 ×/最小化/最大化 → `WM_NCHITTEST` 判别后直接发 `WM_CLOSE` / `SC_MINIMIZE` / `SC_MAXIMIZE|RESTORE`（对记事本、资源管理器这类标准框直接生效）；
  - 自绘标题栏的窗口（VSCode、WPS 等）→ `postmessage` 客户区消息，走应用自己的处理逻辑；
  - 经典任务栏的应用区只有一个窗口时直接激活，多个窗口时显示选择菜单。
- **进程监督**：Python sidecar 以子进程方式由插件托管，心跳监测 + 惰性重启 + 空闲回收。

## 架构

```
┌─────────────────────────────── DSH (cordis) 应用进程 ───────────────────────────────┐
│  插件 dsh-vdesktop (lib/index.js)                                                    │
│  ├─ SidecarSupervisor ──JSON-RPC over stdio──▶ python -m dshv  (sidecar 子进程)     │
│  ├─ FrameServer (127.0.0.1:8790+) ◀──HTTP 抓帧/输入── DSH Web GUI (VDesktopPanel)   │
│  └─ 14 个 vdesk_* 工具 + computerUse 注入（供 Agent 使用）                           │
└──────────────────────────────────────────────────────────────────────────────────────┘
                                                              │
                                    python dshv (纯 ctypes，无第三方依赖)
                                                              │ CreateDesktopW / BitBlt / PostMessage
                                          ┌───────────────────▼───────────────────┐
                                          │  虚拟桌面 dshv-*（用户屏幕上看不到）    │
                                          │  notepad / explorer / 任意 GUI 应用    │
                                          └───────────────────────────────────────┘
```

- **sidecar**（`sidecar/dshv/`）：纯 Python ctypes 实现，虚拟桌面生命周期、GDI 抓帧、缩放、编码，以及输入链路（`SendInput` → `PostMessage` → `SendMessage` 逐级降级 + 光标自维护）。
- **frameServer**（`src/frameServer.ts`）：轻量 HTTP 服务，`/vdesk/frame`、`/vdesk/desktops`、`/vdesk/input`、`/vdesk/launch`、`/vdesk/processes`、`/vdesk/activate`、`/vdesk/close_window` 等路由，转发给 sidecar。

## 环境要求

| 组件 | 要求 |
| --- | --- |
| 操作系统 | Windows 10 / 11（1809 LTSC 实测） |
| 运行时 | Node.js LTS（构建与插件宿主） |
| Python | 3.11+（sidecar 纯 ctypes，**无需 pip 安装任何依赖**） |
| 宿主 | DSH（含 cordis 插件机制） |

## 安装

此 fork 的安装包已包含宿主、可拖动浮钮和 Python sidecar。Windows 需要可执行的 `python`（3.11 或更新版本）。

在已安装 DSH 命令行的 PowerShell 中，将插件加入桌面配置：

```powershell
dsh plugin --profile desktop add dsh-vdesktop@0.2.15
```

也可以将命令中的 `dsh-vdesktop@0.2.15` 换成 [GitHub 安装包](https://github.com/DescartHsu/dsh-vdesktop/releases/download/v0.2.15/dsh-vdesktop-0.2.15.tgz)的下载地址。

0.2.6 修复插件后台连接与卸载的竞争：卸载等待子进程及通信管道关闭，启动中的调用在卸载后不会继续写入已关闭的管道；并发调用共用一个后台进程。连接中断时不会自动重放创建桌面、启动程序和输入操作，避免操作已经执行却因响应丢失而重复打开窗口；下一次调用可以重新连接。此版本只修改 `dsh-vdesktop`，不修改 DSH 主程序。

0.2.5 修复 Windows 内更新或重新安装时的 `EPERM ... rename ... dsh-vdesktop_tmp_* -> dsh-vdesktop`：内置 Python 后台改用独立临时代码副本，后台及其启动的应用不再把插件安装目录当工作目录。卸载时会回收代码副本，自定义后台命令和工作目录保持原样。

**首次从 0.2.4 或更早版本升级**：旧进程已经占用目录，新安装包还没运行，无法替旧进程释放锁。请先保存虚拟桌面中的工作、关闭其中的应用，完整退出 DSH，再用上面的命令安装 0.2.15。若仍提示目录占用，重启 Windows 后先不打开 DSH，执行安装命令，再启动 DSH。后续更新不再受内置后台工作目录占用影响。

从 0.2.1 或 0.2.2 升级时，请先从「应用 → 退出」完整退出 DSH，再运行上面的安装命令。旧版在热卸载时可能继续占用插件目录；0.2.3 修复了这项资源清理。

0.2.4 修复了关闭后历史虚拟桌面持续堆积的问题：回收截图、输入和心跳线程，等待后台进程退出，复用同名桌面的句柄，并检查桌面确实已消失后才返回 `closed: true`。0.2.9 起，启动清扫只尝试回收空闲桌面，仍有应用时保留。

若已有旧桌面残留，请先检查已有窗口，确认需要关闭整个桌面时保存工作。面板右上角「收起面板」只隐藏画面；结束任务时请让 AI 调用 `vdesk_desktop_close`，或在虚拟开始菜单选择「关闭此虚拟桌面」。关闭失败会返回具体原因，列表每 3 秒自动刷新。

安装命令会自动启用插件，安装完成后重新打开 DSH。使用 Web profile 时将命令中的 `desktop` 换成 `web`。插件会自行定位随包安装的 sidecar。本地 Web 界面默认支持 `http://127.0.0.1:3080`，使用其他本地 Web 地址时可在插件配置中设置 `webOrigin`。

右下角的“虚拟桌面”按钮可以直接拖到窗口内其他位置，松手后会记住位置。单击按钮打开或收起面板。

### 安装中断后显示“包不可用”

`cannot resolve profile bundle "dsh-vdesktop"` 表示 DSH 找不到实际包文件。界面的“代码来源 0.2.5”只表示配置记录，不代表安装成功。先在 Windows PowerShell 检查：

```powershell
Test-Path "$env:USERPROFILE\.dsh\profiles\desktop\node_modules\dsh-vdesktop\package.json"
```

若返回 `False`，保存工作并完整退出 DSH，再执行强制补装，修复安装中断留下的缺失文件或链接：

```powershell
dsh plugin --profile desktop add dsh-vdesktop@0.2.15 --force --registry=https://registry.npmjs.org
$installExit = $LASTEXITCODE
$packagePresent = Test-Path "$env:USERPROFILE\.dsh\profiles\desktop\node_modules\dsh-vdesktop\package.json"
Write-Host "安装退出码: $installExit；插件文件存在: $packagePresent"
```

仅在退出码为 `0` 且文件检查为 `True` 后重新打开 DSH；否则保留完整安装输出继续排查。自定义了 `DSH_HOME` 时，应使用错误信息中显示的实际 profile 路径检查。不要删除整个 `.dsh`、profile 或聊天记录。插件文件缺失时插件代码无法运行，不能依靠插件自启动来补装自己。

### 回归验证

在 Windows、Node.js 和 Python 环境运行 `npm ci`、`npm run build`、`npm test`。桌面生命周期测试仅创建唯一命名的测试桌面，不清扫用户桌面。

设置 `DSHV_PNPM_CLI` 为 pnpm 的 JavaScript 入口绝对路径后，测试还会在临时 profile 中使用真实 pnpm，分别验证 `hoisted` 和 `isolated` 布局下的打包文件、运行中替换、安装记录保留但文件缺失、强制补装及入口导入。没有设置该变量时，这两项安装测试会明确跳过。Windows CI 设置此变量并执行完整测试。

## 使用

### 面板（VDesktopPanel）

- 选择 / 创建虚拟桌面，画面以低频轮询方式实时刷新；
- 画面上的**点击就是真实输入**：点标题栏 ×/最小化/最大化直接生效（标准窗口走 `WM_NCHITTEST` 非客户区拦截，自绘窗口走 `postmessage`）；经典任务栏有多个运行中窗口时可从菜单选择；
- 面板上的光标是叠加层（经 `X-Cursor-X/Y` 响应头跟随），不是烧进帧里的。

### Agent 工具（`vdesk_*`）

| 工具 | 用途 |
| --- | --- |
| `vdesk_desktop_inspect` | 只读检查虚拟桌面的已有实例和窗口 |
| `vdesk_desktop_create` | 创建虚拟桌面并启动一个 GUI 应用（返回桌面句柄 / PID / 顶层 HWND） |
| `vdesk_wechat_exit` | 通过托盘正常退出指定微信客户端，等待原进程结束 |
| `vdesk_desktop_close` | 关闭虚拟桌面并终止其上的进程 |
| `vdesk_desktop_list` | 列出所有 `dshv-*` 虚拟桌面 |
| `vdesk_orphan_sweep` | 检查并回收空闲虚拟桌面 |
| `vdesk_screenshot` | 整桌截图落盘（jpg/png，可选质量） |
| `vdesk_zoom` | 指定区域 1x–4x 放大截图 |
| `vdesk_click` | 单点（left/right，客户区坐标） |
| `vdesk_mouse` | move / click / double_click / right_click / middle_click / drag / scroll |
| `vdesk_keyboard` | type / press / hotkey（支持中文、emoji 与组合键） |
| `vdesk_type` | 向目标窗口写入整段文本 |
| `vdesk_read_text` | 读取目标窗口文本（优先 Edit 子窗） |
| `vdesk_save_file` | 把窗口文本保存到文件 |

## 行为细节与已知限制

- **点击路由**：虚拟桌面上的客户区点击直接走 `postmessage`（客户区坐标）；标准框标题栏按钮由 `WM_NCHITTEST` 判别后直接发窗口管理消息，两条路径都已在验收矩阵覆盖。
- **launch 是异步的**：`/vdesk/launch` 立即返回 `pid`（`windowReady` 恒为 `false`），目标窗口稍后才出现，请**按 pid 匹配**顶层窗口。
- **开始菜单**为最佳努力：任务栏"开始"按钮触发 `taskbar/start` 动作，完整开始菜单操作需要真实输入通道，暂未实现。
- **光标**由 sidecar 自维护"最后已知位置"并在每帧点击后同步（任务栏 / 标题栏按钮 / 客户区三条路径都会跟随）。
- **端口**：frameServer 从 8790 起探测，原端口段不可用时尝试 18790、28790、38790；CORS 精确白名单默认 `http://127.0.0.1:3080`（DSH Web GUI）。
- **DPI**：在 100% 缩放的 1920×1080 桌面实测（帧 1280×720 ← 源 1920×1080 线性映射）；其他缩放比未系统验证。

## 开发

```powershell
npm run build                # TS 侧 esbuild → lib/
cd sidecar
python -m py_compile dshv\rpc_stdio.py   # sidecar 语法自检
python -m dshv --help        # CLI：--create-desktop / --attach-desktop / --sweep / --rpc stdio
```

- 设计文档（`gui-agent-plan` 01–07b）、里程碑交接记录保留在作者本地工作区，未随仓库发布（仓库只含运行所需代码）；
- 一次性补丁/验收脚本（`scripts/patch-*.mjs`、`scripts/accept-*.mjs` 等）保留在作者本地工作区，未随仓库发布；
- 抓帧为纯 GDI（`BitBlt` + 缩放 + JPEG/PNG 编码），不依赖 GDI+ 或任何第三方 Python 包。

## 仓库结构

```
├── src/                  # TS 插件主体（supervisor / frameServer / 工具 / Web 面板）
│   ├── client/           # VDesktopPanel Web UI
│   ├── tools/            # 14 个 vdesk_* 工具定义
│   └── transport/        # JSON-RPC over stdio
├── lib/                  # esbuild 构建产物（link: 安装免构建即用）
├── sidecar/
│   ├── pyproject.toml    # dshv 包定义（Python 3.11+，纯 ctypes）
│   └── dshv/             # sidecar 产品包（win32 抓帧/输入/桌面生命周期）
├── scripts/build-ts.mjs  # npm run build（tsc + esbuild → lib/）
├── screenshots/          # README 引用的面板截图
├── cordis.patch.yml      # cordis 服务声明（安装时按本机路径修改 sidecarCwd）
├── package.json          # 插件包 dsh-vdesktop
└── esbuild.config.mjs / tsconfig.json
```

## License

[MIT](LICENSE) © dsh-vdesktop contributors

基于 [DSH / cordis](https://github.com/) 插件机制构建。

---

## English Overview

`dsh-vdesktop` is a plugin for **DSH (DeepSeek Harness / cordis)** that runs GUI applications on an isolated, invisible **Win32 virtual desktop** (`CreateDesktopW`). An LLM agent drives those apps through 12 `vdesk_*` tools (screenshots, zoom, mouse, keyboard, text I/O, desktop lifecycle), while the DSH web GUI ships a **VDesktopPanel** so a human can watch the virtual desktop live and operate it with real mouse clicks — title-bar buttons, taskbar buttons and window management all behave like a normal desktop.

Stack: TypeScript plugin (`src/`, built to `lib/`) + a dependency-free pure-ctypes Python sidecar (`sidecar/dshv/`, JSON-RPC over stdio) + a built-in frame server (`127.0.0.1:8790+`). Windows 10/11, Node LTS, Python 3.11+. See the Chinese section above for installation and usage details.
