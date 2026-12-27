import os
from PyQt6 import QtCore, QtWidgets
from PyQt6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QMessageBox
from PyQt6.QtCore import QThread, pyqtSignal
from api.token_capture_service import TokenCaptureService
from log.log import Log

dialog_logger = Log("builtin_token").logger


class TokenCaptureWorker(QThread):
    """工作线程：负责在后台调用 Token 捕获服务"""
    status_update = pyqtSignal(str)

    def __init__(self, fetch_token_path):
        super().__init__()
        # 在 start() 前建立取消标志，避免用户立即关闭时丢失中止请求。
        self.service = TokenCaptureService(fetch_token_path)
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.service.start_capture(
                status_callback=self.status_update.emit,
                error_callback=self._record_error,
            )
        except Exception as exc:
            dialog_logger.exception("捕获线程发生异常")
            self.error = f"发生错误: {exc}"

    def _record_error(self, message):
        self.error = message

    def stop(self):
        self.service.stop()


class BuiltinTokenDialog(QDialog):
    """内置 Token 获取对话框"""
    
    captured = pyqtSignal(str)  # 捕获成功后通知主窗口的信号
    
    def __init__(self, parent=None, fetch_token_path=None):
        super().__init__(parent)
        self.fetch_token_path = fetch_token_path
        self.worker = None
        self._stopping = False
        self._close_pending = False
        self.setup_ui()
        dialog_logger.info("内置 Token 对话框已创建")
        
    def setup_ui(self):
        """设置 UI 界面"""
        self.setWindowTitle("内置获取 Token")
        self.setFixedSize(600, 400)
        
        # 主布局
        main_layout = QVBoxLayout(self)
        
        # 标题
        title_label = QLabel("内置 Token 获取工具")
        title_label.setStyleSheet("font-size: 16px; font-weight: bold; padding: 10px;")
        main_layout.addWidget(title_label)
        
        # 说明文本
        info_text = (
            "使用说明：\n"
            "1. 点击'开始捕获'按钮\n"
            "2. 打开 PC 微信并访词达人学生端\n"
            "3. 等待自动捕获 UserToken\n"
            "4. 捕获成功后会自动填充到主界面"
        )
        info_label = QLabel(info_text)
        info_label.setStyleSheet("padding: 10px; background-color: #f0f0f0; border-radius: 5px;")
        info_label.setWordWrap(True)
        main_layout.addWidget(info_label)
        
        # 状态显示区域
        status_label = QLabel("状态信息：")
        status_label.setStyleSheet("font-weight: bold; padding-top: 10px;")
        main_layout.addWidget(status_label)
        
        self.status_browser = QTextBrowser()
        self.status_browser.setMaximumHeight(150)
        self.status_browser.setStyleSheet("background-color: #fafafa;")
        main_layout.addWidget(self.status_browser)
        
        # 按钮布局
        button_layout = QHBoxLayout()
        
        self.start_button = QPushButton("开始捕获")
        self.start_button.clicked.connect(self.start_capture)
        button_layout.addWidget(self.start_button)
        
        self.stop_button = QPushButton("停止捕获")
        self.stop_button.clicked.connect(self.stop_capture)
        self.stop_button.setEnabled(False)
        button_layout.addWidget(self.stop_button)
        
        self.close_button = QPushButton("关闭")
        self.close_button.clicked.connect(self.close_dialog)
        button_layout.addWidget(self.close_button)
        
        main_layout.addLayout(button_layout)
        
        # 添加分隔线
        separator = QtWidgets.QFrame()
        separator.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        separator.setFrameShadow(QtWidgets.QFrame.Shadow.Sunken)
        main_layout.addWidget(separator)
        
        # 提示信息
        hint_label = QLabel("提示：如果捕获失败，请检查关闭其他代理软件或使用帮助->获取token中的第三方工具")
        hint_label.setStyleSheet("color: #666; font-size: 11px; padding: 5px;")
        hint_label.setWordWrap(True)
        main_layout.addWidget(hint_label)
    
    def append_status(self, message):
        """追加状态信息"""
        self.status_browser.append(message)
        # 自动滚动到底部
        scrollbar = self.status_browser.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
    
    def start_capture(self):
        """开始捕获 token"""
        if self.worker is not None:
            return
        if not self.fetch_token_path or not os.path.exists(self.fetch_token_path):
            dialog_logger.error(f"fetch_token 路径不存在: {self.fetch_token_path}")
            QMessageBox.warning(self, "错误", "fetch_token 路径不存在！")
            return
        
        dialog_logger.info("点击开始捕获按钮")
        
        # 清空之前的状态
        self.status_browser.clear()
        self._stopping = False
        self._close_pending = False
        
        # 禁用开始按钮，启用停止按钮
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.close_button.setEnabled(False)
        
        # 创建工作线程
        self.worker = TokenCaptureWorker(self.fetch_token_path)
        self.worker.status_update.connect(self.append_status)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()
        self.append_status("捕获线程已启动...")

    def stop_capture(self):
        if self.worker is not None and not self._stopping:
            self._stopping = True
            self.stop_button.setEnabled(False)
            self.append_status("正在停止，等待恢复系统代理…")
            self.worker.stop()

    @QtCore.pyqtSlot()
    def _worker_finished(self):
        worker = self.sender()
        if worker is None or self.worker is not worker:
            return
        self.worker = None
        worker.deleteLater()
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.close_button.setEnabled(True)
        # 先确认代理和后台进程已清理，再允许关闭、重试或登录。
        if worker.service.cleanup_error:
            QMessageBox.warning(self, "清理未完成", worker.service.cleanup_error)
        if self._close_pending:
            super().reject()
        elif self._stopping:
            self.append_status("已停止")
        elif worker.error:
            self.append_status(f"错误: {worker.error}")
            QMessageBox.critical(self, "错误", worker.error)
        elif worker.result and not worker.service.cleanup_error:
            self.accept()
            self.captured.emit(worker.result)
        worker.result = None

    def _defer_close(self):
        if self.worker is None:
            return False
        self._close_pending = True
        self.stop_capture()
        return True

    def close_dialog(self):
        self.reject()

    def closeEvent(self, event):
        if self._defer_close():
            event.ignore()
        else:
            super().closeEvent(event)

    def reject(self):
        if not self._defer_close():
            super().reject()
