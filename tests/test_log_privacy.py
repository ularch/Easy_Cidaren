import json
import logging
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from api import login, token_capture_service
from log import log


class LogPrivacyTests(unittest.TestCase):
    def test_token_redaction_in_arguments_headers_and_tracebacks(self):
        formatter = log._SafeFormatter("%(message)s")
        with patch.object(log, "_active_token", ""):
            log.set_log_token("fake-current")
            try:
                raise ValueError("unexpected value fake-current")
            except ValueError:
                record = logging.LogRecord(
                    "test", logging.ERROR, "", 1,
                    """请求失败 %s {'UserToken': 'fake-header'} {"token":"fake-json"}""",
                    ("fake-current",), sys.exc_info())
            text = formatter.format(record)
        self.assertNotIn("fake-", text)
        self.assertIn("ValueError", text)
        self.assertIn("请求失败", text)

    def test_invalid_login_response_does_not_log_body(self):
        session = Mock()
        response = session.get.return_value
        response.status_code = 200
        response.text = "private login response"
        response.json.side_effect = json.JSONDecodeError("invalid", response.text, 0)
        with patch.object(login.requests, "new_session", return_value=session), \
                self.assertLogs(login.login.logger, level="ERROR") as logs:
            self.assertEqual(login.verify_token("dummy"), 4)
        self.assertNotIn(response.text, "\n".join(logs.output))

    def test_gui_cleans_its_handoff_even_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = token_capture_service.TokenCaptureService(tmp)
            handoff = Path(tmp) / "token.txt"
            fake_module = Mock()
            manager = fake_module.ProxyManager.return_value

            def fail_before_start(**kwargs):
                handoff.write_text("dummy", encoding="utf-8")
                raise RuntimeError("simulated failure")

            manager.enable_proxy.side_effect = fail_before_start
            with patch.object(token_capture_service.importlib.util, "spec_from_file_location"), \
                    patch.object(token_capture_service.importlib.util, "module_from_spec", return_value=fake_module), \
                    patch.object(service, "_find_mitmdump_cmd", return_value=["unused"]), \
                    patch.object(service, "_is_port_in_use", return_value=False), \
                    patch.object(token_capture_service.subprocess, "Popen") as start:
                self.assertIsNone(service.start_capture())
            manager.enable_proxy.assert_called_once()
            start.assert_not_called()
            self.assertFalse(handoff.exists())


if __name__ == "__main__":
    unittest.main()
