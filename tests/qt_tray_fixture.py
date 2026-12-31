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
if mode.startswith("signed_"):
    app.setQuitOnLastWindowClosed(True)
    main = QWidget()
    main.setWindowTitle("微信")
    main.setGeometry(100, 100, 320, 420)
    button = QPushButton("菜单" if mode == "signed_chat" else "进入微信", main)
    button.setGeometry(80, 320, 160, 40)
    button.clicked.connect(lambda: state.with_suffix(".entered").touch())
    main.show()
    if mode == "signed_native":
        import ctypes as c
        def native_notice():
            if c.windll.user32.MessageBoxW(int(main.winId()), "已退出微信登录", "微信", 0) == 1:
                state.with_suffix(".accepted").touch()
        QTimer.singleShot(0, native_notice)
    elif mode != "signed_login":
        box = QMessageBox(main)
        box.setWindowTitle("微信")
        box.setText("是否退出微信登录？" if mode == "signed_question" else "已退出微信登录")
        ok = box.addButton("OK", QMessageBox.AcceptRole)
        ok.setEnabled(mode != "signed_disabled")
        if mode == "signed_cancel":
            box.addButton("取消", QMessageBox.RejectRole)
        def accepted():
            state.with_suffix(".accepted").touch()
            if mode == "signed_changed":
                button.setText("菜单")
        ok.clicked.connect(accepted)
        box.setModal(True)
        box.show()
elif mode in ("main", "enter", "qr"):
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
elif mode in ("wx", "wx_pair", "wx_id", "wx_visual", "wx_custom", "wx_retry"):
    # A distinct hidden receiver that understands only the legacy right-up event.
    import ctypes as c
    from ctypes import wintypes as wt
    user = c.windll.user32
    proc = c.WINFUNCTYPE(c.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    user.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user.DefWindowProcW.restype = c.c_ssize_t

    pressed = False
    if mode == "wx_retry":
        main = QWidget()
        main.setWindowTitle("微信")
        main.setGeometry(100, 100, 850, 590)
        button = QPushButton("菜单", main)
        button.setGeometry(10, 510, 80, 40)
        button.clicked.connect(lambda: menu.popup(QPoint(200, 200)))
        main.show()
        partial = QMenu()
        partial.addAction("打开微信")
        partial.addAction("锁定")
        partial.addAction("退出登录", lambda: state.with_suffix(".logout").touch())
    if mode == "wx_visual":
        from PyQt5.QtGui import QPainter, QColor
        class Nav(QWidget):
            def paintEvent(self, event):
                painter = QPainter(self)
                painter.fillRect(self.rect(), QColor("#292929"))
                for y in (12, 19, 26):
                    painter.fillRect(10, y, 20, 2, QColor("#ddddee"))

            def mouseReleaseEvent(self, event):
                menu.popup(QPoint(200, 200))

        main = QWidget()
        main.setWindowTitle("微信")
        main.setGeometry(100, 100, 850, 590)
        nav = Nav(main)
        nav.setGeometry(10, 540, 40, 40)
        main.show()
    if mode == "wx_custom":
        from PyQt5.QtCore import Qt
        custom = QWidget(None, Qt.FramelessWindowHint | Qt.Window)
        custom.setWindowTitle("微信")
        custom.setGeometry(200, 200, 180, 170)
        for i, label in enumerate(("打开微信", "锁定", "退出登录", "退出微信")):
            b = QPushButton(label, custom)
            b.setGeometry(5, 5+i*40, 170, 36)
            if i == 3:
                b.clicked.connect(exit_app)
            else:
                b.clicked.connect(lambda: state.with_suffix(".logout").touch())

    @proc
    def callback(h, msg, wp, lp):
        global pressed
        if msg == 0x8000 + 101:
            if mode == "wx_retry" and lp == 0x7b:
                partial.popup(QPoint(350, 320))
            elif mode == "wx_custom" and lp == 0x7b:
                custom.show()
            elif ((mode == "wx" and lp == 0x0205) or (mode == "wx_pair" and pressed and lp == 0x0205)
                  or (mode == "wx_id" and lp == (1 << 16 | 0x007b))):
                menu.popup(QPoint(200, 200))
            pressed = lp == 0x0204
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
