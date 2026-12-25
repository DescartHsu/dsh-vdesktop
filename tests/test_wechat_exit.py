"""Regression tests never start WeChat or touch an existing desktop."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sidecar"))
if os.name == "nt":
    from dshv import rpc_stdio as rpc
    from dshv.win32 import desktop, process, wechat_exit as wx


def items(*labels):
    return [(s, 10, i*30, 100, 20, True) for i, s in enumerate(labels)]


@unittest.skipUnless(os.name == "nt", "Windows only")
class WeChatExitTests(unittest.TestCase):
    def test_system_desktop_and_invalid_pid_rejected_before_open(self):
        with patch.object(rpc, "_open_or_get") as open_desk:
            for name, pid in (("Default", 1), ("dshv-test\0", 12), ("dshv-test", False),
                              ("dshv-test", -1), ("dshv-test", 2**32+1)):
                with self.assertRaises(rpc._BadParams):
                    rpc.handle_wechat_exit(dict(desktop=name, pid=pid))
            open_desk.assert_not_called()

    def test_exact_menu_item(self):
        self.assertEqual(wx._target(items("退出登录", "退出微信")), (60, 40))
        self.assertEqual(wx._target(items("Log out", "Exit WeChat")), (60, 40))
        for values in (["退出登录"], ["退出微信并重启"], ["退出", "退出微信"], ["Log Out"]):
            self.assertIsNone(wx._target(items(*values)))
        self.assertIsNone(wx._target([("退出微信", 10, 20, 90, 20, False)]))

    def test_confirmation_rejects_warnings_and_logout(self):
        self.assertEqual(wx._target(items("微信", "确定要退出微信吗？", "退出", "取消"), True), (60, 70))
        for prompt in ("退出登录？", "正在视频通话，确定退出微信吗？", "确认删除？", "确定"):
            self.assertIsNone(wx._target(items(prompt, "退出", "取消"), True))
        self.assertIsNone(wx._target(items("退出微信？", "正在备份", "确定", "取消"), True))

    def test_custom_menu_ocr_never_uses_partial_text_or_stale_frame(self):
        with patch.object(wx.popup_access, "read_popup", return_value=[]), \
             patch.object(wx.menu_ocr, "pixels", return_value=b"a") as capture, \
             patch.object(wx.menu_ocr, "recognize") as read:
            rect = [100, 30, 250, 300]
            for label in ("退出登录", "退出", "退出微信并重启"):
                read.return_value = [[(label, 10, 20, 80, 20)]]
                self.assertIsNone(wx._read_menu(1, rect))
            read.return_value = [[("退出微信", 10, 20, 80, 20)]]
            self.assertEqual(wx._read_menu(1, rect), (150, 60))
            capture.side_effect = [b"a", b"b"]
            self.assertIsNone(wx._read_menu(1, rect))

    def test_main_desktop_process_rejected(self):
        with patch.object(wx, "_image", return_value="weixin.exe"), \
             patch.object(process, "desktop_processes", return_value={17}), \
             patch.object(wx, "_windows") as windows:
            self.assertEqual(wx._exit(2, 1, 17, 42, 0)["stage"], "unsafe_desktop")
            windows.assert_not_called()

    def test_missing_or_ambiguous_tray_is_not_success(self):
        with patch.object(wx, "_image", return_value="wechat.exe"), \
             patch.object(process, "desktop_processes", return_value=set()), \
             patch.object(process, "window_info", return_value={"title": "QTrayIconMessageWindow"}), \
             patch.object(wx, "_windows") as windows:
            for n in (0, 2):
                windows.return_value = {i: {"class": "Qt5153TrayIconMessageWindowClass"} for i in range(n)}
                self.assertEqual(wx._exit(2, 1, 17, 42, 0)["stage"], "tray_missing_or_ambiguous")

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "optional PyQt5 fixture")
    def test_real_qt_tray_on_isolated_desktop(self):
        for mode, stage in (("direct", "exited"), ("confirm", "exited"),
                            ("warning", "confirmation_required"), ("stay", "still_running")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                self.check_tray(Path(folder), mode, stage)

    def check_tray(self, folder, mode, stage):
        rpc._capture_primary_shell_pids()
        name = "dshv-test-" + uuid.uuid4().hex
        rpc._SESSIONS[name] = desktop.create_desktop(name)
        try:
            state = folder / "ready"
            script = Path(__file__).with_name("qt_tray_fixture.py")
            child = process.create_process_on_desktop(name, sys.executable, f'"{script}" "{state}" {mode}')
            params = dict(desktop=name, pid=child["pid"])
            deadline = time.monotonic()+8
            while not state.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(state.exists())
            self.assertEqual(rpc.handle_wechat_exit(params)["stage"], "not_wechat")
            with patch.object(wx, "_image", return_value="weixin.exe"):
                self.assertEqual(rpc.handle_desktop_processes(params)["wechatPids"], [child["pid"]])
                result = rpc.handle_wechat_exit(params)
            self.assertEqual(result["stage"], stage, result)
            self.assertEqual(result["exited"], stage == "exited")
            self.assertTrue(state.with_suffix(".clicked").exists())
            self.assertFalse(state.with_suffix(".logout").exists())
            handle = process._LAUNCHED_PROCESSES[name][child["pid"]]
            self.assertEqual(process.kernel32.WaitForSingleObject(handle, 0) == 0, result["exited"])
        finally:
            self.assertTrue(rpc.handle_desktop_close(dict(name=name))["closed"])
