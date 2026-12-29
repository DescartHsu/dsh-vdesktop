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

    def test_accessibility_only_accepts_full_stable_enabled_wechat_actions(self):
        with patch.object(wx.popup_access, "read_popup") as read, patch.object(wx.menu_ocr, "pixels") as pixels:
            rect = [0, 0, 200, 200]
            for label in ("退出微信(&X)", "退出微信\tCtrl+Q", "Exit WeChat"):
                read.return_value = items("微信", "打开微信", label)
                self.assertEqual(wx._read_menu(8, rect, full=True), (60, 70))
            for label in ("退出", "退出微信"):
                read.return_value = items("微信", "打开微信") + [(label, 10, 70, 90, 20, False)]
                self.assertIsNone(wx._read_menu(8, rect, full=True))
            read.side_effect = [items("微信", "退出微信"), items("微信", "退出登录")]
            details = {}
            self.assertIsNone(wx._read_menu(8, rect, full=True, details=details))
            self.assertEqual(details["menuReason"], "frame_changed")
            pixels.assert_not_called()

    def test_menu_ocr_rejects_conflicting_or_duplicate_rows_and_split_suffixes(self):
        rect = [50, 50, 250, 200]
        glyph = ("退出微信", 10, 20, 48, 12)
        with patch.object(wx.popup_access, "read_popup", return_value=[]), \
             patch.object(wx.menu_ocr, "pixels", return_value=b"sample"), \
             patch.object(wx.menu_ocr, "recognize") as read, \
             patch.object(wx.wechat_glyphs, "recognize", return_value=[glyph]) as shapes:
            read.return_value = [[("退出登录", 10, 20, 48, 12)]]
            self.assertIsNone(wx._read_menu(1, rect))
            read.return_value = [[glyph], [("并重启", 60, 20, 36, 12)]]
            self.assertIsNone(wx._read_menu(1, rect))
            read.return_value = [[glyph], [glyph]]
            self.assertIsNone(wx._read_menu(1, rect))
            read.return_value = []
            shapes.return_value = [glyph, glyph]
            self.assertIsNone(wx._read_menu(1, rect))
            shapes.return_value = [glyph]
            self.assertIsNone(wx._read_menu(1, rect, allow_glyphs=False))
            self.assertIsNone(wx._read_menu(1, rect, custom=True))

    def test_glyph_match_requires_all_characters_and_stable_menu(self):
        with patch.object(wx.popup_access, "read_popup", return_value=[]), \
             patch.object(wx.menu_ocr, "pixels", side_effect=[b"first", b"second"]), \
             patch.object(wx.menu_ocr, "recognize", side_effect=RuntimeError("ocr unavailable")), \
             patch.object(wx.wechat_glyphs, "recognize", return_value=[("退出微信", 10, 20, 48, 12)]):
            details = {}
            self.assertIsNone(wx._read_menu(1, [0, 0, 160, 200], details=details))
            self.assertTrue(details["ocrUnavailable"])
            self.assertEqual(details["menuReason"], "frame_changed")

    def test_local_glyph_match_refuses_logout_or_longer_sentences(self):
        import ctypes as c
        g = wx.wechat_glyphs
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
            if not any("simsun" in winreg.EnumValue(key, i)[0].lower() for i in range(winreg.QueryInfoKey(key)[1])):
                self.skipTest("SimSun unavailable")
        dc, bmp, bits = g.cap._create_dib(220, 100)
        font = g._gdi.CreateFontW(-12, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 3, 0, "SimSun")
        old = g.cap.gdi32.SelectObject(dc, font)
        try:
            c.memset(bits, 255, 220*100*4)
            for i, label in enumerate(("退出登录", "退出微信并重启", "退出微信   并重启", "退出微信")):
                self.assertTrue(g._gdi.TextOutW(dc, 15, 5+23*i, label, len(label)))
            g.cap.gdi32.GdiFlush()
            raw = c.string_at(bits, 220*100*4)
            matches = g.recognize(raw, 220, 100)
            self.assertEqual([m[0] for m in matches], ["退出微信"])
            self.assertGreaterEqual(matches[0][2], 74)
        finally:
            g.cap.gdi32.SelectObject(dc, old)
            g.cap.gdi32.DeleteObject(font)
            g.cap.gdi32.DeleteDC(dc)
            g.cap.gdi32.DeleteObject(bmp)

    def test_recent_diagnostic_does_not_store_raw_content(self):
        value = dict(stage="exit_item_not_verified", menuReason="label_missing", menuSource="ocr",
                     exited=False, attempts=["tray_context"], error="private", pid=22, title="private")
        with patch.object(rpc, "_LAST_WECHAT_EXIT", None), patch.object(rpc, "_open_or_get", return_value=2), \
             patch.object(rpc, "_ensure_default_desktop_handle", return_value=1), \
             patch.object(rpc.cap, "_input_via_worker", return_value=value), \
             patch.object(rpc.win_desktop, "enumerate_desktops", return_value=[]):
            rpc.handle_wechat_exit({"desktop": "dshv-private", "pid": 22})
            last = rpc.handle_desktop_list({})["lastWechatExit"]
            self.assertNotIn("private", str(last))
            self.assertNotIn("pid", last)
            self.assertEqual(last["menuReason"], "label_missing")
            self.assertEqual(last["version"], rpc.__version__)

    def test_main_desktop_process_rejected(self):
        with patch.object(wx, "_image", return_value="weixin.exe"), \
             patch.object(process, "desktop_processes", return_value={17}), \
             patch.object(wx, "_windows") as windows:
            self.assertEqual(wx._exit(2, 1, 17, 42, 0)["stage"], "unsafe_desktop")
            windows.assert_not_called()

    def test_missing_or_ambiguous_tray_is_not_success(self):
        with patch.object(wx, "_safe", return_value=True), \
             patch.object(wx.tray, "registered", return_value=[]), \
             patch.object(wx._user, "PostMessageW") as post, \
             patch.object(process, "window_info", return_value={"title": "QTrayIconMessageWindow"}), \
             patch.object(wx, "_windows") as windows:
            for n, stage in [(0, "tray_missing"), (2, "tray_ambiguous")]:
                windows.return_value = {i: {"class": "Qt5153TrayIconMessageWindowClass",
                                            "pid": 17, "visible": False} for i in range(n)}
                windows.return_value[3] = {"class": "Other", "pid": 17, "visible": False}
                result = wx._attempt(2, 1, 17, {17: 42}, 0)
                self.assertEqual(result["stage"], stage)
                self.assertEqual(result["trayCandidates"], n)
                self.assertFalse(result["exitClicked"])
            post.assert_not_called()

    def test_weixin_receiver_and_hidden_qt_variants(self):
        for cls, title, expected in [
            ("Qt51514WxTrayIconMessageWindowClass", "WxTrayIconMessageWindow", "wx"),
            ("WxTrayIconMessageWindowClass", "TWxTrayIconMessageWindow", "wx"),
            ("Qt68TrayIconMessageWindowClass", "", "qt"),
            ("Qt5153TrayIconMessageWindowClass", "Other", None),
            ("UnknownTrayIconMessageWindowClass", "QTrayIconMessageWindow", None),
        ]:
            with patch.object(process, "window_info", return_value={"title": title}):
                self.assertEqual(wx.tray.receiver(33, {"class": cls}), expected)

    def test_custom_popup_requires_menu_context_and_complete_action(self):
        with patch.object(wx.popup_access, "read_popup") as read, \
             patch.object(wx.menu_ocr, "pixels") as pixels:
            for labels in [("退出微信",), ("打开微信", "退出"), ("退出微信", "退出微信", "锁定")]:
                read.return_value = items("微信", *labels)
                self.assertIsNone(wx._read_menu(8, [0, 0, 250, 300], custom=True))
            read.return_value = items("微信", "打开微信", "退出登录", "退出微信")
            self.assertEqual(wx._read_menu(8, [0, 0, 250, 300], custom=True), (60, 100))
            pixels.assert_not_called()

    def test_painted_nav_requires_one_stable_icon(self):
        for scale in (1, 2):
            w, h = 72*scale, 160*scale
            raw = bytearray([230]*w*h*4)
            def bars(n):
                for i in range(n, n+18*scale, 7*scale):
                    for y in range(i, i+2*scale):
                        pos = 4*(w*y+20*scale)
                        raw[pos:pos+80*scale] = bytes([40]*80*scale)
            self.assertIsNone(wx.wechat_nav._bars(raw, w, h, scale))
            bars(110*scale)
            self.assertIsNotNone(wx.wechat_nav._bars(raw, w, h, scale))
            if scale == 1:
                with patch.object(wx.wechat_nav, "_strip", side_effect=[raw, bytes(len(raw))]), \
                     patch.object(wx.wechat_nav.cap.user32, "GetDpiForWindow", return_value=96, create=True):
                    self.assertIsNone(wx.wechat_nav.menu_point(8, [0, 0, 900, 640]))
            bars(50*scale)
            self.assertIsNone(wx.wechat_nav._bars(raw, w, h, scale))

    def test_unexpected_popup_stops_before_further_tray_events(self):
        win = {11: {"pid": 8, "class": "Tray", "visible": False}}
        selected = (11, "wx", [])
        def show(*args, **kwargs):
            win[12] = {"pid": 8, "class": "dialog", "visible": True}
        with patch.object(wx, "_safe", return_value=True), \
             patch.object(wx, "_windows", return_value=win), \
             patch.object(wx, "_select", return_value=[selected]), \
             patch.object(wx, "_new_popup", side_effect=show), \
             patch.object(wx._user, "PostMessageW", return_value=True) as post, \
             patch.object(wx, "_main_menu") as main:
            result = wx._attempt(2, 1, 8, {8: 42}, time.monotonic()+5)
            self.assertEqual(result["stage"], "unexpected_popup")
            self.assertFalse(result["exitClicked"])
            main.assert_not_called()
            post.assert_called_once()

    def test_disabled_menu_does_not_use_visual_fallback(self):
        with patch.object(wx, "_main", return_value=True), patch.object(wx._user, "IsIconic", return_value=False), \
             patch.object(process, "window_info", return_value={"rect": [0, 0, 900, 580]}), \
             patch.object(wx.popup_access, "read_buttons", return_value=[("菜单", 20, 500, 20, 20, False)]), \
             patch.object(wx.wechat_nav, "menu_point") as visual:
            details = {}
            self.assertIsNone(wx._main_menu({10: {"pid": 12}}, details))
            self.assertEqual(details["mainMenu"], "disabled")
            visual.assert_not_called()

    def test_same_name_alone_is_not_ownership(self):
        tree = {20: (12, "weixin.exe"), 30: (1, "weixin.exe")}
        with patch.object(wx.instances, "_image", return_value=r"c:\app\weixin.exe") as path, \
             patch.object(wx.instances, "_created", side_effect=lambda h: h):
            self.assertTrue(wx._related(12, 1, 20, 2, tree))
            self.assertTrue(wx._related(20, 2, 12, 1, tree))
            self.assertFalse(wx._related(12, 1, 30, 2, tree))
            self.assertFalse(wx._related(12, 2, 20, 1, tree))
            path.side_effect = [r"c:\app\weixin.exe", r"d:\app\weixin.exe"]
            self.assertFalse(wx._related(12, 1, 20, 2, tree))

    def test_wrong_desktop_does_not_try_a_related_receiver(self):
        with patch.object(wx, "_windows", return_value={31: {"pid": 30}}), \
             patch.object(wx, "_open_menu") as send:
            self.assertEqual(wx._attempt(2, 1, 12, {12: 1, 30: 2}, 0)["stage"], "wrong_desktop")
            send.assert_not_called()

    def test_registered_icon_disambiguates_receivers(self):
        windows = {1: {"class": "Qt515TrayIconMessageWindowClass", "pid": 12},
                   2: {"class": "Qt515WxTrayIconMessageWindowClass", "pid": 12}}
        icon = [(0, (1, 1, 25, 25))]
        with patch.object(process, "window_info", return_value={"title": ""}), \
             patch.object(wx.tray, "registered", side_effect=[[], icon, icon, icon, [], icon]):
            self.assertEqual(wx._select(windows), [(2, "wx", icon)])
            self.assertEqual(len(wx._select(windows)), 2)
            windows[2]["pid"] = 30
            self.assertEqual(len(wx._select(windows)), 2)

    def test_overflow_icon_requires_verified_shell_and_stable_bounds(self):
        rect = (50, 50, 74, 74)
        shell = {1: {"class": "NotifyIconOverflowWindow", "visible": True, "pid": 13},
                 2: {"class": "ToolbarWindow32", "visible": True, "pid": 13}}
        with patch.object(process, "desktop_processes", return_value=set()) as primary, \
             patch.object(process, "enumerate_desktop_windows", return_value=[1]), \
             patch.object(process, "window_info_fast", side_effect=shell.get), \
             patch.object(process, "window_info", return_value={"rect": (5, 5, 100, 100)}), \
             patch.object(wx._kernel, "OpenProcess", return_value=4), \
             patch.object(wx._kernel, "CloseHandle"), \
             patch.object(wx.instances, "_image", return_value=r"c:\windows\explorer.exe"), \
             patch.object(wx.tray, "_children", return_value=[2]), \
             patch.object(wx.popup_access, "read_popup", return_value=[("微信", 50, 50, 24, 24, True)]), \
             patch.object(wx.tray, "registered", return_value=[(0, rect)]) as query, \
             patch.object(wx.input_chain, "click_chain", return_value={"landed": True}) as click:
            self.assertTrue(wx.tray.right_click(2, 1, 5, 0, rect, lambda: True))
            click.assert_called_once_with(62, 62, hwnd_top=2, button="right", order=["postmessage"])
            query.return_value = [(0, (70, 50, 94, 74))]
            self.assertFalse(wx.tray.right_click(2, 1, 5, 0, rect, lambda: True))
            primary.return_value = {13}
            self.assertIsNone(wx.tray.shell_target(2, 1, rect))
            self.assertEqual(click.call_count, 1)

    def test_main_menu_rejects_short_exit(self):
        self.assertIsNone(wx._target(items("退出", "退出登录"), full=True))
        self.assertEqual(wx._target(items("退出微信", "退出登录"), full=True), (60, 10))

    def test_related_tray_process_cannot_mask_running_main_process(self):
        def show_menu(*args):
            args[-1]["attempts"].append("tray_context")
            return 20, (11, (0, 0, 80, 80))

        with patch.object(wx, "_windows", side_effect=lambda d, p: {p: {"pid": p, "visible": True}}), \
             patch.object(wx, "_select", return_value=[(20, "wx", [])]), \
             patch.object(wx, "_safe", return_value=True), \
             patch.object(wx, "_open_menu", side_effect=show_menu), \
             patch.object(wx, "_read_menu", return_value=(50, 50)), \
             patch.object(wx, "_click", return_value=True), \
             patch.object(wx._kernel, "WaitForSingleObject", side_effect=lambda h, _: 258 if h == 1 else 0):
            result = wx._attempt(2, 1, 12, {12: 1, 20: 2}, 0)
            self.assertTrue(result["exitClicked"])
            self.assertFalse(result["exited"])
            self.assertEqual(result["remainingPids"], [12])

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "optional PyQt5 fixture")
    def test_real_qt_tray_on_isolated_desktop(self):
        for mode, stage in (("wx", "exited"), ("main", "exited"), ("direct", "exited"), ("confirm", "exited"),
                            ("warning", "confirmation_required"), ("stay", "still_running")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                self.check_tray(Path(folder), mode, stage)

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "optional PyQt5 fixture")
    def test_weixin_tray_compatibility(self):
        for mode in ("wx_pair", "wx_id", "wx_visual", "wx_custom"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                self.check_tray(Path(folder), mode, "exited")

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "optional PyQt5 fixture")
    def test_recover_missing_exit_by_using_main_menu(self):
        with tempfile.TemporaryDirectory() as folder:
            result = self.check_tray(Path(folder), "wx_retry", "exited")
            self.assertEqual(result["attempts"], ["tray_context", "main_menu"])
            self.assertEqual(result["trayMenuReason"], "label_missing")

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "optional PyQt5 fixture")
    def test_recover_missing_chinese_character_in_custom_popup(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(wx.popup_access, "read_popup", return_value=[]), \
             patch.object(wx.menu_ocr, "recognize", return_value=[
                 [("打开信", 65, 17, 46, 12)], [("退出登录", 65, 97, 46, 12)],
                 [("退出信", 65, 137, 46, 12)]]):
            result = self.check_tray(Path(folder), "wx_custom", "exited")
            self.assertEqual(result["menuSource"], "glyphs")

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
                if mode == "wx_id":
                    with patch.object(wx.tray, "registered", return_value=[(1, (20, 20, 40, 40))]), \
                         patch.object(wx.tray, "right_click", return_value=False):
                        result = rpc.handle_wechat_exit(params)
                else:
                    result = rpc.handle_wechat_exit(params)
            self.assertEqual(result["stage"], stage, result)
            if mode == "wx":
                self.assertEqual(result["attempts"], ["tray_context", "tray_right_up"])
            if mode == "wx_pair":
                self.assertEqual(result["attempts"][-1], "tray_right_click")
            if mode == "wx_id":
                self.assertEqual(result["attempts"], ["tray_context"])
            if mode == "wx_visual":
                self.assertEqual(result["mainMenu"], "icon")
                self.assertEqual(result["attempts"][-1], "main_menu")
            if mode == "wx_custom":
                self.assertTrue(result["customMenu"])
            if mode == "main":
                self.assertEqual(result["attempts"], ["main_menu"])
            self.assertEqual(result["exited"], stage == "exited")
            self.assertTrue(state.with_suffix(".clicked").exists())
            self.assertFalse(state.with_suffix(".logout").exists())
            handle = process._LAUNCHED_PROCESSES[name][child["pid"]]
            self.assertEqual(process.kernel32.WaitForSingleObject(handle, 0) == 0, result["exited"])
            return result
        finally:
            self.assertTrue(rpc.handle_desktop_close(dict(name=name))["closed"])
