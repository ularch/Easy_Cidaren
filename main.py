import os
import random
import sys
import time
from threading import Event

import requests

# 确保当前虚拟环境的 bin 目录在 PATH 中，方便子进程寻找 mitmdump 等工具
_venv_bin = os.path.dirname(sys.executable)
if _venv_bin and _venv_bin not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = _venv_bin + os.pathsep + os.environ.get("PATH", "")

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication, QMessageBox

if __name__ == '__main__':
    from util.instance import instance_lock
    from util.storage import check_writable

    app = QApplication(sys.argv)
    path = os.path.dirname(__file__)
    try:
        release_instance = instance_lock(path)
    except OSError:
        QMessageBox.warning(None, "Easy Cidaren", "无法创建实例锁，请检查软件目录和系统权限。")
        sys.exit(1)
    if release_instance is None:
        QMessageBox.warning(None, "Easy Cidaren", "此目录的程序已在运行，请勿重复启动。")
        sys.exit(0)
    app.aboutToQuit.connect(release_instance)
    try:
        check_writable(path)
    except OSError:
        QMessageBox.warning(None, "目录不可写", "无法写入 runtime 目录，设置、学习记录或日志可能无法保存。"
                            "请将整个软件文件夹移到有写入权限的位置后再运行。")

from answer_questions.answer_questions import answer, guess_answer, jump_read, submit
from api.basic_api import get_all_unit, get_unit_words, get_book_all_words
from api.main_api import get_exam, select_all_word, skip_exam
from api.response import (
    TASK_ERRORS, InvalidResponseError, SubmissionUnconfirmedError,
    TaskNotEffectiveError, WordSelectionRequiredError,
)
from util.task_control import TaskCancelled, check_cancelled
from log.log import Log
from publicInfo.publicInfo import PublicInfo
from util.basic_util import extract_book_word, query_word_unit, check_task_window
from util.handle_word_list import handle_word_result
from api.update import get_release, version_key
from view.main_window import UiMainWindow


main = Log("main")
public_info = None  # 兼容原有无头入口。GUI 显式传入界面持有的上下文。


class TaskWorker(QThread):
    task_finished = pyqtSignal(str)
    task_error = pyqtSignal(str)
    task_progress = pyqtSignal(str)
    task_notice = pyqtSignal(str)     # 重试/跳过等提示
    batch_finished = pyqtSignal(str)  # 批量模式全部执行结束

    def __init__(self, task_infos, batch_mode=False, *, context=None):
        super().__init__()
        self._owner = context if context is not None else public_info
        self._context = self._owner
        self.task_infos = [dict(task) for task in task_infos]
        self.batch_mode = batch_mode
        self.batch_incomplete = False
        self._stop_event = Event()
        self.start_time = None
        self.current_task_name = ''
        self.current_index = 0
        self.current_total = 0

    @property
    def _is_running(self):
        return not self._stop_event.is_set()

    def run(self):
        try:
            self._run_tasks()
        except TaskCancelled:
            return
        except Exception as exc:
            main.logger.exception("任务线程异常")
            if self._is_running:
                self.task_error.emit(f"任务执行失败：{exc}")

    @staticmethod
    def _task_key(task):
        # 自学任务未开始时可能共用 task_id=-1，按课程和单元区分。
        if task.get('task_type') == 3:
            if task.get('list_id') is not None:
                return (3, task.get('course_id'), task['list_id'])
        elif task.get('task_id') is not None and task.get('release_id') is not None:
            return (task.get('task_type'), task.get('course_id'), task['release_id'], task['task_id'])
        return None

    def _run_tasks(self):
        total = len(self.task_infos)
        success_count = 0
        failed_tasks = []
        skipped_tasks = []
        started = set()
        for index, task_info in enumerate(self.task_infos, start=1):
            if not self._is_running:
                return
            task_name = task_info['task_name']
            self.current_task_name = task_name
            self.current_index = index
            self.current_total = total
            prefix = f'[{index}/{total}] {task_name}'
            key = self._task_key(task_info)
            try:
                reason = check_task_window(task_info)
                if reason:
                    raise TaskNotEffectiveError(reason)
                if key is not None:
                    if key in started:
                        raise TaskNotEffectiveError('本批次中已执行过该任务')
                    started.add(key)
                # 只读请求在调用处有限重试。整项重跑可能重放选词、判分或翻页。
                self.start_time = time.monotonic()
                self.complete_test(task_info)
                if not self._is_running:
                    return
                if self._context.exam != 'complete':
                    raise InvalidResponseError('服务端尚未确认任务完成')
                elapsed = time.monotonic() - self.start_time
                self.task_finished.emit(f'{prefix} 已完成，用时 {elapsed:.2f} 秒')
                success_count += 1
            except TaskCancelled:
                return
            except (TaskNotEffectiveError, WordSelectionRequiredError) as exc:
                message = f'{prefix} {exc}'
                main.logger.warning(message)
                if not self.batch_mode:
                    self.task_error.emit(message)
                    return
                if isinstance(exc, TaskNotEffectiveError):
                    skipped_tasks.append(f'{task_name} {exc}')
                else:
                    failed_tasks.append(f'{task_name} {exc}')
                self.task_notice.emit(message)
            except Exception as exc:
                # 验证要求、提交未确认、网络中断等都应终止整批，避免继续请求。
                main.logger.exception(f'{prefix} 已停止')
                if not self._is_running:
                    return
                if isinstance(exc, requests.exceptions.Timeout):
                    reason = '网络请求超时，请检查连接并核对任务进度'
                elif isinstance(exc, requests.exceptions.RequestException):
                    reason = '网络请求失败，请检查连接并核对任务进度'
                else:
                    reason = str(exc) or type(exc).__name__
                message = f'{prefix} 已停止。{reason}'
                if self.batch_mode:
                    message += (f'\n本批已停止，成功 {success_count} 个，'
                                f'未完成 {len(failed_tasks) + 1} 个，'
                                f'未执行 {len(skipped_tasks) + total - index} 个')
                self.task_error.emit(message)
                return

        if self._is_running and self.batch_mode:
            self.batch_incomplete = bool(failed_tasks or skipped_tasks)
            summary = (f'本批任务结束，成功 {success_count} 个，'
                       f'未完成 {len(failed_tasks)} 个，未执行 {len(skipped_tasks)} 个')
            if failed_tasks:
                summary += '\n未完成：' + '、'.join(failed_tasks)
            if skipped_tasks:
                summary += '\n未执行：' + '、'.join(skipped_tasks)
            self.batch_finished.emit(summary)

    def stop(self):
        self._stop_event.set()

    def _pacing_delay(self, public_info):
        """题间随机节奏, 偶尔加入长停顿, 避免固定间隔"""
        lo, hi = sorted((max(1, public_info.min_time), max(1, public_info.max_time)))
        delay = random.uniform(lo, hi)
        if random.random() < 0.03:
            delay += random.uniform(2.0, 5.0)
        self._stop_event.wait(delay)

    def complete_test(self, task_info: dict):
        if not self._is_running:
            return
        # 每个任务使用独立数据，当前登录账号的课程和列表留在主窗口。
        self._context = self._owner.for_task(task_info, self._stop_event)
        try:
            self._execute_task(task_info)
        finally:
            for field in ('right_count', 'wrong_count', 'skip_count'):
                setattr(self._owner, field, getattr(self._context, field))

    def _execute_task(self, task_info):
        public_info = self._context
        task_name = task_info['task_name']
        main.logger.info(f'开始执行任务：{task_name}')
        if task_info.get('task_type') == 3:
            main.logger.info(f'{task_name}为自学任务')
            self.complete_self_study(task_info)
            return
        main.logger.info('用课程course_id获取单元list_id')
        main.logger.info('获取该课程的所有单元')
        get_all_unit(public_info)
        check_cancelled(public_info)
        all_unit_name = []
        for unit in public_info.all_unit['task_list']:
            if not self._is_running:
                return
            unit_name = unit['task_name']
            all_unit_name.append(unit_name)
            public_info.all_unit_name.append(unit['list_id'])
            if unit_name == task_name:
                public_info.now_unit = unit['list_id']
                public_info.task_id = unit['task_id']
                break
        unit_progress = task_info.get('progress') or 0
        if task_name not in all_unit_name:
            public_info.is_self_built = True
            main.logger.info(f"{task_name}为自建任务")
            if task_info['task_type'] == 1:
                main.logger.info("完成学习任务的自建任务")
                main.logger.info('获取该自建任务的单词')
                public_info.task_id = task_info['task_id']
                get_unit_words(public_info)
                main.logger.info("获取提交单词")
                query_word_unit(public_info)
                main.logger.info(f"获取成功：{public_info.word_list}")
                if (unit_progress < 2 and public_info.get_word_list_result['exist_little_task'] != 1) or \
                        public_info.get_word_list_result['exist_little_task'] == 2:
                    check_cancelled(public_info)
                    select_all_word(public_info, public_info.word_list)
            else:
                main.logger.info("开始测试任务的自建任务")
            get_book_all_words(public_info)
            extract_book_word(public_info)
            self.class_task_answer()
        else:
            if task_info['task_type'] == 1:
                main.logger.info(f'开始班级学习任务{public_info.now_unit}')
                self.complete_practice(public_info.now_unit, unit_progress, task_info['task_id'])
            else:
                main.logger.info(f'开始班级测试任务{public_info.now_unit}')
                get_unit_words(public_info)
                handle_word_result(public_info)
                main.logger.info(f"获取单元所有单词{public_info.word_list}")
                public_info.task_id = task_info['task_id']
                self.class_task_answer()

    def _answer_question(self, public_info, mode):
        """网络及服务端错误上抛，仅允许单题本地解析异常降级。"""
        try:
            return answer(public_info, mode)
        except TASK_ERRORS:
            raise
        except Exception as e:
            if getattr(public_info, 'compat_mode', False):
                main.logger.error(f"答题异常，兼容模式猜测答案：{e}", exc_info=True)
                guessed = guess_answer(public_info, mode)
                if guessed is not None:
                    main.logger.info(f"兼容模式猜测答案：{guessed}")
                    return guessed
                main.logger.error("兼容模式无法生成猜测答案，跳过当前题")
            else:
                main.logger.error(f"答题异常，跳过当前题：{e}", exc_info=True)
            return None

    def emit_progress(self):
        """
        发送答题进度
        :return:
        """
        public_info = self._context
        if isinstance(public_info.exam, dict):
            done = public_info.exam.get('topic_done_num', 0)
            total = public_info.exam.get('topic_total', 0)
            if total:
                self.task_progress.emit(f"{done}/{total}|{public_info.right_count}|{public_info.wrong_count}|{public_info.skip_count}|{self.current_index}/{self.current_total}|{self.current_task_name}")

    def class_task_answer(self):
        public_info = self._context
        check_cancelled(public_info)
        # 确保单元词表已加载(汉译英术语题依赖词表的 word_zh)
        if not public_info.word_list:
            get_unit_words(public_info)
            handle_word_result(public_info)
        self._answer_loop()

    def complete_practice(self, unit: str, progress: int, task_id=None):
        public_info = self._context
        main.logger.info(f"获取该{unit}单元的单词")
        public_info.now_unit = unit
        public_info.task_id = task_id
        get_unit_words(public_info)
        main.logger.info("处理words")
        info = handle_word_result(public_info)
        self._practice_loop(unit, progress, info.get('exist_little_task'))

    def complete_self_study(self, task_info: dict):
        """自学任务: StudyTask/Info(task_id=-1) 返回真实 task_id, 其余复用班级学习任务流程"""
        public_info = self._context
        if task_info.get('free', 1) != 1:
            raise TaskNotEffectiveError('课程未激活，请先在词达人 App/微信中激活本教材')
        unit = task_info['list_id']
        main.logger.info(f"获取该{unit}自学单元的单词")
        public_info.now_unit = unit
        get_unit_words(public_info)
        info = handle_word_result(public_info)
        # StudyTask/List 里 task_id 为 -1 时, StudyTask/Info 会返回服务端绑定的真实 task_id
        real_task_id = info.get('task_id')
        if real_task_id and real_task_id != -1:
            public_info.task_id = real_task_id
        main.logger.info(f"自学任务真实task_id：{public_info.task_id}")
        self._practice_loop(unit, task_info.get('progress', 0) or 0, info.get('exist_little_task'))

    def _practice_loop(self, unit: str, progress: int, exist_little_task=None):
        """选词并进入答题循环(班级学习任务与自学任务共用)"""
        public_info = self._context
        check_cancelled(public_info)
        main.logger.info("选择该单元所有单词")
        if (progress < 2 and exist_little_task != 1) or exist_little_task == 2:
            select_all_word(public_info, {f"{public_info.course_id}:{unit}": public_info.word_list})
        self._answer_loop()

    def _answer_loop(self):
        public_info = self._context
        check_cancelled(public_info)
        get_exam(public_info)
        check_cancelled(public_info)
        if public_info.exam == 'complete':
            main.logger.info('该任务已完成，无法重复作答')
            return
        seen_topics = set()
        self.emit_progress()
        main.logger.info("开始答题")
        while self._is_running and public_info.exam != 'complete':
            public_info.topic_code = public_info.exam['topic_code']
            if public_info.topic_code in seen_topics:
                raise SubmissionUnconfirmedError('服务端重复返回同一题，已阻止再次提交，请先核对进度')
            seen_topics.add(public_info.topic_code)
            mode = public_info.exam['topic_mode']
            if mode == 0:
                jump_read(public_info)
                self.emit_progress()
                continue
            option = self._answer_question(public_info, mode)
            if not self._is_running:
                return
            if option is None:
                skip_exam(public_info)
                public_info.skip_count += 1
            else:
                submit(public_info, option)
            self.emit_progress()
            if public_info.exam != 'complete':
                self._pacing_delay(public_info)


if __name__ == '__main__':
    main.logger.info("初始化主页面")
    main.logger.info("初始化公共组件")
    public_info = PublicInfo(path)
    main.logger.info(f"当前版本号：{public_info.version}")

    if not public_info.read:
        main.logger.info("显示首次使用提示页面")
        import view.first_note

        note = view.first_note.Ui_Form(public_info)
        note.exec()

    try:
        ui = UiMainWindow(public_info, path, main, TaskWorker)
        ui.show()

        class UpdateCheckThread(QThread):
            version_ready = pyqtSignal(str, str)

            def run(self):
                self.version_ready.emit(*get_release())

        update_thread = UpdateCheckThread()
        update_dialog = None

        def on_version_checked(latest_version, notes):
            global update_dialog
            try:
                # 检查失败时版本号为 '0'，此时不提示更新
                if ui._close_pending or not latest_version or latest_version == '0':
                    return
                latest = version_key(latest_version)
                if version_key(public_info.version) < latest and version_key(public_info.know_version) < latest:
                    import view.update
                    update_dialog = view.update.Ui_Form(public_info, latest_version, notes, parent=ui)
                    update_dialog.exec()
            except Exception as e:
                main.logger.error(f"检查更新提示异常: {e}")

        update_thread.version_ready.connect(on_version_checked)
        ui.update_thread = update_thread
        update_thread.finished.connect(ui.on_update_finished)
        update_thread.start()

        # 隐藏主窗口后，关闭独立的首选项或教程窗口不能提前结束事件循环。
        app.setQuitOnLastWindowClosed(False)
        ui.shutdown_ready.connect(app.quit, Qt.ConnectionType.QueuedConnection)
        app.exec()
    except Exception as e:
        app.setQuitOnLastWindowClosed(True)
        main.logger.error(e)
        main.logger.error("程序异常")
        import view.error

        ui = view.error.Ui_Form()
        ui.show()
        app.exec()
