"""Optional PyQt5 fixture running on a unique, background-only test desktop."""
from pathlib import Path
import sys
from PyQt5.QtCore import QPoint, QTimer
from PyQt5.QtWidgets import QApplication, QMenu, QMessageBox, QStyle, QSystemTrayIcon

state = Path(sys.argv[1])
mode = sys.argv[2]
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
tray = QSystemTrayIcon(app.style().standardIcon(QStyle.SP_ComputerIcon))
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
tray.activated.connect(lambda reason: menu.popup(QPoint(200, 200)) if reason == tray.Context else None)
tray.show()
state.touch()
QTimer.singleShot(45000, app.quit)
app.exec_()
