import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication
from requests import Timeout

from api.update import get_release
from view.update import Ui_Form


class UpdateDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @patch("api.update.requests.get")
    def test_single_fetch_and_markdown_rendering(self, get):
        get.return_value.json.return_value = {
            "tag_name": "v1.6.1", "body": "## 修复\r\n\r\n- **重要**内容\r\n" + "- 项目\n" * 80,
        }
        info = Mock(version="1.6.0")
        dialog = Ui_Form(info, *get_release())
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        get.assert_called_once()
        browser = dialog.textBrowser
        doc = browser.document()
        self.assertEqual(doc.firstBlock().blockFormat().headingLevel(), 2)
        self.assertIsNotNone(doc.find("重要").currentList())
        self.assertGreater(doc.find("重要").charFormat().fontWeight(), doc.find("内容").charFormat().fontWeight())
        self.assertEqual(browser.verticalScrollBar().value(), 0)
        dialog.ignore()
        info.ignore_version.assert_called_once_with("v1.6.1")

    @patch("api.update.requests.get")
    def test_empty_release_notes(self, get):
        get.return_value.json.return_value = {"tag_name": "1.6.1", "body": None}
        dialog = Ui_Form(Mock(version="1.6.0"), *get_release())
        self.addCleanup(dialog.close)
        self.assertIn("暂无更新说明", dialog.textBrowser.toPlainText())

    @patch("api.update.requests.get")
    def test_invalid_response_and_timeout(self, get):
        get.return_value.json.return_value = {"tag_name": None}
        self.assertEqual(get_release(), ("0", ""))
        get.side_effect = Timeout()
        self.assertEqual(get_release(), ("0", ""))
