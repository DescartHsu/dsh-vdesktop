"""One-way primary exit for owner requests and opt-in schedules. The main desktop is never a tool target."""
import ctypes as c
from ctypes import wintypes as wt
import os
import re
import time
import winreg

from .. import __version__
from . import capture_dual as cap, desktop, instances, popup_access, process, wechat_exit as wx

_user = c.WinDLL("user32", use_last_error=True)
_user.GetWindow.argtypes = [wt.HWND, wt.UINT]
_user.GetWindow.restype = wt.HWND
_LOGIN = {"进入微信", "進入微信", "enterwechat", "enterweixin", "扫码登录",
          "切换账号", "切换帐号", "switchaccount", "使用其他账号"}
_kernel = c.WinDLL("kernel32", use_last_error=True)
_kernel.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
_kernel.CreateMutexW.restype = wt.HANDLE
_LOCK = r"Local\dsh-vdesktop-wechat-switch-v1"


def _acquire():
    c.set_last_error(0)
    lock = _kernel.CreateMutexW(None, False, _LOCK)
    if lock and c.get_last_error() == 183:  # another host has a live switch
        process.kernel32.CloseHandle(lock)
        return None
    return lock


def _installed(exe):
    if (not isinstance(exe, str) or not re.match(r"^[a-z]:\\", exe, re.I)
            or os.path.basename(exe).casefold() not in wx._CLIENTS or not os.path.isfile(exe)):
        return False
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for client in ("Weixin", "WeChat"):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                try:
                    with winreg.OpenKey(root, "Software\\Tencent\\" + client, 0,
                                        winreg.KEY_READ | view) as key:
                        folder = winreg.QueryValueEx(key, "InstallPath")[0]
                    expected = os.path.join(folder, client + ".exe")
                    if os.path.normcase(expected) == os.path.normcase(exe):
                        return True
                except (OSError, TypeError):
                    pass
    return False


def _clients(hdesk):
    tree = instances.snapshot()
    if not tree:
        raise RuntimeError("process snapshot unavailable")
    return {pid for pid in process.desktop_processes(hdesk)
            if tree.get(pid, (0, ""))[1] in wx._CLIENTS}


def _other_client():
    for name in desktop.enumerate_desktops():
        if not name.casefold().startswith("dshv-"):
            continue
        h = desktop.open_desktop(name)
        if not h:
            return True
        try:
            if _clients(h):
                return True
        finally:
            desktop.close_desktop(h)
    return False


def _primary_owner(hdesk, clients):
    """Ignore only verified child processes with nothing but Windows helper windows."""
    if len(clients) == 1:
        return next(iter(clients))
    windows = {pid: wx._windows(hdesk, pid) for pid in clients}
    candidates = [pid for pid, items in windows.items()
                  if any(w["class"] not in instances._AUXILIARY for w in items.values())]
    if len(candidates) != 1:
        return None
    pid = candidates[0]
    tree = instances.snapshot()
    handle = process.kernel32.OpenProcess(0x101000, False, pid)
    if not handle:
        return None
    try:
        for child in clients - {pid}:
            if (tree.get(child, (0,))[0] != pid or not windows[child]
                    or any(w["class"] not in instances._AUXILIARY for w in windows[child].values())):
                return None
            other = process.kernel32.OpenProcess(0x101000, False, child)
            if not other:
                return None
            try:
                if not wx._related(pid, handle, child, other, tree):
                    return None
            finally:
                process.kernel32.CloseHandle(other)
        return pid
    finally:
        process.kernel32.CloseHandle(handle)


def _foreground(pid):
    foreground = process.user32.GetForegroundWindow()
    return bool(foreground and process.window_info_fast(foreground)["pid"] == pid)


def _visible(windows):
    return {h: w for h, w in windows.items() if instances.window_state(h)["visible"]
            and not wx.tray.receiver(h, w)}


def _login(hwnd, info):
    if not wx._main(hwnd, info) or process.user32.IsIconic(hwnd):
        return False
    l, t, r, b = process.window_info(hwnd)["rect"]
    return (0 < r-l <= 750 and 0 < b-t <= 1050
            and any(wx._label(text) in _LOGIN and w > 0 and h > 0
                    and l <= x+w//2 < r and t <= y+h//2 < b
                    for text, x, y, w, h, _ in popup_access.read_buttons(hwnd)))


def _notice(hwnd, login):
    """Only an informational, already-signed-out dialog. Never accept a question."""
    info = process.window_info(hwnd)
    native = info["class"] == "#32770"
    if (not (native or re.fullmatch(r"Qt\w*QWindow\w*", info["class"]))
            or wx._label(info["title"]) not in {"", "微信", "wechat", "weixin"}
            or not process.user32.IsWindowEnabled(hwnd) or process.user32.IsIconic(hwnd)):
        return None
    owner = _user.GetWindow(hwnd, 4)  # GW_OWNER; some frameless Qt dialogs have no owner.
    thread = process.user32.GetWindowThreadProcessId(hwnd, None)
    if (owner and owner != login) or (not owner and (
            not thread or thread != process.user32.GetWindowThreadProcessId(login, None))):
        return None
    rows = popup_access.read_popup(hwnd)
    buttons = popup_access.read_buttons(hwnd)
    if len(buttons) != 1 or buttons[0] not in rows[1:]:
        return None
    text, x, y, w, h, enabled = buttons[0]
    if not enabled or wx._label(text) not in {"ok", "确定"} or w <= 0 or h <= 0:
        return None
    # A native message box may expose both a child and its identical MSAA proxy.
    labels = [wx._label(row[0]) for row in dict.fromkeys(rows) if row[0].strip() and row != buttons[0]
              and wx._label(row[0]) not in {"微信", "wechat", "weixin"}]
    if labels not in (["已退出微信登录"], ["已退出微信登录。"]):
        return None
    l, t, r, b = info["rect"]
    if not (l <= x < x+w <= r and t <= y < y+h <= b):
        return None
    button = None
    if native:
        # Windows can assign IDCANCEL even to a single OK button. Match the
        # actual control, accessible name and bounds instead of a command ID.
        children = [h for h in wx.tray._children(hwnd) if process.window_info_fast(h)["class"] == "Button"]
        if len(children) != 1:
            return None
        button = children[0]
        control = process.window_info(button)
        if (not control["visible"] or not process.user32.IsWindowEnabled(button)
                or control["title"] != text or control["rect"] != [x, y, x+w, y+h]):
            return None
    return button, (hwnd, info["rect"]), (x+w//2, y+h//2)


def _exit_login(hdesk, pid, handle, visible, guard, deadline):
    """No tray. Only dismiss the exact notice, then re-identify the same login."""
    def unchanged(expected):
        windows = wx._windows(hdesk, pid)
        return (not wx._select(windows) and _visible(windows) == expected
                and guard() and not _foreground(pid) and time.monotonic() < deadline)

    logins = [h for h, w in visible.items() if _login(h, w)]
    if len(logins) != 1:
        return dict(stage="primary_login_unverified")
    login = logins[0]
    if len(visible) == 2:
        dialog = next(h for h in visible if h != login)
        notice = _notice(dialog, login)
        if not notice:
            return dict(stage="primary_notice_unverified")
        if (not _login(login, visible[login]) or _notice(dialog, login) != notice
                or not unchanged(visible)):
            return dict(stage="primary_changed")
        button, popup, point = notice
        if button:
            sent = (process.user32.IsChild(dialog, button) and process.window_info_fast(button)["pid"] == pid
                    and process.user32.PostMessageW(button, 0x00F5, 0, 0))  # BM_CLICK
        else:
            sent = wx._click(hdesk, pid, handle, popup, point, deadline)
        if not sent:
            return dict(stage="primary_notice_pending")
        until = min(deadline, time.monotonic()+3)
        while process.user32.IsWindowVisible(dialog):
            if time.monotonic() >= until:
                return dict(stage="primary_notice_pending")
            time.sleep(.08)
        if process.kernel32.WaitForSingleObject(handle, 150) == 0:
            return dict(exited=True, method="signed_out_notice")

    remaining = {login: visible[login]}
    if (not unchanged(remaining) or not process.user32.IsWindowEnabled(login)
            or not _login(login, remaining[login]) or not unchanged(remaining)):
        return dict(stage="primary_changed")
    if process.user32.PostMessageW(login, 0x0010, 0, 0):  # WM_CLOSE, never click a login action
        wait_ms = max(0, min(6000, int((deadline-time.monotonic())*1000)))
        if process.kernel32.WaitForSingleObject(handle, wait_ms) == 0:
            return dict(exited=True, method="signed_out_notice" if len(visible) == 2 else "login_window")
    return dict(stage="primary_login_still_running")


def _exit_primary(hdesk, params):
    # Logged-in clients still require one known tray and a verified menu label.
    pid, exe = params["pid"], params["exe"]
    handle = process.kernel32.OpenProcess(0x101000, False, pid)
    if not handle:
        return dict(stage="primary_ambiguous", reason="process_unavailable")
    try:
        def guard():
            return (process.kernel32.WaitForSingleObject(handle, 0) == 258
                    and instances._image(handle) == exe and _primary_owner(hdesk, _clients(hdesk)) == pid
                    and instances._created(handle) == params["started"] != 0)
        if not guard():
            return {"stage": "primary_changed"}
        windows = wx._windows(hdesk, pid)
        visible = _visible(windows)
        if _foreground(pid) or len(visible) > 2:
            return {"stage": "primary_busy"}
        targets = wx._select(windows)
        if not targets and visible:
            try:
                return _exit_login(hdesk, pid, handle, visible, guard, params["deadline"])
            except (OSError, RuntimeError):
                return {"stage": "primary_login_unverified"}
        if len(visible) > 1 or any(not wx._main(h, w) for h, w in visible.items()):
            return {"stage": "primary_busy"}
        if len(targets) != 1 or targets[0][1] == "shell":
            return dict(stage="primary_ambiguous", reason="tray_not_unique" if targets else "tray_missing")
        scope = wx._PrimaryExit(hdesk, pid, handle, guard)
        return wx._attempt(hdesk, scope, pid, {pid: handle}, params["deadline"])
    finally:
        process.kernel32.CloseHandle(handle)


def _enter(hdesk, params):
    """At most one exact saved-account action. Never type, scan or confirm."""
    pid, exe, started = params["pid"], params["exe"], params["started"]
    handle = process.kernel32.OpenProcess(0x101000, False, pid)
    if not handle:
        return "instance_changed"
    try:
        def valid():
            return (instances._image(handle) == exe and instances._created(handle) == started != 0
                    and hdesk != params["primary"] and _clients(hdesk) == {pid}
                    and not _clients(params["primary"])
                    and time.monotonic() < params["deadline"])
        while valid():
            windows = [(h, w) for h, w in wx._windows(hdesk, pid).items()
                       if instances.window_state(h)["visible"] and not wx.tray.receiver(h, w)]
            if len(windows) == 1:
                hwnd, info = windows[0]
                if not wx._main(hwnd, info) or process.user32.IsIconic(hwnd):
                    return "check_window"
                rect = process.window_info(hwnd)["rect"]
                if rect[2]-rect[0] > 750 or rect[3]-rect[1] > 1050:
                    return "check_window"
                buttons = popup_access.read_buttons(hwnd)
                points = [(x+w//2, y+h//2) for text, x, y, w, h, enabled in buttons
                          if enabled and w > 0 and h > 0 and wx._label(text) in
                          {"进入微信", "進入微信", "enterwechat", "enterweixin"}]
                if len(points) == 1 and valid() and buttons == popup_access.read_buttons(hwnd) and wx._click(
                        hdesk, pid, handle, (hwnd, rect), points[0], params["deadline"]):
                    return "enter_clicked"
                if len(points) > 1:
                    return "check_window"
            time.sleep(.2)
        return "check_window"
    finally:
        process.kernel32.CloseHandle(handle)


def _identity(pid, exe):
    handle = process.kernel32.OpenProcess(0x101000, False, pid)
    if not handle:
        return 0
    try:
        if instances._image(handle) == exe and process.kernel32.WaitForSingleObject(handle, 0) == 258:
            return instances._created(handle)
        return 0
    finally:
        process.kernel32.CloseHandle(handle)


def _close_login(hdesk, state):
    """Close only a verified uncompleted login, never a chat or confirmation."""
    pid = state["pid"]
    windows = wx._windows(hdesk, pid)
    if wx.tray.find(windows):
        return False
    visible = [(h, w) for h, w in windows.items() if instances.window_state(h)["visible"]]
    if len(visible) != 1:
        return False
    hwnd, info = visible[0]
    if not _login(hwnd, info):
        return False
    if (_clients(hdesk) != {pid} or _identity(pid, state["exe"]) != state["started"]
            or hwnd not in wx._windows(hdesk, pid) or time.monotonic() >= state["deadline"]):
        return False
    if not process.user32.PostMessageW(hwnd, 0x0010, 0, 0):
        return False
    while time.monotonic() < state["deadline"]:
        if not _identity(pid, state["exe"]):
            return True
        time.sleep(.1)
    return False


def _running_path(pid):
    handle = process.kernel32.OpenProcess(0x101000, False, pid)
    if not handle:
        return None
    try:
        return instances._image(handle)
    finally:
        process.kernel32.CloseHandle(handle)


def _quit_primary(primary, exe=None):
    if not primary:
        return dict(stage="primary_unavailable")
    clients = _clients(primary)
    if not clients:
        return dict(stage="primary_not_running")
    pid = _primary_owner(primary, clients)
    if not pid:
        return dict(stage="primary_ambiguous", reason="multiple_clients")
    if exe is None:
        exe = _running_path(pid)
        if not _installed(exe):
            return dict(stage="invalid_client")
    started = _identity(pid, exe)
    if not started:
        return dict(stage="primary_ambiguous", reason="identity_unverified")
    result = cap._input_via_worker("Default", primary, _exit_primary, dict(
        pid=pid, exe=exe, started=started, deadline=time.monotonic()+17), timeout_s=19)
    if result.get("exited"):
        return dict(stage="primary_exited" if not _clients(primary) else "primary_changed",
                    method=result.get("method", "tray"))
    reason = result["stage"]
    return dict(stage=reason if reason.startswith("primary_") else "primary_exit_failed",
                reason=result.get("reason", reason))


class Switch:
    def __init__(self, create, exit_client, primary, sessions):
        self.create = create
        self.exit_client = exit_client
        self.primary = primary
        self.sessions = sessions
        self.active = None
        self.last_primary_exit = None

    def _quit(self, primary, exe=None):
        try:
            outcome = _quit_primary(primary, exe)
        except Exception:
            outcome = dict(stage="primary_exit_failed")
        self.last_primary_exit = dict(
            version=__version__, at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            source="owner" if exe is None else "schedule",
            **{k: outcome[k] for k in ("stage", "reason", "method") if k in outcome})
        return outcome

    def _release(self):
        active, self.active = self.active, None
        if active:
            process.kernel32.CloseHandle(active["lock"])

    def exit_primary(self, p):
        # The owner may already have an open virtual login page. Touch only Default.
        if p != {}:
            return dict(stage="invalid_request")
        lock = None if self.active else _acquire()
        if not lock:
            return dict(stage="wechat_switch_busy")
        try:
            return self._quit(self.primary())
        except Exception:
            return dict(stage="primary_exit_failed")
        finally:
            process.kernel32.CloseHandle(lock)

    def start(self, p):
        name, token, exe = p.get("name"), p.get("token"), p.get("exe")

        def blocked(stage, **details):
            return dict(name=name, stage=stage, created=False, launched=False, windowReady=False,
                        wechatSwitch=dict(active=False, stage=stage, **details))

        if self.active:
            return blocked("wechat_switch_busy")
        if (not isinstance(name, str) or not re.fullmatch(r"dshv-[^\\/\0]+", name, re.I)
                or not isinstance(token, str) or not token or p.get("args") or not _installed(exe)):
            return blocked("invalid_client")
        wait = p.get("waitWindowMs", 5000)
        if type(wait) is not int or not 0 <= wait <= 20000 or type(p.get("withShell", True)) is not bool:
            return blocked("invalid_request")
        lock = _acquire()
        if not lock:
            return blocked("wechat_switch_busy")
        exe = os.path.normcase(exe)
        self.active = state = dict(lock=lock, name=name, token=token, exe=exe, primaryExited=False)
        keep = False
        try:
            primary = self.primary()
            if (not primary or name.casefold() in {n.casefold() for n in desktop.enumerate_desktops()}
                    or name.casefold() in {n.casefold() for n in self.sessions} or _other_client()):
                return blocked("conflict")
            outcome = self._quit(primary, exe)
            if outcome["stage"] not in ("primary_exited", "primary_not_running"):
                return blocked(**outcome)
            state["primaryExited"] = outcome["stage"] == "primary_exited"
            if _clients(primary) or _other_client():
                return blocked("conflict", primaryExited=state["primaryExited"])
            args = dict(name=name, exe=exe, _scheduled=True, withShell=p.get("withShell", True),
                        waitWindowMs=p.get("waitWindowMs", 5000))
            result = self.create(args)
            if not result.get("created") or not result.get("cleanupToken"):
                return blocked("conflict", primaryExited=state["primaryExited"])
            current = result.get("windowPid") or result["pid"]
            state.update(pid=current, started=_identity(current, exe))
            enter = "check_window"
            if state["started"]:
                # Reuse the session's handle: its input worker outlives this call.
                hdesk = self.sessions.get(name)
                if hdesk:
                    try:
                        params = dict(pid=current, exe=exe, started=state["started"],
                                      primary=primary, deadline=time.monotonic()+4)
                        enter = cap._input_via_worker(name, hdesk, _enter, params, timeout_s=6)
                    except Exception:
                        pass
            keep = True
            result["wechatSwitch"] = dict(active=True, stage="virtual_started", login=enter,
                                           primaryExited=state["primaryExited"])
            return result
        except Exception:
            return blocked("switch_failed", primaryExited=state["primaryExited"])
        finally:
            if not keep:
                self._release()

    def finish(self, p):
        state = self.active
        if not state or p.get("token") != state["token"] or p.get("name") != state["name"]:
            return dict(stage="not_owned", virtualExited=False)
        try:
            pid, exe = state["pid"], state["exe"]
            hdesk = desktop.open_desktop(state["name"])
            try:
                clients = _clients(hdesk) if hdesk else set()
                if clients:
                    if (clients != {pid} or not state["started"]
                            or _identity(pid, exe) != state["started"]):
                        return dict(stage="virtual_still_running", virtualExited=False, reason="instance_changed")
                    result = self.exit_client(dict(desktop=state["name"], pid=pid))
                    if result.get("stage") == "tray_missing" and state["name"] in self.sessions:
                        closed = cap._input_via_worker(state["name"], self.sessions[state["name"]],
                            _close_login, dict(state, deadline=time.monotonic()+4), timeout_s=6)
                        if closed:
                            result = dict(exited=True)
                    if not result.get("exited"):
                        return dict(stage="virtual_still_running", virtualExited=False, reason=result["stage"])
            finally:
                if hdesk:
                    desktop.close_desktop(hdesk)
            if state["started"] and _identity(pid, exe) == state["started"]:
                return dict(stage="virtual_still_running", virtualExited=False)
            return dict(stage="finished", virtualExited=True)
        except Exception:
            return dict(stage="virtual_exit_unconfirmed", virtualExited=False)
        finally:
            self._release()
