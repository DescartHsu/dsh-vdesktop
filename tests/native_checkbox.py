"""A real child control on the test desktop. Report state from its UI thread."""
import ctypes
from ctypes import wintypes as wt
from pathlib import Path
import sys

user = ctypes.windll.user32
user.SetProcessDpiAwarenessContext(-4)
user.CreateWindowExW.restype = wt.HWND
user.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p]
parent = user.CreateWindowExW(0, "Button", "Input test", 0x90000000, 80, 80, 400, 200,
                             None, None, None, None)
box = user.CreateWindowExW(0, "Button", "Check me", 0x50000003, 20, 20, 200, 60,
                          parent, 1, None, None)
assert parent and box
out = Path(sys.argv[1])
out.write_text(str(box))
msg = wt.MSG()
while user.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
    user.TranslateMessage(ctypes.byref(msg))
    user.DispatchMessageW(ctypes.byref(msg))
    if user.SendMessageW(box, 0x00F0, 0, 0) == 1:  # BM_GETCHECK
        out.with_suffix(".checked").touch()
