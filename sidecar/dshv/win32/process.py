"""Process + window operations on a (possibly non-foreground) desktop.

All window queries are desktop-scoped via EnumDesktopWindows, which works on
desktops that are not currently visible — that is how we prove a process is
really running inside our virtual desktop.
"""

import os
import time
from ctypes import byref, c_void_p, create_unicode_buffer, sizeof, windll, wintypes
from ctypes.wintypes import DWORD

from .defs import (
    CREATE_UNICODE_ENVIRONMENT,
    PROCESS_INFORMATION,
    PROCESS_QUERY_LIMITED_INFORMATION,
    PROCESS_TERMINATE,
    RECT,
    STARTUPINFOW,
    WNDENUMPROC,
)
from .desktop import DesktopError

user32 = windll.user32
kernel32 = windll.kernel32
kernel32.OpenProcess.argtypes = [DWORD, wintypes.BOOL, DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.TerminateProcess.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, DWORD]
kernel32.WaitForSingleObject.restype = DWORD
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, c_void_p]
kernel32.GetExitCodeProcess.restype = wintypes.BOOL

# Keep process handles, rather than stale PIDs, until desktop closure. Applications
# can close their last window while their process still keeps the desktop alive.
_LAUNCHED_PROCESSES: dict[str, dict[int, int]] = {}


def _last_error() -> int:
    return kernel32.GetLastError()


def create_process_on_desktop(
    desktop_name: str,
    exe_path: str,
    args: str = "",
    cwd: str | None = None,
    wait_window_ms: int = 0,
    *,
    track: bool = True,
):
    """CreateProcessW with STARTUPINFO.lpDesktop = desktop_name.

    Returns dict(pid, hwnd, title, window_ready, elapsed_ms, window_rect).
    Child processes started by the child inherit the same desktop automatically.
    """
    kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.BOOL,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.LPCWSTR,
        c_void_p,   # STARTUPINFOW* (wintypes lacks LPSTARTUPINFOW in CPython)
        c_void_p,   # PROCESS_INFORMATION*
    ]
    kernel32.CreateProcessW.restype = wintypes.BOOL

    si = STARTUPINFOW()
    si.cb = sizeof(si)
    si.lpDesktop = _wptr(desktop_name)
    pi = PROCESS_INFORMATION()

    cmdline = f'"{exe_path}"{(" " + args) if args else ""}'
    t0 = time.perf_counter()
    ok = kernel32.CreateProcessW(
        None,  # let Windows parse the exe path from the command line
        cmdline,
        None,
        None,
        False,
        0,
        None,
        cwd,
        byref(si),
        byref(pi),
    )
    if not ok:
        err = _last_error()
        raise DesktopError(f"CreateProcessW({cmdline!r}) failed (winerror={err})", err)

    from .desktop import open_desktop, close_desktop
    from .defs import DESKTOP_READ_OBJECTS, DESKTOP_ENUMERATE

    pid = pi.dwProcessId
    if track:
        _LAUNCHED_PROCESSES.setdefault(desktop_name.casefold(), {})[pid] = pi.hProcess
    kernel32.CloseHandle(pi.hThread)
    hwnd = 0
    window_pid = None
    title = ""
    rect = None
    # EnumDesktopWindows needs a desktop HANDLE, not the name.
    hdesk = open_desktop(desktop_name, DESKTOP_READ_OBJECTS | DESKTOP_ENUMERATE)
    deadline = time.perf_counter() + wait_window_ms / 1000.0 if wait_window_ms > 0 else 0
    try:
        if wait_window_ms > 0 and hdesk:
            while True:
                hwnd, title, rect, window_pid = _find_first_window_of_pid(hdesk, pid, pi.hProcess)
                if hwnd:
                    break
                if time.perf_counter() >= deadline:
                    break
                time.sleep(0.2)
    finally:
        if hdesk:
            close_desktop(hdesk)
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    exit_code = DWORD()
    exited = (kernel32.WaitForSingleObject(pi.hProcess, 0) == 0 and
              kernel32.GetExitCodeProcess(pi.hProcess, byref(exit_code)))
    if not track:
        kernel32.CloseHandle(pi.hProcess)
    return {
        "pid": pid,
        "windowPid": window_pid,
        "exitCode": exit_code.value if exited else None,
        "stage": ("child_window" if window_pid != pid else "window_ready") if hwnd else
                 ("launcher_exited" if exited else "window_timeout" if wait_window_ms else "launched"),
        "hwnd": hwnd or None,
        "title": title or None,
        "windowReady": bool(hwnd),
        "windowRect": list(rect) if rect else None,
        "elapsedMs": elapsed_ms,
    }


def _wptr(s: str):
    from ctypes import c_wchar_p

    return c_wchar_p(s)


def enumerate_desktop_windows(desktop_handle):
    """Top-level HWNDs on the given desktop (int handle from OpenDesktopW)."""
    user32.EnumDesktopWindows.argtypes = [
        wintypes.HANDLE,
        WNDENUMPROC,
        wintypes.LPARAM,
    ]
    user32.EnumDesktopWindows.restype = wintypes.BOOL
    handles: list[int] = []

    def _cb(hwnd, _l) -> bool:
        handles.append(hwnd)
        return True

    cb = WNDENUMPROC(_cb)
    user32.EnumDesktopWindows(desktop_handle, cb, 0)
    return handles


def window_info(hwnd: int):
    """(class, title, visible, rect) for a window handle."""
    cls_buf = create_unicode_buffer(260)
    user32.GetClassNameW(hwnd, cls_buf, 260)
    title_buf = create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, title_buf, 512)
    r = RECT()
    user32.GetWindowRect(hwnd, byref(r))
    return {
        "class": cls_buf.value,
        "title": title_buf.value,
        "visible": bool(user32.IsWindowVisible(hwnd)),
        "rect": [r.left, r.top, r.right, r.bottom],
    }


def desktop_processes(desktop_handle):
    """Set of PIDs that own top-level windows on this desktop."""
    pids = set()
    for hwnd in enumerate_desktop_windows(desktop_handle):
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, byref(pid))
        if pid.value:
            pids.add(pid.value)
    return pids


_SHELL_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "TaskListThumbnailWnd", "ForegroundStaging", "SysShadow",
}


def shell_pids() -> set:
    """桌面 shell 相关进程 PID 集合（explorer 等）+ 自身进程，不得被 terminate。

    GetShellWindow 拿到 explorer 的 shell 顶层窗（Progman/WorkerW），
    取其 PID 加入排除集。再排除自身进程。
    """
    import os as _os
    pids = set()
    try:
        shell_hwnd = user32.GetShellWindow()
        if shell_hwnd:
            pid = DWORD()
            user32.GetWindowThreadProcessId(shell_hwnd, byref(pid))
            if pid.value:
                pids.add(int(pid.value))
    except Exception:
        pass
    pids.add(_os.getpid())
    return pids


def window_info_fast(hwnd: int) -> dict:
    """轻量版窗口查询（大脑 1527ba854fe1 F1）：只做内核本地查询，
    禁 GetWindowTextW/GetWindowRect 等跨线程消息调用（冻结桌面会阻塞）。
    killable_pids 专用；其它调用点继续用原 window_info。
    """
    cls = ""
    vis = False
    pid = 0
    try:
        buf = create_unicode_buffer(260)
        user32.GetClassNameW(hwnd, buf, 260)
        cls = buf.value
    except Exception:
        cls = ""
    try:
        vis = bool(user32.IsWindowVisible(hwnd))
    except Exception:
        vis = False
    try:
        p = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, byref(p))
        pid = int(p.value or 0)
    except Exception:
        pid = 0
    return {"hwnd": hwnd, "class": cls, "visible": vis, "pid": pid}


def killable_pids(hdesk) -> set:
    """枚举桌面上所有顶层窗，收集 PID，过滤掉 shell 类与自身。

    与 desktop_processes 的差异：跳过 _SHELL_CLASSES 类名的顶层窗，
    并额外排除 shell_pids() 返回的 PID。用于所有"杀桌面上进程"路径。
    （大脑 1527ba854fe1 F1：改用 window_info_fast 本地查询，
    冻结桌面上 close 不再因 GetWindowTextW 挂死）
    """
    excluded = shell_pids()
    out = set()
    for h in enumerate_desktop_windows(hdesk):
        info = window_info_fast(h)
        if not info["class"]:
            continue
        if info["class"] in _SHELL_CLASSES:
            continue
        pid = info["pid"]
        if pid and pid not in excluded:
            out.add(pid)
    return out


def _find_first_window_of_pid(desktop_handle, pid, handle, timeout_s=1.0):
    """Bound window probes; a launcher may already have handed off to its child."""
    import threading
    from .instances import launched_window

    result = []
    def probe():
        win = launched_window(desktop_handle, pid, handle)
        if win:
            info = window_info(win["hwnd"])
            if info["visible"] and window_info_fast(win["hwnd"])["pid"] == win["pid"]:
                result.append((win["hwnd"], info["title"], info["rect"], win["pid"]))

    thread = threading.Thread(target=probe, daemon=True)
    thread.start()
    thread.join(timeout_s)
    return result[0] if result else (0, "", None, None)


def remaining_pids(name):
    from .desktop import open_desktop, close_desktop
    h = open_desktop(name)
    try:
        return busy_pids(name, h, None) if h else set()
    finally:
        if h:
            close_desktop(h)


def busy_pids(name, hdesk, shell_pid):
    """Protect even hidden windows and launched processes without a GUI."""
    from .instances import window_state
    tracked = _LAUNCHED_PROCESSES.get(name.casefold(), {})
    active = {pid for pid, handle in tracked.items()
              if kernel32.WaitForSingleObject(handle, 0) != 0}
    if not hdesk:
        return active
    windows = [window_state(hwnd) for hwnd in enumerate_desktop_windows(hdesk)]
    active.update(w["pid"] for w in windows if w["pid"] and w["pid"] != os.getpid())
    if (shell_pid in tracked and
            any(w["pid"] == shell_pid and w["class"] == "Shell_TrayWnd" for w in windows)
            and not any(w["pid"] == shell_pid and w["visible"] and w["class"] not in
                        _SHELL_CLASSES | {"Shell_SecondaryTrayWnd"} for w in windows)):
        active.discard(shell_pid)
    return active


def release_idle(name, shell_pid, excluded):
    """Release exited handles. Only the private shell we launched may be stopped."""
    handles = _LAUNCHED_PROCESSES.get(name.casefold(), {})
    results = {}
    for pid, handle in list(handles.items()):
        if kernel32.WaitForSingleObject(handle, 0) == 0:
            results[pid] = 0
        elif pid == shell_pid and pid not in excluded:
            results[pid] = _terminate_and_wait(handle)
        else:
            continue
        if results[pid] == 0:
            kernel32.CloseHandle(handle)
            del handles[pid]
    if not handles:
        _LAUNCHED_PROCESSES.pop(name.casefold(), None)
    return results


def terminate_pids(pids) -> dict:
    """TerminateProcess on each pid; returns {pid: exit_code_or_None}."""
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    results = {}
    for pid in pids:
        h = kernel32.OpenProcess(PROCESS_TERMINATE | 0x00100000, False, pid)
        if not h:
            results[pid] = None
            continue
        results[pid] = _terminate_and_wait(h)
        kernel32.CloseHandle(h)
    return results


def _terminate_and_wait(handle):
    if kernel32.WaitForSingleObject(handle, 0) == 0:
        return 0
    if kernel32.TerminateProcess(handle, 0) and kernel32.WaitForSingleObject(handle, 3000) == 0:
        return 0
    return None


def terminate_launched(desktop_name: str, excluded: set) -> dict:
    processes = _LAUNCHED_PROCESSES.get(desktop_name.casefold(), {})
    results = {}
    for pid, handle in list(processes.items()):
        if pid in excluded:
            continue
        results[pid] = _terminate_and_wait(handle)
        if results[pid] == 0:
            kernel32.CloseHandle(handle)
            del processes[pid]
    if not processes:
        _LAUNCHED_PROCESSES.pop(desktop_name.casefold(), None)
    return results


def close_pids_gently(pids, timeout_ms: int = 3000):
    """Terminate, wait, re-terminate anything still alive. Returns survivors."""
    killed = terminate_pids(pids)
    deadline = time.perf_counter() + timeout_ms / 1000.0
    alive = set(pids)
    while alive and time.perf_counter() < deadline:
        still = set()
        for pid in alive:
            h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if h:
                code = wintypes.DWORD(0xFFFFFFFF)
                ok = kernel32.GetExitCodeProcess(h, byref(code))
                kernel32.CloseHandle(h)
                if ok and code.value != 0xFFFFFFFF:
                    continue  # exited
                still.add(pid)
            else:
                # open failed -> likely exited (or access issue); treat as exited
                pass
        alive = still
        if alive:
            terminate_pids(alive)
            time.sleep(0.3)
    return alive
