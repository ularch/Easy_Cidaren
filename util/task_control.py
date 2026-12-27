"""任务取消检查。已发出的请求等待返回或超时，后续请求不再启动。"""

import time


class TaskCancelled(Exception):
    """用户主动停止，不计作错误，也不进入重试。"""


def check_cancelled(context):
    event = getattr(context, 'stop_event', None)
    if event is not None and event.is_set():
        raise TaskCancelled()


def task_wait(context, seconds):
    event = getattr(context, 'stop_event', None)
    if event is None:
        time.sleep(seconds)
    elif event.wait(seconds):
        raise TaskCancelled()
