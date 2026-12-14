import os
import sys
import subprocess
import threading
import time

try:
    import winsound
except ImportError:
    winsound = None
from playsound import playsound

from PyQt6.QtGui import QAction, QIcon
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtWidgets import QMainWindow, QApplication, QMessageBox

import api.request_header as requests
import view.setting, view.introduce, view.error
from api.login import verify_token
from api.main_api import get_class_task
from util.basic_util import get_all_task, check_task_window, format_task_time
from publicInfo.publicInfo import PublicInfo
from api.geuuid import get_uuid


class UiMainWindow(QMainWindow):
    output = "软件初始化成功！"

    def __init__(self, public_info, root_path, main_logger, task_worker_class):
        super(UiMainWindow, self).__init__()
        self.public_info = public_info
        self.root_path = root_path
        self.main_logger = main_logger
        self.task_worker_class = task_worker_class
        self.token = ''
        self.task_worker = None
        self._batch_mode = False
        self.setupUi(self)
        self._task_state_timer = QtCore.QTimer(self)
        self._task_state_timer.setInterval(30000)
        self._task_state_timer.timeout.connect(self._refresh_task_rows)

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
        self.formLayoutWidget.setGeometry(QtCore.QRect(100, 140, 211, 22))
        self.formLayoutWidget.setObjectName("formLayoutWidget")
        self.formLayout = QtWidgets.QFormLayout(self.formLayoutWidget)
        self.formLayout.setContentsMargins(0, 0, 0, 0)
        self.formLayout.setObjectName("formLayout")
        self.learn_task = QtWidgets.QRadioButton(parent=self.formLayoutWidget)
        self.learn_task.setObjectName("learn_task")
        self.learn_task.setChecked(True)
        self.learn_task.clicked.connect(self.get_task_list)
        self.formLayout.setWidget(0, QtWidgets.QFormLayout.ItemRole.LabelRole, self.learn_task)
        self.test_task = QtWidgets.QRadioButton(parent=self.formLayoutWidget)
        self.test_task.setObjectName("test_task")
        self.test_task.clicked.connect(self.get_task_list)
        self.formLayout.setWidget(0, QtWidgets.QFormLayout.ItemRole.FieldRole, self.test_task)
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

    def token_login(self):
        """
        登录
        :return:
        """
        # 外层兜底: Qt 槽函数里逃出的异常会触发 qFatal, 进程直接消失且不给用户任何提示
        try:
            self._token_login_impl()
        except Exception as e:
            if self.main_logger:
                self.main_logger.error(f"登录过程发生未预期异常: {e}", exc_info=True)
            self.warn_info.setStyleSheet("color: red;")
            self.warn_info.setText(f"登录失败！发生未预期错误：{e}")
            QMessageBox.warning(
                self, "登录失败",
                f"登录过程中发生未预期错误：\n{e}\n\n详细信息已写入日志，"
                "请通过「帮助->导出日志」反馈给作者。")

    def _token_login_impl(self):
        self.warn_info.setText("")
        input_text = self.token_input.text()
        if '\n' in input_text:
            self.token = input_text.split('\n')[0].strip()
        else:
            self.token = input_text.strip()
        if self.token == '':
            self.warn_info.setStyleSheet("color: red;")
            self.warn_info.setText("登录失败！请输入token！")
            return
        result = verify_token(self.token)
        self.warn_info.setStyleSheet("color: red;")
        if result == 1:
            self.warn_info.setText("登录失败！token已过期，请重新获取！")
        elif result == 2:
            self.warn_info.setText("登录失败！HTTP请求错误！")
        elif result == 3:
            self.warn_info.setText("登录失败！请检查网络连接！")
        elif result == 4:
            self.warn_info.setText("登录失败！响应内容不是有效的JSON格式！")
        elif result == 5:
            self.warn_info.setText("登录失败！请检查token获取软件是否关闭！")
        elif result == 6:
            self.warn_info.setText("登录失败！请检查或关闭代理软件！")
        elif result == 7:
            self.warn_info.setText("登录失败！请检查网络连接！")
        elif result == 8:
            self.warn_info.setText("登录失败！需在词达人App或微信中完成安全验证后重试！")
        elif result == 9:
            self.warn_info.setText("登录失败！登录接口返回格式已变更，请更新到最新版本或反馈给作者！")
        else:
            data = result.get('data') if isinstance(result, dict) else {}
            user_info = data.get('user_info') if isinstance(data, dict) else {}
            if not isinstance(user_info, dict):
                user_info = {}
            student_name = user_info.get('student_name', '')
            student_code = user_info.get('student_code', '')
            school_name = user_info.get('school_name', '')
            class_name = user_info.get('class_name', '')
            self.warn_info.setStyleSheet("color: green;")
            self.warn_info.setText("登录成功！")
            self.update_output_info("登录成功！")
            self.user_info.setText(f"{student_name} {student_code} {school_name} {class_name}")
            self.update_output_info("用户信息获取成功！")
            requests.set_token(self.token)
            self.get_task_list()

    def get_task_list(self):
        """
        获取任务列表
        :return:
        """
        self.task_list.setRowCount(0)
        if not self.user_info.text() == "未获取":
            if self.learn_task.isChecked():
                self.public_info._task_choices = 1
                self.update_output_info("开始获取：班级学习任务")
                self.main_logger.info("开始获取：班级学习任务")
            elif self.test_task.isChecked():
                self.public_info._task_choices = 2
                self.update_output_info("开始获取：班级测试任务")
                self.main_logger.info("开始获取：班级测试任务")
            self.public_info.class_task = []
            PublicInfo.task_type = 'ClassTask'
            PublicInfo.task_type_int = 2
            try:
                now_page = 1
                get_class_task(self.public_info, now_page)
                while self.public_info.task_total_count > now_page * 10:
                    now_page += 1
                    get_class_task(self.public_info, now_page)
                get_all_task(self.public_info)
            except Exception as e:
                # 网络请求失败(如服务端 11003 风控)时提示而非崩溃闪退
                self.main_logger.error(f"获取任务列表失败: {e}")
                self.update_output_info(f"获取任务列表失败: {e}")
                QtWidgets.QMessageBox.warning(self, "获取任务列表失败", str(e))
                return
            if not self.public_info.task_list == []:
                task_names = [task['task_name'] for task in self.public_info.task_list]
                self.main_logger.info(f'{task_names}')
                for task in self.public_info.task_list:
                    row = self.task_list.rowCount()
                    self.task_list.insertRow(row)
                    self._build_task_row(row, task)
                    self._apply_task_row_state(row, task)
                self.update_output_info("获取成功！")
                # 启动定时刷新: 未开始的任务到点后自动点亮(不重新请求接口)
                if not self._task_state_timer.isActive():
                    self._task_state_timer.start()
            else:
                self.update_output_info("获取失败！没有任务！")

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

    def _apply_task_row_state(self, row, task):
        """
        按当前时间重算本行可用性: 未开放/已过期/已完成 -> 移除单选框、显示灰点、整行置灰
        可重复调用(定时刷新时复用)
        """
        progress = task.get('progress', 0) or 0
        done = self.test_task.isChecked() and progress >= 100
        reason = '已完成的测试任务不可重试' if done else check_task_window(task)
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
        if self.task_worker is not None and self.task_worker.isRunning():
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
            reason = check_task_window(task) if isinstance(task, dict) else None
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
        try:
            current_item = self.task_list.currentItem()
            if not self.public_info.task_list == [] and not self.public_info.class_task == [] and current_item:
                if self.learn_task.isChecked():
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
                reason = check_task_window(task_info)
                if reason:
                    self.update_output_info(f"{task_name} {reason}，无法开始")
                    QMessageBox.warning(self, "任务不可开始", f"{task_name}\n{reason}")
                    return
                self.public_info._task_name = task_name
                self.public_info.class_task = [task_info]
                self.update_output_info(f"开始任务{task_name}")
                reply = QMessageBox.question(self, f"开始任务{task_name}",
                                             f"确认开始任务{task_name}吗？\n任务开始后，主页面将无法操作，可点击“中止任务”按钮手动中止任务\n系统将在后台自动执行刷题\n运行期间请勿关闭程序窗口",
                                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                             QMessageBox.StandardButton.Yes)
                if reply == QMessageBox.StandardButton.Yes:
                    task_info = self.public_info.class_task[0]
                    self.public_info.is_self_built = False
                    self._batch_mode = False
                    # 开启新任务周期: 清空上一轮对错/跳过计数
                    self.public_info.right_count = 0
                    self.public_info.wrong_count = 0
                    self.public_info.skip_count = 0
                    self.set_ui_enabled(False)
                    self.task_worker = self.task_worker_class([task_info], batch_mode=False)
                    self.task_worker.task_finished.connect(self.on_task_finished)
                    self.task_worker.task_error.connect(self.on_task_error)
                    self.task_worker.task_progress.connect(self.update_progress)
                    self.task_worker.task_notice.connect(self.on_task_notice)
                    self.task_worker.start()
                    self.update_output_info("任务已在后台开始执行...")
            else:
                self.update_output_info("没有可执行的任务")
        except Exception as e:
            self.main_logger.error(f"运行出错，错误信息：{e}")
            self.update_output_info(f"运行出错，错误信息：{e}")

    def start_batch(self):
        """一键刷题：按顺序自动执行列表中所有未完成的任务"""
        try:
            if self.user_info.text() == "未获取":
                self.update_output_info("请先登录后再使用一键刷题")
                return
            runnable, pending = [], []
            for t in self.public_info.task_list:
                if t.get('progress', 0) >= 100:
                    continue
                reason = check_task_window(t)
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
            self.public_info.is_self_built = False
            self._batch_mode = True
            # 开启新一轮一键刷题: 清空上一轮对错/跳过计数
            self.public_info.right_count = 0
            self.public_info.wrong_count = 0
            self.public_info.skip_count = 0
            self.set_ui_enabled(False)
            self.task_worker = self.task_worker_class(tasks, batch_mode=True)
            self.task_worker.task_finished.connect(self.on_task_finished)
            self.task_worker.task_error.connect(self.on_task_error)
            self.task_worker.task_progress.connect(self.update_progress)
            self.task_worker.task_notice.connect(self.on_task_notice)
            self.task_worker.batch_finished.connect(self.on_batch_finished)
            self.task_worker.start()
            self.update_output_info(f"开始一键刷题：共 {len(tasks)} 个任务")
        except Exception as e:
            self.main_logger.error(f"一键刷题启动失败: {e}")
            self.update_output_info(f"运行出错，错误信息：{e}")

    def update_progress(self, progress_text):
        """
        更新进度
        :param progress_text: 格式 "done/total|right|wrong|skip|index/total|task_name"
        :return:
        """
        # 先按 | 切分(避免 index/total 段中的 / 破坏 done/total 解析)
        segments = progress_text.split('|')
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
        """
        任务完成
        :param message:
        :return:
        """
        self.main_logger.info(f'{message}')
        if self._batch_mode:
            # 批量模式：不弹窗，输出信息并刷新任务列表，自动继续下一个任务
            self.update_output_info(message)
            self.progress_bar.setValue(0)
            self.progress_label.setText("")
            self.progress_task_label.setText("")
            self.progress_right_label.setText("")
            self.progress_wrong_label.setText("")
            self.progress_skip_label.setText("")
            self.get_task_list()
            return
        self.set_ui_enabled(True)
        self.progress_bar.setValue(self.progress_bar.maximum())
        music_thread = threading.Thread(target=self.play_music)
        music_thread.start()
        QtWidgets.QMessageBox.information(self, "任务完成！", message)
        task_name = self.public_info.class_task[0]['task_name']
        self.update_output_info(f"{task_name}运行完成")
        self.update_output_info(message)
        # 自动刷新任务列表，显示最新进度和得分
        time.sleep(1)
        self.get_task_list()
        if self.task_worker:
            self.task_worker.deleteLater()
            self.task_worker = None

    def on_batch_finished(self, summary):
        """
        一键刷题全部任务执行结束
        :param summary:
        :return:
        """
        self._batch_mode = False
        self.set_ui_enabled(True)
        self.progress_bar.setValue(0)
        self.progress_label.setText("")
        self.progress_right_label.setText("")
        self.progress_wrong_label.setText("")
        self.progress_skip_label.setText("")
        self.main_logger.info(summary)
        self.update_output_info(summary)
        music_thread = threading.Thread(target=self.play_music)
        music_thread.start()
        QtWidgets.QMessageBox.information(self, "一键刷题完成", summary)
        # 等服务端进度落库后再刷新
        time.sleep(1)
        self.get_task_list()
        if self.task_worker:
            self.task_worker.deleteLater()
            self.task_worker = None

    def on_task_notice(self, message):
        """
        任务执行中的提示信息
        :param message:
        :return:
        """
        self.main_logger.info(message)
        self.update_output_info(message)

    def on_task_error(self, error_message):
        """
        任务出错
        :param error_message:
        :return:
        """
        self._batch_mode = False
        self.set_ui_enabled(True)
        self.progress_bar.setValue(0)
        self.progress_label.setText("")
        self.progress_right_label.setText("")
        self.progress_wrong_label.setText("")
        self.progress_skip_label.setText("")
        self.main_logger.error(f"运行出错，错误信息：{error_message}")
        self.update_output_info(f"运行出错，错误信息：{error_message}")
        error = view.error.Ui_Form()
        error.exec()
        if self.task_worker:
            self.task_worker.deleteLater()
            self.task_worker = None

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
        self.main_logger.info("点击打开内置 Token 获取窗口")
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

    def on_builtin_token_captured(self, token):
        """
        内置 token 获取功能捕获 token
        :param token:
        :return:
        """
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
        self.token_input.setEnabled(enabled)
        self.login.setEnabled(enabled)
        self.learn_task.setEnabled(enabled)
        self.test_task.setEnabled(enabled)
        self.task_list.setEnabled(enabled)
        self.start_task.setEnabled(enabled)
        self.batch_start.setEnabled(enabled)
        self.menu.setEnabled(enabled)
        self.menu_2.setEnabled(enabled)
        if not enabled:
            self.stop_task.setEnabled(True)

    def stop_current_task(self):
        """
        停止当前任务
        :return:
        """
        if self.task_worker and self.task_worker.isRunning():
            reply = QMessageBox.question(
                self,
                "确认停止",
                "确定要停止当前任务吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.task_worker.stop()
                self.task_worker.quit()
                self.task_worker.wait()
                self._batch_mode = False
                self.set_ui_enabled(True)
                self.progress_bar.setValue(0)
                self.progress_label.setText("")
                self.progress_right_label.setText("")
                self.progress_wrong_label.setText("")
                self.progress_skip_label.setText("")
                self.update_output_info("任务已手动停止")
                QMessageBox.information(self, "任务停止", "任务已安全停止")
                self.task_worker.deleteLater()
                self.task_worker = None
                self.main_logger.info("任务已手动停止")
        else:
            return
