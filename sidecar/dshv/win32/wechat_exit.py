"""Gracefully exit one Windows Weixin/WeChat client on a managed desktop."""
import ctypes as c
import ntpath
import re
import time
from contextlib import ExitStack

from . import dpi, input_chain, instances, menu_ocr, popup_access, process, wechat_tray as tray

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


def _read_menu(hwnd, rect, *, full=False):
    items = popup_access.read_popup(hwnd)
    # Exclude the popup's own accessible name. Never override disabled items.
    if any(_label(item[0]) in _EXIT | _SHORT for item in items[1:]):
        return _target(items[1:], full=full)
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    raw = menu_ocr.pixels(hwnd, width, height)
    lines = menu_ocr.recognize(raw, width, height)
    # Custom Qt menus sometimes expose no accessible children. OCR must read
    # the full app name, never a possibly truncated "退出登录" prefix.
    matches = []
    for line in lines:
        if not line or _label("".join(word[0] for word in line)) not in _EXIT:
            continue
        x = min(w[1] for w in line)
        y = min(w[2] for w in line)
        matches.append((left + int((x + max(w[1]+w[3] for w in line))/2),
                        top + int((y + max(w[2]+w[4] for w in line))/2)))
    if len(matches) == 1 and raw == menu_ocr.pixels(hwnd, width, height):
        return matches[0]
    return None


def _visible(windows):
    return {h for h, w in windows.items() if w["visible"]}


def _new_popup(hdesk, pid, before, confirmation, timeout):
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
            if not confirmation and cls != "#32768" and not any(tag in cls for tag in ("Popup", "Tool", "SaveBits")):
                continue
            rect = process.window_info(h)["rect"]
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


def _main_menu(windows):
    candidates = [(h, w) for h, w in windows.items() if _main(h, w) and not _user.IsIconic(h)]
    if len(candidates) != 1:
        return None
    hwnd, win = candidates[0]
    rect = process.window_info(hwnd)["rect"]
    l, t, r, b = rect
    # Accept buttons only in the navigation strip. Never infer one from coordinates
    # alone, and never treat message text as an exit command.
    try:
        buttons = popup_access.read_buttons(hwnd)
    except (OSError, RuntimeError):
        return None
    points = [(x+w//2, y+h//2) for s, x, y, w, h, enabled in buttons
              if enabled and _label(s) in {"菜单", "主菜单", "更多", "设置及其他", "menu", "mainmenu", "more"}
              and 0 < w <= 120 and 0 < h <= 120 and l <= x < l+(r-l)//5 and t+(b-t)//2 <= y < b]
    if len(points) == 1:
        return win["pid"], (hwnd, rect), points[0]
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
        menu = _new_popup(hdesk, owners, before, False, min(1.35, deadline-time.monotonic()))
        if menu:
            owner = process.window_info_fast(menu[0])["pid"]
            if owner in owners:
                return owner, menu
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
            anchor = ((height // 2) << 16) | (width // 2)
            # Prefer the Qt context event, then the legacy right-button release.
            for event, method in ((0x007B, "tray_context"), (0x0205, "tray_right_up")):
                if not _safe(hdesk, default, owners, deadline):
                    return pid, None
                current = _windows(hdesk, pid)
                if hwnd not in current or tray.receiver(hwnd, current[hwnd]) != kind:
                    return pid, None
                if changed():
                    return None, None
                if _user.PostMessageW(hwnd, 0x8000 + 101, anchor if event == 0x007B else 0, event):
                    details["attempts"].append(method)
                    owner, menu = wait()
                    if menu:
                        return owner, menu

    if isinstance(default, _PrimaryExit):
        return None, None  # never search chat content or the active taskbar
    target = _main_menu(windows)
    if target:
        pid, popup, point = target
        if (_safe(hdesk, default, owners, deadline) and not changed()
                and _click(hdesk, pid, owners[pid], popup, point, deadline)):
            details["attempts"].append("main_menu")
            return wait()
    return None, None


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
        return result("menu_not_opened" if found or details["attempts"] else "tray_missing")
    details["menuPid"] = owner
    time.sleep(.2)
    try:
        point = _read_menu(*menu, full=isinstance(default, _PrimaryExit) or details["attempts"][-1] == "main_menu")
    except (RuntimeError, OSError):
        return result("exit_item_not_verified")
    if not point:
        return result("exit_item_not_verified")
    before = _visible({h: w for p in owners for h, w in _windows(hdesk, p).items()})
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
