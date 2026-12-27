import re

import api.request_header as requests
from api.response import (
    InvalidResponseError, SecurityVerifyError, TaskNotEffectiveError, decode_data, handle_response, read_json,
)
from log.log import Log, get_file_logger
from util.basic_util import create_timestamp
from util.task_control import check_cancelled, task_wait

# init log
basic_api = Log("basic_api")
basic_url = 'https://app.vocabgo.com/student/api/Student/'

file_log = get_file_logger("_basic_api")


def _read_task_data(public_info, session, url, **kwargs):
    """仅重试当前的只读请求，不能回到任务开头重放已完成的操作。"""
    for attempt in range(3):
        check_cancelled(public_info)
        try:
            response = session.get(url, **kwargs)
        except (requests.exceptions.SSLError, requests.exceptions.ProxyError):
            raise
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            if attempt == 2:
                raise
            basic_api.logger.warning('读取任务数据失败，2 秒后重试本次查询')
            task_wait(public_info, 2)
        else:
            check_cancelled(public_info)
            return response


def use_api_get_prototype(word: str) -> str:
    """
    利用api获取单词原型
    :param word: 目标单词
    :return: 原型
    """
    basic_api.logger.info(f"单词{word}走api转原型")
    url = f'https://app.vocabgo.com/student/api/Student/Course/SearchWord?word={word}&timestamp=1710396115786&version=2.6.2.24031302&app_type=1'
    prototype = requests.rqs_session.get(url=url)
    prototype.encoding = 'utf-8'  # 设置编码
    data = decode_data(handle_response(prototype), '单词原型')
    meaning = data.get('word_mean')
    if not isinstance(meaning, dict) or not isinstance(meaning.get('meaning'), str):
        return None
    meaning_str = meaning['meaning']
    # 处理转义字符
    decoded_meaning = bytes(meaning_str, 'utf-8').decode('unicode_escape')
    # 正则匹配
    result = re.findall(r'<span>(.+?)</span>', decoded_meaning)
    return None if not result else result[0]


def get_select_course(public_info):
    url = 'Main?timestamp=1704182548197&version=2.6.1.231204&app_type=1'
    rsp = requests.rqs_session.get(basic_url + url)
    data = decode_data(handle_response(rsp), '课程')
    public_info.course_id = data['user_info']['course_id']


def get_all_unit(public_info):
    """
    获取课程所有单元
    """
    timestamp = create_timestamp()
    url = f'StudyTask/List?course_id={public_info.course_id}&timestamp={timestamp}&version=2.6.1.231204&app_type=1'
    response = _read_task_data(public_info, requests.rqs_session, basic_url + url)
    data = decode_data(handle_response(response), '课程单元')
    if not isinstance(data.get('task_list'), list):
        raise InvalidResponseError('课程响应缺少单元列表')
    public_info.all_unit = data


# 获取当前激活课程的自学任务列表(一个单元一条, task_type=3)
def get_self_study_tasks(public_info):
    timestamp = create_timestamp()
    url = f'StudyTask/List?course_id={public_info.course_id}&timestamp={timestamp}&version=2.6.1.231204&app_type=1'
    rsp = requests.class_task_request.get(basic_url + url)
    data = decode_data(handle_response(rsp), '自学任务')
    if not isinstance(data.get('task_list'), list):
        raise InvalidResponseError('自学任务响应缺少任务列表')
    basic_api.logger.info(f'自学任务课程{data.get("course_name")} 单元数:{len(data.get("task_list") or [])}')
    public_info.self_study_course = {
        'course_id': data.get('course_id'),
        'course_name': data.get('course_name'),
        'course_status': data.get('course_status'),
        'free': data.get('free'),
    }
    public_info.task_list = data['task_list']


# 获取单元所有单词
def get_unit_words(public_info):
    check_cancelled(public_info)
    timestamp = create_timestamp()
    url_params = {'task_id': public_info.task_id or -1, "course_id": public_info.course_id, 'timestamp': timestamp,
                  'version': '2.6.1.240305', 'app_type': '1'}
    if public_info.is_self_built:
        # 自建任务
        url_params.update({'release_id': public_info.release_id})
    else:
        # 测试任务
        url_params.update({'list_id': public_info.now_unit})
    response = _read_task_data(public_info, requests.rqs_session, basic_url + 'StudyTask/Info', params=url_params)
    public_info.get_word_list_result = handle_response(response)


def get_book_all_words(public_info):
    check_cancelled(public_info)
    basic_api.logger.info('获取该本书的所有单词')
    url = f'https://resource.vocabgo.com/Resource/CoursePage/{public_info.course_id}.json'
    response = _read_task_data(public_info, requests.rsq_self_built, url)
    words = read_json(response)
    if not isinstance(words, list):
        raise InvalidResponseError('教材词表数据格式错误')
    public_info.get_book_words_data = words
