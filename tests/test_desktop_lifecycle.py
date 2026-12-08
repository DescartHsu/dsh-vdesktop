"""Real Windows desktop lifecycle regressions; touch only unique test desktops.

Run: python -m unittest discover -s tests -v
"""
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sidecar"))
if os.name == "nt":
    from dshv import rpc_stdio as rpc
    from dshv.win32 import capture_dual as cap, desktop, process


@unittest.skipUnless(os.name == "nt", "requires Windows desktops")
class DesktopLifecycleTests(unittest.TestCase):
    def setUp(self):
        rpc._capture_primary_shell_pids()
        self.name = "dshv-test-" + uuid.uuid4().hex
        self.h = desktop.create_desktop(self.name)
        rpc._SESSIONS[self.name] = self.h

    def tearDown(self):
        rpc.handle_desktop_close({"name": self.name})

    def assert_closed(self):
        result = rpc.handle_desktop_close({"name": self.name})
        self.assertTrue(result["closed"], result)
        self.assertNotIn(self.name, desktop.enumerate_desktops())
        self.assertNotIn(self.name, rpc._SESSIONS)
        return result

    def test_workers_and_heartbeat_release_desktop(self):
        worker = cap._get_input_worker(self.name.upper(), self.h)
        self.assertEqual(worker.submit(lambda h, p: 42, {}, timeout_s=2), 42)
        capture = cap._get_pw_worker(self.name, self.h)
        cap.start_session_heartbeat(self.name, self.h)
        self.assert_closed()
        self.assertFalse(worker._t.is_alive())
        self.assertFalse(capture._t.is_alive())

    def test_repeated_create_reuses_handle(self):
        with patch.object(process, "create_process_on_desktop", return_value={}):
            first = rpc.handle_desktop_create({"name": self.name, "exe": "unused", "withShell": False})
            second = rpc.handle_desktop_create({"name": self.name.upper(), "exe": "unused", "withShell": False})
        self.assertEqual(first["hDesktop"], second["hDesktop"])
        self.assertEqual(first["hDesktop"], self.h)
        self.assert_closed()

    def test_windowless_launched_process_exits(self):
        child = process.create_process_on_desktop(
            self.name, sys.executable, args='-c "import time; time.sleep(120)"')
        handle = process.kernel32.OpenProcess(0x00100000, False, child["pid"])
        try:
            self.assertNotEqual(process.kernel32.WaitForSingleObject(handle, 0), 0)
            self.assert_closed()
            self.assertEqual(process.kernel32.WaitForSingleObject(handle, 0), 0)
            self.assertNotIn(self.name, process._LAUNCHED_PROCESSES)
        finally:
            process.kernel32.CloseHandle(handle)

    def test_external_handle_reports_failure_then_retry_succeeds(self):
        extra = desktop.open_desktop(self.name)
        try:
            result = rpc.handle_desktop_close({"name": self.name})
            self.assertFalse(result["closed"], result)
            self.assertTrue(result["remaining"])
            self.assertTrue(result["errors"])
        finally:
            desktop.close_desktop(extra)
        self.assert_closed()

    def test_timed_out_worker_is_reaped(self):
        release = threading.Event()
        worker = cap._get_input_worker(self.name, self.h)
        try:
            with self.assertRaises(TimeoutError):
                worker.submit(lambda h, p: release.wait(10), {}, timeout_s=0.05)
            replacement = cap._get_input_worker(self.name, self.h)
            self.assertIsNot(worker, replacement)
        finally:
            release.set()
        self.assert_closed()
        self.assertFalse(worker._t.is_alive())
        self.assertFalse(replacement._t.is_alive())

    def test_sweep_uses_full_teardown(self):
        cap._get_input_worker(self.name, self.h)
        real_enumerate = desktop.enumerate_desktops
        # Restrict sweep to this test's desktop, never the user's sessions.
        with patch.object(desktop, "enumerate_desktops", side_effect=lambda: [
                n for n in real_enumerate() if n == self.name]):
            result = rpc.handle_desktop_sweep({})
        self.assertEqual(result["swept"], [self.name], result)
        self.assertEqual(result["remaining"], [])
        self.assertNotIn(self.name, real_enumerate())

    def test_launch_finishing_during_close_is_terminated(self):
        def late_launch(h, params):
            time.sleep(0.15)
            return process.create_process_on_desktop(
                self.name, sys.executable, args='-c "import time; time.sleep(120)"')
        worker = cap._get_input_worker(self.name, self.h)
        with self.assertRaises(TimeoutError):
            worker.submit(late_launch, {}, timeout_s=0.05)
        self.assert_closed()
        self.assertNotIn(self.name, process._LAUNCHED_PROCESSES)

    def test_system_desktop_cannot_be_closed(self):
        with self.assertRaises(rpc._BadParams):
            rpc.handle_desktop_close({"name": "Default"})

    def test_closed_desktop_cannot_be_reopened_by_stale_frame(self):
        self.assert_closed()
        with self.assertRaises(RuntimeError):
            rpc._open_or_get(self.name)
        self.assertNotIn(self.name, rpc._SESSIONS)

    def test_failed_create_does_not_leave_empty_desktop(self):
        self.assert_closed()
        with self.assertRaises(desktop.DesktopError):
            rpc.handle_desktop_create({"name": self.name, "exe": "Z:\\missing-test-executable.exe", "withShell": False})
        self.assertNotIn(self.name, desktop.enumerate_desktops())

    def test_hidden_window_from_previous_sidecar_is_terminated(self):
        code = (
            "import ctypes,time; from ctypes import wintypes as w; "
            "u=ctypes.windll.user32; u.CreateWindowExW.restype=w.HWND; "
            "u.CreateWindowExW.argtypes=[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,"
            "ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,w.HWND,w.HMENU,w.HINSTANCE,w.LPVOID]; "
            "h=u.CreateWindowExW(0,'Static','lifecycle-test',0,0,0,20,20,None,None,None,None); "
            "assert h; time.sleep(120)"
        )
        child = process.create_process_on_desktop(self.name, sys.executable, args='-c "' + code + '"')
        # Forget ownership to simulate a process surviving an old sidecar.
        handle = process._LAUNCHED_PROCESSES[self.name].pop(child["pid"])
        try:
            deadline = time.monotonic() + 5
            while child["pid"] not in process.desktop_processes(self.h) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertIn(child["pid"], process.killable_pids(self.h))
            self.assert_closed()
            self.assertEqual(process.kernel32.WaitForSingleObject(handle, 0), 0)
        finally:
            process._terminate_and_wait(handle)
            process.kernel32.CloseHandle(handle)


if __name__ == "__main__":
    unittest.main()
