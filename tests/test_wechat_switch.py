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
        self.clients = self.mock(sw, "_clients", side_effect=[{22}, set(), {33}])
        self.identity = self.mock(sw, "_identity", side_effect=[777, 880, 880, 0])
        self.worker = self.mock(cap, "_input_via_worker", return_value=dict(exited=True))
        self.open = self.mock(desktop, "open_desktop", return_value=9)
        self.mock(desktop, "close_desktop")
        self.reopen = self.mock(sw, "_reopen", return_value="reopened")
        self.mock(sw, "_LOCK", new="Local\\dshv-test-" + uuid.uuid4().hex)

    def mock(self, obj, key, **options):
        p = patch.object(obj, key, **options)
        self.addCleanup(p.stop)
        return p.start()

    def test_round_trip_requires_matching_turn_and_restores_once(self):
        result = self.switch.start(self.req)
        self.assertTrue(result["wechatSwitch"]["restorePending"])
        self.assertEqual(self.switch.start(self.req)["stage"], "wechat_switch_busy")
        self.assertIsNone(sw._acquire())
        self.assertEqual(self.switch.finish(dict(self.req, token="bad"))["stage"], "not_owned")
        self.reopen.assert_not_called()
        self.assertTrue(self.switch.finish(self.req)["restored"])
        self.exit.assert_called_once_with(dict(desktop=self.name, pid=33))
        self.assertFalse(self.switch.finish(self.req)["restored"])
        self.reopen.assert_called_once_with(os.path.normcase(self.req["exe"]), 99)

    def test_no_primary_no_relaunch(self):
        self.clients.side_effect = [set(), set(), set()]
        self.identity.side_effect = [880, 0]
        self.assertTrue(self.switch.start(self.req)["created"])
        self.assertEqual(self.switch.finish(self.req)["stage"], "finished")
        self.reopen.assert_not_called()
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
        self.clients.side_effect = [{22, 23}, {22}]
        self.assertEqual(self.switch.start(self.req)["stage"], "primary_ambiguous")
        self.worker.return_value = dict(stage="primary_busy")
        self.assertEqual(self.switch.start(self.req)["stage"], "primary_busy")
        self.create.assert_not_called()
        self.reopen.assert_not_called()

    def test_cannot_exit_primary_no_launch(self):
        self.worker.return_value = dict(stage="confirmation_required", exited=False)
        self.assertEqual(self.switch.start(self.req)["stage"], "primary_exit_failed")
        self.create.assert_not_called()
        self.reopen.assert_not_called()

    def test_restore_after_create_failure(self):
        self.create.side_effect = OSError("failed")
        result = self.switch.start(self.req)
        self.assertEqual(result["wechatSwitch"]["restoreStage"], "reopened")
        self.reopen.assert_called_once()
        self.assertIsNone(self.switch.active)

    def test_pid_replaced_never_exit_or_reopen(self):
        self.identity.side_effect = [777, 880, 999]
        self.switch.start(self.req)
        self.assertFalse(self.switch.finish(self.req)["restored"])
        self.reopen.assert_not_called()
        self.exit.assert_not_called()

    def test_virtual_exit_unconfirmed_no_forced_close(self):
        self.exit.return_value = dict(exited=False, stage="confirmation_required")
        self.switch.start(self.req)
        self.assertEqual(self.switch.finish(self.req)["stage"], "virtual_still_running")
        self.reopen.assert_not_called()


@unittest.skipUnless(os.name == "nt", "Windows only")
class RestoreTests(unittest.TestCase):
    def test_user_reopened_do_not_duplicate(self):
        with patch.object(sw, "_clients", return_value={77}), patch.object(sw, "_identity", return_value=4), \
             patch.object(process, "create_process_on_desktop") as start:
            self.assertEqual(sw._reopen("test", 99), "already_open")
            start.assert_not_called()

    def test_reopen_untracked(self):
        with patch.object(sw, "_clients", side_effect=[set(), {33}]), \
             patch.object(sw, "_installed", return_value=True), patch.object(sw, "_other_client", return_value=False), \
             patch.object(sw, "_identity", return_value=4), patch.object(cap, "_input_via_worker"), \
             patch.object(process, "create_process_on_desktop", return_value={"pid": 33}) as start:
            self.assertEqual(sw._reopen(r"c:\test\weixin.exe", 99), "reopened")
            start.assert_called_once_with("Default", r"c:\test\weixin.exe", cwd=r"c:\test", track=False)

    @unittest.skipUnless(importlib.util.find_spec("PyQt5"), "optional PyQt5 fixture")
    def test_isolated_tray_and_saved_account_button(self):
        rpc._capture_primary_shell_pids()
        for mode in ("wx", "enter", "qr"):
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
                                  primary=h, deadline=time.monotonic() + (10 if mode == "wx" else 2))
                    with patch.object(sw, "_clients", return_value={pid}), patch.object(sw, "_other_client", return_value=False):
                        if mode == "wx":
                            result = cap._input_via_worker(name, h, sw._exit_primary, params, timeout_s=12)
                            self.assertTrue(result.get("exited"), result)
                            self.assertFalse(flag.with_suffix(".logout").exists())
                        else:
                            result = cap._input_via_worker(name, h, sw._enter, params)
                            self.assertEqual(result, "enter_clicked" if mode == "enter" else "check_window")
                            self.assertEqual(flag.with_suffix(".entered").exists(), mode == "enter")
                            if mode == "qr":
                                params["deadline"] = time.monotonic() + 4
                                self.assertTrue(cap._input_via_worker(name, h, sw._close_login, params))
                finally:
                    self.assertTrue(rpc.handle_desktop_close({"name": name})["closed"])
