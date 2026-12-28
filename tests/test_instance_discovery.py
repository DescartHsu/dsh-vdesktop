"""Exercises use only disposable desktops, never an installed security product."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sidecar"))
if os.name == "nt":
    from dshv import rpc_stdio as rpc
    from dshv.win32 import desktop, process, instances


@unittest.skipUnless(os.name == "nt", "requires Windows")
class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        rpc._capture_primary_shell_pids()
        self.name = "dshv-test-" + uuid.uuid4().hex
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(rpc.handle_desktop_close, {"name": self.name})
        self.python = str(Path(sys.executable).with_name("pythonw.exe"))
        self.fixture = Path(__file__).with_name("native_checkbox.py")
        self.folder = Path(temp.name)
        self.args = f'"{self.fixture}" "{self.folder / "state"}"'

    def create(self, args, **kw):
        return rpc.handle_desktop_create(dict(name=self.name, exe=self.python,
                                              args=args, withShell=False, **kw))

    def test_launcher_exits_and_child_owns_the_window(self):
        launcher = self.folder / "launcher.py"
        launcher.write_text("import subprocess,sys\nsubprocess.Popen([sys.executable, "
                            + repr(str(self.fixture)) + ", " + repr(str(self.folder / "state")) + "])\n")
        res = self.create(f'"{launcher}"')
        self.assertTrue(res["windowReady"], res)
        self.assertNotEqual(res["pid"], res["windowPid"])
        self.assertEqual(res["stage"], "child_window")
        self.assertEqual(process.window_info_fast(res["hwnd"])["class"], "Button")
        self.assertEqual(process.window_info_fast(res["hwnd"])["pid"], res["windowPid"])

    def test_inspect_and_reuse_never_launch_or_select_an_unrelated_window(self):
        res = self.create(self.args)
        self.assertEqual(res["stage"], "window_ready", res)
        args = dict(name=self.name.upper(), exe=self.python, reuseOnly=True, expectedPid=res["pid"])
        found = rpc.handle_desktop_inspect(dict(desktop=self.name, exe=self.python))
        self.assertEqual([app["pid"] for app in found["instances"]], [res["pid"]])
        args["expectedStart"] = found["instances"][0]["started"]
        with patch.object(process, "create_process_on_desktop") as launch:
            hit = rpc.handle_desktop_create(args)
            self.assertTrue(hit["reused"], hit)
            self.assertTrue(rpc.handle_desktop_create(dict(name=self.name, exe=self.python,
                                                          _scheduled=True))["reused"])
            self.assertEqual(hit["hwnd"], res["hwnd"])
            for changed in (dict(expectedPid=2), dict(expectedStart="1"),
                            dict(exe=r"Z:\wrong\pythonw.exe"), dict(name=self.name+"-absent")):
                self.assertFalse(rpc.handle_desktop_create({**args, **changed})["reused"])
            launch.assert_not_called()
        self.assertNotIn(self.name+"-absent", desktop.enumerate_desktops())
        other = rpc.handle_desktop_launch(dict(desktop=self.name, exe=self.python,
                                              args=f'"{self.fixture}" "{self.folder / "second"}"'))
        self.assertEqual(other["windowPid"], other["pid"])
        self.assertNotEqual(other["hwnd"], hit["hwnd"])
        self.assertEqual(rpc.handle_desktop_create(args)["stage"], "reuse_ambiguous")

    def test_different_desktop_is_evidence_not_success(self):
        prior = self.create(self.args)
        other = self.name + "-next"
        self.addCleanup(rpc.handle_desktop_close, {"name": other})
        result = rpc.handle_desktop_create(dict(name=other, exe=self.python, args='-c "pass"',
                                                waitWindowMs=550, withShell=False))
        self.assertEqual(result["stage"], "existing_window_candidate", result)
        self.assertFalse(result["windowReady"])
        self.assertIsNone(result["hwnd"])
        self.assertTrue(any(i["pid"] == prior["pid"] and i["desktop"] == self.name
                            for i in result["instances"]))

    def test_task_end_releases_empty_desktop_once(self):
        res = self.create('-c "pass"', _scheduled=True, waitWindowMs=1000)
        args = dict(name=self.name, token=res["cleanupToken"])
        self.assertEqual(rpc.handle_task_finish(dict(name=self.name, token="stale"))["stage"], "not_owned")
        self.assertTrue(rpc.handle_task_finish(args)["closed"])
        self.assertNotIn(self.name, desktop.enumerate_desktops())
        self.assertEqual(rpc.handle_task_finish(args)["stage"], "not_owned")

    def test_scheduled_check_and_sweep_preserve_windowless_process(self):
        res = self.create('-c "import time; time.sleep(90)"', _scheduled=True, waitWindowMs=150)
        self.assertFalse(res["windowReady"])
        self.assertIsNone(res["exitCode"])
        inspected = rpc.handle_desktop_inspect(dict(desktop=self.name, exe=self.python))
        self.assertEqual(inspected["instances"][0]["pid"], res["pid"])
        self.assertEqual(inspected["instances"][0]["windows"], [])
        handle = process._LAUNCHED_PROCESSES[self.name][res["pid"]]
        report = rpc.handle_task_finish(dict(name=self.name, token=res["cleanupToken"]))
        self.assertEqual(report["stage"], "in_use")
        self.assertIn(res["pid"], report["activePids"])
        with patch.object(desktop, "enumerate_desktops", return_value=[self.name]):
            self.assertEqual(rpc.handle_desktop_sweep({})["remaining"], [self.name])
        self.assertEqual(process.kernel32.WaitForSingleObject(handle, 0), 258)

    def test_passive_inspection_does_not_pin_the_desktop(self):
        h = desktop.create_desktop(self.name)
        try:
            rpc.handle_desktop_inspect(dict(desktop=self.name))
            self.assertNotIn(self.name, rpc._SESSIONS)
        finally:
            desktop.close_desktop(h)
        self.assertNotIn(self.name, desktop.enumerate_desktops())

    def test_launch_error_distinguishes_access_and_elevation(self):
        for error, label in ((5, "access_denied"), (740, "elevation_required"), (2, "executable_not_found")):
            with patch.object(process, "create_process_on_desktop", side_effect=desktop.DesktopError("fail", error)), \
                    patch.object(rpc, "_send") as send:
                rpc.dispatch(dict(id=1, method="desktop.create", params=dict(name=self.name, exe=self.python)))
                self.assertIn(label, send.call_args.args[0]["error"]["message"])
            self.assertNotIn(self.name, desktop.enumerate_desktops())

    def test_reuse_and_inspect_refuse_default(self):
        with self.assertRaises(rpc._BadParams):
            rpc.handle_desktop_inspect(dict(desktop="Default"))
        with self.assertRaises(rpc._BadParams):
            rpc.handle_desktop_create(dict(name="Default", exe=self.python, reuseOnly=True))

    def test_launch_diagnostics(self):
        with patch.object(instances, "inspect", return_value=dict(instances=[], defaultMatch=False)):
            for code, stage in ((None, "window_timeout"), (1, "launcher_exited")):
                result = {"exitCode": code}
                instances.describe(self.name, self.python, result)
                self.assertEqual(result["stage"], stage)
