import logging
from copy import copy
import os
import sys
import subprocess
import threading

try:
    import winsound
except ImportError:
    winsound = None
from playsound import playsound

from PyQt6.QtGui import QAction, QIcon
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtWidgets import QMainWindow, QApplication, QMessageBox

import api.request_header as requests
import view.setting, view.introduce
from api.login import verify_token
from api.basic_api import get_self_study_tasks
from api.main_api import get_class_task
from util.basic_util import get_all_task, check_task_window, format_task_time
from log.log import set_log_token
from api.geuuid import get_uuid


class AccountWorker(QtCore.QThread):
    """一次登录验证或列表查询。仅 finished 后由主线程接收结果。"""
    def __init__(self, *, candidate=None, info=None, choice=None):
        super().__init__()
        self.candidate = candidate
        self.choice = choice
        self.info = info
        self.result = None
        self.error = None
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()

    def run(self):
        try:
            if not self.cancelled.is_set():
                self.result = verify_token(self.candidate) if self.candidate else self.fetch_tasks()
        except Exception as exc:
            self.error = exc

    def fetch_tasks(self):
        info = self.info
        if self.choice == 3:
            get_self_study_tasks(info)
        else:
            info._task_choices = self.choice
            get_class_task(info, 1)
            # 用第一页的总数确定上限，防止翻页过程中总数变化造成无休止的请求。
            for page in range(2, (info.task_total_count + 9) // 10 + 1):
                if self.cancelled.is_set():
                    return []
                if info.task_total_count <= (page - 1) * 10:
                    break
                get_class_task(info, page)
            get_all_task(info)

        # 先验证整批数据，再展示和启用任务操作。课程级字段只在自学条目缺失时补充。
        tasks = []
        for raw in info.task_list:
            if not isinstance(raw, dict) or not isinstance(raw.get('task_name'), str) or not raw['task_name'].strip():
                raise ValueError("任务数据缺少有效的任务名称")
            task = dict(raw)
            task['progress'] = task.get('progress') or 0
            if not isinstance(task['progress'], (int, float)):
                raise ValueError("任务进度格式错误")
            if self.choice == 3:
                course = info.self_study_course
                task['task_type'] = 3
                task['course_id'] = task.get('course_id') or course.get('course_id') or info.course_id
                if course.get('free') is not None:
                    task.setdefault('free', course['free'])
                if not task.get('list_id'):
                    raise ValueError("自学任务缺少单元信息")
            elif any(task.get(key) is None for key in ('task_id', 'task_type', 'release_id')):
                raise ValueError("班级任务缺少任务信息")
            if not task.get('course_id'):
                raise ValueError("任务缺少课程信息")
            tasks.append(task)
        return tasks


class UiMainWindow(QMainWindow):
    shutdown_ready = QtCore.pyqtSignal()
    output = "软件初始化成功！"

    def __init__(self, public_info, root_path, main_logger, task_worker_class):
        super(UiMainWindow, self).__init__()
        self.public_info = public_info
        self.root_path = root_path
        self.main_logger = main_logger or logging.getLogger(__name__)
        self.task_worker_class = task_worker_class
        self.token = ''
        self.task_worker = None
        self._batch_mode = False
        self._stopping = False
        self._close_pending = False
        self._outcome = None
        self.account_worker = None
        self.update_thread = None
        self.builtin_dialog = None
        self.setupUi(self)
        self._task_state_timer = QtCore.QTimer(self)
        self._task_state_timer.setInterval(30000)
        self._task_state_timer.timeout.connect(self._refresh_task_rows)
        self._refresh_timer = QtCore.QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.get_task_list)
        self.set_ui_enabled(True)

    def setupUi(self, MainWindow):
        MainWindow.setObjectName("MainWindow")
        MainWindow.setFixedSize(720, 400)
        icon_path = os.path.join(self.root_path, 'assets', 'icon.ico')
        if os.path.exists(icon_path):
            MainWindow.setWindowIcon(QIcon(icon_path))
        self.centralwidget = QtWidgets.QWidget(parent=MainWindow)
        self.centralwidget.setObjectName("centralwidget")
        self.output_info = QtWidgets.QTextBrowser(parent=self.centralwidget)
        self.output_info.setGeometry(QtCore.QRect(460, 40, 256, 181))
        self.output_info.setObjectName("textBrowser")
        self.label = QtWidgets.QLabel(parent=self.centralwidget)
        self.label.setGeometry(QtCore.QRect(20, 20, 71, 16))
        self.label.setObjectName("label")
        self.token_input = QtWidgets.QLineEdit(parent=self.centralwidget)
        self.token_input.setGeometry(QtCore.QRect(20, 40, 250, 20))
        self.token_input.setObjectName("token")
        self.login = QtWidgets.QPushButton(parent=self.centralwidget)
        self.login.setGeometry(QtCore.QRect(280, 40, 80, 24))
        self.login.setObjectName("login")
        self.login.clicked.connect(self.token_login)
        self.btn_get_token = QtWidgets.QPushButton(parent=self.centralwidget)
        self.btn_get_token.setGeometry(QtCore.QRect(364, 40, 92, 24))
        self.btn_get_token.setObjectName("btn_get_token")
        self.btn_get_token.clicked.connect(self.open_builtin_token_dialog)
        self.warn_info = QtWidgets.QLabel(parent=self.centralwidget)
        self.warn_info.setGeometry(QtCore.QRect(20, 68, 441, 16))
        self.warn_info.setStyleSheet("")
        self.warn_info.setObjectName("warn_info")
        self.label_3 = QtWidgets.QLabel(parent=self.centralwidget)
        self.label_3.setGeometry(QtCore.QRect(460, 20, 61, 16))
        self.label_3.setObjectName("label_3")
        self.label_4 = QtWidgets.QLabel(parent=self.centralwidget)
        self.label_4.setGeometry(QtCore.QRect(20, 90, 61, 16))
        self.label_4.setObjectName("label_4")
        self.user_info = QtWidgets.QLabel(parent=self.centralwidget)
        self.user_info.setGeometry(QtCore.QRect(20, 110, 441, 16))
        self.user_info.setObjectName("user_info")
        self.label_6 = QtWidgets.QLabel(parent=self.centralwidget)
        self.label_6.setGeometry(QtCore.QRect(20, 140, 71, 16))
        self.label_6.setObjectName("label_6")
        self.formLayoutWidget = QtWidgets.QWidget(parent=self.centralwidget)
        self.formLayoutWidget.setGeometry(QtCore.QRect(100, 140, 355, 22))
        self.formLayoutWidget.setObjectName("formLayoutWidget")
        self.task_type_layout = QtWidgets.QHBoxLayout(self.formLayoutWidget)
        self.task_type_layout.setContentsMargins(0, 0, 0, 0)
        self.task_type_layout.setSpacing(12)
        self.learn_task = QtWidgets.QRadioButton(parent=self.formLayoutWidget)
        self.learn_task.setObjectName("learn_task")
        self.learn_task.setChecked(True)
        self.learn_task.clicked.connect(self.get_task_list)
        self.task_type_layout.addWidget(self.learn_task)
        self.test_task = QtWidgets.QRadioButton(parent=self.formLayoutWidget)
        self.test_task.setObjectName("test_task")
        self.test_task.clicked.connect(self.get_task_list)
        self.task_type_layout.addWidget(self.test_task)
        self.self_study_task = QtWidgets.QRadioButton(parent=self.formLayoutWidget)
        self.self_study_task.setObjectName("self_study_task")
        self.self_study_task.clicked.connect(self.get_task_list)
        self.task_type_layout.addWidget(self.self_study_task)
        self.task_list = QtWidgets.QTableWidget(parent=self.centralwidget)
        self.task_list.setGeometry(QtCore.QRect(20, 170, 436, 80))
        self.task_list.setObjectName("task_list")
        # 四列：单选框 | 任务名 | 进度 | 得分，每列左对齐
        self.task_list.setColumnCount(4)
        self.task_list.verticalHeader().setVisible(False)
        self.task_list.horizontalHeader().setVisible(False)
        self.task_list.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.task_list.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.task_list.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.task_list.setShowGrid(False)
        self.task_list.setWordWrap(False)
        self.task_list.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.task_list.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.task_list.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.task_list.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.task_list.setColumnWidth(0, 30)
        self.task_list.setColumnWidth(2, 55)
        self.task_list.setColumnWidth(3, 75)
        # 目标任务选择：互斥单选框，勾选时同步选中表格行
        self.task_radio_group = QtWidgets.QButtonGroup(self)
        self.task_radio_group.setExclusive(True)
        self.task_list.itemClicked.connect(self._on_task_item_clicked)
        self.start_task = QtWidgets.QPushButton(parent=self.centralwidget)
        self.start_task.setGeometry(QtCore.QRect(20, 260, 140, 24))
        self.start_task.setObjectName("start_task")
        self.start_task.clicked.connect(self.start)
        self.batch_start = QtWidgets.QPushButton(parent=self.centralwidget)
        self.batch_start.setGeometry(QtCore.QRect(168, 260, 140, 24))
        self.batch_start.setObjectName("batch_start")
        self.batch_start.setText("一键刷题")
        self.batch_start.clicked.connect(self.start_batch)
        self.stop_task = QtWidgets.QPushButton(parent=self.centralwidget)
        self.stop_task.setGeometry(QtCore.QRect(316, 260, 140, 24))
        self.stop_task.setObjectName("stop_task")
        self.stop_task.clicked.connect(self.stop_current_task)
        # 当前任务名(一键刷题时显示正在执行的任务, 如 [2/6] 第五部分)
        self.progress_task_label = QtWidgets.QLabel(parent=self.centralwidget)
        self.progress_task_label.setGeometry(QtCore.QRect(20, 312, 680, 18))
        self.progress_task_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.progress_task_label.setStyleSheet("color: #404040; font-weight: bold;")
        self.progress_task_label.setText("")
        # 答题进度条
        self.progress_bar = QtWidgets.QProgressBar(parent=self.centralwidget)
        self.progress_bar.setGeometry(QtCore.QRect(20, 290, 436, 20))
        self.progress_bar.setObjectName("progress_bar")
        self.progress_bar.setValue(0)
        # 进度文字（已完成数/总数）
        self.progress_label = QtWidgets.QLabel(parent=self.centralwidget)
        self.progress_label.setGeometry(QtCore.QRect(466, 290, 50, 20))
        self.progress_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        # 答题对错统计(正确/错误)
        self.progress_right_label = QtWidgets.QLabel(parent=self.centralwidget)
        self.progress_right_label.setGeometry(QtCore.QRect(520, 290, 58, 20))
        self.progress_right_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.progress_right_label.setStyleSheet("color: #2e9e44; font-weight: bold;")
        self.progress_right_label.setText("")
        self.progress_wrong_label = QtWidgets.QLabel(parent=self.centralwidget)
        self.progress_wrong_label.setGeometry(QtCore.QRect(582, 290, 58, 20))
        self.progress_wrong_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.progress_wrong_label.setStyleSheet("color: #d0342c; font-weight: bold;")
        self.progress_wrong_label.setText("")
        self.progress_skip_label = QtWidgets.QLabel(parent=self.centralwidget)
        self.progress_skip_label.setGeometry(QtCore.QRect(644, 290, 58, 20))
        self.progress_skip_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.progress_skip_label.setStyleSheet("color: #808080; font-weight: bold;")
        self.progress_skip_label.setText("")
        self.follow_output = QtWidgets.QRadioButton(parent=self.centralwidget)
        self.follow_output.setGeometry(QtCore.QRect(607, 19, 101, 16))
        self.follow_output.setObjectName("follow_output")
        self.follow_output.setChecked(True)
        MainWindow.setCentralWidget(self.centralwidget)
        self.menubar = QtWidgets.QMenuBar(parent=MainWindow)
        self.menubar.setEnabled(True)
        self.menubar.setGeometry(QtCore.QRect(0, 0, 720, 33))
        self.menubar.setObjectName("menubar")
        self.menubar.setStyleSheet("""
            QMenuBar {
                background-color: palette(menu);
                color: palette(text);
                border: none;
            }
            QMenuBar::item {
                background: transparent;
                color: palette(text);
            }
            QMenuBar::item:selected {
                background: palette(highlight);
            }
            QMenuBar::item:pressed {
                background: palette(highlight);
            }
            QMenu {
                background-color: palette(menu);
                color: palette(text);
            }
            QMenu::item {
                color: palette(text);
            }
            QMenu::item:selected {
                background-color: palette(highlight);
            }
        """)

        self.menu_separator = QtWidgets.QFrame(parent=MainWindow)
        self.menu_separator.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        self.menu_separator.setFrameShadow(QtWidgets.QFrame.Shadow.Sunken)
        self.menu_separator.setObjectName("menu_separator")

        self.menu = QtWidgets.QMenu(parent=self.menubar)
        self.menu.setObjectName("menu")
        self.menu_2 = QtWidgets.QMenu(parent=self.menubar)
        self.menu_2.setObjectName("menu_2")
        MainWindow.setMenuBar(self.menubar)

        self.menu_separator.setGeometry(QtCore.QRect(0, 33, 720, 3))

        self.statusbar = QtWidgets.QStatusBar(parent=MainWindow)
        self.statusbar.setObjectName("statusbar")
        MainWindow.setStatusBar(self.statusbar)
        self.action = QtGui.QAction(parent=MainWindow)
        self.action.setObjectName("action")
        self.action_3 = QtGui.QAction(parent=MainWindow)
        self.action_3.setObjectName("action_3")
        self.action_4 = QtGui.QAction(parent=MainWindow)
        self.action_4.setObjectName("action_4")
        self.action_6 = QtGui.QAction(parent=MainWindow)
        self.action_6.setObjectName("action_6")
        self.action_7 = QtGui.QAction(parent=MainWindow)
        self.action_7.setObjectName("action_7")
        self.menu_get_token = QtWidgets.QMenu(parent=self.menubar)
        self.menu_get_token.setObjectName("menu_get_token")
        self.action_builtin = QtGui.QAction(parent=MainWindow)
        self.action_builtin.setObjectName("action_builtin")
        self.action_third_party = QtGui.QAction(parent=MainWindow)
        self.action_third_party.setObjectName("action_third_party")
        self.action_8 = QtGui.QAction(parent=MainWindow)
        self.action_8.setObjectName("action_8")
        self.action_open_logs = QtGui.QAction(parent=MainWindow)
        self.action_open_logs.setObjectName("action_open_logs")
        self.action_about = QtGui.QAction(parent=MainWindow)
        self.action_about.setObjectName("action_about")
        self.menu.addAction(self.action)
        self.menu.triggered[QAction].connect((self.open_settings))
        self.menu_2.addAction(self.action_4)
        self.menu_2.addSeparator()
        self.menu_2.addAction(self.action_6)
        self.menu_2.addAction(self.action_7)
        self.menu_2.addAction(self.action_about)
        self.menu_2.addSeparator()
        self.menu_2.addMenu(self.menu_get_token)
        self.menu_get_token.addAction(self.action_builtin)
        self.menu_get_token.addAction(self.action_third_party)
        self.action_builtin.triggered.connect(self.open_builtin_token_dialog)
        self.action_third_party.triggered.connect(self.get_token)
        # 注意：不要把 menu_get_token / menu_2 的 triggered 再连到 open_helper 处理「内置」「第三方」。
        # macOS 原生菜单栏下子项不向父菜单冒泡，而 Windows 下会冒泡——两种行为叠加会让同一次点击
        # 打开多个 Token 对话框（每个都会起 mitmdump、抢 8888 端口、改系统代理）。
        # 这两个菜单项只由上面两条 action 的直接连接负责，跨平台行为一致。
        self.action_open_logs.setText("导出日志文件")
        self.menu_2.addAction(self.action_open_logs)
        self.menu_2.triggered[QAction].connect((self.open_helper))
        self.menubar.addAction(self.menu.menuAction())
        self.menubar.addAction(self.menu_2.menuAction())
        self.retranslate_ui(MainWindow)
        QtCore.QMetaObject.connectSlotsByName(MainWindow)

    def retranslate_ui(self, MainWindow):
        _translate = QtCore.QCoreApplication.translate
        MainWindow.setWindowTitle(
            _translate("MainWindow", f"EasyCidaren_v{self.public_info.version}（github免费开源，严禁倒卖，作者ularch）"))
        self.output_info.setHtml(_translate("MainWindow", f"<pre>{UiMainWindow.output}</pre>"))
        self.label.setText(_translate("MainWindow", "用户token："))
        self.login.setText(_translate("MainWindow", "登录"))
        self.btn_get_token.setText(_translate("MainWindow", "获取Token"))
        self.label_3.setText(_translate("MainWindow", "输出信息："))
        self.label_4.setText(_translate("MainWindow", "用户信息："))
        self.user_info.setText(_translate("MainWindow", "未获取"))
        self.label_6.setText(_translate("MainWindow", "待完成任务："))
        self.learn_task.setText(_translate("MainWindow", "班级自学任务"))
        self.test_task.setText(_translate("MainWindow", "班级测试任务"))
        self.self_study_task.setText(_translate("MainWindow", "自学任务"))
        self.start_task.setText(_translate("MainWindow", "开始任务"))
        self.stop_task.setText(_translate("MainWindow", "中止任务"))
        self.follow_output.setText(_translate("MainWindow", "随新消息滚动"))
        self.menu.setTitle(_translate("MainWindow", "设置"))
        self.menu_2.setTitle(_translate("MainWindow", "帮助"))
        self.action.setText(_translate("MainWindow", "首选项..."))
        self.action_4.setText(_translate("MainWindow", "使用教程"))
        self.action_6.setText(_translate("MainWindow", "项目首页"))
        self.action_7.setText(_translate("MainWindow", "作者首页"))
        self.menu_get_token.setTitle(_translate("MainWindow", "获取 token"))
        self.action_builtin.setText(_translate("MainWindow", "内置"))
        self.action_third_party.setText(_translate("MainWindow", "第三方"))
        self.action_open_logs.setText(_translate("MainWindow", "导出日志文件"))
        self.action_about.setText(_translate("MainWindow", "关于"))

    def update_output_info(self, info):
        """
        刷新前端输出信息
        :param info:
        :return:
        """
        self.output = self.output + f"\n{info}"
        self.output_info.setHtml(f"<pre style='white-space:pre-wrap;word-wrap:break-word;'>{self.output}</pre>")
        if self.follow_output.isChecked():
            scrollbar = self.output_info.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())

    def _clear_task_list(self):
        self._refresh_timer.stop()
        self._task_state_timer.stop()
        self.task_list.setRowCount(0)
        self.public_info.clear_task_list()
        self.start_task.setEnabled(False)
        self.batch_start.setEnabled(False)

    def _clear_account(self):
        self._clear_task_list()
        self.token = ''
        self.output = UiMainWindow.output
        self.output_info.setPlainText(self.output)
        self.user_info.setText("未获取")
        self.public_info.course_id = ''
        self.public_info.reset_counts()
        self._clear_progress()
        requests.clear_token()

    def token_login(self):
        if self.task_worker is not None or self.account_worker is not None or self._close_pending:
            return
        # 重新登录从未登录状态开始。任何失败均不能遗留上一账号的列表或会话。
        self._clear_account()
        self.warn_info.setStyleSheet("color: red;")
        candidate = self.token_input.text().split('\n', 1)[0].strip()
        if not candidate:
            self.warn_info.setText("登录失败！请输入token！")
            return
        self.warn_info.setText("正在登录…")
        set_log_token(candidate)
        self._start_account_worker(AccountWorker(candidate=candidate))

    def _start_account_worker(self, worker):
        self.account_worker = worker
        self.set_ui_enabled(False)
        worker.finished.connect(self._account_finished)
        try:
            worker.start()
        except Exception as exc:
            worker.error = exc
            self._account_finished()

    def _account_finished(self):
        worker = self.account_worker
        if worker is None:
            return
        self.account_worker = None
        worker.deleteLater()
        if self._close_pending:
            set_log_token(self.token)
            self.close()
            return
        if worker.cancelled.is_set():
            set_log_token(self.token)
            if worker.candidate:
                self.warn_info.setText("已取消登录")
            else:
                self.update_output_info("已取消获取任务列表")
            self.set_ui_enabled(True)
            return
        if worker.candidate:
            self._login_finished(worker)
        else:
            self._tasks_finished(worker)

    def _login_finished(self, worker):
        candidate = worker.candidate
        try:
            if worker.error is not None:
                raise worker.error
            result = worker.result
            if isinstance(result, int):
                reasons = {
                    1: "token已过期，请重新获取！",
                    2: "HTTP请求错误！",
                    3: "请检查网络连接！",
                    4: "响应内容不是有效的JSON格式！",
                    5: "请检查token获取软件是否关闭！",
                    6: "请检查或关闭代理软件！",
                    7: "请检查网络连接！",
                    8: "需在词达人App或微信中完成安全验证后重试！",
                    9: "登录接口返回格式已变更，请更新到最新版本或反馈给作者！",
                }
                self.warn_info.setText("登录失败！" + reasons.get(result, "无法确认登录状态"))
                return
            user = result['data']['user_info']
            details = " ".join(str(user.get(key) or '') for key in
                               ('student_name', 'student_code', 'school_name', 'class_name'))
            requests.set_token(candidate)
            self.token = candidate
            self.public_info.course_id = user.get('course_id') or ''
            self.user_info.setText(details)
            self.warn_info.setStyleSheet("color: green;")
            self.warn_info.setText("登录成功！")
            self.update_output_info("登录成功！")
        except Exception as exc:
            self.main_logger.error("登录过程发生未预期异常", exc_info=True)
            self._clear_account()
            self.warn_info.setText(f"登录失败！发生未预期错误（{type(exc).__name__}）")
            QMessageBox.warning(self, "登录失败", self.warn_info.text())
            return
        finally:
            set_log_token(self.token)
            self.set_ui_enabled(True)
        self.get_task_list()

    def get_task_list(self):
        if (self.task_worker is not None or self.account_worker is not None
                or self.builtin_dialog is not None or self._close_pending):
            return
        self._clear_task_list()
        if not self.token:
            return
        choice = 3 if self.self_study_task.isChecked() else (1 if self.learn_task.isChecked() else 2)
        self.update_output_info("开始获取：" + {1: "班级学习任务", 2: "班级测试任务", 3: "自学任务"}[choice])
        info = copy(self.public_info)
        info.clear_task_list()
        self._start_account_worker(AccountWorker(info=info, choice=choice))

    def _tasks_finished(self, worker):
        try:
            if worker.error is not None:
                raise worker.error
            tasks = worker.result
            self.public_info.self_study_course = worker.info.self_study_course
            self.public_info._task_choices = worker.choice
            for row, task in enumerate(tasks):
                self.task_list.insertRow(row)
                self._build_task_row(row, task)
                self._apply_task_row_state(row, task)
            self.public_info.task_list = tasks
            if tasks:
                self._task_state_timer.start()
            self.update_output_info("获取成功！" if tasks else "没有任务！")
        except Exception as exc:
            self._clear_task_list()
            self.main_logger.error(f"获取任务列表失败: {exc}")
            self.update_output_info(f"获取任务列表失败: {exc}")
            QMessageBox.warning(self, "获取任务列表失败", str(exc))
        finally:
            self.set_ui_enabled(True)

    def _build_task_row(self, row, task):
        """建立任务行的控件骨架: 单选框 + 禁用态灰点(默认隐藏), 可用性由 _apply_task_row_state 决定"""
        radio_container = QtWidgets.QWidget(self.task_list)
        radio_layout = QtWidgets.QHBoxLayout(radio_container)
        radio_layout.setContentsMargins(0, 0, 0, 0)
        radio_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        radio = QtWidgets.QRadioButton(radio_container)
        radio.clicked.connect(lambda checked, r=row: self._select_task_row(r))
        radio_layout.addWidget(radio)
        self.task_radio_group.addButton(radio)

        dot = QtWidgets.QLabel(radio_container)
        dot.setFixedSize(20, 20)
        dot_pixmap = QtGui.QPixmap(20, 20)
        dot_pixmap.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(dot_pixmap)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor("#999999"))
        painter.drawEllipse(1, 1, 17, 17)
        painter.end()
        dot.setPixmap(dot_pixmap)
        dot.hide()
        radio_layout.addWidget(dot)

        self.task_list.setCellWidget(row, 0, radio_container)

    @staticmethod
    def _task_block_reason(task):
        """任务不可执行原因: 课程未激活优先, 其余交给时间窗预检; None=可执行"""
        if task.get('free', 1) != 1:
            return '课程未激活，请先在词达人 App/微信中激活本教材'
        return check_task_window(task)

    def _apply_task_row_state(self, row, task):
        """
        按当前时间重算本行可用性: 未开放/已过期/已完成 -> 移除单选框、显示灰点、整行置灰
        可重复调用(定时刷新时复用)
        """
        progress = task.get('progress', 0) or 0
        done = self.test_task.isChecked() and progress >= 100
        reason = '已完成的测试任务不可重试' if done else self._task_block_reason(task)
        disabled = bool(reason)

        radio_container = self.task_list.cellWidget(row, 0)
        if radio_container is not None:
            radio = radio_container.findChild(QtWidgets.QRadioButton)
            dots = radio_container.findChildren(QtWidgets.QLabel)
            dot = dots[0] if dots else None
            if disabled:
                if radio is not None:
                    self.task_radio_group.removeButton(radio)   # 移出按钮组后无法再被选中
                    radio.setChecked(False)
                    radio.hide()
                if dot is not None:
                    dot.show()
                radio_container.setToolTip(reason)
            else:
                if dot is not None:
                    dot.hide()
                if radio is not None:
                    radio.show()
                    if radio.group() is None:
                        self.task_radio_group.addButton(radio)
                radio_container.setToolTip('')

        score = task.get('score') or 0
        score_text = str(score)
        if task.get('over_status') == 1:
            try:
                start_ms = int(task.get('start_time') or 0)
            except (TypeError, ValueError):
                start_ms = 0
            score_text += f" ({format_task_time(start_ms)} 开放)" if start_ms else " (未开始)"

        # 任务数据存入三个数据列单元格，点任意列都能取到任务
        for col, text in enumerate([task['task_name'], f"{progress}%", score_text], start=1):
            cell = self.task_list.item(row, col)
            if cell is None:
                cell = QtWidgets.QTableWidgetItem()
                self.task_list.setItem(row, col, cell)
            cell.setText(text)
            cell.setData(QtCore.Qt.ItemDataRole.UserRole, task)
            # 已完成的任务显示绿色
            if progress >= 100:
                cell.setForeground(QtGui.QColor("green"))
            # 不可执行(未开放/已过期)的任务置灰
            elif disabled:
                cell.setForeground(QtGui.QColor("#808080"))
            else:
                cell.setData(QtCore.Qt.ItemDataRole.ForegroundRole, None)   # 恢复默认颜色
            cell.setToolTip(reason or '')

    def _refresh_task_rows(self):
        """定时重算每行可用性: 未开始的任务到点后自动点亮"""
        if self.task_worker is not None:
            return
        for row in range(self.task_list.rowCount()):
            item = self.task_list.item(row, 1)
            if item is None:
                continue
            task = item.data(QtCore.Qt.ItemDataRole.UserRole)
            if isinstance(task, dict):
                self._apply_task_row_state(row, task)

    def _select_task_row(self, row):
        """
        勾选单选框时同步选中表格行
        :param row:
        :return:
        """
        item = self.task_list.item(row, 1)
        if item:
            self.task_list.setCurrentItem(item)

    def _on_task_item_clicked(self, item):
        """
        点击任务行时自动勾选该行单选框
        :param item:
        :return:
        """
        try:
            task = item.data(QtCore.Qt.ItemDataRole.UserRole)
            if self.test_task.isChecked() and task and task.get('progress', 0) >= 100:
                return
            reason = self._task_block_reason(task) if isinstance(task, dict) else None
            if reason:
                self.update_output_info(f"{task.get('task_name')} {reason}，暂不可选")
                return
            row = item.row()
            widget = self.task_list.cellWidget(row, 0)
            radio = widget.findChild(QtWidgets.QRadioButton) if widget else None
            if radio and not radio.isChecked():
                radio.setChecked(True)
        except Exception as e:
            self.main_logger.error(f"选择任务行失败: {e}")

    def start(self):
        if self.task_worker is not None or self.account_worker is not None or self._close_pending or not self.token:
            return
        try:
            current_item = self.task_list.currentItem()
            if self.public_info.task_list and current_item:
                if self.self_study_task.isChecked():
                    self.main_logger.info("开始自学任务")
                elif self.learn_task.isChecked():
                    self.main_logger.info("开始班级学习任务")
                else:
                    self.main_logger.info("开始班级测试任务")
                task_info = current_item.data(QtCore.Qt.ItemDataRole.UserRole)
                if self.test_task.isChecked() and task_info.get('progress', 0) >= 100:
                    self.update_output_info("已完成的测试任务不可重试")
                    QMessageBox.warning(self, "提示", "已完成的测试任务不可重试")
                    return
                task_name = task_info['task_name']
                # 未开放/已过期的任务不允许开始(界面已置灰, 这里再兜一层)
                reason = self._task_block_reason(task_info)
                if reason:
                    self.update_output_info(f"{task_name} {reason}，无法开始")
                    QMessageBox.warning(self, "任务不可开始", f"{task_name}\n{reason}")
                    return
                self.update_output_info(f"开始任务{task_name}")
                reply = QMessageBox.question(self, f"开始任务{task_name}",
                                             f"确认开始任务{task_name}吗？\n任务开始后，主页面将无法操作，可点击“中止任务”按钮手动中止任务\n系统将在后台自动执行刷题\n运行期间请勿关闭程序窗口",
                                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                             QMessageBox.StandardButton.Yes)
                if reply == QMessageBox.StandardButton.Yes:
                    self._start_worker([task_info], batch=False)
                    self.update_output_info("任务已在后台开始执行...")
            else:
                self.update_output_info("没有可执行的任务")
        except Exception as e:
            self.main_logger.error(f"运行出错，错误信息：{e}")
            self.update_output_info(f"运行出错，错误信息：{e}")

    def start_batch(self):
        """一键刷题：按顺序自动执行列表中所有未完成的任务"""
        try:
            if self.task_worker is not None or self.account_worker is not None or self._close_pending:
                return
            if not self.token:
                self.update_output_info("请先登录后再使用一键刷题")
                return
            runnable, pending = [], []
            for t in self.public_info.task_list:
                if t.get('progress', 0) >= 100:
                    continue
                reason = self._task_block_reason(t)
                if reason:
                    pending.append((t.get('task_name'), reason))
                else:
                    runnable.append(t)
            tasks = runnable
            if not tasks:
                self.update_output_info(f"没有可执行的任务（{len(pending)} 个尚未开放或已过期）")
                return
            skipped = len(self.public_info.task_list) - len(tasks) - len(pending)
            pending_text = ""
            if pending:
                pending_text = f"\n其中 {len(pending)} 个尚未开放或已过期，将跳过：\n" + "\n".join(
                    f"  · {name} {reason}" for name, reason in pending[:4])
                if len(pending) > 4:
                    pending_text += f"\n  · …等共 {len(pending)} 个"
            reply = QMessageBox.question(
                self,
                "一键刷题",
                f"将按顺序自动执行 {len(tasks)} 个任务"
                + (f"（已跳过 {skipped} 个已完成任务）" if skipped else "")
                + pending_text
                + "\n任务开始后，主页面将无法操作，可点击“中止任务”按钮手动中止任务\n运行期间请勿关闭程序窗口",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
            self._start_worker(tasks, batch=True)
            self.update_output_info(f"开始一键刷题：共 {len(tasks)} 个任务")
        except Exception as e:
            self.main_logger.error(f"一键刷题启动失败: {e}")
            self.update_output_info(f"运行出错，错误信息：{e}")

    def _start_worker(self, tasks, *, batch):
        if self.task_worker is not None or self.account_worker is not None or self._close_pending or not self.token:
            return
        self._refresh_timer.stop()
        self._batch_mode = batch
        self._outcome = None
        self._stopping = False
        self.public_info.reset_counts()
        self._clear_progress()
        worker = self.task_worker_class(tasks, batch_mode=batch, context=self.public_info)
        worker.task_finished.connect(self.on_task_finished)
        worker.task_error.connect(self.on_task_error)
        worker.task_progress.connect(self.update_progress)
        worker.task_notice.connect(self.on_task_notice)
        worker.batch_finished.connect(self.on_batch_finished)
        worker.finished.connect(self._on_worker_finished)
        self.task_worker = worker
        self.set_ui_enabled(False)
        try:
            worker.start()
        except Exception:
            self.task_worker = None
            worker.deleteLater()
            self.set_ui_enabled(True)
            raise

    def _clear_progress(self):
        self.progress_bar.setValue(0)
        for label in (self.progress_label, self.progress_task_label, self.progress_right_label,
                      self.progress_wrong_label, self.progress_skip_label):
            label.clear()

    def update_progress(self, progress_text):
        """
        更新进度
        :param progress_text: 格式 "done/total|right|wrong|skip|index/total|task_name"
        :return:
        """
        # 先按 | 切分(避免 index/total 段中的 / 破坏 done/total 解析)
        segments = progress_text.split('|', 5)
        dt = segments[0].split('/')
        if len(dt) == 2:
            try:
                done = int(dt[0])
                total = int(dt[1])
                self.progress_bar.setMaximum(total)
                self.progress_bar.setValue(done)
                self.progress_label.setText(f"{done}/{total}")
                if len(segments) > 2:
                    self.progress_right_label.setText(f"正确 {segments[1]}")
                    self.progress_wrong_label.setText(f"错误 {segments[2]}")
                    if len(segments) > 3:
                        self.progress_skip_label.setText(f"跳过 {segments[3]}")
                        if len(segments) > 5:
                            self.progress_task_label.setText(f"[{segments[4]}] {segments[5]}")
            except ValueError:
                pass

    def on_task_finished(self, message):
        # 业务完成信号可能早于 run() 返回。这里只记录结果，不释放线程或恢复操作。
        self.main_logger.info(message)
        if self._batch_mode:
            self.update_output_info(message)
            self._clear_progress()
        else:
            self._outcome = ('success', message)

    def on_batch_finished(self, summary):
        incomplete = getattr(self.task_worker, 'batch_incomplete', False)
        self._outcome = ('incomplete' if incomplete else 'batch', summary)

    def on_task_notice(self, message):
        self.main_logger.info(message)
        self.update_output_info(message)

    def on_task_error(self, error_message):
        self._outcome = ('error', error_message)

    @QtCore.pyqtSlot()
    def _on_worker_finished(self):
        worker = self.sender()
        if worker is not self.task_worker or worker is None:
            return
        worker.deleteLater()
        self.task_worker = None
        stopped = self._stopping
        self._stopping = self._batch_mode = False
        outcome = self._outcome
        self._outcome = None
        self._clear_progress()
        if self._close_pending:
            self.close()
            return

        # 已执行的任务可能改变服务端进度，刷新前旧列表不可再次提交。
        self._clear_task_list()
        self.set_ui_enabled(True)
        if stopped:
            self.update_output_info("任务已停止")
            QMessageBox.information(self, "任务停止", "任务已停止")
        elif outcome is None or outcome[0] == 'error':
            message = outcome[1] if outcome else "任务线程意外退出"
            self.main_logger.error(message)
            self.update_output_info(message)
            QMessageBox.warning(self, "任务已停止", message + "\n处理后可点击任务类型刷新列表。")
            # 验证、登录失效或提交未确认时不要自动触发后续请求。
            return
        elif outcome[0] == 'incomplete':
            self.update_output_info(outcome[1])
            QMessageBox.warning(self, "本批任务未全部完成", outcome[1])
        else:
            kind, message = outcome
            self.update_output_info(message)
            if self.public_info.play_music:
                threading.Thread(target=self.play_music, daemon=True).start()
            title = "一键刷题完成" if kind == 'batch' else "任务完成！"
            QMessageBox.information(self, title, message)
        if self.token and not self._close_pending:
            self._refresh_timer.start(1000)

    def open_settings(self, m):
        """
        打开设置
        :param m:
        :return:
        """
        if m.text() == "首选项...":
            self.settings = view.setting.Ui_Form(self.public_info)
            self.settings.show()

    def open_helper(self, m):
        """
        打开帮助
        :param m:
        :return:
        """
        if m.text() == "使用教程":
            self.use_introduction = view.introduce.Ui_Form()
            self.use_introduction.show()
        elif m.text() == "关于Easy_Cidaren":
            QtGui.QDesktopServices.openUrl(QtCore.QUrl('https://github.com/ularch/Easy_Cidaren'))
        elif m.text() == "关于作者":
            QtGui.QDesktopServices.openUrl(QtCore.QUrl('https://github.com/ularch'))
        elif m.text() == "关于":
            uid = get_uuid()
            msg_box = QMessageBox()
            msg_box.setWindowTitle("关于")
            msg_box.setText(f"EasyCidaren\n版本: {self.public_info.version}\n作者: ularch\n开源地址: https://github.com/ularch/Easy_Cidaren\n唯一设备ID: {uid}")
            msg_box.setIcon(QMessageBox.Icon.Information)
            copy_button = msg_box.addButton("复制", QMessageBox.ButtonRole.ActionRole)
            close_button = msg_box.addButton("关闭", QMessageBox.ButtonRole.AcceptRole)
            msg_box.setDefaultButton(close_button)
            msg_box.exec()
            if msg_box.clickedButton() == copy_button:
                clipboard = QApplication.clipboard()
                info_text = f"EasyCidaren\n版本: {self.public_info.version}\n作者: ularch\n开源地址: https://github.com/ularch/Easy_Cidaren\n唯一设备ID: {uid}"
                clipboard.setText(info_text)
                QMessageBox.information(self, "复制成功", "已将相关信息复制到剪贴板")
        # 「内置」「第三方」不在此处理：它们只由 action_builtin / action_third_party 的
        # 直接 triggered 连接负责（见 setupUi），此处若再处理会在菜单信号冒泡时重复弹窗
        elif m.text() == "导出日志文件":
            from log.log import export_logs
            export_logs(self)

    def play_music(self):
        """
        播放音乐
        :return:
        """
        if hasattr(self.public_info, 'music_path') and self.public_info.music_path:
            if os.path.exists(self.public_info.music_path):
                music_path = self.public_info.music_path
            else:
                music_path = self.root_path + "/assets/music.wav"
                self.main_logger.error("自定义音乐文件不存在，使用默认音乐")
        else:
            music_path = self.root_path + "/assets/music.wav"
        try:
            playsound(music_path)
        except Exception as e:
            self.main_logger.info(f"playsound播放失败: {e}")
            if winsound:
                try:
                    winsound.PlaySound(music_path, winsound.SND_FILENAME)
                except Exception as e2:
                    self.main_logger.info(f"winsound播放失败: {e2}")
            elif sys.platform == 'darwin':
                try:
                    subprocess.Popen(['afplay', music_path])
                except Exception as e2:
                    self.main_logger.info(f"afplay播放失败: {e2}")

    def get_token(self):
        """
        打开获取 token 界面
        :return:
        """
        if self.task_worker is not None or self.account_worker is not None or self._close_pending:
            return
        if sys.platform != 'win32':
            QMessageBox.information(
                self,
                "提示",
                "第三方 exe 工具仅支持 Windows。\nmacOS 用户请点击「获取 token」->「内置」进行抓包，或直接粘贴 Token。"
            )
            return
        exe_path = os.path.join(self.root_path, "get token", "词达人token获取.exe")
        try:
            subprocess.Popen([exe_path], shell=True)
        except:
            self.main_logger.info("词达人token获取.exe打开失败")

    def open_builtin_token_dialog(self):
        """
        打开内置 token 获取功能
        :return:
        """
        if self.task_worker is not None or self.account_worker is not None or self._close_pending or self.builtin_dialog is not None:
            return
        self.main_logger.info("点击打开内置 Token 获取窗口")
        # exec() 会继续派发定时器事件，不能让旧账号的延时刷新抢占登录线程。
        remaining = self._refresh_timer.remainingTime()
        self._refresh_timer.stop()
        previous_token = self.token
        try:
            from view.builtin_token import BuiltinTokenDialog
            fetch_token_path = os.path.join(self.root_path, "get token", "fetch_token")
            if not os.path.exists(fetch_token_path):
                QMessageBox.critical(self, "错误", f"fetch_token 目录不存在：{fetch_token_path}")
                return
            self.builtin_dialog = BuiltinTokenDialog(parent=self, fetch_token_path=fetch_token_path)
            self.builtin_dialog.captured.connect(self.on_builtin_token_captured)
            self.builtin_dialog.exec()
        except ImportError as e:
            QMessageBox.critical(self, "错误", f"无法导入 builtin_token 模块：{e}")
            self.main_logger.error(f"导入 builtin_token 模块失败: {e}")
        except Exception as e:
            QMessageBox.critical(self, "错误", f"打开内置 token 获取功能失败：{e}")
            self.main_logger.error(f"打开内置 token 获取功能失败: {e}", exc_info=True)
        finally:
            if self.builtin_dialog is not None:
                self.builtin_dialog.deleteLater()
                self.builtin_dialog = None
            if self._close_pending:
                QtCore.QTimer.singleShot(0, self.close)
            elif (remaining >= 0 and self.token and self.token == previous_token
                  and self.account_worker is None and self.task_worker is None):
                self._refresh_timer.start(remaining)

    def on_builtin_token_captured(self, token):
        """
        内置 token 获取功能捕获 token
        :param token:
        :return:
        """
        if self.task_worker is not None or self.account_worker is not None or self._close_pending:
            return
        if token:
            self.token_input.setText(token)
            self.update_output_info("Token 已自动填充到输入框")
            self.main_logger.info("内置 token 捕获成功，已自动填充")
            reply = QMessageBox.question(
                self,
                "自动登录",
                "Token 已捕获成功！是否立即登录？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.token_login()

    def set_ui_enabled(self, enabled):
        enabled = enabled and self.task_worker is None and self.account_worker is None and not self._close_pending
        for widget in (self.token_input, self.login, self.btn_get_token, self.learn_task, self.test_task,
                       self.self_study_task, self.task_list, self.menu, self.menu_2):
            widget.setEnabled(enabled)
        can_start = enabled and bool(self.token and self.public_info.task_list)
        self.start_task.setEnabled(can_start)
        self.batch_start.setEnabled(can_start)
        self.stop_task.setText("取消请求" if self.account_worker else "中止任务")
        self.stop_task.setEnabled(not self._close_pending and (
            (self.account_worker is not None and not self.account_worker.cancelled.is_set())
            or (self.task_worker is not None and not self._stopping)))

    def _request_stop(self):
        if self.task_worker is None or self._stopping:
            return
        self._stopping = True
        self.stop_task.setEnabled(False)
        self.task_worker.stop()
        self.update_output_info("正在中止任务，等待当前操作退出…")

    def stop_current_task(self):
        if self.account_worker is not None:
            self.account_worker.cancel()
            self.stop_task.setEnabled(False)
            self.update_output_info("正在取消，等待当前网络请求结束…")
            return
        worker = self.task_worker
        if worker is None or self._stopping:
            return
        reply = QMessageBox.question(
            self, "确认停止", "确定要停止当前任务吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        # 模态对话框期间任务也可能已结束。
        if reply == QMessageBox.StandardButton.Yes and self.task_worker is worker:
            self._request_stop()

    def on_update_finished(self):
        self.update_thread = None
        if self._close_pending and self.task_worker is None:
            self.close()

    def closeEvent(self, event):
        if not self._close_pending:
            for name in ('settings', 'use_introduction'):
                window = getattr(self, name, None)
                if window is not None:
                    window.close()
        self._close_pending = True
        self._refresh_timer.stop()
        self._task_state_timer.stop()
        if self.task_worker or self.account_worker or self.update_thread or self.builtin_dialog:
            event.ignore()
            self.set_ui_enabled(False)
            if self.task_worker is not None:
                self.setWindowTitle("正在停止任务…")
                self._request_stop()
            elif self.builtin_dialog is not None:
                self.setWindowTitle("正在恢复系统网络设置…")
                self.builtin_dialog.reject()
            elif self.account_worker is not None:
                self.account_worker.cancel()
                self.setWindowTitle("正在结束登录或任务列表请求…")
            else:
                # 检查更新无需用户等待。事件循环继续运行，直到线程正常退出。
                self.hide()
            return
        super().closeEvent(event)
        if event.isAccepted():
            self.shutdown_ready.emit()
