import json
import random
import time
from functools import wraps

import api.request_header as requests
from api.response import (
    ApiResponseError, InvalidResponseError, SecurityVerifyError, StopBatchError,
    SubmissionUnconfirmedError, TaskNotEffectiveError, WordCardDataError, WordSelectionRequiredError,
    decode_data, handle_response, known_encoding,
)
from decryptencrypt.encrypt_md5 import encrypt_md5
from log.log import Log, get_file_logger
from util.task_control import check_cancelled, task_wait
from util.answer_lib import add_answer, add_word_answer
from util.wrong_memory import record as record_wrong_answer
from util.basic_util import create_timestamp, resolve_word_ci
from util.word_cache import lookup as lookup_cached_word, save as save_cached_word

# create logger
api = Log('main_api')

basic_url = 'https://app.vocabgo.com/student/api/Student/'

file_logger = get_file_logger('_main_api')

# 单词信息缓存: 优先使用内存, 本地缓存可跨重启复用
_word_info_cache = {}
_WORD_CACHE_LIMIT = 2000


class TaskWordMappingError(Exception):
    """自建任务单词无法映射到词表及对应单元。"""


def _read_exam(response):
    body = handle_response(response, exam=True)
    if body is None:
        return 'complete'
    exam = decode_data(body, '题目')
    if type(exam.get('topic_mode')) is not int or not _valid_topic(exam):
        raise InvalidResponseError('题目缺少有效的题型或题目标识')
    return exam


def _valid_topic(data):
    return isinstance(data.get('topic_code'), str) and bool(data['topic_code'].strip())


def _read_result(response):
    result = decode_data(handle_response(response), '判分')
    if not _valid_topic(result):
        raise InvalidResponseError('判分响应缺少题目标识')
    if type(result.get('answer_result')) is not int or result['answer_result'] not in (1, 2):
        raise InvalidResponseError('判分响应缺少有效的判分结果')
    return result


def _check_acknowledgement(response):
    if not known_encoding(handle_response(response)):
        raise InvalidResponseError('提交响应格式无法识别')
    return response


def post_once(request_func, url, *, task=None, parse=_check_acknowledgement, **kwargs):
    """写请求只发一次，禁止重定向重放。判定结果之前不更新任务状态。"""
    check_cancelled(task)
    kwargs['allow_redirects'] = False
    try:
        response = request_func(url, **kwargs)
        check_cancelled(task)
        return parse(response)
    except (requests.exceptions.RequestException, TimeoutError, InvalidResponseError) as exc:
        reason = str(exc) if isinstance(exc, InvalidResponseError) else '网络超时或连接异常'
        raise SubmissionUnconfirmedError(
            f'{reason}，提交结果未确认。已停止自动提交，请先在词达人中核对进度'
        ) from exc


# 兼容无头脚本的旧导入，旧入口也只能发送一次。
check_jv_and_retry_post = post_once


def check_jv_and_retry_get(request_func, url, *, task=None, **kwargs):
    """仅在只读查词时保留原有的有限重试。业务错误和取消立即上抛。"""
    for attempt in range(5):
        check_cancelled(task)
        response = request_func(url, **kwargs)
        check_cancelled(task)
        body = handle_response(response)
        if known_encoding(body):
            return body
        if attempt < 4:
            task_wait(task, random.uniform(2, 3))
    raise InvalidResponseError('查词响应格式无法识别')


def is_close() -> bool:
    url = 'https://gitee.com/hhhuuuu/cdr/access/add_access_log'
    rsp = requests.requests.get(url, timeout=requests.REQUEST_TIMEOUT)
    if rsp.status_code == 200:
        return True
    else:
        return False


def skip_exam(public_info):
    """
    跳过过不了的题目
    :return:
    """
    api.logger.info("无法完成，跳过题目")
    url = f'{public_info.task_type}/SkipAnswer'
    params = {'it_font_size': 42,
              'it_img_w': 804,
              'opt_font_c': '#000000',
              'opt_font_size': 37,
              'opt_img_w': 684,
              'time_spent': 20000,
              'timestamp': create_timestamp(),
              'topic_code': public_info.topic_code,
              'version': '2.6.2.24031302'}
    sign = encrypt_md5("&".join([f'{key}={value}' for key, value in params.items()]) + 'ajfajfamsnfaflfasakljdlalkflak')
    params.update({'sign': sign})
    public_info.exam = post_once(requests.rqs2_session.post, basic_url + url, task=public_info,
                                 parse=_read_exam, data=json.dumps(params))


# 勾选所有单词 bug
def select_all_word(public_info, word_info) -> None:
    task_id = public_info.task_id
    api.logger.info("勾选全部单词并提交")
    timestamp = create_timestamp()
    url = f'{public_info.task_type}/SubmitChoseWord'
    # 取消键值对的空格(紧密排版)
    word_map = json.dumps(word_info, separators=(',', ':'))
    source_str = f'chose_err_item=2&task_id={task_id}&timestamp={timestamp}&version=2.6.1.231204&word_map={word_map}ajfajfamsnfaflfasakljdlalkflak'
    sign = encrypt_md5(source_str)
    data = {"task_id": task_id, "word_map": word_info, "chose_err_item": 2,
            "timestamp": timestamp, "version": "2.6.1.231204", "sign": sign,
            "app_type": 1}
    post_once(requests.rqs3_session.post, basic_url + url, task=public_info, data=json.dumps(data))


# class task
# 获取所有班级任务
def get_class_task(public_info, page_count: int):
    """
    :param public_info:
    :param page_count:  第几页的数据
    :return:
    """
    api.logger.info(f'获取第{page_count}页任务')
    url = 'ClassTask/PageTask'
    timestamp = create_timestamp()
    sign = f"page_count={page_count}&page_size=10&search_type=0&timestamp={timestamp}&version=2.6.1.240122ajfajfamsnfaflfasakljdlalkflak"
    data = {
        'search_type': '0',
        'page_count': page_count,
        'page_size': 10,
        'timestamp': timestamp,
        "version": "2.6.1.231204",
        "sign": encrypt_md5(sign),
        "app_type": 1
    }
    # "task_type": 2 是班级测试任务 1 是班级自学任务
    task = requests.class_task_request.post(url=basic_url + url, json=data)
    page = decode_data(handle_response(task), '班级任务列表')
    total, records = page.get('total'), page.get('records')
    if type(total) is not int or total < 0 or not isinstance(records, list):
        raise InvalidResponseError('班级任务列表的分页数据无效')
    if not records and total > (page_count - 1) * data['page_size']:
        raise InvalidResponseError('任务列表缺少当前页数据，请刷新列表')
    public_info.class_task.append(page)
    public_info.task_total_count = total


# start

def get_exam(public_info):
    api.logger.info("获取第一题")
    url = f'{public_info.task_type}/StartAnswer'
    params = {'task_id': public_info.task_id or -1, 'task_type': public_info.task_type_int,
              'opt_img_w': '684',
              'opt_font_size': '37', 'opt_font_c': '%23000000', 'it_img_w': '804', 'it_font_size': '42',
              'timestamp': create_timestamp(), 'version': '2.6.1.240122', 'app_type': '1'}
    if public_info.task_type_int == 2:
        params.update({'release_id': public_info.release_id})
    else:
        params.update({'course_id': public_info.course_id})
    # 开始任务可能改变服务端状态，不走只读查词的重试逻辑。
    check_cancelled(public_info)
    rsp = requests.class_task_request.get(basic_url + url, params=params, allow_redirects=False)
    check_cancelled(public_info)
    public_info.exam = _read_exam(rsp)


def _last_study_topic(public_info):
    exam = public_info.exam
    if public_info.task_type != 'StudyTask' or public_info.task_type_int != 3 or not isinstance(exam, dict):
        return False
    done, total = exam.get('topic_done_num'), exam.get('topic_total')
    return type(done) is int and type(total) is int and done == total and total > 0


def next_exam(public_info):
    # 获取每一题提交的用时，500为一秒
    min_time = public_info.spend_min_time * 500
    max_time = public_info.spend_max_time * 500
    api.logger.info("获取下一题")
    url = f'{public_info.task_type}/SubmitAnswerAndSave'
    params = {'it_font_size': 42,
              'it_img_w': 804,
              'opt_font_c': '#000000',
              'opt_font_size': 37,
              'opt_img_w': 684,
              'time_spent': random.randint(min_time, max_time),
              'timestamp': create_timestamp(),
              'topic_code': public_info.topic_code,
              'version': '2.6.2.24031302'}
    sign = encrypt_md5(
        "&".join([f'{key}={value}' for key, value in params.items()]) + 'ajfajfamsnfaflfasakljdlalkflak')  # 加密
    params.update({'sign': sign})
    try:
        public_info.exam = post_once(requests.rqs2_session.post, basic_url + url, task=public_info,
                                     parse=_read_exam, data=json.dumps(params))
    except WordSelectionRequiredError:
        # 自学末题保存后可能直接回到选词页。初次取题、判分和跳过不适用。
        if not _last_study_topic(public_info):
            raise
        api.logger.info("自学末题保存后返回选词提示，本轮结束，等待刷新任务进度")
        public_info.exam = 'complete'


def check_is_self_built(func):
    @wraps(func)
    def is_self_built(public_info, word):
        if public_info.is_self_built:
            resolved = resolve_word_ci(public_info.word_list, word)
            if resolved is None:
                api.logger.error(f"自建任务词表中找不到单词：{word}")
                raise TaskWordMappingError(f"自建任务词表中找不到单词：{word}")
            word = resolved
            # 从单词列表获取索引
            word_index = public_info.word_list.index(word)
            # 获取单元单词
            if word_index >= len(public_info.get_book_words_data):
                api.logger.error(f"单词索引越界：{word}({word_index})")
                raise TaskWordMappingError(f"单词索引越界：{word}")
            public_info.now_unit = public_info.get_book_words_data[word_index]["list_id"]
        return func(public_info, word)

    return is_self_built


# 查询单词
def _remember_word(key, result):
    """内存缓存同样按 FIFO 淘汰, 新单词不会因满额而永久失去缓存机会。"""
    if _WORD_CACHE_LIMIT <= 0:
        return
    _word_info_cache[key] = result
    while len(_word_info_cache) > _WORD_CACHE_LIMIT:
        del _word_info_cache[next(iter(_word_info_cache))]


@check_is_self_built
def query_word(public_info, word):
    cache_key = (public_info.course_id, public_info.now_unit, str(word).lower())
    cached = _word_info_cache.get(cache_key)
    if cached is None:
        cached = lookup_cached_word(cache_key)
        if cached is not None:
            _remember_word(cache_key, cached)
    if cached is not None:
        public_info.word_query_result = cached
        api.logger.info(f"查询单词{word}(缓存命中)")
        return
    task_wait(public_info, random.uniform(0, 0.25))
    api.logger.info(f"查询单词{word}")
    # query word in the unit
    url = f'Course/StudyWordInfo?course_id={public_info.course_id}&list_id={public_info.now_unit}&word={word}&timestamp={create_timestamp()}&version=2.6.1.231204&app_type=1'
    body = check_jv_and_retry_get(requests.rqs_session.get, basic_url + url, task=public_info)
    public_info.word_query_result = decode_data(body, '单词卡片')
    _remember_word(cache_key, public_info.word_query_result)
    save_cached_word(cache_key, public_info.word_query_result, limit=_WORD_CACHE_LIMIT)
    api.logger.info("查询单词成功")


# submit word
_WRONG_CHOICE_MODES = (11, 15, 16, 17, 18, 21, 22, 42)
_WRONG_PHRASE_MODES = (32, 73)


def _corrects_to_contents(corrects, options):
    """把 answer_corrects 统一归一化为选项内容: 下标映射到 options, 字符串原样保留"""
    if not isinstance(corrects, (list, tuple)):
        return []
    contents = []
    for correct in corrects:
        if isinstance(correct, bool):
            continue
        if isinstance(correct, int):
            if 0 <= correct < len(options):
                item = options[correct]
                if isinstance(item, dict) and isinstance(item.get('content'), str):
                    contents.append(item['content'])
        elif isinstance(correct, str) and correct.strip():
            contents.append(correct)
    return contents


def _record_wrong_answer(mode, stem, corrects, options):
    """判错时按题目上下文记录标准答案, 供下次同题直接使用"""
    if not isinstance(stem, dict):
        return
    content = stem.get('content')
    remark = stem.get('remark')
    if not isinstance(remark, str):
        remark = None
    if mode in _WRONG_CHOICE_MODES:
        answers = _corrects_to_contents(corrects, options)
    elif mode in _WRONG_PHRASE_MODES:
        if isinstance(corrects, str):
            corrects = [corrects]
        if not isinstance(corrects, (list, tuple)):
            return
        answers = [c for c in corrects if isinstance(c, str) and c.strip()]
    else:
        return
    if answers:
        record_wrong_answer(mode, content, remark, answers)


def submit_result(public_info, option):
    api.logger.info("开始提交答案")
    timestamp = create_timestamp()
    topic_code = public_info.topic_code
    sign = encrypt_md5(
        f"answer={option}&timestamp={timestamp}&topic_code={topic_code}&version=2.6.1.231204ajfajfamsnfaflfasakljdlalkflak")
    url = f"{public_info.task_type}/VerifyAnswer"
    data = {"answer": option,
            "topic_code": topic_code,
            "timestamp": timestamp, "version": "2.6.1.231204", "sign": sign,
            "app_type": 1}
    result = post_once(requests.rqs2_session.post, basic_url + url, task=public_info,
                       parse=_read_result, data=json.dumps(data))
    answer_result = result.get('answer_result')
    api.logger.info(f"答题判分: answer_result={answer_result} answer_corrects={result.get('answer_corrects')}")
    # 对错计数(进度条右侧统计)
    if answer_result == 1:
        public_info.right_count += 1
    elif answer_result == 2:
        public_info.wrong_count += 1
    # 记录标准答案到本地答案库(word_zh -> answer_corrects, 仅短语类题型)
    exam = public_info.exam
    if isinstance(exam, dict):
        mode = exam.get('topic_mode')
        stem = exam.get('stem')
        word_zh = stem.get('remark') if isinstance(stem, dict) else None
        corrects = result.get('answer_corrects')
        if getattr(public_info, '_self_learn_lib', True):
            if mode == 32 and word_zh and corrects:
                # mode 32: answer_corrects 是完整短语, 入短语库
                add_answer(word_zh, corrects)
            elif mode == 73 and word_zh and corrects:
                # mode 73: answer_corrects 是空位单词(非完整短语), 入单词库防污染短语库
                add_word_answer(word_zh, corrects)
            elif mode == 42 and word_zh and corrects:
                # mode 42: answer_corrects 是选项下标数组, 通过 options 取正确答案单词入库
                options = exam.get('options') or []
                words = []
                for idx in corrects:
                    if isinstance(idx, int) and 0 <= idx < len(options):
                        content = options[idx].get('content') if isinstance(options[idx], dict) else None
                        if content:
                            words.append(content)
                if words:
                    add_word_answer(word_zh, words)
            # 错题上下文记忆: 记录该题标准答案, 下次先按上下文命中
            if answer_result == 2 and corrects:
                _record_wrong_answer(mode, stem, corrects, exam.get('options') or [])
    api.logger.info("提取下一题的请求参数")
    # next exam topic_code
    public_info.topic_code = result['topic_code']


def get_task_score(public_info):
    """
    获取任务分数
    """
    try:
        # 根据任务类型获取分数
        if hasattr(public_info, 'release_id') and public_info.release_id:
            # 班级任务
            url = 'https://app.vocabgo.com/student/api/Student/ClassTask/Info'
            params = {
                'task_id': public_info.task_id,
                'release_id': public_info.release_id,
                'timestamp': int(time.time() * 1000),
                'version': '2.6.1.240122',
                'app_type': 1
            }
        else:
            # 自学任务
            url = 'https://app.vocabgo.com/student/api/Student/StudyTask/Info'
            params = {
                'task_id': public_info.task_id,
                'course_id': public_info.course_id,
                'timestamp': int(time.time() * 1000),
                'version': '2.6.1.240122',
                'app_type': 1
            }

        response = requests.class_task_request.get(url, params=params)
        data = decode_data(handle_response(response), '任务分数')
        for key in ('score', 'task_score', 'grade'):
            if data.get(key) is not None:
                return float(data[key])
        return None
    except StopBatchError:
        raise
    except (ApiResponseError, requests.exceptions.RequestException, TypeError, ValueError) as e:
        api.logger.error(f"获取任务分数失败: {e}")
        return None


if __name__ == '__main__':
    pass
