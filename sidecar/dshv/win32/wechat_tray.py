"""Resolve WeChat tray receivers and Explorer icon positions on one desktop."""
import ctypes as c
from ctypes import wintypes as wt
import ntpath
import re

from . import input_chain, instances, popup_access, process
from .defs import RECT, WNDENUMPROC

_TRAY = re.compile(r"(?:Qt[\d_]*)?(T?Wx)?TrayIconMessageWindowClass(?:_[a-f\d]+)?", re.I)
_SHELL = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
          "TopLevelWindowForOverflowXamlIsland"}
_CONTROLS = {"ToolbarWindow32", "Windows.UI.Composition.DesktopWindowContentBridge",
             "Windows.UI.Input.InputSite.WindowClass", "TrayNotifyWnd"}
_user = c.windll.user32
_kernel = c.windll.kernel32


class _Icon(c.Structure):
    _fields_ = [("size", wt.DWORD), ("window", wt.HWND), ("uid", wt.UINT),
                ("guid", c.c_ubyte * 16)]


_get_rect = c.windll.shell32.Shell_NotifyIconGetRect
_get_rect.argtypes = [c.POINTER(_Icon), c.POINTER(RECT)]
_get_rect.restype = c.c_long


def receiver(hwnd, info):
    """Only known callbacks may receive a synthetic tray notification."""
    match = _TRAY.fullmatch(info["class"])
    if not match:
        return None
    title = process.window_info(hwnd)["title"]
    if match[1] and title in ("WxTrayIconMessageWindow", "TWxTrayIconMessageWindow", ""):
        return "wx"
    if not match[1] and title in ("QTrayIconMessageWindow", ""):
        return "qt"
    return None


def registered(hwnd):
    # HWND + uID establishes ownership. Never select an icon by tooltip alone.
    result = []
    for uid in (0, 1):
        icon = _Icon(c.sizeof(_Icon), hwnd, uid)
        rect = RECT()
        if _get_rect(c.byref(icon), c.byref(rect)) == 0:
            result.append((uid, (rect.left, rect.top, rect.right, rect.bottom)))
    return result


def possible(info):
    return bool(re.search(r"Tray|NotifyIcon", info["class"], re.I))


def find(windows):
    found = []
    for hwnd, win in windows.items():
        kind = receiver(hwnd, win)
        if kind:
            found.append((hwnd, kind))
    return found


def _children(hwnd):
    children = []

    @WNDENUMPROC
    def collect(h, _):
        children.append(h)
        return True

    _user.EnumChildWindows(hwnd, collect, 0)
    return children


def _contains(rect, x, y):
    l, t, r, b = rect
    return l <= x < r and t <= y < b


def _icon_label(hwnd, x, y):
    try:
        items = popup_access.read_popup(hwnd)
    except (RuntimeError, OSError):
        return False
    return any(enabled and label.strip().casefold() in {"微信", "wechat", "weixin"}
               and left <= x < left+width and top <= y < top+height
               for label, left, top, width, height, enabled in items)


def shell_target(hdesk, default, rect):
    """Visible or expanded overflow only. Collapsed icons use their receiver."""
    l, t, r, b = rect
    if not (0 < r-l <= 160 and 0 < b-t <= 160):
        return None
    x, y = (l+r)//2, (t+b)//2
    primary = process.desktop_processes(default)
    targets = set()
    for root in process.enumerate_desktop_windows(hdesk):
        shell = process.window_info_fast(root)
        pid = shell["pid"]
        if not shell["visible"] or shell["class"] not in _SHELL or pid in primary:
            continue
        if not _contains(process.window_info(root)["rect"], x, y):
            continue
        handle = _kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            continue
        try:
            if ntpath.basename(instances._image(handle) or "") != "explorer.exe":
                continue
        finally:
            _kernel.CloseHandle(handle)
        for h in _children(root):
            info = process.window_info_fast(h)
            if info["pid"] != pid or not info["visible"] or info["class"] not in _CONTROLS:
                continue
            if _contains(process.window_info(h)["rect"], x, y) and _icon_label(h, x, y):
                targets.add((h, x, y))
    return next(iter(targets)) if len(targets) == 1 else None


def right_click(hdesk, default, hwnd, uid, rect, still_safe):
    target = shell_target(hdesk, default, rect)
    if not target or registered(hwnd) != [(uid, rect)] or not still_safe():
        return False
    h, x, y = target
    return input_chain.click_chain(x, y, hwnd_top=h, button="right", order=["postmessage"])["landed"]
