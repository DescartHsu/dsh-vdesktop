"""Gracefully exit one Windows Weixin/WeChat client on a managed desktop."""
import ctypes as c
import ntpath
import re
import subprocess
import time
from contextlib import ExitStack

from . import dpi, input_chain, instances, menu_ocr, popup_access, process, wechat_glyphs, wechat_nav, wechat_tray as tray

_user = c.windll.user32
_kernel = c.windll.kernel32
_CLIENTS = {"weixin.exe", "wechat.exe"}
_EXIT = {"退出微信", "退出wechat", "退出weixin", "exitwechat", "exitweixin", "quitwechat", "quitweixin"}
_SHORT = {"退出", "exit", "quit"}
_CONFIRM = _EXIT | _SHORT | {"确定", "確定", "ok", "yes", "是", "确认"}
_CANCEL = {"取消", "cancel", "no", "否"}
_PROMPT = re.compile(
    r"(?:(?:确定|確定|确认|確認|是否)?(?:要)?退出(?:微信|wechat|weixin)(?:吗|嗎)?"
    r"|(?:areyousureyouwantto)?(?:exit|quit)(?:wechat|weixin))[?？]?"
)


def _label(text):
    return "".join(text.casefold().replace("&", "").split())


def _image(handle):
    return ntpath.basename(instances._image(handle) or "")


def _windows(hdesk, pid):
    return {h: w for h in process.enumerate_desktop_windows(hdesk)
            if (w := process.window_info_fast(h))["pid"] == pid}


def tray_pids(hdesk):
    """Include clients already minimized to tray, even with no visible windows."""
    pids = set()
    for hwnd in process.enumerate_desktop_windows(hdesk):
        w = process.window_info_fast(hwnd)
        if not (tray.receiver(hwnd, w) or _main(hwnd, w)
                or (tray.possible(w) and tray.registered(hwnd))):
            continue
        handle = _kernel.OpenProcess(0x1000, False, w["pid"])
        if handle:
            try:
                if _image(handle) in _CLIENTS:
                    pids.add(w["pid"])
            finally:
                _kernel.CloseHandle(handle)
    return sorted(pids)


def _target(items, confirmation=False, *, full=False):
    # Never interpret "退出登录" or an arbitrary dialog's OK as app exit.
    rows = [(_label(s), x+w//2, y+h//2, enabled and w > 0 and h > 0)
            for s, x, y, w, h, enabled in items if s]
    if confirmation:
        allowed = _CONFIRM | _CANCEL | {"微信", "wechat", "weixin"}
        labels = {label for label, *_ in rows}
        if not labels & _CANCEL or not any(_PROMPT.fullmatch(s) for s in labels):
            return None
        if any(not _PROMPT.fullmatch(s) for s in labels - allowed):
            return None  # includes logout, backup, calls, account or file warnings
    choices = _CONFIRM if confirmation else (_EXIT if full else _EXIT | _SHORT)
    targets = [(x, y) for s, x, y, enabled in rows if enabled and s in choices]
    return targets[0] if len(targets) == 1 else None


_MENU_CONTEXT = {"打开微信", "显示微信", "锁定", "锁定微信", "关闭声音", "设置", "意见反馈",
                 "帮助与反馈", "迁移与备份", "聊天记录管理", "openwechat", "lock", "settings", "静音", "打开主面板",
                 "打开声音", "开启声音", "关闭通知", "开启通知", "锁定电脑微信", "锁定电脑版微信",
                 "进入微信", "消息免打扰", "关闭消息声音", "关闭消息通知", "打开weixin", "打开wechat"}


def _menu_label(text):
    # Only strip a separate keyboard accelerator, never arbitrary suffix text.
    text = re.sub(r"\t(?:ctrl|alt|shift)(?:\+(?:ctrl|alt|shift))*\+[a-z]$", "", text, flags=re.I)
    return _label(re.sub(r"(?:\(&[A-Za-z]\)|（&[A-Za-z]）)$", "", text.strip()))


def _visual_rows(lines):
    for line in lines:
        if not line:
            continue
        x, y = min(w[1] for w in line), min(w[2] for w in line)
        yield ("".join(w[0] for w in line), x, y, max(w[1]+w[3] for w in line)-x,
               max(w[2]+w[4] for w in line)-y)


def _read_menu(hwnd, rect, *, full=False, custom=False, details=None, allow_glyphs=True):
    if details is None:
        details = {}

    def stop(reason):
        details["menuReason"] = reason
        return None

    try:
        items = popup_access.read_popup(hwnd)
    except (RuntimeError, OSError):
        items = []
    # The root's name is not an actionable item. If a target is disabled or
    # ambiguous, image recognition must never override it.
    rows = [(_menu_label(s), x, y, w, h, ok) for s, x, y, w, h, ok in items[1:]]
    context = any(row[0] in _MENU_CONTEXT for row in rows)
    details.update(menuSource="accessibility", menuContext=context)
    actions = [row for row in rows if row[0] in _EXIT | _SHORT]
    if actions:
        if len(actions) != 1:
            return stop("ambiguous")
        if not actions[0][-1]:
            return stop("disabled")
        if custom and not context:
            return stop("context_missing")
        point = _target(actions, full=full or custom)
        if not point:
            return stop("label_incomplete")
        if items != popup_access.read_popup(hwnd):
            return stop("frame_changed")
        return point

    left, top, right, bottom = rect
    width, height = right-left, bottom-top
    details["menuSource"] = "ocr"
    raw = menu_ocr.pixels(hwnd, width, height)
    try:
        visual = list(_visual_rows(menu_ocr.recognize(raw, width, height)))
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired):
        details["ocrUnavailable"] = True
        visual = []
    context |= any(_label(row[0]) in _MENU_CONTEXT for row in visual)
    targets = [v for v in visual if _label(v[0]) in _EXIT]
    if allow_glyphs and (not targets or (custom and not context)):
        glyphs = wechat_glyphs.recognize(raw, width, height)
        context |= any(label in _MENU_CONTEXT for label, *_ in glyphs)
        exact = [row for row in glyphs if row[0] in _EXIT]
        if len(exact) > 1:
            return stop("ambiguous")
        if exact:
            # A conflicting logout/longer action on this row must win over
            # the template result. Partial OCR alone is never sufficient.
            _, x, y, w, h = exact[0]
            for label, _, sy, _, sh in visual:
                if abs(sy+sh/2-y-h/2) < h*.7:
                    value = _label(label)
                    if ("登录" in value or "账号" in value or "帐号" in value
                            or (value.startswith("退出") and len(value) >= 4 and value not in _EXIT)):
                        return stop("conflicting_text")
            if targets and abs(targets[0][2]-y) > h/2:
                return stop("ambiguous")
            if not targets:
                targets = exact
                details["menuSource"] = "glyphs"
    details["menuContext"] = context
    if len(targets) > 1:
        return stop("ambiguous")
    if targets and details["menuSource"] == "ocr":
        _, x, y, w, h = targets[0]
        # Do not accept the prefix of an OCR line split into several pieces.
        for label, sx, sy, sw, sh in visual:
            if (_label(label) not in _EXIT and abs(sy+sh/2-y-h/2) < h*.55
                    and sx+sw > x and sx < x+w+h):
                return stop("conflicting_text")
    if custom and not context:
        return stop("context_missing")
    if not targets:
        return stop("ocr_unavailable" if details.get("ocrUnavailable") else "label_missing")
    _, x, y, w, h = targets[0]
    if raw != menu_ocr.pixels(hwnd, width, height):
        return stop("frame_changed")
    return left+int(x+w/2), top+int(y+h/2)


def _visible(windows):
    return {h for h, w in windows.items() if w["visible"] and w.get("class") not in instances._AUXILIARY}


def _standard_menu(cls):
    return cls == "#32768" or (re.match(r"^Qt\w*QWindow", cls)
                               and any(tag in cls for tag in ("Popup", "Tool", "SaveBits")))


def _new_popup(hdesk, pid, before, confirmation, timeout, *, custom=False):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        found = []
        pids = (pid,) if isinstance(pid, int) else pid
        windows = {h: w for p in pids for h, w in _windows(hdesk, p).items()}
        for h, win in windows.items():
            if h in before or not win["visible"]:
                continue
            cls = win["class"]
            if not re.match(r"^Qt\w*QWindow", cls) and cls != ("#32770" if confirmation else "#32768"):
                continue
            info = process.window_info(h)
            rect = info["rect"]
            if not confirmation and not _standard_menu(cls):
                # Custom Weixin menus can use a frameless Qt window with the app title.
                if (not custom or _label(info["title"]) not in {"", "微信", "weixin", "wechat"}
                        or not 80 <= rect[2]-rect[0] <= 560
                        or not 60 <= rect[3]-rect[1] <= 1000
                        or not (_user.GetWindowLongW(h, -16) & 0x80000000)):
                    continue
            if 40 <= rect[2]-rect[0] <= 1024 and 20 <= rect[3]-rect[1] <= 1440:
                found.append((h, rect))
        if len(found) == 1:
            return found[0]
        time.sleep(.08)
    return None


def _click(hdesk, pid, handle, popup, point, deadline):
    hwnd, rect = popup
    x, y = point
    if not (rect[0] <= x < rect[2] and rect[1] <= y < rect[3]):
        return False
    if hwnd not in _visible(_windows(hdesk, pid)) or process.window_info(hwnd)["rect"] != rect:
        return False
    if time.monotonic() >= deadline or _kernel.WaitForSingleObject(handle, 0) != 258:
        return False
    return input_chain.click_chain(x, y, hwnd_top=hwnd, order=["postmessage"])["landed"]


def _main(hwnd, info):
    if not info.get("visible") or not re.fullmatch(
            r"Qt\w*QWindowIcon|WeChatMainWndForPC|WeixinMainWndForPC", info["class"]):
        return False
    return _label(process.window_info(hwnd)["title"]) in {"微信", "wechat", "weixin"}


def _related(pid, handle, other, other_handle, tree):
    """An adjacent parent/child pair, same binary, ordered creation times."""
    if tree.get(other, (0,))[0] == pid:
        parent, child = handle, other_handle
    elif tree.get(pid, (0,))[0] == other:
        parent, child = other_handle, handle
    else:
        return False
    path = instances._image(parent)
    return bool(path and path == instances._image(child)
                and 0 < instances._created(parent) <= instances._created(child))


def _owners(hdesk, default, pid, handle, stack):
    owners = {pid: handle}
    primary = process.desktop_processes(default)
    tree = instances.snapshot()
    for other in process.desktop_processes(hdesk) - primary - {pid}:
        if tree.get(other, (0, ""))[1] not in _CLIENTS:
            continue
        candidate = _kernel.OpenProcess(0x101000, False, other)
        if candidate:
            stack.callback(_kernel.CloseHandle, candidate)
            if _related(pid, handle, other, candidate, tree):
                owners[other] = candidate
    return owners


def _select(windows):
    # Include receivers for collapsed icons even when Explorer cannot give a
    # rectangle. A shell-only target requires an independently registered icon.
    known = dict(tray.find(windows))
    found = []
    for h, w in windows.items():
        if h not in known and not tray.possible(w):
            continue
        icons = tray.registered(h)
        if icons or h in known:
            found.append((h, known.get(h, "shell"), icons))
    if len(found) > 1 and len({windows[h]["pid"] for h, _, _ in found}) == 1:
        registered = [item for item in found if item[2]]
        if len(registered) == 1:
            found = registered
    return found


def _main_menu(windows, details):
    candidates = [(h, w) for h, w in windows.items() if _main(h, w) and not _user.IsIconic(h)]
    if len(candidates) != 1:
        details["mainMenu"] = "not_visible" if not candidates else "ambiguous"
        return None
    hwnd, win = candidates[0]
    rect = process.window_info(hwnd)["rect"]
    l, t, r, b = rect
    # Accept buttons only in the navigation strip. Never infer one from coordinates
    # alone, and never treat message text as an exit command.
    try:
        buttons = popup_access.read_buttons(hwnd)
    except (OSError, RuntimeError):
        buttons = []
    labels = {"菜单", "主菜单", "更多", "设置及其他", "设置及其它", "更多选项",
              "menu", "mainmenu", "more", "settingsandmore"}
    points = [((x+w//2, y+h//2), enabled) for s, x, y, w, h, enabled in buttons
              if _label(s) in labels and 0 < w <= 120 and 0 < h <= 120
              and l <= x < l+(r-l)//5 and t+(b-t)//2 <= y < b]
    if len(points) == 1:
        if not points[0][1]:
            details["mainMenu"] = "disabled"
            return None
        details["mainMenu"] = "accessible"
        return win["pid"], (hwnd, rect), points[0][0]
    if not points:
        try:
            point = wechat_nav.menu_point(hwnd, rect)
        except (RuntimeError, OSError):
            point = None
        if point:
            details["mainMenu"] = "icon"
            return win["pid"], (hwnd, rect), point
    details["mainMenu"] = "unverified" if not points else "ambiguous"
    return None


class _PrimaryExit:
    """Internal only. No tool parameter or desktop string can select this route."""
    def __init__(self, desktop, pid, handle, guard):
        self.desktop, self.pid, self.handle, self.guard = desktop, pid, handle, guard


def _safe(hdesk, default, owners, deadline):
    if time.monotonic() >= deadline or not default:
        return False
    if isinstance(default, _PrimaryExit):
        if (hdesk != default.desktop or owners != {default.pid: default.handle}
                or not default.guard()):
            return False
    elif process.desktop_processes(default).intersection(owners):
        return False
    return (set(owners) <= process.desktop_processes(hdesk)
            and all(_kernel.WaitForSingleObject(h, 0) == 258 for h in owners.values()))


def _open_menu(hdesk, default, owners, windows, selected, deadline, details):
    before = _visible(windows)

    def wait():
        menu = _new_popup(hdesk, owners, before, False, min(1.5, deadline-time.monotonic()),
                          custom=not isinstance(default, _PrimaryExit))
        if menu:
            info = process.window_info_fast(menu[0])
            if info["pid"] in owners:
                details["customMenu"] = not _standard_menu(info["class"])
                return info["pid"], menu
        if changed():
            details["unexpectedPopup"] = True
        return None, None

    def changed():
        return any(_visible(_windows(hdesk, p)) - before for p in owners)

    if selected:
        hwnd, kind, icons = selected
        pid = windows[hwnd]["pid"]
        details.update(trayPid=pid, receiver=kind, registeredIcons=len(icons))
        if not isinstance(default, _PrimaryExit) and len(icons) == 1 and _safe(hdesk, default, owners, deadline):
            uid, rect = icons[0]
            def still_safe():
                return (_safe(hdesk, default, owners, deadline) and hwnd in _windows(hdesk, pid)
                        and not changed())

            if tray.right_click(hdesk, default, hwnd, uid, rect, still_safe):
                details["attempts"].append("shell_right_click")
                owner, menu = wait()
                if menu or changed():
                    return owner, menu
        if kind != "shell":
            width, height = dpi.primary_screen_size()
            uid, rect = icons[0] if icons else (0, None)
            x, y = width // 2, height // 2
            if rect and 0 < rect[2]-rect[0] <= 160 and 0 < rect[3]-rect[1] <= 160:
                x, y = (rect[0]+rect[2])//2, (rect[1]+rect[3])//2
            anchor = ((y & 0xffff) << 16) | (x & 0xffff)
            # Version 4 puts the icon ID in HIWORD(lParam). Older callbacks
            # expect it in wParam and some require a complete right click.
            events = [("tray_context", anchor, (uid << 16 | 0x007B,)),
                      ("tray_right_up", uid, (0x0205,))]
            if not isinstance(default, _PrimaryExit):
                events.append(("tray_right_click", uid, (0x0204, 0x0205)))
            for method, wp, messages in events:
                if changed():
                    details["unexpectedPopup"] = True
                    return None, None
                current = {h: w for p in owners for h, w in _windows(hdesk, p).items()}
                if (not _safe(hdesk, default, owners, deadline) or hwnd not in current
                        or current[hwnd]["pid"] != pid or _select(current) != [selected]):
                    details["instanceChanged"] = True
                    return None, None
                if all(_user.PostMessageW(hwnd, 0x8000 + 101, wp, event) for event in messages):
                    details["attempts"].append(method)
                    owner, menu = wait()
                    if menu or details.get("unexpectedPopup"):
                        return owner, menu
                else:
                    details["postFailed"] = True
                    return None, None

    if isinstance(default, _PrimaryExit):
        return None, None  # never search chat content or the active taskbar
    if changed():
        details["unexpectedPopup"] = True
        return None, None
    fresh = {h: w for p in owners for h, w in _windows(hdesk, p).items()}
    target = _main_menu(fresh, details)
    if target:
        pid, popup, point = target
        if (_safe(hdesk, default, owners, deadline) and not changed()
                and _click(hdesk, pid, owners[pid], popup, point, deadline)):
            details["attempts"].append("main_menu")
            return wait()
    return None, None


def _dismiss_tray(hdesk, default, owners, owner, windows, menu, deadline, details):
    # Only dismiss our own verified tray menu. No global keys or actions on
    # unknown windows, changed menus, warnings or disabled/ambiguous items.
    if (isinstance(default, _PrimaryExit) or not details.get("menuContext")
            or details.get("menuReason") not in {"label_missing", "ocr_unavailable", "label_incomplete"}
            or details["attempts"][-1] == "main_menu" or time.monotonic()+3 >= deadline
            or not _safe(hdesk, default, owners, deadline)):
        return False
    hwnd, rect = menu
    current = {h: w for p in owners for h, w in _windows(hdesk, p).items()}
    if (_visible(current) != _visible(windows) | {hwnd} or current[hwnd]["pid"] != owner
            or not _standard_menu(current[hwnd]["class"]) or process.window_info(hwnd)["rect"] != rect):
        return False
    if not input_chain.key_chain("escape", hwnd_top=hwnd, order=["postmessage"])["landed"]:
        return False
    until = min(deadline, time.monotonic()+.6)
    while _user.IsWindowVisible(hwnd) and time.monotonic() < until:
        time.sleep(.05)
    return not _user.IsWindowVisible(hwnd) and _safe(hdesk, default, owners, deadline)


def _exit(hdesk, default, pid, handle, deadline):
    if _image(handle) not in _CLIENTS:
        return dict(ok=False, exited=False, pid=pid, stage="not_wechat")
    if not default or pid in process.desktop_processes(default):
        return dict(ok=False, exited=False, pid=pid, stage="unsafe_desktop")
    with ExitStack() as stack:
        owners = _owners(hdesk, default, pid, handle, stack)
        return _attempt(hdesk, default, pid, owners, deadline)


def _attempt(hdesk, default, pid, owners, deadline):
    details = dict(attempts=[], exitClicked=False, checkedPids=sorted(owners))

    def result(stage, exited=False):
        return dict(ok=exited, exited=exited, pid=pid, stage=stage, **details)

    retry_until = min(deadline, time.monotonic() + .65)
    while True:
        windows = {h: w for p in owners for h, w in _windows(hdesk, p).items()}
        if not any(w["pid"] == pid for w in windows.values()):
            return result("wrong_desktop")
        found = _select(windows)
        if len(found) == 1 or time.monotonic() >= retry_until:
            break
        time.sleep(.12)
    details["trayCandidates"] = len(found)
    if len(found) > 1 or (found and len(found[0][2]) > 1):
        return result("tray_ambiguous")
    if not _safe(hdesk, default, owners, deadline):
        return result("instance_changed")
    owner, menu = _open_menu(hdesk, default, owners, windows, found[0] if found else None, deadline, details)
    if not menu:
        if details.get("instanceChanged"):
            return result("instance_changed")
        if details.get("unexpectedPopup"):
            return result("unexpected_popup")
        if details.get("postFailed"):
            return result("tray_post_failed")
        return result("menu_not_opened" if found or details["attempts"] else "tray_missing")

    def read():
        details["menuPid"] = owner
        time.sleep(.2)
        if not _safe(hdesk, default, owners, deadline):
            details["menuReason"] = "instance_changed"
            return None
        try:
            return _read_menu(*menu, full=True,
                              custom=details.get("customMenu", False), details=details,
                              allow_glyphs=not isinstance(default, _PrimaryExit))
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            details["menuReason"] = "read_failed"
            return None

    point = read()
    if not point and _dismiss_tray(hdesk, default, owners, owner, windows, menu, deadline, details):
        details["trayMenuReason"] = details.pop("menuReason")
        fresh = {h: w for p in owners for h, w in _windows(hdesk, p).items()}
        if _visible(fresh) != _visible(windows):
            return result("unexpected_popup")
        owner, menu = _open_menu(hdesk, default, owners, fresh, None, deadline, details)
        if details.get("unexpectedPopup"):
            return result("unexpected_popup")
        if menu:
            point = read()
        else:
            details["menuReason"] = "main_menu_unavailable"
    if not point:
        return result("exit_item_not_verified")
    before = _visible({h: w for p in owners for h, w in _windows(hdesk, p).items()})
    if before - _visible(windows) - {menu[0]}:
        return result("unexpected_popup")
    if not _safe(hdesk, default, owners, deadline) or not _click(
            hdesk, owner, owners[owner], menu, point, deadline):
        return result("menu_changed")
    details["exitClicked"] = True
    confirmed = False
    until = min(deadline, time.monotonic() + 7)
    while True:
        remaining = {p: h for p, h in owners.items() if _kernel.WaitForSingleObject(h, 0) != 0}
        if not remaining:
            return result("exited", True)
        if time.monotonic() >= until:
            details["remainingPids"] = sorted(remaining)
            return result("still_running")
        time.sleep(.1)
        if confirmed:
            continue
        prompts = [(p, d) for p in remaining if (d := _new_popup(hdesk, p, before, True, .06))]
        if not prompts:
            continue
        if len(prompts) != 1:
            return result("confirmation_required")
        p, dialog = prompts[0]
        time.sleep(.15)
        try:
            point = _target(popup_access.read_popup(dialog[0]), confirmation=True)
        except (RuntimeError, OSError):
            return result("confirmation_required")
        if _kernel.WaitForSingleObject(remaining[p], 0) == 0:
            continue
        if not point or not _safe(hdesk, default, remaining, deadline) or not _click(
                hdesk, p, remaining[p], dialog, point, deadline):
            return result("confirmation_required")
        confirmed = True


def run(hdesk, params):
    pid = params["pid"]
    handle = _kernel.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    if not handle:
        return dict(ok=False, exited=False, pid=pid, stage="pid_unavailable")
    try:
        return _exit(hdesk, params["default"], pid, handle, params["deadline"])
    finally:
        _kernel.CloseHandle(handle)
