"""所有进程、系统设置、网络操作均由替身接管。"""

from contextlib import ExitStack
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

from api import token_capture_service as service
from view import builtin_token


class CleanupTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        path = stack.enter_context(tempfile.TemporaryDirectory())
        self.worker = service.TokenCaptureService(path)
        self.manager = Mock()
        self.handoff = Path(path) / 'token.txt'
        module = SimpleNamespace(ProxyManager=Mock(return_value=self.manager))
        stack.enter_context(patch.object(service.importlib.util, "spec_from_file_location"))
        stack.enter_context(patch.object(service.importlib.util, "module_from_spec", return_value=module))
        stack.enter_context(patch.object(self.worker, "_find_mitmdump_cmd", return_value=["fake"]))
        stack.enter_context(patch.object(self.worker, "_is_port_in_use", return_value=False))
        stack.enter_context(patch.object(self.worker, "_ensure_mitm_cert_ready", side_effect=self.worker.stop))
        self.spawn = stack.enter_context(patch.object(service.subprocess, "Popen"))
        self.proc = self.spawn.return_value
        self.proc.poll.return_value = None

    def test_frozen_missing_helper_stops_before_proxy_or_process(self):
        errors = []
        worker = service.TokenCaptureService(str(self.handoff.parent))
        with patch.object(service.sys, 'frozen', True, create=True), \
                patch.object(service.shutil, 'which', return_value=None), \
                patch.object(service.os.path, 'exists', return_value=False), \
                patch.dict(service.sys.modules, {'mitmproxy': Mock()}), \
                patch.object(worker, '_is_port_in_use') as probe:
            worker.start_capture(error_callback=errors.append)
        self.assertIn('未找到独立的 mitmdump', errors[0])
        probe.assert_not_called()
        self.manager.enable_proxy.assert_not_called()
        self.manager.disable_proxy.assert_not_called()
        self.spawn.assert_not_called()
        self.assertFalse(self.handoff.exists())

    def test_frozen_can_still_find_external_helper(self):
        with patch.object(service.sys, 'frozen', True, create=True), \
                patch.object(service.os.path, 'exists', return_value=False), \
                patch.object(service.shutil, 'which', return_value='external-helper'):
            worker = service.TokenCaptureService(str(self.handoff.parent))
            self.assertEqual(worker._find_mitmdump_cmd(), ['external-helper'])

    def test_stop_before_start_is_not_lost(self):
        self.worker.stop()
        self.worker.start_capture()
        self.manager.enable_proxy.assert_not_called()
        self.manager.disable_proxy.assert_not_called()
        self.spawn.assert_not_called()

    def test_cancellation_from_status_callback_prevents_setup(self):
        self.worker.start_capture(status_callback=lambda _: self.worker.stop())
        self.manager.enable_proxy.assert_not_called()
        self.manager.disable_proxy.assert_not_called()
        self.spawn.assert_not_called()
        self.assertFalse(self.handoff.exists())

    def test_stop_during_setup_restores_after_setup_only_once(self):
        order = []

        def configuring(**kwargs):
            order.append("started")
            self.worker.stop()
            self.worker.stop()
            order.append("returned")

        self.manager.enable_proxy.side_effect = configuring
        self.manager.disable_proxy.side_effect = lambda: order.append("restored")
        self.worker.start_capture()
        self.assertEqual(order, ["started", "returned", "restored"])
        self.spawn.assert_not_called()
        self.assertFalse(self.handoff.exists())

    def test_kill_timeout_cannot_skip_proxy_restore(self):
        self.proc.wait.side_effect = subprocess.TimeoutExpired("fake", 3)
        self.worker.start_capture()
        self.proc.terminate.assert_called_once()
        self.proc.kill.assert_called_once()
        self.manager.disable_proxy.assert_called_once()
        self.assertIn("进程", self.worker.cleanup_error)
        self.assertFalse(self.handoff.exists())

    def test_failed_start_and_failed_restore_report_cleanup_error(self):
        self.spawn.side_effect = OSError("fake")
        self.manager.disable_proxy.side_effect = OSError("fake")
        self.worker.start_capture()
        self.manager.disable_proxy.assert_called_once()
        self.assertIn("代理", self.worker.cleanup_error)
        self.assertFalse(self.handoff.exists())


class RestoreTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'get token/fetch_token/proxy_manager.py'
        spec = importlib.util.spec_from_file_location("test_proxy_manager", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.module = module
        self.manager = module.ProxyManager()
        self.manager.os = 'Windows'
        self.manager._ensure_windows_mitm_cert = Mock()
        self.manager._get_windows_proxy_settings = Mock()
        self.manager._set_windows_proxy_settings = Mock(return_value=True)

    def test_windows_missing_backup_never_changes_settings(self):
        self.manager._get_windows_proxy_settings.return_value = None
        with self.assertRaises(RuntimeError):
            self.manager.enable_proxy()
        self.manager.disable_proxy()
        self.manager._set_windows_proxy_settings.assert_not_called()

    def test_windows_restores_original_proxy_and_propagates_failure(self):
        original = {"enabled": True, "server": "previous", "override": "original-exceptions"}
        self.manager._get_windows_proxy_settings.return_value = original
        self.manager.enable_proxy()
        self.manager._set_windows_proxy_settings.return_value = False
        with self.assertRaises(RuntimeError):
            self.manager.disable_proxy()
        self.manager._set_windows_proxy_settings.assert_called_with(**original)
        self.manager._set_windows_proxy_settings.return_value = True
        self.manager.disable_proxy()
        self.assertFalse(self.manager.original_settings)

    def test_linux_restores_empty_and_missing_variables_separately(self):
        self.manager.os = 'Linux'
        previous = {"HTTP_PROXY": "", "https_proxy": "original"}
        environment = dict(previous)
        with patch.object(self.module, "os", SimpleNamespace(environ=environment)):
            self.manager.enable_proxy()
            self.manager.disable_proxy()
            self.assertEqual(environment, previous)


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_close_defers_until_cleanup_has_finished(self):
        stopped = threading.Event()
        release = threading.Event()
        service_stub = Mock(cleanup_error=None)
        service_stub.stop.side_effect = stopped.set
        service_stub.start_capture.side_effect = lambda **kwargs: release.wait(3)
        with tempfile.TemporaryDirectory() as path, \
                patch.object(builtin_token, 'TokenCaptureService', return_value=service_stub), \
                patch.object(QMessageBox, "critical") as error:
            dialog = builtin_token.BuiltinTokenDialog(fetch_token_path=path)
            captured = Mock()
            dialog.captured.connect(captured)
            dialog.show()
            dialog.start_capture()
            try:
                dialog.close()
                self.assertTrue(stopped.is_set())
                self.assertTrue(dialog.isVisible())
                self.assertFalse(dialog.start_button.isEnabled())
            finally:
                release.set()
            deadline = time.monotonic() + 3
            while dialog.worker is not None and time.monotonic() < deadline:
                QTest.qWait(5)
            self.assertIsNone(dialog.worker)
            self.assertFalse(dialog.isVisible())
            captured.assert_not_called()
            error.assert_not_called()
