import json
import os
import sys
import unittest
import requests
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import api.login as login_module
from api.login import verify_token

# verify_token 的返回码含义（与 view/main_window.py 的提示分支一一对应）
EXPIRED, NEED_VERIFY, BAD_SHAPE = 1, 8, 9

PASSPORT_OK = {
    "code": 1,
    "msg": "success",
    "data": {"user_info": {"student_name": "张三", "student_code": "2024001",
                           "school_name": "某某大学", "class_name": "一班"}},
    "jv": "0",
    "cv": "0",
}

# #129 的真实回包形状：data 变成加密信封
ENCRYPTED_ENVELOPE = {
    "code": 1,
    "msg": "success",
    "data": {"version": "v1", "iv": "wVIgUcD5yEKLARS8",
             "cipher_text": "dCMSavReY4CYpwF6Xpyaz", "aad": "vcg-data:GET:/Main:5975ed7c"},
    "jv": "99",
    "cv": "0",
}

NEED_VERIFY_BODY = {"code": 11003, "msg": "需安全验证", "data": None, "jv": "0", "cv": "0"}
EXPIRED_BODY = {"code": 10010, "msg": "token 无效", "data": None, "jv": "0", "cv": "0"}


def response_of(payload, status=200):
    resp = Mock()
    resp.headers = {"Content-Encoding": "br"}
    resp.status_code = status
    resp.json.return_value = payload
    resp.text = json.dumps(payload, ensure_ascii=False)
    resp.raise_for_status.return_value = None
    return resp


class VerifyTokenTests(unittest.TestCase):
    def test_login_rejects_redirect_without_forwarding_credentials(self):
        response = requests.Response()
        response.status_code = 302
        response.headers['Location'] = 'https://other.invalid/'
        response._content = json.dumps(PASSPORT_OK).encode()
        with patch.object(requests.adapters.HTTPAdapter, 'send', return_value=response) as send:
            self.assertEqual(verify_token('dummy-token'), 2)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0].headers['Usertoken'], 'dummy-token')

    def call(self, payload=None, exc=None):
        session = Mock()
        if exc is None:
            session.get.return_value = response_of(payload)
        else:
            session.get.side_effect = exc
        with patch.object(login_module.requests, "new_session", return_value=session), \
                patch.object(login_module.requests, "set_token") as activate:
            result = verify_token("dummy-token")
        activate.assert_not_called()
        session.close.assert_called_once()
        return result

    def test_normal_payload_returns_full_result(self):
        result = self.call(PASSPORT_OK)
        self.assertIsInstance(result, dict)
        self.assertEqual(result["data"]["user_info"]["student_name"], "张三")

    def test_encrypted_envelope_returns_bad_shape_instead_of_raising(self):
        # #129: 以前这里直接 result['data']['user_info'] -> KeyError -> qFatal 闪退
        self.assertEqual(self.call(ENCRYPTED_ENVELOPE), BAD_SHAPE)

    def test_missing_user_info_returns_bad_shape(self):
        self.assertEqual(self.call({"code": 1, "data": {"foo": 1}, "jv": "0"}), BAD_SHAPE)
        self.assertEqual(self.call({"code": 1, "data": None, "jv": "0"}), BAD_SHAPE)

    def test_non_dict_payload_returns_bad_shape(self):
        self.assertEqual(self.call([1, 2, 3]), BAD_SHAPE)

    def test_security_verification_is_not_reported_as_expired(self):
        # #128: 11003 不是 token 过期，必须区分，否则用户会一直去重抓 token
        self.assertEqual(self.call(NEED_VERIFY_BODY), NEED_VERIFY)
        self.assertNotEqual(self.call(NEED_VERIFY_BODY), EXPIRED)

    def test_other_non_success_code_still_means_expired(self):
        self.assertEqual(self.call(EXPIRED_BODY), EXPIRED)

    def test_http_error_is_still_reported_as_code_2(self):
        import requests as requests_lib
        exc = requests_lib.exceptions.HTTPError("500")
        self.assertEqual(self.call(exc=exc), 2)

    def test_timeout_and_unexpected_transport_error_are_handled(self):
        import requests as requests_lib
        self.assertEqual(self.call(exc=requests_lib.ReadTimeout()), 3)
        self.assertEqual(self.call(exc=requests_lib.exceptions.ChunkedEncodingError()), 7)


class LoginSlotTests(unittest.TestCase):
    """token_login 是 Qt 槽函数, 任何逃逸的异常都会让 Qt 调 qFatal 直接杀进程"""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def wait_login(self, window):
        from PyQt6.QtTest import QTest
        for _ in range(300):
            if window.account_worker is None:
                return
            QTest.qWait(10)
        self.fail("login thread did not finish")

    def build_window(self):
        from publicInfo.publicInfo import PublicInfo
        from view.main_window import UiMainWindow

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        info = PublicInfo(root)
        return UiMainWindow(info, root, None, type("DummyWorker", (), {}))

    def test_unexpected_exception_shows_message_instead_of_crashing(self):
        window = self.build_window()
        window.token_input.setText("some-token")
        with patch("view.main_window.verify_token", side_effect=RuntimeError("boom")), \
                patch("view.main_window.QMessageBox.warning") as warning:
            window.token_login()
            self.wait_login(window)  # 不应该抛出
        self.assertIn("未预期错误", window.warn_info.text())
        self.assertTrue(warning.called)

    def test_need_verify_code_has_its_own_hint(self):
        window = self.build_window()
        window.token_input.setText("some-token")
        with patch("view.main_window.verify_token", return_value=NEED_VERIFY):
            window.token_login()
            self.wait_login(window)
        self.assertIn("安全验证", window.warn_info.text())

    def test_bad_shape_code_has_its_own_hint(self):
        window = self.build_window()
        window.token_input.setText("some-token")
        with patch("view.main_window.verify_token", return_value=BAD_SHAPE):
            window.token_login()
            self.wait_login(window)
        self.assertIn("格式已变更", window.warn_info.text())

    def test_empty_token_is_rejected_without_network(self):
        window = self.build_window()
        window.token_input.setText("   ")
        with patch("view.main_window.verify_token") as verify:
            window.token_login()
            self.wait_login(window)
        verify.assert_not_called()
        self.assertIn("请输入token", window.warn_info.text())


if __name__ == '__main__':
    unittest.main()
