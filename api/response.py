"""任务接口的公共响应检查。业务错误优先于数据格式检查。"""

from requests.exceptions import RequestException

from decryptencrypt.debase64 import JV_TWO, JV_THREE, debase64
from util.task_control import TaskCancelled


REQUEST_TIMEOUT = (5, 15)  # 连接、读取空闲超时，单位为秒


class ApiResponseError(Exception):
    """请求被拒绝或回包不可用，不能当作单题解析失败。"""


class InvalidResponseError(ApiResponseError):
    """无法确认服务端返回的结果。"""


class StopBatchError(ApiResponseError):
    """继续发起任务请求前需要用户干预。"""


class SecurityVerifyError(StopBatchError):
    """服务端要求先完成安全验证。"""


class SubmissionUnconfirmedError(StopBatchError):
    """写操作可能已生效，禁止自动重发。"""


class TaskNotEffectiveError(ApiResponseError):
    """当前任务未生效。"""


class WordSelectionRequiredError(ApiResponseError):
    """服务端要求选词，任务尚未完成。"""


class WordCardDataError(Exception):
    """当前单词不在词卡内，只影响本次查词。"""


# 允许本地词形、词义等处理降级，不能吞掉取消、网络和任务级错误。
TASK_ERRORS = (TaskCancelled, ApiResponseError, RequestException, TimeoutError)


def read_json(response):
    status = getattr(response, 'status_code', None)
    try:
        body = response.json()
    except ValueError as exc:
        if not isinstance(status, int) or 200 <= status < 300:
            raise InvalidResponseError('服务端未返回有效 JSON') from exc
        body = None
    code = body.get('code') if isinstance(body, dict) else None
    if code in (11003, '11003'):
        raise SecurityVerifyError('请打开词达人 App 或微信完成安全验证，再手动刷新任务列表')
    if code in (10010, '10010') or status in (401, 403):
        raise StopBatchError('登录状态失效或访问受限，请检查账号后重新登录')
    if isinstance(status, int) and not 200 <= status < 300:
        raise InvalidResponseError(f'服务端返回 HTTP {status}')
    return body


def handle_response(response, *, exam=False):
    """返回已检查的业务回包。仅明确的题目结束信号返回 None。"""
    body = read_json(response)
    if not isinstance(body, dict) or type(body.get('code')) is not int:
        raise InvalidResponseError('服务端响应缺少有效状态码')
    code = body['code']
    msg = body.get('msg')
    message = msg.strip().rstrip('!！。') if isinstance(msg, str) else ''
    if code == 20005:
        raise TaskNotEffectiveError('任务未生效')
    if code == 120:
        raise WordCardDataError('卡片数据错误')
    if code == 0 and message == '加载单词卡片失败，请重新加载':
        raise LookupError('查找不到单词，请手动答题')
    if message == '需要选词':
        raise WordSelectionRequiredError('任务尚未完成，请先在词达人中选词，再刷新任务列表')
    if exam and code in (1, 20001, 20004) and message == '任务已完成':
        return None
    if code == 20004 or message == '任务已完成':
        raise InvalidResponseError('当前操作的完成状态无法确认')
    if code != 1 and not (exam and code == 20001 and body.get('data')):
        raise ApiResponseError(f'服务端拒绝请求（状态码 {code}）')
    return body


def known_encoding(body):
    version = str(body.get('jv', ''))
    return version in ('', '0') or version in JV_TWO or version in JV_THREE


def decode_data(body, label):
    """兼容已解析对象及现有编码。拒绝把损坏的回包当作空数据继续执行。"""
    if not isinstance(body, dict) or not known_encoding(body):
        raise InvalidResponseError(f'{label}的响应格式无法识别')
    data = body.get('data')
    if isinstance(data, str) and data:
        try:
            data = debase64(data, body.get('jv'))
        except TASK_ERRORS:
            raise
        except Exception as exc:
            raise InvalidResponseError(f'{label}解析失败') from exc
    if not isinstance(data, dict):
        raise InvalidResponseError(f'{label}数据格式错误')
    return data
