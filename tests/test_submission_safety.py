"""只使用模拟会话验证任务边界，不需要账号、网络或真实课程数据。"""

import os
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

import requests

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import main
from answer_questions import answer_questions as questions
from api import basic_api, main_api, request_header, response, translate
from publicInfo.publicInfo import PublicInfo
from util import word_revert
from util.task_control import TaskCancelled


ROOT = str(Path(__file__).resolve().parents[1])
STUDY = dict(task_type=3, task_name='A', course_id='course', list_id='A', task_id=-1)
OTHER = dict(STUDY, task_name='B', list_id='B')
WORDS = {'word_list': [{'word': 'word', 'word_zh': '词'}], 'task_id': 7, 'exist_little_task': 1}
EXAM = {'topic_mode': 17, 'topic_code': 'first'}
COMPLETE = {'code': 20004, 'msg': '任务已完成！', 'data': None}
NEED_WORDS = {'code': 20001, 'msg': '需要选词！', 'data': None}
VERIFY = {'code': 11003, 'jv': 'unknown'}


def reply(body, status=200):
    rsp = Mock(status_code=status)
    rsp.json.return_value = body
    return rsp


def ok(data):
    return reply({'code': 1, 'data': data})


class SubmissionSafetyTests(unittest.TestCase):
    def setUp(self):
        self.owner = PublicInfo(ROOT)
        self.owner._self_learn_lib = self.owner._self_learn_pool = False
        self.ctx = self.owner.for_task(STUDY, threading.Event())
        self.ctx.exam = EXAM.copy()
        self.ctx.topic_code = 'first'
        self.read, self.start, self.choose, self.send = Mock(), Mock(), Mock(), Mock()
        self.read.get.return_value = ok(WORDS)
        self.start.get.return_value = ok(EXAM)
        self.enterContext(patch.multiple(
            request_header, rqs_session=self.read, class_task_request=self.start,
            rqs3_session=self.choose, rqs2_session=self.send,
        ))
        self.enterContext(patch.object(questions, 'task_wait'))
        self.enterContext(patch.object(main.TaskWorker, '_pacing_delay'))

    def run_tasks(self, *tasks):
        worker = main.TaskWorker(tasks, batch_mode=len(tasks) > 1, context=self.owner)
        self.success, self.errors, self.summary = [], [], []
        worker.task_finished.connect(self.success.append)
        worker.task_error.connect(self.errors.append)
        worker.batch_finished.connect(self.summary.append)
        worker.run()
        return worker

    def test_non_session_calls_also_set_timeout(self):
        with patch.object(requests, 'get', return_value=reply([[['text']]])) as get, \
                patch('builtins.print'):
            main_api.is_close()
            translate.zh_en(self.ctx, '词')
        self.assertEqual(get.call_count, 2)
        for call in get.call_args_list:
            self.assertEqual(call.kwargs['timeout'], request_header.REQUEST_TIMEOUT)

    def test_all_writes_send_once_on_unknown_format(self):
        for operation, session in (
            (lambda: main_api.select_all_word(self.ctx, {}), self.choose),
            (lambda: main_api.submit_result(self.ctx, 0), self.send),
            (lambda: main_api.skip_exam(self.ctx), self.send),
            (lambda: main_api.next_exam(self.ctx), self.send),
        ):
            with self.subTest(operation=operation):
                session.reset_mock()
                session.post.return_value = reply({'code': 1, 'jv': 'unknown', 'data': {}})
                with self.assertRaises(response.SubmissionUnconfirmedError):
                    operation()
                self.assertEqual(session.post.call_count, 1)
                self.assertFalse(session.post.call_args.kwargs['allow_redirects'])
                self.assertEqual(self.ctx.exam, EXAM)
                self.assertEqual(self.ctx.topic_code, 'first')
                self.assertEqual((self.ctx.right_count, self.ctx.wrong_count), (0, 0))

    def test_unusable_post_response_never_becomes_success(self):
        invalid_json = reply(None)
        invalid_json.json.side_effect = ValueError('not JSON')
        for rsp in (invalid_json, reply([]), reply({}), reply({'code': True}), ok(None),
                    reply(COMPLETE, 307), reply(COMPLETE, 500), ok({'topic_mode': 0}),
                    ok({'topic_code': 'next'}), reply({'code': 20004, 'msg': '状态未知'})):
            with self.subTest(response=rsp), self.assertRaises(response.SubmissionUnconfirmedError):
                self.send.post.return_value = rsp
                main_api.next_exam(self.ctx)
            self.assertEqual(self.ctx.exam, EXAM)

    def test_broken_encoded_payload_does_not_advance_or_count(self):
        self.send.post.return_value = ok('broken')
        with patch.object(response, 'debase64', side_effect=ValueError), \
                self.assertRaises(response.SubmissionUnconfirmedError):
            main_api.submit_result(self.ctx, 0)
        self.send.post.assert_called_once()
        self.assertEqual(self.ctx.topic_code, 'first')
        self.assertEqual(self.ctx.right_count, 0)

    def test_incomplete_verdict_does_not_change_counters_or_memory(self):
        self.ctx._self_learn_lib = True
        self.send.post.return_value = ok({'answer_result': 2, 'answer_corrects': [1]})
        with patch.object(main_api, '_record_wrong_answer') as record, \
                self.assertRaises(response.SubmissionUnconfirmedError):
            main_api.submit_result(self.ctx, 0)
        record.assert_not_called()
        self.assertEqual(self.ctx.wrong_count, 0)

    def test_invalid_grading_status_is_not_a_valid_verdict(self):
        for status in (True, 0, None, '1'):
            with self.subTest(status=status), self.assertRaises(response.SubmissionUnconfirmedError):
                self.send.post.return_value = ok({'answer_result': status, 'topic_code': 'next'})
                main_api.submit_result(self.ctx, 0)
            self.assertEqual((self.ctx.topic_code, self.ctx.right_count), ('first', 0))

    def test_bad_pagination_does_not_publish_partial_page(self):
        for data in ({'total': 11, 'records': []}, {'total': 'ten', 'records': []}, {'total': 1}):
            self.start.post.return_value = ok(data)
            with self.subTest(data=data), self.assertRaises(response.InvalidResponseError):
                main_api.get_class_task(self.ctx, 1)
            self.assertFalse(self.ctx.class_task)
            self.assertEqual(self.ctx.task_total_count, 0)

    def test_first_question_supports_existing_data_and_encoded_responses(self):
        self.start.get.return_value = reply({'code': 20001, 'data': 'encoded', 'jv': '0'})
        with patch.object(response, 'debase64', return_value=EXAM) as decode:
            main_api.get_exam(self.ctx)
        decode.assert_called_once_with('encoded', '0')
        self.assertEqual(self.ctx.exam, EXAM)

    def test_start_skip_and_next_require_explicit_completion(self):
        for operation, session in ((main_api.get_exam, self.start.get),
                                   (main_api.skip_exam, self.send.post),
                                   (main_api.next_exam, self.send.post)):
            with self.subTest(operation=operation.__name__):
                for code in (1, 20001, 20004):
                    self.ctx.exam = EXAM.copy()
                    session.return_value = reply(dict(NEED_WORDS, code=code))
                    with self.assertRaises(response.WordSelectionRequiredError):
                        operation(self.ctx)
                    self.assertEqual(self.ctx.exam, EXAM)
                    session.return_value = reply(dict(COMPLETE, code=code))
                    operation(self.ctx)
                    self.assertEqual(self.ctx.exam, 'complete')

    def test_verification_takes_priority_over_unrecognized_encoding(self):
        for operation in (basic_api.handle_response, main_api.handle_response):
            with self.assertRaises(response.SecurityVerifyError):
                operation(reply(VERIFY, 403))
        for operation in (main_api.check_jv_and_retry_get, main_api.post_once):
            request = Mock(return_value=reply(VERIFY))
            with self.assertRaises(response.SecurityVerifyError):
                operation(request, 'offline')
            request.assert_called_once()

    def test_control_errors_escape_word_matching_and_model_fallback(self):
        for error in (response.SecurityVerifyError, response.TaskNotEffectiveError,
                      response.ApiResponseError, requests.Timeout, TaskCancelled):
            with self.subTest(error=error), patch.object(questions, 'query_word', side_effect=error):
                with self.assertRaises(error):
                    questions._means_match_score(self.ctx, 'word', '词')
            with patch.object(word_revert, '_model_broken', False), \
                    patch.object(word_revert, '_load_model', side_effect=RuntimeError), \
                    patch.object(word_revert, 'use_api_get_prototype', side_effect=error):
                for words in ([], ['other']):
                    self.ctx.word_list = words
                    with self.assertRaises(error):
                        questions._resolve_word(self.ctx, 'word')
        with patch.object(questions, 'query_word', side_effect=main_api.WordCardDataError):
            self.assertEqual(questions._means_match_score(self.ctx, 'word', '词'), 0)

    def test_verification_in_compat_mode_stops_entire_batch(self):
        self.owner._compat_mode = True
        with patch.object(main, 'answer', side_effect=response.SecurityVerifyError('需安全验证')), \
                patch.object(main, 'guess_answer') as guess:
            self.run_tasks(STUDY, OTHER)
        guess.assert_not_called()
        self.start.get.assert_called_once()
        self.read.get.assert_called_once()
        self.send.post.assert_not_called()
        self.assertFalse(self.success or self.summary)
        self.assertIn('安全验证', self.errors[0])
        self.assertIn('未执行 1 个', self.errors[0])

    def test_no_selection_or_start_on_broken_word_list(self):
        self.read.get.return_value = ok({'word_list': None})
        self.run_tasks(STUDY)
        self.assertTrue(self.errors)
        self.choose.post.assert_not_called()
        self.start.get.assert_not_called()

    def test_pure_read_retries_only_the_failed_lookup(self):
        self.read.get.side_effect = [requests.Timeout(), requests.ConnectionError(), ok(WORDS)]
        self.start.get.return_value = reply(COMPLETE)
        with patch.object(basic_api, 'task_wait') as delay:
            self.run_tasks(STUDY)
        self.assertEqual(self.read.get.call_count, 3)
        self.assertEqual(delay.call_count, 2)
        self.start.get.assert_called_once()
        self.assertEqual(len(self.success), 1)

    def test_read_timeout_is_bounded_and_never_starts_task(self):
        self.read.get.side_effect = requests.ReadTimeout()
        with patch.object(basic_api, 'task_wait') as delay:
            self.run_tasks(STUDY, OTHER)
        self.assertEqual(self.read.get.call_count, 3)
        self.assertEqual(delay.call_count, 2)
        self.start.get.assert_not_called()
        self.assertIn('超时', self.errors[0])

    def test_cancel_during_read_backoff_prevents_any_more_requests(self):
        self.read.get.side_effect = requests.ConnectionError()
        with patch.object(basic_api, 'task_wait', side_effect=TaskCancelled):
            self.run_tasks(STUDY, OTHER)
        self.read.get.assert_called_once()
        self.start.get.assert_not_called()
        self.assertFalse(self.success or self.errors or self.summary)

    def test_timeout_selecting_words_does_not_start_or_retry(self):
        self.read.get.return_value = ok(dict(WORDS, exist_little_task=2))
        self.choose.post.side_effect = requests.ReadTimeout()
        self.run_tasks(STUDY, OTHER)
        self.choose.post.assert_called_once()
        self.read.get.assert_called_once()
        self.start.get.assert_not_called()
        self.assertFalse(self.success or self.summary)
        self.assertIn('提交结果未确认', self.errors[0])

    def test_start_not_repeated_after_selection(self):
        self.read.get.return_value = ok(dict(WORDS, exist_little_task=2))
        self.choose.post.return_value = ok(None)
        self.start.get.return_value = reply({'code': 1, 'jv': 'unknown'})
        self.run_tasks(STUDY, OTHER)
        self.start.get.assert_called_once()
        self.choose.post.assert_called_once()
        self.assertFalse(self.start.get.call_args.kwargs['allow_redirects'])
        self.assertFalse(self.success or self.summary)
        self.assertTrue(self.errors)

    def test_unknown_result_partway_through_question_stops_remaining_writes(self):
        self.send.post.side_effect = [
            ok({'topic_code': 'second', 'answer_result': 1}), requests.ConnectionError(),
        ]
        with patch.object(main, 'answer', return_value={'a': 0, 'b': 1, 'c': 2}):
            self.run_tasks(STUDY, OTHER)
        self.start.get.assert_called_once()
        self.assertEqual(self.send.post.call_count, 2)
        self.assertFalse(self.success or self.summary)
        self.assertIn('提交结果未确认', self.errors[0])

    def test_timeout_advancing_after_verdict_never_replays_answer(self):
        self.send.post.side_effect = [
            ok({'topic_code': 'verified', 'answer_result': 1}), requests.ReadTimeout(),
        ]
        with patch.object(main, 'answer', return_value=0):
            self.run_tasks(STUDY, OTHER)
        self.assertEqual(self.owner.right_count, 1)
        self.assertEqual([call.args[0].rsplit('/', 1)[1] for call in self.send.post.call_args_list],
                         ['VerifyAnswer', 'SubmitAnswerAndSave'])
        self.assertFalse(self.success or self.summary)
        self.assertIn('提交结果未确认', self.errors[0])

    def test_repeated_question_is_not_skipped_twice(self):
        self.send.post.side_effect = [ok(EXAM), reply(COMPLETE)]
        with patch.object(main, 'answer', return_value=None):
            self.run_tasks(STUDY)
        self.send.post.assert_called_once()
        self.assertEqual(self.owner.skip_count, 1)
        self.assertFalse(self.success)
        self.assertIn('重复', self.errors[0])

    def test_needs_selection_is_incomplete_but_does_not_block_unrelated_unit(self):
        self.start.get.side_effect = [reply(NEED_WORDS), reply(COMPLETE)]
        worker = self.run_tasks(STUDY, OTHER)
        self.assertTrue(worker.batch_incomplete)
        self.assertEqual(len(self.success), 1)
        self.assertIn('成功 1 个，未完成 1 个', self.summary[0])
        self.assertIn('选词', self.summary[0])

    def test_duplicate_batch_entry_is_not_executed_twice(self):
        self.start.get.return_value = reply(COMPLETE)
        self.run_tasks(STUDY, STUDY, OTHER)
        self.assertEqual(self.start.get.call_count, 2)
        self.assertEqual(len(self.success), 2)
        self.assertIn('未执行 1 个', self.summary[0])

    def test_fallthrough_is_not_success(self):
        with patch.object(main.TaskWorker, '_execute_task'):
            self.run_tasks(STUDY)
        self.assertFalse(self.success)
        self.assertIn('尚未确认任务完成', self.errors[0])

    def test_final_study_save_returning_to_selection_ends_round_once(self):
        for total in (117, 150):
            with self.subTest(total=total), patch.object(main, 'answer', return_value=0):
                self.start.get.return_value = ok(dict(EXAM, topic_done_num=total, topic_total=total))
                self.send.post.reset_mock()
                self.send.post.side_effect = [ok({'topic_code': 'verified', 'answer_result': 1}),
                                              reply(NEED_WORDS)]
                self.run_tasks(STUDY)
                self.assertEqual(len(self.success), 1)
                self.assertFalse(self.errors)
                self.assertEqual([call.args[0].split('/')[-1] for call in self.send.post.call_args_list],
                                 ['VerifyAnswer', 'SubmitAnswerAndSave'])
                self.choose.post.assert_not_called()

    def test_selection_requires_valid_final_progress_and_study_task(self):
        self.send.post.return_value = reply(NEED_WORDS)
        for done, total in ((149, 150), (151, 150), (None, None), (0, 0), (True, 1), ('2', '2')):
            self.ctx.exam = dict(EXAM, topic_done_num=done, topic_total=total)
            with self.subTest(done=done, total=total), self.assertRaises(response.WordSelectionRequiredError):
                main_api.next_exam(self.ctx)
        self.ctx.exam = dict(EXAM, topic_done_num=150, topic_total=150)
        self.start.get.return_value = reply(NEED_WORDS)
        for operation in (main_api.get_exam, main_api.skip_exam, lambda ctx: main_api.submit_result(ctx, 0)):
            with self.assertRaises(response.WordSelectionRequiredError):
                operation(self.ctx)
        self.ctx.task_type, self.ctx.task_type_int = 'ClassTask', 2
        with self.assertRaises(response.WordSelectionRequiredError):
            main_api.next_exam(self.ctx)

    def test_final_study_topic_does_not_mask_verification_or_timeout(self):
        self.ctx.exam = dict(EXAM, topic_done_num=150, topic_total=150)
        self.send.post.side_effect = [reply(VERIFY), requests.ReadTimeout()]
        for error in (response.SecurityVerifyError, response.SubmissionUnconfirmedError):
            with self.assertRaises(error):
                main_api.next_exam(self.ctx)
            self.assertIsInstance(self.ctx.exam, dict)

    def test_last_read_card_completes_once(self):
        self.start.get.return_value = ok(dict(EXAM, topic_mode=0))
        self.send.post.return_value = reply(COMPLETE)
        self.run_tasks(STUDY)
        self.send.post.assert_called_once()
        self.assertFalse(self.errors)
        self.assertEqual(len(self.success), 1)
        self.assertEqual((self.owner.right_count, self.owner.wrong_count, self.owner.skip_count), (0, 0, 0))
