"""Desktop-scoped, read-only discovery. Do not attach to inspected desktops."""
import ctypes as c
from ctypes import wintypes as w
import ntpath
import os
import shutil

from . import desktop, process
from .defs import PROCESS_QUERY_LIMITED_INFORMATION, RECT


class _ProcessEntry(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD),
        ("heap", c.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
        ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD),
        ("exe", w.WCHAR * 260),
    ]


_k = c.WinDLL("kernel32", use_last_error=True)
_k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
_k.CreateToolhelp32Snapshot.restype = w.HANDLE
for _fn in (_k.Process32FirstW, _k.Process32NextW):
    _fn.argtypes = [w.HANDLE, c.POINTER(_ProcessEntry)]
_k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
_k.GetProcessTimes.argtypes = [w.HANDLE] + [c.POINTER(c.c_ulonglong)] * 4


def snapshot():
    """PID -> (parent PID, basename). Never infer ownership from just a basename."""
    handle = _k.CreateToolhelp32Snapshot(2, 0)
    if handle == c.c_void_p(-1).value:
        return {}
    try:
        result = {}
        entry = _ProcessEntry()
        entry.size = c.sizeof(entry)
        valid = _k.Process32FirstW(handle, c.byref(entry))
        while valid:
            result[entry.pid] = (entry.parent, entry.exe.casefold())
            valid = _k.Process32NextW(handle, c.byref(entry))
        return result
    finally:
        process.kernel32.CloseHandle(handle)


def _created(handle):
    times = [c.c_ulonglong() for _ in range(4)]
    if _k.GetProcessTimes(handle, *(c.byref(v) for v in times)):
        return times[0].value
    return 0


def _image(handle):
    buf = c.create_unicode_buffer(32768)
    size = w.DWORD(len(buf))
    if _k.QueryFullProcessImageNameW(handle, 0, buf, c.byref(size)):
        return ntpath.normcase(buf.value)
    return None


def _descendant(pid, root, tree):
    seen = set()
    while pid and pid not in seen:
        seen.add(pid)
        pid = tree.get(pid, (0, ""))[0]
        if pid == root:
            return True
    return False


_AUXILIARY = {"SysShadow", "tooltips_class32", "UAC_InputIndicatorOverlayWnd",
              "UAC Input Indicator", "IME", "MSCTFIME UI"}


def window_state(hwnd):
    info = process.window_info_fast(hwnd)
    rect = RECT()
    visible = (info["visible"] and info["class"] not in _AUXILIARY
               and "TrayIconMessageWindowClass" not in info["class"]
               and process.user32.GetWindowRect(hwnd, c.byref(rect))
               and rect.right - rect.left > 4 and rect.bottom - rect.top > 4)
    info["visible"] = bool(visible)
    info["minimized"] = bool(visible and process.user32.IsIconic(hwnd))
    return info


def launched_window(hdesk, root, handle):
    """The root handle remains open even when a launcher exits immediately."""
    candidates = [w for hwnd in process.enumerate_desktop_windows(hdesk)
                  if (w := window_state(hwnd))["visible"]]
    for win in candidates:
        if win["pid"] == root:
            return win
    if not candidates:
        return None
    tree = snapshot()
    started = _created(handle)
    for win in candidates:
        pid = win["pid"]
        if not started or not _descendant(pid, root, tree):
            continue
        child = process.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if child:
            try:
                if _created(child) >= started:
                    return win
            finally:
                process.kernel32.CloseHandle(child)
    return None


def _scan(name, hdesk, tree, basename, path):
    groups = {}
    windows = [window_state(hwnd) for hwnd in process.enumerate_desktop_windows(hdesk)]
    for pid, handle in list(process._LAUNCHED_PROCESSES.get(name.casefold(), {}).items()):
        if process.kernel32.WaitForSingleObject(handle, 0) == 258:
            windows.append({"pid": pid, "visible": False})
    for win in windows:
        pid = win["pid"]
        if not pid or pid == os.getpid() or (basename and tree.get(pid, (0, ""))[1] != basename):
            continue
        if pid not in groups:
            handle = process.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            try:
                image = _image(handle) if handle else None
                started = _created(handle) if handle else 0
            finally:
                if handle:
                    process.kernel32.CloseHandle(handle)
            if basename and path and image and image != path:
                continue
            groups[pid] = dict(desktop=name, pid=pid, exe=tree.get(pid, (0, ""))[1],
                               pathVerified=bool(path and path == image), windows=[],
                               started=str(started) if started else None)
        if win["visible"]:
            groups[pid]["windows"].append(dict(hwnd=win["hwnd"], minimized=win["minimized"],
                                               className=win["class"]))
    return list(groups.values())


def inspect(exe=None, name=None):
    """Limit results to dshv-*; report Default matches only as a boolean."""
    tree = snapshot()
    if not tree:
        return dict(instances=[], unavailable=["process_snapshot"], defaultMatch=None)
    path = None
    basename = None
    if exe:
        resolved = exe if ntpath.isabs(exe) else shutil.which(exe)
        path = ntpath.normcase(ntpath.abspath(resolved)) if resolved else None
        basename = ntpath.basename(path or exe).casefold()
    matches, unavailable = [], []
    default = None
    for n in desktop.enumerate_desktops():
        primary = n.casefold() == "default"
        if primary:
            if not exe:
                continue
        elif not n.casefold().startswith("dshv-") or (name and n.casefold() != name.casefold()):
            continue
        h = desktop.open_desktop(n)
        if not h:
            unavailable.append(n)
            continue
        try:
            if primary:
                default = any(tree.get(pid, (0, ""))[1] == basename for pid in process.desktop_processes(h))
            else:
                matches.extend(_scan(n, h, tree, basename, path))
        finally:
            desktop.close_desktop(h)
    return dict(instances=matches, defaultMatch=default, unavailable=unavailable)


def describe(name, exe, info):
    if info.get("windowReady"):
        return
    evidence = inspect(exe)
    info.update(evidence)
    if any(i["windows"] for i in evidence["instances"]):
        info["stage"] = "existing_window_candidate"
    elif any(i["pid"] != info.get("pid") for i in evidence["instances"]):
        info["stage"] = "hidden_instance_candidate"
    elif evidence["defaultMatch"]:
        info["stage"] = "default_instance_candidate"
    elif info.get("exitCode") is not None:
        info["stage"] = "launcher_exited"
    else:
        info["stage"] = "window_timeout"
    info["desktop"] = name
