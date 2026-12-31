"""No real WeChat or user windows. Primary UI tests use a disposable HDESK."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sidecar"))
if os.name == "nt":
    from dshv import rpc_stdio as rpc
    from dshv.win32 import desktop, process, wechat_switch as sw, instances, capture_dual as cap


@unittest.skipUnless(os.name == "nt", "Windows only")
class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.name = "dshv-test-" + uuid.uuid4().hex
        self.req = dict(token="session", name=self.name, exe=r"C:\test\weixin.exe")
        self.create = Mock(return_value=dict(created=True, pid=33, cleanupToken="private"))
        self.exit = Mock(return_value=dict(exited=True))
        self.switch = sw.Switch(self.create, self.exit, lambda: 99, {})
        self.addCleanup(self.switch._release)
        self.installed = self.mock(sw, "_installed", return_value=True)
        self.other = self.mock(sw, "_other_client", return_value=False)
        self.clients = self.mock(sw, "_clients", side_effect=[{22}, set(), set(), {33}])
        self.identity = self.mock(sw, "_identity", side_effect=[777, 880, 880, 0])
        self.worker = self.mock(cap, "_input_via_worker", return_value=dict(exited=True))
        self.open = self.mock(desktop, "open_desktop", return_value=9)
        self.mock(desktop, "close_desktop")
        self.launch = self.mock(process, "create_process_on_desktop")
        self.mock(sw, "_running_path", return_value=self.req["exe"])
        self.mock(sw, "_LOCK", new="Local\\dshv-test-" + uuid.uuid4().hex)

    def mock(self, obj, key, **options):
        p = patch.object(obj, key, **options)
        self.addCleanup(p.stop)
        return p.start()

    def test_one_way_requires_matching_turn_never_relaunches(self):
        result = self.switch.start(self.req)
        self.assertTrue(result["wechatSwitch"]["primaryExited"])
        self.assertEqual(self.switch.start(self.req)["stage"], "wechat_switch_busy")
        self.assertIsNone(sw._acquire())
        self.assertEqual(self.switch.finish(dict(self.req, token="bad"))["stage"], "not_owned")
        self.launch.assert_not_called()
        self.assertTrue(self.switch.finish(self.req)["virtualExited"])
        self.exit.assert_called_once_with(dict(desktop=self.name, pid=33))
        self.assertFalse(self.switch.finish(self.req)["virtualExited"])
        self.launch.assert_not_called()

    def test_no_primary_no_relaunch(self):
        self.clients.side_effect = [set(), set(), set()]
        self.identity.side_effect = [880, 0]
        self.assertTrue(self.switch.start(self.req)["created"])
        self.assertEqual(self.switch.finish(self.req)["stage"], "finished")
        self.launch.assert_not_called()
        self.worker.assert_not_called()

    def test_validation_precedes_primary_exit(self):
        for fields in [dict(name="Default"), dict(args="--other"), dict(waitWindowMs=-1),
                       dict(name="dshv-bad\0"), dict(name="dshv-x\\Default")]:
            self.assertFalse(self.switch.start(dict(self.req, **fields))["created"])
        self.installed.return_value = False
        self.assertFalse(self.switch.start(self.req)["created"])
        self.worker.assert_not_called()
        for name in ["Default", "Winlogon", "dshv-x\\Default"]:
            with self.assertRaises(rpc._BadParams):
                rpc._open_or_get(name)

    def test_other_instances_or_busy_block_switch(self):
        self.other.return_value = True
        self.assertEqual(self.switch.start(self.req)["stage"], "conflict")
        self.other.return_value = False
        self.mock(sw.wx, "_windows", return_value={})
        self.clients.side_effect = [{22, 23}, {22}]
        self.assertEqual(self.switch.start(self.req)["stage"], "primary_ambiguous")
        self.worker.return_value = dict(stage="primary_busy")
        self.assertEqual(self.switch.start(self.req)["stage"], "primary_busy")
        self.create.assert_not_called()
        self.launch.assert_not_called()

    def test_cannot_exit_primary_no_launch(self):
        self.worker.return_value = dict(stage="confirmation_required", exited=False)
        self.assertEqual(self.switch.start(self.req)["stage"], "primary_exit_failed")
        self.create.assert_not_called()
        self.launch.assert_not_called()

    def test_schedule_records_only_safe_primary_diagnostics_and_stops_on_unverified_notice(self):
        self.worker.return_value = dict(stage="primary_notice_unverified", title="private", pid=22)
        result = self.switch.start(self.req)
        self.assertEqual(result["stage"], "primary_notice_unverified")
        self.assertFalse(result["created"])
        self.create.assert_not_called()
        with patch.object(rpc, "_SWITCH", self.switch), patch.object(desktop, "enumerate_desktops", return_value=[]):
            last = rpc.handle_desktop_list({})["lastPrimaryExit"]
        self.assertEqual(last["source"], "schedule")
        self.assertEqual(last["version"], rpc.__version__)
        self.assertEqual(last["stage"], result["stage"])
        self.assertNotIn("private", str(last))
        self.assertNotIn("pid", last)
        self.assertNotIn("token", last)

    def test_no_launch_after_login_close_unconfirmed_or_another_client_appears(self):
        self.worker.return_value = dict(stage="primary_login_still_running")
        self.assertEqual(self.switch.start(self.req)["stage"], "primary_login_still_running")
        self.clients.side_effect = [{22}, {23}]
        self.worker.return_value = dict(exited=True, method="signed_out_notice")
        self.assertEqual(self.switch.start(self.req)["stage"], "primary_changed")
        self.create.assert_not_called()
        self.launch.assert_not_called()

    def test_primary_login_checks_focus_tray_and_pid_again_before_click(self):
        self.mock(sw, "_login", side_effect=lambda h, w: h == 1)
        self.mock(sw, "_notice", return_value=(None, (2, [0, 0, 200, 100]), (20, 20)))
        windows = {1: {}, 2: {}}
        self.mock(sw.wx, "_windows", return_value=windows)
        self.mock(sw, "_visible", return_value=windows)
        foreground = self.mock(sw, "_foreground")
        targets = self.mock(sw.wx, "_select")
        click = self.mock(sw.wx, "_click")
        post = self.mock(process.user32, "PostMessageW")
        for busy, tray, same in ((True, [], True), (False, [1], True), (False, [], False)):
            foreground.return_value, targets.return_value = busy, tray
            result = sw._exit_login(9, 22, 42, windows, lambda: same, time.monotonic()+3)
            self.assertEqual(result["stage"], "primary_changed")
        click.assert_not_called()
        post.assert_not_called()

    def test_hidden_process_after_wm_close_is_not_success(self):
        self.mock(sw, "_login", return_value=True)
        self.mock(sw, "_foreground", return_value=False)
        windows = {1: {}}
        self.mock(sw.wx, "_windows", return_value=windows)
        self.mock(sw, "_visible", return_value=windows)
        self.mock(sw.wx, "_select", return_value=[])
        self.mock(process.user32, "IsWindowEnabled", return_value=True)
        post = self.mock(process.user32, "PostMessageW", return_value=True)
        self.mock(process.kernel32, "WaitForSingleObject", return_value=258)
        result = sw._exit_login(9, 22, 42, windows, lambda: True, time.monotonic()+3)
        post.assert_called_once_with(1, 0x0010, 0, 0)
        self.assertEqual(result["stage"], "primary_login_still_running")
        self.assertFalse(result.get("exited"))

    def test_no_relaunch_after_create_failure(self):
        self.create.side_effect = OSError("failed")
        result = self.switch.start(self.req)
        self.assertEqual(result["stage"], "switch_failed")
        self.assertTrue(result["wechatSwitch"]["primaryExited"])
        self.launch.assert_not_called()
        self.assertIsNone(self.switch.active)

    def test_pid_replaced_never_exit_or_reopen(self):
        self.identity.side_effect = [777, 880, 999]
        self.switch.start(self.req)
        self.assertFalse(self.switch.finish(self.req)["virtualExited"])
        self.launch.assert_not_called()
        self.exit.assert_not_called()

    def test_virtual_exit_unconfirmed_no_forced_close(self):
        self.exit.return_value = dict(exited=False, stage="confirmation_required")
        self.switch.start(self.req)
        self.assertEqual(self.switch.finish(self.req)["stage"], "virtual_still_running")
        self.launch.assert_not_called()

    def test_only_verified_auxiliary_children_may_share_one_tray(self):
        tree = {22: (1, "weixin.exe"), 23: (22, "weixin.exe")}
        win = {22: {1: {"class": "tray"}}, 23: {2: {"class": "IME"}}}
        self.mock(instances, "snapshot", return_value=tree)
        self.mock(sw.wx, "_windows", side_effect=lambda d, pid: win[pid])
        self.mock(sw.wx.tray, "find", side_effect=lambda items: [1] if 1 in items else [])
        self.mock(process.kernel32, "OpenProcess", return_value=10)
        self.mock(process.kernel32, "CloseHandle")
        related = self.mock(sw.wx, "_related", return_value=True)
        self.assertEqual(sw._primary_owner(99, {22, 23}), 22)
        related.return_value = False
        self.assertIsNone(sw._primary_owner(99, {22, 23}))
        related.return_value = True
        win[23][2]["class"] = "QtWindow"
        self.assertIsNone(sw._primary_owner(99, {22, 23}))
        win[23][2]["class"] = "IME"
        tree[23] = (5, "weixin.exe")
        self.assertIsNone(sw._primary_owner(99, {22, 23}))

    def test_owner_can_exit_primary_with_virtual_login_already_open(self):
        self.other.return_value = True
        self.assertEqual(self.switch.exit_primary({})["stage"], "primary_exited")
        self.other.assert_not_called()
        self.assertEqual(self.worker.call_args.args[:3], ("Default", 99, sw._exit_primary))
        self.assertEqual(self.worker.call_args.args[3]["pid"], 22)
        self.assertEqual(self.switch.exit_primary({})["stage"], "primary_not_running")
        self.worker.assert_called_once()
        self.launch.assert_not_called()
        self.create.assert_not_called()
        self.exit.assert_not_called()

    def test_owner_cannot_select_pid_or_use_unverified_client(self):
        for params in [dict(pid=22), dict(exe=self.req["exe"]), dict(desktop=self.name), None]:
            self.assertEqual(self.switch.exit_primary(params)["stage"], "invalid_request")
        self.installed.return_value = False
        self.assertEqual(self.switch.exit_primary({})["stage"], "invalid_client")
        self.worker.assert_not_called()

    def test_owner_exit_does_not_race_schedule(self):
        self.switch.start(self.req)
        self.assertEqual(self.switch.exit_primary({})["stage"], "wechat_switch_busy")
        self.worker.assert_called_once()

    def test_owner_reports_replacement_and_releases_lock_on_failure(self):
        self.clients.side_effect = [{22}, {25}, {22}, set()]
        self.assertEqual(self.switch.exit_primary({})["stage"], "primary_changed")
        self.worker.side_effect = TimeoutError()
        self.assertEqual(self.switch.exit_primary({})["stage"], "primary_exit_failed")
        self.assertEqual(self.switch.exit_primary({})["stage"], "primary_not_running")
        self.launch.assert_not_called()


@unittest.skipUnless(os.name == "nt", "Windows only")
class TrayTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "optional PyQt5 fixture")
    def test_isolated_tray_and_saved_account_button(self):
        self.run_windows({"wx": ("primary_exited", False), "enter": (None, False), "qr": (None, False)})

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "optional PyQt5 fixture")
    def test_isolated_primary_login_and_signed_out_notice(self):
        cases = {
            "signed_notice": ("primary_exited", True),
            "signed_native": ("primary_exited", True),
            "signed_login": ("primary_exited", False),
            "signed_question": ("primary_notice_unverified", False),
            "signed_cancel": ("primary_notice_unverified", False),
            "signed_disabled": ("primary_notice_unverified", False),
            "signed_chat": ("primary_login_unverified", False),
            "signed_changed": ("primary_changed", True),
        }

        self.run_windows(cases)

    def run_windows(self, cases):
        rpc._capture_primary_shell_pids()
        for mode, (stage, accepted) in cases.items():
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                name = "dshv-test-" + uuid.uuid4().hex
                h = rpc._SESSIONS[name] = desktop.create_desktop(name)
                try:
                    script = Path(__file__).with_name("qt_tray_fixture.py")
                    flag = Path(folder) / "ready"
                    pid = process.create_process_on_desktop(name, sys.executable, f'"{script}" "{flag}" {mode}')["pid"]
                    until = time.monotonic() + 6
                    while not flag.exists() and time.monotonic() < until:
                        time.sleep(.05)
                    self.assertTrue(flag.exists())
                    handle = process._LAUNCHED_PROCESSES[name][pid]
                    params = dict(pid=pid, exe=instances._image(handle), started=instances._created(handle),
                                  primary=-1, deadline=time.monotonic() + (10 if mode == "wx" else 2))
                    with patch.object(sw, "_clients", side_effect=lambda d: {pid} if d == h else set()):
                        if stage:
                            run = cap._input_via_worker
                            def isolated(desktop_name, handle, fn, args, timeout_s):
                                self.assertEqual((desktop_name, handle, fn), ("Default", h, sw._exit_primary))
                                return run(name, h, fn, args, timeout_s=timeout_s)
                            controller = sw.Switch(Mock(), Mock(), lambda: h, {})
                            with patch.object(sw, "_installed", return_value=True), \
                                 patch.object(sw, "_clients", side_effect=lambda d: {pid} & process.desktop_processes(d)), \
                                 patch.object(cap, "_input_via_worker", side_effect=isolated), \
                                 patch.object(sw, "_LOCK", "Local\\" + name):
                                if mode == "signed_notice":
                                    # Exercise the real scheduled handoff. The mock launcher verifies that
                                    # the original process is already gone before any desktop is created.
                                    def create(args):
                                        self.assertEqual(process.kernel32.WaitForSingleObject(handle, 0), 0)
                                        return dict(created=True, pid=pid, cleanupToken="private")
                                    controller.create.side_effect = create
                                    with patch.object(sw, "_other_client", return_value=False):
                                        try:
                                            scheduled = controller.start(dict(name=name+"-new", token="test", exe=params["exe"]))
                                            self.assertTrue(scheduled["created"], scheduled)
                                            self.assertTrue(scheduled["wechatSwitch"]["primaryExited"])
                                            controller.create.assert_called_once()
                                            result = controller.last_primary_exit
                                        finally:
                                            controller._release()
                                else:
                                    result = controller.exit_primary({})
                            self.assertEqual(result["stage"], stage, result)
                            self.assertEqual(flag.with_suffix(".accepted").exists(), accepted)
                            self.assertEqual(flag.with_suffix(".clicked").exists(), mode == "wx")
                            self.assertFalse(flag.with_suffix(".entered").exists())
                            self.assertFalse(flag.with_suffix(".logout").exists())
                            status = process.kernel32.WaitForSingleObject(handle, 0)
                            self.assertEqual(status, 0 if stage == "primary_exited" else 258)
                            if stage == "primary_exited":
                                method = "tray" if mode == "wx" else "signed_out_notice" if accepted else "login_window"
                                self.assertEqual(result["method"], method)
                        else:
                            blocked = cap._input_via_worker(name, h, sw._enter, dict(params, primary=h))
                            self.assertEqual(blocked, "check_window")
                            self.assertFalse(flag.with_suffix(".entered").exists())
                            result = cap._input_via_worker(name, h, sw._enter, params)
                            self.assertEqual(result, "enter_clicked" if mode == "enter" else "check_window")
                            self.assertEqual(flag.with_suffix(".entered").exists(), mode == "enter")
                            if mode == "qr":
                                params["deadline"] = time.monotonic() + 4
                                self.assertTrue(cap._input_via_worker(name, h, sw._close_login, params))
                finally:
                    self.assertTrue(rpc.handle_desktop_close({"name": name})["closed"])
