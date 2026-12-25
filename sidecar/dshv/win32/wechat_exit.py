"""Gracefully exit one Windows Weixin/WeChat client on a managed desktop."""
import ctypes as c
import ntpath
import re
import time
from ctypes import wintypes as wt

from . import dpi, input_chain, menu_ocr, popup_access, process

_user = c.windll.user32
_kernel = c.windll.kernel32
_CLIENTS = {"weixin.exe", "wechat.exe"}
_TRAY = re.compile(r"Qt\w*TrayIconMessageWindowClass")
_kernel.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, c.POINTER(wt.DWORD)]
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
    buf = c.create_unicode_buffer(32768)
    size = wt.DWORD(len(buf))
    if _kernel.QueryFullProcessImageNameW(handle, 0, buf, c.byref(size)):
        return ntpath.basename(buf.value).casefold()
    return ""


def _windows(hdesk, pid):
    return {h: w for h in process.enumerate_desktop_windows(hdesk)
            if (w := process.window_info_fast(h))["pid"] == pid}


def tray_pids(hdesk):
    """Include clients already minimized to tray, even with no visible windows."""
    pids = set()
    for hwnd in process.enumerate_desktop_windows(hdesk):
        w = process.window_info_fast(hwnd)
        if not _TRAY.fullmatch(w["class"]) or process.window_info(hwnd)["title"] != "QTrayIconMessageWindow":
            continue
        handle = _kernel.OpenProcess(0x1000, False, w["pid"])
        if handle:
            try:
                if _image(handle) in _CLIENTS:
                    pids.add(w["pid"])
            finally:
                _kernel.CloseHandle(handle)
    return sorted(pids)


def _target(items, confirmation=False):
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
    choices = _CONFIRM if confirmation else _EXIT | _SHORT
    targets = [(x, y) for s, x, y, enabled in rows if enabled and s in choices]
    return targets[0] if len(targets) == 1 else None


def _read_menu(hwnd, rect):
    items = popup_access.read_popup(hwnd)
    # Exclude the popup's own accessible name. Never override disabled items.
    if any(_label(item[0]) in _EXIT | _SHORT for item in items[1:]):
        return _target(items[1:])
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
        for h, win in _windows(hdesk, pid).items():
            if h in before or not win["visible"]:
                continue
            cls = win["class"]
            if not re.match(r"^Qt\w*QWindow", cls) and cls != "#32770":
                continue
            if not confirmation and not any(tag in cls for tag in ("Popup", "Tool", "SaveBits")):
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


def _exit(hdesk, default, pid, handle, deadline):
    def result(stage, exited=False):
        return dict(ok=exited, exited=exited, pid=pid, stage=stage)

    if _image(handle) not in _CLIENTS:
        return result("not_wechat")
    if not default or pid in process.desktop_processes(default):
        return result("unsafe_desktop")
    windows = _windows(hdesk, pid)
    trays = [h for h, w in windows.items()
             if _TRAY.fullmatch(w["class"])
             and process.window_info(h)["title"] == "QTrayIconMessageWindow"]
    if len(trays) != 1:
        return result("tray_missing_or_ambiguous")
    before = _visible(windows)
    # Qt Windows tray backend, icon ID 0: MYWM_NOTIFYICON + WM_CONTEXTMENU.
    # Address the hidden receiver directly even when Explorer folds the icon.
    width, height = dpi.primary_screen_size()
    anchor = ((height // 2) << 16) | (width // 2)
    if (time.monotonic() >= deadline or _kernel.WaitForSingleObject(handle, 0) != 258
            or trays[0] not in _windows(hdesk, pid)
            or not _user.PostMessageW(trays[0], 0x8000 + 101, anchor, 0x007B)):
        return result("tray_unavailable")
    menu = _new_popup(hdesk, pid, before, False, 2)
    if not menu:
        return result("menu_not_opened")
    time.sleep(.2)  # allow the menu animation to settle
    point = _read_menu(*menu)
    if not point:
        return result("exit_item_not_verified")
    before = _visible(_windows(hdesk, pid))
    if not _click(hdesk, pid, handle, menu, point, deadline):
        return result("menu_changed")
    # Only acknowledge a new, unambiguous client-exit prompt. Wait on the
    # original process handle: neither a hidden window nor PID reuse is exit.
    confirmed = False
    until = min(deadline, time.monotonic() + 7)
    while time.monotonic() < until:
        if _kernel.WaitForSingleObject(handle, 120) == 0:
            return result("exited", True)
        if confirmed:
            continue
        dialog = _new_popup(hdesk, pid, before, True, .12)
        if dialog:
            time.sleep(.15)
            point = _target(popup_access.read_popup(dialog[0]), confirmation=True)
            if _kernel.WaitForSingleObject(handle, 0) == 0:
                return result("exited", True)
            if not point or not _click(hdesk, pid, handle, dialog, point, deadline):
                return result("confirmation_required")
            confirmed = True
    return result("still_running")


def run(hdesk, params):
    pid = params["pid"]
    handle = _kernel.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    if not handle:
        return dict(ok=False, exited=False, pid=pid, stage="pid_unavailable")
    try:
        return _exit(hdesk, params["default"], pid, handle, params["deadline"])
    finally:
        _kernel.CloseHandle(handle)
