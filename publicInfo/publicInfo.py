from pathlib import Path
from copy import copy

from log.log import Log
from util.storage import data_path, read_object, update_object


def _normalize_interval(min_time, max_time):
    min_time, max_time = int(min_time), int(max_time)
    # 旧配置的 0/0 仍使用默认区间, 其余值统一限制为至少 1 秒。
    if min_time <= 0 and max_time <= 0:
        return 1, 2
    return tuple(sorted((max(1, min_time), max(1, max_time))))


class PublicInfo:
    def __init__(self, path):
        self.path = path
        self._settings_path = data_path(path, 'config.json')
        user_config = read_object(Path(path) / 'config/config.json')
        try:
            overrides = read_object(self._settings_path)
            overrides.pop('version', None)  # 当前程序版本始终由发行资源决定
            user_config.update(overrides)
        except (OSError, ValueError) as exc:
            Log("public_info").warning(f"无法读取个人配置，使用初始设置: {exc}")
        min_time, max_time = _normalize_interval(
            user_config.get('min_time', 1), user_config.get('max_time', 2))
        self._min_time = min_time
        self._max_time = max_time
        self._spend_min_time = user_config['spend_min_time']
        self._spend_max_time = user_config['spend_max_time']
        self._br_choices = user_config['br_choices']
        self._headers_accept_encoding = user_config['accept_encoding']
        self._version = user_config['version']
        self._know_version = user_config['know_version']
        self._read = user_config['read']
        self._play_music = user_config.get('play_music', True)  # 默认为True
        self._music_path = user_config.get('music_path', "")  # 默认为空，使用默认音乐
        # 兼容模式: 答题异常时尝试猜测答案继续
        self._compat_mode = user_config.get('compat_mode', False)
        # 自学习开关(独立控制两个记忆库的写入; 关闭只停写入, 读取不受影响)
        self._self_learn_lib = user_config.get('self_learn_lib', True)  # 答案库 self_learn: 判分答案写入 answer_lib
        self._self_learn_pool = user_config.get('self_learn_pool', True)  # 词表池 self_learn: word_pool.json 持久化

        self._task_choices = 1
        self.reset_counts()
        self.clear_task_list()
        self._reset_task()
        # 中文释义 -> 英文短语映射(用于汉译英术语课程)
        self.word_dict = {}
        # 跨进程加载历史词表(全局词表池, mode 73 兜底跨单元前缀单词)
        try:
            self.word_dict = read_object(data_path(path, 'word_pool.json'), Path(path) / 'config/word_pool.json')
        except (OSError, ValueError) as exc:
            Log("public_info").warning(f"加载词表池失败: {exc}")
        Log("public_info").logger.info("公共组件初始化成功")

    def reset_counts(self):
        self.right_count = self.wrong_count = self.skip_count = 0

    def clear_task_list(self):
        self.task_list = []
        self.class_task = []
        self.self_study_course = {}
        self.task_total_count = 0
        self.now_page = 0

    def _reset_task(self):
        self.stop_event = None
        self.task_type = 'ClassTask'
        self.task_type_int = 2
        self.get_word_list_result = {}
        self._topic_code = ''
        self.word_query_result = {}
        self.word_means = []
        self.exam = None
        self.word_list = []
        self.zh_en = ''
        self.all_unit = []
        self.not_complete_unit = {}
        self.task_id = ''
        self.now_unit = ''
        self.course_id = ''
        self._task_name = ''
        self.release_id = ''
        self.get_book_words_data = []
        self.is_self_built = False
        self.all_unit_name = []
        self.source_option = []

    def for_task(self, task, stop_event):
        """任务和每次重试独立。继承设置及本轮计数，只共享跨单元词表 word_dict。"""
        context = copy(self)
        context.clear_task_list()
        context._reset_task()
        context.stop_event = stop_event
        context._task_name = task['task_name']
        context.course_id = task['course_id']
        if task['task_type'] == 3:
            context.task_type = 'StudyTask'
            context.task_type_int = 3
            context.task_id = task.get('task_id') or -1
        else:
            context.task_id = task['task_id']
            context.release_id = task['release_id']
        return context

    @property
    # only read
    def topic_code(self):
        return self._topic_code

    @topic_code.setter
    # only write
    def topic_code(self, value):
        self._topic_code = value

    @topic_code.deleter
    # only del
    def topic_code(self):
        del self._topic_code

    @property
    def token(self):
        return self._token

    @property
    def task_type_choices(self):
        return self._task_choices

    @property
    def min_time(self) -> int:
        return self._min_time

    @property
    def max_time(self) -> int:
        return self._max_time

    @property
    def spend_min_time(self) -> int:
        return self._spend_min_time

    @property
    def spend_max_time(self) -> int:
        return self._spend_max_time

    @property
    def accept_encoding(self) -> str:
        return self._headers_accept_encoding

    @property
    def br_choices(self) -> bool:
        return self._br_choices

    @property
    def play_music(self) -> bool:
        return self._play_music

    @property
    def music_path(self) -> str:
        return self._music_path

    @property
    def compat_mode(self) -> bool:
        return self._compat_mode

    @property
    def version(self) -> str:
        return self._version

    @property
    def know_version(self) -> str:
        return self._know_version

    @property
    def read(self) -> bool:
        return self._read

    @property
    def task_name(self) -> str:
        return self._task_name

    def read_seen(self):
        update_object(self._settings_path, {'read': True})
        self._read = True

    def input_info(self, min_time, max_time, min_time_2, max_time_2, br_choices, accept_encoding, play_music=None, music_path=None,
                   compat_mode=None):
        min_time, max_time = _normalize_interval(min_time, max_time)
        changes = dict(min_time=min_time, max_time=max_time, spend_min_time=min_time_2,
                       spend_max_time=max_time_2, br_choices=br_choices, accept_encoding=accept_encoding)
        for key, value in (('play_music', play_music), ('music_path', music_path), ('compat_mode', compat_mode)):
            if value is not None:
                changes[key] = value
        update_object(self._settings_path, changes)
        for key, value in changes.items():
            attr = '_headers_accept_encoding' if key == 'accept_encoding' else '_' + key
            setattr(self, attr, value)

    def ignore_version(self, version):
        update_object(self._settings_path, {'know_version': version})
        self._know_version = version
