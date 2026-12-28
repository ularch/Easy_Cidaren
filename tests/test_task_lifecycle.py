import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

import main
from answer_questions import answer_questions as questions
from api import main_api, request_header
from api.response import SecurityVerifyError, SubmissionUnconfirmedError, WordSelectionRequiredError
from publicInfo.publicInfo import PublicInfo
from util.task_control import TaskCancelled
from view import main_window


ROOT = str(Path(__file__).resolve().parents[1])
CLASS = dict(task_name="normal", task_type=1, task_id=35, course_id="class",
             release_id="release", progress=1)
STUDY = dict(task_name="study", task_type=3, task_id=-1, course_id="active",
             list_id="self-unit", progress=0)


def profile():
    info = PublicInfo(ROOT)
    info.course_id = "active"
    info._self_learn_pool = info._self_learn_lib = info._play_music = False
    return info


class TaskStateTests(unittest.TestCase):
    def setUp(self):
        self.info = profile()
        self.worker = main.TaskWorker([], context=self.info)

    def test_custom_test_then_normal_class_keeps_active_course_and_counters(self):
        self.info.task_id = 77
        contexts = []

        def list_units(ctx):
            ctx.all_unit = {'task_list': [dict(task_name="normal", task_id=9, list_id="u")]}

        def remember(*args):
            ctx = self.worker._context
            contexts.append(ctx)
            ctx.right_count += 1
            ctx.word_dict["shared"] = "word"
            ctx.exam = {"old": True}

        def get_words(ctx):
            self.assertFalse(ctx.is_self_built)
            self.assertIsNone(ctx.exam)
            self.assertEqual(ctx.now_unit, "u")
            self.assertEqual(ctx.word_dict["shared"], "word")
            ctx.get_word_list_result = {"data": {"word_list": []}}

        custom = dict(CLASS, task_name="custom", task_type=2, task_id=23)
        with patch.object(main, "get_all_unit", side_effect=list_units), \
                patch.object(main, "get_book_all_words"), patch.object(main, "extract_book_word"), \
                patch.object(main, "get_unit_words", side_effect=get_words), \
                patch.object(self.worker, "class_task_answer", side_effect=remember), \
                patch.object(self.worker, "_practice_loop", side_effect=remember):
            self.worker.complete_test(custom)
            self.worker.complete_test(CLASS)
        self.assertEqual([ctx.task_id for ctx in contexts], [23, 35])
        self.assertEqual([ctx.is_self_built for ctx in contexts], [True, False])
        self.assertEqual(self.info.right_count, 2)
        self.assertEqual((self.info.course_id, self.info.task_id), ("active", 77))

    def test_retry_and_study_do_not_share_mutable_task_data(self):
        original = self.info.for_task(CLASS, threading.Event())
        original.word_list.append('old')
        original.all_unit_name.append('old')
        original.topic_code = "old"
        original.is_self_built = True
        for task in (CLASS, STUDY):
            new = original.for_task(task, threading.Event())
            self.assertFalse(new.is_self_built)
            self.assertEqual((new.word_list, new.all_unit_name, new.topic_code), ([], [], ""))
        self.assertEqual((new.task_type, new.task_type_int, new.release_id), ("StudyTask", 3, ""))
        self.assertEqual((original.task_type, original.task_type_int), ("ClassTask", 2))

    def test_stop_during_lookup_prevents_both_submit_and_skip(self):
        for answer in (None, 0):
            worker = main.TaskWorker([], context=self.info)
            self.info.exam = dict(topic_code="fake", topic_mode=42)
            with self.subTest(answer=answer), patch.object(main, 'get_exam'), \
                    patch.object(worker, '_answer_question', side_effect=lambda *_: (worker.stop(), answer)[1]), \
                    patch.object(main, 'submit') as submit, patch.object(main, 'skip_exam') as skip:
                worker._answer_loop()
                submit.assert_not_called()
                skip.assert_not_called()
                self.assertEqual(self.info.skip_count, 0)

    def test_stop_between_parts_does_not_send_another_request(self):
        ctx = self.info.for_task(CLASS, threading.Event())
        ctx.exam = {'topic_code': 'fake'}
        with patch.object(questions, 'submit_result', side_effect=lambda *_: ctx.stop_event.set()) as submit, \
                patch.object(questions, 'next_exam') as advance:
            with self.assertRaises(TaskCancelled):
                questions.submit(ctx, {'a': 1, 'b': 2})
            self.assertEqual(submit.call_count, 1)
            advance.assert_not_called()

    def test_stop_interrupts_retry_wait(self):
        for retry in (main_api.check_jv_and_retry_get, main_api.post_once):
            ctx = self.info.for_task(CLASS, threading.Event())

            def first(*_, **kwargs):
                ctx.stop_event.set()
                return Mock(json=lambda: {'jv': 'unknown'})

            request = Mock(side_effect=first)
            with self.assertRaises(TaskCancelled):
                retry(request, "offline", task=ctx)
            self.assertEqual(request.call_count, 1)

    def test_stopped_batch_never_runs_following_task(self):
        worker = main.TaskWorker([CLASS, STUDY], batch_mode=True, context=self.info)
        with patch.object(worker, 'complete_test', side_effect=lambda _: worker.stop()) as process:
            worker.run()
            process.assert_called_once_with(CLASS)

    def test_last_read_card_exits_cleanly(self):
        with patch.object(questions, 'task_wait'), \
                patch.object(questions, 'next_exam', side_effect=lambda ctx: setattr(ctx, 'exam', 'complete')):
            questions.jump_read(self.info)
        self.assertEqual(self.info.exam, 'complete')


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.info = profile()
        self.window = main_window.UiMainWindow(self.info, ROOT, Mock(), main.TaskWorker)
        self.window.token = "dummy"
        self.window.user_info.setText("previous account")
        self.info.task_list = [CLASS.copy()]
        self.window.set_ui_enabled(True)
        self.addCleanup(request_header.clear_token)
        self.addCleanup(self.window.close)

    def wait_until(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(5)
        self.assertTrue(predicate())

    def test_failed_login_resets_both_account_and_session(self):
        request_header.set_token('previous')
        self.window.token_input.setText("new")
        with patch.object(main_window, "verify_token", return_value=1):
            self.window.token_login()
            self.wait_until(lambda: self.window.account_worker is None)
        self.assertEqual(self.window.user_info.text(), "未获取")
        self.assertEqual(self.window.token, "")
        self.assertFalse(self.info.course_id)
        self.assertFalse(self.info.task_list)
        self.assertIsNone(request_header.class_task_request)
        self.assertNotIn("Usertoken", request_header.headers)
        self.assertFalse(self.window.batch_start.isEnabled())

    def test_slow_login_does_not_block_or_apply_cancelled_result(self):
        w = self.window
        w.token_input.setText('fake')
        entered, finish = threading.Event(), threading.Event()
        threads = []

        def verify(_):
            threads.append(threading.get_ident())
            entered.set()
            finish.wait(3)
            return {"data": {"user_info": {"course_id": "discard"}}}

        with patch.object(main_window, 'verify_token', side_effect=verify) as check, \
                patch.object(w, 'get_task_list') as refresh:
            w.token_login()
            try:
                self.wait_until(entered.is_set)
                self.assertNotEqual(threads[0], threading.get_ident())
                self.assertFalse(w.login.isEnabled())
                w.token_login()
                w.stop_task.click()
            finally:
                finish.set()
                self.wait_until(lambda: w.account_worker is None)
            check.assert_called_once()
            refresh.assert_not_called()
            self.assertFalse(w.token)
            self.assertTrue(w.login.isEnabled())

    def test_close_during_paging_drops_results_and_stops_next_page(self):
        w = self.window
        w.show()
        w.learn_task.setChecked(True)
        entered, finish = threading.Event(), threading.Event()

        def slow_page(info, page):
            info.task_total_count = 40
            entered.set()
            finish.wait(3)

        with patch.object(main_window, 'get_class_task', side_effect=slow_page) as get, \
                patch.object(QMessageBox, 'warning') as warning:
            w.get_task_list()
            try:
                self.wait_until(entered.is_set)
                w.close()
                self.assertTrue(w._close_pending)
                self.assertIsNotNone(w.account_worker)
            finally:
                finish.set()
                self.wait_until(lambda: w.account_worker is None)
            get.assert_called_once()
            warning.assert_not_called()
            self.assertFalse(w.isVisible())

    def test_update_only_close_hides_immediately(self):
        w = self.window
        ready = Mock()
        w.shutdown_ready.connect(ready)
        w.show()
        w.settings = main_window.view.setting.Ui_Form(self.info)
        w.settings.show()
        w.use_introduction = main_window.view.introduce.Ui_Form()
        w.use_introduction.show()
        w.update_thread = Mock()
        w.close()
        self.assertFalse(w.isVisible())
        self.assertFalse(w.settings.isVisible())
        self.assertFalse(w.use_introduction.isVisible())
        ready.assert_not_called()
        w.on_update_finished()
        ready.assert_called_once()

    def test_pending_refresh_pauses_during_dialog_then_resumes(self):
        w = self.window
        with patch('view.builtin_token.BuiltinTokenDialog') as dialog, \
                patch.object(w, '_start_account_worker') as start, \
                patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No) as prompt:
            def nested_loop():
                QTest.qWait(30)
                w.get_task_list()
                w.on_builtin_token_captured('fresh')
            dialog.return_value.exec.side_effect = nested_loop
            w._refresh_timer.start(10)
            w.open_builtin_token_dialog()
            start.assert_not_called()
            prompt.assert_called_once()
            self.assertEqual(w.token_input.text(), 'fresh')
            self.assertEqual(w.token, 'dummy')
            self.wait_until(lambda: start.called)
            start.assert_called_once()
            w.account_worker = None

    def test_new_login_does_not_resume_previous_accounts_refresh(self):
        w = self.window
        with patch('view.builtin_token.BuiltinTokenDialog') as dialog, \
                patch.object(main_window, 'verify_token', return_value=1), \
                patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            dialog.return_value.exec.side_effect = lambda: w.on_builtin_token_captured('fresh')
            w._refresh_timer.start(500)
            w.open_builtin_token_dialog()
            self.wait_until(lambda: w.account_worker is None)
            self.assertFalse(w._refresh_timer.isActive())
            self.assertFalse(w.token)

    def test_refresh_failure_or_bad_rows_cannot_start_stale_tasks(self):
        self.window.self_study_task.setChecked(True)
        for failure in (TimeoutError(), lambda info: setattr(info, 'task_list', [STUDY, {}])):
            self.info.task_list = [CLASS.copy()]
            with patch.object(main_window, 'get_self_study_tasks', side_effect=failure), \
                    patch.object(QMessageBox, 'warning') as warning, \
                    patch.object(QMessageBox, 'question') as prompt:
                self.window.get_task_list()
                self.wait_until(lambda: self.window.account_worker is None)
                self.window.start_batch()
                warning.assert_called_once()
                prompt.assert_not_called()
                self.assertEqual(self.window.task_list.rowCount(), 0)
                self.assertEqual(self.info.task_list, [])
                self.assertFalse(self.window.batch_start.isEnabled())

    def test_login_uses_new_account_and_new_course(self):
        self.window.self_study_task.setChecked(True)
        self.window.token_input.setText("new")
        response = {"data": {"user_info": {"student_name": "new user", "course_id": "new-course"}}}

        def list_units(info):
            self.assertEqual(info.course_id, "new-course")
            self.assertEqual(request_header.class_task_request.headers["Usertoken"], "new")
            info.task_list = [{"task_name": "unit", "list_id": "u"}]

        with patch.object(main_window, 'verify_token', return_value=response), \
                patch.object(main_window, 'get_self_study_tasks', side_effect=list_units):
            self.window.token_login()
            self.wait_until(lambda: self.window.account_worker is None)
        self.assertTrue(self.window.batch_start.isEnabled())
        self.assertEqual(self.info.task_list[0]['course_id'], "new-course")
        self.assertEqual(self.info.task_list[0]['task_type'], 3)

    def test_early_business_signal_does_not_release_running_worker(self):
        release = threading.Event()

        class SlowWorker(main.TaskWorker):
            def run(self):
                self.task_finished.emit("done")
                release.wait(3)

        w = self.window
        w.task_worker_class = SlowWorker
        with patch.object(QMessageBox, 'information') as done, patch.object(main_window, 'verify_token') as verify:
            w._start_worker([CLASS], batch=False)
            try:
                self.wait_until(lambda: w._outcome is not None)
                self.assertTrue(w.task_worker.isRunning())
                self.assertFalse(w.login.isEnabled())
                self.assertFalse(w.btn_get_token.isEnabled())
                w.token_login()
                verify.assert_not_called()
                done.assert_not_called()
            finally:
                release.set()
            self.wait_until(lambda: w.task_worker is None)
            self.assertTrue(w.login.isEnabled())
            done.assert_called_once()

    def test_stop_and_close_do_not_block_main_thread(self):
        class BusyWorker(main.TaskWorker):
            def run(self):
                self._stop_event.wait(3)

        w = self.window
        w.task_worker_class = BusyWorker
        w.show()
        w._start_worker([CLASS], batch=True)
        with patch.object(w.task_worker, 'wait', side_effect=AssertionError('blocked GUI')), \
                patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
                patch.object(QMessageBox, 'information') as popup:
            w.stop_current_task()
            self.assertFalse(w.stop_task.isEnabled())
            self.assertFalse(w.login.isEnabled())
            w.close()
            self.wait_until(lambda: w.task_worker is None and not w.isVisible())
            popup.assert_not_called()

    def test_interrupted_batch_does_not_schedule_another_request(self):
        w = self.window
        for error in (SecurityVerifyError('需安全验证'), SubmissionUnconfirmedError('先核对进度')):
            with self.subTest(error=error), patch.object(main.TaskWorker, '_execute_task', side_effect=error) as run, \
                    patch.object(QMessageBox, 'warning') as warning, patch.object(QMessageBox, 'information') as done, \
                    patch.object(w._refresh_timer, 'start') as refresh:
                w._start_worker([CLASS, STUDY], batch=True)
                self.wait_until(lambda: w.task_worker is None)
                run.assert_called_once()
                warning.assert_called_once()
                self.assertIn(str(error), warning.call_args.args[2])
                done.assert_not_called()
                refresh.assert_not_called()
                self.assertFalse(w.batch_start.isEnabled())
                self.assertTrue(w.login.isEnabled())

    def test_final_study_card_returns_to_selection_and_refreshes_list(self):
        w = self.window
        w.self_study_task.setChecked(True)
        session = Mock()
        session.post.return_value.json.return_value = {'code': 20001, 'msg': '需要选词！'}

        def last_card(ctx):
            ctx.exam = dict(topic_mode=0, topic_code='last', topic_done_num=1, topic_total=1)

        with patch.object(main.TaskWorker, 'complete_self_study', lambda worker, task: worker._answer_loop()), \
                patch.object(main, 'get_exam', side_effect=last_card), patch.object(questions, 'task_wait'), \
                patch.object(request_header, 'rqs2_session', session), \
                patch.object(main_window, 'get_self_study_tasks') as refresh, \
                patch.object(QMessageBox, 'warning') as warning, patch.object(QMessageBox, 'information') as done:
            w._start_worker([STUDY], batch=False)
            self.wait_until(lambda: w.task_worker is None and refresh.called)
            done.assert_called_once()
            warning.assert_not_called()
            session.post.assert_called_once()
            refresh.assert_called_once()

    def test_incomplete_batch_shows_warning_instead_of_success(self):
        w = self.window
        self.info._play_music = True
        with patch.object(main.TaskWorker, '_execute_task', side_effect=WordSelectionRequiredError('需要选词')), \
                patch.object(QMessageBox, 'warning') as warning, patch.object(QMessageBox, 'information') as done, \
                patch.object(w, 'play_music') as music:
            w._start_worker([STUDY], batch=True)
            self.wait_until(lambda: w.task_worker is None)
            warning.assert_called_once()
            self.assertIn('未完成 1 个', warning.call_args.args[2])
            self.assertIn('需要选词', warning.call_args.args[2])
            self.assertTrue(w._refresh_timer.isActive())
            done.assert_not_called()
            music.assert_not_called()

    def test_sessions_are_separate_and_set_a_default_timeout(self):
        request_header.set_token("fake")
        self.assertIsNot(request_header.rqs_session.headers, request_header.class_task_request.headers)
        with patch.object(request_header.requests.Session, 'request') as send:
            request_header.class_task_request.get('https://example.invalid')
            self.assertEqual(send.call_args.kwargs['timeout'], request_header.REQUEST_TIMEOUT)
            self.assertFalse(send.call_args.kwargs['allow_redirects'])
            request_header.rqs_session.get('https://example.invalid', timeout=1, allow_redirects=True)
            self.assertFalse(send.call_args.kwargs['allow_redirects'])
            self.assertEqual(send.call_args.kwargs['timeout'], 1)
            request_header.rqs2_session.post('https://example.invalid', timeout=None, allow_redirects=True)
            self.assertEqual(send.call_args.kwargs['timeout'], request_header.REQUEST_TIMEOUT)
            self.assertFalse(send.call_args.kwargs['allow_redirects'])
