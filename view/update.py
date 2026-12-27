import os

from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QDialog

import api.update as update


class Ui_Form(QDialog):
    def __init__(self, public_info, latest_version, notes, parent=None):
        super().__init__(parent)
        self.public_info = public_info
        self._new_version = latest_version
        self.setWindowTitle("软件更新")
        self.resize(600, 460)
        self.setMinimumSize(380, 240)
        self.setModal(True)
        self.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint)
        icon_path = os.path.join(os.path.dirname(__file__), '..', 'assets', 'icon.ico')
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        versions = QtWidgets.QLabel(self)
        versions.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        versions.setWordWrap(True)
        versions.setText(f"当前版本：{public_info.version}    最新版本：{latest_version}")
        layout.addWidget(versions)

        self.textBrowser = QtWidgets.QTextBrowser(self)
        self.textBrowser.setOpenLinks(False)
        self.textBrowser.anchorClicked.connect(self.open_link)
        doc = self.textBrowser.document()
        doc.setDocumentMargin(12)
        features = QtGui.QTextDocument.MarkdownFeature
        if notes and notes.strip():
            doc.setMarkdown(notes, features.MarkdownDialectGitHub | features.MarkdownNoHTML)
            self.textBrowser.moveCursor(QtGui.QTextCursor.MoveOperation.Start)
        else:
            self.textBrowser.setPlainText("此版本暂无更新说明，可点击“前往更新”查看发布页面。")
        layout.addWidget(self.textBrowser, 1)

        buttons = QtWidgets.QHBoxLayout()
        layout.addLayout(buttons)
        buttons.addStretch()
        for title, action in (("忽略此版本", self.ignore), ("前往更新", self.go_update), ("取消", self.cancel)):
            button = QtWidgets.QPushButton(title, self)
            button.clicked.connect(action)
            button.setAutoDefault(False)
            buttons.addWidget(button)
        update.update.logger.info("检测到更新")

    @staticmethod
    def open_link(url):
        if url.scheme() in ("https", "http") and url.host():
            QtGui.QDesktopServices.openUrl(url)

    def cancel(self):
        self.reject()

    def go_update(self):
        QtGui.QDesktopServices.openUrl(QtCore.QUrl('https://github.com/ularch/Easy_Cidaren/releases/latest'))
        self.accept()

    def ignore(self):
        try:
            self.public_info.ignore_version(self._new_version)
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, "保存失败", f"未能保存设置。{exc}")
            return
        self.accept()
