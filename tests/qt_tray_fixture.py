"""Optional PyQt5 fixture running on a unique, background-only test desktop."""
from pathlib import Path
import sys
from PyQt5.QtCore import QPoint, QTimer
from PyQt5.QtWidgets import QApplication, QMenu, QMessageBox, QStyle, QSystemTrayIcon, QWidget, QPushButton

state = Path(sys.argv[1])
mode = sys.argv[2]
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
menu = QMenu()
menu.setStyleSheet("QMenu {font: 14px Microsoft YaHei; padding: 6px;} QMenu::item {padding: 6px 26px;}")


def exit_app():
    state.with_suffix(".clicked").touch()
    if mode == "stay":
        return
    if mode in {"confirm", "warning"}:
        box = QMessageBox()
        box.setWindowTitle("微信")
        box.setText("确定要退出微信吗？" if mode == "confirm" else "正在备份，仍退出微信？")
        box.addButton("退出", QMessageBox.AcceptRole)
        box.addButton("取消", QMessageBox.RejectRole)
        if box.exec_() != 0:
            return
    app.quit()


menu.addAction("打开微信")
menu.addAction("关闭声音")
menu.addAction("锁定")
menu.addAction("退出登录", lambda: state.with_suffix(".logout").touch())
menu.addAction("退出微信", exit_app)
if mode in ("main", "enter", "qr"):
    main = QWidget()
    main.setWindowTitle("微信")
    main.setGeometry(100, 100, 550, 380)
    button = QPushButton({"enter": "进入微信", "qr": "扫码登录"}.get(mode, "菜单"), main)
    button.setGeometry(10, 310, 80, 40)
    if mode == "main":
        button.clicked.connect(lambda: menu.popup(QPoint(200, 200)))
    else:
        button.clicked.connect(lambda: state.with_suffix(".entered").touch())
        app.setQuitOnLastWindowClosed(True)
    main.show()
elif mode == "wx":
    # A distinct hidden receiver that understands only the legacy right-up event.
    import ctypes as c
    from ctypes import wintypes as wt
    user = c.windll.user32
    proc = c.WINFUNCTYPE(c.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    user.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user.DefWindowProcW.restype = c.c_ssize_t

    @proc
    def callback(h, msg, wp, lp):
        if msg == 0x8000 + 101 and lp == 0x0205:
            menu.popup(QPoint(200, 200))
            return 0
        return user.DefWindowProcW(h, msg, wp, lp)

    class WindowClass(c.Structure):
        _fields_ = [("style", wt.UINT), ("callback", proc), ("extra", c.c_int * 2),
                    ("instance", wt.HINSTANCE), ("icon", wt.HICON), ("cursor", wt.HANDLE),
                    ("brush", wt.HBRUSH), ("menu", wt.LPCWSTR), ("name", wt.LPCWSTR)]

    c.windll.kernel32.GetModuleHandleW.restype = wt.HINSTANCE
    cls = WindowClass(callback=callback, instance=c.windll.kernel32.GetModuleHandleW(None),
                      name="Qt51514WxTrayIconMessageWindowClass")
    assert user.RegisterClassW(c.byref(cls))
    user.CreateWindowExW.restype = wt.HWND
    assert user.CreateWindowExW(0, cls.name, "WxTrayIconMessageWindow", 0, 0, 0, 0, 0,
                                None, None, wt.HINSTANCE(cls.instance), None)
else:
    tray = QSystemTrayIcon(app.style().standardIcon(QStyle.SP_ComputerIcon))
    tray.activated.connect(lambda reason: menu.popup(QPoint(200, 200)) if reason == tray.Context else None)
    tray.show()
QTimer.singleShot(200, lambda: state.touch())
QTimer.singleShot(45000, app.quit)
app.exec_()
